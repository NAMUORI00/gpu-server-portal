import pathlib, re, subprocess, sys, tempfile, unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app"))
import accounts, environments, lifecycle, json


class ProvisionInputs(unittest.TestCase):
    def test_official_image_only(self):
        self.assertEqual(
            environments.reference("cuda", "12.4.1-base-ubuntu22.04"),
            "nvidia/cuda:12.4.1-base-ubuntu22.04",
        )
        for p, t in [("other", "tag"), ("cuda", "tag;command"), ("cuda", "centos7")]:
            with self.assertRaises(ValueError):
                environments.reference(p, t)

    def test_an_environment_change_hands_on_that_a_gpu_stays_shared(self):
        """reconfigure.apply refuses a GPU that another lab has as well, unless somebody has said that this is known."""
        request = dict(lab="alpha", confirm="alpha", ack_downtime="yes", ack_recreate="yes", ack_shared="yes")
        job = dict(id="job", kind="environment", lab="alpha", state="queued", message="")
        hot = environments.hotops
        with tempfile.TemporaryDirectory() as folder:
            place = pathlib.Path(folder)
            with patch.object(hot, "STATE", place), patch.object(hot, "ETC", place), patch.object(hot, "JOB_LOCK"), patch.object(hot, "save"), patch.object(
                hot, "run", return_value="sha256:built"
            ), patch.object(hot, "build_source", return_value="base"), patch.object(environments.reconfigure, "apply") as change:
                environments.worker(request, "nvcr.io/nvidia/pytorch:26.09-py3", [dict(Id="a", Name="/box")], dict(users=[dict(name="alice", uid=1000)], index=3), job)
        self.assertEqual(job["state"], "complete")
        self.assertEqual({key: change.call_args.args[0][key] for key in ("ack_shared", "gpu_selection")}, dict(ack_shared="yes", gpu_selection="3"))

    def test_duplicate_account_rejected(self):
        """Every ID stands for one person on the server. Only those that somebody made in a container count in their own lab alone."""
        for lab, user, words in [
            ("a", dict(name="student"), "이미 존재하는 계정"), ("b", dict(name="student"), "이미 존재하는 계정"),
            ("a", dict(name="student", found="2026-01-01 10:00"), "이미 존재하는 계정"), ("b", dict(name="student", found="2026-01-01 10:00"), "영구 저장공간"),
        ]:
            with self.subTest(lab=lab, user=user), self.assertRaisesRegex(ValueError, words), patch.object(accounts.os.path, "ismount", return_value=False):
                accounts.validate({"lab": "a", "new_user": "student", "password": "test-value-only"}, {"labs": {lab: {"users": [user]}}}, {"storage": "/data"})

    def test_missing_mount_rejected(self):
        with patch.object(accounts.os.path, "ismount", return_value=False):
            with self.assertRaises(ValueError):
                accounts.validate(
                    {"new_user": "student", "password": "test-value-only"},
                    {"labs": {}},
                    {"storage": "/data"},
                )


