"""The access guide on A4. What it says comes from documents.compose, this file only sets it.

sheet() tells what stands on which page. The screen draws the same pages, so the two cannot differ.
White, black and gray only: a lab prints it on what it has.
"""

import collections
import io
import itertools
import math
import pathlib
import re
import unicodedata

from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

HERE = pathlib.Path(__file__).parent
PLAIN, BOLD, TYPED = "Nanum", "Nanum-Bold", "Courier"
pdfmetrics.registerFont(TTFont(PLAIN, str(HERE / "fonts/NanumGothic-Regular.ttf")))
pdfmetrics.registerFont(TTFont(BOLD, str(HERE / "fonts/NanumGothic-Bold.ttf")))
# This cut of the bold type is drawn 44 thousandths lower than the regular one.
RISE = {BOLD: 0.044}

# All in points, from the left edge of the text.
WIDTH, HEIGHT = A4
EDGE, TOP, BOTTOM, FOOT = 57, 52, 56, 34
LINE = WIDTH - 2 * EDGE
GUTTER, COLUMN = 21, 112
TITLE, SECTION, BODY, SMALL, LEAD = 17, 10.5, 9, 8, 13.5
INK, SOFT, RULE, HAIR = 0.1, 0.38, 0.55, 0.84
# Height of a table row and space between the parts: roomy, and closer when that saves the second page.
SETTINGS = ((20, 26), (18, 23), (16.5, 20), (15, 16))

Strip = collections.namedtuple("Strip", "height draw row")
# again: the head of a table on the pages after the first.
Part = collections.namedtuple("Part", "id title head rows again", defaults=[None])


# ---------------------------------------------------------------- pictures of templates/_icons.html
def _symbols():
    text = (HERE / "templates/_icons.html").read_text(encoding="utf-8")
    shapes = {}
    for name, inside in re.findall(r'<symbol id="i-([\w-]+)"[^>]*>(.*?)</symbol>', text, re.S):
        shapes[name] = [(tag, dict(re.findall(r'([\w-]+)="([^"]*)"', more))) for tag, more in re.findall(r"<(\w+)([^>]*)/>", inside)]
    return shapes


SYMBOLS = _symbols()


def _arc(x1, y1, rx, ry, turn, large, sweep, x2, y2):
    """An elliptical arc of SVG as Bezier curves of a quarter turn at most (SVG 1.1, F.6.5)."""
    if (x1, y1) == (x2, y2) or not rx or not ry:
        return [(x1, y1, x2, y2, x2, y2)]
    cos, sin = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    dx, dy = (x1 - x2) / 2, (y1 - y2) / 2
    px, py = cos * dx + sin * dy, cos * dy - sin * dx
    grow = math.sqrt(max(1, (px / rx) ** 2 + (py / ry) ** 2))
    rx, ry = abs(rx) * grow, abs(ry) * grow
    rest = (rx * ry) ** 2 / ((rx * py) ** 2 + (ry * px) ** 2) - 1
    far = math.sqrt(max(0, rest)) * (-1 if large == sweep else 1)
    qx, qy = far * rx * py / ry, -far * ry * px / rx
    cx, cy = cos * qx - sin * qy + (x1 + x2) / 2, sin * qx + cos * qy + (y1 + y2) / 2
    start = math.atan2((py - qy) / ry, (px - qx) / rx)
    way = math.atan2((-py - qy) / ry, (-px - qx) / rx) - start
    way += 2 * math.pi * ((way < 0 and sweep) - (way > 0 and not sweep))
    count = max(1, math.ceil(abs(way) / (math.pi / 2) - 1e-9))
    step = way / count
    pull = 4 / 3 * math.tan(step / 4)
    place = lambda u, v: (cos * rx * u - sin * ry * v + cx, sin * rx * u + cos * ry * v + cy)
    curves = []
    for i in range(count):
        a, b = start + i * step, start + (i + 1) * step
        curves.append(
            place(math.cos(a) - pull * math.sin(a), math.sin(a) + pull * math.cos(a))
            + place(math.cos(b) + pull * math.sin(b), math.sin(b) - pull * math.cos(b))
            + place(math.cos(b), math.sin(b))
        )
    return curves


