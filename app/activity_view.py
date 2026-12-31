"""The audit log in the words the screens use, and searching it.

Reading only: nothing here writes to the log. Unknown actions keep their identifier.
"""

import datetime
import json
import re

PAGE = 50
# So many lines in a row from before the period end the search.
EARLY = 500

# Kinds of work, as offered by the filter.
KINDS = {
    "account": "계정",
    "limits": "GPU와 한도",
    "storage": "디스크와 백업",
    "container": "컨테이너",
    "setup": "연구실과 서버 설정",
    "signin": "로그인",
}
ACTIONS = {
    "account_create": ("account", "계정 추가"),
    "adduser": ("account", "계정 추가"),
    "account_ssh_on": ("account", "SSH 접속 켜기"),
    "account_ssh_off": ("account", "SSH 접속 끄기"),
    "account_admin_on": ("account", "관리자 권한 주기"),
    "account_admin_off": ("account", "관리자 권한 빼기"),
    "account_home": ("account", "개인 폴더 변경"),
    "account_number": ("account", "계정 번호 변경"),
    "account_restore": ("account", "계정 다시 만들기"),
    "account_forget": ("account", "목록에서 계정 빼기"),
    "account_delete": ("account", "계정 삭제"),
    "account_metadata": ("account", "계정 정보 변경"),
    "account_password": ("account", "비밀번호 변경"),
    "password": ("account", "비밀번호 변경"),
    "gpu_reconfigure": ("limits", "GPU 배정 변경"),
    "resources": ("limits", "CPU와 메모리 한도 변경"),
    "gpu_test": ("limits", "GPU 점검"),
    "grow": ("storage", "디스크 확장"),
    "storage_grow": ("storage", "디스크 확장"),
    "backup": ("storage", "연구실 파일 백업"),
    "account_backup": ("storage", "개인 폴더 백업"),
    "lab_restart": ("container", "컨테이너 다시 시작"),
    "maintenance_restart": ("container", "컨테이너 다시 시작"),
    "maintenance_recreate": ("container", "컨테이너 다시 만들기"),
    "recreate": ("container", "컨테이너 다시 만들기"),
    "create": ("container", "컨테이너 만들기"),
    "start": ("container", "컨테이너 켜기"),
    "stop": ("container", "컨테이너 끄기"),
    "container_rename": ("container", "컨테이너 이름 변경"),
    "disk_cleanup": ("container", "디스크 정리"),
    "environment_apply": ("container", "개발환경 변경"),
    "lab_share": ("container", "컨테이너 합치기"),
    "lab_separate": ("container", "컨테이너 나누기"),
    "provision_prepare": ("setup", "연구실 추가 준비"),
    "provision_submit": ("setup", "연구실 추가"),
    "register": ("setup", "기존 컨테이너 연결"),
    "metadata": ("setup", "연구실 이름 변경"),
    "profile_save": ("setup", "개발환경 저장"),
    "telemetry_retention": ("setup", "기록 설정 변경"),
    "linux_login": ("signin", "로그인"),
    "linux_logout": ("signin", "로그아웃"),
    "identity_check": ("signin", "권한 확인"),
}
# Opening a page changes nothing, so these are not work.
VIEWS = {"files", "provision_plans"}

