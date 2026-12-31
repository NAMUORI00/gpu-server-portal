"""What can be done from the dashboard with an account of a shared container, whoever made that account.

Every change is made with the container's own commands, which lock its account files, and is looked at afterwards. When a
step fails, those before it are taken back.
"""

import contextlib
import logging
import pathlib
import re
import shutil
import subprocess
import threading
import time
import uuid

import container_accounts
import hotops
import native_accounts
import shared_accounts
from container_accounts import GROUP, chosen, free_number, idle, look

BUSY = "다른 관리 작업이 진행 중입니다."
CHANGED = "계정 상태가 바뀌었습니다. 화면을 새로 열어 확인하세요."
NUMBER_FIRST = "번호가 root와 같은 계정입니다. 먼저 새 번호를 주세요."
# So long a big folder may take, in seconds.
LONG = 6 * 3600
# The new folder is $1 and its owner $2. Nothing is left of one that cannot be finished.
MAKE = """mkdir -m 700 "$1" || exit 1
( umask 077 && cd "$1" && mkdir .tmp .cache .conda &&
  echo '[ ! -f /etc/profile.d/research.sh ] || . /etc/profile.d/research.sh' > .bashrc &&
  echo '. ~/.bashrc' > .bash_profile && chown -R "$2" . ) || { rm -rf "$1"; exit 1; }"""
# From $1 to $2, where nothing stands yet. A link stays at the old place, because an environment of conda has the path of
# its folder in its programs.
MOVE = '[ ! -e "$2" ] && [ ! -L "$2" ] && mv -T -- "$1" "$2" && ln -srT -- "$2" "$1"'
MOVE_BACK = '[ ! -L "$1" ] || rm -f -- "$1"; [ -e "$1" ] || mv -T -- "$2" "$1"'
# A copy keeps owners, rights and times. The original stays until everything is done.
COPY = '[ ! -e "$2" ] && [ ! -L "$2" ] || exit 1; cp -aT -- "$1" "$2" || { rm -rf -- "$2"; exit 1; }'
COPIED = 'rm -rf -- "$1" && ln -srT -- "$2" "$1"'


@contextlib.contextmanager
def alone():
    if not hotops.JOB_LOCK.acquire(blocking=False):
        raise ValueError(BUSY)
    try:
        yield
    finally:
        hotops.JOB_LOCK.release()


@contextlib.contextmanager
def steps(box):
    """Commands in a container, each with the one that takes it back.

    One that can stop half-way is taken back even then: `half` says that its undo harms nothing it did not do.
    """
    back = []

    def run(command, setting, timeout):
        return hotops.run("docker", "exec", *(["-e", setting] if setting else []), box, *command, timeout=timeout)

    def do(*command, undo=None, half=False, settings=("", ""), timeout=120):
        if undo and half:
            back.append((undo, settings[1]))
        said = run(command, settings[0], timeout)
        if undo and not half:
            back.append((undo, settings[1]))
        return said

    try:
        yield do
    except BaseException as error:
        for undo, setting in reversed(back):
            try:
                run(undo, setting, LONG)
            except (OSError, subprocess.SubprocessError):
                logging.exception("A change of an account could not be taken back: %s", undo)
        if isinstance(error, subprocess.SubprocessError):
            logging.warning("A command in the container failed: %s %s", error, getattr(error, "stderr", ""))
            raise ValueError("컨테이너에서 명령이 실패해 바꾸지 않았습니다.") from error
        raise


def there(account):
    if not account["there"]:
        raise ValueError("컨테이너에 없는 계정입니다. 먼저 다시 만들거나 목록에서 빼세요.")


def record(spec, name):
    """What the policy has about an account: an empty record when it is not on the list."""
    return next((user for user in spec["users"] if user["name"] == name), {})


def keep(cfg):
    hotops.save(hotops.ETC / "policy.json", cfg)


def password(req):
    value = shared_accounts.new_password(req)
    with alone():
        _, _, obj, a = chosen(req)
        there(a)
        native_accounts.set_password(obj["Id"], a["name"], value)
    return {"message": "비밀번호를 변경했습니다. 내부 passwd와 동일하게 적용됩니다."}