def _outline(data, path):
    """The path data of SVG (M L H V C S Q A Z, small letters count from the last point) on a path of ReportLab."""
    left = re.findall(r"[a-zA-Z]|-?(?:\d+\.?\d*|\.\d+)", data)[::-1]
    x = y = 0
    begin, turn, op = (0, 0), None, ""
    while left:
        if left[-1].isalpha():
            op = left.pop()
        kind = op.upper()
        if kind == "Z":
            path.close()
            (x, y), turn = begin, None
            continue
        v = [float(left.pop()) for _ in range({"H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "A": 7}.get(kind, 2))]
        if op.islower():
            v = [v[0] + (y if kind == "V" else x)] if kind in "HV" else v[:5] + [v[5] + x, v[6] + y] if kind == "A" else [n + (y if i % 2 else x) for i, n in enumerate(v)]
        if kind == "M":
            path.moveTo(*v)
            begin, op = tuple(v), "l" if op.islower() else "L"
        elif kind == "A":
            for curve in _arc(x, y, *v):
                path.curveTo(*curve)
        elif kind in "CSQ":
            if kind == "S":
                v = [2 * x - turn[0], 2 * y - turn[1]] + v if turn else [x, y] + v
            if kind == "Q":
                (a, b), v = v[:2], v[2:]
                v = [x + (a - x) * 2 / 3, y + (b - y) * 2 / 3, v[0] + (a - v[0]) * 2 / 3, v[1] + (b - v[1]) * 2 / 3] + v
            path.curveTo(*v)
        else:
            v = [v[0], y] if kind == "H" else [x, v[0]] if kind == "V" else v
            path.lineTo(*v)
        turn = v[-4:-2] if kind in "CS" else None
        x, y = v[-2:]


def _icon(c, name, x, top, size, line=1.5, gray=SOFT):
    c.saveState()
    c.translate(x, top)
    c.scale(size / 20, -size / 20)
    c.setLineWidth(line)
    c.setLineCap(1)
    c.setLineJoin(1)
    c.setStrokeGray(gray)
    for tag, a in SYMBOLS[name]:
        path = c.beginPath()
        if tag == "path":
            _outline(a["d"], path)
        else:
            rx, ry = float(a.get("rx") or a["r"]), float(a.get("ry") or a["r"])
            path.ellipse(float(a["cx"]) - rx, float(a["cy"]) - ry, 2 * rx, 2 * ry)
        c.drawPath(path)
    c.restoreState()


# ---------------------------------------------------------------- lines of text, as lists of (text, font)
def _has(font, text):
    return text.isascii() if font == TYPED else all(ord(s) in pdfmetrics.getFont(font).face.charToGlyph for s in text)


NEAR = {"\t": " ", "\u3000": " ", "\u2012": "-", "\u2212": "-", "\u2027": "\u00b7", "\u2219": "\u00b7", "\u22c5": "\u00b7"}


def _known(sign):
    """The sign, or what comes nearest: a letter without its accents, an empty box for a letter, nothing for a picture."""
    known = lambda s: _has(PLAIN, s) or _has(BOLD, s)
    sign = NEAR.get(sign, sign)
    return sign if known(sign) else "".join(filter(known, unicodedata.normalize("NFKD", sign))) or "\u25a1" * sign.isalnum()


def _spelled(text, font):
    """The text as a line. The bold type has letters that the regular one lacks: it sets the whole word then."""
    line = []
    for word in re.findall(r" +|[^ ]+", "".join(map(_known, text))):
        for piece in re.findall(r"[\0-\x7f]+|[^\0-\x7f]+", word) if font == TYPED else [word]:
            line.append((piece, next((f for f in (font, PLAIN) if _has(f, piece)), BOLD)))
    return line


def _runs(line):
    """A line of documents.lines with the type of its pieces."""
    return [(text, TYPED if typed else PLAIN) for text, typed in line]


def _size(font, size):
    """Courier looks smaller than Nanum at the same size."""
    return size * 1.05 if font == TYPED else size


def _wide(line, size):
    return sum(pdfmetrics.stringWidth(text.replace("\u00a0", " "), font, _size(font, size)) for text, font in line)


def _cut(word, width, size):
    """A word that is too wide for a line of its own, cut behind a sign that parts it, or else where it is full."""
    signs = [(s, font) for text, font in word for s in text]
    while signs:
        n = len(signs)
        while n > 1 and _wide(signs[:n], size) > width:
            n -= 1
        if n < len(signs):
            n = next((i for i in range(n, n // 2, -1) if signs[i - 1][0] in "/@-_.,"), n)
        yield signs[:n]
        signs = signs[n:]


def _short(line, width, size):
    """The line, or as much of it as there is room for."""
    if _wide(line, size) <= width:
        return line
    signs = [(s, font) for text, font in line for s in text]
    while _wide(signs + [("…", PLAIN)], size) > width:
        signs.pop()
    return signs + [("…", PLAIN)]


def _wrap(line, width, size=BODY):
    """Lines of at most this width. A line ends between two words, never inside one that fits, and the last is not left with a scrap."""
    words = [[]]
    for text, font in (run for text, font in line for run in _spelled(text, font)):
        first, *more = text.split(" ")
        words[-1].append((first, font))
        words += [[(word, font)] for word in more]
    words = [[run for run in word if run[0]] for word in words]
    words = [piece for word in words if word for piece in (_cut(word, width, size) if _wide(word, size) > width else [word])]

    def fill(limit):
        found = []
        for word in words:
            gap = found and (" ", TYPED if found[-1][-1][1] == word[0][1] == TYPED else PLAIN)
            if found and _wide(found[-1] + [gap] + word, size) <= limit:
                found[-1] = found[-1] + [gap] + word
            else:
                found.append(word)
        return found or [[]]

    found = fill(width)
    if len(found) > 1:
        for part in range(20):
            other = fill(width * (1 - part / 80))
            if len(other) == len(found) and _wide(other[-1], size) >= width / 4:
                return other
    return found


def _write(c, x, base, line, size=BODY, gray=INK, right=False):
    x -= _wide(line, size) if right else 0
    for font, pieces in itertools.groupby(line, key=lambda piece: piece[1]):
        text, own = "".join(piece[0] for piece in pieces).replace("\u00a0", " "), _size(font, size)
        words = c.beginText(x, base + own * RISE.get(font, 0))
        words.setFont(font, own)
        words.setFillGray(gray)
        if font == TYPED:
            # Courier is thinner than Nanum too: a fine outline brings both to one weight.
            words.setStrokeGray(gray)
            c.setLineWidth(own * 0.021)
            words.setTextRenderMode(2)
        words.textOut(text)
        words.setTextRenderMode(0)
        c.drawText(words)
        x += pdfmetrics.stringWidth(text, font, own)


def _middle(top, height, size=BODY):
    """The line on which type of this size stands to look centred between two rules."""
    return top - height / 2 - size * 0.365


def _rule(c, y, gray=HAIR, width=0.5):
    c.setStrokeGray(gray)
    c.setLineWidth(width)
    c.setLineCap(0)
    c.line(0, y, LINE, y)


# ---------------------------------------------------------------- the parts of the guide
def _head(document):
    title = _wrap([(document["title"], BOLD)], LINE, TITLE)
    height = 38 + (len(title) - 1) * 22 + 12

    def draw(c, top):
        _write(c, 0, top - 8, [(document["kind"], PLAIN)], BODY, SOFT)
        _write(c, LINE, top - 8, [(document["issued"], PLAIN)], BODY, SOFT, right=True)
        for i, line in enumerate(title):
            _write(c, 0, top - 34 - i * 22, line, TITLE, INK)
        _rule(c, top - height, INK, 0.8)

    return Strip(height, draw, None)


def _way(stations):
    """The way in as a picture over the whole width: one's own computer, the container, one's own files."""
    icon, size = 24, SMALL + 0.5
    lines = lambda station, width: [line for one in station["lines"] for line in _wrap(_runs(one), width, size)]
    # The last station is as wide as its words, a third at most. The others share the rest.
    words = [_wide([(stations[-1]["name"], BOLD)], BODY + 0.5)] + [_wide(line, size) for line in lines(stations[-1], LINE / 3)]
    last = max(words) + 1
    wide = (LINE - last) / (len(stations) - 1)
    texts = [lines(s, last if s is stations[-1] else wide - 16) for s in stations]
    height = icon + 30 + (max(map(len, texts)) - 1) * 12

    def draw(c, top):
        for i, (station, text) in enumerate(zip(stations, texts)):
            x = i * wide
            _icon(c, station["icon"], x - 1.5, top, icon, 1.1, INK)
            _write(c, x, top - icon - 14, [(station["name"], BOLD)], BODY + 0.5)
            for n, line in enumerate(text):
                _write(c, x, top - icon - 27 - n * 12, line, size, SOFT)
            if i:
                y, end = top - icon / 2, x - 12
                c.setStrokeGray(RULE)
                c.setLineWidth(0.7)
                c.setLineCap(1)
                c.line(x - wide + icon + 10, y, end, y)
                c.lines([(end - 3.5, y + 3.5, end, y), (end - 3.5, y - 3.5, end, y)])

    return Strip(height, draw, None)


def _title(text):
    def draw(c, top):
        _write(c, 0, top - 10, [(text, BOLD)], SECTION)
        _rule(c, top - 18, RULE, 0.6)

    return Strip(18, draw, None)


def _facts(row, height, mark, name, lines):
    """A name and what it stands for, with a picture or a number in front. More than fits on a page goes on below."""
    label = _wrap([(name, PLAIN)], COLUMN - GUTTER - 8)
    text = [line for one in lines for line in _wrap(_runs(one), LINE - COLUMN)]
    for start in range(0, max(len(label), len(text)), 40):
        left, right = label[start : start + 40], text[start : start + 40]
        tall = height + (max(len(left), len(right)) - 1) * LEAD

        def draw(c, top, left=left, right=right, tall=tall, first=not start):
            if first:
                mark(c, top - height / 2)
            for i, line in enumerate(left):
                _write(c, GUTTER, _middle(top, height) - i * LEAD, line, BODY, SOFT)
            for i, line in enumerate(right):
                _write(c, COLUMN, _middle(top, height) - i * LEAD, line)
            _rule(c, top - tall)

        yield Strip(tall, draw, None if start else row)


def _accounts(document, height):
    """The head of the accounts, their rows, and the head for the next page, where no title has the line above it.

    The second column stands where the values of the other tables do.
    """
    keys = [column["id"] for column in document["columns"]]
    font = lambda key: {"id": BOLD, "command": TYPED}.get(key, PLAIN)
    need = {k: max([_wide(_spelled(u[k], font(k)), BODY) for u in document["accounts"]] + [_wide([(c["label"], PLAIN)], SMALL)]) + 14 for k, c in zip(keys, document["columns"])}
    room = {"id": min(max(need["id"], COLUMN), 180)}
    if "port" in keys:
        room["port"] = max(need["port"], 58)
    if "command" in keys:
        room["command"] = min(need["command"], LINE - 70 - sum(room.values()) if "display_name" in keys else LINE)
    if "display_name" in keys:
        free = LINE - sum(room.values())
        room["display_name"] = min(max(need["display_name"], 136), free) if "command" in keys else free
    starts = [sum(room[k] for k in keys[:i]) for i in range(len(keys))]
    ends = starts[1:] + [LINE + 14]

    def head(c, top):
        for x, column in zip(starts, document["columns"]):
            _write(c, x, _middle(top, 17, SMALL), [(column["label"], PLAIN)], SMALL, SOFT)
        _rule(c, top - 17)

    def again(c, top):
        _rule(c, top, RULE, 0.6)
        head(c, top)

    def strip(account):
        cells = [_wrap([(account[k], font(k))], end - x - 14) for k, x, end in zip(keys, starts, ends)]
        tall = height + (max(map(len, cells)) - 1) * LEAD

        def draw(c, top):
            for x, cell in zip(starts, cells):
                for i, line in enumerate(cell):
                    _write(c, x, _middle(top, height) - i * LEAD, line)
            _rule(c, top - tall)

        return Strip(tall, draw, account)

    return Strip(17, head, None), [strip(u) for u in document["accounts"]], Strip(17, again, None)


def _note(text):
    for paragraph in text.split("\n"):
        found = _wrap([(paragraph, PLAIN)], LINE)
        for i, line in enumerate(found):
            words = "".join(piece for piece, _ in line) + ("\n" if i == len(found) - 1 else " ")
            yield Strip(14.5 if line else 7, lambda c, top, line=line: _write(c, 0, top - 14, line), words)


def _parts(document, row):
    titled = lambda key, rows, head=None, again=None: Part(key, _title(document["headings"][key]), head, rows, again)
    number = lambda n: lambda c, y: _write(c, 0, y - BODY * 0.365, [(str(n), BOLD)], BODY, SOFT)
    picture = lambda name: lambda c, y: name and _icon(c, name, -1, y + 6, 12)
    yield Part("head", None, None, [_head(document)])
    yield Part("way", None, None, [_way(document["way"])])
    yield titled("steps", [s for n, step in enumerate(document["steps"], 1) for s in _facts(step, row, number(n), step["name"], step["lines"])])
    if document["accounts"]:
        head, rows, again = _accounts(document, row)
        yield titled("accounts", rows, head, again)
    if document["resources"]:
        yield titled("resources", [s for r in document["resources"] for s in _facts(r, row, picture(r["icon"]), r["label"], r["lines"])])
    if document["note"]:
        yield titled("note", list(_note(document["note"])))


# ---------------------------------------------------------------- pages
def _flow(parts, gap):
    """Pages of (part, strip, top). A title keeps two rows, a table repeats its head, no row is torn and none is left alone."""
    room = HEIGHT - TOP - BOTTOM
    pages, used = [[]], 0

    def put(part, strip):
        nonlocal used
        pages[-1].append((part, strip, HEIGHT - TOP - used))
        used += strip.height

    def turn():
        nonlocal used
        pages.append([])
        used = 0

    for part in parts:
        opening = [s for s in (part.title, part.head) if s]
        tall = lambda rows: sum(s.height for s in opening + rows)
        used += gap if used else 0
        # A part that fits on one page stays whole, unless that would leave much of the page before it empty.
        whole = part.id != "accounts" and tall(part.rows) <= room and room - used < room / 3
        if used + tall(part.rows if whole else part.rows[:2]) > room:
            turn()
        for strip in opening:
            put(part, strip)
        for i, strip in enumerate(part.rows):
            if used + strip.height > room or (i == len(part.rows) - 2 and i > 1 and used + strip.height + part.rows[-1].height > room):
                turn()
                if part.again:
                    put(part, part.again)
            put(part, strip)
    return pages


def _pages(document):
    """The number of the setting, and the pages in it."""
    for number, (row, gap) in enumerate(SETTINGS):
        found = _flow(_parts(document, row), gap)
        if len(found) == 1:
            return number, found
    return 0, _flow(_parts(document, SETTINGS[0][0]), SETTINGS[0][1])


def sheet(document):
    """The guide for the screen: how close it is set, and for each page its parts with the rows that stand there."""
    setting, found = _pages(document)
    answer = []
    for page in found:
        parts = {}
        for part, strip, _ in page:
            told = parts.setdefault(part.id, dict(id=part.id, titled=False, rows=[]))
            told["titled"] = told["titled"] or strip is part.title
            if strip.row:
                told["rows"].append(strip.row)
        if "note" in parts:
            parts["note"]["rows"] = ["".join(parts["note"]["rows"]).rstrip()]
        answer.append(list(parts.values()))
    return dict(setting=setting, pages=answer)


def make_pdf(document):
    stream = io.BytesIO()
    c = Canvas(stream, pagesize=A4, lang=document["language"])
    c.setTitle(document["kind"] + " - " + document["title"])
    c.setAuthor(document["product"])
    _, found = _pages(document)
    for number, page in enumerate(found, 1):
        c.translate(EDGE, 0)
        for _, strip, top in page:
            strip.draw(c, top)
        _write(c, 0, FOOT, [(document["product"], PLAIN)], SMALL, SOFT)
        count = [(f"    {number} / {len(found)}", PLAIN)] if len(found) > 1 else []
        _write(c, LINE, FOOT, _short(_spelled(document["title"], PLAIN), LINE - 120, SMALL) + count, SMALL, SOFT, right=True)
        c.showPage()
    c.save()
    stream.seek(0)
    return stream
