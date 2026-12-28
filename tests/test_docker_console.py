import pathlib
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app"))
import docker_console as dc


class DockerObservationTests(unittest.TestCase):
    def setUp(self):
        self.cid = "a" * 64
        self.gpus = [dict(index=0, uuid="GPU-A"), dict(index=1, uuid="GPU-B")]
        self.obj = {"Id": self.cid, "Config": {"Image": "service:1"}, "State": {"Status": "running", "Running": True},
                    "HostConfig": {"DeviceRequests": [{"Capabilities": [["gpu"]], "DeviceIDs": ["0"]}]}}

    def inventory(self, samples):
        with patch.object(dc, "gpu_processes", return_value=samples), patch.object(dc.gpu_usage, "identity", return_value=(self.cid, 1000, "1")):
            return dc.inventory({"external": self.obj}, {"labs": {}}, self.gpus)

    def test_idle_connection_is_visible_without_attributing_device_load(self):
        row, = self.inventory({})
        self.assertEqual(row["gpus"], [0])
        self.assertFalse(self.gpus[0]["external_containers"][0]["active"])

    def test_observed_work_on_device_without_explicit_request(self):
        row, = self.inventory({(1, 42): {"mps": False}})
        self.assertEqual(row["gpus"], [0, 1])
        self.assertTrue(self.gpus[1]["external_containers"][0]["active"])

    def test_stopped_container_cannot_claim_gpu_and_host_work_is_unresolved(self):
        self.obj["State"] = {"Status": "exited", "Running": False}
        self.inventory({(0, 42): {"mps": False}})
        self.assertTrue(self.gpus[0]["unresolved_work"])
        self.assertNotIn("external_containers", self.gpus[0])

    def test_failed_sample_keeps_allocation(self):
        with patch.object(dc, "gpu_processes", side_effect=OSError):
            dc.inventory({"external": self.obj}, {"labs": {}}, self.gpus)
        self.assertFalse(self.gpus[0]["gpu_process_sample"])
        self.assertEqual(self.gpus[0]["external_containers"][0]["name"], "external")

    def test_memory_leaves_out_file_cache_like_the_lab_pages(self):
        self.obj["State"]["Pid"] = 42
        stats = '{"CPUPerc": "1%", "MemUsage": "566.8GiB / 1.968TiB"}'
        for exact, shown in ((dict(memory=13 * 2**30), "13GiB / 1.968TiB"), (None, "566.8GiB / 1.968TiB")):
            with patch.object(dc.hotops, "run", side_effect=[stats, OSError]), patch.object(dc.telemetry, "cgroup", return_value=exact):
                self.assertEqual(dc.metrics(self.obj, self.gpus)["stats"]["MemUsage"], shown)

    def test_memory_is_compared_with_the_limit_or_with_the_whole_server(self):
        self.obj.update(Name="/service", RestartCount=0, Mounts=[], NetworkSettings=dict(Ports={}, Networks={}))
        self.obj["State"]["StartedAt"] = "2026-03-02T09:01:02Z"
        self.obj["HostConfig"]["RestartPolicy"] = dict(Name="no")
        status = dict(gpus=self.gpus, memory_total_gib=2016)
        for limit, whole in ((0, 2016), (None, 2016), (8 * 2**30, 8)):
            self.obj["HostConfig"]["Memory"] = limit
            with patch.object(dc, "target", return_value=self.obj), patch.object(dc.hotops, "cfg", return_value=dict(labs={})), patch.object(dc, "metrics", return_value=dict(processes=[])):
                self.assertEqual(dc.detail(self.cid, status)["memory_gib"], whole)

    def test_requests_accept_only_full_docker_ids(self):
        with patch.object(dc.hotops, "obj") as inspect:
            for value in ("--all", "ollama", "a" * 12):
                with self.assertRaises(ValueError):
                    dc.target(value)
            inspect.assert_not_called()