def rewrite(do, a, uid=None, gid=None, home=None):
    """Put another number, group or folder into the line of an account, and nothing else.

    usermod refuses that while anything runs under the number, and under the number of root something always does. It
    would also change the owner of every file before it comes back. vipw takes the same lock and puts the finished file
    in the place of the old one. A file that is changed in the second of its last change counts as unchanged there.
    """
    if not re.fullmatch(r"[\w./@+$ -]*", a["home"]):
        raise ValueError("계정의 개인 폴더 경로를 확인하세요.")
    before = a["uid"], a["gid"], a["home"]
    after = tuple(old if new is None else new for old, new in zip(before, (uid, gid, home)))
    name = re.sub(r"[.$+]", r"[\g<0>]", a["name"])

    def edit(old, new):
        line = r"s|^\(%s:[^:]*\):%d:%d:\([^:]*\):[^:]*:|\1:%d:%d:\2:%s:|" % (name, *old[:2], *new)
        return """VISUAL=f() { sleep 1; sed -i '%s' "$1"; }; f""" % line

    do("vipw", settings=(edit(before, after), edit(after, before)), undo=("vipw",))


def own_group(do, cfg, spec, a):
    """The number of a main group that is the account's alone."""
    if a["own_group"]:
        return int(a["own_group"])
    number = free_number(cfg, spec)
    do("groupadd", "-g", str(number), a["name"], undo=("groupdel", a["name"]))
    return number


# ---------- SSH and sudo ----------


def ssh(req, on):
    """Open or close the way in by SSH. Whoever is in stays in."""
    with alone():
        cfg, spec, obj, a = chosen(req)
        there(a)
        name, part = a["name"], a["groups"].get(GROUP, ())
        if on and not a["uid"]:
            raise ValueError(NUMBER_FIRST)
        with steps(obj["Id"]) as do:
            if on:
                if a["shell"].endswith(("nologin", "false")):
                    do("usermod", "-s", "/bin/bash", name, undo=("usermod", "-s", a["shell"], name))
                if not part:
                    do("usermod", "-aG", GROUP, name, undo=("gpasswd", "-d", name, GROUP))
                if a["expired"]:
                    do("usermod", "-e", "", name, undo=("usermod", "-e", a["expires"], name))
                if a["password"] == "locked":
                    do("usermod", "-U", name, undo=("usermod", "-L", name))
            else:
                if "member" in part:
                    do("gpasswd", "-d", name, GROUP, undo=("usermod", "-aG", GROUP, name))
                if "primary" in part:
                    rewrite(do, a, gid=own_group(do, cfg, spec, a))
            if look(spec, name)["ssh"] is not on:
                raise ValueError("컨테이너의 계정 설정이 달라 SSH 접속을 바꾸지 못했습니다. 컨테이너에서 계정을 확인하세요.")
        if on and a["folder"] == "own":
            # The login settings of the container name these. They are made as the account itself, whose rights lead no
            # further than its own files. Without them it can work, too.
            children = ["/home/%s/%s" % (name, child) for child in (".tmp", ".cache", ".conda")]
            with contextlib.suppress(subprocess.SubprocessError):
                hotops.run("docker", "exec", "--user", "%d:%d" % (a["uid"], a["gid"]), obj["Id"], "mkdir", "-p", "-m", "700", *children)
    if not on:
        return {"message": "SSH 접속을 껐습니다. 이미 열려 있는 접속은 그대로입니다."}
    if a["password"] == "none":
        return {"message": "SSH 접속을 켰습니다. 비밀번호가 없으니 비밀번호 변경에서 정하세요."}
    return {"message": "SSH 접속을 켰습니다."}