# Work that goes on after the request was taken, with the kind of job that says how it ended.
JOBS = {
    "account_create": "account",
    "account_delete": "account",
    "account_backup": "account",
    "account_home": "account",
    "account_number": "account",
    "lab_share": "layout",
    "lab_separate": "layout",
    "gpu_reconfigure": "gpu",
    "environment_apply": "environment",
    "provision_submit": "provision",
    "backup": None,
    "disk_cleanup": "cleanup",
}
# What a job is called, by its kind. A backup is written down without one.
JOB_NAMES = {
    "gpu": "GPU 배정 변경",
    "environment": "개발환경 변경",
    "provision": "연구실 추가",
    "backup": "연구실 파일 백업",
    "cleanup": "디스크 정리",
    "layout": "컨테이너 구성 변경",
    "split": "컨테이너 나누기",
    "merge": "컨테이너 합치기",
}
# Which of these it was, only the first words of the message tell.
LAYOUTS = {"공용": "merge", "전환": "merge", "자동": "merge", "사용자별": "split", "분리": "split"}
ACCOUNT_JOBS = {"계정 생성": "계정 추가", "계정 백업 완료": "개인 폴더 백업", "계정과 개인 폴더 삭제": "계정 삭제", "계정 삭제 완료": "계정 삭제"}
OUTCOMES = {
    "done": "완료",
    "running": "진행 중",
    "accepted": "요청 접수",
    "failed": "실패",
    "interrupted": "중단됨",
    "denied": "권한 거부",
    "unknown": "확인 필요",
}
# What each choice of the result filter finds.
RESULTS = {
    "done": {"done"},
    "running": {"running"},
    "failed": {"failed", "interrupted"},
    "denied": {"denied"},
}

# What the minute-by-minute record notes about containers, disks and the network, how it is marked and where it leads.
ALERTS = {
    "started": ("컨테이너 켜짐", "", "container"),
    "stopped": ("컨테이너 꺼짐", "is-warn", "container"),
    "restarted": ("컨테이너 다시 시작됨", "", "container"),
    "mount_missing": ("디스크 연결 끊김", "is-bad", "disk"),
    "storage_high": ("디스크 {percent}% 이상", "is-warn", "disk"),
    "network_heavy": ("네트워크 {rate} MB/s 이상({minutes}분 연속)", "is-warn", "network"),
    # What was done with the commands of a shared container and not from here.
    "account_found": ("컨테이너에서 계정 추가됨", "", "account"),
    "account_gone": ("컨테이너에서 계정 삭제됨", "is-warn", "account"),
    "account_admin": ("컨테이너에서 관리자 권한 추가됨", "is-warn", "account"),
    "account_plain": ("컨테이너에서 관리자 권한 해제됨", "", "account"),
}
# What stands behind the name of an alert: storage_high:85%, network_heavy:<bytes a second>:80x5. An alert that does not
# tell its limit is from before that could be set.
KIND = re.compile(r"(?P<name>\w+)(?::(?P<percent>\d+)%)?(?::(?P<measured>\d+))?(?::(?P<rate>\d+)x(?P<minutes>\d+))?")
OLD_LIMITS = dict(percent=90, rate=50, minutes=3)
LEVELS = {"is-bad": "위험", "is-warn": "주의", "": "정보"}
# The settings of the records (history_store.SETTINGS) as their page and the log call them, and their value with its unit.
SETTINGS = {
    "interval": ("측정 간격", "{n}분"),
    "folder_hours": ("폴더 크기 측정 간격", "{n}시간"),
    "disk": ("디스크 사용률", "{n}% 이상"),
    "network": ("네트워크 속도(연구실 합계)", "{n} MB/s 이상"),
    "network_minutes": ("네트워크 지속 시간", "{n}분 연속"),
    "temp": ("GPU 온도", "{n} °C 이상"),
    "cpu": ("서버 CPU 사용률", "{n}% 이상"),
    "memory": ("서버 메모리 사용률", "{n}% 이상"),
    "raw_days": ("상세 기록", "{n}일"),
    "archive_days": ("요약 기록", "{n}일"),
    "event_days": ("서버 알림", "{n}일"),
}

# The log names an account for nearly everything, but only this work is about that account.
ACCOUNT_WORK = {"password", *(name for name in ACTIONS if name.startswith("account_"))} - {"account_create"}
# This work is about one container, which is one account's only where each has its own. New limits
# are not listed: they can be for one account or for all of them, and the log does not say which.
CONTAINER_WORK = {"maintenance_restart", "maintenance_recreate", "container_rename", "start", "stop", "gpu_test"}


def outcome(entry, job=None):
    """How the work ended, as a key of OUTCOMES. The log itself only says whether a request was taken."""
    if entry.get("result") != "ok":
        return entry.get("result") if entry.get("result") in ("denied", "failed") else "unknown"
    if job:
        return {"complete": "done", "failed": "failed", "interrupted": "interrupted"}.get(job.get("state"), "running")
    return "accepted" if entry.get("action") in JOBS else "done"


