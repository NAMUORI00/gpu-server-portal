import copy
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import DEFAULT, patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/"app"))
import separate_migration as migration
import account_lifecycle
import activity_view
import hotops
import i18n
import reconfigure
import recovery
import shared_accounts


class SeparateMigrationTests(unittest.TestCase):
    def test_shadow_keeps_only_target_credential(self):
        result=migration.account_database("root:ROOT:1:0:9:7:::\nbob:KEEP:1:0:9:7:::\npeer:SECRET:1:0:9:7:::\n", "shadow", "bob", {"bob","peer"})
        self.assertIn("bob:KEEP:",result)
        self.assertIn("root:!:",result)
        self.assertNotIn("SECRET",result)
        self.assertNotIn("peer:",result)

    def test_common_group_contains_only_this_user(self):
        result=migration.account_database("orvia-research:x:60001:bob,peer\nbob:x:12001:\npeer:x:12002:\n","group","bob",{"bob","peer"})
        self.assertEqual(result,"orvia-research:x:60001:bob\nbob:x:12001:\n")

    def test_only_a_line_feed_ends_a_line(self):
        """Whoever is root in the container could otherwise hide a second account in the name of the first."""
        text="bob:x:12001:12001:Bob\rroot2:x:0:0:\u2028\x0b:/home/bob:/bin/bash\n"
        self.assertEqual(migration.account_database(text,"passwd","bob",{"bob"}),text)

    def test_cpu_or_ssh_process_blocks_conversion(self):
        spec=dict(prefix="x-",users=[dict(name="bob",uid=12001,container="shared")])
        obj=dict(Id="x",State={"StartedAt":"now"},HostConfig={"ReadonlyRootfs":True})
        req=dict(ack_downtime="yes",ack_recreate="yes",expected_fingerprint=reconfigure.fingerprint([obj]))
        with patch.object(hotops,"authorize",return_value=({},spec,{},obj)),patch.object(migration,"validate_shared"),patch.object(migration,"check"),patch.object(migration,"require_idle"),patch.object(hotops,"run",return_value="UID PID COMMAND\n12001 123 python"):
            with self.assertRaises(ValueError):migration.validate(req)


    def test_layout_dispatch_keeps_legacy_shared_labs_supported(self):
        import accounts, shared_accounts
        for layout, expected in [("separate", accounts), ("shared", shared_accounts)]:
            with patch.object(hotops, "cfg", return_value={"labs":{"lab":{"account_layout":layout}}}), patch.object(expected, "submit", return_value={"ok":True}) as submit:
                result=hotops.dispatch({"action":"account_create", "lab":"lab"})
                self.assertEqual(result,{"ok":True})
                submit.assert_called_once()

    def test_writable_system_prevents_loss_of_os_changes(self):
        obj={"Id":"x", "State":{"StartedAt":"now"}, "HostConfig":{"ReadonlyRootfs":False}}
        spec={"prefix":"x-", "users":[{"name":"bob", "container":"shared"}]}
        req={"ack_downtime":"yes", "ack_recreate":"yes", "expected_fingerprint":reconfigure.fingerprint([obj])}
        with patch.object(hotops,"authorize",return_value=({},spec,{},obj)), patch.object(migration,"validate_shared"):
            with self.assertRaises(ValueError): migration.validate(req)


# The account files of a laboratory. The image brought ubuntu along, and somebody who was root gave root a password.
ACCOUNTS = dict(
    passwd="""\
root:x:0:0:root:/root:/bin/bash
ubuntu:x:1000:1000:Ubuntu:/home/ubuntu:/bin/bash
alice:x:{uid}:12001:Alice,,,:/home/alice:/bin/bash
bob:x:{uid}:12002::/home/bob:/bin/bash
""",
    group="""\
root:x:0:
sudo:x:27:ubuntu,bob
ubuntu:x:1000:
alice:x:12001:
bob:x:12002:
orvia-research:x:60001:alice,bob
""",
    shadow="""\
root:$6$root:20000:0:99999:7:::
ubuntu:!:20000:0:99999:7:::
alice:$6$alice:20100:0:99999:7:::
bob:$6$bob:20200:0:99999:7:::
""",
    gshadow="""\
root:*::
sudo:*::ubuntu,bob
ubuntu:!::
alice:!::
bob:!::
orvia-research:!::alice,bob
""",
)
KINDS = ("native_etc", "bind_files")


