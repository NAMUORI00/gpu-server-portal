import pathlib, sys, tempfile, unittest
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
        with self.assertRaises(ValueError):
            accounts.validate(
                {"new_user": "student", "password": "test-value-only"},
                {"labs": {"a": {"users": [{"name": "student"}]}}},
                {"storage": "/data"},
            )

    def test_missing_mount_rejected(self):
        with patch.object(accounts.os.path, "ismount", return_value=False):
            with self.assertRaises(ValueError):
                accounts.validate(
                    {"new_user": "student", "password": "test-value-only"},
                    {"labs": {}},
                    {"storage": "/data"},
                )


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
