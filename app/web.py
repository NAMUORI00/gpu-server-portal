import datetime, ipaddress, json, os, pathlib, re, secrets, socket, threading, time
from urllib.parse import urlencode
from flask import (
    Flask,
    Response,
    abort,
    flash,
    g,
    get_flashed_messages,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
    send_file,
)
from flask import has_request_context
from flask.sessions import SecureCookieSessionInterface
from jinja2 import pass_context
from markupsafe import Markup
from werkzeug.exceptions import HTTPException

import account_view
import activity_view
import i18n

settings = json.loads(
    pathlib.Path(
        os.environ.get("H200_WEB_CONFIG", "/etc/h200-console/web.json")
    ).read_text()
)
app = Flask(__name__)
app.config.update(
    SECRET_KEY=settings["secret"],
    MAX_CONTENT_LENGTH=8192,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Strict",
    PERMANENT_SESSION_LIFETIME=datetime.timedelta(minutes=30),
    # A page asks for new values all the time. An answer that comes late must not bring back an old cookie.
    SESSION_REFRESH_EACH_REQUEST=False,
    TRUSTED_HOSTS=os.environ.get("H200_TRUSTED_HOSTS", "127.0.0.1,localhost").split(
        ","
    ),
    # The dashboard has a certificate, so over the network it wants to be asked in HTTPS (gunicorn.conf.py).
    HTTPS=os.environ.get("H200_HTTPS") == "1",
)


class SessionCookie(SecureCookieSessionInterface):
    """What came encrypted never leaves in plain HTTP, and what crossed the network readable is worth nothing in HTTPS.

    The cookie of HTTPS has a name and a signature of its own. Browsers take a name with __Host- only over HTTPS, so nobody
    on the way can plant one, and a cookie that stayed from HTTPS does not stop the sign-in after a return to plain HTTP.
    """

    @property
    def salt(self):
        return "__Host-session" if request.is_secure else super().salt

    def get_cookie_name(self, app):
        return "__Host-session" if request.is_secure else super().get_cookie_name(app)

    def get_cookie_secure(self, app):
        return request.is_secure


app.session_interface = SessionCookie()


def in_words(words_of):
    """A filter whose result is in the language of the reader.

    Jinja works out a filter with fixed values once, for the reader who opens the page first, and shows everybody that
    result. A filter that takes the context is worked out for each page.
    """
    app.add_template_filter(pass_context(lambda context, *values, **places: words_of(*values, **places)), words_of.__name__)
    return words_of


for words_of in (i18n.day_name, i18n.moment, i18n.account_count, i18n.fill):
    in_words(words_of)


@in_words
def freed(job):
    """How much room a clean-up made, "" if nobody knows. What could not be measured comes on top of it."""
    size = i18n.fill(app.jinja_env.get_template("_units.html").module.disk(job["freed"] / 1e9))
    if not job.get("more"):
        return size
    return i18n.fill("{size} 이상", size=size) if job["freed"] >= 5e7 else ""


@in_words
def job_words(job):
    """A job in the words of the screens. A clean-up says too how far it is or what it brought."""
    words = activity_view.job_words(job)
    if job.get("kind") != "cleanup":
        return words
    # Several containers or networks can stand in one line. An image may have several names.
    said, (removed, left) = i18n.fill(words["said"]), (sum(1 if line["kind"] in ("image", "cache") else len(line["names"]) for line in job[key]) for key in ("removed", "left"))
    if job["state"] in ("queued", "running"):
        said = i18n.fill("{n}/{total} 완료", n=job["done"], total=job["total"])
    elif removed or left:
        brought = [i18n.fill("삭제 {n}개", n=removed), i18n.fill("확보 {size}", size=freed(job)) if freed(job) else "", i18n.fill("남음 {n}개", n=left) if left else ""]
        said = (said + " " + ", ".join(filter(None, brought))).strip()
    return dict(words, said=said)


attempts = {}
lock = threading.Lock()
notices, notices_lock = {}, threading.Lock()


SILENT = {"grow": "디스크를 확장하지 못했습니다. 새 용량이 지금보다 크고 최대 용량 안인지, 서버에 빈 공간이 있는지 확인하세요."}


def by_itself():
    """Whether a page asks for values on its own. The CSV file is asked for by a person, like a page."""
    return request.path.startswith("/api/") and not request.path.endswith(".csv")


def call(data):
    data = dict(data)
    if has_request_context() and data.get("action") != "linux_login":
        data["_session"] = session.get("linux_token")
        data["_poll"] = request.method == "GET" and by_itself()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(150)
        s.connect(
            os.environ.get("H200_BROKER_SOCKET", "/run/h200-console/control.sock")
        )
        s.sendall((json.dumps(data) + "\n").encode())
        line = s.makefile("rb").readline(16 * 1024 * 1024)
    if not line.endswith(b"\n"):
        raise ConnectionError("The server went away before its answer was complete")
    res = json.loads(line)
    if not res["ok"]:
        # A check that failed without a word: say at least what was refused.
        raise ValueError(res["error"] or SILENT.get(data.get("action"), "관리 작업 실패. 서버 로그를 확인하세요."))
    return res["data"]


def why(error, lost="서버와 연결이 끊겨 결과를 받지 못했습니다. 작업이 시작되었는지 작업 기록에서 확인하세요."):
    """What to tell about a request that failed. The system's own words about a lost connection help nobody."""
    return lost if isinstance(error, OSError) else str(error)


def sign_in_url():
    """Sign-in address that remembers the page a GET asked for."""
    from i18n import return_path

    page = return_path(request.full_path, request.host) if request.method == "GET" else "/"
    return url_for("login", next=page) if page != "/" else url_for("login")


def page_after_sign_in():
    """The page asked for before signing in: on this site only, and only an address that is a page."""
    from i18n import return_path

    page = return_path(request.args.get("next", ""), request.host)
    path = page.split("?")[0]
    if path in ("/login", "/logout", "/language") or path.startswith(("/api/", "/static/")):
        return "/"
    return page


