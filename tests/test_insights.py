import json, os, pathlib, sys, tempfile, unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app"))
import storage_usage, telemetry, hotops


class StorageTests(unittest.TestCase):
    def test_hidden_cache_and_hardlink_accounting(self):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            (root / "student" / ".cache").mkdir(parents=True)
            f = root / "student" / ".cache" / "weights"
            f.write_bytes(b"x" * 8192)
            os.link(f, root / "student" / "linked")
            (root / ".admin").mkdir()
            (root / ".admin" / "secret").write_bytes(b"x" * 100000)
            (root / "external").symlink_to("/etc", target_is_directory=True)
            result = storage_usage.scan(str(root))
            self.assertFalse(result["partial"])
            self.assertNotIn("external", result["nodes"])
            self.assertNotIn(".admin", result["nodes"])
            self.assertIn("student/.cache", result["nodes"])
            leaf_total = sum(
                v["bytes"] for p, v in result["nodes"].items() if not v["directory"]
            )
            self.assertEqual(leaf_total, f.stat().st_blocks * 512)

    def test_sparse_file_uses_allocated_blocks(self):
        with tempfile.TemporaryDirectory() as folder:
            f = pathlib.Path(folder) / "sparse"
            with f.open("wb") as stream:
                stream.truncate(1024**3)
            result = storage_usage.scan(folder)
            self.assertEqual(
                result["nodes"]["sparse"]["bytes"], f.stat().st_blocks * 512
            )

    def test_a_name_that_is_no_text_does_not_stop_the_count(self):
        with tempfile.TemporaryDirectory() as folder:
            (pathlib.Path(folder) / "file").write_bytes(b"x" * 4096)
            empty = storage_usage.scan(folder)["measured"]
            odd = os.fsencode(folder) + b"/\xba\xb8\xb0\xed"
            os.makedirs(odd + b"/data")
            with open(odd + b"/data/set", "wb") as large:
                large.write(b"x" * 1048576)
            result = storage_usage.scan(folder)
            self.assertEqual(list(result["nodes"]), ["file"])
            # It cannot be listed, but what it takes is counted.
            self.assertGreaterEqual(result["measured"] - empty, 1048576)
            self.assertFalse(result["partial"])
            json.dumps(result, ensure_ascii=False).encode()

    def test_too_many_names_are_counted_although_they_are_not_listed(self):
        real = storage_usage.scan
        with tempfile.TemporaryDirectory() as folder:
            data = pathlib.Path(folder) / "u" / "data"
            data.mkdir(parents=True)
            for i in range(20050):
                (data / str(i)).touch()
            (data / "0").write_bytes(b"x" * 4096)
            (pathlib.Path(folder) / "v" / "project" / "src").mkdir(parents=True)
            result = real(folder)
            self.assertFalse(result["partial"])
            self.assertGreaterEqual(result["nodes"]["u"]["bytes"], 4096)
            # The files are many. The folders are what leads to them, those of the other accounts too, whatever comes first.
            folders = sorted(path for path, node in result["nodes"].items() if node["directory"])
            self.assertEqual(folders, ["u", "u/data", "v", "v/project", "v/project/src"])
            self.assertIn(len(result["nodes"]) - len(folders), range(9995, 10001))

    def test_what_is_not_listed_is_part_of_the_rest(self):
        with tempfile.TemporaryDirectory() as folder:
            nodes = {"u": dict(bytes=10**9, directory=True), "u/seen": dict(bytes=4 * 10**8, directory=True), "u/small": dict(bytes=8192, directory=True), "u/small/f": dict(bytes=4096, directory=False)}
            scanned = dict(scanned_at=storage_usage.time.time(), partial=False, measured=10**9, used=10**9, capacity=10**12, nodes=nodes)
            spec = dict(storage=folder, users=[dict(name="u")])
            with patch.object(hotops, "STATE", pathlib.Path(folder)), patch.object(hotops, "cfg", return_value=dict(labs=dict(lab=spec))), patch.object(storage_usage.os.path, "ismount", return_value=True):
                storage_usage.cache_path(str(pathlib.Path(folder).resolve())).write_text(json.dumps(scanned))
                rest = [storage_usage.get(dict(lab="lab", path=path))["remaining"] for path in ("u", "u/small")]
        # A folder itself takes a little. That is no row of its own.
        self.assertEqual(rest, [6 * 10**8 - 8192, 0])

    def test_a_file_that_is_deleted_meanwhile_is_not_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ("gone", "kept"):
                (pathlib.Path(folder) / name).mkdir()
            opened = os.open

            def open_(path, *rest, **more):
                if path == "gone":
                    os.rmdir(os.path.join(folder, "gone"))
                return opened(path, *rest, **more)

            with patch.object(storage_usage.os, "open", side_effect=open_):
                result = storage_usage.scan(folder)
            self.assertEqual((result["partial"], list(result["nodes"])), (False, ["kept"]))

    def test_budget_marks_partial(self):
        with tempfile.TemporaryDirectory() as folder:
            (pathlib.Path(folder) / "file").touch()
            self.assertTrue(storage_usage.scan(folder, max_entries=0)["partial"])


