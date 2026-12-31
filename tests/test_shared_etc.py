"""A laboratory whose accounts share one container gets another image: what becomes of its /etc."""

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

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app"))
import environments, i18n, reconfigure, recovery, shared_etc

# Made with an older image, and used since then. Somebody was root in it: root has a password.
LAB = dict(
    passwd="""\
root:x:0:0:root:/root:/bin/bash
daemon:x:1:1:daemon:/usr/sbin:/usr/sbin/nologin
nobody:x:65534:65534:nobody:/nonexistent:/usr/sbin/nologin
sshd:x:105:65534::/run/sshd:/usr/sbin/nologin
alice:x:12001:12001:Alice,,,:/home/alice:/bin/bash
bob:x:12002:12002::/home/bob:/usr/bin/zsh
guest:x:1003:1003::/home/guest:/usr/sbin/nologin
""",
    group="""\
root:x:0:
daemon:x:1:
sudo:x:27:alice
video:x:39:bob,daemon
nogroup:x:65534:
scanner:x:130:bob
unused:x:131:
alice:x:12001:
bob:x:12002:
guest:x:1003:
orvia-research:x:60001:alice,bob
""",
    shadow="""\
root:$6$root:20000:0:99999:7:::
daemon:*:20000:0:99999:7:::
nobody:*:20000:0:99999:7:::
sshd:!:20000::::::
alice:$6$alice:20100:0:99999:7:::
bob:$6$bob:20200:0:99999:7:::
guest:!:20000:0:99999:7:::
""",
    gshadow="""\
root:*::
daemon:*::
sudo:*::alice
video:*::bob,daemon
nogroup:*::
scanner:!::bob
unused:!::
alice:!::
bob:!::
guest:!::
orvia-research:!::alice,bob
""",
    shells="# /etc/shells: valid login shells\n/bin/sh\n/bin/bash\n/usr/bin/bash\n/bin/zsh\n/usr/bin/zsh\n",
)
# The newer image. The number that sshd had now is that of another account, and alice was added while the image was built.
IMAGE = dict(
    passwd="""\
root:x:0:0:root:/root:/bin/bash
daemon:x:1:1:daemon:/usr/sbin:/usr/sbin/nologin
ubuntu:x:1000:1000:Ubuntu:/home/ubuntu:/bin/bash
nobody:x:65534:65534:nobody:/nonexistent:/usr/sbin/nologin
sshd:x:104:65534::/run/sshd:/usr/sbin/nologin
tool:x:105:105::/opt/tool:/usr/sbin/nologin
alice:x:12001:12001::/home/alice:/bin/bash
""",
    group="""\
root:x:0:
daemon:x:1:
sudo:x:27:ubuntu
video:x:44:ubuntu,tool
nogroup:x:65534:
ubuntu:x:1000:
tool:x:105:
alice:x:12001:
""",
    shadow="""\
root:*:21000:0:99999:7:::
daemon:*:21000:0:99999:7:::
ubuntu:!:21000:0:99999:7:::
nobody:*:21000:0:99999:7:::
sshd:!:21000::::::
tool:!:21000::::::
alice:!:21000:0:99999:7:::
""",
    gshadow="""\
root:*::
daemon:*::
sudo:*::ubuntu
video:*::ubuntu,tool
nogroup:*::
ubuntu:!::
tool:!::
alice:!::
""",
    shells="/bin/sh\n/bin/bash\n/usr/bin/bash\n",
)
USERS = [dict(name="alice", uid=12001, container="box"), dict(name="bob", uid=12002, container="box")]