def tell(text, kind):
    """A notice for the next page of this sign-in.

    It is kept here and not in the cookie. An action can take minutes, and its answer would bring back the cookie of the
    time when it began: a sign-in that has ended meanwhile, or the language of before.
    """
    g.asked = now = time.monotonic()
    with notices_lock:
        for ended in [token for token, rows in notices.items() if now - rows[-1][0] > 1800]:
            del notices[ended]
        notices.setdefault(session.get("linux_token"), []).append((now, kind, text, ""))


@app.template_global()
def told():
    """The notices of this page, each of them once.

    A page that had to wait for an action was asked for before it ended. It leaves the result to the page that comes
    after the action. A page that could not be opened (refused) leaves a refusal to the one with the form. That one has
    the same address. What opens first can be the result of the action, in another tab.
    """
    if "told" not in g:
        token = session.get("linux_token")
        with notices_lock:
            rows = notices.pop(token, []) if token else []
            mine = [row for row in rows if row[0] <= g.asked and row[3] in ("", request.path)]
            stay = [row for row in rows if row not in mine and (not row[3] or g.asked - row[0] < 600)]
            if "unopened" in g:
                stay += [(at, kind, text, request.path) for at, kind, text, _ in mine if kind == "error"]
            if stay:
                notices[token] = sorted(stay)
        g.told = get_flashed_messages(with_categories=True) + [(kind, text) for _, kind, text, _ in mine]
    return g.told


def forget():
    """Ends the sign-in on this side. The language stays as it was chosen."""
    lang = session.get("language")
    session.clear()
    if lang:
        session["language"] = lang


def sign_out():
    try:
        call({"action": "linux_logout"})
    except (OSError, ValueError):
        pass
    forget()


def in_the_clear():
    """Whether this came over the network in plain HTTP although the dashboard has a certificate."""
    return app.config["HTTPS"] and not request.is_secure and not ipaddress.ip_address(request.remote_addr or "127.0.0.1").is_loopback


@app.before_request
def guard():
    g.asked = time.monotonic()
    if request.path == "/healthz":
        return
    if in_the_clear() and request.path != "/language" and not request.path.startswith("/static/"):
        # Nothing is done and nothing that was typed is read. A sign-in from before ends for everybody who heard its cookie.
        if session.get("linux_token"):
            sign_out()
        if by_itself():
            abort(401)  # A page that is still open says so.
        page = i18n.return_path(request.full_path, request.host) if request.method == "GET" else "/"
        return render_template("moved.html", page=page), 403
    session.setdefault("csrf", secrets.token_urlsafe(32))
    if request.method == "POST":
        token = request.headers.get("X-CSRF-Token") or request.form.get("csrf", "")
        if not secrets.compare_digest(token, session["csrf"]):
            abort(403)
    if session.get("linux_token") and request.path not in ["/login", "/language"] and not request.path.startswith("/static/"):
        try:
            identity = call({"action": "linux_session"})
            if session.get("username") != identity["username"]:
                session["username"] = identity["username"]
        except (OSError, ValueError):
            # Values are asked for all the time. Their answer leaves the cookie alone: a new sign-in may be in it by now.
            if by_itself(): abort(401)
            forget()
            if request.method == "POST" and request.path != "/logout":
                flash("로그인이 만료되어 요청을 처리하지 않았습니다. 로그인한 뒤 다시 하세요.", "error")
            return redirect(sign_in_url())
    if (
        request.path not in ["/login", "/language"]
        and not request.path.startswith("/static/")
        and not session.get("linux_token")
    ):
        if by_itself():
            abort(401)
        return redirect(sign_in_url())


@app.after_request
def headers(res):
    res.headers["Cache-Control"] = "no-store"
    res.headers["X-Content-Type-Options"] = "nosniff"
    res.headers["X-Frame-Options"] = "DENY"
    res.headers["Referrer-Policy"] = "no-referrer"
    res.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    )
    return res


BUSY = "다른 관리 작업이 진행 중입니다."  # linux_auth.py says so.
GONE = {"컨테이너를 찾을 수 없습니다.", "유효하지 않은 컨테이너 ID입니다."}  # So does docker_console.py.
UNREAD = {"Docker에서 목록을 읽지 못했습니다.", "관리 기록을 읽지 못해 정리할 항목을 정할 수 없습니다."}  # And cleanup.py.
REFUSED = {
    403: ("info", "요청을 확인하지 못했습니다", "화면을 연 지 오래되었습니다. 화면을 새로 연 뒤 다시 하세요."),
    404: ("help", "화면을 찾을 수 없습니다", "주소가 잘못되었거나 이미 삭제된 항목입니다."),
    429: ("info", "로그인 시도가 너무 많습니다", "15분 뒤에 다시 하세요."),
    500: ("warn", "화면을 열지 못했습니다", "서버에서 오류가 났습니다. 잠시 뒤에 다시 하세요."),
}


def same_page():
    """Where a page that failed can be asked for once more. A form leads back to the page it stands on."""
    if request.method == "GET":
        return i18n.return_path(request.full_path, request.host)
    if request.path in ("/manual", "/manual/pdf"):
        return url_for("manual", lab=request.form.get("lab"), document_language=request.form.get("document_language"))
    return "/labs/add/existing" if request.path in ("/labs/add/existing", "/register") else None


@app.errorhandler(HTTPException)
def refused(error):
    """A wrong address or a refused request, in the frame of the site. Whoever asks for data gets the plain answer."""
    if error.code not in REFUSED or request.path.startswith("/static/") or by_itself():
        return error
    status, (picture, title, text) = error.code, REFUSED[error.code]
    if str(getattr(error, "original_exception", "")) == BUSY:
        # The server does one thing after the other for each sign-in, and this page would have to wait for minutes.
        status, picture, text = 503, "info", "진행 중인 관리 작업이 끝난 뒤에 다시 여세요."
        g.unopened = True
    again = same_page() if status >= 500 else None
    return render_template("message.html", picture=picture, title=title, text=text, again=again), status


