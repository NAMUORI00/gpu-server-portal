import pathlib, sys, unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app"))
from i18n import LocalizedHTML, TRANSLATIONS


class LanguageTests(unittest.TestCase):
    def test_svg_preserves_self_closing_paths_and_viewbox(self):
        s = '<html lang="ko"><svg viewBox="0 0 10 10"><path d="M0 0"/><path d="M1 1"/></svg><h1>환경 안내서</h1></html>'
        p = LocalizedHTML("en")
        p.feed(s)
        r = "".join(p.parts)
        self.assertIn("viewBox=", r)
        self.assertEqual(r.count("/>"), 2)
        self.assertIn("Environment sheet", r)

    def test_wrapped_paragraph_is_translated(self):
        from i18n import translate

        source = "15분마다 폴더의 크기만 더하고 파일 내용은 읽지 않습니다. 재는 동안 바뀐 파일이나\n 관리용 파일 때문에 전체 사용량과 조금 다를 수 있습니다."
        self.assertIn("Every 15 minutes", translate(source, "en"))
        self.assertNotRegex(translate(source, "en"), "[가-힣]")

    def test_an_english_text_is_not_translated_once_more(self):
        """The names of states ("created", "running") are entries too. They count as a whole text, not inside a sentence."""
        from i18n import TRANSLATIONS, translate

        for text in TRANSLATIONS["en"].values():
            self.assertEqual(translate(text, "en"), text)
        self.assertEqual(translate("created", "en"), "Created")
        self.assertEqual(translate("The container was created.", "en"), "The container was created.")

    def test_korean_pages_look_up_whole_sentences_only(self):
        from i18n import translate

        self.assertEqual(translate(" Invalid lab ID\n", "ko"), " 연구실 ID가 올바르지 않습니다.\n")
        for text in ["Invalid lab ID 7", "running-1", "디스크 (running)", "연구실 목록"]:
            self.assertEqual(translate(text, "ko"), text)

    def test_language_return_stays_on_site(self):
        from i18n import return_path

        self.assertEqual(
            return_path("/monitor?hours=24", "localhost"), "/monitor?hours=24"
        )
        for target in [
            "https://outside.example/monitor",
            "//outside.example/",
            "/%5coutside.example",
            "javascript:alert(1)",
        ]:
            self.assertEqual(return_path(target, "localhost"), "/")

    def test_translation_keys_match(self):
        self.assertEqual(set(TRANSLATIONS["ko"]), set(TRANSLATIONS["en"]))


if __name__ == "__main__":
    unittest.main()