class Folders(unittest.TestCase):
    """Both folders on a disk: the one in use, and the one that was taken out of the finished image."""

    def setUp(self):
        place = tempfile.TemporaryDirectory()
        self.addCleanup(place.cleanup)
        self.root = pathlib.Path(place.name).resolve()
        self.old = self.root / "lab/.admin/shared/etc"
        self.new = self.root / "image/etc"
        for folder, files, version in ((self.old, LAB, "12.4"), (self.new, IMAGE, "13.0")):
            (folder / "alternatives").mkdir(parents=True)
            (folder / "alternatives/cuda").symlink_to("/usr/local/cuda-" + version)
            for name, text in files.items():
                (folder / name).write_text(text)

    def change(self, folder, name, before, after):
        text = (folder / name).read_text()
        self.assertEqual(text.count(before), 1)
        (folder / name).write_text(text.replace(before, after))

    def grow(self, *people):
        """Accounts that somebody made in the container, as (ID, number, folder, password)."""
        for name, number, home, secret in people:
            with (self.old / "passwd").open("a") as passwd, (self.old / "shadow").open("a") as shadow:
                passwd.write("%s:x:%s:%s::%s:/bin/bash\n" % (name, number, number, home))
                shadow.write("%s:%s:20000:0:99999:7:::\n" % (name, secret))
            if ":%s:" % number not in (self.old / "group").read_text():
                with (self.old / "group").open("a") as group, (self.old / "gshadow").open("a") as gshadow:
                    group.write("%s:x:%s:\n" % (name, number))
                    gshadow.write(name + ":!::\n")

    def leave(self, *names):
        """As userdel does it."""
        for file in shared_etc.DATABASES:
            rows = (self.old / file).read_text().splitlines()
            (self.old / file).write_text("".join(row + "\n" for row in rows if row.split(":")[0] not in names))

    def merge(self, users=USERS):
        return {key: [":".join(row) for row in table] for key, table in shared_etc.accounts(self.old, self.new, users).items()}

    def cuda(self):
        """Which version the folder in use leads to, or None while there is no such folder."""
        link = self.old / "alternatives/cuda"
        return os.readlink(link).rpartition("-")[2] if link.is_symlink() else None

    def content(self, folder):
        found = {}
        for path in sorted(folder.rglob("*")):
            found[str(path.relative_to(folder))] = os.readlink(path) if path.is_symlink() else path.read_text() if path.is_file() else None
        return found