@app.route("/healthz")
def health():
    return jsonify(status="ok", version="0.7.8")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        key = request.remote_addr
        now = time.monotonic()
        with lock:
            failures = [t for t in attempts.get(key, []) if now - t < 900]
            if len(failures) >= 8:
                abort(429)
            identity, refusal = None, "계정 또는 비밀번호를 확인하세요."
            try:
                identity = call({"action": "linux_login", "username": request.form.get("username", ""), "password": request.form.get("password", "")})
            except ValueError:
                attempts[key] = failures + [now]
            except OSError:
                # Nobody looked at the password: this is not one of the eight attempts.
                refusal = "서버에 연결하지 못했습니다. 잠시 뒤에 다시 로그인하세요."
            if identity:
                attempts.pop(key, None)
                forget()
                session["linux_token"] = identity["token"]
                session["username"] = identity["username"]
                session["csrf"] = secrets.token_urlsafe(32)
                session.permanent = True
                return redirect(page_after_sign_in())
        flash(refusal, "error")
    return render_template("login.html")


@app.post("/logout")
def logout():
    sign_out()
    return redirect("/login")


@app.get("/")
def home():
    try:
        data = call({"action": "status"})
    except (OSError, ValueError) as e:
        if str(e) == BUSY:
            raise
        return render_template("unavailable.html"), 503
    try:
        catalog = call({"action": "catalog"})
    except (OSError, ValueError):
        catalog = {"labs": [], "jobs": [], "storage_limit": 100}
    return render_template("home.html", data=data, catalog=catalog)


@app.get("/api/status")
def status():
    return jsonify(call({"action": "status"}))


@app.post("/action")
def action():
    data = {
        k: request.form.get(k)
        for k in ["action", "lab", "user", "confirm", "password", "size_gb"]
    }
    try:
        tell(call(data)["message"], "success")
    except (OSError, ValueError) as e:
        tell(why(e), "error")
    next_url = request.form.get("next", "")
    if next_url:
        from i18n import return_path

        return redirect(return_path(next_url, request.host))
    return redirect(url_for("lab_page", lab_id=data["lab"], section="storage"))


@app.post("/api/action")
def api_action():
    try:
        return jsonify(call(request.get_json()))
    except ValueError as e:
        return jsonify(error=str(e)), 403


def access_document(lab_id, lang, note="", selected_accounts=None, or_all=False):
    """The guide of a lab, for all of its accounts or for those named. Without any lab there is no guide.

    A name the lab does not have is passed over. When none is left the guide is refused, or with or_all for all.
    """
    from documents import compose

    data = call({"action": "status"})
    if not data["labs"]:
        return data, None, None
    lab = next((l for l in data["labs"] if l["id"] == lab_id), None if lab_id else data["labs"][0])
    if lab is None:
        abort(404)
    # Nobody can sign in with an account that is gone from its container.
    lab = dict(lab, users=[u for u in lab["users"] if not u.get("missing")])
    if selected_accounts is not None:
        known = [u["name"] for u in lab["users"] if u["name"] in selected_accounts]
        selected_accounts = known or (None if or_all else [])
    catalog = call({"action": "catalog"})
    accounts = [u for l in catalog["labs"] if l["id"] == lab["id"] for u in l["users"] if not u.get("missing")]
    document_settings = json.loads(
        pathlib.Path(
            os.environ.get("H200_WEB_CONFIG", "/etc/h200-console/web.json")
        ).read_text()
    )
    return data, lab, compose(document_settings, data, lab, accounts, lang, note, selected_accounts)


@app.route("/manual", methods=["GET", "POST"])
def manual(status=200):
    from i18n import language
    from manual_pdf import sheet

    values = request.form if request.method == "POST" else request.args
    explicit = values.get("account_selection") == "explicit"
    names = values.getlist("selected_account" if explicit else "account")
    try:
        data, lab, document = access_document(
            values.get("lab"), values.get("document_language", language()), values.get("note", ""), names, or_all=True
        )
    except ValueError as e:
        if str(e) == BUSY:
            raise
        return render_template("message.html", picture="warn", title="이용 안내서를 만들지 못했습니다", text=str(e)), 400
    if lab is None:
        return render_template("manual.html", data=data, lab=None)
    chosen = [u["id"] for u in document["accounts"] if u["id"] in names or not explicit]
    return render_template("manual.html", data=data, lab=lab, document=document, sheet=sheet(document), chosen=chosen), status


@app.post("/manual/pdf")
def manual_pdf():
    from manual_pdf import make_pdf

    try:
        _, lab, document = access_document(
            request.form.get("lab"),
            request.form.get("document_language", "ko"),
            request.form.get("note", ""),
            request.form.getlist("selected_account") if request.form.get("account_selection") == "explicit" else None,
        )
    except ValueError as e:
        if str(e) == BUSY:
            raise
        # The page tells what is missing, or the setting that is wrong.
        return manual(400)
    if lab is None:
        abort(404)
    return send_file(
        make_pdf(document),
        mimetype="application/pdf",
        as_attachment=True,
        download_name="lab-access-guide_" + lab["id"] + "_" + document["language"] + ".pdf",
        max_age=0,
    )


@app.get("/labs")
def labs_page():
    return render_template("labs.html", data=call({"action": "status"}))


@app.get("/labs/add")
def lab_add_page():
    return render_template("lab_add.html")


@app.get("/containers")
def containers_page():
    data = call({"action": "status"})
    catalog = call({"action": "catalog"})
    state = request.args.get("state", "running")
    query = request.args.get("q", "").strip()[:128]
    if state not in {"running", "stopped", "all"}:
        state = "running"
    groups, counts = container_groups(data, catalog, data.get("engine_containers", []), state, query)
    return render_template("containers.html", data=data, catalog=catalog, groups=groups, counts=counts,
                           state=state, query=query)


