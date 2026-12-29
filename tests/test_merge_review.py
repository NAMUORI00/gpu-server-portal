import pathlib, sys, unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app"))
import merge_review as m


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.item = {
            "start": "1",
            "exe": "/usr/bin/bash",
            "uid": "10006",
            "ppid": 1,
            "ticks": 1,
            "name": "bash",
        }
        self.approval = {
            "lab": "speech",
            "token": "reviewed",
            "fingerprint": "fp",
            "processes": {"100": self.item},
        }
        self.req = {
            "lab": "speech",
            "review_token": "reviewed",
            "ack_idle_sessions": "yes",
        }
        self.spec = {"gpu": "GPU-a"}

    def test_requires_explicit_review(self):
        with patch.object(m, "load", return_value=None):
            with self.assertRaises(ValueError):
                m.check(self.req, self.spec, {})

    def test_new_research_process_blocks_even_if_gpu_idle(self):
        current = {
            100: self.item,
            101: dict(self.item, exe="/usr/bin/python", name="python"),
        }
        with (
            patch.object(m, "load", return_value=self.approval),
            patch.object(m.reconfigure, "fingerprint", return_value="fp"),
            patch.object(m, "processes", return_value=current),
        ):
            with self.assertRaises(ValueError):
                m.check(self.req, self.spec, {})

    def test_reviewed_idle_session_allowed(self):
        with (
            patch.object(m, "load", return_value=self.approval),
            patch.object(m.reconfigure, "fingerprint", return_value="fp"),
            patch.object(m, "processes", return_value={100: self.item}),
            patch.object(m, "gpu_idle"),
            patch.object(m.time, "sleep"),
        ):
            self.assertEqual(m.check(self.req, self.spec, {})["token"], "reviewed")

    def test_cpu_activity_blocks(self):
        busy = dict(self.item, ticks=10000)
        with (
            patch.object(m, "load", return_value=self.approval),
            patch.object(m.reconfigure, "fingerprint", return_value="fp"),
            patch.object(m, "processes", side_effect=[{100: self.item}, {100: busy}]),
            patch.object(m, "gpu_idle"),
            patch.object(m.time, "sleep"),
        ):
            with self.assertRaises(ValueError):
                m.check(self.req, self.spec, {})

    def test_environment_changes_invalidate_review(self):
        with (
            patch.object(m, "load", return_value=self.approval),
            patch.object(m.reconfigure, "fingerprint", return_value="changed"),
        ):
            with self.assertRaises(ValueError):
                m.check(self.req, self.spec, {})

    def test_gpu_experiment_never_allowed(self):
        with patch.object(m.hotops, "run", return_value="GPU-a, 101, 1000"):
            with self.assertRaises(ValueError):
                m.gpu_idle(self.spec, {101: dict(self.item, name="python")})

    def test_reviewed_gpu_poll_is_read_only(self):
        item = dict(self.item, name="nvidia-smi", exe="/usr/bin/nvidia-smi", ppid=100)
        with patch.object(
            pathlib.Path,
            "read_bytes",
            return_value=b"nvidia-smi\0--query-gpu=utilization.gpu\0--format=csv\0",
        ):
            self.assertTrue(m.reviewed_helper(101, item, self.approval["processes"]))
        with patch.object(
            pathlib.Path, "read_bytes", return_value=b"nvidia-smi\0--gpu-reset\0"
        ):
            self.assertFalse(m.reviewed_helper(101, item, self.approval["processes"]))

    def test_idle_mps_has_memory_and_utilization_limits(self):
        with patch.object(
            m.hotops, "run", side_effect=["GPU-a, 100, 58", "GPU-a, 0, 67"]
        ):
            m.gpu_idle(self.spec, {100: dict(self.item, name="nvidia-cuda-mps")})
        with patch.object(
            m.hotops, "run", side_effect=["GPU-a, 100, 58", "GPU-a, 1, 67"]
        ):
            with self.assertRaises(ValueError):
                m.gpu_idle(self.spec, {100: dict(self.item, name="nvidia-cuda-mps")})
