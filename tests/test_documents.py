import importlib.util, json, os, pathlib, re, sys, tempfile, unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import documents, account_profile, manual_pdf


class Documents(unittest.TestCase):
    def test_home_only_guide_uses_current_allocation_and_roles(self):
        lab=dict(id='test',home_only=True,account_backend='native_etc',allocated_gb=5000,storage_gb=4959.4,users=[dict(name='person',port=2208)])
        accounts=[dict(name='person',permissions=dict(status='configured',container_sudo=False)),dict(name='manager',permissions=dict(status='configured',container_sudo=True))]
        for lang in ['ko','en']:
            d=documents.compose({'access_host':'server.test'},{},lab,accounts,lang)
            resources={r['id']:r['value'] for r in d['resources']}
            self.assertIn('5.0 TB',resources['storage'])
            self.assertIn('/home/',resources['home'])
            self.assertIn('manager',resources['permissions'])
            self.assertIn('passwd',resources['password_change'])
            self.assertNotIn('/shared',str(d))
            self.assertIn('2208',d['accounts'][0]['command'])

    def test_legacy_guide_does_not_gain_home_only_instructions(self):
        d=documents.compose({}, {}, dict(id='other',storage_gb=983.2), [])
        self.assertTrue(next(r['value'] for r in d['resources'] if r['id']=='storage').startswith('983 GB'))
        self.assertNotIn('home',{r['id'] for r in d['resources']})

    def test_missing_fields(self):
        d = documents.compose({}, {}, {"id": "test"}, [])
        self.assertEqual(d["host"], "")
        self.assertEqual(d["resources"], [])
        self.assertEqual(d["accounts"], [])
        self.assertNotIn("N/A", str(d))

    def test_config_not_request_and_no_passwords(self):
        d = documents.compose(
            {
                "access_host": "server.test",
                "document_labs": {
                    "test": {
                        "extra_fields": [
                            {
                                "id": "x",
                                "label_en": "Support",
                                "value_en": "Contact office",
                            }
                        ]
                    }
                },
            },
            {},
            {
                "id": "test",
                "users": [
                    {
                        "name": "tester",
                        "port": 2200,
                        "password": "SECRET",
                        "profile": {"display_name": "Name"},
                    }
                ],
            },
            [],
            lang="en",
        )
        self.assertEqual(d["accounts"][0]["command"], "ssh -p 2200 tester@server.test")
        self.assertNotIn("SECRET", str(d))
        self.assertEqual(d["resources"][-1]["value"], "Contact office")

    def test_version_and_input_boundaries(self):
        with self.assertRaises(ValueError):
            documents.compose(
                {"document_defaults": {"schema_version": 99}}, {}, {"id": "test"}, []
            )
        with self.assertRaises(ValueError):
            documents.compose({"access_host": "host; bad"}, {}, {"id": "test"}, [])

    def test_profile_no_invented_values(self):
        d = account_profile.clean({"password": "SECRET", "role": "root"})
        self.assertIsNone(d["joined_on"])
        self.assertNotIn("password", d)
        self.assertNotIn("role", d)

    def test_a_browser_ends_the_lines_of_a_note_with_two_signs(self):
        self.assertEqual(account_profile.clean({"notes": "first\r\nsecond"})["notes"], "first\nsecond")

    def test_profile_dates(self):
        with self.assertRaises(ValueError):
            account_profile.clean(
                {"joined_on": "2026-11-13", "expires_on": "2025-01-01"}
            )

class AccountSelection(unittest.TestCase):
    def test_excludes_account_from_rows_and_resource_details(self):
        lab=dict(id='lab',home_only=True,users=[dict(name='student',port=2208),dict(name='admin',port=2208)])
        accounts=[dict(name='student',cpu=2,permissions=dict(container_sudo=False)),dict(name='admin',cpu=8,permissions=dict(container_sudo=True))]
        for lang,limit in [('ko','최대 2 코어'),('en','Up to 2 cores')]:
            d=documents.compose({}, {}, lab, accounts,lang,selected_accounts=['student'])
            self.assertEqual([u['id'] for u in d['accounts']],['student'])
            self.assertNotIn('admin',str(d))
            self.assertTrue(next(r['value'] for r in d['resources'] if r['id']=='cpu').startswith(limit))
        self.assertEqual(len(lab['users']),2)
        self.assertEqual(len(accounts),2)
    def test_empty_and_foreign_selection_rejected(self):
        for selection in [[],['foreign']]:
            with self.assertRaises(ValueError): documents.compose({}, {}, dict(id='lab',users=[dict(name='student')]),[],selected_accounts=selection)