def admin(req, on):
    """Give or take the right to become root in the container with sudo."""
    with alone():
        cfg, spec, obj, a = chosen(req)
        there(a)
        name = a["name"]
        if not a["uid"]:
            raise ValueError(NUMBER_FIRST)
        if on and not container_accounts.sudo_works(spec):
            raise ValueError("이 컨테이너에서는 관리자 권한(sudo)을 쓸 수 없습니다. 개발환경 변경에서 컨테이너 관리자를 고르면 쓸 수 있습니다.")
        groups, lines = set(), {}
        for why in [] if on else a["grounds"]:
            if why["kind"] == "group":
                groups.add(why["group"])
            elif why["kind"] == "line":
                lines.setdefault("/etc/" + why["file"], []).append("%d,%dd" % (why["first"], why["last"]))
            else:
                raise ValueError("sudo 설정 파일(/etc/%s)에 다른 계정과 함께 적혀 있어 여기에서 뺄 수 없습니다. 컨테이너에서 이 파일을 고치세요." % why["file"])
        with steps(obj["Id"]) as do:
            if on and "sudo" not in a["groups"]:
                do("usermod", "-aG", "sudo", name, undo=("gpasswd", "-d", name, "sudo"))
            for group in sorted(groups):
                if "member" in a["groups"][group]:
                    do("gpasswd", "-d", name, group, undo=("usermod", "-aG", group, name))
                if "primary" in a["groups"][group]:
                    rewrite(do, a, gid=own_group(do, cfg, spec, a))
            for path, gone in lines.items():
                # sudo passes over files with a dot in their name.
                do("cp", "-a", path, path + ".before", undo=("mv", "-f", path + ".before", path))
                do("sed", "-i", ";".join(gone), path)
                do("visudo", "-cf", path)
            after = look(spec, name)
            others = [{other["name"]: other.get("admin") for other in account["others"]} for account in (a, after)]
            if after["admin"] is not on or others[0] != others[1]:
                raise ValueError("컨테이너의 sudo 설정이 달라 관리자 권한을 바꾸지 못했습니다. 컨테이너에서 /etc/sudoers를 확인하세요.")
            if record(spec, name):
                record(spec, name)["root_access"] = on
                keep(cfg)
        for path in lines:
            with contextlib.suppress(subprocess.SubprocessError):
                hotops.run("docker", "exec", obj["Id"], "rm", "-f", path + ".before")
    if not on:
        return {"message": "관리자 권한을 뺐습니다. 이미 관리자로 하고 있는 작업은 그대로입니다."}
    if a["password"] == "none":
        return {"message": "관리자 권한을 주었습니다. sudo가 비밀번호를 물으니 비밀번호 변경에서 정하세요."}
    return {"message": "관리자 권한을 주었습니다. 다음 접속부터 sudo를 쓸 수 있습니다."}


# ---------- an account that is gone from the container ----------


def forget(req):
    """Take an account that is no longer in the container from the list. Its folder stays where it is."""
    with alone():
        cfg, spec, _, a = chosen(req, running=False)
        if a["there"]:
            raise ValueError("컨테이너에 있는 계정은 목록에서 뺄 수 없습니다. 없애려면 계정을 삭제하세요.")
        if len(spec["users"]) <= 1:
            raise ValueError("연구실의 마지막 계정은 목록에서 뺄 수 없습니다.")
        container_accounts.free_start(spec)
        spec["users"] = [user for user in spec["users"] if user["name"] != a["name"]]
        keep(cfg)
    if a["folder"] == "none":
        return {"message": "계정을 목록에서 뺐습니다."}
    return {"message": "계정을 목록에서 뺐습니다. 개인 폴더는 그대로 있습니다."}


def again(req):
    """Make an account anew that somebody removed inside the container, with its number from before if nobody has that now."""
    with alone():
        cfg, spec, obj, a = chosen(req)
        if a["there"]:
            raise ValueError("컨테이너에 이미 존재하는 계정입니다.")
        name, own = a["name"], "/home/" + a["name"]
        number = a["uid"] if a["uid"] and not a["twins"] else free_number(cfg, spec)
        with steps(obj["Id"]) as do:
            group = ["-g", name] if a["own_group"] else ["-U"]
            do("useradd", "-M", *group, "-u", str(number), "-G", GROUP, "-d", own, "-s", "/bin/bash", name, undo=("userdel", name))
            made = look(spec, name)
            if made["folder"] == "none":
                do("sh", "-c", MAKE, "sh", own, "%d:%d" % (number, made["gid"]), undo=("rm", "-rf", "--", own))
            user = record(spec, name)
            user.pop("missing", None)
            user["uid"] = number
            if made["admin"] is not None:
                user["root_access"] = made["admin"]
            keep(cfg)
    return {"message": "계정을 다시 만들었습니다. 비밀번호 변경에서 비밀번호를 정하세요."}


# ---------- the folder and the number ----------


