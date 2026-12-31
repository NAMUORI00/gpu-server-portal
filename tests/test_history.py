import json
import pathlib
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app"))
import telemetry, history_store, hotops


def sample(ts, value):
    return dict(
        ts=ts,
        load=1,
        memory_used=100,
        memory_total=1000,
        cpu_util=value,
        gpus=[dict(util=value)],
        disks=[],
        accounts=[
            dict(
                lab="lab",
                user="u",
                container="c",
                identity="id",
                started="one",
                running=True,
                cpu=value,
                rates=dict(rx=1, tx=2),
                processes=[],
                network=dict(
                    rx=value,
                    tx=value * 2,
                    rx_packets=value,
                    tx_packets=value,
                    errors=0,
                    drops=0,
                ),
            )
        ],
    )


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = patch.object(hotops, "STATE", pathlib.Path(self.tmp.name))
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def insert(self, c, ts, value):
        c.execute(
            "INSERT INTO samples VALUES(?,?)", (ts, json.dumps(sample(ts, value)))
        )

    def test_what_was_done_in_a_container_is_among_the_alerts(self):
        found = [("carol", "account_found", "lab"), ("dave", "account_gone", "lab")]
        telemetry.note(found)
        with telemetry.database() as c:
            told = history_store.alerts(c, 0, 2**40)["events"]
        self.assertEqual({(name, e["kind"], e["lab"]) for e in told for name in e["subjects"]}, set(found))
        # A database that is locked or broken does not keep the list from being brought in line.
        with patch.object(telemetry, "database", side_effect=sqlite3.OperationalError("locked")), self.assertLogs(level="WARNING"):
            telemetry.note(found)

    def test_measuring_goes_on_when_the_accounts_cannot_be_followed(self):
        class Enough(BaseException):
            pass

        with (
            patch.object(telemetry.container_accounts, "follow", side_effect=RuntimeError("test")), patch.object(telemetry, "sample", return_value=sample(60, 1)),
            patch.object(telemetry, "pause", side_effect=Enough), patch.object(telemetry.storage_usage, "refresh_stalest"), patch.object(hotops, "cfg", return_value={}),
            self.assertLogs(level="ERROR") as log,
        ):
            self.assertRaises(Enough, telemetry.collect_forever)
        self.assertEqual(len(log.output), 1)
        with telemetry.database() as c:
            self.assertEqual(c.execute("SELECT ts FROM samples").fetchall(), [(60,)])

    def test_archive_preserves_totals_at_raw_boundary(self):
        with telemetry.database() as c:
            for ts in (0, 60, 840, 900, 960):
                self.insert(c, ts, ts)
            history_store.maintain(c, 1800, telemetry.network_summary)
            expected = telemetry.network_summary(
                [sample(ts, ts) for ts in (0, 60, 840, 900, 960)]
            )[0]
            c.execute("DELETE FROM samples WHERE ts<840")
            with patch.object(history_store.time, "time", return_value=1000000):
                result = history_store.query(c, 0, 1800, telemetry.network_summary)
            self.assertEqual(result["network_usage"][0]["rx"], expected["rx"])
            self.assertEqual(result["network_usage"][0]["seconds"], expected["seconds"])
            self.assertTrue(result["archive"])

    def test_bounded_rollup_and_retention(self):
        with telemetry.database() as c:
            for ts in range(0, 9000, 900):
                self.insert(c, ts, ts)
            history_store.maintain(c, 10000, telemetry.network_summary)
            self.assertEqual(c.execute("SELECT count(*) FROM rollups").fetchone()[0], 4)
            self.assertEqual(
                c.execute("SELECT count(*) FROM samples").fetchone()[0], 10
            )
            for _ in range(3):
                history_store.maintain(c, 10 * 86400, telemetry.network_summary)
            self.assertEqual(c.execute("SELECT count(*) FROM samples").fetchone()[0], 1)
            history_store.settings(c, dict(raw_days=1, archive_days=30))
            history_store.maintain(c, 40 * 86400, telemetry.network_summary)
            self.assertEqual(c.execute("SELECT count(*) FROM rollups").fetchone()[0], 0)

    def test_summary_average_max_and_event_date_bounds(self):
        with telemetry.database() as c:
            self.insert(c, 60, 10)
            self.insert(c, 120, 30)
            c.execute("INSERT INTO events VALUES(?,?,?,?)", (60, "u", "started", "lab"))
            c.execute(
                "INSERT INTO events VALUES(?,?,?,?)", (2000, "u", "stopped", "lab")
            )
            history_store.maintain(c, 900, telemetry.network_summary)
            payload = json.loads(c.execute("SELECT payload FROM rollups").fetchone()[0])
            self.assertEqual(payload["point"]["cpu_util"], 20)
            self.assertEqual(payload["point"]["peak"]["cpu_util"], 30)
            self.assertEqual(history_store.alerts(c, 0, 900)["total"], 1)

    def test_alerts_tell_one_event_once_and_can_be_narrowed_and_paged(self):
        with telemetry.database() as c:
            rows = [(60, name, "stopped", "box") for name in ("alice", "bob", "carol")]
            rows += [(60, "Own Lab", "storage_high", "own"), (120, "alice", "started", "box"), (999, "x", "stopped", "box")]
            c.executemany("INSERT INTO events VALUES(?,?,?,?)", rows)
            found = history_store.alerts(c, 0, 999)
            self.assertEqual(
                [(e["ts"], e["kind"], e["lab"], sorted(e["subjects"])) for e in found["events"]],
                [
                    (120, "started", "box", ["alice"]),
                    (60, "stopped", "box", ["alice", "bob", "carol"]),
                    (60, "storage_high", "own", ["Own Lab"]),
                ],
            )
            self.assertEqual((found["total"], found["page"], found["pages"]), (3, 1, 1))
            self.assertEqual(history_store.alerts(c, 0, 999, "own")["total"], 1)
            self.assertEqual(history_store.alerts(c, 0, 60)["events"], [])
            with patch.object(history_store, "PAGE", 2):
                last = history_store.alerts(c, 0, 999, page=9)
            self.assertEqual((last["page"], last["pages"], [e["lab"] for e in last["events"]]), (2, 2, ["own"]))

    def test_recent_minutes_are_one_list_per_line(self):
        gib, on = 2**30, dict(running=True)
        first = dict(
            ts=60, cpu_util=12.34, memory_used=3 * gib, gpus=[dict(index=0, util=50, used=2048)],
            disks=[dict(lab="own", mounted=False)],
            # Two containers of one lab are added up. The members of a shared one say nothing about its total.
            accounts=[dict(on, lab="own", cpu=150, memory_used=gib, rates=dict(rx=10, tx=2.4)), dict(on, lab="own", cpu=None, memory_used=gib, rates=dict(rx=1, tx=0)), dict(on, lab="box", cpu=None, memory_used=9 * gib, sockets=dict(rx=5, tx=5, rates=dict(rx=5, tx=5)))],
            shared_totals=dict(box=dict(on, cpu=250, memory_used=2 * gib, rates=dict(rx=70, tx=30))),
        )
        # The next minute the first lab could not be measured, nor the CPU of the server, and a second GPU has come.
        second = dict(
            first, ts=120, cpu_util=None, gpus=first["gpus"] + [dict(index=1, util=0, used=0)],
            accounts=[dict(on, lab="own", cpu=None, memory_used=None)], disks=[dict(lab="own", mounted=True), dict(lab="box", mounted=False), dict(lab="old")],
        )
        # Then both are switched off, which is not the same: they use nothing.
        off = dict(running=False, cpu=None, memory_used=None, rates=None)
        third = dict(second, ts=150, accounts=[dict(off, lab="own")], shared_totals=dict(box=off))
        with telemetry.database() as c:
            c.executemany("INSERT INTO samples VALUES(?,?)", [(d["ts"], json.dumps(d)) for d in (first, second, third, dict(first, ts=180))])
            found = history_store.recent(c, 60, 180)
        self.assertEqual(
            found["lines"],
            {
                "ts": [60, 120, 150],
                "cpu": [12.3, None, None],
                "memory": [3, 3, 3],
                "gpu-0": [50, 50, 50], "held-0": [2, 2, 2],
                "gpu-1": [None, 0, 0], "held-1": [None, 0, 0],
                "cpu-own": [1.5, None, 0], "memory-own": [2, None, 0], "network-own": [13, None, 0],
                "cpu-box": [2.5, 2.5, 0], "memory-box": [2, 2, 0], "network-box": [100, 100, 0],
            },
        )
        # Which disks are gone is what the last minute says.
        self.assertEqual(found["unmounted"], ["box"])

    def test_only_one_and_six_hours_are_live(self):
        with patch.object(history_store, "recent", side_effect=lambda c, since, until: until - since) as asked:
            self.assertEqual([round(telemetry.live(hours) / 3600) for hours in ("1", 6)], [1, 6])
        for wrong in ("2", "168", "", "one"):
            with self.assertRaises(ValueError):
                telemetry.live(wrong)

    def test_a_period_is_at_most_31_days_and_may_be_empty(self):
        with self.assertRaises(ValueError):
            telemetry.read(start=1, end=32 * 86400)
        self.assertIsNone(telemetry.read(start=1, end=100)["latest"])
