"""The access guide as data: version 1 of the contract in docs/DATA_CONTRACT.md.

The page and the PDF set the same answer, so what a guide says is decided only here. No credentials and no
specifications from the request. What is not known is left out, never filled in.
"""

import datetime
import re

SCHEMA_VERSION = 1

# What stands between `...` is typed as it is written. No line ends at a \u00a0.
WORDS = {
    "ko": dict(
        product="GPU 서버 관리",
        kind="GPU 서버 이용 안내",
        issued="작성일 {0.year}년 {0.month}월 {0.day}일",
        steps="접속 방법",
        accounts="계정",
        resources="사용 환경",
        note="추가 안내",
        columns=dict(id="ID", display_name="이름", port="SSH 포트", command="접속 명령"),
        any_port="<포트>",
        any_host="<서버 주소>",
        computer=("내 컴퓨터", "터미널 또는 VS\u00a0Code"),
        lab_container="연구실 컨테이너",
        own_container="내 컨테이너",
        port="포트\u00a0{}",
        own_port="계정별\u00a0포트",
        home="개인 폴더",
        terminal=("터미널에 입력", "`{}`"),
        password=("비밀번호 입력", "처음 접속할 때는 `yes`를 먼저 입력하세요. 전달받은 비밀번호는 입력해도 보이지 않습니다."),
        code=("VS Code 사용", "Remote - SSH 확장을 설치하고 같은 명령으로 접속하세요."),
        gpus="{1} {0}개, GPU 메모리 각 {2}",
        gpu="{1} {0}개, GPU 메모리 {2}",
        core="{} 코어",
        cores="{} 코어",
        up_to="최대 {}",
        no_limit="제한 없음",
        whole_server="서버 전체 {}",
        by_server="모든 연구실이 제한 없이 함께 사용",
        by_lab="연구실 전체가 함께 사용",
        private="`{}` 개인 폴더, 다른 일반 사용자는 볼\u00a0수\u00a0없음",
        common="`/shared` 연구실 계정이 함께 쓰는 폴더",
        standard=("일반 사용자", "개인 폴더에 패키지 설치 가능"),
        admin=("컨테이너 관리자", "`sudo`로 시스템 패키지 설치 가능"),
        passwd="접속한 뒤 `passwd` 입력",
        labels=dict(
            gpu="GPU",
            cpu="CPU",
            memory="메모리",
            storage="디스크",
            environment="개발환경",
            image="이미지",
            home="폴더",
            permissions="권한",
            password_change="비밀번호 변경",
        ),
    ),
    "en": dict(
        product="GPU Server Portal",
        kind="GPU server access guide",
        issued="Issued {0:%b} {0.day}, {0.year}",
        steps="How to connect",
        accounts="Accounts",
        resources="Environment",
        note="Notes",
        columns=dict(id="ID", display_name="Name", port="SSH port", command="Connection command"),
        any_port="<port>",
        any_host="<server address>",
        computer=("Your computer", "Terminal or VS\u00a0Code"),
        lab_container="Lab container",
        own_container="Your container",
        port="port\u00a0{}",
        own_port="own\u00a0port",
        home="Personal folder",
        terminal=("Use a terminal", "`{}`"),
        password=("Enter password", "Type `yes` the first time you connect. The password stays hidden as you type."),
        code=("Use VS Code", "Install the Remote - SSH extension and connect with the same command."),
        gpus="{0} \u00d7 {1}, {2} of GPU memory each",
        gpu="{0} \u00d7 {1}, {2} of GPU memory",
        core="{} core",
        cores="{} cores",
        up_to="up to {}",
        no_limit="no limit",
        whole_server="{} in the whole server",
        by_server="shared by all labs, no limit",
        by_lab="shared by the lab",
        private="`{}` personal folder, other standard users cannot open it",
        common="`/shared` folder for all accounts of the lab",
        standard=("Standard user", "can install packages in the personal folder"),
        admin=("Container admin", "can install system packages with `sudo`"),
        passwd="Run `passwd` after signing in",
        labels=dict(
            gpu="GPU",
            cpu="CPU",
            memory="Memory",
            storage="Disk",
            environment="Software",
            image="Image",
            home="Folders",
            permissions="Permissions",
            password_change="Change password",
        ),
    ),
}
ICONS = dict(
    gpu="gpu",
    cpu="cpu",
    memory="memory",
    storage="disk",
    environment="image",
    image="image",
    home="folder",
    permissions="shield",
    password_change="lock",
)