class TelemetryTests(unittest.TestCase):
    def test_network_totals_exclude_restarts_gaps_and_resets(self):
        def point(ts, count, started="one", lab="lab"):
            return dict(
                ts=ts,
                accounts=[
                    dict(
                        lab=lab,
                        user="u",
                        identity="id",
                        started=started,
                        network=dict(
                            rx=count,
                            tx=count * 2,
                            rx_packets=count,
                            tx_packets=count,
                            errors=0,
                            drops=0,
                        ),
                    )
                ],
            )

        records = [
            point(0, 0),
            point(60, 100),
            point(120, 10, "two"),
            point(180, 20, "two"),
            point(600, 100, "two"),
            point(660, 5, "two"),
            point(720, 15, "two"),
        ]
        r = telemetry.network_summary(records)[0]
        self.assertEqual((r["rx"], r["tx"], r["seconds"]), (120, 240, 180))
        self.assertEqual(r["peak"], 5)
        self.assertEqual(r["peak_ts"], 60)

    def test_network_history_keeps_error_deltas_and_lab_identity(self):
        def point(ts, errors):
            return dict(
                ts=ts,
                accounts=[
                    dict(
                        lab=lab,
                        user="same",
                        identity=lab,
                        started="one",
                        network=dict(
                            rx=ts,
                            tx=ts,
                            rx_packets=0,
                            tx_packets=0,
                            errors=errors,
                            drops=0,
                        ),
                    )
                    for lab in ("a", "b")
                ],
            )

        result = telemetry.network_summary([point(0, 10), point(60, 12)])
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]["errors"], 2)
        self.assertEqual(result[0]["incidents"], [dict(ts=60, errors=2, drops=0)])

    def test_network_counters_ignore_loopback(self):
        raw = "header\nheader\nlo: 99 9 0 0 0 0 0 0 99 9 0 0 0 0 0 0\neth0: 100 2 1 3 0 0 0 0 200 4 5 6 0 0 0 0"
        with patch.object(pathlib.Path, "read_text", return_value=raw):
            result = telemetry.network(1)
        self.assertEqual(
            result, dict(rx=100, tx=200, rx_packets=2, tx_packets=4, drops=9, errors=6)
        )

    def test_changes_are_edge_triggered(self):
        old = dict(
            accounts=[
                dict(container="a", user="u", lab="lab", running=True, started="one")
            ],
            disks=[dict(lab="lab", title="Lab", mounted=True, capacity=100, used=80)],
        )
        new = json.loads(json.dumps(old))
        new["accounts"][0]["running"] = False
        new["disks"][0]["used"] = 95
        self.assertEqual(
            [e[1] for e in telemetry.changes(old, new)], ["stopped", "storage_high"]
        )
        self.assertEqual(telemetry.changes(new, new), [])

    def test_heavy_network_use_is_noted_once_with_its_accounts(self):
        def minutes(*rates):
            """Megabytes a second of each minute: those of a shared container and of its accounts."""
            noted, old = [], {}
            for minute, (rate, alice, bob) in enumerate(rates):
                part = lambda n: None if n is None else dict(rx=0, tx=0, since=1, rates=dict(rx=n * 9e5, tx=n * 1e5))
                new = dict(
                    ts=minute * 60,
                    accounts=[dict(lab="box", container="box", user=u, running=True, started="one", network=None, rates=None, sockets=part(n)) for u, n in (("alice", alice), ("bob", bob))],
                    shared_totals=dict(box=dict(container="box", rates=dict(rx=rate * 9e5, tx=rate * 1e5, errors=9))),
                    disks=[],
                )
                new["network_heavy"] = telemetry.heavy_network(old, new)
                noted += [(minute, *event) for event in telemetry.changes(old or new, new)]
                old = json.loads(json.dumps(new))
            return noted

        heavy = "network_heavy:%d" % 90e6
        # Two minutes are a copy, three are heavy use. The one who had little to do with it is not named.
        self.assertEqual(minutes(*[(90, 80, 5)] * 2, (1, 1, 0)), [])
        self.assertEqual(minutes(*[(90, 80, 5)] * 5), [(2, "alice", heavy, "box")])
        self.assertEqual(minutes(*[(90, 40, 45)] * 5), [(2, "bob", heavy, "box"), (2, "alice", heavy, "box")])
        # Whose it is cannot always be told.
        self.assertEqual(minutes(*[(90, None, None)] * 5), [(2, "", heavy, "box")])
        # A short pause belongs to the same use, a long one does not.
        self.assertEqual(len(minutes(*[(90, 80, 5)] * 3, *[(1, 1, 0)] * 9, *[(90, 80, 5)] * 9)), 1)
        self.assertEqual([m for m, *_ in minutes(*[(90, 80, 5)] * 3, *[(1, 1, 0)] * 10, *[(90, 80, 5)] * 9)], [2, 15])

    def test_heavy_network_use_of_containers_of_their_own_is_added_up(self):
        own = lambda user, rate: dict(lab="own", container=user, user=user, running=True, started="one", rates=dict(rx=rate, tx=0, drops=1))
        data = dict(accounts=[own("alice", 30e6), own("bob", 25e6), dict(own("carol", 0), rates=None)], disks=[])
        self.assertEqual(telemetry.lab_traffic(data), dict(own=(55e6, dict(alice=30e6, bob=25e6, carol=0))))
        self.assertEqual(telemetry.heavy_network({}, data), dict(own=dict(minutes=1, quiet=0, noted=False)))

    def test_history_no_samples(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(hotops, "STATE", pathlib.Path(folder)),
        ):
            data = telemetry.read()
            self.assertIsNone(data["latest"])
            self.assertEqual(data["history"], [])