@in_words
def set_to(value, name):
    """The value of a setting of the records with its unit: 60 of "interval" is "1분"."""
    return i18n.fill(activity_view.SETTINGS[name][1], n=value // 60 if name == "interval" else value)


@app.template_filter()
def whole(text):
    """A text whose bracket goes to the next line in one piece: "네트워크 50 MB/s 이상(3분 연속)"."""
    lead, bracket, rest = text.partition("(")
    return Markup('{}<span class="part">{}{}</span>').format(lead, bracket, rest) if lead and rest.endswith(")") else text


@app.template_filter()
def path_parts(text):
    """A path or the name of an image for a narrow place: it goes on in the next line after "/" or ":" only.

    An image without a name is known by the first twelve signs of its number, as in the lists.
    """
    text = re.sub("^sha256:([0-9a-f]{12})[0-9a-f]+$", r"\1", text or "")
    return Markup("").join(Markup('<span class="part">{}</span>').format(part)
                           for part in re.findall("/?[^/:]*[/:]|[^/:]+$", text))


@app.template_filter()
def by_gpu(labs):
    """The labs in the order of their GPUs, as on the map of the first screen."""
    held = lambda lab: lab.get("gpu_indices") or [lab.get("gpu")]
    return sorted(labs, key=lambda lab: min((g for g in held(lab) if g is not None), default=999))


def local_time(text):
    """Docker's '2026-12-24T05:02:11.123456789Z' as '2026-12-24 14:02:11' here, '' for what never started."""
    try:
        at = datetime.datetime.fromisoformat((text or "")[:19] + "+00:00")
        return at.astimezone().strftime("%Y-%m-%d %H:%M:%S") if at.year > 1 else ""
    except (OverflowError, ValueError):
        return ""


@app.get("/containers/docker/cleanup")
def cleanup_page():
    """What Docker keeps on the server's disk, and removing what nobody needs any more."""
    try:
        found = call(dict(action="docker_disk"))
    except ValueError as error:
        if str(error) not in UNREAD:
            raise
        picture, title, _ = REFUSED[500]
        return render_template("message.html", picture=picture, title=title, text=str(error), again=request.path), 500
    return render_template("cleanup.html", found=found, jobs=call({"action": "catalog"})["jobs"])


@app.get("/api/docker/disk")
def docker_disk():
    try:
        return jsonify(call(dict(action="docker_disk")))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400


@app.get("/containers/docker/<cid>")
def docker_detail(cid):
    try:
        item = call(dict(action="docker_detail", cid=cid))
    except ValueError as e:
        if str(e) in GONE:
            abort(404)
        raise
    # A container outside the labs can become one when it has a folder on the server.
    adoptable = not item["lab"] and any(
        row["name"] == item["name"] and row["mounts"] for row in call({"action": "catalog"})["available"])
    return render_template("docker_detail.html", item=item, adoptable=adoptable, started=local_time(item["started"]))


@app.get("/api/docker/<cid>/logs")
def docker_logs(cid):
    try:
        return jsonify(call(dict(action="docker_logs", cid=cid)))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400


@app.get("/api/docker/<cid>/metrics")
def docker_metrics(cid):
    try:
        item = call(dict(action="docker_detail", cid=cid))
    except ValueError as exc:
        return jsonify(error=str(exc)), 404
    return jsonify({key: item[key] for key in ("stats", "state", "gpu_memory", "gpus", "processes", "started", "memory_gib")})


def container_rows(data, catalog):
    details = {u["container"]: u for lab in catalog["labs"] for u in lab["users"]}
    rows = {}
    for lab in data["labs"]:
        for user in lab["users"]:
            key = (lab["id"], user["container"])
            row = rows.setdefault(key, dict(lab_id=lab["id"], title=lab["title"],
                name=user["container"], status=user["status"], writable=lab["writable"],
                image=details.get(user["container"], {}).get("image", "—"), accounts=[]))
            row["accounts"].append(user["name"])
    return list(rows.values())


def container_groups(data, catalog, inventory, state="all", query=""):
    """Group Docker containers like Compose projects: one group per lab, then everything outside the labs."""
    engine = {row["name"]: row for row in inventory}
    registered = container_rows(data, catalog)
    rows_by_lab, seen = {}, set()
    for reg in registered:
        eng = engine.get(reg["name"], {})
        lab = next((l for l in data["labs"] if l["id"] == reg["lab_id"]), {})
        rows_by_lab.setdefault(reg["lab_id"], []).append(dict(
            # An environment chosen here runs from an image that only has a number. The lab knows what it was made of.
            name=reg["name"], id=eng.get("id"), image=lab.get("image") or eng.get("image") or reg["image"],
            state=eng.get("state") or reg["status"],
            gpus=eng.get("gpus") or [g for g in (lab.get("gpu_indices") or [lab.get("gpu")]) if g is not None],
            accounts=reg["accounts"], href="/containers/" + reg["lab_id"]))
        seen.add(reg["name"])
    for row in inventory:
        if row["lab"] and row["name"] not in seen:
            rows_by_lab.setdefault(row["lab"], []).append(dict(
                row, accounts=[], href="/containers/" + row["lab"]))
            seen.add(row["name"])
    outside = [dict(row, accounts=[], href=url_for("docker_detail", cid=row["id"]))
               for row in inventory if row["name"] not in seen]
    every = [r for rows in rows_by_lab.values() for r in rows] + outside
    counts = dict(all=len(every), running=sum(r["state"] == "running" for r in every))
    counts["stopped"] = counts["all"] - counts["running"]

    def keep(row, lab=""):
        if state != "all" and (row["state"] == "running") != (state == "running"):
            return False
        return query.casefold() in " ".join([row["name"], lab, row["image"] or "", row.get("id") or ""]).casefold()

    groups = []
    for lab in by_gpu(data["labs"]):
        rows = rows_by_lab.get(lab["id"], [])
        shown = [r for r in rows if keep(r, lab["title"])]
        if shown or (state == "all" and not query):
            groups.append(dict(kind="lab", lab=lab, rows=shown, total=len(rows),
                               running=sum(r["state"] == "running" for r in rows)))
    shown = [r for r in outside if keep(r)]
    if shown:
        groups.append(dict(kind="outside", lab=None, rows=shown, total=len(outside),
                           running=sum(r["state"] == "running" for r in outside)))
    return groups, counts


ENDED = {"complete", "failed", "rolled_back", "recovery_required"}


def container_work(catalog, lab_id, limit=8):
    """What made the containers of a lab anew or changed their number, the newest first.

    New GPUs and a new environment are written down twice: as a job, which says why it failed, and as a record for
    the account "all", which says whether the old containers were put back. Here they are one line.
    """
    rows = []
    hour_ago = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 3600))
    for job in catalog["jobs"]:
        if job["lab"] != lab_id or job.get("kind") not in {"layout", "environment", "gpu"} or not job.get("time"):
            continue
        rows.append(dict(time=job["time"], state=job["state"], job=job["id"], user="", **job_words(job)))
    changes = [row for row in rows if row["name"] in {"개발환경 변경", "GPU 배정 변경"}]
    for record in catalog["maintenance"]:
        if record["lab"] != lab_id or not record["time"]:
            continue
        job = max((row for row in changes if record["user"] == "all" and row["time"] <= record["time"]),
                  key=lambda row: row["time"], default=None)
        if job is None:
            # Work that stood still for an hour was cut off: nobody ends it any more.
            cut = record["state"] not in ENDED and record["time"] < hour_ago
            rows.append(dict(time=record["time"], name="GPU나 개발환경 변경" if record["user"] == "all" else "다시 만들기", said="",
                             state="interrupted" if cut else record["state"], stage=record["state"], job="",
                             user="" if record["user"] == "all" else record["user"]))
        elif record["state"] in {"rolled_back", "recovery_required"}:
            job["state"] = record["state"]
    return sorted(rows, key=lambda row: row["time"], reverse=True)[:limit]