class Accounts(Folders):
    def test_the_system_is_from_the_image_and_the_people_are_from_the_laboratory(self):
        merged = self.merge()
        image, lab = ({key: text.splitlines() for key, text in files.items()} for files in (IMAGE, LAB))
        self.assertEqual(merged["passwd"][:5], [row for row in image["passwd"] if not row.startswith(("ubuntu:", "alice:"))])
        self.assertEqual(merged["passwd"][5:], [lab["passwd"][4], lab["passwd"][5].replace("/usr/bin/zsh", "/bin/bash"), lab["passwd"][6]])
        # Everybody keeps the password, and root has none.
        self.assertEqual(merged["shadow"][:5], [row for row in image["shadow"] if not row.startswith(("ubuntu:", "alice:"))])
        self.assertEqual(merged["shadow"][5:], lab["shadow"][4:])

    def test_people_stay_in_their_groups(self):
        merged = self.merge()
        self.assertEqual(
            merged["group"],
            ["root:x:0:", "daemon:x:1:", "sudo:x:27:alice", "video:x:44:tool,bob", "nogroup:x:65534:", "tool:x:105:",
             "scanner:x:130:bob", "alice:x:12001:", "bob:x:12002:", "guest:x:1003:", "orvia-research:x:60001:alice,bob"],
        )
        self.assertEqual([row.split(":")[0::3] for row in merged["gshadow"]], [row.split(":")[0::3] for row in merged["group"]])

    def test_a_login_shell_that_the_image_has_stays(self):
        self.change(self.new, "shells", "/bin/sh\n", "/bin/sh\n/usr/bin/zsh\n")
        self.assertIn(LAB["passwd"].splitlines()[5], self.merge()["passwd"])
        # Without a list nobody can say which are missing.
        (self.new / "shells").unlink()
        self.assertIn(LAB["passwd"].splitlines()[5], self.merge()["passwd"])

    def test_what_would_be_there_twice_is_refused(self):
        same_number = [dict(USERS[0], uid=105), USERS[1]]
        for name, users, *changes in [
            ("tool", USERS, (self.old, "passwd", "guest:x:1003", "tool:x:1003")),
            ("alice", same_number, (self.old, "passwd", "alice:x:12001", "alice:x:105")),
            ("scanner", USERS, (self.old, "group", "scanner:x:130", "scanner:x:105")),
            # The group of bob's files would have another name.
            ("bob", USERS, (self.old, "passwd", "bob:x:12002:12002", "bob:x:12002:39")),
        ]:
            with self.subTest(name=name, changes=changes[0][2:]):
                before = {path: path.read_text() for path, *_ in ((folder / file,) for folder, file, *_ in changes)}
                for change in changes:
                    self.change(*change)
                with self.assertRaises(shared_etc.Refused) as refused:
                    self.merge(users)
                for path, text in before.items():
                    path.write_text(text)
                said, _, names = str(refused.exception).partition(": ")
                self.assertEqual(names, name)
                self.assertIn(said, i18n.TRANSLATIONS["en"])

    def test_nobody_becomes_root_with_the_name_of_an_account(self):
        real = "alice:x:12001:12001:Alice,,,:/home/alice:/bin/bash\n"
        root = "alice:x:0:0::/home/alice:/bin/bash\n"
        for rows in (root, root + real, real + root, "", real.replace("12001:12001", "12002:12001")):
            with self.subTest(rows=rows):
                (self.old / "passwd").write_text(LAB["passwd"].replace(real, rows))
                with self.assertRaisesRegex(ValueError, "registered account"):
                    self.merge()
        # Nor under another name, which nobody has registered.
        (self.old / "passwd").write_text(LAB["passwd"] + "second:x:0:0::/root:/bin/bash\nthird:x:1004:1004:a\rfourth:x:0:0::/:/bin/sh\n")
        self.assertEqual([row.split(":")[0] for row in self.merge()["passwd"] if row.split(":")[2] == "0"], ["root"])
        self.assertIn("third:x:1004:1004:a\rfourth:x:0:0::/:/bin/sh", self.merge()["passwd"])

    def test_accounts_from_the_container_are_kept_whatever_their_number(self):
        """The list of the dashboard need not have them yet, and of two with one number only one has it on the list."""
        self.grow(("service", "301", "/srv/service", "$6$service"), ("carol", "1500", "/home/carol", "$6$carol"), ("helper", "302", "/", "!"), ("twin", "12002", "/home/bob", "$6$twin"))
        listed = USERS + [dict(name="twin", uid=None), dict(name="gone", uid=None, missing=dict(uid=12009, since=""))]
        for users in (USERS, listed):
            with self.subTest(users=len(users)):
                merged = self.merge(users)
                names = [row.split(":")[0] for row in merged["passwd"]]
                self.assertEqual([name for name in names if name in ("service", "carol", "helper", "twin", "gone")], ["service", "carol", "twin"])
                self.assertEqual({row.split(":")[1] for row in merged["shadow"] if row.split(":")[0] in ("service", "carol", "twin")}, {"$6$service", "$6$carol", "$6$twin"})

    def test_an_account_with_the_number_of_root_is_not_lost_without_a_word(self):
        self.grow(("second", "0", "/root", "$6$second"))
        for users in (USERS, USERS + [dict(name="second", uid=None)]):
            with self.subTest(users=len(users)), self.assertRaises(shared_etc.Refused) as refused:
                self.merge(users)
            said, _, names = str(refused.exception).rpartition(": ")
            self.assertEqual(names, "second")
            self.assertIn("먼저 새 번호를 주세요", said)
            self.assertIn(said, i18n.TRANSLATIONS["en"])

    def test_a_file_without_an_end_is_not_read(self):
        (self.old / "group").write_text("x" * (shared_etc.LIMIT + 1))
        self.assertRaises(ValueError, self.merge)

    def test_a_link_on_the_disk_of_the_laboratory_is_not_followed(self):
        secret = self.root / "shadow"
        secret.write_text("alice:$6$server:20000:0:99999:7:::\n")
        for name in shared_etc.DATABASES:
            with self.subTest(name=name):
                (self.old / name).rename(self.root / "kept")
                (self.old / name).symlink_to(secret)
                self.assertRaises(OSError, self.merge)
                (self.old / name).unlink()
                os.mkfifo(self.old / name)
                self.assertRaises(ValueError, self.merge)
                (self.old / name).unlink()
                (self.root / "kept").rename(self.old / name)
        self.merge()


