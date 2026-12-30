import os, pathlib, sys, tempfile, json, unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app"))
import hotops


class HotControlTests(unittest.TestCase):
    def test_protected_lab_has_no_docker_command(self):
        with (
            patch.object(
                hotops, "cfg", return_value={"labs": {"prod": {}}, "write_labs": []}
            ),
            patch.object(hotops, "run") as run,
        ):
            with self.assertRaises(PermissionError):
                hotops.authorize({"lab": "prod"})
            run.assert_not_called()

    def test_all_gpu_request_rejected(self):
        c = {
            "labs": {"test": {"prefix": "x-", "users": [{"name": "u"}]}},
            "write_labs": ["test"],
            "write_gpus": ["g0"],
        }
        with (
            patch.object(hotops, "cfg", return_value=c),
            patch.object(
                hotops,
                "obj",
                return_value={"HostConfig": {"DeviceRequests": [{"Count": -1}]}},
            ),
        ):
            with self.assertRaises(PermissionError):
                hotops.authorize(dict(lab="test", user="u", confirm="test"))

    def test_readonly_account_cannot_be_modified(self):
        with (
            patch.object(
                hotops,
                "authorize",
                return_value=({}, {}, {}, {"HostConfig": {"ReadonlyRootfs": True}}),
            ),
            patch.object(hotops, "run") as run,
        ):
            with self.assertRaises(ValueError):
                hotops.dispatch(dict(action="adduser"))
            run.assert_not_called()

    def test_the_most_that_the_page_offers_is_accepted(self):
        """broker.snapshot rounds the memory of the server; so does the check of a limit."""
        for amount, most in [(2015.62, 2016), (2016.45, 2016)]:
            with patch.object(hotops.pathlib.Path, "read_text", return_value="MemTotal: %d kB\n" % (amount * 1048576)):
                self.assertEqual(hotops._parse_resource_bounds(dict(cpu=0, ram=most)), (0, most))
                with self.assertRaises(ValueError):
                    hotops._parse_resource_bounds(dict(cpu=0, ram=most + 1))

    def test_a_container_with_all_gpus_is_refused_in_words(self):
        """Docker writes "DeviceIDs": null for a container that was started with --gpus all."""
        request = dict(id="new-lab", container="box", storage="/srv/box", username="alice", port="2222")
        everything = {"HostConfig": {"DeviceRequests": [{"Count": -1, "DeviceIDs": None}]}}
        with (
            patch.object(hotops, "cfg", return_value={"labs": {}}),
            patch.object(hotops, "catalog", return_value={"available": [dict(name="box", mounts=["/srv/box"])]}),
            patch.object(hotops, "obj", return_value=everything),
            patch.object(hotops, "run", return_value="0, GPU-0\n1, GPU-1"),
            patch.object(hotops, "save") as save,
        ):
            with self.assertRaisesRegex(ValueError, "단일 GPU"):
                hotops.register(request)
            save.assert_not_called()

    def test_work_of_one_lab_does_not_push_that_of_another_off_the_list(self):
        with tempfile.TemporaryDirectory() as folder:
            state = pathlib.Path(folder)
            (state / "jobs").mkdir()
            (state / "maintenance").mkdir()
            for n in range(40):
                lab = "alpha" if n == 0 else "beta"
                for kind in ("jobs", "maintenance"):
                    path = state / kind / ("%02d.json" % n)
                    path.write_text(json.dumps(dict(id=str(n), lab=lab, user="all", state="complete", time="2026-01-01 00:00:%02d" % n)))
                    os.utime(path, (1000 + n, 1000 + n))
            # A file that was not written to its end takes nothing else with it.
            for kind in ("jobs", "maintenance"):
                (state / kind / "damaged.json").write_text('{"id": "9')
            with patch.object(hotops, "STATE", state), patch.object(hotops, "cfg", return_value={"labs": {}}), patch.object(hotops, "run", return_value=""):
                found = hotops.catalog()
            for kind in ("jobs", "maintenance"):
                self.assertEqual([row["lab"] for row in found[kind]], ["beta"] * 39 + ["alpha"])

    def test_the_list_says_who_gets_sudo(self):
        users = [dict(name="alice", container="box"), dict(name="bob", container="box", root_access=True)]
        lab = dict(title="Alpha", prefix="", account_layout="shared", users=users)
        with tempfile.TemporaryDirectory() as folder, patch.object(hotops, "STATE", pathlib.Path(folder)), patch.object(hotops, "cfg", return_value={"labs": {"alpha": lab}, "write_labs": []}), patch.object(hotops, "run", return_value=""):
            self.assertEqual(hotops.catalog()["labs"][0]["administrators"], ["bob"])

    def test_what_was_saved_is_in_the_next_answer(self):
        import broker

        with patch.dict(broker.CACHE, {"value": "before", "time": 1e12}), patch.object(hotops, "dispatch", return_value={"message": ""}), patch.object(broker, "audit"):
            self.assertTrue(broker.process_request(dict(action="account_metadata", lab="a", user="b"))["ok"])
            self.assertEqual(broker.CACHE, {})

    def test_running_memory_reduction_rejected(self):
        obj = {"HostConfig": {"Memory": 8 * 1073741824}, "State": {"Running": True}}
        with (
            patch.object(hotops, "authorize", return_value=({}, {}, {}, obj)),
            patch.object(hotops, "run") as run,
        ):
            with self.assertRaises(ValueError):
                hotops.dispatch(dict(action="resources", cpu=2, ram=4))
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