@app.get("/containers/<lab_id>")
@app.get("/containers/<lab_id>/<section>")
def container_page(lab_id, section="maintenance"):
    if section not in {"maintenance", "images"}:
        abort(404)
    data = call({"action": "status"})
    catalog = call({"action": "catalog"})
    lab = next((l for l in data["labs"] if l["id"] == lab_id), None)
    current = next((l for l in catalog["labs"] if l["id"] == lab_id), None)
    if lab is None or current is None:
        abort(404)
    return render_template("container_detail.html", data=data, catalog=catalog, lab=lab, current=current, section=section,
        containers=[row for row in container_rows(data, catalog) if row["lab_id"] == lab_id],
        started=local_time(current["users"][0]["started"]) if current["users"] else "",
        work=container_work(catalog, lab_id))


@app.get("/labs/<lab_id>")
@app.get("/labs/<lab_id>/<section>")
def lab_page(lab_id, section="overview"):
    if section in {"maintenance", "images"}:
        return redirect(url_for("container_page", lab_id=lab_id, section=section))
    titles = dict(
        overview="연구실 설정",
        accounts="계정",
        resources="자원 배정",
        limits="CPU·메모리 점유율",
        gpu="GPU",
        storage="연구실 디스크",
        backups="백업 · 안내서",
        files="저장공간 분석",
    )
    if section not in titles:
        abort(404)
    seen = None
    if section == "accounts":
        # The accounts as they are in the container. New ones come into the list with this look, so it is the first.
        try:
            seen = call(dict(action="container_accounts", lab=lab_id))
        except (OSError, ValueError):
            pass  # The page says so. It shows everything else all the same.
    data = call({"action": "status"})
    lab = next((l for l in data["labs"] if l["id"] == lab_id), None)
    if not lab:
        abort(404)
    catalog = call({"action": "catalog"})
    current = next(l for l in catalog["labs"] if l["id"] == lab_id)
    files, file_error = None, None
    if section == "files":
        try:
            files = call(
                dict(action="files", lab=lab_id, path=request.args.get("path", ""))
            )
        except (OSError, ValueError) as e:
            file_error = why(e, "서버에 연결하지 못했습니다. 잠시 뒤에 다시 시도하세요.")
    return render_template(
        "lab.html",
        files=files,
        file_error=file_error,
        seen=seen,
        people=account_view.rows(lab["users"], seen),
        data=data,
        lab=lab,
        current=current,
        catalog=catalog,
        section=section,
        titles=titles,
        storage_limit=catalog["storage_limit"],
        selected_accounts=[u["name"] for u in lab["users"]],
    )


@app.get("/monitor")
@app.get("/activity")
def old_records():
    """Where the records were before they shared one place. What was asked for goes along."""
    page = "/records" if request.path == "/monitor" else "/records/work"
    return redirect(page + ("?" + request.query_string.decode(errors="replace") if request.query_string else ""))


@app.get("/records")
def usage_page():
    return render_template("monitor.html")


@app.get("/records/state")
def devices_page():
    return render_template("devices.html")


def record_days(default):
    """The days a list of records was asked for, both ends included, as they go back into its form.

    Dates that make no sense give the usual period, and `wrong` to say so. `usual` is true for that period.
    """
    today = datetime.date.today()
    days, wrong = request.args.get("days"), False
    if days == "custom":
        try:
            start, end = (datetime.date.fromisoformat(request.args.get(k, "")) for k in ("start", "end"))
            end = min(end, today)
            wrong = not datetime.date(2000, 1, 1) <= start <= end
        except ValueError:
            wrong = True
    if days != "custom" or wrong:
        days = days if days in ("7", "30", "90") else default
        start, end = today - datetime.timedelta(days=int(days) - 1), today
    return dict(
        days=days, start=start.isoformat(), end=end.isoformat(), today=today.isoformat(), wrong=wrong, usual=days == default
    )


def record_list(template, period, choices, found, **shown):
    """A page of records with its form and the addresses of the pages before and after it."""
    kept = {k: period[k] for k in (("days", "start", "end") if period["days"] == "custom" else ("days",))}
    kept.update((k, v) for k, v in choices.items() if v)
    link = lambda page: request.path + "?" + urlencode(dict(kept, page=page))
    return render_template(
        template,
        period=period,
        choices=choices,
        filtered=any(choices.values()) or not period["usual"],
        found=found,
        newer=link(found["page"] - 1) if found["page"] > 1 else None,
        older=link(found["page"] + 1) if found["page"] < found["pages"] else None,
        **shown,
    )