def guide(count=2, lang="ko", names=(), ports=(2208,), note="", limits=(None,), sudo=(), status="configured", root=False, **more):
    """The guide of a made-up lab: accounts a01, a02 ... and what the settings and the server say about them."""
    users = [dict(name="a%02d" % i if i else "root", port=ports[i % len(ports)], profile=dict(display_name=names[i] if i < len(names) else None)) for i in range(0 if root else 1, count + 1)]
    lab = dict(dict(id="lab", title="연구실", account_layout="shared", home_only=True, account_backend="native_etc", storage_gb=4959.4, gpu_indices=[0, 1], users=users), **more)
    accounts = [dict(name=u["name"], cpu=limits[i % len(limits)], ram=limits[i % len(limits)], permissions=dict(container_sudo=u["name"] in sudo, status=status)) for i, u in enumerate(users)]
    data = dict(cpu_model="Example CPU / 224 threads", memory_total_gib=2015.6, gpus=[dict(index=i, name="NVIDIA H200", total=143771) for i in range(8)])
    settings = dict(access_host="server.test", document_defaults=dict(environment_ko="Ubuntu 22.04 · Python 3.10", environment_en="Ubuntu 22.04 · Python 3.10"))
    return documents.compose(settings, data, lab, accounts, lang, note)


def facts(document):
    return {r["id"]: r["value"] for r in document["resources"]}


class Wording(unittest.TestCase):
    def test_no_signs_and_units_that_the_portal_does_not_use(self):
        for lang in ("ko", "en"):
            text = str(guide(lang=lang, limits=(16, None), sudo=["a01"], home_only=False))
            for word in ("·", "GiB", "N/A", "threads", "Orvia", "None"):
                self.assertNotIn(word, text, lang)
        self.assertNotRegex(str(guide(lang="en", title="Lab")), "[가-힣]")

    def test_amounts_are_written_as_on_the_screens(self):
        expected = json.loads((ROOT / "tests/amounts.json").read_text(encoding="utf-8"))
        for kind, write in (("disk", documents.disk), ("memory", documents.memory)):
            rows = [(amount, text) for amount, text in expected[kind] if amount is not None and "미만" not in text]
            self.assertTrue(rows)
            for amount, text in rows:
                self.assertEqual(write(amount), text, (kind, amount))

    def test_columns_follow_the_accounts(self):
        columns = lambda d: [c["id"] for c in d["columns"]]
        self.assertEqual(columns(guide()), ["id", "command"])
        one_name = guide(names=[None, "Kim"])
        self.assertEqual(columns(one_name), ["id", "display_name", "command"])
        self.assertEqual([u["display_name"] for u in one_name["accounts"]], ["Kim", ""])
        self.assertEqual(columns(guide(ports=(2201, 2202))), ["id", "port", "command"])

    def test_the_command_of_the_steps_works_for_every_reader(self):
        command = lambda d: "".join(text for text, _ in d["steps"][0]["lines"][0])
        self.assertEqual(command(guide(count=1)), "ssh -p 2208 a01@server.test")
        self.assertEqual(command(guide()), "ssh -p 2208 <ID>@server.test")
        self.assertEqual(command(guide(ports=(2201, 2202), lang="en")), "ssh -p <port> <ID>@server.test")

    def test_different_limits_name_their_accounts(self):
        self.assertEqual(facts(guide(count=3, lang="en", limits=(16, None)))["cpu"], "Example CPU\nUp to 16 cores: a01, a03\nNo limit: a02")
        self.assertEqual(facts(guide())["memory"], "2,016 GB, 모든 연구실이 제한 없이 함께 사용")

    def test_sudo_is_promised_only_where_it_works(self):
        self.assertIn("sudo", facts(guide(sudo=["a01"]))["permissions"])
        self.assertNotIn("sudo", str(guide()))
        self.assertNotIn("sudo", str(guide(sudo=["a01"], status="review")))
        # Beside root all are administrators: there is nobody without the right to name.
        everyone, both = (facts(guide(sudo=sudo, root=True))["permissions"] for sudo in (["a01", "a02"], ["a01"]))
        self.assertNotIn("a01", everyone)
        self.assertIn("sudo", everyone)
        self.assertIn("(a01)", both)

    def test_shared_folder_and_password_only_where_the_server_has_them(self):
        self.assertIn("/shared", facts(guide(home_only=False))["home"])
        self.assertNotIn("/shared", str(guide()))
        apart = guide(home_only=False, account_layout="separate")
        self.assertNotIn("/shared", str(apart))
        self.assertNotIn("password_change", facts(apart))

    def test_a_number_stays_with_its_unit_and_its_name(self):
        said = lambda text, **more: documents.lines(text, **more)[0][0][0].replace("\u00a0", "_")
        self.assertEqual(said("Ubuntu 22.04, 2,016 GB, 16 cores, 5.0 TB"), "Ubuntu_22.04, 2,016_GB, 16_cores, 5.0_TB")
        self.assertEqual(said("module load cuda 12.4", typed=False), "module load cuda 12.4")
        self.assertEqual(documents.lines("`module load cuda 12.4` for CUDA 12.4")[0], [("module load cuda 12.4", True), (" for CUDA\u00a012.4", False)])

    def test_note_keeps_its_lines_and_has_an_end(self):
        self.assertEqual(guide(note=" one\r\n\r\n\r\n\r\ntwo ")["note"], "one\n\ntwo")
        self.assertEqual(len(guide(note="가" * 600)["note"]), 600)
        with self.assertRaises(ValueError):
            guide(note="가" * 601)