def stands(do, path):
    """(owner, whether it is a folder, whether a disk begins there) of a place in the container. None when nothing is there."""
    try:
        owner, mode, disk = do("stat", "-c", "%u %f %m", "--", path).split(" ", 2)
    except subprocess.CalledProcessError:
        return None
    return int(owner), int(mode, 16) & 0o170000 == 0o040000, disk == path


def personal(do, a):
    """Whether a folder at another place than /home/<ID> is the account's own, and whether it can be moved.

    root owns the whole system, others may live in the same folder, and a disk is more than one folder.
    """
    found = stands(do, a["home"]) if a["folder"] in ("aside", "outside") and a["uid"] else None
    own = found is not None and found[:2] == (a["uid"], True)
    others = any((other.get("home", "") + "/").startswith(a["home"].rstrip("/") + "/") for other in a["others"])
    return own, own and not others and not found[2]


def hand_over(do, path, before, after, back=True):
    """Give the files that an account has in a folder another (number, group). A group of None stays what it is.

    The group goes first, and the folder itself is the last in each round. So the folder tells who owned it before until
    everything is done, and work that was broken off can be done again.
    """
    rounds = [("--from=%d" % before[0], str(after[0]), "--from=%d" % after[0], str(before[0]))]
    if before[1] is not None and before[1] != after[1]:
        rounds.insert(0, ("--from=%d:%d" % before, ":%d" % after[1], "--from=%d:%d" % (before[0], after[1]), ":%d" % before[1]))
    for whose, now, others, then in rounds:
        do("chown", "-hR", whose, now, "--", path, undo=("chown", "-hR", others, then, "--", path) if back else None, half=True, timeout=LONG)


def settle(do, cfg, spec, obj, a, progress):
    """Give an account a folder of its own at /home/<ID>, the only place that is measured and backed up.

    Returns what was done, and the folder that is no longer needed.
    """
    way, state = a["home"], a["folder"]
    own, owner = "/home/" + a["name"], (a["uid"], a["gid"])
    if not a["uid"]:
        raise ValueError(NUMBER_FIRST)
    if state == "own":
        raise ValueError(CHANGED)
    if state == "left":
        progress("개인 폴더의 주인 바꾸는 중")
        try:
            hand_over(do, own, (a["holder"], a["holder_group"]), owner, back=False)
        except subprocess.SubprocessError as error:
            raise ValueError("개인 폴더에 있는 일부 파일의 주인을 바꾸지 못했습니다. 다시 하면 남은 파일을 이어서 바꿉니다.") from error
        return "개인 폴더의 주인 변경 완료", None
    ready = stands(do, own)
    if ready and state == "shared" and ready[:2] == (a["uid"], True):
        rewrite(do, a, home=own)
        return "개인 폴더 연결 완료", None
    if ready or state == "blocked":
        raise ValueError("%s에 이미 다른 파일이나 폴더가 있습니다. 컨테이너에서 확인한 뒤 다시 시도하세요." % own)
    its_own, movable = personal(do, a)
    if not movable:
        do("sh", "-c", MAKE, "sh", own, "%d:%d" % owner, undo=("rm", "-rf", "--", own))
        if way != own:
            rewrite(do, a, home=own)
        # What is in a folder that others live in as well stays there.
        return "개인 폴더 만들기 완료" + (", 이전 폴더 확인 필요: " + container_accounts.printable(way) if its_own else ""), None
    progress("개인 폴더 옮기는 중")
    if state == "aside":
        do("sh", "-c", MOVE, "sh", way, own, undo=("sh", "-c", MOVE_BACK, "sh", way, own), half=True)
    else:
        idle(obj, a)
        needed = int(do("du", "-sb", "--", way, timeout=LONG).split()[0])
        if shutil.disk_usage(pathlib.Path(spec["storage"])).free < needed + 1024**3:
            raise ValueError("연구실 디스크에 빈 공간이 부족해 개인 폴더를 옮기지 않았습니다.")
        do("sh", "-c", COPY, "sh", way, own, undo=("rm", "-rf", "--", own), timeout=LONG)
        idle(obj, a)
    rewrite(do, a, home=own)
    return "개인 폴더 옮기기 완료", way if state == "outside" else None


