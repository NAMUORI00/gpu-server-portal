"""The pages around the clean-up of Docker's disk: what they show, ask the server for and send."""

import html
import json
import re
import unittest
from unittest.mock import patch

import test_navigation

import activity_view, i18n

Pages = test_navigation.NavigationTests.__dict__  # not the class itself, or its tests would run here once more
KEY = "0a1b2c3d"
BOX = "a" * 64


def job(state="complete", **more):
    return dict(dict(id="c1", lab=None, kind="cleanup", state=state, message={"complete": "정리 완료", "running": "정리 중"}.get(state, ""),
        time="2026-03-02 10:00:00", total=4, done=4, freed=85.7e9, left=[],
        removed=[dict(kind="container", names=["trial"]), dict(kind="image", names=["tool:1", "tool:latest"]), dict(kind="cache", names=[])]), **more)


class CleanupPages(unittest.TestCase):
    setUpClass = Pages["setUpClass"]
    setUp = Pages["setUp"]

    def call(self, request):
        answers = dict(docker_disk=self.disk, docker_detail=self.detail, disk_cleanup=dict(message="정리를 시작했습니다."))
        if request["action"] not in answers:
            return Pages["call"](self, request)
        self.calls.append(request)
        answer = answers[request["action"]]
        if isinstance(answer, Exception):
            raise answer
        return answer

    disk = dict(disk=dict(path="/var/lib/docker", system=True, total=10, used=5), parts=[], rows=[], counts=dict(free=0, stay=0), measured=None, measuring=True)

    def line(self, **more):
        return dict(dict(kind="container", ids=[BOX], names=["trial"], key=KEY, why="", way="", bytes=80.2e9, lab=None), **more)

    def show(self, line, state="exited", lab=None, language="ko"):
        self.detail = dict(id=BOX, name="it's <trial>", image="tool:1", lab=lab, cleanup=line, state=state, started="2026-03-01T01:00:00Z",
            restarts=0, policy="no", ports={}, networks=["bridge"], mounts=[], stats=None, gpus=[], processes=[], memory_gib=2016)
        with self.client.session_transaction() as session:
            session["language"] = language
        return self.client.get("/containers/docker/" + BOX).get_data(as_text=True)

    detail = None

    # ------------------------------------------------------------ the page of the disk
    def test_the_page_hands_the_list_to_its_script_and_changes_nothing(self):
        self.disk = dict(self.disk, rows=[self.line(names=["</script>'\""])], counts=dict(free=1, stay=0))
        page = self.client.get("/containers/docker/cleanup")
        text = page.get_data(as_text=True)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(json.loads(html.unescape(re.search(r"data-found='([^']*)'", text)[1])), self.disk)
        self.assertEqual({one["action"] for one in self.calls} - {"linux_session"}, {"docker_disk", "catalog"})
        self.assertIn('<a href="/containers/docker/cleanup" class="active" aria-current="page">', text)
        for name in ("csrf", "action", "picks", "ack_delete", "next"):
            self.assertRegex(text, r'<input type="hidden" name="%s"' % name)
        # Nothing is agreed to beforehand, and without a script nothing can be sent.
        self.assertNotRegex(text, r'name="ack_delete"[^>]*value')
        self.assertRegex(text, r'<button class="danger" disabled>')

    def test_the_page_asks_again_by_itself_and_hears_why_not(self):
        self.assertEqual(self.client.get("/api/docker/disk").get_json(), self.disk)
        self.disk = ValueError("관리 기록을 읽지 못해 정리할 항목을 정할 수 없습니다.")
        answer = self.client.get("/api/docker/disk")
        self.assertEqual((answer.status_code, answer.get_json()["error"]), (400, str(self.disk)))

    def test_the_page_says_why_it_cannot_open(self):
        for language, words in (("ko", ("관리 기록을 읽지 못해 정리할 항목을 정할 수 없습니다.", "다시 시도")), ("en", ("Try again",))):
            with self.client.session_transaction() as session:
                session["language"] = language
            self.disk = ValueError("관리 기록을 읽지 못해 정리할 항목을 정할 수 없습니다.")
            page = self.client.get("/containers/docker/cleanup")
            self.assertEqual(page.status_code, 500)
            for one in words:
                self.assertIn(one, page.get_data(as_text=True))
            self.assertIn('href="/containers/docker/cleanup"', page.get_data(as_text=True))
        # While another task keeps the server busy it says that, as every page does.
        self.disk = ValueError(self.web.BUSY)
        with patch.dict(self.web.app.config, PROPAGATE_EXCEPTIONS=False), self.assertLogs(self.web.app.logger, "ERROR"):
            self.assertEqual(self.client.get("/containers/docker/cleanup").status_code, 503)

    def test_what_is_chosen_reaches_the_server_as_it_is(self):
        sent = lambda: next(one for one in self.calls if one["action"] == "disk_cleanup")
        form = dict(csrf="test-csrf", action="disk_cleanup", picks=KEY + ".ffffffff", ack_delete="yes", next="/containers/docker/cleanup")
        self.assertEqual(self.client.post("/hot-action", data=dict(form, csrf="other")).status_code, 403)
        self.assertNotIn("disk_cleanup", [one["action"] for one in self.calls])
        answer = self.client.post("/hot-action", data=form)
        self.assertEqual((answer.status_code, answer.headers["Location"]), (302, "/containers/docker/cleanup"))
        self.assertEqual((sent()["picks"], sent()["ack_delete"]), (KEY + ".ffffffff", "yes"))
        # It belongs to no lab, so without an address to go back to it leads to its own page.
        del form["next"]
        self.assertEqual(self.client.post("/hot-action", data=form).headers["Location"], "/containers/docker/cleanup")
        self.assertIn("정리를 시작했습니다.", self.client.get("/containers/docker/cleanup").get_data(as_text=True))

    # ------------------------------------------------------------ the page of one container
    def test_a_container_that_nothing_needs_can_be_deleted_from_its_page(self):
        text = self.show(self.line())
        form = re.search(r'<form method="post" action="/hot-action" data-review.*?</form>', text, re.S)[0]
        self.assertIn('name="picks" value="%s"' % KEY, form)
        self.assertNotRegex(form, r'name="ack_delete"[^>]*value')
        self.assertEqual(json.loads(html.unescape(re.search(r"data-facts='([^']*)'", form)[1])), [["컨테이너", "it's <trial>"], ["확보 용량", "80.2 GB"]])
        self.assertIn('data-kinds="container"', form)
        self.assertIn("<dt>컨테이너 용량</dt><dd>80.2 GB</dd>", text)
        self.assertNotIn("삭제할 수 없는 이유", text)
        # The window shows these words as they are, so they are in the language of the reader. Without a size there is none.
        facts = lambda text: json.loads(html.unescape(re.search(r"data-facts='([^']*)'", text)[1]))[1:]
        self.assertEqual(facts(self.show(self.line(bytes=2e6), language="en")), [["확보 용량", "under 0.1 GB"]])
        self.assertEqual(facts(self.show(self.line(bytes=None))), [])
        # What a change put aside says that the way back goes.
        self.assertIn('data-kinds="before"', self.show(self.line(way="change", lab="alpha", title="Alpha")))
        # Several of them go together, from the list. One alone has no size of its own here.
        text = self.show(self.line(way="merge", ids=[BOX, "b" * 64], names=["one", "two"]))
        self.assertNotIn('value="disk_cleanup"', text)
        self.assertIn('<a class="button" href="/containers/docker/cleanup">', text)
        self.assertNotIn("80.2 GB", text)

    def test_what_has_to_stay_says_why_and_has_no_button(self):
        for language, words in (("ko", ("삭제할 수 없는 이유", "끝나지 않은 작업에서 사용")), ("en", ("Why it cannot be deleted", "Used by an unfinished task"))):
            text = self.show(self.line(why="unsure"), language=language)
            for one in words:
                self.assertIn(one, text)
            self.assertNotIn('value="disk_cleanup"', text)
        for why, words in (("lost", "연구실 컨테이너 확인 필요"), ("protected", "변경 보호 중인 연구실"), ("policy", "조회만 하는 서버")):
            self.assertIn(words, self.show(self.line(why=why)))
        # Where the records cannot be read, no more than the number is known of it.
        text = self.show(dict(why="unread", ids=[BOX]))
        self.assertIn("관리 기록 확인 필요", text)
        self.assertNotIn('value="disk_cleanup"', text)
        for line, state, lab in ((None, "running", None), (None, "exited", "alpha")):
            self.assertNotIn('value="disk_cleanup"', self.show(line, state, lab))

    # ------------------------------------------------------------ what was done
    def test_a_clean_up_in_words(self):
        said = lambda one: self.web.job_words(one)["said"]
        cases = [
            (job(), "삭제 3개, 확보 85.7 GB", "3 deleted, 85.7 GB freed"),
            # Containers and networks are counted one by one, though several stand in one line.
            (job(removed=[dict(kind="container", names=["old-a", "old-b"]), dict(kind="network", names=["ov-1", "ov-2", "ov-3"])], freed=2e9, left=[dict(kind="network", names=["ov-4", "ov-5"])]), "삭제 5개, 확보 2 GB, 남음 2개", "5 deleted, 2 GB freed, 2 left"),
            # What could not be measured comes on top. Without any size nothing is said about it.
            (job(more=True), "삭제 3개, 확보 85.7 GB 이상", "3 deleted, 85.7 GB or more freed"),
            (job(more=True, freed=0), "삭제 3개", "3 deleted"),
            (job("running", done=1, message="정리 중"), "1/4 완료", "1 of 4 done"),
            (job(left=[dict(kind="network", names=["ov-1"])], freed=0), "삭제 3개, 확보 0 GB, 남음 1개", "3 deleted, 0 GB freed, 1 left"),
            (job("failed", removed=[], left=[dict(kind="container", names=["trial"])], freed=0, message="Docker가 삭제하지 못했습니다."), "Docker가 삭제하지 못했습니다. 삭제 0개, 확보 0 GB, 남음 1개", "Docker could not delete it. 0 deleted, 0 GB freed, 1 left"),
        ]
        for language, column in (("ko", 1), ("en", 2)):
            with self.web.app.test_request_context("/"):
                self.web.session["language"] = language
                for case in cases:
                    self.assertEqual(said(case[0]), case[column])
        with self.web.app.test_request_context("/"):
            self.assertEqual(self.web.job_words(job())["name"], "디스크 정리")
            # The job itself is left as it was written down.
            self.assertEqual(activity_view.job_words(job())["name"], "디스크 정리")

    def test_the_window_of_a_record_lists_what_went_and_what_stayed(self):
        done = job(left=[dict(kind="network", names=["ov-9"], said="network <ov-9> has active endpoints"), dict(kind="network", names=["ov-10"])])
        self.found = dict(events=[dict(time=done["time"], action="disk_cleanup", lab=None, user=None, actor="admin", state="done",
            job={key: done[key] for key in ("id", "message", "removed", "left", "freed")})], total=1, page=1, pages=1)
        text = self.client.get("/records/work").get_data(as_text=True)
        window = re.search(r"<dialog.*?</dialog>", text, re.S)[0]
        plain = " ".join(re.sub(r"<[^>]+>", " ", window).split())
        self.assertIn("삭제한 항목 컨테이너 trial 이미지 tool:1, tool:latest 빌드 캐시 확보 용량 85.7 GB 남은 항목 네트워크 ov-9, ov-10 Docker 응답 network &lt;ov-9&gt; has active endpoints", plain)
        # Without a word from Docker there is no line for it.
        for one in done["left"]:
            one.pop("said", None)
        self.assertNotIn("Docker 응답", self.client.get("/records/work").get_data(as_text=True))
        for freed, words in ((85.7e9, "85.7 GB 이상"), (0, "재지 못함")):
            self.found["events"][0]["job"].update(more=True, freed=freed)
            self.assertIn("<dt>확보 용량</dt><dd>%s</dd>" % words, self.client.get("/records/work").get_data(as_text=True))

    def test_places_in_a_text_are_filled_in_the_language_of_the_reader(self):
        with self.web.app.test_request_context("/"):
            self.assertEqual(i18n.fill("외 {n}개", n=3), "외 3개")
            self.web.session["language"] = "en"
            self.assertEqual(i18n.fill("외 {n}개", n=3), "and 3 more")
            self.assertEqual(i18n.fill("{a} unknown {b}", a="{b}", b=1), "1 unknown 1")


if __name__ == "__main__":
    unittest.main()