def _number(n):
    return f"{int(n * 10 + 0.5) / 10:.1f}".replace(".0", "") if n < 99.95 else f"{int(n + 0.5):,}"


def memory(gb):
    """The amounts of templates/_units.html: memory is always GB, a disk is TB from 1,000 GB."""
    return _number(gb) + " GB"


def disk(gb):
    return f"{int(gb / 100 + 0.5) / 10:.1f} TB" if gb >= 999.5 else _number(gb) + " GB"


def lines(text, typed=True):
    """The lines of a text as (piece, typed) pairs. Without `typed` it is kept as it is: it may hold a command."""
    return [
        [(piece if i % 2 or not typed else _bound(piece), bool(i % 2)) for i, piece in enumerate(line.split("`") if typed else [line]) if piece]
        for line in text.split("\n")
    ]


def _bound(text):
    """A number stays with its unit and a version with its name. Never in a command: people copy it."""
    return re.sub(r"(?<=\d) (?=(?:GB|TB|코어|cores?)\b)|(?<=[A-Za-z]) (?=\d+\.\d)", "\u00a0", text)


def _said(text):
    return text.replace("`", "").replace("\u00a0", " ")


def compose(settings, data, lab, accounts, lang="ko", note="", selected_accounts=None):
    note = re.sub(r"\n{3,}", "\n\n", note.replace("\r\n", "\n").replace("\r", "\n")).strip()
    if lang not in WORDS or len(note) > 600:
        raise ValueError("문서 언어와 추가 안내를 확인하세요.")
    users = lab.get("users", [])
    if selected_accounts is not None:
        selected = set(selected_accounts)
        if not selected or not selected <= {u["name"] for u in users}:
            raise ValueError("계정을 1개 이상 선택하세요.")
        users = [u for u in users if u["name"] in selected]
        accounts = [u for u in accounts if u["name"] in selected]
    profile = {**settings.get("document_defaults", {}), **settings.get("document_labs", {}).get(lab["id"], {})}
    if profile.get("schema_version", 1) != SCHEMA_VERSION:
        raise ValueError("지원하지 않는 안내서 설정 버전입니다.")
    host = profile.get("access_host") or settings.get("access_host") or ""
    if host and not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", host):
        raise ValueError("서버 주소 설정을 확인하세요.")

    words = WORDS[lang]
    layout = "shared" if lab.get("home_only") else lab.get("account_layout")
    ports = {u["port"] for u in users if u.get("port")}
    port = ports.pop() if len(ports) == 1 else None
    # A guide for one person names that person; one for several shows where the own ID goes.
    person = users[0]["name"] if len(users) == 1 else "<ID>"
    connect = "ssh -p {} {}@{}".format
    listed = [
        dict(
            id=u["name"],
            display_name=(u.get("profile") or {}).get("display_name") or "",
            port=str(u.get("port") or ""),
            command=connect(u["port"], u["name"], host) if host and u.get("port") else "",
        )
        for u in users
    ]
    shown = dict(
        id=True,
        display_name=any(u["display_name"] for u in listed),
        port=len({u["port"] for u in listed}) > 1 or not host,
        command=bool(host),
    )
    way = [
        ("computer", "laptop", *words["computer"]),
        (
            "container",
            "container",
            words["own_container" if layout == "separate" else "lab_container"],
            ", ".join(filter(None, [host, words["port"].format(port) if port else words["own_port"] if users else ""])),
        ),
        ("home", "home", words["home"], f"`{home(person)}`"),
    ]
    steps = [
        ("terminal", words["terminal"][0], words["terminal"][1].format(connect(port or words["any_port"], person, host or words["any_host"]))),
        ("password", *words["password"]),
        ("code", *words["code"]),
    ]
    resources = [
        dict(id=key, icon=ICONS[key], label=words["labels"][key], value=_said(text), lines=lines(text))
        for key, text in _resources(data, lab, accounts, words, layout, profile.get("environment_" + lang), person)
        if text
    ]
    return dict(
        schema_version=SCHEMA_VERSION,
        lab_id=lab["id"],
        title=lab.get("title") or lab["id"],
        language=lang,
        host=host,
        product=words["product"],
        kind=words["kind"],
        issued=words["issued"].format(datetime.date.today()),
        headings={part: words[part] for part in ("steps", "accounts", "resources", "note")},
        way=[dict(id=key, icon=icon, name=name, lines=lines(text)) for key, icon, name, text in way],
        steps=[dict(id=key, name=name, lines=lines(text)) for key, name, text in steps],
        columns=[dict(id=key, label=label) for key, label in words["columns"].items() if shown[key]],
        accounts=listed,
        resources=resources + _extra_fields(profile.get("extra_fields", []), lang),
        note=note,
        shared_memory=bool(accounts) and any(not u.get("ram") for u in accounts),
    )


