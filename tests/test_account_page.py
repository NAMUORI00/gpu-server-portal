"""The accounts page of a laboratory whose container has account files of its own: what it says about each account, what it
offers, and that it reads the same in both languages."""

import html
import html.parser
import json
import os
import pathlib
import re
import sys
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app"))
import test_navigation
from test_container_accounts import GROUP, Laboratory

import account_changes, account_view, container_accounts, hotops, i18n

SCRIPT = (pathlib.Path(account_view.__file__).parent / "static/review.js").read_text(encoding="utf-8")


class Shown(html.parser.HTMLParser):
    """What somebody can read on a page or hear about it, and the words that its scripts show later."""

    def __init__(self, page):
        super().__init__()
        self.words, self.later, self.hidden = [], [], False
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        self.hidden = tag in ("script", "style")
        for name, value in attrs:
            if name in ("placeholder", "aria-label", "title", "alt") and value:
                self.words.append(value)
            if name in ("data-submit-label", "data-review-note") and value:
                self.later.append(value)

    def handle_endtag(self, tag):
        self.hidden = False

    def handle_data(self, data):
        if not self.hidden and data.strip():
            self.words.append(data.strip())


class Page(Laboratory):
    """The real page about the accounts that are really in the files of the test."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        test_navigation.NavigationTests.setUpClass()

    def setUp(self):
        super().setUp()
        self.config.update(ReadonlyRootfs=False)
        self.pages = test_navigation.NavigationTests()
        self.pages.call = self.answer
        self.pages.setUp()
        self.addCleanup(self.pages.doCleanups)
        self.answers = {}

    def answer(self, request):
        action = request["action"]
        if action in self.answers:
            self.pages.calls.append(request)
            raise self.answers[action]
        if action == "container_accounts":
            self.pages.calls.append(request)
            container_accounts.follow(request["lab"])
            return container_accounts.view(request)
        if action in ("status", "catalog"):
            self.listed()
        return test_navigation.NavigationTests.call(self.pages, request)

    def listed(self):
        """What the broker says about the laboratory: whoever is on the list at this moment."""
        users = [dict(user, status="running", missing=(user.get("missing") or {}).get("since", "")) for user in self.spec["users"]]
        self.pages.data["labs"][0].update(users=users, account_layout="shared", account_backend="native_etc", root_access=True, storage_gb=100, used_gb=10)
        self.pages.catalog["labs"][0].update(
            account_backend="native_etc", administrators=["alice"], users=[
                dict(name=user["name"], container="box", hostname="box", id="abc123", started="time", image="image:test", missing=user["missing"], cpu=2 if user["name"] == "carol" else None)
                for user in users
            ],
        )

    def open(self, path="/labs/alpha/accounts", language="ko"):
        with self.pages.client.session_transaction() as session:
            session["language"] = language
        answer = self.pages.client.get(path)
        self.assertEqual(answer.status_code, 200)
        return answer.get_data(as_text=True)

    def rows(self, page):
        """Per account what its line says: (what it is found with, the words about it, whether it stands there at first)."""
        found = {}
        for row in re.findall(r"<tr [^>]*data-account-row.*?</tr>", page, re.S):
            name = html.unescape(re.search(r'translate="no">([^<]*)<', row)[1])
            marks = re.search(r'<td class="account-marks">(.*?)</td>', row, re.S)
            words = [html.unescape(word) for word in re.findall(r"<span[^>]*>([^<]*)</span>", marks[1])] if marks else None
            found[name] = (re.search(r'data-kinds="([^"]*)"', row)[1].split(), words, " hidden>" not in row.split("\n")[0])
        return found

    def window(self, page, name):
        found = re.search(r'<dialog class="drawer[^"]*" id="account-%s".*?</dialog>' % re.escape(html.escape(name)), page, re.S)
        return found and found[0]

    def forms(self, window):
        """What can be sent from a window: the action, how the account is, and what the page knew. Only what is not greyed out."""
        found = {}
        for tag, form in re.findall(r"<form([^>]*)>(.*?)</form>", window, re.S):
            fields = {name: html.unescape(value) for name, value in re.findall(r'type="hidden" name="(\w+)" value="([^"]*)"', form)}
            kinds = re.search(r'data-kinds="([^"]*)"', tag)
            if not re.search(r"<button[^>]* disabled", form):
                self.assertEqual((fields["lab"], fields["confirm"], fields["csrf"]), ("alpha", "alpha", "test-csrf"))
                found[fields["action"]] = (fields["user"], kinds and kinds[1], fields.get("expected"))
        return found

    def everybody(self):
        """One account of every kind there is."""
        self.add("carol", 12003, groups=[GROUP], comment="Carol C")
        self.add("dave", 12004, groups=[GROUP, "sudo"])
        self.add("closed", 12005)
        self.add("locked", 12006, secret="!$6$word", groups=[GROUP], shell="/usr/sbin/nologin")
        self.add("expired", 12007, groups=[GROUP], expires="19000")
        self.add("empty", 12008, secret="!", groups=[GROUP])
        self.add("none", 12010, groups=[GROUP], folder=False)
        self.add("left", 12011, groups=[GROUP], folder=False)
        self.folder("/home/left", 12099, 12099)
        self.add("aside", 12012, groups=[GROUP], home="/home/team/aside")
        self.add("outside", 12013, groups=[GROUP], home="/srv/outside")
        self.add("shared", 12015, groups=[GROUP], home="/home/carol")
        self.add("blocked", 12016, groups=[GROUP], folder=False)
        (self.disk / "blocked").write_text("a file")
        self.add("twin", 12002, gid=12002, groups=[GROUP])
        self.add("toor", 0, home="/root")
        self.add("service", 300, home="/srv/service")
        self.add("lab.guest", 12017, groups=[GROUP])
        self.add("홍길동", 12018, groups=[GROUP])
        self.add("a b", 12019, groups=[GROUP])
        self.add("gone", 12020)
        self.add("lost", 12021)
        container_accounts.follow()
        hotops.dispatch(dict(action="account_metadata", lab="alpha", confirm="alpha", user="lost", notes="kept"))
        self.remove("gone")
        self.remove("lost", folder=True)
        container_accounts.follow()


class Accounts(Page):
    def test_the_list_says_what_is_out_of_the_ordinary(self):
        self.everybody()
        found = self.rows(self.open())
        self.assertEqual({name: words for name, (_, words, _) in found.items()}, {
            "alice": [], "bob": ["번호(UID) 겹침"], "carol": ["컨테이너에서 만듦"], "dave": ["컨테이너 관리자", "컨테이너에서 만듦"],
            "closed": ["SSH 꺼짐", "컨테이너에서 만듦"], "locked": ["잠김", "컨테이너에서 만듦"], "expired": ["사용 기간 끝남", "컨테이너에서 만듦"],
            "empty": ["비밀번호 없음", "컨테이너에서 만듦"], "none": ["개인 폴더 없음", "컨테이너에서 만듦"], "left": ["개인 폴더 주인 다름", "컨테이너에서 만듦"],
            "aside": ["개인 폴더 위치 다름", "컨테이너에서 만듦"], "outside": ["개인 폴더 위치 다름", "컨테이너에서 만듦"], "shared": ["개인 폴더 함께 사용", "컨테이너에서 만듦"],
            "blocked": ["개인 폴더 확인 필요", "컨테이너에서 만듦"], "twin": ["번호(UID) 겹침", "컨테이너에서 만듦"],
            "toor": ["번호(UID) 겹침", "개인 폴더 위치 다름", "SSH 꺼짐", "컨테이너에서 만듦"], "service": ["시스템 번호(UID) 사용", "개인 폴더 위치 다름", "SSH 꺼짐", "컨테이너에서 만듦"],
            "lab.guest": ["컨테이너에서 만듦"], "홍길동": ["컨테이너에서 만듦"], "a b": ["ID에 쓸 수 없는 문자"], "gone": ["컨테이너에 없음"], "lost": ["컨테이너에 없음"],
            **{name: [] for name in ("root", "daemon", "sync", "nobody", "sshd", "ubuntu")},
        })
        # The system's own accounts are there when somebody asks for them. All the others are there at once.
        system = {name for name, (kinds, _, shown) in found.items() if not shown}
        self.assertEqual(system, {"root", "daemon", "sync", "nobody", "sshd", "ubuntu"})
        self.assertEqual({name for name, (kinds, _, _) in found.items() if "system" in kinds}, system)
        self.assertEqual({name for name, (kinds, _, _) in found.items() if "people" in kinds}, found.keys() - system)
        self.assertEqual({name for name, (kinds, words, _) in found.items() if "look" in kinds}, {
            "bob", "none", "left", "aside", "outside", "shared", "blocked", "twin", "toor", "service", "a b", "gone", "lost"})
        self.assertNotIn("made", found["alice"][0])
        self.assertIn("made", found["carol"][0])

    def test_every_window_offers_what_fits_its_account(self):
        self.everybody()
        page = self.open()
        self.assertIsNone(self.window(page, "a b"))
        usual = dict(account_metadata=(None, None), account_password=(None, None), account_backup=(None, None))
        on, off = dict(account_ssh_on=("", None)), dict(account_ssh_off=("", None))
        give, take = dict(account_admin_on=("", None)), dict(account_admin_off=("", None))
        whole = dict(account_delete=("whole", None))
        bare = dict(account_delete=("bare", None), account_metadata=(None, None), account_password=(None, None))
        apart = dict(bare, account_delete=("apart", None))
        for name, offered in {
            "alice": {**usual, **off, **give, **whole}, "dave": {**usual, **off, **take, **whole}, "closed": {**usual, **on, **give, **whole},
            "locked": {**usual, "account_ssh_on": ("locked shell", None), **give, **whole},
            "expired": {**usual, "account_ssh_on": ("expired", None), **give, **whole},
            "empty": {**usual, **off, "account_admin_on": ("empty", None), **whole},
            "none": {**bare, **off, **give, "account_home": ("none", "none")},
            "left": {**usual, **off, **give, **whole, "account_home": ("left", "left")},
            "aside": {**apart, **off, **give, "account_home": ("aside", "aside")},
            "outside": {**apart, **off, **give, "account_home": ("outside", "outside")},
            "shared": {**apart, **off, **give, "account_home": ("shared", "shared")},
            "blocked": {**apart, **off, **give},
            # Its files are counted for the other one that has the number, so that one keeps it.
            "bob": {**usual, **off, **give, **whole}, "twin": {**usual, **off, **give, **whole, "account_number": ("other files", "12002")},
            "toor": dict(account_metadata=(None, None), account_password=(None, None), account_number=("root new", "0")),
            "service": {**apart, **on, **give, "account_number": ("other files", "300"), "account_home": ("outside", "outside")},
            "lab.guest": {**usual, **off, **give, **whole}, "홍길동": {**usual, **off, **give, **whole},
            "gone": dict(account_metadata=(None, None), account_backup=(None, None), account_restore=("left", None), account_forget=("left", None), account_delete=("left", None)),
            "lost": dict(account_metadata=(None, None), account_restore=("new", None), account_forget=("", None)),
            # Those of the system are not on the list and have no information there. What the container works with stays.
            "root": dict(account_password=(None, None)), "daemon": {"account_password": (None, None), "account_ssh_on": ("empty shell", None), "account_admin_on": ("empty", None)},
        }.items():
            with self.subTest(name=name):
                found = self.forms(self.window(page, name))
                self.assertEqual({user for user, *_ in found.values()}, {name})
                self.assertEqual({action: tuple(more) for action, (_, *more) in found.items()}, offered)

    def test_carol_has_somebody_in_her_folder(self):
        """It cannot go before that account has a folder of its own."""
        self.everybody()
        window = self.window(self.open(), "carol")
        self.assertNotIn("account_delete", self.forms(window))
        self.assertIn("shared 계정의 개인 폴더가 이 계정의 폴더에 있습니다.", window)

    def test_without_sudo_in_the_container_the_page_leads_to_the_change_of_the_environment(self):
        self.config.update(ReadonlyRootfs=True)
        self.edit("group", "sudo", 3, "bob")
        page = self.open()
        self.assertNotIn("account_admin_on", self.forms(self.window(page, "alice")))
        self.assertIn('<span>지금 개발환경에서는 쓸 수 없습니다.</span> <a href="/containers/alpha/images">', self.window(page, "alice"))
        self.assertIn("account_admin_off", self.forms(self.window(page, "bob")))
        self.assertEqual(self.rows(page)["bob"][1], [])

    def test_nothing_is_left_untranslated(self):
        self.everybody()
        for config in (dict(ReadonlyRootfs=False), dict(ReadonlyRootfs=True)):
            self.config.update(config)
            korean, english = self.open(), self.open(language="en")
            shown = Shown(english)
            # The other language is called by its own name, and so is a person.
            self.assertEqual([words for words in shown.words if re.search("[가-힣]", words.replace("한국어", "").replace("홍길동", ""))], [])
            for words in shown.later:
                self.assertIn(words, i18n.TRANSLATIONS["en"])
            # The same accounts with the same buttons, whatever the language.
            self.assertEqual(self.rows(korean).keys(), self.rows(english).keys())
            for name in ("bob", "twin", "gone", "toor", "outside"):
                self.assertEqual(self.forms(self.window(korean, name)), self.forms(self.window(english, name)))
            # Every place for a name or a folder in a sentence is filled.
            self.assertEqual([words for words in shown.words + Shown(korean).words if re.search(r"\{\w+\}", words)], [])

    def test_the_accounts_are_read_before_the_list_so_that_new_ones_are_on_it(self):
        self.add("carol", 12003, groups=[GROUP])
        self.assertIn("carol", self.rows(self.open()))
        asked = [call["action"] for call in self.pages.calls if call["action"] != "linux_session"]
        self.assertEqual(asked[0], "container_accounts")
        self.assertIn('data-account-usage="carol"', self.open())
        # Only this page asks for them.
        self.pages.calls.clear()
        self.open("/labs/alpha")
        self.assertNotIn("container_accounts", [call["action"] for call in self.pages.calls])

    def test_when_they_cannot_be_read_the_page_shows_the_list_it_has(self):
        self.answers["container_accounts"] = ValueError("test")
        page = self.open()
        self.assertIn("컨테이너의 계정을 읽지 못해 마지막으로 확인한 목록을 보여 줍니다.", page)
        self.assertEqual(self.rows(page), {"alice": (["people", "blank"], None, True), "bob": (["people", "blank"], None, True)})
        self.assertEqual(list(self.forms(self.window(page, "alice"))), ["account_metadata", "account_password", "account_backup", "account_delete"])

    def test_a_name_from_the_container_is_never_taken_for_a_part_of_the_page(self):
        """The signs of HTML can be in the name of a person, in a folder and in an ID."""
        self.add("<b>x</b>", 12030, comment="<img src=x>", groups=[GROUP])
        self.add("carol", 12003, comment="<img src=x>", home='/srv/"><script>', groups=[GROUP])
        page = self.open()
        self.assertIn("carol", self.rows(page))
        self.assertIn("<b>x</b>", self.rows(page))
        for piece in ("<img src=x", '"><script>', "<b>x"):
            self.assertNotIn(piece, page)

    def test_what_is_asked_for_goes_back_to_the_accounts(self):
        for action in [*account_changes.ACTIONS, "account_password", "account_delete", "account_metadata", "account_create"]:
            with self.subTest(action=action):
                sent = dict(csrf="test-csrf", action=action, lab="alpha", confirm="alpha", user="carol", expected="own")
                with patch.object(self.pages.web, "call", return_value=dict(message="done", username="review")) as call:
                    answer = self.pages.client.post("/hot-action", data=sent)
                self.assertEqual((answer.status_code, answer.headers["Location"]), (302, "/labs/alpha/accounts"))
                asked = next(said.args[0] for said in call.call_args_list if said.args[0]["action"] == action)
                self.assertEqual((asked["user"], asked["expected"]), ("carol", "own"))

    def test_other_pages_leave_out_who_is_gone(self):
        """Nothing can be measured, limited or handed out for an account that is not there."""
        self.add("carol", 12003, groups=[GROUP])
        container_accounts.follow()
        self.remove("carol")
        container_accounts.follow()
        settings = self.root / "web.json"
        settings.write_text(json.dumps(dict(access_host="server.test")))
        environment = patch.dict(os.environ, H200_WEB_CONFIG=str(settings))
        environment.start()
        self.addCleanup(environment.stop)
        for path in ("/labs/alpha/gpu", "/labs/alpha/limits", "/containers/alpha/images", "/containers/alpha/maintenance", "/manual?lab=alpha"):
            for language in ("ko", "en"):
                with self.subTest(path=path, language=language):
                    page = self.open(path, language)
                    self.assertIn("alice", page)
                    self.assertNotIn("carol", page)


class Words(Laboratory):
    def test_the_confirmation_knows_every_action_and_every_kind(self):
        """What a window sends along as data-kinds has its lines in review.js, and each of them is in both languages."""
        named = SCRIPT[SCRIPT.index("const OF_ACCOUNT = {"):SCRIPT.index("const CLEANED = {")]
        for action in account_changes.ACTIONS:
            self.assertRegex(SCRIPT, r"\b%s: \[" % action)
        for action, kinds in dict(
            account_ssh_on=("locked", "expired", "empty", "shell"), account_admin_on=("empty",), account_home=("none", "shared", "left", "aside", "outside"),
            account_number=("root", "other", "files", "new"), account_restore=("new", "left"), account_forget=("left",), account_delete=("whole", "left", "bare", "apart"),
        ).items():
            part = re.search(r"\n    %s: \{(.*?)(?:\n    \}| \}),\n" % action, named, re.S)[1]
            self.assertEqual(set(re.findall(r"(?:^|\n\s+|\s)(\w+): (?:\[|BARE)", part)), set(kinds), action)
        lines = re.findall(r'\["(?:bad|warn|info|ok)",\s*"([^"]+)"\]', SCRIPT)
        self.assertGreater(len(lines), 60)
        for line in lines:
            with self.subTest(line=line):
                self.assertIn(line, i18n.TRANSLATIONS["en"])
                self.assertIn(line, i18n.TRANSLATIONS["ko"])