class Sheet(unittest.TestCase):
    def rows(self, document, part):
        return [row for page in manual_pdf.sheet(document)["pages"] for found in page if found["id"] == part for row in found["rows"]]

    def test_twenty_accounts_stand_on_one_page_and_thirty_on_two(self):
        for lang in ("ko", "en"):
            for count, pages in ((1, 1), (2, 1), (12, 1), (20, 1), (30, 2)):
                self.assertEqual(len(manual_pdf.sheet(guide(count, lang, names=[None, "Kim"]))["pages"]), pages, (lang, count))

    def test_nothing_is_lost_or_told_twice(self):
        for count, note in ((3, ""), (12, "가 나 " * 150), (30, "one\n\ntwo"), (75, "")):
            document = guide(count, note=note)
            for part in ("steps", "accounts", "resources"):
                self.assertEqual(self.rows(document, part), document[part], (count, part))
            told = "\n".join(self.rows(document, "note"))
            self.assertEqual(told.split(), document["note"].split())
            titles = [part["id"] for page in manual_pdf.sheet(document)["pages"] for part in page if part["titled"]]
            self.assertEqual(titles, ["steps", "accounts", "resources"] + ["note"] * bool(note))

    def test_pages_hold_their_rows_and_repeat_the_head_of_the_table(self):
        for count in (22, 30, 75):
            _, pages = manual_pdf._pages(guide(count, names=[None, "A name that needs more than one line of its column"]))
            for page in pages:
                lowest = manual_pdf.HEIGHT - manual_pdf.TOP
                for _, strip, top in page:
                    self.assertLessEqual(top, lowest + 0.01)
                    lowest = top - strip.height
                self.assertGreaterEqual(lowest, manual_pdf.BOTTOM - 0.01)
                accounts = [strip for part, strip, _ in page if part.id == "accounts" and strip is not part.title]
                if accounts:
                    self.assertIsNone(accounts[0].row)
                    self.assertGreater(len(accounts), 2)

    def test_lines_end_between_words(self):
        plain = lambda text, width: ["".join(piece for piece, _ in line) for line in manual_pdf._wrap([(text, manual_pdf.PLAIN)], width)]
        text = "처음 접속할 때는 yes를 먼저 입력하세요. 전달받은 비밀번호는 입력해도 보이지 않습니다."
        found = plain(text, 150)
        self.assertGreater(len(found), 1)
        self.assertEqual(" ".join(found), text)
        for line in found:
            self.assertLessEqual(manual_pdf._wide([(line, manual_pdf.PLAIN)], manual_pdf.BODY), 150)
        path = "registry.example.test/research/images/pytorch-with-a-long-name:2.4.0-cuda12.4"
        found = plain(path, 120)
        self.assertEqual("".join(found), path)
        self.assertTrue(all(line[-1] in "/@-_.," for line in found[:-1]), found)

    def test_every_letter_is_set_in_a_type_that_has_it(self):
        text = "Zoë Nguyễn 洪吉童 太郎 محمد ① ✓ 👩\u200d🔬 홍\u00a0길동 ssh -p <포트>"
        for font in (manual_pdf.PLAIN, manual_pdf.BOLD, manual_pdf.TYPED):
            line = manual_pdf._spelled(text, font)
            self.assertEqual([piece for piece, own in line if not manual_pdf._has(own, piece)], [], font)
            self.assertEqual("".join(piece for piece, _ in line), "Zoë Nguyen 洪吉童 太□ □□□□ ①   홍\u00a0길동 ssh -p <포트>")
        self.assertEqual({own for _, own in manual_pdf._spelled("ssh -p 2208 a01@server.test", manual_pdf.TYPED)}, {manual_pdf.TYPED})

    def test_signs_of_other_programs_keep_their_meaning(self):
        self.assertEqual("".join(map(manual_pdf._known, "2201\u22122210, 3\u22194층\t가\u3000나")), "2201-2210, 3\u00b74층 가 나")

    def test_a_long_title_ends_before_the_name_of_the_portal(self):
        title = [("가나 " * 40, manual_pdf.PLAIN)]
        short = manual_pdf._short(title, 200, 8)
        self.assertEqual(short[-1][0], "…")
        self.assertLessEqual(manual_pdf._wide(short, 8), 200)
        self.assertEqual(manual_pdf._short(title, 2000, 8), title)

    def test_every_picture_of_the_portal_can_be_printed(self):
        class Path:
            def __init__(self): self.points = []
            def moveTo(self, *v): self.points += [v]
            def lineTo(self, *v): self.points += [v]
            def curveTo(self, *v): self.points += [v[4:]]
            def close(self): pass

        self.assertGreater(len(manual_pdf.SYMBOLS), 20)
        for name, shapes in manual_pdf.SYMBOLS.items():
            self.assertTrue(shapes, name)
            for tag, attributes in shapes:
                if tag == "path":
                    path = Path()
                    manual_pdf._outline(attributes["d"], path)
                    self.assertTrue(path.points and all(-0.5 <= n <= 20.5 for point in path.points for n in point), name)
                else:
                    self.assertIn(tag, ("circle", "ellipse"), name)
        self.assertLessEqual({r["icon"] for r in guide()["resources"]} | {s["icon"] for s in guide()["way"]}, set(manual_pdf.SYMBOLS))

    def test_the_file_has_the_pages_of_the_sheet_and_brings_its_type(self):
        for count in (2, 30):
            document = guide(count, names=[None, "김"], note="Zoë, 문의: 관리자")
            content = manual_pdf.make_pdf(document).read()
            self.assertTrue(content.startswith(b"%PDF"))
            self.assertEqual(len(re.findall(rb"/Type\s*/Page\b", content)), len(manual_pdf.sheet(document)["pages"]))
            self.assertEqual(content.count(b"/FontFile2 "), 2)