class SetuidPrograms(unittest.TestCase):
    """An environment change takes no-new-privileges from a laboratory with its accounts in its own /etc, for passwd alone."""

    def image(self, right, users=(dict(name="alice", uid=1000),), state="complete", **lab):
        """The Dockerfile that such a change builds from, what the finished image has to pass, and what is said about it."""
        request = dict(lab="alpha", confirm="alpha", ack_downtime="yes", ack_recreate="yes", root_access=right)
        job = dict(id="job", kind="environment", lab="alpha", state="queued", message="")
        hot, seen = environments.hotops, {}

        def run(*command, **more):
            if command[:2] == ("docker", "build"):
                seen["recipe"] = (pathlib.Path(command[-1]) / "Dockerfile").read_text()
            if command[:2] == ("docker", "run"):
                seen["test"] = command[-1]
            return "sha256:built"

        with tempfile.TemporaryDirectory() as folder:
            place = pathlib.Path(folder)
            with patch.object(hot, "STATE", place), patch.object(hot, "ETC", place), patch.object(hot, "JOB_LOCK"), patch.object(hot, "save"), patch.object(
                hot, "run", side_effect=run
            ), patch.object(hot, "build_source", return_value="base"), patch.object(environments.reconfigure, "apply") as change:
                environments.worker(request, "nvcr.io/nvidia/pytorch:26.09-py3", [dict(Id="a", Name="/box")], dict(users=list(users), index=3, **lab), job)
        self.assertEqual(job["state"], state)
        if state == "failed":
            return seen
        return seen["recipe"], seen["test"], {key: change.call_args.kwargs[key] for key in ("root_access", "only_passwd")}

    def test_ordinary_users_of_a_laboratory_with_its_own_etc_have_only_passwd(self):
        recipe, test, said = self.image("no", account_layout="shared", account_backend="native_etc")
        # The last step, so that nothing which is installed or copied comes after it.
        self.assertEqual(recipe.splitlines()[-1], "RUN " + environments.ONLY_PASSWD)
        self.assertNotIn("sudoers", recipe)
        self.assertIn('test -u /usr/bin/passwd && ! test -u "$(command -v sudo)"', test)
        self.assertEqual(said, dict(root_access=False, only_passwd=True))

    def test_other_images_keep_their_programs(self):
        for right, lab in [
            ("yes", dict(account_layout="shared", account_backend="native_etc")),
            ("no", dict(account_layout="shared")),
            ("yes", dict(account_layout="shared")),
            ("no", dict()),
            ("yes", dict()),
        ]:
            with self.subTest(right=right, lab=lab):
                recipe, test, said = self.image(right, **lab)
                self.assertNotIn(environments.ONLY_PASSWD, recipe)
                self.assertEqual("sudoers" in recipe, right == "yes")
                self.assertNotIn("test -u", test)
                self.assertEqual(said, dict(root_access=right == "yes", only_passwd=False))

    def test_sudo_stays_with_whoever_has_it(self):
        people = [dict(name="alice", uid=1000), dict(name="bob", uid=1001, root_access=True), dict(name="carol", uid=1002, root_access=False)]
        for users, layout, admins in [
            (people, "shared", ["bob"]),
            ([*people, dict(name="dave", uid=1003, root_access=True)], "shared", ["bob", "dave"]),
            # Nobody has it yet: the page has named the first account.
            (people[::2], "shared", ["alice"]),
            # In a container of its own every account gets it, whatever was recorded about another one.
            (people, "separate", ["alice"]),
        ]:
            with self.subTest(admins=admins, layout=layout):
                recipe = self.image("yes", users, account_layout=layout)[0]
                self.assertEqual(re.findall(r"'(\w+) ALL=\(ALL\) NOPASSWD:ALL'", recipe), admins)
        # Such a name goes into a command, so nothing is built with one that could end it.
        people[1].update(name="b'ob")
        with self.assertLogs(level="ERROR"):
            self.assertEqual(self.image("yes", people, "failed", account_layout="shared"), {})

    def test_everybody_can_read_the_login_settings(self):
        """The service writes files that only root may read, and an image takes over the rights of what is copied into it."""
        for lab in (dict(account_layout="shared", account_backend="native_etc"), dict()):
            recipe = self.image("no", **lab)[0]
            self.assertLess(recipe.index("COPY research.sh /etc/profile.d/research.sh"), recipe.index("chmod 644 /etc/profile.d/research.sh"))

    def test_the_command_leaves_the_bit_to_passwd_alone(self):
        programs = {
            "usr/bin/passwd": 0o4755,
            "usr/bin/sudo": 0o4755,
            "usr/bin/su": 0o4755,
            "usr/sbin/unix_chkpwd": 0o2755,
            "usr/bin/ls": 0o755,
            "opt/a tool/passwd": 0o6755,
        }
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            for name, mode in programs.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).touch()
                (root / name).chmod(mode)
            (root / "opt").chmod(0o2775)
            command = environments.ONLY_PASSWD.replace("find / ", f"find {root} ").replace("/usr/bin/passwd", f"{root}/usr/bin/passwd")
            subprocess.run(["sh", "-c", command], check=True)
            after = {name: (root / name).stat().st_mode & 0o7777 for name in programs}
            self.assertEqual(after, dict.fromkeys(programs, 0o755) | {"usr/bin/passwd": 0o4755})
            self.assertEqual((root / "opt").stat().st_mode & 0o7777, 0o2775)


class ImageSources(unittest.TestCase):
    def test_only_matching_official_bases_are_default_choices(self):
        lab = {"title": "Lab", "users": [{"image": "sha256:lab", "container": "lab-user"}]}
        images = [{"Id": "sha256:lab", "RepoTags": ["custom:1"], "RootFS": {"Layers": ["a", "b", "c"]}}]
        bases = [
            {"RepoTags": ["nvidia/cuda:12.4.1-base-ubuntu22.04"], "RootFS": {"Layers": ["a", "b"]}},
            {"RepoTags": ["nvidia/cuda:other"], "RootFS": {"Layers": ["x"]}},
        ]
        with patch.object(lifecycle.hotops, "catalog", return_value={"labs": [lab]}), patch.object(
            lifecycle, "run", side_effect=[json.dumps(images), "nvidia/cuda:12.4.1-base-ubuntu22.04\nnvidia/cuda:other\ncustom:1", json.dumps(bases)]
        ):
            result = lifecycle.sources()
        self.assertEqual(len(result["bases"]), 1)
        self.assertEqual(result["bases"][0]["provider"], "cuda")
        self.assertEqual(result["registered"][0]["source"], "lab-user")
        self.assertEqual(result["registered"][0]["label"], "custom:1")

    def test_empty_catalog_has_no_invented_base(self):
        with patch.object(lifecycle.hotops, "catalog", return_value={"labs": []}), patch.object(lifecycle, "run", return_value=""):
            self.assertEqual(lifecycle.sources(), {"registered": [], "bases": []})