def job_words(job):
    """What a job is called, and what else there is to say about it: how far it is, why it failed, what is left to do."""
    kind, state, message = job.get("kind") or "backup", job.get("state"), job.get("message") or ""
    if kind == "layout":
        kind = LAYOUTS.get(message.split(" ")[0], kind)
    if kind == "account":
        name = ACTIONS[job["action"]][1] if job.get("action") in ACTIONS else next((name for start, name in ACCOUNT_JOBS.items() if message.startswith(start)), "")
    else:
        name = JOB_NAMES.get(kind, "")
    # What was interrupted has the words of a backup, whatever it was.
    if state == "interrupted" and kind != "backup" or state == "complete" and "확인 필요" not in message:
        message = "" if name else message
    return dict(name=name or message, said=message if name else "")


def events(data):
    """Log lines as rows for the screen."""
    names = {l["id"]: l["title"] for l in data.get("labs", [])}
    rows = []
    for number, e in enumerate(data.get("events", [])):
        state = e.get("state") or outcome(e)
        changed = [(name, *pair) for name, pair in (e.get("changed") or {}).items() if name in SETTINGS]
        rows.append(
            dict(
                time=e.get("time") or "",
                lab=names.get(e.get("lab"), e.get("lab") or "서버"),
                user=e.get("user") or "",
                actor=e.get("actor") or "",
                code=e.get("action") or "",
                label=ACTIONS.get(e.get("action"), ("", "관리 작업"))[1],
                state=state,
                label_result=OUTCOMES[state],
                job=e.get("job") or {},
                changed=changed,
                # What there is more to say about a line stands in a window of its own.
                window="job-" + e["job"]["id"] if e.get("job") else "change-%d" % number if changed else "",
            )
        )
    return rows


def alerts(found, labs):
    """Container, disk and network events as rows for the screen.

    Accounts are named where each has its own container. A shared one stops for all of them, so
    one name alone is from the time before the lab shared a container. Heavy use of the network
    names the accounts that had a good part in it, and a change inside a container the account that
    was changed. An alert without a lab is about the server.
    """
    known = {l["id"]: l for l in labs}
    rows = []
    for e in found:
        lab = known.get(e["lab"], {})
        kind = KIND.fullmatch(e["kind"])
        told = {k: v for k, v in kind.groupdict().items() if v} if kind else dict(name=e["kind"])
        text, mark, about = ALERTS.get(told["name"], (told["name"], "is-warn", ""))
        alone = len(e["subjects"]) == 1 and len(lab.get("users", [])) != 1
        own = about in ("network", "account") or about == "container" and (alone or lab.get("account_layout", "shared") != "shared")
        rows.append(
            dict(
                time=datetime.datetime.fromtimestamp(e["ts"]).isoformat(" ", "minutes"),
                lab=e["lab"],
                title=lab.get("title") or e["lab"],
                accounts=[name for name in e["subjects"] if name] if own else [],
                text=text,
                limits={name: told.get(name, usual) for name, usual in OLD_LIMITS.items()},
                rate=int(told["measured"]) if "measured" in told else None,
                mark=mark,
                level=LEVELS[mark],
                # The pages of a lab that is gone are gone too. Its records stay.
                about="cleanup" if not e["lab"] else about if lab or about == "network" else "",
            )
        )
    return rows


def newest_first(path, block=65536):
    """The lines of a file from the last one back, reading only as much of it as is asked for."""
    with path.open("rb") as stream:
        at = stream.seek(0, 2)
        rest = b""
        while at:
            size = min(block, at)
            at -= size
            stream.seek(at)
            lines = (stream.read(size) + rest).split(b"\n")
            rest = lines.pop(0)
            yield from reversed(lines)
        yield rest