def home(person):
    return "/root" if person == "root" else "/home/" + person


def _resources(data, lab, accounts, words, layout, environment, person):
    """What the accounts work with, as (id, text) pairs. An empty text is a thing that is not known."""
    say = lambda *parts: ", ".join(filter(None, parts))
    begin = lambda text: text[:1].upper() + text[1:]
    by_lab = words["by_lab"] if layout == "shared" else ""
    model = re.sub(r"\s*/\s*\d+ threads$", "", data.get("cpu_model") or "").replace("N/A", "")
    total = memory(data["memory_total_gib"]) if data.get("memory_total_gib") else ""
    size = lab.get("storage_gb") if lab.get("storage_gb") is not None else lab.get("allocated_gb")
    cores = lambda n: words["core" if n == 1 else "cores"].format(_number(n))
    cpu = say(model, cores(data["cpu_count"]) if data.get("cpu_count") else "")

    def limits(key, amount, server, limited, free):
        """One line when the accounts have one limit. Else the server, then a line for each limit with its accounts."""
        held = {}
        for u in accounts:
            held.setdefault(u.get(key) or None, []).append(u["name"])
        said = {n: words["up_to"].format(amount(n)) if n else words["no_limit"] for n in held}
        if len(held) > 1:
            return "\n".join(filter(None, [server, *(begin(said[n]) + ": " + ", ".join(names) for n, names in held.items())]))
        return "".join(limited(say(said[n], by_lab)) if n else free for n in held)

    def permissions():
        """Sudo is promised only where the settings of the container let it work."""
        people = [u for u in accounts if u["name"] != "root"]
        known = [u for u in people if u.get("permissions")]
        admins = [u["name"] for u in known if u["permissions"].get("container_sudo") and u["permissions"].get("status") == "configured"]
        if len(admins) in (0, len(people)):
            return ", ".join(words["admin" if admins else "standard"]) if known else ""
        return "{}: {}\n{} ({}): {}".format(*words["standard"], words["admin"][0], ", ".join(admins), words["admin"][1])

    kinds = {}
    for g in data.get("gpus", []):
        if g["index"] in lab.get("gpu_indices", [lab.get("gpu")]):
            kind = (g.get("name") or "GPU", memory(g["total"] / 1024))
            kinds[kind] = kinds.get(kind, 0) + 1
    folders = [words["private"].format(home(person)) if layout else ""]
    if lab.get("shared_folder", layout == "shared" and not lab.get("home_only")):
        folders.append(words["common"])
    # The fingerprint of an image tells a reader nothing.
    named = lambda text: "" if text.startswith("sha256:") else text
    environment = say(*map(named, _plain(environment).splitlines()))
    image = named(lab.get("image") or "")
    return [
        ("gpu", "\n".join(words["gpus" if n > 1 else "gpu"].format(n, *kind) for kind, n in kinds.items())),
        ("cpu", limits("cpu", cores, cpu, lambda own: begin(say(model, own)), cpu and begin(say(cpu, words["by_server"])))),
        ("memory", limits("ram", memory, words["whole_server"].format(total) if total else "", begin, begin(say(total, words["by_server"])))),
        ("storage", say(disk(size), words["by_lab"]) if size is not None else ""),
        ("environment", environment),
        ("image", f"`{image}`" if image and not environment else ""),
        ("home", "\n".join(filter(None, folders))),
        ("permissions", permissions()),
        ("password_change", words["passwd"] if layout == "shared" and lab.get("account_backend") == "native_etc" else ""),
    ]


def _plain(text):
    """Text from the settings, with the comma of the rest of the guide between its parts."""
    return re.sub(r"\s+·\s+", ", ", str(text or "")).strip()


def _extra_fields(extras, lang):
    if not isinstance(extras, list) or len(extras) > 12:
        raise ValueError("안내서 추가 항목 설정을 확인하세요.")
    rows = []
    for field in extras:
        label, content = (_plain(field.get(key + "_" + lang) or field.get(key)) for key in ("label", "value"))
        if len(label) > 80 or len(content) > 1200:
            raise ValueError("안내서 추가 항목 길이를 확인하세요.")
        if content:
            rows.append(dict(id=str(field.get("id") or ""), icon="", label=label, value=content, lines=lines(content, typed=False)))
    return rows