class Laboratory(unittest.TestCase):
    """Two accounts in one container. The folders are real, Docker is only there in name."""

    def setUp(self):
        self.folder = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.folder)
        for patcher in (
            patch.multiple(hotops, STATE=self.folder / "state", ETC=self.folder / "state", JOB_LOCK=DEFAULT),
            patch.multiple(hotops, authorize=self.authorize, obj=self.look, run=self.run_command),
            patch.object(hotops, "save", side_effect=self.save),
            patch.object(migration.maintenance, "engine", side_effect=self.engine),
            patch.object(migration.lifecycle, "firewall", side_effect=lambda plan: self.step("firewall")),
            patch.object(recovery, "pause", side_effect=lambda spec: self.step("pause")),
            patch.object(recovery, "install", side_effect=lambda *lab: self.step("install") or dict(units="before")),
            patch.multiple(migration, require_idle=DEFAULT, socket=DEFAULT),
            patch.object(migration.time, "sleep"),
            patch.object(os.path, "ismount", return_value=True),
            patch.object(os, "chown"),
            patch("logging.exception"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        restored = patch.multiple(recovery, restore=DEFAULT, resume=DEFAULT)
        self.recovery = restored.start()
        self.addCleanup(restored.stop)

    def laboratory(self, kind="native_etc", container="lh-alpha-alice"):
        """Everything from the beginning, with the accounts in the whole /etc of the laboratory or in single files."""
        shutil.rmtree(self.folder / "state", ignore_errors=True)
        shutil.rmtree(self.folder / "lab", ignore_errors=True)
        (self.folder / "state/jobs").mkdir(parents=True)
        self.root = self.folder / "lab"
        self.admin = self.root / ".admin"
        self.place = self.admin / ("shared/etc" if kind == "native_etc" else "shared")
        for path in (self.place, self.admin / "keys", self.root / "alice", self.root / "bob"):
            path.mkdir(parents=True)
        for key, text in ACCOUNTS.items():
            (self.place / key).write_text(text.format(uid=os.getuid()))
        (self.admin / "keys/ssh_host_ed25519_key").write_text("the known key")
        self.steps, self.networks, self.before, self.gpu = [], [], {}, "g0"
        mounts = [("/home", self.root, True), ("/etc/research-ssh", self.admin / "keys", False)]
        mounts += [("/etc", self.place, True)] if kind == "native_etc" else [("/etc/" + key, self.place / key, False) for key in ACCOUNTS]
        self.containers = dict(old=dict(
            Id="old",
            Name="/" + container,
            Image="sha256:one",
            Config=dict(Env=["CUDA=12", "RESEARCH_USER=alice"], Labels={}),
            State=dict(Running=True, StartedAt="one"),
            HostConfig=dict(
                ReadonlyRootfs=True,
                SecurityOpt=[] if kind == "native_etc" else ["no-new-privileges:true"],
                PortBindings={"2222/tcp": [dict(HostIp="127.0.0.1", HostPort="2201")]},
            ),
            NetworkSettings=dict(Networks={}),
            Mounts=[dict(Destination=target, Source=str(source), RW=writable) for target, source, writable in mounts],
        ))
        users = [dict(name=name, uid=os.getuid(), container=container, port=2201, credential_dir=".admin/shared") for name in ("alice", "bob")]
        spec = dict(title="Alpha", prefix="", gpu="g0", gpus=["g0"], users=users, storage=str(self.root), account_layout="shared", shared_container=container)
        if kind == "native_etc":
            spec["account_backend"] = kind
        self.policy = self.folder / "state/policy.json"
        self.policy.write_text(json.dumps(dict(labs=dict(alpha=spec))))

    def step(self, name):
        """Something can happen right before a step, and it can fail."""
        self.steps.append(name)
        self.before.get((name, self.steps.count(name)), lambda: None)()

    def record(self):
        return json.loads(self.policy.read_text())["labs"]["alpha"]

    def authorize(self, req):
        policy = json.loads(self.policy.read_text())
        spec = policy["labs"]["alpha"]
        user = next(user for user in spec["users"] if user["name"] == req["user"])
        return policy, spec, user, self.look(user["container"])

    def look(self, asked):
        return copy.deepcopy(next(one for one in self.containers.values() if asked in (one["Id"], one["Name"].lstrip("/"))))

    def save(self, path, content):
        self.step("save " + path.name)
        path.write_text(json.dumps(content))

    def run_command(self, *command, **more):
        if command[:2] == ("docker", "top"):
            return "UID PID COMMAND"
        if command[:3] == ("docker", "network", "rm"):
            if command[3] not in self.networks:
                raise subprocess.CalledProcessError(1, command)
            return self.networks.remove(command[3])
        if command[0] == "ssh-keygen":
            self.step("key")
            return pathlib.Path(command[-1]).write_text("a new key")
        name = next(name for name in ("network", "/usr/sbin/sshd", "nvidia-smi") if name in command)
        self.step(name)
        if name == "network":
            self.networks.append(command[-1])
        return self.gpu

    def engine(self, method, path, body=None):
        place, _, query = path.partition("?")
        if place == "/version":
            return dict(ApiVersion="1.47")
        number, _, name = place.removeprefix("/v1.47/containers/").rpartition("/")
        if method == "DELETE":
            number, name = name, "delete"
        self.step(name)
        if name == "delete":
            del self.containers[number]
        elif name == "rename":
            self.containers[number]["Name"] = "/" + query.removeprefix("name=")
        elif name == "create":
            number = "new-%d" % len(self.containers)
            mounts = [dict(Destination=m["Target"], Source=m["Source"], RW=not m["ReadOnly"]) for m in body["HostConfig"]["Mounts"]]
            self.containers[number] = dict(body, Id=number, Name="/" + query.removeprefix("name="), Config=dict(Env=body["Env"]), Mounts=mounts, State=dict(Running=False, StartedAt="later"))
        else:
            self.containers[number]["State"]["Running"] = name == "start"
        return dict(Id=number)

    def request(self, user="alice"):
        spec = self.record()
        seen = self.look(spec["users"][0]["container"])
        return dict(lab="alpha", user=user, ack_downtime="yes", ack_recreate="yes", expected_fingerprint=reconfigure.fingerprint([seen]))

    def split(self, user="alice"):
        job = dict(id="0123456789ab", state="queued", message="")
        migration.worker(self.request(user), job)
        hotops.JOB_LOCK.release.assert_called_once_with()
        hotops.JOB_LOCK.release.reset_mock()
        self.assertEqual(json.loads((self.folder / "state/jobs/0123456789ab.json").read_text()), job)
        return job

    def content(self, folder=None):
        folder = folder or self.root
        return {
            str(path.relative_to(folder)): (path.lstat().st_mode, os.readlink(path) if path.is_symlink() else path.read_bytes() if path.is_file() else "")
            for path in folder.rglob("*")
        }

    def assert_said(self, message, korean, english):
        """In both languages, and in Korean without any of the words that only the program knows."""
        self.assertIn(korean, i18n.translate(message, "ko"))
        self.assertIn(english, i18n.translate(message, "en"))
        self.assertNotRegex(i18n.translate(message, "en"), "[가-힣]")


class Split(Laboratory):
    def test_every_account_gets_files_of_its_own_in_both_kinds_of_laboratories(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                self.laboratory(kind)
                self.assertEqual(self.split()["state"], "complete")
                made = self.admin / "separate-0123456789ab"
                for name, other in (("alice", "bob"), ("bob", "alice")):
                    files = {key: (made / name / key).read_text() for key in ACCOUNTS}
                    self.assertIn("%s:$6$%s:" % (name, name), files["shadow"])
                    self.assertIn("root:!:", files["shadow"])
                    self.assertIn("orvia-research:x:60001:%s\n" % name, files["group"])
                    self.assertNotIn(other, "".join(files.values()))
                    modes = {key: (made / name / key).stat().st_mode & 0o777 for key in ACCOUNTS}
                    self.assertEqual(modes, dict(passwd=0o644, group=0o644, shadow=0o600, gshadow=0o600))
                    box = self.look("lh-alpha-" + name)
                    self.assertTrue(box["State"]["Running"])
                    self.assertEqual({m["Destination"]: (m["Source"], m["RW"]) for m in box["Mounts"]}, {
                        "/home/" + name: (str(self.root / name), True),
                        "/shared": (str(self.root / "shared"), True),
                        "/usr/local/sbin/research-entrypoint": (str(made / name / "entrypoint.sh"), False),
                        "/etc/research-ssh": (str(made / name / "ssh"), False),
                        **{"/etc/" + key: (str(made / name / key), False) for key in ACCOUNTS},
                    })
                    self.assertEqual(box["HostConfig"]["SecurityOpt"], ["no-new-privileges:true"])
                # Whoever signed in before does not get a warning about another server.
                self.assertEqual((made / "alice/ssh/ssh_host_ed25519_key").read_text(), "the known key")
                self.assertEqual((made / "bob/ssh/ssh_host_ed25519_key").read_text(), "a new key")
                self.assertEqual(self.containers["old"]["Name"], "/lh-alpha-alice-rollback-0123456789ab")
                os.chown.assert_called_once_with(self.root / "shared", 0, 60001)
                os.chown.reset_mock()

    def test_the_record_is_that_of_a_laboratory_with_single_account_files(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                self.laboratory(kind)
                before = self.record()
                self.split()
                after = self.record()
                self.assertEqual(after["users"], [
                    dict(name=name, uid=os.getuid(), container="lh-alpha-" + name, port=port, credential_dir=".admin/separate-0123456789ab/" + name)
                    for name, port in (("alice", 2201), ("bob", 2202))
                ])
                self.assertEqual((after["account_layout"], after["shared_folder"], after["shared_gid"]), ("separate", str(self.root / "shared"), 60001))
                self.assertFalse({"account_backend", "shared_container"} & after.keys())
                kept = json.loads((self.admin / "separate-0123456789ab/policy-before.json").read_text())
                self.assertEqual(kept, before)

    def test_password_and_backup_find_the_new_files(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                self.laboratory(kind)
                self.split()
                req = dict(self.request("bob"), password="another word", password_confirm="another word")
                shared_accounts.password(req)
                shadow = (self.admin / "separate-0123456789ab/bob/shadow").read_text()
                self.assertNotIn("bob:$6$bob:", shadow)
                self.assertRegex(shadow, r"(?m)^bob:\$6\$")
                hotops.JOB_LOCK.release.reset_mock()
                _, spec, user, box = self.authorize(req)
                self.assertEqual(account_lifecycle.validate(req, spec, user, box), (self.root, self.root / "bob"))

    def test_a_password_that_changes_until_the_container_is_off_is_kept(self):
        self.laboratory()
        shadow = self.place / "shadow"
        self.before["stop", 1] = lambda: shadow.write_text(shadow.read_text().replace("$6$bob:", "$6$newer:"))
        self.split()
        self.assertIn("bob:$6$newer:", (self.admin / "separate-0123456789ab/bob/shadow").read_text())

    def test_names_that_are_no_text_stay_as_they_are(self):
        self.laboratory()
        passwd = self.place / "passwd"
        passwd.write_bytes(passwd.read_bytes().replace(b"Alice", b"Alic\xe9"))
        self.split()
        self.assertIn(b":Alic\xe9,,,:", (self.admin / "separate-0123456789ab/alice/passwd").read_bytes())

    def test_only_administrators_can_still_raise_their_rights(self):
        """The merge left the option out so that passwd works. That does not write to single files anyway."""
        plain, other = ["no-new-privileges:true"], ["apparmor=lab"]
        for kind, before, lab, bob, wanted in (
            ("native_etc", [], None, None, [plain, plain]),
            ("native_etc", None, False, None, [plain, plain]),
            ("native_etc", other, True, None, [other, other]),
            ("native_etc", other, True, False, [other, other + plain]),
            ("native_etc", other, None, True, [other + plain, other]),
            # What a laboratory with single files has was never touched by a merge.
            ("bind_files", plain, True, None, [plain, plain]),
            ("bind_files", other, None, None, [other, other]),
        ):
            with self.subTest(kind=kind, before=before, lab=lab, bob=bob):
                self.laboratory(kind)
                self.containers["old"]["HostConfig"]["SecurityOpt"] = before
                policy = json.loads(self.policy.read_text())
                spec = policy["labs"]["alpha"]
                for place, value in ((spec, lab), (spec["users"][1], bob)):
                    if value is not None:
                        place["root_access"] = value
                self.policy.write_text(json.dumps(policy))
                self.split()
                self.assertEqual([self.look("lh-alpha-" + name)["HostConfig"]["SecurityOpt"] for name in ("alice", "bob")], wanted)

    def test_two_accounts_never_get_the_same_container_name(self):
        """The shared container can have the name that belongs to the other account, or one of its own."""
        for shared, alice in (("lh-alpha-bob", "lh-alpha-alice"), ("alpha-research", "alpha-research")):
            with self.subTest(shared=shared):
                self.laboratory(container=shared)
                self.assertEqual(self.split()["state"], "complete")
                self.assertEqual([user["container"] for user in self.record()["users"]], [alice, "lh-alpha-bob"])
                self.assertEqual({one["Name"] for one in self.containers.values()}, {"/" + shared + "-rollback-0123456789ab", "/" + alice, "/lh-alpha-bob"})


class Refusal(Laboratory):
    """What is said before anybody is cut off."""

    def add(self, key, line):
        with (self.place / key).open("a") as stream:
            stream.write(line + "\n")

    def change(self, key, old, new):
        text = (self.place / key).read_text()
        self.assertIn(old, text)
        (self.place / key).write_text(text.replace(old, new))

    def refused(self, korean, english):
        before = self.content()
        with self.assertRaises(ValueError) as refusal:
            migration.submit(self.request())
        # Another refusal could come first and hide this one.
        self.assert_said(str(refusal.exception), korean, english)
        migration.require_idle.assert_not_called()
        hotops.JOB_LOCK.acquire.assert_not_called()
        self.assertEqual((self.steps, self.content()), ([], before))
        return str(refusal.exception)

    def test_an_account_that_nobody_registered_is_named(self):
        for kind in KINDS:
            for why, lines, folder in (
                ("a password", ["passwd carol:x:1001:1001::/opt/carol:/bin/bash", "shadow carol:$6$carol:20300:0:99999:7:::"], None),
                ("a folder", ["passwd carol:x:1001:1001::/home/carol:/bin/bash", "shadow carol:!:20300:0:99999:7:::"], "carol"),
                ("a folder in one", ["passwd carol:x:1001:1001::/home/group/carol:/bin/bash", "shadow carol:!:20300:0:99999:7:::"], "group"),
                ("the number of root", ["passwd carol:x:0:0::/root:/bin/bash", "shadow carol:$6$carol:20300:0:99999:7:::"], None),
            ):
                with self.subTest(kind=kind, why=why):
                    self.laboratory(kind)
                    for line in lines:
                        self.add(*line.split(" ", 1))
                    if folder:
                        (self.root / folder).mkdir()
                    self.refused("컨테이너가 없어 나누지 않았습니다: carol", "so nothing was split: carol")

    def test_every_such_account_is_named_without_what_could_be_a_page(self):
        self.laboratory()
        for name in ("carol", "<b>dave</b>", "carol"):
            self.add("passwd", name + ":x:1001:1001::/home/x:/bin/bash")
            self.add("shadow", name + ":$6$x:20300:0:99999:7:::")
        said = self.refused("나누지 않았습니다: carol, ", "so nothing was split: carol, ")
        self.assertEqual(said.partition(": ")[2], "carol, ?b?dave??b?")

    def test_accounts_that_nobody_can_use_are_no_reason(self):
        self.laboratory()
        for name, home in (("service", "/home/service"), ("nowhere", "/home/"), ("alone", "/opt/alice")):
            self.add("passwd", name + ":x:1500:1500::" + home + ":/usr/sbin/nologin")
            self.add("shadow", name + ":*:20300:0:99999:7:::")
        # Nor can it be used without a line for the password, or with an empty one, which the SSH server refuses.
        self.add("passwd", "leftover:x:1501:1501::/home/leftover:/bin/bash")
        self.add("passwd", "empty:x:1502:1502::/opt/empty:/bin/bash")
        self.add("shadow", "empty::20300:0:99999:7:::")
        self.assertEqual(self.split()["state"], "complete")

    def test_a_registered_account_that_was_changed_by_hand_is_named(self):
        uid = os.getuid()
        for why, old, new in (
            ("removed", "bob:x:%d:12002::/home/bob:/bin/bash\n" % uid, ""),
            ("number", "bob:x:%d:" % uid, "bob:x:54321:"),
            ("folder", ":/home/bob:", ":/home/elsewhere:"),
            ("twice", "bob:x:%d:" % uid, "bob:x:0:0::/root:/bin/bash\nbob:x:%d:" % uid),
        ):
            with self.subTest(why=why):
                self.laboratory()
                self.change("passwd", old, new)
                self.refused("바뀐 계정이 있어 나누지 않았습니다: bob", "so nothing was split: bob")

    def test_account_files_that_cannot_be_read_are_a_reason(self):
        secret = self.folder / "secret"
        secret.write_text("root:$6$server:1:0:99999:7:::\n")

        def link():
            (self.place / "shadow").unlink()
            (self.place / "shadow").symlink_to(secret)

        for why, change in (
            ("missing", lambda: (self.place / "gshadow").unlink()),
            ("a link", link),
            ("a line that is none", lambda: self.add("group", "nonsense")),
            ("no number", lambda: self.change("group", ":60001:", "::")),
        ):
            with self.subTest(why=why):
                self.laboratory()
                change()
                if why == "a link":
                    # For single files the container already shows that the connection is another one.
                    with patch.object(migration, "validate_shared"):
                        self.refused("계정 파일을 읽지 못해", "account files of the lab could not be read")
                else:
                    self.refused("계정 파일을 읽지 못해", "account files of the lab could not be read")
        self.laboratory()
        self.change("group", "orvia-research", "others")
        self.refused("그룹", "group")

    def test_a_personal_folder_has_to_be_that_of_the_account(self):
        def another_number():
            policy = json.loads(self.policy.read_text())
            policy["labs"]["alpha"]["users"][1]["uid"] += 1
            self.policy.write_text(json.dumps(policy))
            self.change("passwd", "bob:x:%d:" % os.getuid(), "bob:x:%d:" % (os.getuid() + 1))

        def a_file():
            (self.root / "bob").rmdir()
            (self.root / "bob").write_text("")

        for change in (another_number, a_file, lambda: (self.root / "bob").rmdir()):
            with self.subTest(change=change):
                self.laboratory()
                change()
                self.refused("소유자", "owner")

    def test_a_link_never_leads_out_of_the_disk(self):
        outside = self.folder / "outside"
        outside.mkdir()
        (outside / "ssh_host_ed25519_key").write_text("the key of the server")
        for name in ("keys", "alice"):
            with self.subTest(name=name):
                self.laboratory()
                place = self.admin / name if name == "keys" else self.root / name
                shutil.rmtree(place)
                place.symlink_to(outside)
                self.refused("확인하세요", "Check" if name == "keys" else "folder")
        # A link among the keys is copied as one.
        self.laboratory()
        (self.admin / "keys/more").symlink_to(outside / "ssh_host_ed25519_key")
        self.assertEqual(self.split()["state"], "complete")
        self.assertTrue((self.admin / "separate-0123456789ab/alice/ssh/more").is_symlink())
        # A folder that has always been somewhere else is all right.
        self.laboratory()
        self.keys()["Source"] = str(outside)
        self.assertEqual(self.split()["state"], "complete")

    def keys(self):
        return next(mount for mount in self.containers["old"]["Mounts"] if mount["Destination"] == "/etc/research-ssh")

    def test_without_the_keys_of_the_ssh_server_nothing_is_split(self):
        self.laboratory()
        shutil.rmtree(self.admin / "keys")
        self.refused("확인하세요", "Check")
        self.laboratory()
        self.containers["old"]["Mounts"].remove(self.keys())
        self.refused("확인하세요", "Check")

    def test_a_folder_of_that_name_and_a_full_disk_are_a_reason(self):
        self.laboratory()
        (self.root / "shared").symlink_to("nowhere")
        self.refused("폴더", "folder")
        self.laboratory()
        with patch.object(migration.shutil, "disk_usage") as disk:
            disk.return_value.free = 64 * 1024**2 - 1
            self.refused("빈 공간이 부족해", "enough free space")


class Failure(Laboratory):
    """Wherever a split fails, the laboratory goes on as it was."""

    def broken(self):
        raise subprocess.CalledProcessError(1, "docker")

    def split_that_fails(self, kind="native_etc", also=()):
        """What has to be as before, apart from the paths in also."""
        before = self.content(), self.record(), copy.deepcopy(self.containers)
        job = self.split()
        self.assertEqual(job["state"], "failed")
        after = self.content()
        self.assertEqual({path: after[path] for path in after if path not in also}, before[0])
        self.assertEqual((self.record(), self.containers, self.networks), (*before[1:], []))
        return job

    def test_nobody_is_cut_off_before_everything_is_ready(self):
        for kind in KINDS:
            for step, count in (("network", 1), ("network", 2), ("firewall", 2), ("pause", 1)):
                with self.subTest(kind=kind, step=step, count=count):
                    self.laboratory(kind)
                    self.before[step, count] = self.broken
                    job = self.split_that_fails()
                    self.assertNotIn("stop", self.steps)
                    self.recovery["resume"].assert_not_called()
                    self.assert_said(job["message"], "컨테이너를 나누지 못했습니다. 이전 컨테이너를 그대로 씁니다.", "could not be split. The previous one is still in use")

    def test_somebody_who_signs_in_meanwhile_is_not_cut_off(self):
        self.laboratory()
        migration.require_idle.side_effect = [None, ValueError("busy")]
        self.assertEqual(self.split_that_fails()["message"], "busy")
        self.assertEqual([step for step in self.steps if not step.startswith("save")], ["network", "firewall"] * 2)

    def test_whatever_fails_later_the_old_container_runs_again(self):
        for kind in KINDS:
            for step, count in (("stop", 1), ("rename", 1), ("save policy-before.json", 1), ("save container-before.json", 1), ("key", 1),
                                ("create", 1), ("create", 2), ("start", 1), ("start", 2), ("nvidia-smi", 2), ("install", 1), ("save policy.json", 1)):
                with self.subTest(kind=kind, step=step, count=count):
                    self.laboratory(kind)
                    self.recovery["restore"].reset_mock()
                    self.recovery["resume"].reset_mock()
                    self.before[step, count] = self.broken
                    job = self.split_that_fails()
                    self.recovery["resume"].assert_called_once()
                    self.assertEqual(self.recovery["restore"].call_args_list, [((dict(units="before"),),)] if step == "save policy.json" else [])
                    self.assert_said(job["message"], "컨테이너를 나누지 못했습니다. 이전 컨테이너를 그대로 씁니다.", "could not be split. The previous one is still in use")

    def test_a_new_container_without_a_working_server_or_with_another_gpu_is_not_kept(self):
        self.laboratory()
        self.before = {("/usr/sbin/sshd", number): self.broken for number in range(21)}
        self.split_that_fails()
        self.assertEqual((self.steps.count("/usr/sbin/sshd"), self.steps.count("create")), (20, 1))
        self.laboratory()
        self.before["nvidia-smi", 2] = lambda: setattr(self, "gpu", "g1")
        self.assert_said(self.split_that_fails()["message"], "GPU", "GPU")

    def test_an_account_that_is_made_in_the_last_moment_is_not_lost(self):
        self.laboratory()

        def carol():
            for key, line in (("passwd", "carol:x:1001:1001::/home/carol:/bin/bash\n"), ("shadow", "carol:$6$carol:20300:0:99999:7:::\n")):
                with (self.place / key).open("a") as stream:
                    stream.write(line)

        self.before["stop", 1] = carol
        before = self.content()
        job = self.split()
        self.assert_said(job["message"], "나누지 않았습니다: carol", "so nothing was split: carol")
        self.assertEqual({path for path, seen in self.content().items() if before.get(path) != seen}, {".admin/shared/etc/passwd", ".admin/shared/etc/shadow"})
        self.assertEqual([(one["Name"], one["State"]["Running"]) for one in self.containers.values()], [("/lh-alpha-alice", True)])

    def test_somebody_else_changes_the_laboratory_meanwhile(self):
        self.laboratory()

        def rename():
            policy = json.loads(self.policy.read_text())
            policy["labs"]["alpha"]["title"] = "Another"
            self.policy.write_text(json.dumps(policy))

        self.before["install", 1] = rename
        record = self.record()
        job = self.split()
        self.assertEqual((job["state"], self.record()), ("failed", dict(record, title="Another")))
        self.recovery["restore"].assert_called_once_with(dict(units="before"))
        self.assertEqual((list(self.containers), self.networks), (["old"], []))

    def test_files_that_somebody_has_put_into_the_common_folder_stay(self):
        self.laboratory()

        def share():
            (self.root / "shared/results").write_text("of the first minute")
            self.broken()

        self.before["create", 2] = share
        self.split_that_fails(also=("shared", "shared/results"))
        self.assertEqual((self.root / "shared/results").read_text(), "of the first minute")

    def test_a_way_back_that_fails_is_said_and_leaves_the_records(self):
        self.laboratory()
        self.before = {("create", 1): self.broken, ("start", 1): self.broken}
        record, seen = self.record(), copy.deepcopy(self.containers["old"])
        job = self.split()
        self.assertEqual(job["state"], "failed")
        self.assert_said(job["message"], "되돌리지도 못했습니다. 서버 관리자가 직접 복구해야 합니다.", "going back failed too. A server administrator")
        self.assertEqual(activity_view.job_words(dict(job, kind="layout"))["name"], "컨테이너 나누기")
        kept = self.admin / "separate-0123456789ab"
        self.assertEqual(json.loads((kept / "policy-before.json").read_text()), record)
        self.assertEqual(json.loads((kept / "container-before.json").read_text()), seen)
        self.recovery["resume"].assert_called_once()