@app.get("/records/work")
def work_page():
    # Reading the jobs also marks those that ended together with the server program.
    labs = call({"action": "catalog"})["labs"]
    period = record_days("7")
    asked = lambda key, known: request.args.get(key) if request.args.get(key) in known else ""
    choices = dict(
        lab=asked("lab", [l["id"] for l in labs]),
        kind=asked("kind", activity_view.KINDS),
        result=asked("result", activity_view.RESULTS),
        who=request.args.get("who", "").strip()[:128],
    )
    found = call(
        dict(choices, action="records", start=period["start"], end=period["end"], page=request.args.get("page", 1, type=int))
    )
    rows = activity_view.events(dict(labs=labs, events=found["events"]))
    return record_list(
        "activity.html",
        period,
        choices,
        found,
        labs=labs,
        rows=rows,
        kinds=activity_view.KINDS,
        results={k: activity_view.OUTCOMES[k] for k in activity_view.RESULTS},
        names=activity_view.SETTINGS,
    )


@app.get("/records/alerts")
def alerts_page():
    labs = call({"action": "catalog"})["labs"]
    period = record_days("30")
    choices = dict(lab=request.args.get("lab") if request.args.get("lab") in [l["id"] for l in labs] else "")
    midnight = lambda day, later=0: int(
        time.mktime((datetime.date.fromisoformat(day) + datetime.timedelta(days=later)).timetuple())
    )
    found = call(
        dict(
            action="telemetry",
            alerts=dict(choices, start=midnight(period["start"]), end=midnight(period["end"], 1), page=request.args.get("page", 1, type=int)),
        )
    )
    return record_list(
        "alerts.html", period, choices, found, labs=labs, rows=activity_view.alerts(found["events"], labs)
    )


@app.route("/records/settings", methods=["GET", "POST"])
def record_settings():
    """How often is measured, from when on something is told, and how long the records stay."""
    if request.method == "POST":
        # The page sends only what was changed on it, so that it does not undo what somebody else has set meanwhile.
        values = {k: int(v) if v.isdecimal() else v for k, v in request.form.items() if k in activity_view.SETTINGS}
        try:
            call({"action": "telemetry_retention", "values": values})
            tell("저장했습니다. 다음 측정부터 적용합니다.", "success")
        except (OSError, ValueError) as e:
            tell(why(e), "error")
        return redirect("/records/settings")
    found = call({"action": "telemetry", "settings": True})
    return render_template("record_settings.html", found=found, names=activity_view.SETTINGS)


@app.route("/labs/add/new", methods=["GET", "POST"])
@app.route("/provision", methods=["GET", "POST"])
def provision_page():
    if request.method == "GET" and request.path == "/provision":
        return redirect("/labs/add/new" + ("?" + request.query_string.decode("utf-8") if request.query_string else ""))
    if request.method == "POST":
        try:
            result = call(
                dict(
                    action="provision_submit",
                    plan=request.form.get("plan"),
                    storage_name=request.form.get("storage_name"),
                    confirm=request.form.get("confirm"),
                )
            )
            tell(result["message"], "success")
        except (ValueError, OSError) as exc:
            tell(why(exc), "error")
        return redirect("/labs/add/new")
    data = call({"action": "status"})
    used = {i for l in data["labs"] for i in l.get("gpu_indices", [l["gpu"]])}
    requested_gpu = request.args.get("gpu", "")
    default_gpu = next(
        (g["index"] for g in data["gpus"] if str(g["index"]) == requested_gpu),
        None,
    )
    if default_gpu is None:
        default_gpu = next(
            (
                g["index"]
                for g in sorted(data["gpus"], key=lambda g: -g["index"])
                if g["index"] not in used and not g["util"] and g["used"] <= 32
            ),
            None,
        )
    return render_template(
        "provision.html",
        changes=call({"action": "provision_plans"}),
        data=data,
        default_gpu=default_gpu,
        environment_templates=call({"action": "provision_sources"}),
    )


@app.post("/provision/prepare")
def provision_prepare():
    fields = [
        "id",
        "title",
        "new_user",
        "password",
        "password_confirm",
        "confirm_user",
        "ack_delete",
        "source_container",
        "image_mode",
        "image_provider",
        "image_tag",
        "gpu_index",
        "storage_gb",
        "storage_name",
        "ack_shared",
        "display_name",
        "student_id",
        "email",
        "notes",
    ]
    req = {k: request.form.get(k, "") for k in fields}
    req["action"] = "provision_prepare"
    try:
        tell(call(req)["message"], "success")
    except (ValueError, OSError) as e:
        tell(why(e), "error")
    return redirect("/labs/add/new")


@app.get("/api/provision")
def provision_status():
    return jsonify(call({"action": "provision_plans"}))


@app.get("/api/catalog")
def catalog_api():
    """What a page follows while work goes on: that work is always among the newest.

    lab, kind: only the past work that one list shows. The newest work of all labs could hold none of it.
    """
    found = call({"action": "catalog"})
    wanted = {k: request.args[k] for k in ("lab", "kind") if request.args.get(k)}
    # A backup is written down without a kind.
    jobs = [j for j in found["jobs"] if wanted.items() <= {"lab": j.get("lab"), "kind": j.get("kind") or "backup"}.items()]
    return jsonify(dict(found, maintenance=found["maintenance"][:20],
        jobs=[dict(job, **job_words(job)) for job in jobs[:20]]))


@app.get("/api/images/<provider>")
def images_api(provider):
    import image_catalog

    try:
        return jsonify(image_catalog.catalog(provider))
    except ValueError:
        abort(400)