class Exchange(Folders):
    def setUp(self):
        super().setUp()
        # As in the service of the broker.
        self.addCleanup(os.umask, os.umask(0o077))
        self.new.chmod(0o755)
        self.shared = self.old.parent
        self.before = self.content(self.shared)

    def test_the_new_folder_takes_the_place_of_the_old_one(self):
        shared_etc.check(self.old, self.new, USERS)
        self.assertEqual(self.content(self.shared), self.before)
        shared_etc.replace(self.old, self.new, USERS, "token")
        self.assertEqual({path.name for path in self.shared.iterdir()}, {"etc", "etc-rollback-token"})
        self.assertEqual(self.cuda(), "13.0")
        self.assertEqual({name: (self.old / name).read_text().splitlines() for name in shared_etc.DATABASES}, self.merge_of_before())
        self.assertEqual({name: oct((self.old / name).stat().st_mode & 0o7777) for name in (".", *shared_etc.DATABASES)},
                         {".": "0o755", "passwd": "0o644", "group": "0o644", "shadow": "0o600", "gshadow": "0o600"})
        # The folder of before is complete, for the container of before.
        self.assertEqual({"etc/" + name: text for name, text in self.content(self.shared / "etc-rollback-token").items()} | {"etc": None}, self.before)

    def merge_of_before(self):
        return {key: [":".join(row) for row in table] for key, table in shared_etc.accounts(self.shared / "etc-rollback-token", self.new, USERS).items()}

    def test_a_password_that_changed_in_the_meantime_counts(self):
        shared_etc.check(self.old, self.new, USERS)
        self.change(self.old, "shadow", "$6$bob", "$6$newer")
        shared_etc.replace(self.old, self.new, USERS, "token")
        self.assertIn("bob:$6$newer:20200", (self.old / "shadow").read_text())

    def test_the_way_back_from_every_step(self):
        real = pathlib.Path.rename
        for step in ("copy", "accounts", "first name", "second name", "later"):
            with self.subTest(step=step):
                names = []

                def rename(path, target):
                    names.append(path)
                    if step == ("first name", "second name")[len(names) - 1]:
                        raise OSError("No space left on device")
                    return real(path, target)

                broken = {
                    "copy": patch.object(shared_etc.hotops, "run", side_effect=subprocess.CalledProcessError(1, "cp")),
                    "accounts": patch.object(shared_etc, "accounts", side_effect=shared_etc.Refused("twice")),
                }.get(step) or patch.object(pathlib.Path, "rename", rename if step != "later" else real)
                with broken:
                    if step == "later":
                        shared_etc.replace(self.old, self.new, USERS, "token")
                    else:
                        self.assertRaises((OSError, ValueError, subprocess.CalledProcessError), shared_etc.replace, self.old, self.new, USERS, "token")
                shared_etc.put_back(self.old, "token")
                self.assertEqual(self.content(self.shared), self.before)
                shared_etc.put_back(self.old, "token")
                self.assertEqual(self.content(self.shared), self.before)

    def test_a_folder_that_became_a_link_is_left_alone(self):
        elsewhere = self.root / "elsewhere"
        self.shared.rename(elsewhere)
        self.shared.symlink_to(elsewhere)
        self.assertRaises(ValueError, shared_etc.replace, self.old, self.new, USERS, "token")
        self.assertEqual({path.name for path in elsewhere.iterdir()}, {"etc"})

    def test_a_full_disk_is_noticed_before(self):
        with patch.object(shared_etc.shutil, "disk_usage") as disk:
            disk.return_value.free = 64 * 1024**2
            with self.assertRaises(shared_etc.Refused) as refused:
                shared_etc.check(self.old, self.new, USERS)
        self.assertIn(str(refused.exception), i18n.TRANSLATIONS["en"])

    def test_only_the_folder_of_the_accounts_is_taken_for_the_etc_of_a_container(self):
        spec, mounts = dict(storage=str(self.root / "lab")), [dict(Destination="/home", Source=str(self.root / "lab"))]
        self.assertIsNone(shared_etc.folder(spec, dict(Mounts=mounts)))
        self.assertIsNone(shared_etc.folder(spec, dict(Mounts=mounts + [dict(Destination="/etc/shadow", Source=str(self.old / "shadow"))])))
        self.assertEqual(shared_etc.folder(spec, dict(Mounts=mounts + [dict(Destination="/etc", Source=str(self.old))])), self.old)
        with self.assertRaises(ValueError):
            shared_etc.folder(spec, dict(Mounts=[dict(Destination="/etc", Source=str(self.root / "lab"))]))