class Page(unittest.TestCase):
    """The page of the guide and its download, with a made-up server behind them."""

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        config = pathlib.Path(folder.name) / "web.json"
        config.write_text(json.dumps({"secret": "test-guide-only", "access_host": "server.test"}))
        environment = patch.dict(os.environ, {"H200_WEB_CONFIG": str(config)})
        environment.start()
        cls.addClassCleanup(environment.stop)
        spec = importlib.util.spec_from_file_location("guide_web", ROOT / "app/web.py")
        cls.web = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.web)
        cls.web.app.testing = True
        cls.web.app.jinja_loader.searchpath = [str(ROOT / "app/templates")]

    def setUp(self):
        self.labs = [dict(id=name, title=name.title() + " Lab", storage_gb=100, users=[dict(name=u, port=2208, profile={}) for u in users]) for name, users in (("alpha", ["alice", "bob"]), ("beta", ["carol"]), ("gamma", []))]
        stub = patch.object(self.web, "call", side_effect=self.call)
        stub.start()
        self.addCleanup(stub.stop)
        self.client = self.web.app.test_client()
        with self.client.session_transaction() as session:
            session.update(linux_token="test-token", username="review", csrf="test-csrf", language="ko")

    def call(self, request):
        return {"linux_session": {"username": "review"}, "status": dict(labs=self.labs, gpus=[]), "catalog": dict(labs=self.labs)}[request["action"]]

    def get(self, address):
        answer = self.client.get(address)
        self.assertEqual(answer.status_code, 200, address)
        return answer.get_data(as_text=True)

    def post(self, address, accounts=(), **values):
        return self.client.post(address, data=dict(dict(csrf="test-csrf", account_selection="explicit", selected_account=list(accounts), document_language="ko", note=""), **values))

    def chosen(self, html):
        return re.findall(r'name="selected_account" value="([^"]*)" checked', html)

    def sheet(self, html):
        return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", html[html.index('data-guide="sheet"'):html.index("</main>")]))

    def test_address_chooses_lab_and_accounts(self):
        for address, lab, accounts in [
            ("/manual", "alpha", ["alice", "bob"]),
            ("/manual?lab=beta", "beta", ["carol"]),
            ("/manual?lab=alpha&account=bob", "alpha", ["bob"]),
            ("/manual?lab=alpha&account=bob&account=alice", "alpha", ["alice", "bob"]),
            ("/manual?lab=alpha&account=bob&account=nobody", "alpha", ["bob"]),
            ("/manual?lab=alpha&account=nobody", "alpha", ["alice", "bob"]),
        ]:
            html = self.get(address)
            self.assertEqual(self.chosen(html), accounts, address)
            self.assertIn('value="%s" selected' % lab, html, address)
            for name in ("alice", "bob", "carol"):
                self.assertEqual("ssh -p 2208 %s@server.test" % name in self.sheet(html), name in accounts, (address, name))
        self.assertEqual(self.client.get("/manual?lab=nowhere").status_code, 404)

    def test_the_sheet_says_what_the_file_says(self):
        html = self.post("/manual", ["alice", "bob"], lab="alpha", document_language="en", note="Ask <the> office").get_data(as_text=True)
        self.assertIn("Ask &lt;the&gt; office</textarea>", html)
        data = dict(labs=self.labs, gpus=[])
        document = documents.compose({"access_host": "server.test"}, data, self.labs[0], self.labs[0]["users"], "en", "Ask <the> office")
        shown = self.sheet(html).replace("&lt;", "<").replace("&gt;", ">").replace("\u00a0", " ")
        self.assertEqual([r["value"] for r in document["resources"] if r["value"] not in shown], [])
        for text in [document["title"], document["kind"], document["issued"], document["product"], document["note"], *document["headings"].values()]:
            self.assertIn(text, shown)
        self.assertNotRegex(shown, "[가-힣]")
        self.assertIn('<p class="hint" role="status" data-guide="pages">A4 1쪽</p>', html)

    def test_nobody_chosen_is_said_on_the_page(self):
        for accounts in ([], ["nobody"]):
            for address, status in (("/manual", 200), ("/manual/pdf", 400)):
                answer = self.post(address, accounts, lab="alpha")
                html = answer.get_data(as_text=True)
                self.assertEqual((answer.status_code, self.chosen(html)), (status, []), (address, accounts))
                self.assertRegex(html, r'data-guide="none">계정을 1개 이상 선택하세요\.')
                self.assertRegex(html, r'data-guide="save" disabled>')
        self.assertNotRegex(self.get("/manual?lab=alpha"), r'data-guide="(none"|save" disabled)>')

    def test_file_holds_only_the_chosen_accounts(self):
        made = []
        with patch.object(manual_pdf, "make_pdf", side_effect=lambda d, make=manual_pdf.make_pdf: made.append(d) or make(d)):
            answer = self.post("/manual/pdf", ["bob", "nobody"], lab="alpha", document_language="en")
            every = self.client.post("/manual/pdf", data=dict(csrf="test-csrf", lab="alpha"))
        self.assertEqual([[u["id"] for u in d["accounts"]] for d in made], [["bob"], ["alice", "bob"]])
        self.assertEqual((answer.status_code, answer.mimetype), (200, "application/pdf"))
        self.assertIn("lab-access-guide_alpha_en.pdf", answer.headers["Content-Disposition"])
        self.assertIn("lab-access-guide_alpha_ko.pdf", every.headers["Content-Disposition"])
        self.assertEqual(self.client.post("/manual/pdf", data=dict(lab="alpha")).status_code, 403)

    def test_lab_without_accounts_and_server_without_labs(self):
        html = self.get("/manual?lab=gamma")
        self.assertIn("등록된 계정이 없습니다.", html)
        self.assertRegex(html, r'data-guide="save" disabled>')
        self.labs.clear()
        html = self.get("/manual")
        self.assertIn("등록된 연구실이 없습니다.", html)
        self.assertIn('href="/labs/add"', html)
        self.assertNotIn("<form id", html)
        self.assertEqual(self.post("/manual/pdf", lab="").status_code, 404)

    def test_refused_settings_are_told_in_the_frame_of_the_site(self):
        for address in ("/manual", "/manual/pdf"):
            answer = self.post(address, ["alice"], lab="alpha", note="x" * 601)
            html = answer.get_data(as_text=True)
            self.assertEqual(answer.status_code, 400, address)
            for text in ("이용 안내서를 만들지 못했습니다", "문서 언어와 추가 안내를 확인하세요.", 'aria-label="주 메뉴"'):
                self.assertIn(text, html, address)

    def test_page_works_without_scripts(self):
        html = self.get("/manual")
        self.assertRegex(html, r'<noscript><button type="submit" formaction="/manual">미리보기</button></noscript>')
        self.assertIn('<form id="manual-form" class="guide-settings" method="post" action="/manual/pdf"', html)
        self.assertIn('name="account_selection" value="explicit"', html)
