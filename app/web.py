import datetime, json, os, pathlib, secrets, socket, threading, time
from urllib.parse import urlencode
from flask import (
    Flask,
    Response,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
    send_file,
)
from flask import has_request_context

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
    TRUSTED_HOSTS=os.environ.get("H200_TRUSTED_HOSTS", "127.0.0.1,localhost").split(
        ","
    ),
)
app.add_template_filter(i18n.day_name)
attempts = {}
lock = threading.Lock()


def call(data):
    data = dict(data)
    if has_request_context() and data.get("action") != "linux_login":
        data["_session"] = session.get("linux_token")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(150)
        s.connect(
            os.environ.get("H200_BROKER_SOCKET", "/run/h200-console/control.sock")
        )
        s.sendall((json.dumps(data) + "\n").encode())
        res = json.loads(s.makefile("rb").readline(1024 * 1024))
    if not res["ok"]:
        raise ValueError(res["error"])
    return res["data"]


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


@app.before_request
def guard():
    if request.path == "/healthz":
        return
    session.setdefault("csrf", secrets.token_urlsafe(32))
    if request.method == "POST":
        token = request.headers.get("X-CSRF-Token") or request.form.get("csrf", "")
        if not secrets.compare_digest(token, session["csrf"]):
            abort(403)
    if session.get("linux_token") and request.path not in ["/login", "/language"] and not request.path.startswith("/static/"):
        try:
            identity = call({"action": "linux_session"})
            session["username"] = identity["username"]
        except (OSError, ValueError):
            session.clear()
            if request.path.startswith("/api/"): abort(401)
            return redirect(sign_in_url())
    if (
        request.path not in ["/login", "/language"]
        and not request.path.startswith("/static/")
        and not session.get("linux_token")
    ):
        if request.path.startswith("/api/"):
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
            try:
                identity = call({"action": "linux_login", "username": request.form.get("username", ""), "password": request.form.get("password", "")})
            except (OSError, ValueError):
                identity = None
            if identity:
                attempts.pop(key, None)
                lang = session.get("language")
                session.clear()
                session["language"] = lang
                session["linux_token"] = identity["token"]
                session["username"] = identity["username"]
                session["csrf"] = secrets.token_urlsafe(32)
                session.permanent = True
                return redirect(page_after_sign_in())
            attempts[key] = failures + [now]
        flash("계정 또는 비밀번호를 확인하세요.", "error")
    return render_template("login.html")


@app.post("/logout")
def logout():
    try:
        call({"action": "linux_logout"})
    except (OSError, ValueError):
        pass
    session.clear()
    return redirect("/login")


@app.get("/")
def home():
    try:
        data = call({"action": "status"})
    except (OSError, ValueError):
        return render_template("unavailable.html"), 503
    try:
        catalog = call({"action": "catalog"})
    except (OSError, ValueError):
        catalog = {"labs": [], "jobs": [], "storage_limit": 100}
    try:
        provision_info = call({"action": "provision_plans"})
    except (OSError, ValueError):
        provision_info = {"storage_max_gb": catalog.get("storage_limit", 1000)}
    return render_template(
        "home.html", data=data, catalog=catalog, provision_info=provision_info
    )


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
        flash(call(data)["message"], "success")
    except (OSError, ValueError) as e:
        flash(str(e), "error")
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


def access_document(lab_id, lang, note="", selected_accounts=None):
    from documents import compose

    data = call({"action": "status"})
    lab = next(
        (l for l in data["labs"] if l["id"] == lab_id),
        data["labs"][0] if not lab_id and data["labs"] else None,
    )
    if lab is None:
        abort(404)
    catalog = call({"action": "catalog"})
    accounts = next((l["users"] for l in catalog["labs"] if l["id"] == lab["id"]), [])
    document_settings = json.loads(
        pathlib.Path(
            os.environ.get("H200_WEB_CONFIG", "/etc/h200-console/web.json")
        ).read_text()
    )
    return data, lab, compose(document_settings, data, lab, accounts, lang, note, selected_accounts)


@app.route("/manual", methods=["GET", "POST"])
def manual():
    from i18n import language

    values = request.form if request.method == "POST" else request.args
    selected = values.getlist("selected_account") if values.get("account_selection") == "explicit" else None
    lang = values.get("document_language", language())
    try:
        data, lab, document = access_document(values.get("lab"), lang, values.get("note", ""), selected)
    except ValueError as e:
        return str(e), 400
    return render_template(
        "manual.html", data=data, lab=lab, document=document, locale=lang, selected_accounts=[u["id"] for u in document["accounts"]]
    )


