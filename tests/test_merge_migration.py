import copy
import pathlib
import sys
import unittest
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app"))
import merge_migration as migration
import hotops


class MergeMigrationTests(unittest.TestCase):
    def test_legacy_shadow_only_mount_reads_other_databases_from_container(self):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            etc = root / "123/root/etc"
            etc.mkdir(parents=True)
            for key in ("passwd", "group", "shadow", "gshadow"):
                (etc / key).write_text("image-" + key)
            shadow = root / "bound-shadow"
            shadow.write_text("current-passwords")
            obj = {
                "State": {"Pid": 123},
                "Mounts": [{"Destination": "/etc/shadow", "Source": str(shadow)}],
            }
            result = migration.read_databases(obj, root)
            self.assertEqual(result["shadow"], "current-passwords")
            self.assertEqual(result["passwd"], "image-passwd")
            self.assertEqual(result["gshadow"], "image-gshadow")

    def fixture(self):
        users = [dict(name="alpha", uid=12001), dict(name="beta", uid=12002)]
        sources = {}
        for u in users:
            n, uid = u["name"], u["uid"]
            sources[n] = {
                "passwd": f"root:x:0:0:root:/root:/bin/bash\n{n}:x:{uid}:{uid}::/home/{n}:/bin/bash\n",
                "shadow": f"root:LOCK:0::::::\n{n}:HASH-{n}:20:0:99999:7:::\n",
                "group": f"root:x:0:\n{n}:x:{uid}:\norvia-research:x:60001:{n}\n",
                "gshadow": f"root:*::\n{n}:!::\norvia-research:!::{n}\n",
            }
        return users, sources

    def test_preserves_both_passwords_uids_and_shared_membership(self):
        users, sources = self.fixture()
        result = migration.merge_databases(sources, users, 60001)
        for u in users:
            self.assertIn(f"{u['name']}:HASH-{u['name']}:", result["shadow"])
            self.assertIn(f"{u['name']}:x:{u['uid']}:", result["passwd"])
        self.assertIn("orvia-research:x:60001:alpha,beta", result["group"])
        self.assertIn("root:!:", result["shadow"])

    def test_conflicting_system_accounts_rejected(self):
        users, sources = self.fixture()
        sources["beta"]["passwd"] = sources["beta"]["passwd"].replace(
            "root:x:0:0:root", "root:x:0:0:changed"
        )
        with self.assertRaises(ValueError):
            migration.merge_databases(sources, users, 60001)

    def test_duplicate_uid_rejected(self):
        users, sources = self.fixture()
        users[1]["uid"] = 12001
        sources["beta"]["passwd"] = sources["beta"]["passwd"].replace("12002", "12001")
        with self.assertRaises(ValueError):
            migration.merge_databases(sources, users, 60001)

    def test_missing_password_rejected(self):
        users, sources = self.fixture()
        sources["beta"]["shadow"] = "root:LOCK:0::::::\n"
        with self.assertRaises(ValueError):
            migration.merge_databases(sources, users, 60001)

    def test_the_new_container_does_not_depend_on_the_account_it_is_made_from(self):
        """Each of its accounts can be deleted later, also the one whose container was the model."""
        users, sources = self.fixture()
        made, job = {}, dict(id="job")
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            for place in (".admin", "jobs"):
                (root / place).mkdir()
            boxes = {u["name"]: dict(Id=u["name"], Name="/" + u["name"], Mounts=[]) for u in users}
            checked = (dict(), dict(storage=folder, users=users), users[0], boxes["alpha"], boxes)

            def check(request):
                if made:
                    made["start"] = (root / ".admin/shared/entrypoint.sh").read_text()
                    raise ValueError("enough")
                return checked

            def payload(source):
                made.update(HostConfig={}, WorkingDir="/home/alpha")
                return made

            with (
                patch.object(migration, "validate", check), patch.object(migration, "read_databases", lambda box: sources[box["Id"]]), patch.object(migration.maintenance, "create_payload", payload),
                patch.object(hotops, "STATE", root), patch.object(hotops, "JOB_LOCK"), self.assertLogs(level="ERROR"),
            ):
                migration.worker(dict(lab="alpha"), job)
        self.assertEqual((job["state"], job["message"], made["WorkingDir"]), ("failed", "enough", "/"))
        self.assertIn("AllowGroups orvia-research", made["start"])
        self.assertNotIn("$RESEARCH_USER", made["start"])

    def test_shared_action_uses_guarded_merge(self):
        with patch.object(migration, "submit", return_value={"ok": True}) as submit:
            self.assertEqual(hotops.dispatch({"action": "lab_share"}), {"ok": True})
            submit.assert_called_once()