def started_jobs(folder):
    """Every background job with the second it was asked for."""
    found = []
    for path in folder.glob("*.json"):
        try:
            job = json.loads(path.read_text())
            if job.get("time"):
                at = datetime.datetime.fromisoformat(job["time"])
            else:
                # A new lab's job notes no time, but its number is one.
                at = datetime.datetime.fromtimestamp(int(job["id"].split("-")[1]) // 10**9)
        except (AttributeError, LookupError, OSError, TypeError, ValueError):
            continue
        found.append((at, job))
    return found


def job_of(entry, at, started):
    """The job this request started: the last fitting one in the minute before the line was written."""

    def fits(job):
        if job.get("kind") != JOBS[entry["action"]]:
            return False
        # Adding a lab leaves no lab in the log. The job knows it.
        if entry.get("lab") and job.get("lab") != entry["lab"]:
            return False
        if job.get("kind") != "account":
            return True
        if job.get("action", entry["action"]) != entry["action"]:
            return False
        # Only a job that makes an account gets a port. It notes the account's name when it is done.
        made = "port" in job or "account" not in job
        return made if entry["action"] == "account_create" else not made and job["account"] == entry.get("user")

    if entry.get("result") != "ok" or entry.get("action") not in JOBS:
        return None
    minute = datetime.timedelta(seconds=60)
    near = [(asked, job) for asked, job in started if asked <= at <= asked + minute and fits(job)]
    return max(near, key=lambda pair: pair[0])[1] if near else None


def search(req, state, labs):
    """One page of the log, newest first: what was done from one day to another, by whom, and how it ended.

    `labs` is the lab part of the policy. Signing in and out is only listed when that kind is asked for.
    """
    start, end = (datetime.date.fromisoformat(str(req.get(k))) for k in ("start", "end"))
    # A wrong clock can leave lines out of order, so one early line is not the end of the period.
    stop, early = start - datetime.timedelta(days=1), 0
    who = str(req.get("who") or "").strip().casefold()
    shared = {lab: spec.get("account_layout") == "shared" for lab, spec in labs.items()}
    started = started_jobs(state / "jobs")
    log = state / "audit.jsonl"
    found = []
    for line in newest_first(log) if log.exists() else ():
        try:
            entry = json.loads(line)
            at = datetime.datetime.fromisoformat(entry["time"])
        except (LookupError, TypeError, ValueError):
            continue
        early = early + 1 if at.date() < stop else 0
        if early > EARLY:
            break
        action = entry.get("action")
        kind = ACTIONS.get(action, ("", ""))[0]
        if action in ("lab_share", "lab_separate") and entry.get("result") == "ok":
            # Only a lab that is the other way can be asked to change. So it was until this line.
            shared[entry.get("lab")] = action == "lab_separate"
        if not start <= at.date() <= end or action in VIEWS:
            continue
        if (kind != req["kind"]) if req.get("kind") else (kind == "signin"):
            continue
        job = job_of(entry, at, started)
        lab = entry.get("lab") or (job or {}).get("lab")
        if req.get("lab") and lab != req["lab"]:
            continue
        ended = outcome(entry, job)
        if ended == "accepted" and action == "account_create" and shared.get(lab):
            ended = "done"  # Where the container is shared, an account is made at once.
        if req.get("result") and ended not in RESULTS.get(req["result"], ()):
            continue
        user = None
        if action == "account_create":
            user = (job or {}).get("account")
        elif action in ACCOUNT_WORK or (action in CONTAINER_WORK and not shared.get(lab, True)):
            user = entry.get("user")
        if who and not any(who in (name or "").casefold() for name in (user, entry.get("actor"))):
            continue
        found.append(
            dict(
                time=entry["time"],
                action=action,
                lab=lab,
                user=user,
                actor=entry.get("actor"),
                state=ended,
                changed=entry.get("changed"),
                job=job
                and dict(
                    id=job.get("id"),
                    message=job.get("message"),
                    path=job.get("path") or job.get("backup"),
                    # What a clean-up took away and what had to stay.
                    **{key: job[key] for key in ("removed", "left", "freed", "more") if key in job},
                ),
            )
        )
    pages = max(1, -(-len(found) // PAGE))
    page = min(max(1, int(req.get("page") or 1)), pages)
    return dict(events=found[(page - 1) * PAGE : page * PAGE], total=len(found), page=page, pages=pages)