@app.post("/manual/pdf")
def manual_pdf():
    from manual_pdf import make_pdf

    try:
        data, lab, document = access_document(
            request.form.get("lab"),
            request.form.get("document_language", "ko"),
            request.form.get("note", ""),
            request.form.getlist("selected_account") if request.form.get("account_selection") == "explicit" else None,
        )
        pdf = make_pdf(document)
    except ValueError as e:
        return str(e), 400
    return send_file(
        pdf,
        mimetype="application/pdf",
        as_attachment=True,
        download_name="Orvia_" + lab["id"] + "_" + document["language"] + ".pdf",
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


@app.get("/containers/docker/<cid>")
def docker_detail(cid):
    try:
        item = call(dict(action="docker_detail", cid=cid))
    except ValueError as exc:
        return str(exc), 404
    return render_template("docker_detail.html", item=item)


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
    return jsonify({key: item[key] for key in ("stats", "state", "gpu_memory", "gpus", "processes", "started")})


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
            name=reg["name"], id=eng.get("id"), image=eng.get("image") or reg["image"],
            state=eng.get("state") or ("running" if reg["status"] == "running" else "exited"),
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

    def keep(row):
        if state != "all" and (row["state"] == "running") != (state == "running"):
            return False
        return query.casefold() in (row["name"] + " " + (row["image"] or "") + " " + (row.get("id") or "")).casefold()

    groups = []
    for lab in data["labs"]:
        rows = rows_by_lab.get(lab["id"], [])
        shown = [r for r in rows if keep(r)]
        if shown or (state == "all" and not query):
            groups.append(dict(kind="lab", lab=lab, rows=shown, total=len(rows),
                               running=sum(r["state"] == "running" for r in rows)))
    shown = [r for r in outside if keep(r)]
    if shown:
        groups.append(dict(kind="outside", lab=None, rows=shown, total=len(outside),
                           running=sum(r["state"] == "running" for r in outside)))
    return groups, counts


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
        containers=[row for row in container_rows(data, catalog) if row["lab_id"] == lab_id])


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
            file_error = str(e)
    return render_template(
        "lab.html",
        files=files,
        file_error=file_error,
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


def record_days(default):
    """The days a list of records was asked for, both ends included, as they go back into its form.

    Dates that make no sense give the usual period, and `wrong` to say so.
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
    return dict(days=days, start=start.isoformat(), end=end.isoformat(), today=today.isoformat(), wrong=wrong)


def record_list(template, period, choices, found, **shown):
    """A page of records with its form and the addresses of the pages before and after it."""
    kept = {k: period[k] for k in (("days", "start", "end") if period["days"] == "custom" else ("days",))}
    kept.update((k, v) for k, v in choices.items() if v)
    link = lambda page: request.path + "?" + urlencode(dict(kept, page=page))
    return render_template(
        template,
        period=period,
        choices=choices,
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
    # Adding a lab reports its steps in English, also on a Korean page.
    words = i18n.TRANSLATIONS[i18n.language()]
    for job in (row["job"] for row in rows if row["job"]):
        job["message"] = words.get(job["message"], job["message"])
    return record_list(
        "activity.html",
        period,
        choices,
        found,
        labs=labs,
        rows=rows,
        kinds=activity_view.KINDS,
        results={k: activity_view.OUTCOMES[k] for k in activity_view.RESULTS},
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
            flash(result["message"], "success")
        except (ValueError, OSError) as exc:
            flash(str(exc), "error")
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
        flash(call(req)["message"], "success")
    except (ValueError, OSError) as e:
        flash(str(e), "error")
    return redirect("/labs/add/new")


@app.get("/api/provision")
def provision_status():
    return jsonify(call({"action": "provision_plans"}))


@app.get("/api/catalog")
def catalog_api():
    return jsonify(call({"action": "catalog"}))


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
    ]
    req = {k: request.form.get(k) for k in fields}
    if req.get("action") == "gpu_reconfigure":
        req["gpu_selection"] = ",".join(request.form.getlist("gpu_selection"))
    try:
        flash(call(req)["message"], "success")
    except (ValueError, OSError) as e:
        flash(str(e), "error")
    next_url = request.form.get("next", "")
    if next_url:
        from i18n import return_path

        return redirect(return_path(next_url, request.host))
    target = {
        "container_rename": "maintenance",
        "account_metadata": "accounts",
        "account_create": "accounts",
        "lab_separate": "maintenance",
        "account_backup": "accounts",
        "account_delete": "accounts",
        "lab_restart": "maintenance",
        "account_password": "accounts",
        "lab_share": "maintenance",
        "gpu_reconfigure": "gpu",
        "maintenance_restart": "maintenance",
        "maintenance_recreate": "maintenance",
        "resources": "limits",
        "backup": "backups",
        "adduser": "accounts",
        "profile_save": "images",
        "environment_apply": "images",
    }.get(req["action"], "overview")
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
            flash(call(req)["message"], "success")
            return redirect("/labs")
        except (OSError, ValueError) as e:
            flash(str(e), "error")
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
)
USAGE_SCOPES = {
    "account": "개별 컨테이너",
    "shared_member": "공용 컨테이너 사용자",
    "shared_container": "공용 컨테이너 전체",
    "lab": "연구실 합계",
}


def usage_rows(usage, titles, translate_text):
    """CSV rows: every account, then one total per lab.

    An empty cell means the value was not or cannot be measured; 0 was measured.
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
                "",
                "",
                number(lab.get("gpu_busy"), 3600, 2),
                number(lab.get("gpu_avg"), 1, 1),
                "",
                "",
                number(lab.get("memory_avg")),
                "",
                "",
                number(lab.get("read")),
                number(lab.get("write")),
                "",
                "",
                number(lab.get("used_last")),
                number(lab.get("storage_change")),
                when(lab.get("used_last_ts")),
                number(lab.get("cpu_avg"), 100, 2),
                "",
                "",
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
        return jsonify(error=str(e)), 400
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
    name = "orvia-usage-%s-%s.csv" % (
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
            call({"action": "telemetry_retention", "values": request.get_json()})
        )
    except (ValueError, TypeError) as e:
        return jsonify(error=str(e)), 400


@app.get("/api/lab-usage/<lab_id>")
def lab_usage_api(lab_id):
    try:
        return jsonify(call({"action": "telemetry", "usage_lab": lab_id}))
    except ValueError:
        abort(404)