@app.post("/hot-action")
def hot_action():
    fields = [
        "ack_idle_sessions",
        "review_token",
        "native_accounts",
        "ack_downtime",
        "ack_recreate",
        "ack_environment",
        "ack_shared",
        "expected_fingerprint",
        "display_name",
        "student_id",
        "email",
        "joined_on",
        "expires_on",
        "notes",
        "expected",
        "expected_id",
        "expected_started",
        "title",
        "action",
        "lab",
        "user",
        "confirm",
        "cpu",
        "ram",
        "consistency",
        "new_user",
        "password",
        "password_confirm",
        "confirm_user",
        "ack_delete",
        "image_provider",
        "image_tag",
        "root_access",
        "permission_profile",
        "storage",
        "gpu_selection",
        "scope",
        "container_name",
        "picks",
    ]
    req = {k: request.form.get(k) for k in fields}
    if req.get("action") == "gpu_reconfigure":
        req["gpu_selection"] = ",".join(request.form.getlist("gpu_selection"))
    try:
        tell(call(req)["message"], "success")
    except (ValueError, OSError) as e:
        tell(why(e), "error")
    next_url = request.form.get("next", "")
    if next_url:
        from i18n import return_path

        return redirect(return_path(next_url, request.host))
    # Work on the whole server has no page of a lab to go back to.
    if req["action"] == "disk_cleanup":
        return redirect("/containers/docker/cleanup")
    target = {
        "container_rename": "maintenance",
        "lab_separate": "maintenance",
        "lab_restart": "maintenance",
        "lab_share": "maintenance",
        "gpu_reconfigure": "gpu",
        "maintenance_restart": "maintenance",
        "maintenance_recreate": "maintenance",
        "resources": "limits",
        "backup": "backups",
        "adduser": "accounts",
        "profile_save": "images",
        "environment_apply": "images",
    }.get(req["action"], "accounts" if (req["action"] or "").startswith("account_") else "overview")
    if target in {"maintenance", "images"}:
        return redirect(url_for("container_page", lab_id=req.get("lab", ""), section=target))
    return redirect(url_for("lab_page", lab_id=req.get("lab", ""), section=target))


@app.route("/labs/add/existing", methods=["GET", "POST"])
@app.route("/register", methods=["GET", "POST"])
def register_page():
    if request.method == "GET" and request.path == "/register":
        return redirect("/labs/add/existing")
    if request.method == "POST":
        req = {
            k: request.form.get(k)
            for k in ["id", "title", "container", "storage", "username", "port"]
        }
        req["action"] = "register"
        try:
            tell(call(req)["message"], "success")
            return redirect("/labs")
        except (OSError, ValueError) as e:
            tell(why(e), "error")
    return render_template("register.html", catalog=call({"action": "catalog"}))


@app.get("/language")
def set_language():
    from i18n import TRANSLATIONS

    lang = request.args.get("lang")
    if lang in TRANSLATIONS:
        session["language"] = lang
    from i18n import return_path

    return redirect(
        return_path(request.args.get("next") or request.referrer or "/", request.host)
    )


@app.get("/api/translations")
def translations():
    from i18n import language, TRANSLATIONS

    return jsonify(TRANSLATIONS.get(language(), {}))


@app.after_request
def localize_response(response):
    if response.mimetype == "text/html":
        from i18n import language, LocalizedHTML

        parser = LocalizedHTML(language())
        parser.feed(response.get_data(as_text=True))
        response.set_data("".join(parser.parts))
        response.headers["Content-Language"] = language()
    return response


@app.get("/api/document-defaults")
def document_defaults():
    return jsonify(settings.get("document_defaults", {}))


@app.context_processor
def language_options():
    from i18n import TRANSLATIONS, language

    return {
        "permission_profiles": __import__("permissions").CATALOG["profiles"],
        "current_language": language(),
        "access_host": settings.get("access_host", ""),
        "languages": {
            code: phrases.get("_language_name", code)
            for code, phrases in TRANSLATIONS.items()
        },
    }


@app.get("/api/storage-usage/<lab_id>")
def storage_usage_api(lab_id):
    try:
        return jsonify(
            call(
                dict(
                    action="storage_usage",
                    lab=lab_id,
                    path=request.args.get("path", ""),
                )
            )
        )
    except (ValueError, OSError) as e:
        return jsonify(error=str(e)), 400


@app.get("/api/telemetry")
def telemetry_api():
    try:
        return jsonify(
            call(
                {
                    "action": "telemetry",
                    "hours": request.args.get("hours", "2"),
                    "start": request.args.get("start"),
                    "end": request.args.get("end"),
                }
            )
        )
    except ValueError as e:
        return jsonify(error=str(e)), 400


@app.get("/api/telemetry/live")
def telemetry_live():
    """The minutes of the last hours for the moving lines of the start page."""
    try:
        return jsonify(call({"action": "telemetry", "live": request.args.get("hours", "1")}))
    except ValueError as e:
        return jsonify(error=str(e)), 400


@app.get("/api/telemetry/trend")
def telemetry_trend():
    """How one account, or a whole lab, went over the period of the usage table."""
    asked = {k: request.args.get(k) for k in ("lab", "user", "hours", "start", "end")}
    try:
        return jsonify(call({"action": "telemetry", "trend": asked}))
    except ValueError as e:
        return jsonify(error=str(e)), 400


USAGE_COLUMNS = (
    "연구실",
    "계정",
    "구분",
    "실행 시간(시간)",
    "네트워크 받기(바이트)",
    "네트워크 보내기(바이트)",
    "네트워크 최고(바이트/초)",
    "네트워크 최고 시각",
    "GPU 점유 시간(시간)",
    "GPU 메모리 기간 평균(MiB)",
    "GPU 메모리 최고(MiB)",
    "GPU 최고 시각",
    "메모리 기간 평균(바이트)",
    "메모리 최고(바이트)",
    "메모리 최고 시각",
    "디스크 읽기(바이트)",
    "디스크 쓰기(바이트)",
    "디스크 최고(바이트/초)",
    "디스크 최고 시각",
    "저장 공간(바이트)",
    "저장 공간 변화(바이트)",
    "저장 공간 조사 시각",
    "CPU 기간 평균(코어)",
    "CPU 최고(코어)",
    "CPU 최고 시각",
    "계정별 네트워크를 잰 시간(시간)",
    "저장 공간 조사 범위",
)
USAGE_SCOPES = {
    "account": "개별 컨테이너",
    "shared_member": "공용 컨테이너 사용자",
    "shared_container": "공용 컨테이너 전체",
    "lab": "연구실 합계",
}