class Change(Folders):
    """The order of it all. Docker is only asked in name, but the folders are real."""

    def run_change(self, fails=None, until_it_is_off=lambda: None, **more):
        old = dict(
            Id="a" * 64,
            Name="/box",
            Image="sha256:old",
            State=dict(Running=True, StartedAt="one"),
            Config=dict(Env=[]),
            HostConfig=dict(ReadonlyRootfs=True, SecurityOpt=[], Devices=[]),
            Mounts=[dict(Type="bind", Source=str(self.old), Destination="/etc", RW=True)],
            NetworkSettings=dict(Networks={}),
        )
        spec = dict(gpu="g0", index=0, users=USERS, storage=str(self.root / "lab"), **more)
        config = dict(labs=dict(alpha=spec), write_labs=["alpha"], write_gpus=["g0"])
        request = dict(lab="alpha", confirm="alpha", ack_downtime="yes", ack_recreate="yes", gpu_selection="0",
                       expected_fingerprint=reconfigure.fingerprint([old]))
        steps, wanted, off = [], [], []

        def step(name):
            steps.append((name, self.cuda()))
            # Only the first time: the old container is started and renamed as well.
            if name == fails and [done for done, _ in steps].count(name) == 1:
                raise ValueError(name)

        def engine(method, path, body=None):
            if path == "/version":
                return dict(ApiVersion="1.47")
            asked = method if method == "DELETE" else path.partition("?")[0].rpartition("/")[2]
            if asked == "create":
                wanted.append(body)
            if asked == "stop":
                until_it_is_off()
                off.append(old["Id"])
            step(asked)
            return dict(Id="b" * 64)

        def seen(number):
            if number == old["Id"]:
                return dict(old, State=dict(Running=number not in off))
            return dict(old, Id=number, Image="sha256:new", HostConfig=wanted[-1]["HostConfig"])

        real = shared_etc.hotops.run

        def run(*command, **more):
            if command[0] != "docker":
                step(command[0])
                return real(*command, **more)
            if command[-1] == shared_etc.CUDA_CHECK:
                step("check")
            return '[{"Config": {"Env": []}}]' if command[1] == "image" else "g0"

        hot = reconfigure.hotops
        state = self.root / "state"
        state.mkdir()
        with (
            patch.multiple(hot, STATE=state, ETC=state),
            patch.object(hot, "cfg", side_effect=lambda: copy.deepcopy(config)),
            patch.object(hot, "authorize", return_value=(config, spec, USERS[0], old)),
            patch.object(hot, "obj", side_effect=seen),
            patch.object(hot, "run", side_effect=run),
            patch.object(reconfigure, "inventory", return_value={0: dict(uuid="g0", util=0, used=0)}),
            patch.multiple(reconfigure.maintenance, validate=DEFAULT, engine=engine),
            patch.multiple(recovery, pause=DEFAULT, install=DEFAULT, resume=DEFAULT, restore=DEFAULT),
        ):
            try:
                reconfigure.apply(request, images=dict(box="sha256:new"), lock_owned=True, source_image="nvidia/cuda:new", only_passwd=True,
                                  folders=dict(box=self.new))
            except ValueError:
                self.assertTrue(fails)
            else:
                self.assertIsNone(fails)
        record = next((state / "maintenance").glob("*.json"))
        return steps, json.loads(record.read_text())

    def test_the_folder_changes_between_the_two_containers(self):
        steps, record = self.run_change()
        self.assertEqual(steps, [("stop", "12.4"), ("rename", "12.4"), ("cp", "12.4"), ("create", "13.0"), ("start", "13.0"), ("check", "13.0")])
        self.assertEqual(record["state"], "complete")
        # Whoever wants to go back by hand finds in the record what lies where.
        said, kept = record["changes"][0]["etc"], self.old.with_name("etc-rollback-" + record["id"])
        self.assertEqual(said, dict(folder=str(self.old), retained=str(kept)))
        self.assertEqual((kept / "shadow").read_text(), LAB["shadow"])

    def test_the_old_container_starts_with_its_own_folder_again(self):
        before = self.content(self.old.parent)
        for fails, new in [("cp", []), ("create", ["create"]), ("start", ["create", "start", "DELETE"]), ("check", ["create", "start", "check", "DELETE"])]:
            with self.subTest(fails=fails):
                steps, record = self.run_change(fails)
                self.assertEqual(steps, [(name, "12.4") for name in ("stop", "rename", "cp")] + [(name, "13.0") for name in new] + [("rename", "12.4"), ("start", "12.4")])
                self.assertEqual(record["state"], "rolled_back")
                self.assertEqual(self.content(self.old.parent), before)
                shutil.rmtree(self.root / "state")

    def test_the_accounts_are_those_of_the_moment_when_the_container_was_off(self):
        """Somebody still removes one and gives another a new number when everything is ready."""
        def last_moment():
            self.leave("bob")
            self.change(self.old, "passwd", "alice:x:12001:", "alice:x:12077:")

        steps, record = self.run_change(until_it_is_off=last_moment, account_layout="shared", account_backend="native_etc")
        self.assertEqual(record["state"], "complete")
        rows = {row.split(":")[0]: row.split(":")[2] for row in (self.old / "passwd").read_text().splitlines()}
        self.assertEqual((rows.get("alice"), "bob" in rows, "guest" in rows, self.cuda()), ("12077", False, True, "13.0"))