class LatestUsageTests(unittest.TestCase):
    def test_latest_sample_filters_lab_users_and_private_fields(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(hotops, "STATE", pathlib.Path(folder)), patch.object(hotops, "cfg", return_value={"labs":{"a":{"users":[{"name":"alice"}]}}}):
            with telemetry.database() as c:
                c.execute("INSERT INTO samples VALUES(?,?)", (1,json.dumps({"ts":1,"accounts":[]})))
                c.execute("INSERT INTO samples VALUES(?,?)", (2,json.dumps({"ts":2,"cpu_count":32,"memory_total":1000,"accounts":[{"lab":"a","user":"alice","cpu":125,"memory":"2GiB / 8GiB","running":True,"processes":["private"]},{"lab":"b","user":"bob"},{"lab":"a","user":"removed"}]})))
            result=telemetry.latest_lab("a")
            self.assertEqual(result["ts"],2)
            self.assertEqual([a["user"] for a in result["accounts"]],["alice"])
            self.assertEqual(result["accounts"][0]["cpu"],125)
            self.assertNotIn("processes",result["accounts"][0])
            self.assertIsNone(result["accounts"][0]["rates"])
            self.assertIsNone(result["cpu_util"])
            with telemetry.database() as c:
                c.execute("INSERT INTO samples VALUES(?,?)", (3, json.dumps({"ts":3, "cpu_count":32, "cpu_util":75, "accounts":[{"lab":"a", "user":"alice", "cpu":125}]})))
            self.assertEqual(telemetry.latest_lab("a")["cpu_util"],75)
            # What an account sends and receives, by its own container or by its connections in a shared one.
            for ts, how in ((4, {"rates": {"rx": 1, "tx": 2}}), (5, {"rates": None, "sockets": {"rx": 9, "tx": 9, "since": 1, "rates": {"rx": 1, "tx": 2}}})):
                with telemetry.database() as c:
                    c.execute("INSERT INTO samples VALUES(?,?)", (ts, json.dumps({"ts":ts, "accounts":[{"lab":"a", "user":"alice", **how}]})))
                self.assertEqual(telemetry.latest_lab("a")["accounts"][0]["rates"], {"rx": 1, "tx": 2})
            with self.assertRaises(ValueError):telemetry.latest_lab("unknown")

    def test_missing_sample_remains_unknown(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(hotops, "STATE", pathlib.Path(folder)), patch.object(hotops, "cfg", return_value={"labs":{"a":{"users":[]}}}):
            self.assertIsNone(telemetry.latest_lab("a")["ts"])