def usage_rows(usage, titles, translate_text):
    """CSV rows: every account, then one total per lab.

    An empty cell means the value was not or cannot be measured; 0 was measured. The last columns tell for how
    long the network use of an account in a shared container was counted, which can be less than it ran, and
    whether some folders were left out when the size of its folder was measured.
    """

    def when(ts):
        return (
            datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
            if ts
            else ""
        )

    def number(value, scale=1, digits=0):
        if value is None:
            return ""
        value = value / scale
        return round(value, digits) if digits else int(round(value))

    def text(value):
        # Spreadsheet programs run cells that start with these as formulas.
        value = str(value)
        return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value

    rows = []
    for r in usage.get("subjects", []):
        name = r["user"] or translate_text("공용 컨테이너")
        rows.append(
            [
                text(titles.get(r["lab"], r["lab"])),
                text(name),
                translate_text(USAGE_SCOPES.get(r["scope"], r["scope"])),
                number(r["seconds"], 3600, 2),
                number(r["rx"]),
                number(r["tx"]),
                number(r["network_peak"]),
                when(r["network_peak_ts"]),
                number(r["gpu_busy"], 3600, 2),
                number(r["gpu_avg"], 1, 1),
                number(r["gpu_peak"]),
                when(r["gpu_peak_ts"]),
                number(r["memory_avg"]),
                number(r["memory_peak"]),
                when(r["memory_peak_ts"]),
                number(r["read"]),
                number(r["write"]),
                number(r["io_peak"]),
                when(r["io_peak_ts"]),
                number(r["storage_last"]),
                number(r["storage_change"]),
                when(r["storage_last_ts"]),
                number(r["cpu_avg"], 100, 2),
                number(r["cpu_peak"], 100, 2),
                when(r["cpu_peak_ts"]),
                number(r["network_s"], 3600, 2) if r["scope"] == "shared_member" or r["network_missed"] else "",
                translate_text("#some-folders" if r["storage_partly"] else "#all-folders") if r["storage_last"] is not None else "",
            ]
        )
    for lab in usage.get("labs", []):
        rows.append(
            [
                text(titles.get(lab["lab"], lab["lab"])),
                translate_text("연구실 합계"),
                translate_text(USAGE_SCOPES["lab"]),
                "",
                number(lab.get("rx")),
                number(lab.get("tx")),
                number(lab.get("network_peak")),
                when(lab.get("network_peak_ts")),
                number(lab.get("gpu_busy"), 3600, 2),
                number(lab.get("gpu_avg"), 1, 1),
                number(lab.get("gpu_peak")),
                when(lab.get("gpu_peak_ts")),
                number(lab.get("memory_avg")),
                number(lab.get("memory_peak")),
                when(lab.get("memory_peak_ts")),
                number(lab.get("read")),
                number(lab.get("write")),
                number(lab.get("io_peak")),
                when(lab.get("io_peak_ts")),
                number(lab.get("used_last")),
                number(lab.get("storage_change")),
                when(lab.get("used_last_ts")),
                number(lab.get("cpu_avg"), 100, 2),
                number(lab.get("cpu_peak"), 100, 2),
                when(lab.get("cpu_peak_ts")),
                "",
                translate_text("#all-folders") if lab.get("used_last") is not None else "",
            ]
        )
    return rows


@app.get("/api/telemetry/usage.csv")
def telemetry_usage_csv():
    import csv, io
    from i18n import language, translate

    try:
        data = call(
            {
                "action": "telemetry",
                "hours": request.args.get("hours", "24"),
                "start": request.args.get("start"),
                "end": request.args.get("end"),
            }
        )
    except ValueError as e:
        asked = request.args.to_dict()
        if all(re.fullmatch("[0-9]{1,11}", asked.get(k, "")) for k in ("start", "end")):
            # The file is asked for by seconds, the page by days.
            day = lambda ts: datetime.datetime.fromtimestamp(ts).date().isoformat()
            asked.update(start=day(int(asked["start"])), end=day(max(1, int(asked["end"])) - 1))
        again = "/records?" + urlencode(asked)
        return render_template("message.html", picture="warn", title="CSV 파일을 만들지 못했습니다", text=str(e), again=again), 400
    lang = language()
    usage = data.get("usage") or {}
    titles = {
        d["lab"]: d.get("title") or d["lab"]
        for d in (data.get("latest") or {}).get("disks", [])
    }
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow([translate(c, lang) for c in USAGE_COLUMNS])
    writer.writerows(usage_rows(usage, titles, lambda t: translate(t, lang)))
    stamp = lambda ts: datetime.datetime.fromtimestamp(ts).strftime("%Y%m%d-%H%M")
    name = "server-usage-%s-%s.csv" % (
        stamp(usage.get("from_ts") or time.time()),
        stamp(usage.get("to_ts") or time.time()),
    )
    # The byte-order mark lets spreadsheet programs read Korean text correctly.
    return Response(
        "\ufeff" + out.getvalue(),
        mimetype="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="%s"' % name,
            "Cache-Control": "no-store",
        },
    )


@app.post("/api/telemetry/retention")
def telemetry_retention():
    try:
        return jsonify(
            call({"action": "telemetry_retention", "values": request.get_json()})["settings"]
        )
    except (ValueError, TypeError) as e:
        return jsonify(error=str(e)), 400


@app.get("/api/lab-usage/<lab_id>")
def lab_usage_api(lab_id):
    try:
        return jsonify(call({"action": "telemetry", "usage_lab": lab_id}))
    except ValueError:
        abort(404)