def renumber(do, cfg, spec, obj, a, progress):
    """Give an account a number of its own, so that its use can be counted and its files told from those of others."""
    name, own = a["name"], "/home/" + a["name"]
    if a["folder"] == "blocked":
        raise ValueError("%s에 이미 다른 파일이나 폴더가 있습니다. 컨테이너에서 확인한 뒤 다시 시도하세요." % own)
    number, group = free_number(cfg, spec), a["gid"]
    if any(other["there"] and (other["uid"], other["gid"]) == (a["uid"], group) for other in a["others"]):
        # It has the main group of the account whose number it has, too.
        group = own_group(do, cfg, spec, a)
    place = a["home"] if personal(do, a)[1] else own
    ready = stands(do, place)
    if not ready:
        do("sh", "-c", MAKE, "sh", own, "%d:%d" % (number, group), undo=("rm", "-rf", "--", own))
    rewrite(do, a, uid=number, gid=group, home=place)
    if ready and ready[:2] == (a["uid"], True):
        progress("개인 폴더의 주인 바꾸는 중")
        hand_over(do, place, (a["uid"], a["gid"]), (number, group))
    now, user = look(spec, name), record(spec, name)
    if now["uid"] != number:
        raise ValueError("컨테이너의 계정 정보가 서로 달라 번호를 바꾸지 못했습니다.")
    if user:
        user["uid"] = number
        if user.get("root_access") and now["admin"] is False:
            user["root_access"] = False  # It was one through its number: that of root, or one that a rule of sudo names.
        keep(cfg)
    return "계정 번호 변경 완료: %d" % number, None


WORK = {"account_home": settle, "account_number": renumber}


def submit(req):
    """Work that takes as long as there are files."""
    _, _, _, a = chosen(req)
    there(a)
    # The window on the page said what would be done with the account as it was then.
    if str(req.get("expected", "")) != (a["folder"] if req["action"] == "account_home" else str(a["uid"])):
        raise ValueError(CHANGED)
    if not hotops.JOB_LOCK.acquire(blocking=False):
        raise ValueError(BUSY)
    job = dict(id=uuid.uuid4().hex[:12], lab=req["lab"], account=a["name"], kind="account", action=req["action"], state="queued",
               time=time.strftime("%Y-%m-%d %H:%M:%S"), message="작업 준비 중")
    try:
        (hotops.STATE / "jobs").mkdir(exist_ok=True)
        hotops.save(hotops.STATE / "jobs" / (job["id"] + ".json"), job)
        threading.Thread(target=worker, args=(dict(req), job), daemon=True).start()
    except Exception:
        hotops.JOB_LOCK.release()
        raise
    return {"message": "작업을 시작했습니다. 끝나면 작업 기록에 결과가 나옵니다."}


def worker(req, job):
    def progress(message, state="running"):
        job.update(state=state, message=message)
        hotops.save(hotops.STATE / "jobs" / (job["id"] + ".json"), job)

    try:
        progress("작업 준비 중")
        cfg, spec, obj, a = chosen(req)
        with steps(obj["Id"]) as do:
            done, old = WORK[req["action"]](do, cfg, spec, obj, a, progress)
            if req["action"] == "account_home" and look(spec, a["name"])["folder"] != "own":
                raise ValueError("컨테이너의 계정 정보가 서로 달라 개인 폴더를 바꾸지 못했습니다.")
        if old:
            # Everything is in the new place, and the account uses that.
            try:
                hotops.run("docker", "exec", obj["Id"], "sh", "-c", COPIED, "sh", old, "/home/" + a["name"], timeout=LONG)
            except (OSError, subprocess.SubprocessError):
                logging.exception("The folder of an account from before could not be removed: %s", old)
                done += ", 이전 폴더 확인 필요: " + container_accounts.printable(old)
        progress(done, "complete")
    except ValueError as error:
        progress(str(error), "failed")
    except Exception:
        logging.exception("The work on an account failed")
        progress("계정 작업을 완료하지 못했습니다. 컨테이너에서 계정을 확인하세요.", "failed")
    finally:
        hotops.JOB_LOCK.release()


ACTIONS = {
    "account_ssh_on": lambda req: ssh(req, True),
    "account_ssh_off": lambda req: ssh(req, False),
    "account_admin_on": lambda req: admin(req, True),
    "account_admin_off": lambda req: admin(req, False),
    "account_restore": again,
    "account_forget": forget,
    "account_home": submit,
    "account_number": submit,
}
