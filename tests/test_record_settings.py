"""기록 > 기록 설정: how often is measured, from when on something is told, how long records stay, and what a change
does to the records that are there."""

import errno
import html
import json
import pathlib
import re
import tempfile
import unittest
from unittest.mock import patch

import test_navigation
from test_usage_log import account, find, sample

import activity_view, broker, history_store, hotops, telemetry, usage_log

HOUR, DAY = 3600, 86400
Pages = test_navigation.NavigationTests.__dict__  # not the class itself, or its tests would run here once more


def measured(every, since, until, start=0):
    """What the collector writes with this interval: a steady 1,000 bytes a second, one core and one GPU in use."""
    return [
        dict(sample(ts, [account(ts, rx=800 * (ts - start), gpu_mib=1000)]), gpus=[dict(index=0, util=1, used=0)], interval=every)
        for ts in range(since, until + 1, every)
    ]


class Settings(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = pathlib.Path(folder.name)
        for patched in (patch.object(hotops, "STATE", self.state), patch.object(broker, "STATE", self.state), patch.dict(telemetry.KNOWN, history_store.DEFAULT)):
            patched.start()
            self.addCleanup(patched.stop)

    def store(self, text):
        with telemetry.database() as c:
            history_store.schema(c)
            c.execute("INSERT OR REPLACE INTO history_settings VALUES(1,?)", (text,))

    # ------------------------------------------------------------ what can be set
    def test_one_change_keeps_everything_else(self):
        self.assertEqual(telemetry.settings(), history_store.DEFAULT)
        self.assertEqual(telemetry.retention({"disk": 90})["changed"], {"disk": [85, 90]})
        answer = telemetry.retention({"interval": 300, "disk": 90})
        self.assertEqual((answer["changed"], answer["settings"]), ({"interval": [60, 300]}, dict(history_store.DEFAULT, disk=90, interval=300)))
        self.assertEqual(telemetry.settings(), answer["settings"])

    def test_only_what_is_offered_can_be_set(self):
        telemetry.retention({"disk": 90})
        for wrong in ({"disk": 84}, {"disk": "80"}, {"disk": None}, {"disk": 80, "interval": 59}, {"raw_days": 14}, {"colour": 1}, [], "disk", None):
            with self.subTest(wrong=wrong):
                if wrong is None:
                    self.assertEqual(broker.process_request(dict(action="telemetry_retention"))["ok"], True)
                else:
                    with self.assertRaises(ValueError):
                        telemetry.retention(wrong)
                self.assertEqual(telemetry.settings(), dict(history_store.DEFAULT, disk=90))

    def test_a_row_from_before_or_a_broken_one_does_not_stop_the_collector(self):
        for text in ("", "no json", "null", "[]", "[1]", "5", '"text"', '{"raw_days": 14, "interval": "x"}'):
            self.store(text)
            self.assertEqual(telemetry.settings(), history_store.DEFAULT, text)
        # Two periods were all that could be set before. Alerts stayed as long as the summaries.
        self.store('{"raw_days": 3, "archive_days": 180}')
        self.assertEqual(telemetry.settings(), dict(history_store.DEFAULT, raw_days=3, archive_days=180, event_days=180))
        # While the database cannot be read, what was known last holds.
        with patch.object(telemetry, "database", side_effect=telemetry.sqlite3.OperationalError("locked")), self.assertLogs(level="WARNING"):
            self.assertEqual(telemetry.settings()["archive_days"], 180)

    def test_every_setting_has_a_name_a_unit_and_its_usual_value_among_the_choices(self):
        self.assertEqual(set(activity_view.SETTINGS), set(history_store.SETTINGS))
        for name, (usual, choices) in history_store.SETTINGS.items():
            self.assertIn(usual, choices, name)
            self.assertEqual(sorted(choices), list(choices), name)
        # Were minutes kept longer than the quarters they are summed up in, nothing new would be summed up.
        self.assertLess(max(history_store.SETTINGS["raw_days"][1]), min(history_store.SETTINGS["archive_days"][1]))

    def test_the_log_has_what_was_set_before_and_now(self):
        with patch.object(broker, "config", return_value=dict(labs={})):
            good = broker.process_request(dict(action="telemetry_retention", values=dict(interval=120, raw_days=7)))
            bad = broker.process_request(dict(action="telemetry_retention", values=dict(interval=1)))
        self.assertEqual((good["ok"], bad["ok"], bad["error"]), (True, False, "선택할 수 없는 값입니다. 화면을 새로 연 뒤 다시 하세요."))
        lines = [json.loads(line) for line in self.state.joinpath("audit.jsonl").read_text().splitlines()]
        self.assertEqual([(line["result"], line.get("changed")) for line in lines], [("ok", {"interval": [60, 120]}), ("failed", None)])
        row = activity_view.events(dict(events=[lines[0]]))[0]
        self.assertEqual((row["label"], row["changed"], bool(row["window"])), ("기록 설정 변경", [("interval", 60, 120)], True))

    def test_a_disk_without_any_room_does_not_end_the_work_of_an_administrator(self):
        full, broken = OSError(errno.ENOSPC, "No space left on device"), OSError(errno.EROFS, "Read-only file system")
        with patch.object(broker, "config", return_value=dict(labs={})), patch("syslog.syslog") as log:
            with patch.object(pathlib.Path, "open", side_effect=full):
                broker.audit("linux_login", None, None, "ok")
            log.assert_called_once()  # The system's log has the line all the same.
            with patch.object(pathlib.Path, "open", side_effect=broken), self.assertRaises(OSError):
                broker.audit("linux_login", None, None, "ok")

    # ------------------------------------------------------------ from when on something is told
    def test_a_lower_limit_tells_at_once_which_disks_are_over_it(self):
        def full(percent, limit=None):
            one = dict(accounts=[], disks=[dict(lab="own", title="Own", mounted=True, capacity=100, used=percent)], docker_disk=dict(total=100, used=percent))
            return dict(one, limits=dict(telemetry.OLD_LIMITS, disk=limit)) if limit else one

        kinds = lambda *two: [(kind, lab) for _, kind, lab in telemetry.changes(*two)]
        both = lambda kind: [(kind, "own"), (kind, "")]
        self.assertEqual(kinds(full(88), full(88)), [])
        self.assertEqual(kinds(full(88), full(88, 85)), both("storage_high:85%"))
        self.assertEqual(kinds(full(88, 85), full(88, 85)), [])
        # It was told already. A higher limit does not tell it once more.
        self.assertEqual(kinds(full(96, 85), full(96, 95)), [])
        self.assertEqual(kinds(full(89, 90), full(90, 90)), both("storage_high"))

    def test_a_disk_at_the_limit_is_told_once(self):
        def told(uses, limits=(), before=None):
            """At which of these uses, one sample after the other, something is told. None: the disk cannot be read."""
            old, found = before or {}, []
            for at, use in enumerate(uses):
                disk = dict(lab="own", title="Own", mounted=use is not None, capacity=use and 1000, used=use)
                new = dict(ts=60 * at, accounts=[], disks=[disk], docker_disk=dict(total=1000, used=100), limits=dict(telemetry.OLD_LIMITS, disk=dict(limits).get(at, 85) if at else 85))
                if at and at not in dict(limits):
                    new["limits"] = old["limits"]
                new["disks_high"] = telemetry.high_disks(old, new)
                found += [(at, kind) for _, kind, _ in telemetry.changes(old, new)]
                old = json.loads(json.dumps(new))
            return found

        # Files come and go: the use swings around the limit for a while, and that is one alert.
        self.assertEqual(told([840, 850, 849, 851, 845, 855, 831, 850, 860]), [(1, "storage_high:85%")])
        # Somebody made room, and later it is full again.
        self.assertEqual(told([850, 829, 849, 850]), [(0, "storage_high:85%"), (3, "storage_high:85%")])
        # While it is not there nothing is known about its use.
        self.assertEqual(told([850, None, None, 850]), [(0, "storage_high:85%"), (1, "mount_missing")])
        # A higher limit is a new one: what was told below it does not count.
        self.assertEqual(told([850, 860, 890, 899, 900, 890], {2: 90}), [(0, "storage_high:85%"), (4, "storage_high")])
        # A sample from before this was kept, at its own limit of then.
        old = dict(ts=0, accounts=[], disks=[dict(lab="own", title="Own", mounted=True, capacity=1000, used=870)])
        self.assertEqual(told([870, 870], before=old), [(0, "storage_high:85%")])
        self.assertEqual(told([900, 870], before=dict(old, disks=[dict(old["disks"][0], used=910)])), [])

    def test_a_higher_limit_of_the_network_starts_the_count_anew(self):
        def told(rates, first, then, change):
            """After how many minutes something is told, when the limits (rate, minutes) change at one of them."""
            old, found = {}, []
            for at, rate in enumerate(rates):
                box = dict(lab="own", container="c", user="alice", running=True, started="one", rates=dict(rx=rate * 1e6, tx=0))
                new = dict(ts=60 * at, accounts=[box], disks=[], limits=dict(zip(("disk", "network", "network_minutes"), (90, *(first if at < change else then)))))
                new["network_heavy"] = telemetry.heavy_network(old, new)
                found += [(at, kind.partition(":")[2].partition(":")[2]) for _, kind, _ in telemetry.changes(old, new)]
                old = json.loads(json.dumps(new))
            return found

        # Nine minutes above the old limit are none above the new one.
        self.assertEqual(told([22] * 9 + [66] * 20, (10, 10), (50, 10), 9), [(18, "50x10")])
        # What was told under the old limit does not keep the new one silent, even where one minute is enough.
        self.assertEqual(told([22] * 5 + [66] * 60, (10, 3), (50, 3), 5), [(2, "10x3"), (7, "")])
        self.assertEqual(told([66] * 60, (10, 3), (25, 1), 5), [(2, "10x3"), (5, "25x1")])
        # Minutes above the same limit or a higher one count on, and one long transfer is told once.
        self.assertEqual(told([66] * 60, (50, 10), (50, 5), 6), [(6, "50x5")])
        self.assertEqual(told([66] * 60, (50, 3), (10, 5), 9), [(2, "")])
        self.assertEqual(told([22] * 60, (50, 3), (10, 5), 9), [(13, "10x5")])

    def test_minutes_in_a_row_are_minutes_whatever_the_interval(self):
        def noted(every, minutes, rate):
            """After how many minutes of a steady 20 MB/s it is told, with 10 MB/s as the limit."""
            old = {}
            for ts in range(0, 3601, every):
                box = dict(lab="own", container="c", user="alice", running=True, started="one", rates=dict(rx=rate * 1e6, tx=0))
                new = dict(ts=ts, accounts=[box], disks=[], limits=dict(disk=90, network=10, network_minutes=minutes))
                new["network_heavy"] = telemetry.heavy_network(old, new)
                told = telemetry.changes(old or new, new)
                if told:
                    return ts / 60, told
                old = json.loads(json.dumps(new))

        for every in (60, 120, 300):
            after, told = noted(every, 10, 20)
            self.assertAlmostEqual(after, 10, delta=every / 60)
            self.assertEqual(told, [("alice", "network_heavy:20000000:10x10", "own")])
        self.assertIsNone(noted(60, 1, 9))

    # ------------------------------------------------------------ how often is measured
    def test_a_longer_interval_gives_the_same_hours_and_bytes(self):
        for samples in ([measured(every, 0, 2 * HOUR) for every in (60, 120, 300)] + [measured(60, 0, HOUR) + measured(300, HOUR + 300, 2 * HOUR), measured(300, 0, HOUR) + measured(60, HOUR + 60, 2 * HOUR)]):
            total = usage_log.report(usage_log.merge([usage_log.summarize(samples)], 0), 0, 2 * HOUR)
            row = find(total, "lab", "u")
            with self.subTest(intervals=total["intervals"]):
                self.assertEqual((row["rx"] + row["tx"], row["gpu_busy"], row["cpu_avg"], row["network_peak"]), (1000 * 2 * HOUR, 2 * HOUR, 100, 1000))
                self.assertEqual(total["intervals"], sorted({s["interval"] for s in samples[1:]}))

    def test_a_pause_is_longer_than_three_intervals(self):
        for every, pause, counted in ((60, 180, 180), (60, 240, 0), (300, 900, 900), (300, 1200, 0)):
            two = [dict(sample(ts, [account(ts, gpu_mib=1000)]), interval=every) for ts in (0, pause)]
            self.assertEqual(find(usage_log.summarize(two), "lab", "u")["gpu_busy"], counted, (every, pause))

    def test_two_hours_at_five_minutes_are_a_line_without_holes(self):
        with telemetry.database() as c:
            history_store.settings(c, dict(interval=300))
            c.executemany("INSERT INTO samples VALUES(?,?)", [(s["ts"], json.dumps(s)) for s in measured(300, 0, 2 * HOUR)])
            line = history_store.trend(c, 0, 2 * HOUR + 1, "lab", "u", usage_log)
            whole = history_store.query(c, 0, 2 * HOUR + 1, telemetry.network_summary, usage_log)
            live = history_store.recent(c, HOUR, 2 * HOUR + 1)
        self.assertEqual((line["step"], len(line["points"])), (300, 24))
        self.assertEqual({(p["gpu"], p["network"]) for p in line["points"]}, {(1000, 1000)})
        self.assertEqual((len(whole["history"]), whole["interval"], whole["usage"]["intervals"]), (25, 300, [300]))
        self.assertEqual((len(live["lines"]["ts"]), live["interval"]), (13, 300))

    def test_a_line_is_as_high_as_what_was_moved_at_every_interval(self):
        # At two minutes a quarter has seven samples or eight, and the first of them reaches back into the one before.
        for every in (60, 120, 300):
            samples = measured(every, 0, 7 * HOUR)
            # Every third minute brings all of the traffic, so that no peak hides a line that is too high.
            for s in samples:
                s["accounts"] = [account(s["ts"], rx=2400 * (s["ts"] // (3 * every)) * every, gpu_mib=1000)]
            pieces = []
            for start in range(HOUR, 7 * HOUR, 900):
                before = [s for s in samples if s["ts"] < start][-1:]
                pieces.append((start, start + 900, usage_log.summarize(before + [s for s in samples if start <= s["ts"] < start + 900])))
            for user in ("u", None):
                for step in (900, 3600):
                    line = usage_log.trend(pieces, "lab", user, step)
                    moved = sum(p["network"] * step for p in line)
                    whole = find(usage_log.report(usage_log.merge([p[2] for p in pieces], 0), 0, 6 * HOUR), "lab", "u")
                    with self.subTest(every=every, user=user, step=step):
                        self.assertEqual({p["gpu"] for p in line}, {1000})
                        self.assertAlmostEqual(moved / (whole["rx"] + whole["tx"]), 1, delta=0.01)

    # ------------------------------------------------------------ how long records stay
    def test_a_longer_period_for_the_details_loses_no_quarter(self):
        now = DAY + 2 * HOUR
        with telemetry.database() as c:
            history_store.settings(c, dict(raw_days=1))
            c.executemany("INSERT INTO samples VALUES(?,?)", [(s["ts"], json.dumps(s)) for s in measured(300, 0, now)])
            for _ in range(30):
                history_store.maintain(c, now, telemetry.network_summary, usage_log)
            # Of the first two hours only the summaries are left, and the one sample that the next one is compared with.
            self.assertEqual([r[0] for r in c.execute("SELECT ts FROM samples WHERE ts<?", (2 * HOUR,))], [2 * HOUR - 300])
            for days in (1, 7):
                history_store.settings(c, dict(raw_days=days))
                found = history_store.query(c, HOUR, DAY, telemetry.network_summary, usage_log)
                row = find(found["usage"], "lab", "u")
                self.assertAlmostEqual((row["rx"] + row["tx"]) / 1000, DAY - HOUR, delta=300)
                self.assertAlmostEqual(row["gpu_busy"], DAY - HOUR, delta=300)

    def test_alerts_have_a_period_of_their_own(self):
        with telemetry.database() as c:
            history_store.settings(c, dict(archive_days=30, event_days=180))
            c.executemany("INSERT INTO events VALUES(?,?,?,?)", [(day * DAY, "u", "stopped", "lab") for day in (10, 100, 190)])
            c.executemany("INSERT INTO rollups VALUES(?,?)", [(day * DAY, "{}") for day in (10, 100, 190)])
            history_store.maintain(c, 200 * DAY, telemetry.network_summary, usage_log)
            self.assertEqual([r[0] / DAY for r in c.execute("SELECT ts FROM rollups")], [190])
            found = history_store.alerts(c, 0, 200 * DAY)
        self.assertEqual(([e["ts"] / DAY for e in found["events"]], found["kept"]), ([190, 100], 180))


class SettingsPage(unittest.TestCase):
    setUpClass = Pages["setUpClass"]
    setUp = Pages["setUp"]
    refused = None

    def call(self, request):
        if request["action"] == "telemetry_retention":
            self.calls.append(request)
            if self.refused:
                raise ValueError(self.refused)
            return dict(settings={}, changed={})
        if request.get("settings"):
            self.calls.append(request)
            return dict(settings=dict(history_store.DEFAULT, interval=300, network=100), sample=50000, quarter=None, choices={name: list(known) for name, (_, known) in history_store.SETTINGS.items()})
        return Pages["call"](self, request)

    def page(self, language="ko"):
        with self.client.session_transaction() as session:
            session["language"] = language
        return self.client.get("/records/settings").get_data(as_text=True)

    def test_every_choice_is_there_and_what_is_set_is_chosen(self):
        page = self.page()
        for name, (usual, choices) in history_store.SETTINGS.items():
            now = dict(interval=300, network=100).get(name, usual)
            if len(choices) <= 3:
                self.assertEqual(re.findall(r'<input type="radio" name="%s" value="(\d+)"( checked)?>' % name, page), [(str(n), " checked" * (n == now)) for n in choices])
            else:
                box = re.search(r'<select name="%s" aria-label="[^"]+">(.*?)</select>' % name, page)[1]
                self.assertEqual(re.findall(r'<option value="(\d+)"( selected)?>', box), [(str(n), " selected" * (n == now)) for n in choices])
        for words in ("5분(평균)", "5분 간격(순간 값)", "85% 이상", "100 MB/s 이상", "3분 연속", "90일"):
            self.assertIn(words, page)
        self.assertEqual(self.calls[-1], dict(action="telemetry", settings=True))

    def test_nothing_stays_korean_on_the_english_page(self):
        # The names in data- attributes are for the scripts, which translate them.
        page = re.sub(r' data-[a-z-]+="[^"]*"', "", self.page("en"))
        for words in ("5 min (average)", "Every 5 min (point in time)", "85% or higher", "1 day", "7 days"):
            self.assertIn(words, page)
        self.assertEqual(re.findall("[^<>]*[가-힣]+[^<>]*", page.replace("한국어", "")), [])

    def test_only_settings_are_passed_on_and_as_numbers(self):
        form = dict(csrf="test-csrf", action="telemetry_retention", interval="120", disk="x", colour="1")
        self.assertEqual(self.client.post("/records/settings", data=dict(form, csrf="other")).status_code, 403)
        self.assertNotIn("telemetry_retention", [one["action"] for one in self.calls])
        answer = self.client.post("/records/settings", data=form)
        self.assertEqual((answer.status_code, answer.headers["Location"]), (302, "/records/settings"))
        self.assertEqual(next(one for one in self.calls if one["action"] == "telemetry_retention"), dict(action="telemetry_retention", values=dict(interval=120, disk="x")))
        self.assertIn("저장했습니다. 다음 측정부터 적용합니다.", self.page())
        self.refused = "다른 관리 작업이 진행 중입니다."
        self.client.post("/records/settings", data=form)
        self.assertIn(self.refused, self.page())

    def test_alerts_are_not_offered_for_longer_than_they_are_kept(self):
        offered = lambda address="/records/alerts": re.findall(r'<option value="(7|30|90|custom)"', self.client.get(address).get_data(as_text=True))
        self.assertEqual(offered(), ["7", "30", "90", "custom"])
        for days, expected in ((30, ["7", "30", "custom"]), (60, ["7", "30", "custom"]), (90, ["7", "30", "90", "custom"])):
            self.found["kept"] = days
            self.assertEqual(offered(), expected)
        # What somebody asked for by its address stays chosen.
        self.found["kept"] = 30
        self.assertEqual(offered("/records/alerts?days=90"), ["7", "30", "90", "custom"])

    def test_a_change_stands_in_the_log_with_both_values(self):
        self.found = dict(total=1, page=1, pages=1, events=[dict(time="2026-03-02 09:01:02", action="telemetry_retention", lab=None, user=None, actor="review", state="done", job=None, changed=dict(interval=[60, 300], raw_days=[7, 1], gone=[1, 2]))])
        for language, expected in (("ko", ["측정 간격 1분 → 5분", "상세 기록 7일 → 1일"]), ("en", ["Measurement interval 1 min → 5 min", "Detailed records 7 days → 1 day"])):
            with self.client.session_transaction() as session:
                session["language"] = language
            window = self.client.get("/records/work").get_data(as_text=True).split('id="change-0"')[1].split("</dialog>")[0]
            rows = [" ".join(html.unescape(re.sub("<[^>]+>", " ", row)).split()) for row in window.split("<div>")]
            self.assertEqual([row for row in rows if "→" in row], expected)


if __name__ == "__main__":
    unittest.main()
