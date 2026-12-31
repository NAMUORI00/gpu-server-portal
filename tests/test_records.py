import json
import pathlib
import re
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app"))
import activity_view, broker

LABS = {"box": {"account_layout": "shared"}, "own": {"account_layout": "separate"}}


def line(at, action, lab=None, user=None, result="ok", actor="admin"):
    return dict(time=at, action=action, lab=lab, user=user, result=result, actor=actor)


class RecordTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = pathlib.Path(folder.name)
        (self.state / "jobs").mkdir()

    def log(self, *lines):
        self.state.joinpath("audit.jsonl").write_text(
            "".join((l if isinstance(l, str) else json.dumps(l)) + "\n" for l in lines), encoding="utf-8"
        )

    def job(self, id, **job):
        self.state.joinpath("jobs", id + ".json").write_text(json.dumps(dict(job, id=id)), encoding="utf-8")

    def find(self, start="2026-03-01", end="2026-03-31", **req):
        return activity_view.search(dict(req, start=start, end=end), self.state, LABS)

    def actions(self, **req):
        return [e["action"] for e in self.find(**req)["events"]]

    def test_lines_come_back_newest_first_whatever_the_block_size(self):
        path = self.state / "audit.jsonl"
        path.write_bytes(b"one\ntwo and a half\n\nthree\n")
        for block in (1, 3, 7, 4096):
            with self.subTest(block=block):
                self.assertEqual(
                    [l for l in activity_view.newest_first(path, block) if l], [b"three", b"two and a half", b"one"]
                )

    def test_no_log_yet(self):
        self.assertEqual(self.find(), dict(events=[], total=0, page=1, pages=1))

    def test_period_holds_both_its_days_and_broken_lines_are_skipped(self):
        self.log(
            line("2026-02-28 23:59:59", "grow"),
            line("2026-03-01 00:00:00", "metadata"),
            "{broken",
            "17",
            '{"action": "backup"}',
            line("2026-03-02 23:59:59", "resources"),
            line("2026-03-03 00:00:00", "lab_restart"),
        )
        self.assertEqual(self.actions(end="2026-03-02"), ["resources", "metadata"])
        for wrong in ("", None, "2026-02-30", "yesterday"):
            with self.subTest(start=wrong), self.assertRaises(ValueError):
                self.find(start=wrong)

    def test_a_line_that_is_a_little_out_of_order_is_still_found(self):
        self.log(
            line("2026-03-02 00:00:10", "metadata"),
            line("2026-03-01 23:59:58", "grow"),
            line("2026-03-02 00:00:20", "resources"),
        )
        self.assertEqual(self.actions(start="2026-03-02"), ["resources", "metadata"])

    def test_one_line_with_a_wrong_clock_does_not_hide_what_came_before_it(self):
        early = [line("2000-01-01 00:00:0%d" % second, "metadata") for second in range(3)]
        self.log(line("2026-02-27 10:00:00", "stop"), line("2026-03-02 10:00:00", "grow"), *early, line("2026-03-03 10:00:00", "resources"))
        self.assertEqual(self.actions(), ["resources", "grow"])
        # Yet the search does not go on to the start of the log.
        with patch.object(activity_view, "EARLY", 2):
            self.assertEqual(self.actions(), ["resources"])

    def test_opened_pages_never_show_and_signing_in_only_on_request(self):
        self.log(
            line("2026-03-02 09:00:00", "linux_login"),
            line("2026-03-02 09:00:01", "provision_plans"),
            line("2026-03-02 09:00:02", "files", "box"),
            line("2026-03-02 09:01:00", "resources", "box", "alice"),
            line("2026-03-02 09:02:00", "linux_logout"),
        )
        self.assertEqual(self.actions(), ["resources"])
        self.assertEqual(self.actions(kind="signin"), ["linux_logout", "linux_login"])

    def test_filters(self):
        self.log(
            line("2026-03-02 09:00:00", "account_password", "box", "alice", actor="Operator"),
            line("2026-03-02 10:00:00", "resources", "own", "bob", "denied"),
            line("2026-03-02 11:00:00", "grow", "box", result="failed"),
        )
        self.assertEqual(self.actions(lab="box"), ["grow", "account_password"])
        self.assertEqual(self.actions(kind="limits"), ["resources"])
        self.assertEqual(self.actions(result="failed"), ["grow"])
        self.assertEqual(self.actions(result="denied"), ["resources"])
        self.assertEqual(self.actions(result="done"), ["account_password"])
        self.assertEqual(self.actions(who="ALI"), ["account_password"])
        self.assertEqual(self.actions(who=" operat"), ["account_password"])
        self.assertEqual(self.actions(who="nobody"), [])

    def test_a_lab_wide_change_is_not_put_on_the_account_that_happened_to_be_sent(self):
        self.log(
            line("2026-03-02 09:00:00", "lab_restart", "box", "alice"),
            line("2026-03-02 09:10:00", "maintenance_recreate", "box", "alice"),
            line("2026-03-02 09:20:00", "maintenance_recreate", "own", "alice"),
            line("2026-03-02 09:30:00", "resources", "own", "alice"),
            line("2026-03-02 09:40:00", "account_create", "box", "alice"),
            line("2026-03-02 09:50:00", "account_delete", "box", "alice"),
        )
        shown = [(e["action"], e["lab"], e["user"]) for e in self.find()["events"]]
        self.assertEqual(
            shown,
            [
                ("account_delete", "box", "alice"),
                ("account_create", "box", None),
                ("resources", "own", None),
                ("maintenance_recreate", "own", "alice"),
                ("maintenance_recreate", "box", None),
                ("lab_restart", "box", None),
            ],
        )
        self.assertEqual(self.find(who="alice")["total"], 2)

    def test_older_work_is_read_the_way_the_containers_were_then(self):
        self.log(
            line("2026-03-02 09:00:00", "maintenance_restart", "box", "alice"),
            line("2026-03-02 09:05:00", "account_create", "box", "alice"),
            line("2026-03-02 09:10:00", "lab_share", "box", "alice"),
            line("2026-03-02 09:20:00", "maintenance_restart", "box", "alice"),
            line("2026-03-02 09:25:00", "account_create", "box", "alice"),
            line("2026-03-02 09:30:00", "lab_share", "box", "alice", result="failed"),
            line("2026-03-02 09:40:00", "container_rename", "own", "alice"),
            line("2026-03-02 09:50:00", "lab_separate", "own", "alice"),
            line("2026-03-02 10:00:00", "container_rename", "own", "alice"),
        )
        shown = [(e["action"], e["user"], e["state"]) for e in self.find()["events"]]
        self.assertEqual(
            shown,
            [
                ("container_rename", "alice", "done"),
                ("lab_separate", None, "accepted"),
                ("container_rename", None, "done"),
                ("lab_share", None, "failed"),
                ("account_create", None, "done"),
                ("maintenance_restart", None, "done"),
                ("lab_share", None, "accepted"),
                ("account_create", None, "accepted"),
                ("maintenance_restart", "alice", "done"),
            ],
        )
        # Also when the change itself is not among what is asked for.
        self.assertEqual(self.find(who="alice", lab="box")["total"], 1)

    def test_background_work_tells_how_it_ended_not_only_that_it_was_taken(self):
        self.log(
            line("2026-03-02 09:00:02", "gpu_reconfigure", "box", "alice"),
            line("2026-03-02 10:00:02", "backup", "box", "alice"),
            line("2026-03-02 11:00:02", "environment_apply", "box", "alice"),
            line("2026-03-02 12:00:02", "account_backup", "box", "alice"),
            line("2026-03-02 13:00:02", "lab_share", "own", "alice"),
            line("2026-03-02 14:00:02", "grow", "box"),
        )
        self.job("a", lab="box", kind="gpu", state="failed", time="2026-03-02 09:00:01", message="reason")
        self.job("b", lab="box", state="complete", time="2026-03-02 10:00:00", message="saved", path="/raid/backup")
        self.job("c", lab="box", kind="environment", state="running", time="2026-03-02 11:00:02", message="working")
        self.job("d", lab="box", kind="account", account="alice", state="interrupted", time="2026-03-02 12:00:01")
        # Another lab's job, one of another kind and one from long before are not this work's.
        self.job("e", lab="box", kind="layout", state="complete", time="2026-03-02 13:00:01")
        self.job("f", lab="own", kind="gpu", state="complete", time="2026-03-02 13:00:01")
        self.job("g", lab="own", kind="layout", state="complete", time="2026-03-02 12:00:01")
        self.state.joinpath("jobs", "h.json").write_text("{broken", encoding="utf-8")
        found = {e["action"]: e for e in self.find()["events"]}
        self.assertEqual(
            {k: e["state"] for k, e in found.items()},
            dict(
                gpu_reconfigure="failed",
                backup="done",
                environment_apply="running",
                account_backup="interrupted",
                lab_share="accepted",
                grow="done",
            ),
        )
        self.assertEqual(found["gpu_reconfigure"]["job"], dict(id="a", message="reason", path=None))
        self.assertEqual(found["backup"]["job"]["path"], "/raid/backup")
        self.assertIsNone(found["lab_share"]["job"])
        self.assertEqual(self.actions(result="failed"), ["account_backup", "gpu_reconfigure"])
        self.assertEqual(self.actions(result="running"), ["environment_apply"])
        self.assertEqual(self.actions(result="done"), ["grow", "backup"])

    def test_the_nearest_job_before_the_line_is_the_one_it_started(self):
        self.log(
            line("2026-03-02 09:00:10", "gpu_reconfigure", "box", "alice"),
            line("2026-03-02 09:00:40", "gpu_reconfigure", "box", "alice"),
        )
        self.job("a", lab="box", kind="gpu", state="failed", time="2026-03-02 09:00:09")
        self.job("b", lab="box", kind="gpu", state="complete", time="2026-03-02 09:00:39")
        self.assertEqual([e["state"] for e in self.find()["events"]], ["done", "failed"])

    def test_new_accounts_and_new_labs(self):
        asked = int(time.mktime(time.strptime("2026-03-02 12:00:00", "%Y-%m-%d %H:%M:%S")))
        self.log(
            line("2026-03-02 09:00:30", "account_create", "box", "alice"),
            line("2026-03-02 10:00:01", "account_create", "own", "bob"),
            line("2026-03-02 11:00:01", "account_create", "own", "bob"),
            line("2026-03-02 12:00:00", "provision_submit"),
        )
        # A backup shortly before is not the making of an account.
        self.job("a", lab="box", kind="account", account="alice", state="failed", time="2026-03-02 09:00:00")
        self.job("b", lab="own", kind="account", account="carol", port=2210, state="complete", time="2026-03-02 10:00:00")
        self.job("provision-%d" % (asked * 10**9 + 9 * 10**8), lab="fresh", kind="provision", state="complete")
        submitted, without_job, made, shared = self.find()["events"]
        self.assertEqual((submitted["lab"], submitted["state"]), ("fresh", "done"))
        self.assertEqual((without_job["user"], without_job["state"]), (None, "accepted"))
        self.assertEqual((made["user"], made["state"]), ("carol", "done"))
        # In a shared container the account is there as soon as the request is answered.
        self.assertEqual((shared["user"], shared["state"], shared["job"]), (None, "done", None))
        self.assertEqual(self.actions(who="carol"), ["account_create"])
        self.assertEqual(self.actions(lab="fresh"), ["provision_submit"])

    def test_pages(self):
        self.log(*(line("2026-03-02 09:%02d:%02d" % (n // 60, n % 60), "grow", "box") for n in range(120)))
        first, last = self.find(), self.find(page="3")
        self.assertEqual((first["total"], first["pages"], first["page"], len(first["events"])), (120, 3, 1, 50))
        self.assertEqual(first["events"][0]["time"], "2026-03-02 09:01:59")
        self.assertEqual((last["page"], len(last["events"]), last["events"][-1]["time"]), (3, 20, "2026-03-02 09:00:00"))
        self.assertEqual(self.find(page=99)["page"], 3)
        self.assertEqual(self.find(page=-1)["page"], 1)

    def test_reading_records_leaves_no_record_and_takes_no_lock(self):
        self.log(line(time.strftime("%Y-%m-%d %H:%M:%S"), "grow", "box"))
        today = time.strftime("%Y-%m-%d")
        before = self.state.joinpath("audit.jsonl").read_bytes()
        with patch.object(broker, "STATE", self.state), patch.object(broker, "config", return_value=dict(labs=LABS)):
            good = broker.process_request(dict(action="records", start=today, end=today))
            bad = broker.process_request(dict(action="records", start="never", end=today))
        self.assertEqual((good["ok"], good["data"]["total"], bad["ok"]), (True, 1, False))
        self.assertEqual(self.state.joinpath("audit.jsonl").read_bytes(), before)
        import session_worker

        self.assertIn("records", session_worker.READS)

    def test_alerts_name_accounts_only_where_each_has_its_own_container(self):
        labs = [dict(id="box", title="Box", account_layout="shared"), dict(id="own", title="Own", account_layout="separate")]
        at = int(time.mktime((2026, 3, 2, 9, 1, 30, 0, 0, -1)))
        found = [dict(ts=at, kind=kind, lab=lab, subjects=["alice", "bob"]) for kind, lab in [("stopped", "box"), ("stopped", "own"), ("storage_high", "own"), ("new_kind", "gone")]]
        rows = activity_view.alerts(found, labs)
        self.assertEqual([(r["title"], r["accounts"]) for r in rows], [("Box", []), ("Own", ["alice", "bob"]), ("Own", []), ("gone", [])])
        self.assertEqual({r["time"] for r in rows}, {"2026-03-02 09:01"})
        self.assertEqual([r["mark"] for r in rows], ["is-warn"] * 4)
        self.assertEqual(rows[3]["text"], "new_kind")
        # One name of several is from the time before the lab shared its container.
        labs = [dict(id="box", account_layout="shared", users=["alice", "bob"]), dict(id="one", account_layout="shared", users=["carol"])]
        found = [dict(ts=at, kind=kind, lab=lab, subjects=[name]) for kind, lab, name in [("stopped", "box", "alice"), ("stopped", "one", "carol"), ("storage_high", "box", "Box")]]
        self.assertEqual([r["accounts"] for r in activity_view.alerts(found, labs)], [["alice"], [], []])

    def test_heavy_network_use_names_its_accounts_and_leads_to_the_records(self):
        labs = [dict(id="box", title="Box", account_layout="shared", users=["alice", "bob"])]
        found = [dict(ts=0, kind=kind, lab=lab, subjects=names) for kind, lab, names in [("network_heavy:93400000", "box", ["bob", "alice"]), ("network_heavy:60000000", "box", [""]), ("stopped", "box", [""]), ("storage_high", "box", ["Box"]), ("mount_missing", "gone", ["Gone"]), ("network_heavy:60000000", "gone", ["carol"])]]
        rows = activity_view.alerts(found, labs)
        self.assertEqual([r["accounts"] for r in rows], [["bob", "alice"], [], [], [], [], ["carol"]])
        self.assertEqual([r["rate"] for r in rows], [93400000, 60000000, None, None, None, 60000000])
        # The pages of a lab that is gone are gone too.
        self.assertEqual([r["about"] for r in rows], ["network", "network", "container", "disk", "", "network"])

    def test_a_change_inside_a_container_names_the_account(self):
        labs = [dict(id="box", title="Box", account_layout="shared", users=["alice", "bob"])]
        kinds = ["account_found", "account_gone", "account_admin", "account_plain"]
        rows = activity_view.alerts([dict(ts=0, kind=kind, lab="box", subjects=["carol", "dave"]) for kind in kinds], labs)
        self.assertEqual([(r["accounts"], r["about"]) for r in rows], [(["carol", "dave"], "account")] * 4)
        # Who came is no reason to have a look, but who is gone or can do everything now is.
        self.assertEqual([r["mark"] for r in rows], ["", "is-warn", "is-warn", ""])

    def test_work_on_an_account_is_called_what_it_is(self):
        """The words of a job that failed do not tell what it was. Jobs from before do not say it."""
        for job, name in [
            (dict(action="account_number", state="failed", message="reason"), "계정 번호 변경"), (dict(action="account_home", state="complete", message="개인 폴더 만들기 완료"), "개인 폴더 변경"),
            (dict(action="account_delete", state="complete", message="계정 삭제 완료 · 복구 백업 보관"), "계정 삭제"), (dict(state="complete", message="계정과 개인 폴더 삭제 완료 · 복구 백업 보관"), "계정 삭제"),
            (dict(state="complete", message="계정 백업 완료"), "개인 폴더 백업"),
        ]:
            with self.subTest(job=job):
                self.assertEqual(activity_view.job_words(dict(job, kind="account"))["name"], name)
        # What is left to do is told, although the work is done.
        left = dict(kind="account", action="account_home", state="complete", message="개인 폴더 옮기기 완료, 이전 폴더 확인 필요: /srv/x")
        self.assertEqual(activity_view.job_words(left)["said"], left["message"])

    def test_two_jobs_of_one_account_are_not_mixed_up(self):
        self.log(line("2026-03-02 09:00:01", "account_home", "box", "alice"), line("2026-03-02 09:00:20", "account_number", "box", "alice"))
        self.job("a", lab="box", kind="account", account="alice", action="account_home", state="failed", time="2026-03-02 09:00:01")
        self.job("b", lab="box", kind="account", account="alice", action="account_number", state="complete", time="2026-03-02 09:00:01")
        self.assertEqual([(e["action"], e["state"], e["user"]) for e in self.find()["events"]], [("account_number", "done", "alice"), ("account_home", "failed", "alice")])

    def test_an_alert_names_the_limit_it_was_measured_against(self):
        import telemetry

        kinds = ["storage_high", "storage_high:85%", "network_heavy:93400000", "network_heavy:93400000:80x5", "mount_missing", "new:kind:1x"]
        rows = activity_view.alerts([dict(ts=0, kind=kind, lab="own", subjects=[""]) for kind in kinds], [dict(id="own")])
        whole = lambda r: r["text"].format(**r["limits"])
        self.assertEqual(
            [whole(r) for r in rows],
            ["디스크 90% 이상", "디스크 85% 이상", "네트워크 50 MB/s 이상(3분 연속)", "네트워크 80 MB/s 이상(5분 연속)", "디스크 연결 끊김", "new:kind:1x"],
        )
        self.assertEqual([r["rate"] for r in rows], [None, None, 93400000, 93400000, None, None])
        # The collector writes no limit as long as it is one of those from before it could be set.
        self.assertEqual(activity_view.OLD_LIMITS, dict(zip(("percent", "rate", "minutes"), telemetry.OLD_LIMITS.values())))
        # An alert without a lab is about the server's own disk.
        server = activity_view.alerts([dict(ts=0, kind="storage_high:85%", lab="", subjects=[""])], [])[0]
        self.assertEqual((server["lab"], server["about"], server["accounts"]), ("", "cleanup", []))

    def test_every_kind_and_result_can_be_shown(self):
        self.assertEqual({kind for kind, _ in activity_view.ACTIONS.values()}, set(activity_view.KINDS))
        self.assertLessEqual(set(activity_view.JOBS), set(activity_view.ACTIONS))
        self.assertLessEqual(set().union(*activity_view.RESULTS.values()), set(activity_view.OUTCOMES))
        labels = [label for _, label in activity_view.ACTIONS.values()] + list(activity_view.KINDS.values())
        labels += list(activity_view.OUTCOMES.values()) + [label for label, *_ in activity_view.ALERTS.values()]
        labels += [activity_view.LEVELS[mark] for _, mark, _ in activity_view.ALERTS.values()]
        labels += [word for words in activity_view.SETTINGS.values() for word in words]
        from i18n import TRANSLATIONS

        for label in labels:
            self.assertIn(label, TRANSLATIONS["en"])

    def test_every_step_of_a_job_is_in_both_language_tables(self):
        from i18n import TRANSLATIONS

        written = set()
        for file in pathlib.Path(activity_view.__file__).parent.glob("*.py"):
            code = file.read_text(encoding="utf-8")
            if '"jobs"' in code:
                # Some end with the reason of the error, or else with a sentence of their own.
                written.update(re.findall(r'(?:progress\(|message=(?:str\(\w+\)\s*if isinstance\([^"]*\)\s*else\s*)?)\s*"([^"]+)"', code))
        self.assertGreater(len(written), 30)
        for words in written:
            for table in TRANSLATIONS.values():
                self.assertIn(words.rstrip(": "), table)


if __name__ == "__main__":
    unittest.main()