class Preparation(Folders):
    """What the worker makes ready while the laboratory still runs."""

    def prepare(self, mounted=True, copied=True, users=USERS, meanwhile={}, boxes=None, **more):
        lab = self.root / "lab"
        mounts = [dict(Destination="/home", Source=str(lab))] + [dict(Destination="/etc", Source=str(self.old))] * mounted
        request = dict(dict(lab="alpha", confirm="alpha", ack_downtime="yes", ack_recreate="yes"), **more)
        job = dict(id="job", kind="environment", lab="alpha", state="queued", message="")
        spec = dict(users=users, index=3, prefix="", storage=str(lab), account_layout="shared", account_backend="native_etc")
        if boxes:
            spec.update(account_layout="separate", account_backend=None)
        hot, asked, seen = environments.hotops, [], {}
        real, real_process = hot.run, subprocess.run

        def run(*command, **more):
            if command[0] != "docker":
                return real(*command, **more)
            if command[1] == "inspect":
                return json.dumps([dict(HostConfig=dict(ReadonlyRootfs=True))])
            asked.append(command[1])
            meanwhile.get(command[1], lambda: None)()
            if command[1] == "run":
                seen["test"] = command[-1]
            if command[1] == "build":
                seen["made from"] = (pathlib.Path(command[-1]) / "Dockerfile").read_text()
                return "sha256:" + pathlib.Path(command[-1]).name
            return "c0ffee" if command[1] == "create" else ""

        def process(command, **more):
            if command[0] != "docker":
                return real_process(command, **more)
            self.assertEqual(command, ["docker", "cp", "c0ffee:/etc", "-"])
            asked.append("cp")
            if not copied:
                raise subprocess.CalledProcessError(1, command)
            return real_process(["tar", "-cf", "-", "-C", str(self.new.parent), "etc"], stdout=more["stdout"], check=True)

        def change(request, folders, images, **more):
            seen.update(images=images, folders={name: self.content(folder) for name, folder in folders.items()})

        with (
            patch.multiple(hot, STATE=self.root, ETC=self.root, JOB_LOCK=DEFAULT, save=DEFAULT),
            patch.object(hot, "run", side_effect=run),
            patch.object(hot, "build_source", return_value="base"),
            patch.object(subprocess, "run", side_effect=process),
            patch.object(environments.reconfigure, "apply", side_effect=change),
            patch("logging.exception"),
        ):
            environments.worker(request, "nvidia/cuda:new", boxes or [dict(Id="a", Name="/box", Mounts=mounts)] * len(users), spec, job)
        return asked, seen, job

    def test_the_folder_comes_out_of_the_finished_image(self):
        before = self.content(self.old)
        asked, seen, job = self.prepare()
        # The image is tested first, and what was made to look into it does not stay.
        self.assertEqual(asked, ["pull", "build", "run", "create", "cp", "rm", "exec"])
        self.assertTrue(seen["test"].endswith(" && " + shared_etc.CUDA_CHECK))
        self.assertEqual(seen["folders"], dict(box=self.content(self.new)))
        self.assertEqual(job["state"], "complete")
        self.assertEqual(self.content(self.old), before)

    def test_the_image_is_made_with_an_account_that_suits_every_image(self):
        """Those that somebody made in the container can have any ID and any number, and one can be gone."""
        users = [dict(user, port=2208) for user in USERS]
        self.grow(("twin", "12002", "/home/bob", "$6$twin"), ("lab.guest", "12050", "/home/lab.guest", "$6$guest"))
        others = [
            dict(name="gone", uid=None, missing=dict(uid=12009)), dict(name="twin", uid=None), dict(name="lab.guest", uid=12050, root_access=True),
            dict(name="guest", uid=1003),  # The number of somebody else in many images.
        ]
        _, seen, job = self.prepare(users=others + users, root_access="yes")
        self.assertEqual(job["state"], "complete")
        self.assertIn("ENV RESEARCH_USER=alice\n", seen["made from"])
        self.assertIn("groupadd -g 12001 alice", seen["made from"])
        # The right of an administrator does not depend on that.
        self.assertIn("'lab.guest ALL=(ALL) NOPASSWD:ALL' >", seen["made from"])

    def test_accounts_come_and_go_while_the_image_is_on_its_way(self):
        """The list is from the beginning of the work, and people go on in the container."""
        def fetched():
            self.leave("alice")
            self.grow(("carol", "12003", "/home/carol", "$6$carol"))

        users = [dict(user, port=2208) for user in USERS]
        asked, seen, job = self.prepare(users=users, meanwhile=dict(pull=fetched, build=lambda: self.leave("carol")))
        self.assertEqual((job["state"], asked[-1], "folders" in seen), ("complete", "exec", True))
        self.assertIn("ENV RESEARCH_USER=bob\n", seen["made from"])
        self.assertEqual([user["name"] for user in users], ["alice", "bob"])

    def test_one_who_came_meanwhile_can_be_the_only_one_that_suits(self):
        def fetched():
            self.leave("alice", "bob")
            self.grow(("carol", "12003", "/home/carol", "$6$carol"))

        _, seen, job = self.prepare(users=[dict(user, port=2208) for user in USERS], meanwhile=dict(pull=fetched))
        self.assertEqual((job["state"], seen["images"]), ("complete", dict(box="sha256:carol")))

    def test_containers_of_their_own_each_get_an_image_for_their_account(self):
        boxes = [dict(Id=name[0], Name="/box-" + name, Mounts=[]) for name in ("alice", "bob")]
        _, seen, job = self.prepare(boxes=boxes)
        self.assertEqual((job["state"], seen["images"], seen["folders"]), ("complete", {"box-alice": "sha256:alice", "box-bob": "sha256:bob"}, {}))

    def test_a_name_that_is_none_never_gets_into_the_image(self):
        self.grow(("x' > /y", "12050", "/home/x", "$6$x"))
        asked, seen, job = self.prepare(users=USERS + [dict(name="x' > /y", uid=12050, root_access=True)], root_access="yes")
        self.assertEqual((asked, job["state"]), (["pull"], "failed"))

    def test_without_such_an_account_the_page_says_so(self):
        self.grow(("lab.guest", "12050", "/home/lab.guest", "$6$guest"), ("twin", "12050", "/home/lab.guest", "$6$twin"))
        self.leave("alice", "bob")
        asked, seen, job = self.prepare(users=[dict(name="lab.guest", uid=12050), dict(name="twin", uid=None)])
        self.assertEqual((asked, job["state"]), (["pull"], "failed"))
        self.assertIn("영어로 시작하는 ID의 계정", job["message"])
        self.assertIn(job["message"], i18n.TRANSLATIONS["en"])

    def test_a_container_with_the_etc_of_its_image_needs_none(self):
        asked, seen, job = self.prepare(mounted=False)
        self.assertEqual(asked, ["pull", "build", "run", "exec"])
        self.assertNotIn(shared_etc.CUDA_CHECK, seen["test"])
        self.assertEqual((seen["folders"], job["state"]), ({}, "complete"))

    def test_the_laboratory_runs_on_when_the_accounts_do_not_fit(self):
        self.change(self.old, "passwd", "guest:x:1003", "tool:x:1003")
        asked, seen, job = self.prepare()
        self.assertNotIn("folders", seen)
        self.assertEqual(job["state"], "failed")
        for language, words in (("ko", "개발환경을 바꾸지 않았습니다: tool"), ("en", "the environment was not changed: tool")):
            self.assertTrue(i18n.translate(job["message"], language).endswith(words))
        # What the image was made from stays for a look, the unpacked folder does not.
        made = self.root / "image-builds/job" / USERS[0]["name"]
        self.assertEqual({path.name for path in made.iterdir()}, {"Dockerfile", "entrypoint.sh", "research.sh"})

    def test_nothing_is_left_in_docker_when_the_folder_cannot_be_read(self):
        asked, seen, job = self.prepare(copied=False)
        self.assertEqual(asked[-2:], ["cp", "rm"])
        self.assertNotIn("folders", seen)
        self.assertEqual((job["state"], job["message"]), ("failed", "개발환경 교체 중단. 작업 기록과 복구 상태를 확인하세요."))
