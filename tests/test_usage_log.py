import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import history_store, hotops, storage_usage, telemetry, usage_log


def account(ts, lab="lab", user="u", identity="id", cpu=100.0, memory=2**30, rx=0, read=0, gpu_mib=None, running=True):
    return dict(
        lab=lab,
        user=user,
        container=lab + "-" + user,
        identity=identity,
        started="one",
        running=running,
        cpu=cpu,
        memory="1GiB / 2GiB",
        memory_bytes=memory,
        io=dict(read=read, write=read // 2),
        network=dict(rx=rx, tx=rx // 4, rx_packets=0, tx_packets=0, errors=0, drops=0),
        rates=None,
        processes=[],
        gpu_usage=[]
        if gpu_mib is None
        else [dict(index=0, status="ok", memory_mib=gpu_mib, sm_max_percent=10, process_count=1 if gpu_mib else 0)],
    )


def sample(ts, accounts, shared=None, disks=None):
    return dict(
        ts=ts,
        load=1,
        memory_used=100,
        memory_total=1000,
        cpu_util=1,
        gpus=[dict(util=1)],
        accounts=accounts,
        shared_totals=shared or {},
        disks=disks or [],
    )


def find(summary, lab, user):
    return next(e for e in summary["subjects"] if (e["lab"], e["user"]) == (lab, user))


class UsageSummaryTests(unittest.TestCase):
    def test_docker_size_text(self):
        self.assertEqual(usage_log.size("1.5GiB / 2TiB"), 1.5 * 2**30)
        self.assertEqual(usage_log.counters("1.23GB / 456MB"), dict(read=1.23e9, write=4.56e8))
        self.assertEqual(usage_log.counters("0B / 0B"), dict(read=0, write=0))
        self.assertIsNone(usage_log.counters(""))
        self.assertIsNone(usage_log.size("N/A"))

    def test_levels_counters_and_peaks(self):
        samples = [
            sample(0, [account(0, cpu=50, rx=0, read=0, gpu_mib=0)]),
            sample(60, [account(60, cpu=100, rx=6000, read=600, gpu_mib=1000)]),
            sample(120, [account(120, cpu=300, memory=3 * 2**30, rx=6600, read=1800, gpu_mib=0)]),
        ]
        r = find(usage_log.summarize(samples), "lab", "u")
        self.assertEqual(r["seconds"], 120)
        self.assertEqual(r["cpu_sum"], 100 * 60 + 300 * 60)
        self.assertEqual((r["cpu_peak"], r["cpu_peak_ts"]), (300, 120))
        self.assertEqual((r["memory_peak"], r["memory_peak_ts"]), (3 * 2**30, 120))
        self.assertEqual((r["rx"], r["tx"]), (6600, 1650))
        self.assertEqual((r["network_peak"], r["network_peak_ts"]), ((6000 + 1500) / 60, 60))
        self.assertEqual((r["read"], r["write"]), (1800, 900))
        self.assertEqual(r["gpu_busy"], 60)
        self.assertEqual((r["gpu_sum"], r["gpu_s"], r["gpu_peak"]), (60000, 120, 1000))

    def test_restart_reset_and_gap(self):
        samples = [
            sample(0, [account(0, rx=1000)]),
            # Container recreated: its counters restart and must not count.
            sample(60, [account(60, identity="new", rx=10)]),
            # Counter went backwards without a new identity: also not counted.
            sample(120, [account(120, identity="new", rx=5)]),
            sample(180, [account(180, identity="new", rx=105)]),
            # Collection gap: levels are not integrated, cumulative counters still are.
            sample(1180, [account(1180, identity="new", rx=1105)]),
        ]
        r = find(usage_log.summarize(samples), "lab", "u")
        self.assertEqual(r["rx"], 100 + 1000)
        self.assertEqual(r["seconds"], 180)
        self.assertEqual(r["network_peak_ts"], 180)

    def test_stopped_account_adds_nothing(self):
        samples = [sample(0, [account(0, running=False)]), sample(60, [account(60, running=False, rx=500)])]
        r = find(usage_log.summarize(samples), "lab", "u")
        self.assertEqual((r["seconds"], r["rx"], r["cpu_sum"]), (0, 0, 0))

    def test_shared_container_is_not_split_or_counted_twice(self):
        def at(ts, rx):
            container = account(ts, lab="s", user="alice", rx=rx, memory=10 * 2**30)
            members = []
            for name, rss, gpu_mib in (("alice", 2**30, 500), ("bob", 3 * 2**30, 0)):
                m = account(ts, lab="s", user=name, gpu_mib=gpu_mib)
                m.update(scope="shared_container", container="s-alice", cpu=None, memory=None, memory_bytes=None, io=None, network=None, memory_rss=rss)
                members.append(m)
            return sample(ts, members, shared=dict(s=container))

        summary = usage_log.summarize([at(0, 0), at(60, 600)])
        box = find(summary, "s", "")
        self.assertEqual(box["scope"], "shared_container")
        self.assertEqual(box["rx"], 600)
        self.assertEqual(box["memory_sum"], 10 * 2**30 * 60)
        bob = find(summary, "s", "bob")
        self.assertEqual(bob["scope"], "shared_member")
        self.assertEqual((bob["rx"], bob["cpu_sum"]), (0, 0))
        self.assertEqual(bob["memory_sum"], 3 * 2**30 * 60)
        self.assertEqual(find(summary, "s", "alice")["gpu_sum"], 500 * 60)
        lab = usage_log.report(summary, 0, 60)["labs"][0]
        self.assertEqual(lab["memory_sum"], 10 * 2**30 * 60)
        self.assertEqual(lab["rx"], 600)
        self.assertEqual(lab["gpu_sum"], 500 * 60)

    def test_merged_buckets_equal_one_summary(self):
        samples = [
            sample(ts, [account(ts, cpu=ts % 7 * 10, rx=ts * 10, read=ts * 3, gpu_mib=ts % 3 * 100)])
            for ts in range(0, 1860, 60)
        ]
        whole = find(usage_log.summarize(samples), "lab", "u")
        groups = []
        for start in (0, 900, 1800):
            bucket = [s for s in samples if start <= s["ts"] < start + 900]
            prior = [s for s in samples if s["ts"] < start][-1:]
            groups.append(usage_log.summarize(prior + bucket))
        merged = find(usage_log.merge(groups), "lab", "u")
        for key in usage_log.FIELDS:
            self.assertEqual(merged[key], whole[key], key)
        for name in usage_log.PEAKS:
            self.assertEqual(merged[name + "_peak"], whole[name + "_peak"], name)

    def test_storage_keeps_first_and_last_scan(self):
        def at(ts, scanned, size):
            disk = dict(lab="lab", used=size * 2, capacity=10**12, scanned_at=scanned, accounts=dict(u=size))
            return sample(ts, [account(ts)], disks=[disk])

        summary = usage_log.summarize([at(0, 10, 100), at(60, 10, 100), at(120, 100, 250)])
        report = usage_log.report(summary, 0, 120)
        row = report["subjects"][0]
        self.assertEqual((row["storage_first"], row["storage_last"], row["storage_change"]), (100, 250, 150))
        self.assertEqual(report["labs"][0]["storage_change"], 300)
        self.assertEqual(report["labs"][0]["accounts_storage"], 250)

    def test_old_samples_without_exact_counters(self):
        old = account(0)
        del old["memory_bytes"], old["io"]
        old.update(memory="2GiB / 8GiB", block_io="1GB / 1GB")
        new = dict(old, block_io="3GB / 2GB")
        r = find(usage_log.summarize([sample(0, [old]), sample(60, [new])]), "lab", "u")
        self.assertEqual(r["memory_sum"], 2 * 2**30 * 60)
        self.assertEqual((r["read"], r["write"]), (2e9, 1e9))


class UsageStorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = patch.object(hotops, "STATE", pathlib.Path(self.tmp.name))
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def insert(self, c, ts):
        c.execute(
            "INSERT INTO samples VALUES(?,?)",
            (ts, json.dumps(sample(ts, [account(ts, rx=ts * 100, cpu=100)]))),
        )

    def test_buckets_backfill_query_and_expiry(self):
        with telemetry.database() as c:
            for ts in range(0, 2700, 60):
                self.insert(c, ts)
            # An archive written before usage totals existed.
            history_store.maintain(c, 2700, telemetry.network_summary)
            self.assertEqual(c.execute("SELECT count(*) FROM usage_rollups").fetchone()[0], 0)
            history_store.maintain(c, 2700, telemetry.network_summary, usage_log)
            self.assertEqual(c.execute("SELECT count(*) FROM usage_rollups").fetchone()[0], 3)
            result = history_store.query(c, 0, 2700, telemetry.network_summary, usage_log)
            whole = find(usage_log.summarize([json.loads(r[0]) for r in c.execute("SELECT payload FROM samples ORDER BY ts")]), "lab", "u")
            got = find(result["usage"], "lab", "u")
            self.assertEqual(got["rx"], whole["rx"])
            self.assertEqual(got["seconds"], whole["seconds"])
            self.assertTrue(result["usage"]["complete"])
            history_store.maintain(c, 200 * 86400, telemetry.network_summary, usage_log)
            self.assertEqual(c.execute("SELECT count(*) FROM usage_rollups").fetchone()[0], 0)

    def test_long_window_uses_archives_without_double_counting(self):
        with telemetry.database() as c:
            for ts in range(0, 4 * 86400, 900):
                self.insert(c, ts)
                self.insert(c, ts + 60)
            for _ in range(200):
                history_store.maintain(c, 4 * 86400, telemetry.network_summary, usage_log)
            result = history_store.query(c, 0, 4 * 86400, telemetry.network_summary, usage_log)
            whole = find(usage_log.summarize([json.loads(r[0]) for r in c.execute("SELECT payload FROM samples ORDER BY ts")]), "lab", "u")
            got = find(result["usage"], "lab", "u")
            self.assertTrue(result["archive"])
            self.assertEqual(got["rx"], whole["rx"])

    def test_cgroup_counters(self):
        base = pathlib.Path(self.tmp.name)
        (base / "proc/42").mkdir(parents=True)
        (base / "proc/42/cgroup").write_text("0::/system.slice/docker-abc.scope\n")
        group = base / "cg/system.slice/docker-abc.scope"
        group.mkdir(parents=True)
        (group / "memory.current").write_text("1000\n")
        (group / "memory.stat").write_text("anon 600\ninactive_file 300\n")
        (group / "io.stat").write_text("8:0 rbytes=10 wbytes=20 rios=1 wios=2\n8:16 rbytes=5 wbytes=0\n")
        self.assertEqual(
            telemetry.cgroup(42, base / "proc", base / "cg"),
            dict(memory=700, read=15, write=20),
        )
        (base / "proc/42/cgroup").write_text("0::/../escape\n")
        self.assertIsNone(telemetry.cgroup(42, base / "proc", base / "cg"))
        self.assertIsNone(telemetry.cgroup(43, base / "proc", base / "cg"))

    def test_member_memory_by_uid(self):
        users = [dict(name="alice", uid=1001), dict(name="bob", uid=1002), dict(name="nouid")]
        with patch.object(hotops, "run", return_value="UID RSS\n1001 2048\n1001 1024\n0 999\n"):
            self.assertEqual(telemetry.member_memory("box", users), dict(alice=3072 * 1024, bob=0))

    def test_cached_folder_sizes_and_refresh_choice(self):
        roots = {}
        for lab in ("a", "b"):
            root = pathlib.Path(self.tmp.name) / ("vol-" + lab)
            root.mkdir()
            roots[lab] = root
        config = dict(labs={lab: dict(storage=str(root), users=[dict(name="u")]) for lab, root in roots.items()})
        cache = storage_usage.cache_path(str(roots["a"].resolve()))
        cache.write_text(json.dumps(dict(scanned_at=time.time(), partial=False, nodes=dict(u=dict(bytes=123, directory=True)))))
        self.assertEqual(storage_usage.cached_accounts(config["labs"]["a"])["accounts"], dict(u=123))
        self.assertIsNone(storage_usage.cached_accounts(config["labs"]["b"]))
        with patch.object(storage_usage.os.path, "ismount", return_value=True), patch.object(storage_usage, "get") as get:
            self.assertEqual(storage_usage.refresh_stalest(config), "b")
            get.assert_called_once_with(dict(lab="b"))


class UsageCsvTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as folder:
            config = pathlib.Path(folder) / "web.json"
            config.write_text(json.dumps({"secret": "test-usage-only"}))
            with patch.dict(os.environ, {"H200_WEB_CONFIG": str(config)}):
                spec = importlib.util.spec_from_file_location("usage_web", ROOT / "app/web.py")
                cls.web = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(cls.web)
        cls.web.app.testing = True

    def test_csv_lists_accounts_and_lab_totals(self):
        summary = usage_log.summarize(
            [
                sample(0, [account(0, user="=cmd", rx=0)]),
                sample(60, [account(60, user="=cmd", rx=4000)]),
            ]
        )
        usage = usage_log.report(summary, 0, 60)

        def call(req):
            if req["action"] == "linux_session":
                return {"username": "review"}
            self.assertEqual((req["action"], req["hours"]), ("telemetry", "24"))
            return dict(usage=usage, latest=dict(disks=[dict(lab="lab", title="Lab A")]))

        with patch.object(self.web, "call", side_effect=call):
            client = self.web.app.test_client()
            with client.session_transaction() as s:
                s.update(linux_token="t", username="review", csrf="c", language="ko")
            response = client.get("/api/telemetry/usage.csv?hours=24")
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment", response.headers["Content-Disposition"])
        text = response.get_data(as_text=True)
        self.assertTrue(text.startswith("﻿연구실,계정,"))
        lines = text.strip().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[1].startswith("Lab A,'=cmd,개별 컨테이너,"))
        self.assertIn(",4000,1000,", lines[1])
        self.assertTrue(lines[2].startswith("Lab A,연구실 합계,연구실 합계,"))


if __name__ == "__main__":
    unittest.main()
