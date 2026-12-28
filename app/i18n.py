import datetime, functools, json, pathlib, re
from html import escape
from html.parser import HTMLParser
from flask import request, session

ROOT = pathlib.Path(__file__).parent / "locales"
TRANSLATIONS = {
    p.stem: json.loads(p.read_text(encoding="utf-8-sig"))
    for p in sorted(ROOT.glob("*.json"), key=lambda p: (p.stem != "ko", p.stem))
}


def language():
    return (
        session.get("language")
        if session.get("language") in TRANSLATIONS
        else request.accept_languages.best_match(list(TRANSLATIONS), default="ko")
    )


@functools.lru_cache
def pieces(lang):
    """The Korean words of a dictionary, the longest first: what may be replaced inside a longer text.

    An English entry ("created") is a state or a message as the server names it. It counts only as a whole text, or a
    text that is English already would be changed once more.
    """
    words = sorted((k for k in TRANSLATIONS.get(lang, {}) if re.search("[가-힣]", k)), key=len, reverse=True)
    return re.compile("|".join(map(re.escape, words)))


def translate(text, lang):
    """The words of `text` in the language of the reader.

    Korean pages are written in Korean already. There only a whole sentence is looked up: the program behind the pages
    has its own words, some of them English, and the page says the same in the words of the screens.
    """
    d = TRANSLATIONS.get(lang, {})
    normalized = " ".join(text.split())
    if normalized in d:
        return text.replace(text.strip(), d[normalized])
    if lang == "ko" or "교수님" in text:
        return text
    return pieces(lang).sub(lambda m: d[m.group()], text) if d else text


def day_name(text, near=True):
    """'2026-12-24' as '어제' or '12월 24일 (목)', 'Yesterday' or 'Thu, Dec 24'; without `near` only the date.

    The year is written when it is not this one.
    """
    day, today, lang = datetime.date.fromisoformat(text), datetime.date.today(), language()
    word = {0: "오늘", 1: "어제"}.get((today - day).days)
    if near and word:
        return translate(word, lang)
    if lang == "ko":
        name = "%d월 %d일" % (day.month, day.day) + (" (%s)" % "월화수목금토일"[day.weekday()] if near else "")
        return ("%d년 " % day.year if day.year != today.year else "") + name
    name = day.strftime("%a, %b " if near else "%b ") + str(day.day)
    return name + (", %d" % day.year if day.year != today.year else "")


def moment(text, near=True, end=16):
    """'2026-12-24 14:02:11' as '어제 14:02' or '12월 24일 (목) 14:02', 'Yesterday 14:02' or 'Thu, Dec 24, 14:02'."""
    day = day_name(text[:10], near)
    return day + (", " if language() != "ko" and day[-1].isdigit() else " ") + text[11:end]


def fill(text, **values):
    """A sentence with places for numbers and names ("{n}개") in the language of the reader.

    An entry for the sentence with just these values goes before it: "1일" is "1 day", "{n}일" is "{n} days".
    """
    known = TRANSLATIONS[language()]

    def whole(sentence):
        for name, value in values.items():
            sentence = sentence.replace("{" + name + "}", str(value))
        return sentence

    return known.get(whole(text)) or whole(known.get(text, text))


def account_count(n):
    """'계정 12', '12 accounts', '1 account'."""
    return TRANSLATIONS[language()]["#one-account" if n == 1 else "#many-accounts"].replace("{n}", str(n))


class LocalizedHTML(HTMLParser):
    """The words of a page in the language of the reader.

    translate="no" keeps a name, and all inside the element, as it is. data-word="#labs" takes the words of the
    element from that entry, for a Korean word that stands for two English ones ("연구실": Lab, Labs).
    In <title> only a whole part between the bars is a word; anything else there is the name of a lab or container.
    """

    def __init__(self, lang):
        super().__init__(convert_charrefs=False)
        self.lang = lang
        self.parts = []
        self.skip = 0
        self.kept = None
        self.kept_depth = 0
        self.word = None
        self.title = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        raw = self.get_starttag_text()
        if self.kept:
            self.kept_depth += tag == self.kept
            self.parts.append(raw)
            return
        if ("translate", "no") in attrs:
            self.kept, self.kept_depth = tag, 1
            self.parts.append(raw)
            return
        self.word = dict(attrs).get("data-word")
        self.title = tag == "title"
        if tag == "html":
            raw = re.sub(r'lang="[^"]*"', 'lang="' + self.lang + '"', raw)
        for k, v in attrs:
            if k in ("placeholder", "aria-label", "title") and v:
                raw = raw.replace(
                    k + '="' + v + '"',
                    k + '="' + escape(translate(v, self.lang), quote=True) + '"',
                )
        self.parts.append(raw)
        if tag == "textarea":  # what somebody typed
            self.kept, self.kept_depth = tag, 1

    def handle_endtag(self, tag):
        self.parts.append("</" + tag + ">")
        self.title = False
        if tag == self.kept:
            self.kept_depth -= 1
            if not self.kept_depth:
                self.kept = None
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)

    def handle_startendtag(self, tag, attrs):
        raw = self.get_starttag_text()
        for k, v in attrs:
            if k in ("placeholder", "aria-label", "title") and v:
                raw = raw.replace(
                    k + '="' + v + '"',
                    k + '="' + escape(translate(v, self.lang), quote=True) + '"',
                )
        self.parts.append(raw)

    def handle_data(self, data):
        if self.title:
            words = TRANSLATIONS.get(self.lang, {})
            return self.parts.append(" | ".join(words.get(part, part) for part in data.split(" | ")))
        if self.word and data.strip() and self.lang != "ko":
            data, self.word = data.replace(data.strip(), self.word), None
        self.parts.append(data if self.skip or self.kept else translate(data, self.lang))

    def handle_entityref(self, name):
        self.parts.append("&" + name + ";")

    def handle_charref(self, name):
        self.parts.append("&#" + name + ";")

    def handle_decl(self, decl):
        self.parts.append("<!" + decl + ">")

    def handle_comment(self, data):
        self.parts.append("<!--" + data + "-->")


def return_path(value, host):
    from urllib.parse import urlsplit, unquote

    if any(ord(c) < 32 for c in value):
        return "/"
    target = urlsplit(value)
    decoded = unquote(target.path)
    if (
        target.netloc not in ("", host)
        or target.scheme not in ("", "http", "https")
        or not decoded.startswith("/")
        or decoded.startswith("//")
        or chr(92) in decoded
    ):
        return "/"
    return target.path + ("?" + target.query if target.query else "")
