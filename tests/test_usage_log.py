import importlib.util
import json
import os
import pathlib
import subprocess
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
        memory_used=memory,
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
                m.update(scope="shared_container", container="s-alice", cpu=None, memory=None, memory_used=rss, io=None, network=None)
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
        report = usage_log.report(summary, 0, 60)
        lab = report["labs"][0]
        self.assertEqual(lab["memory_avg"], 10 * 2**30)
        self.assertEqual(lab["rx"], 600)
        self.assertEqual((lab["gpu_avg"], lab["gpu_busy"]), (500, 60))
        # What cannot be measured is empty, not zero.
        bob, box = find(report, "s", "bob"), find(report, "s", "")
        self.assertEqual({bob[k] for k in ("rx", "tx", "read", "write", "cpu_avg")}, {None})
        self.assertEqual((bob["gpu_avg"], bob["gpu_busy"]), (0, 0))
        self.assertEqual((box["gpu_avg"], box["gpu_busy"]), (None, None))

    def shared(self, ts, rx=0, used=(), cpu=100.0, gpu_mib=0):
        """A lab on one container. used: {account: (since, bytes)} of the connections that were counted."""
        members = []
        for name in ("alice", "bob"):
            m = account(ts, lab="s", user=name, gpu_mib=gpu_mib)
            counted = dict(used).get(name)
            m.update(scope="shared_container", container="s-alice", cpu=None, memory=None, io=None, network=None)
            m["sockets"] = counted and dict(since=counted[0], rx=counted[1], tx=counted[1] // 2)
            members.append(m)
        disk = dict(lab="s", used=0, capacity=10**12)
        return sample(ts, members, shared=dict(s=account(ts, lab="s", user="alice", cpu=cpu, rx=rx)), disks=[disk])

    def test_accounts_of_a_shared_container_have_the_traffic_of_their_connections(self):
        # The connections are counted from second 30 on. The broker was started again before second 150: what was
        # counted until then says nothing about what is counted now, and what moved in between is not known.
        samples = [
            self.shared(0),
            self.shared(60, 600, dict(alice=(30000, 100), bob=(30000, 0))),
            self.shared(120, 9000, dict(alice=(30000, 6100), bob=(30000, 0))),
            self.shared(180, 9600, dict(alice=(150000, 60), bob=(150000, 0))),
            self.shared(240, 9900, dict(alice=(150000, 90), bob=(150000, 300))),
        ]
        summary = usage_log.summarize(samples)
        alice, bob = (find(summary, "s", name) for name in ("alice", "bob"))
        self.assertEqual([(r["rx"], r["tx"], r["network_s"], r["seconds"]) for r in (alice, bob)], [(6190, 3095, 180, 240), (300, 150, 180, 240)])
        self.assertEqual((alice["network_peak"], alice["network_peak_ts"]), (150, 120))
        report = usage_log.report(summary, 0, 240)
        self.assertEqual((find(report, "s", "alice")["rx"], report["labs"][0]["rx"]), (6190, 9900))
        # The line shows the rate while it was counted, not less because it was counted for a part of the time.
        points = usage_log.trend([(0, 240, summary)], "s", "alice", 240)
        self.assertAlmostEqual(points[0]["network"], 9285 / 180)
        # That it was a part only is told, also when nothing at all was collected while the container went on.
        self.assertTrue(find(report, "s", "alice")["network_partly"])
        whole = [self.shared(ts, 10 * ts, dict(alice=(0, ts), bob=(0, 0))) for ts in range(0, 1201, 60)]
        partly = lambda samples: [r["network_partly"] for r in usage_log.report(usage_log.summarize(samples), 0, 1200)["subjects"]]
        self.assertEqual(partly(whole), [False] * 3)
        self.assertEqual(partly(whole[:5] + [dict(self.shared(1200, 12000, dict(alice=(1190000, 9), bob=(1190000, 0))))]), [False, True, True])

    def test_a_pause_of_the_broker_does_not_lower_the_line_of_an_account(self):
        """A steady 15 bytes a second. The broker was off from second 300 to 640 and counts anew from 640 on."""
        used = lambda ts: dict(alice=(640000, 10 * (ts - 640)) if ts > 640 else (0, 10 * ts), bob=(640000, 0))
        samples = [self.shared(ts, 100 * ts, used(ts)) for ts in (*range(0, 301, 60), *range(600, 901, 60))]
        samples[6]["accounts"][0]["sockets"] = None  # In second 600 nothing is counted yet.
        summary = usage_log.summarize(samples)
        points = usage_log.trend([(0, 900, summary)], "s", "alice", 900)
        self.assertAlmostEqual(points[0]["network"], 15)
        self.assertAlmostEqual(usage_log.trend([(0, 900, summary)], "s", None, 900)[0]["network"], 125)

    def test_a_long_pause_does_not_make_a_peak_of_the_line(self):
        """A steady 15 bytes a second and one minute of 1,500, half an hour after the broker came back."""
        begun, moved = 7300, lambda ts: 10 * (ts - begun) + (59400 if ts > 9000 else 0)
        used = lambda ts: dict(alice=(begun * 1000, moved(ts)) if ts > begun else (0, 10 * ts), bob=(begun * 1000, 0))
        samples = [self.shared(ts, 100 * ts, used(ts)) for ts in (*range(0, 121, 60), *range(7320, 9361, 60))]
        pieces = [(a["ts"], b["ts"], usage_log.summarize([a, b])) for a, b in zip(samples, samples[1:])]
        alice = [p["network"] for p in usage_log.trend(pieces, "s", "alice", 5400)]
        self.assertLess(max(alice), 90)
        self.assertGreater(min(alice), 14)

    def test_a_clock_that_was_wrong_when_counting_began(self):
        """It was an hour ahead. Each later minute still counts what was moved in it, not all since the beginning."""
        samples = [self.shared(ts, 100 * ts, dict(alice=(3600000, 10 * ts), bob=(3600000, 0))) for ts in range(60, 5401, 60)]
        alice = find(usage_log.summarize(samples), "s", "alice")
        self.assertEqual((alice["rx"], alice["network_s"]), (10 * 5340, 5340))

    def test_an_account_never_moves_more_than_its_container(self):
        """Its connections were read late, so that a minute seems to have less and the next one more. The sum is right."""
        samples = [self.shared(ts, 125 * ts, dict(alice=(0, moved), bob=(0, 0))) for ts, moved in ((0, 0), (60, 4000), (120, 4000), (180, 12000))]
        report = usage_log.report(usage_log.summarize(samples), 0, 180)
        alice, box = (find(report, "s", name) for name in ("alice", ""))
        self.assertEqual((alice["rx"], alice["tx"], alice["network_peak"], box["network_peak"]), (12000, 6000, 156.25, 156.25))

    def test_the_highest_minute_is_not_that_of_a_few_seconds(self):
        """After a restart the broker looks at once, here four seconds after the last time."""
        disk = [dict(lab="lab", used=0, capacity=1)]
        samples = [sample(ts, [account(ts, rx=rx)], disks=disk) for ts, rx in ((0, 0), (60, 4800), (64, 28800), (124, 28800))]
        report = usage_log.report(usage_log.summarize(samples), 0, 124)
        self.assertEqual((report["subjects"][0]["network_peak"], report["labs"][0]["network_peak"], report["labs"][0]["rx"]), (500, 500, 28800))
        # Never counted is not the same as nothing.
        empty = usage_log.report(usage_log.summarize([self.shared(0), self.shared(60)]), 0, 60)
        self.assertEqual({find(empty, "s", "bob")[k] for k in ("rx", "tx", "network_peak")}, {None})

    def test_a_lab_whose_containers_were_joined_or_split_is_counted_once(self):
        disk = dict(lab="s", used=0, capacity=10**12)
        own = lambda ts, rx: sample(ts, [account(ts, lab="s", user=name, identity="own-" + name, rx=n * rx) for n, name in ((1, "alice"), (2, "bob"))], disks=[disk])
        box = lambda ts, rx: self.shared(ts, 10 * rx, dict(alice=(0, 4 * rx), bob=(0, 5 * rx)))
        for samples in ([box(0, 0), box(60, 800), own(120, 0), own(180, 800)], [own(0, 0), own(60, 800), box(120, 0), box(180, 800)]):
            pieces = [(a["ts"], b["ts"], usage_log.summarize([a, b])) for a, b in zip(samples, samples[1:])]
            for summary in (usage_log.summarize(samples), usage_log.merge([p[2] for p in pieces], 0)):
                report = usage_log.report(summary, 0, 180)
                # The shared container carried 8000, those of the accounts 800 and 1600.
                self.assertEqual((report["labs"][0]["rx"], report["labs"][0]["tx"]), (10400, 2600))
                self.assertEqual([(r["user"], r["rx"]) for r in report["subjects"]], [("", 8000), ("alice", 4000), ("bob", 5600)])
                self.assertEqual({r["scope"] for r in report["subjects"][1:]}, {"account" if samples[-1]["shared_totals"] == {} else "shared_member"})
            for user, moved in ((None, 13000), ("alice", 3200 * 1.5 + 1000)):
                # The minute in which the containers were exchanged is not known.
                self.assertAlmostEqual(sum(p["network"] or 0 for p in usage_log.trend(pieces, "s", user, 60)) * 60, moved)

    def test_what_was_not_counted_is_told_after_the_containers_were_split_too(self):
        """The accounts of the shared container were counted for the last ten of its forty minutes."""
        disk = dict(lab="s", used=0, capacity=10**12)
        box = lambda ts: self.shared(ts, 100 * ts, dict(alice=(1800000, 10 * (ts - 1800)), bob=(1800000, 0)) if ts > 1800 else dict(alice=(0, 0), bob=(0, 0)))
        own = lambda ts: sample(ts, [account(ts, lab="s", user="alice", identity="own", rx=10 * ts)], disks=[disk])
        shared = [box(ts) for ts in range(0, 2401, 60)]
        for one in shared[: 1800 // 60 + 1]:
            for a in one["accounts"]:
                a["sockets"] = None
        split = shared + [own(ts) for ts in range(2460, 3601, 60)]
        for samples in (shared, split):
            alice = find(usage_log.report(usage_log.summarize(samples), 0, samples[-1]["ts"]), "s", "alice")
            self.assertEqual((alice["network_missed"], alice["network_partly"]), (1800, True))
        # Three quarters of an hour are told in a long period too, though they are a small part of it. A few minutes are not.
        late = lambda missed: [self.shared(ts, ts, dict(alice=(missed * 1000, 0), bob=(missed * 1000, 0)) if ts >= missed else ()) for ts in range(0, 40000, 60)]
        partly = lambda missed: find(usage_log.report(usage_log.summarize(late(missed)), 0, 40000), "s", "alice")["network_partly"]
        self.assertEqual((partly(2700), partly(300)), (True, False))
        self.assertEqual((alice["scope"], alice["network_s"]), ("account", 600 + 1140))

    def test_an_account_that_was_off_says_nothing_about_the_others(self):
        disk = dict(lab="lab", used=0, capacity=10**12)
        at = lambda ts, on: sample(ts, [account(ts, user="a", memory=None, running=on), account(ts, user="b", memory=None, running=False)], disks=[disk])
        lab = lambda on: usage_log.report(usage_log.summarize([at(0, on), at(60, on)]), 0, 60)["labs"][0]
        # One ran and its memory is not known. Then that of the lab is not known either.
        self.assertEqual((lab(True)["memory_avg"], lab(True)["cpu_avg"]), (None, 100))
        self.assertEqual((lab(False)["memory_avg"], lab(False)["cpu_avg"]), (0, 0))

    def test_the_peak_of_a_lab_is_what_its_containers_used_at_the_same_time(self):
        def at(ts, *use):
            disk = dict(lab="lab", used=0, capacity=10**12)
            return sample(ts, [account(ts, user=name, cpu=cpu, rx=rx, gpu_mib=gpu) for name, cpu, rx, gpu in use], disks=[disk])

        samples = [at(0, ("a", 0, 0, 0), ("b", 0, 0, 0)), at(60, ("a", 900, 48000, 10), ("b", 100, 0, 10)), at(120, ("a", 600, 48000, 30), ("b", 700, 48000, 0))]
        lab = usage_log.report(usage_log.summarize(samples), 0, 120)["labs"][0]
        self.assertEqual((lab["cpu_peak"], lab["cpu_peak_ts"]), (1300, 120))
        self.assertEqual((lab["gpu_peak"], lab["gpu_peak_ts"]), (30, 120))
        self.assertEqual((lab["network_peak"], lab["network_peak_ts"]), (1000, 60))
        # A shared container is measured as a whole. Only the GPUs are added up from its accounts.
        samples = [self.shared(0), self.shared(60, 4800, dict(alice=(1, 5)), cpu=250, gpu_mib=100), self.shared(120, 4800, dict(alice=(1, 9)), cpu=50, gpu_mib=50)]
        lab = usage_log.report(usage_log.summarize(samples), 0, 120)["labs"][0]
        self.assertEqual([lab[p + "_peak"] for p in ("cpu", "network", "gpu")], [250, 100, 200])

    def test_peaks_of_a_lab_from_older_archives(self):
        def older(samples):
            stored = usage_log.summarize(samples)
            stored["version"] = 2
            stored["labs"] = [{k: v for k, v in lab.items() if "peak" not in k} for lab in stored["labs"]]
            return stored

        disk = [dict(lab="lab", used=0, capacity=1)]
        now = usage_log.summarize([self.shared(120), self.shared(180, 60, cpu=80)])
        lab = usage_log.merge([older([self.shared(0), self.shared(60, 600, cpu=250)]), now], 0)["labs"][0]
        self.assertEqual((lab["cpu_peak"], lab["cpu_peak_ts"], lab["network_peak"], lab["gpu_peak"]), (250, 60, 12.5, 0))
        # How much was used at one time cannot be told afterwards from accounts with containers of their own,
        # nor from GPU work in a shared one.
        lab = usage_log.merge([older([self.shared(0), self.shared(60, gpu_mib=9)]), now], 0)["labs"][0]
        self.assertEqual((lab["gpu_peak"], lab["gpu_peak_ts"], lab["cpu_peak"]), (None, None, 100))
        own = [sample(ts, [account(ts, cpu=70)], disks=disk) for ts in (0, 60, 120, 180)]
        lab = usage_log.merge([older(own[:2]), usage_log.summarize(own[2:])], 0)["labs"][0]
        self.assertEqual({lab[k] for k in usage_log.no_peaks()}, {None})

    def test_merged_buckets_equal_one_summary(self):
        samples = [
            sample(ts, [account(ts, cpu=ts % 7 * 10, rx=ts * 10, read=ts * 3, gpu_mib=ts % 3 * 100)], disks=[dict(lab="lab", used=ts, capacity=10**12)])
            for ts in range(0, 1860, 60)
        ]
        self.assertEqual(usage_log.merge([usage_log.summarize(samples[:9]), usage_log.summarize(samples[8:])], 0)["labs"], usage_log.summarize(samples)["labs"])
        whole = find(usage_log.summarize(samples), "lab", "u")
        groups = []
        for start in (0, 900, 1800):
            bucket = [s for s in samples if start <= s["ts"] < start + 900]
            prior = [s for s in samples if s["ts"] < start][-1:]
            groups.append(usage_log.summarize(prior + bucket))
        merged = find(usage_log.merge(groups, 0), "lab", "u")
        for key in usage_log.FIELDS:
            self.assertEqual(merged[key], whole[key], key)
        for name in usage_log.PEAKS:
            self.assertEqual(merged[name + "_peak"], whole[name + "_peak"], name)

    def test_storage_change_only_counts_scans_inside_the_period(self):
        def at(ts, scanned, size, used=0):
            disk = dict(lab="lab", used=used, capacity=10**12, scanned_at=scanned, accounts=dict(u=size))
            return sample(ts, [account(ts)], disks=[disk])

        day = 86400
        # The size known at first was measured five weeks before the period.
        samples = [at(day, day - 37 * day, 3, 1000), at(day + 60, day - 37 * day, 3, 1010)]
        report = usage_log.report(usage_log.summarize(samples), day, day + 60)
        row = report["subjects"][0]
        self.assertEqual((row["storage_last"], row["storage_change"]), (3, None))
        self.assertEqual(report["labs"][0]["accounts_storage"], 3)
        # One scan inside the period gives a size, not a change.
        samples.append(at(day + 120, day + 100, 1400, 1020))
        row = usage_log.report(usage_log.summarize(samples), day, day + 120)["subjects"][0]
        self.assertEqual((row["storage_last"], row["storage_change"]), (1400, None))
        samples.append(at(day + 180, day + 170, 1390, 1030))
        report = usage_log.report(usage_log.summarize(samples), day, day + 180)
        self.assertEqual(report["subjects"][0]["storage_change"], -10)
        self.assertEqual(report["labs"][0]["storage_change"], 20)
        # The same holds for stored stretches, also those written before this rule.
        first, second = usage_log.summarize(samples[:3]), usage_log.summarize(samples[2:])
        first["subjects"][0].update(storage_first=3, storage_first_ts=day - 37 * day)
        merged = usage_log.merge([first, second], day)
        self.assertEqual(usage_log.report(merged, day, day + 180)["subjects"][0]["storage_change"], -10)

    def test_a_folder_size_tells_that_some_folders_were_left_out(self):
        def at(ts, size, partly):
            return sample(ts, [account(ts)], disks=[dict(lab="lab", used=0, capacity=10**12, scanned_at=ts, accounts=dict(u=size), scan_partial=partly)])

        told = lambda *samples: usage_log.report(usage_log.merge([usage_log.summarize(samples[i : i + 2]) for i in range(len(samples) - 1)], 0), 0, 180)["subjects"][0]
        whole = told(at(0, 9, True), at(60, 8, False), at(120, 7, False))
        self.assertEqual((whole["storage_last"], whole["storage_change"], whole["storage_partly"]), (7, -1, False))
        # Either end of a change counts, and what the older totals do not say is not claimed.
        self.assertEqual([told(at(0, 9, False), at(60, 8, a), at(120, 7, b))["storage_partly"] for a, b in ((True, False), (False, True))], [True, True])
        old = usage_log.summarize([at(0, 9, True), at(60, 8, True)])
        for e in old["subjects"]: del e["storage_last_partly"], e["storage_first_partly"]
        self.assertFalse(usage_log.report(usage_log.merge([old], 0), 0, 60)["subjects"][0]["storage_partly"])
        self.assertEqual([p["storage"] for p in usage_log.trend([(0, 60, old)], "lab", "u", 60)], [8])

    def test_memory_that_included_file_cache_counts_as_not_recorded(self):
        def old(ts, block_io):
            a = account(ts)
            del a["memory_used"], a["io"]
            a.update(memory="600GiB / 2TiB", memory_bytes=600 * 2**30, block_io=block_io)
            return sample(ts, [a])

        samples = [old(0, "1GB / 1GB"), old(60, "3GB / 2GB"), old(120, "3GB / 2GB")]
        r = find(usage_log.summarize(samples), "lab", "u")
        self.assertEqual((r["seconds"], r["memory_s"], r["memory_peak"]), (120, 0, None))
        self.assertEqual((r["read"], r["write"]), (2e9, 1e9))
        row = usage_log.report(usage_log.summarize(samples), 0, 120)["subjects"][0]
        self.assertEqual((row["memory_avg"], row["cpu_avg"]), (None, 100))
        # The average covers only the time that was recorded on the new basis.
        samples += [sample(ts, [account(ts, memory=13 * 2**30)]) for ts in (180, 240)]
        row = usage_log.report(usage_log.summarize(samples), 0, 240)["subjects"][0]
        self.assertEqual((row["memory_avg"], row["memory_peak"]), (13 * 2**30, 13 * 2**30))
        # Totals stored by the previous version are treated the same way.
        stored = usage_log.summarize([sample(ts, [account(ts, memory=600 * 2**30)]) for ts in (0, 60, 120)])
        del stored["version"]
        recent = usage_log.summarize([sample(ts, [account(ts, memory=13 * 2**30)]) for ts in (120, 180)])
        row = usage_log.report(usage_log.merge([stored, recent], 0), 0, 180)["subjects"][0]
        self.assertEqual((row["memory_avg"], row["memory_peak"]), (13 * 2**30, 13 * 2**30))
        self.assertEqual(row["cpu_avg"], 100)
        latest = usage_log.hide_cached_memory(samples[0])
        self.assertIsNone(latest["accounts"][0]["memory"])
        latest = usage_log.hide_cached_memory(samples[-1])
        self.assertEqual(latest["accounts"][0]["memory"], "1GiB / 2GiB")

    def test_stopped_time_counts_as_zero_in_averages(self):
        samples = [sample(ts, [account(ts, cpu=200, running=ts <= 60)]) for ts in range(0, 300, 60)]
        row = usage_log.report(usage_log.summarize(samples), 0, 240)["subjects"][0]
        self.assertEqual((row["seconds"], row["cpu_avg"]), (60, 50))

    def test_average_never_exceeds_the_peak(self):
        def rows(started, recorded):
            samples = []
            for ts in range(-60, 601, 60):
                a = account(ts, cpu=100, memory=13 * 2**30, running=ts >= started)
                if ts < recorded:
                    del a["memory_used"]
                samples.append(sample(ts, [a]))
            return usage_log.report(usage_log.summarize(samples), 0, 600)["subjects"][0]

        # Archived stretches begin with the sample before the period.
        row = rows(started=-60, recorded=540)
        self.assertEqual((row["seconds"], row["memory_s"]), (660, 120))
        self.assertEqual((row["memory_avg"], row["cpu_avg"]), (13 * 2**30, 100))
        # Stopped for the first half: half of the recorded level, however short the record.
        row = rows(started=360, recorded=540)
        self.assertEqual((row["seconds"], row["memory_s"]), (300, 120))
        self.assertEqual((row["memory_avg"], row["cpu_avg"]), (13 * 2**29, 50))
        row = rows(started=900, recorded=0)
        self.assertEqual((row["seconds"], row["memory_avg"], row["cpu_avg"]), (0, 0, 0))

    def test_trend_steps_add_up_to_the_table_and_never_split_a_shared_container(self):
        def at(ts):
            box = account(ts, lab="s", user="alice", cpu=ts % 7 * 100, rx=ts * 100, read=ts * 10, memory=10 * 2**30)
            members = []
            for name, gpu_mib in (("alice", ts % 5 * 100), ("bob", 300)):
                m = account(ts, lab="s", user=name, gpu_mib=gpu_mib, memory=2**30)
                m.update(scope="shared_container", container="s-alice", cpu=None, io=None, network=None)
                members.append(m)
            solo = account(ts, rx=ts * 8, cpu=ts % 11 * 10, gpu_mib=ts % 4 * 50)
            return sample(ts, members + [solo], shared=dict(s=box), disks=[dict(lab="s", used=ts, capacity=10**12)])

        samples = [at(ts) for ts in range(0, 3601, 60)]
        pieces = [(a["ts"], b["ts"], usage_log.summarize([a, b])) for a, b in zip(samples, samples[1:])]
        table = usage_log.report(usage_log.summarize(samples), 0, 3600)
        mean = lambda points, name: sum(p[name] for p in points) / len(points)
        for lab, user in (("s", "alice"), ("s", "bob"), ("s", None), ("lab", "u"), ("lab", None)):
            with self.subTest(lab=lab, user=user):
                points = usage_log.trend(pieces, lab, user, 600)
                self.assertEqual([p["ts"] for p in points], [600, 1200, 1800, 2400, 3000, 3600])
                row = (
                    next(l for l in table["labs"] if l["lab"] == lab) if user is None else find(table, lab, user)
                )
                self.assertAlmostEqual(mean(points, "gpu"), row["gpu_avg"])
                self.assertAlmostEqual(mean(points, "memory"), row["memory_avg"])
                if (lab, user) in (("s", "alice"), ("s", "bob")):
                    self.assertEqual({p[k] for p in points for k in ("cpu", "network", "io")}, {None})
                    continue
                self.assertAlmostEqual(mean(points, "cpu"), row["cpu_avg"])
                self.assertAlmostEqual(mean(points, "network") * 3600, row["rx"] + row["tx"])
                self.assertAlmostEqual(mean(points, "io") * 3600, row["read"] + row["write"])
        self.assertEqual([p["storage"] for p in usage_log.trend(pieces, "s", None, 1800)], [1800, 3600])
        self.assertEqual(usage_log.trend(pieces, "s", "nobody", 600), [])

    def test_trend_leaves_out_what_was_not_measured(self):
        # Collecting stopped for ten hours while the container went on moving data.
        times = [0, 60, 120, 36120, 36180, 36240]
        samples = [sample(ts, [account(ts, cpu=100, rx=ts * 80, memory=2**30)]) for ts in times]
        piece = lambda start, end, part: (start, end, usage_log.summarize(part))
        points = usage_log.trend([piece(0, 120, samples[:3]), piece(36000, 36900, samples[2:])], "lab", "u", 900)
        self.assertEqual([p["ts"] for p in points], [120, 36900])
        for p in points:
            self.assertAlmostEqual(p["cpu"], 100)
            self.assertAlmostEqual(p["memory"], 2**30)
            self.assertAlmostEqual(p["network"], 100)
        # The time in which nothing was collected is not taken for quiet time either.
        for point in usage_log.trend([piece(0, 900, samples[:3])], "lab", None, 900):
            self.assertAlmostEqual(point["network"], 100)
        # Stopped is a measured zero.
        off = [sample(ts, [account(ts, running=False)]) for ts in (0, 60, 120)]
        point = usage_log.trend([piece(0, 900, off)], "lab", "u", 900)[0]
        self.assertEqual([point[k] for k in ("gpu", "memory", "cpu", "network", "io")], [0] * 5)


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

    def test_a_day_has_the_minute_that_ends_in_it(self):
        """A chosen day begins in the middle of a minute. The table, the line and the days added up agree."""
        with telemetry.database() as c, patch.object(history_store.time, "time", return_value=3 * 86400):
            for ts in range(86400 - 3570, 86400 + 3600, 60):
                self.insert(c, ts)
            told = lambda since, until: find(history_store.query(c, since, until, telemetry.network_summary, usage_log)["usage"], "lab", "u")["rx"]
            days = [told(0, 86400), told(86400, 2 * 86400)]
            self.assertEqual(sum(days), told(0, 2 * 86400))
            self.assertEqual([history_store.trend(c, at, at + 86400, "lab", "u", usage_log)["total"]["rx"] for at in (0, 86400)], days)
            # While the broker was off nobody counted. What moved then does not all belong to the period in which it is back.
            c.execute("DELETE FROM samples WHERE ts>=? AND ts<?", (86400 - 1200, 86400 + 1200))
            minutes = [json.loads(r[0]) for r in c.execute("SELECT payload FROM samples WHERE ts>86400 ORDER BY ts")]
            self.assertEqual(told(86400, 2 * 86400), find(usage_log.summarize(minutes), "lab", "u")["rx"])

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

    def test_trend_uses_stored_quarters_and_adds_the_ones_not_stored_yet(self):
        now = 40 * 86400
        with telemetry.database() as c, patch.object(history_store.time, "time", return_value=now):
            for ts in range(now - 86400, now, 60):
                self.insert(c, ts)
            for _ in range(30):
                history_store.maintain(c, now - 1800, telemetry.network_summary, usage_log)
            self.assertEqual(c.execute("SELECT count(*) FROM usage_rollups").fetchone()[0], 94)
            # What is stored is enough: the minutes behind it may be gone.
            c.execute("DELETE FROM samples WHERE ts<?", (now - 3600,))
            day = history_store.trend(c, now - 86400, now + 1, "lab", "u", usage_log)
            self.assertEqual((day["step"], len(day["points"])), (900, 96))
            self.assertEqual({round(p["cpu"]) for p in day["points"]}, {100})
            self.assertEqual({round(p["network"]) for p in day["points"][1:]}, {125})
            # The totals of the same time, for the account and for its lab.
            self.assertEqual((round(day["total"]["network_peak"]), day["total"]["cpu_peak"]), (125, 100))
            self.assertAlmostEqual(day["total"]["rx"], 100 * 86400, delta=100 * 1000)
            self.assertTrue(now - 86400 <= day["total"]["network_peak_ts"] < now)
            self.assertFalse(day["total"]["network_partly"])
            nobody = history_store.trend(c, now - 86400, now + 1, "lab", "nobody", usage_log)["total"]
            self.assertEqual(set(nobody.values()), {None})
            hour = history_store.trend(c, now - 3600, now + 1, "lab", None, usage_log)
            self.assertEqual((hour["step"], len(hour["points"])), (60, 59))
            month = history_store.trend(c, now - 31 * 86400, now, "lab", None, usage_log)
            self.assertLessEqual(len(month["points"]), 125)
            self.assertEqual(month["step"] % 900, 0)
            self.assertEqual(history_store.trend(c, 0, 86400, "lab", None, usage_log)["points"], [])

    def test_server_traffic_includes_shared_containers(self):
        def at(ts):
            box = account(ts, lab="s", user="alice", rx=ts * 100)
            box["rates"] = dict(rx=100, tx=25)
            member = dict(account(ts, lab="s", user="alice"), scope="shared_container", network=None, memory_used=None)
            solo = dict(account(ts, rx=ts * 8), rates=dict(rx=8, tx=2))
            return sample(ts, [member, solo], shared=dict(s=box))

        self.assertEqual(history_store.traffic(at(60)), dict(rx=108, tx=27))
        self.assertEqual(history_store.traffic(sample(60, [account(60)])), dict(rx=None, tx=None))
        with telemetry.database() as c:
            for ts in range(0, 4 * 86400, 900):
                c.executemany("INSERT INTO samples VALUES(?,?)", [(t, json.dumps(at(t))) for t in (ts, ts + 60)])
            for _ in range(200):
                history_store.maintain(c, 4 * 86400, telemetry.network_summary, usage_log)
            query = lambda: history_store.query(c, 0, 4 * 86400, telemetry.network_summary, usage_log)
            result = query()
            self.assertTrue(result["archive"])
            self.assertEqual({(p["rx"], p["tx"]) for p in result["history"]}, {(108, 27)})
            # Archives written before points had the server total: use the stored totals.
            for ts, payload in c.execute("SELECT ts, payload FROM rollups").fetchall():
                old = json.loads(payload)
                del old["point"]["rx"], old["point"]["tx"]
                c.execute("UPDATE rollups SET payload=? WHERE ts=?", (json.dumps(old), ts))
            points = query()["history"]
            self.assertEqual({(p["rx"], p["tx"]) for p in points[1:]}, {(108, 27)})
            self.assertIsNotNone(points[0]["rx"])

    def test_sample_separates_container_and_account_memory(self):
        box = "a" * 64
        users = [dict(name=n, container="box", uid=uid) for n, uid in (("alice", 1001), ("bob", 1002))]
        config = dict(labs=dict(s=dict(title="S", prefix="", storage=self.tmp.name, account_layout="shared", index=0, users=users)))
        answers = {
            "docker ps": box,
            "docker inspect": json.dumps([dict(Id=box, Name="/box", State=dict(Running=True, StartedAt="one", Pid=42))]),
            "docker stats": json.dumps(dict(Name="box", CPUPerc="150.00%", MemUsage="566.8GiB / 1.968TiB", BlockIO="0B / 0B")),
            "docker top": "PID COMMAND\n1 sshd\n",
            "nvidia-smi": "0, 10, 100, 1000, 40, 90",
        }

        def run(*command, timeout=None):
            return next(v for k, v in answers.items() if k in " ".join(command))

        exact = dict(memory=13 * 2**30, programs=12 * 2**30, read=1, write=2)
        system = dict(path="/var/lib/docker", system=True, total=100, used=40)
        with (
            patch.object(hotops, "cfg", return_value=config),
            patch.object(telemetry, "docker_disk", side_effect=[system, None, None]),
            patch.object(hotops, "run", side_effect=run),
            patch.object(telemetry, "cgroup", return_value=exact),
            patch.object(telemetry, "network", side_effect=[None, dict(rx=1000, tx=90), dict(rx=1420, tx=90)]),
            patch.object(telemetry.gpu_usage, "collect", side_effect=lambda *_: dict(accounts=[])),
            patch.object(telemetry, "member_memory", return_value=dict(alice=7 * 2**30)) as member,
            patch.object(telemetry.connections, "follow") as follow,
            patch.object(telemetry.connections, "read", side_effect=[None, dict(alice=dict(rx=900, tx=60, since=1)), dict(alice=dict(rx=1500, tx=60, since=1), bob=dict(rx=0, tx=0, since=1))]) as read,
        ):
            result = telemetry.sample()
            first = telemetry.sample(dict(result, ts=result["ts"] - 120))
            second = telemetry.sample(dict(first, ts=first["ts"] - 60))
        self.assertEqual((result["docker_disk"], second["docker_disk"]), (system, system))
        # Whose the traffic of the shared container is: nobody's yet, then counted, then with a rate.
        follow.assert_called_with({box: (42, {1001: "alice", 1002: "bob"})})
        read.assert_called_with(box, 42)
        self.assertEqual([a["sockets"] for a in result["accounts"]], [None, None])
        self.assertEqual([a["sockets"] for a in first["accounts"]], [dict(rx=900, tx=60, since=1), None])
        alice, bob = (a["sockets"] for a in second["accounts"])
        # Her 600 bytes were read late: the container moved no more than 420 in the same minute.
        self.assertAlmostEqual(alice["rates"]["rx"], 7, delta=0.5)
        self.assertEqual((alice["rates"]["tx"], "rates" in bob), (0, False))
        # The clock was put back after the counting had begun: what was counted before does not belong to this minute.
        put_back = dict(rx=1500, tx=60, since=9_000_000)
        telemetry.with_rates(put_back, dict(rx=900, tx=60, since=9_000_000), 1060, 60, None)
        self.assertEqual(put_back["rates"], dict(rx=10, tx=0))
        # It is part of what the container used, so it must not be added to it.
        self.assertEqual({(a["network"], a["rates"]) for a in second["accounts"]}, {(None, None)})
        member.assert_called_with("box", box, users, 12 * 2**30)
        shared = result["shared_totals"]["s"]
        self.assertEqual((shared["memory"], shared["memory_used"]), ("13GiB / 1.968TiB", 13 * 2**30))
        self.assertEqual([(a["memory"], a["memory_used"]) for a in result["accounts"]], [(None, 7 * 2**30), (None, None)])

    def test_cgroup_counters(self):
        base = pathlib.Path(self.tmp.name)
        (base / "proc/42").mkdir(parents=True)
        (base / "proc/42/cgroup").write_text("0::/system.slice/docker-abc.scope\n")
        group = base / "cg/system.slice/docker-abc.scope"
        group.mkdir(parents=True)
        (group / "memory.current").write_text("1000\n")
        (group / "memory.stat").write_text(
            "anon 90\nshmem 10\ninactive_file 300\nactive_file 500\nslab_reclaimable 60\nslab_unreclaimable 5\n"
        )
        (group / "io.stat").write_text("8:0 rbytes=10 wbytes=20 rios=1 wios=2\n8:16 rbytes=5 wbytes=0\n")
        self.assertEqual(
            telemetry.cgroup(42, base / "proc", base / "cg"),
            dict(memory=140, programs=100, read=15, write=20),
        )
        (base / "proc/42/cgroup").write_text("0::/../escape\n")
        self.assertIsNone(telemetry.cgroup(42, base / "proc", base / "cg"))
        self.assertIsNone(telemetry.cgroup(43, base / "proc", base / "cg"))

    def test_memory_text_keeps_the_limit(self):
        self.assertEqual(telemetry.memory_text(13.08 * 2**30, "566.8GiB / 1.968TiB"), "13.08GiB / 1.968TiB")
        self.assertEqual(telemetry.memory_text(0, None), "0B")
        self.assertEqual(usage_log.size(telemetry.memory_text(3 * 2**40, "x / 2TiB")), 3 * 2**40)

    def members(self, processes, programs):
        """member_memory over a fake /proc of (container, uid, anonymous MiB, shared MiB)."""
        box = "a" * 64
        proc = pathlib.Path(self.tmp.name) / "proc"
        for pid, (container, uid, anon, shmem) in enumerate(processes, 100):
            root = proc / str(pid)
            root.mkdir(parents=True)
            (root / "stat").write_text("%d (python) %s\n" % (pid, " ".join(["S"] + ["0"] * 18 + ["7"])))
            (root / "status").write_text(
                "Uid:\t%d\t%d\t%d\t%d\nVmRSS:\t9999999 kB\nRssAnon:\t%d kB\nRssFile:\t9999999 kB\nRssShmem:\t%d kB\n"
                % (uid, uid, uid, uid, anon * 1024, shmem * 1024)
            )
            (root / "uid_map").write_text("0 0 4294967295\n")
            (root / "cgroup").write_text("0::/system.slice/docker-%s.scope\n" % container)
        users = [dict(name="alice", uid=1001), dict(name="bob", uid=1002), dict(name="idle", uid=1003), dict(name="nouid")]
        # 99 ended between the two reads.
        listed = "PID\n99\n" + "".join("%d\n" % p for p in range(100, 100 + len(processes)))
        with patch.object(hotops, "run", return_value=listed) as run:
            result = telemetry.member_memory("box", box, users, programs * 2**20, proc)
        # Docker refuses a process list without the PID column.
        self.assertIn("pid", run.call_args.args[-1].split(","))
        return {k: round(v / 2**20) for k, v in result.items()}

    def test_member_memory_adds_up_separate_processes(self):
        box = "a" * 64
        processes = [(box, 1001, 40, 0), (box, 1001, 20, 5), (box, 1002, 30, 0), (box, 0, 5, 0), ("b" * 64, 1002, 900, 0)]
        self.assertEqual(self.members(processes, 100), dict(alice=65, bob=30, idle=0))

    def test_member_memory_counts_pages_shared_by_forked_workers_once(self):
        box = "a" * 64
        # Eight workers still share the 30 GiB their parent loaded; the container holds 41 GiB.
        processes = [(box, 1001, 30720, 0)] * 9 + [(box, 1002, 1024, 0)]
        self.assertEqual(self.members(processes, 41984), dict(alice=40960, bob=1024, idle=0))

    def test_member_memory_is_unknown_without_a_process_list(self):
        refused = subprocess.CalledProcessError(1, "docker", stderr="Couldn't find PID field in ps output")
        with patch.object(hotops, "run", side_effect=refused):
            self.assertEqual(telemetry.member_memory("box", "a" * 64, [dict(name="alice", uid=1001)], 1), {})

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
            self.assertEqual(storage_usage.refresh_stalest(config, 6 * 3600), "b")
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
                sample(ts, [account(ts, user="=cmd", rx=rx)], disks=[dict(lab="lab", used=0, capacity=1)])
                for ts, rx in ((0, 0), (60, 4000))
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
        # The most the lab used at one time, and when.
        lab = dict(zip(self.web.USAGE_COLUMNS, lines[2].split(",")))
        self.assertEqual((lab["네트워크 최고(바이트/초)"], lab["CPU 최고(코어)"]), ("83", "1.0"))
        self.assertRegex(lab["네트워크 최고 시각"], r"^\d{4}-\d\d-\d\d \d\d:\d\d$")

    def test_csv_leaves_unmeasured_cells_empty(self):
        def at(ts):
            box = account(ts, lab="s", rx=ts * 100, read=ts * 10, memory=2**30)
            member = account(ts, lab="s", user="alice", gpu_mib=500)
            member.update(scope="shared_container", cpu=None, memory=None, memory_used=2**20, io=None, network=None)
            return sample(ts, [member], shared=dict(s=box))

        usage = usage_log.report(usage_log.summarize([at(0), at(3600), at(3660)]), 0, 3660)
        rows = self.web.usage_rows(usage, {}, lambda text: text)
        box, member, lab = (dict(zip(self.web.USAGE_COLUMNS, row)) for row in rows)
        shared = ("네트워크 받기(바이트)", "네트워크 보내기(바이트)", "디스크 읽기(바이트)", "디스크 쓰기(바이트)", "CPU 기간 평균(코어)")
        self.assertEqual([member[c] for c in shared], [""] * 5)
        self.assertEqual([lab[c] for c in shared], [box[c] for c in shared])
        self.assertNotIn("", [box[c] for c in shared])
        personal = ("GPU 점유 시간(시간)", "GPU 메모리 기간 평균(MiB)")
        self.assertEqual([box[c] for c in personal], [""] * 2)
        self.assertEqual([lab[c] for c in personal], [member[c] for c in personal])
        self.assertEqual((member["GPU 점유 시간(시간)"], member["저장 공간 변화(바이트)"]), (0.02, ""))
        # How long the network use of an account was counted, which may be less than it ran.
        self.assertEqual([r["계정별 네트워크를 잰 시간(시간)"] for r in (box, member, lab)], ["", 0, ""])
        # Also when it has a container of its own by now.
        later = dict(usage, subjects=[dict(r, scope="account", network_s=1800) if r["user"] else r for r in usage["subjects"]])
        self.assertEqual([dict(zip(self.web.USAGE_COLUMNS, row))["계정별 네트워크를 잰 시간(시간)"] for row in self.web.usage_rows(later, {}, lambda text: text)], ["", 0.5, ""])
        self.assertEqual([r["저장 공간 조사 범위"] for r in (box, member, lab)], ["", "", ""])
        words = importlib.import_module("i18n").TRANSLATIONS["ko"].get
        usage["subjects"][1].update(storage_last=5, storage_partly=True)
        usage["labs"][0].update(used_last=9)
        told = [dict(zip(self.web.USAGE_COLUMNS, row))["저장 공간 조사 범위"] for row in self.web.usage_rows(usage, {}, lambda text: words(text, text))]
        self.assertEqual(told, ["", "일부", "전체"])
        self.assertNotIn("", [r["메모리 기간 평균(바이트)"] for r in (box, member, lab)])


if __name__ == "__main__":
    unittest.main()
