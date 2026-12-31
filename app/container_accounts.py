"""The accounts of a shared container that has its whole /etc on the laboratory's disk, as they really are.

A laboratory's administrator can make, change and remove accounts in such a container with the usual commands. So its
files say who there is, and the list of the dashboard follows them: what is new comes into the list, what is gone is
marked. For that the files are read from the laboratory's disk, and nothing is run in the container. An account itself
is changed only when somebody asks for it on its page (native_accounts, account_lifecycle).
"""

import collections
import contextlib
import copy
import datetime
import io
import logging
import os
import pathlib
import posixpath
import re
import stat
import subprocess
import tarfile
import time

import account_profile
import hotops
import shared_etc
from shared_accounts import validate_shared

# The SSH server of the container lets in only who is in this group.
GROUP = "orvia-research"
# An ID that can be the name of a folder and part of an address: letters of any language, digits and a few signs.
NAME = re.compile(r"\w[\w.@+$-]{0,63}")
# So many accounts that were made inside one container come into the list: every one is measured each minute.
MOST = 100
# More lines than this in an account file are no laboratory, but a command that went wrong.
LINES = 1000
NOBODY = 65534
FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
# What the shared container runs when it starts, next to its /etc, and the lines in it that ask for one account.
START = "entrypoint.sh"
ASKS = re.compile(r'^\[\[ "\$RESEARCH_USER" .*\n|^id "\$RESEARCH_USER" .*\n', re.M)
# What could not be read the last time, by laboratory. The log of the server says it once and not every minute.
FAILED = {}


def own_files(spec):
    """Whether the container has account files of its own, which the commands in it can change."""
    return spec.get("account_layout") == "shared" and spec.get("account_backend") == "native_etc"


@contextlib.contextmanager
def inside(root, *way):
    """A folder of the laboratory's disk. It is opened step by step, so that a link somebody put there leads nowhere."""
    here = os.dup(root) if isinstance(root, int) else os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for step in way:
            deeper = os.open(step, FOLDER, dir_fd=here)
            os.close(here)
            here = deeper
        yield here
    finally:
        os.close(here)


# ---------- sudo ----------


def statements(text):
    """What a sudoers file says, one statement after the other, with the numbers of its first and last line."""
    said, first = "", None
    for number, line in enumerate(text.split("\n"), 1):
        first = first or number
        if line.endswith("\\"):
            said += line[:-1] + " "
            continue
        # A number sign starts a remark, but "#1000" is the account with this number.
        yield re.sub(r"#(?!\d|include).*", "", said + line).strip(), first, number
        said, first = "", None


def everything(what):
    """Whether the right side of a rule allows every command, and as root."""
    whom = re.match(r"\s*\(([^:)]*)", what)
    if whom and not {"ALL", "root", "#0"} & {word.strip() for word in whom[1].split(",")}:
        return False
    commands = re.sub(r"\([^)]*\)|\b[A-Z_]+:", " ", what)
    return any(command.strip() == "ALL" for command in commands.split(","))


def sudo_rules(etc):
    """The rules that let somebody do everything as root, the names for several accounts in them, and whether that is all.

    It is not when a file cannot be read, or when a rule is written in a way that is not understood here.
    """
    rules, aliases, sure = [], {}, True

    def look(name, folder):
        nonlocal sure
        try:
            text = shared_etc.content(posixpath.basename(name), folder)
        except (OSError, ValueError):
            sure = False
            return
        for said, first, last in statements(text):
            include = re.fullmatch(r"[@#]include(dir)?\s+(\S+)", said)
            if include and include[1] and posixpath.normpath(include[2]) == "/etc/sudoers.d":
                try:
                    with inside(folder, "sudoers.d") as more:
                        # sudo passes over these names, too.
                        for one in sorted(n for n in os.listdir(more) if "." not in n and not n.endswith("~")):
                            look("sudoers.d/" + one, more)
                except FileNotFoundError:
                    pass
                except OSError:
                    sure = False
                continue
            kind = re.match(r"(\w+)_Alias\s+(.*)", said)
            if kind and kind[1] == "User":
                for part in kind[2].split(":"):
                    alias, _, members = part.partition("=")
                    aliases[alias.strip()] = [word.strip() for word in members.split(",")]
            if include or kind or not said or said.startswith("Defaults"):
                sure = sure and not include
                continue
            who, _, rest = re.sub(r"\s*,\s*", ",", said).replace("\t", " ").partition(" ")
            if "=" not in rest or '"' in who or "\\" in who:
                sure = False
            elif everything(rest.partition("=")[2]):
                rules.append(dict(who=who.split(","), file=name, first=first, last=last))

    try:
        os.stat("sudoers", dir_fd=etc, follow_symlinks=False)
    except FileNotFoundError:
        return [], {}, True  # There is no sudo in this container.
    look("sudoers", etc)
    return rules, aliases, sure


def meant(words, account, groups, aliases, deep=0):
    """Whether these words of a rule mean the account. As in sudo the last one that fits counts."""
    result = False
    for word in words:
        plain = word.lstrip("!")
        if (
            plain in ("ALL", account["name"], "#%d" % account["uid"])
            or plain.startswith("%") and plain[1:] in groups
            or deep < 5 and plain in aliases and meant(aliases[plain], account, groups, aliases, deep + 1)
        ):
            result = not word.startswith("!")
    return result


def grounds(account, groups, rules, aliases):
    """Why an account may do everything with sudo: a group it is in, a line of its own, or something else."""
    found = []
    for rule in rules:
        if meant(rule["who"], account, groups, aliases):
            by = [word for word in rule["who"] if meant([word], account, groups, aliases)]
            if rule["who"] == [account["name"]]:
                found.append(dict(rule, kind="line"))
            elif len(by) == 1 and re.match("%[^#]", by[0]) and by[0][1:] != GROUP:
                # Leaving the group of SSH would close the way in as well: that rule is one for everybody.
                found.append(dict(rule, kind="group", group=by[0][1:]))
            else:
                found.append(dict(rule, kind="other"))
    return found


def sudo_works(spec):
    """Whether a program in the container can become root at all. Without that a rule of sudo gives nothing."""
    try:
        config = hotops.obj(hotops.name(spec, spec["users"][0]))["HostConfig"]
    except (subprocess.SubprocessError, LookupError):
        return False
    return not config.get("ReadonlyRootfs") and not any(str(x).startswith("no-new-privileges") for x in config.get("SecurityOpt") or [])


# ---------- the accounts ----------


def entry(disk, way):
    """What stands at a place on the disk, as the disk has it: a link is a link. None when there is nothing."""
    try:
        with inside(disk, *way[:-1]) as folder:
            return os.stat(way[-1], dir_fd=folder, follow_symlinks=False)
    except FileNotFoundError:
        return None


def lives(disk, name, uid, homes, numbers, groups):
    """What is to be said about the personal folder of an account.

    own      /home/<ID>, and it belongs to the account. Only this one is measured, backed up and deleted.
    none     There is none.
    left     /home/<ID>, but it belongs to another number, as after an account was made anew.
    aside    A folder of its own at another place under /home.
    outside  Not on the laboratory's disk. With a new container it would be gone.
    shared   The folder of another account, or one that is nobody's own.
    blocked  Something else stands at the place of the folder.
    """
    way = homes[name]
    if not way.startswith("/home/"):
        return dict(folder="outside")
    if way != "/home/" + name:
        above = {way} | {str(step) for step in pathlib.PurePosixPath(way).parents if str(step) not in ("/", "/home")}
        host = next((other for other, home in homes.items() if other != name and home in above), "")
        if host:
            return dict(folder="shared", owner=host)
    try:
        found = entry(disk, way[len("/home/") :].split("/"))
    except OSError:
        return dict(folder="blocked")  # There is a link or a file on the way to it.
    if found is None:
        return dict(folder="none")
    if not stat.S_ISDIR(found.st_mode):
        return dict(folder="blocked")
    mine = found.st_uid == uid
    if way != "/home/" + name:
        return dict(folder="aside" if mine else "shared")
    if mine:
        return dict(folder="own")
    # A group is one person's when it is gone or called like an account. Its files go to the account with the folder.
    called = next((key for key, row in groups.items() if row[2] == str(found.st_gid)), None)
    return dict(
        folder="left", holder=found.st_uid, holder_group=found.st_gid if called is None or called in homes else None,
        owner=next(iter(numbers.get(found.st_uid, [])), ""),
    )


def by_name(rows, fields):
    """The lines of an account file by the name in front. Of two with the same name Linux takes the first."""
    found = {}
    for row in rows:
        if row[0]:
            found.setdefault(row[0], row + [""] * (fields - len(row)))
    return found


def named_group(name, groups):
    """The number of the group that is called like the account, as useradd makes one. "" when there is none."""
    return groups[name][2] if name in groups else ""


def printable(text, limit=100):
    """What a file can hold and no page can show must not keep the list from being read."""
    return "".join(c if c.isprintable() else "?" for c in text)[:limit]


def read(spec):
    """Every account of the container in the order of its file, and then those that only the policy still has.

    A password itself is not among what is told, only whether there is one.
    """
    root = pathlib.Path(spec["storage"]).resolve()
    with inside(root, ".admin", "shared", "etc") as etc:
        passwd, shadow, group = (shared_etc.rows(key, etc) for key in ("passwd", "shadow", "group"))
        rules, aliases, sure = sudo_rules(etc)
    lines = by_name((row for row in passwd if len(row) == 7 and all(re.fullmatch("[0-9]{1,10}", number) for number in row[2:4])), 7)
    if "root" not in lines or lines["root"][2] != "0":
        raise ValueError("The account file of the container is not complete")
    if len(lines) > LINES:
        raise ValueError("The account file of the container has more than %d accounts" % LINES)
    secrets, groups = by_name(shadow, 9), by_name(group, 4)
    homes = {name: "/" + posixpath.normpath(row[5] or "/").lstrip("/") for name, row in lines.items()}
    numbers = collections.defaultdict(list)
    for name, row in lines.items():
        numbers[int(row[2])].append(name)
    recorded = {user["name"]: user for user in spec["users"]}
    lowest = min((int(lines[name][2]) for name in recorded if name in lines and int(lines[name][2]) >= 1000), default=NOBODY)
    found = []
    with inside(root) as disk:
        for name, (_, _, uid, gid, comment, _, shell) in lines.items():
            uid, secret, within = int(uid), secrets.get(name, [""] * 9), {}
            for key, _, number, members in (row[:4] for row in groups.values()):
                how = {"member"} if name in members.split(",") else set()
                how |= {"primary"} if number == gid else set()
                if how:
                    within[key] = within["#" + number] = how
            login = not shell.endswith(("nologin", "false"))
            password = "none" if not secret[1].strip("!*") else "locked" if secret[1].startswith("!") else "set"
            # The last day on which it may sign in, if somebody set one.
            until = datetime.date(1970, 1, 1) + datetime.timedelta(int(secret[7])) if re.fullmatch("[0-9]{1,6}", secret[7]) else None
            expired = until is not None and until < datetime.date.today()
            account = dict(name=name, uid=uid, gid=int(gid), there=True, usable=bool(NAME.fullmatch(name)))
            why = grounds(account, within, rules, aliases)
            account.update(
                lives(disk, name, uid, homes, numbers, groups),
                home=homes[name],
                shell=shell,
                full_name=printable(comment.split(",")[0].strip()),
                password=password,
                expires=str(until or ""),
                expired=expired,
                # Whether the SSH server lets it in at all. It never does that for root.
                ssh=GROUP in within and login and uid > 0 and password != "locked" and not expired,
                admin=True if uid == 0 or why else False if sure else None,
                grounds=why,
                groups=within,
                own_group=named_group(name, groups),
                twins=[other for other in numbers[uid] if other != name],
                guests=[other for other, home in homes.items() if other != name and (home + "/").startswith("/home/" + name + "/")],
            )
            # Somebody signs in with it. The others are the system's and those of services, and one that an image
            # brings along ("ubuntu"): nobody gave that a password or a folder, and its number is lower than the others.
            account["person"] = name in recorded or name != "root" and (
                password != "none" or GROUP in within or uid == 0
                or 1000 <= uid != NOBODY and login and (account["folder"] not in ("none", "outside") or uid >= lowest)
            )
            found.append(account)
        for name, user in recorded.items():
            if name not in lines:
                try:
                    stands = entry(disk, [name])
                except OSError:
                    stands = None
                number = (user.get("missing") or user).get("uid")
                used = [other for other, home in homes.items() if (home + "/").startswith("/home/" + name + "/")]
                found.append(dict(
                    name=name, uid=number, there=False, usable=True, person=True, twins=numbers.get(number, []), guests=used,
                    folder="none" if stands is None else "left" if stat.S_ISDIR(stands.st_mode) and not used else "blocked",
                    own_group=named_group(name, groups),
                ))
    return found


# ---------- the account of a request ----------


def look(spec, name):
    """An account as it is in the container at this moment, and all the others."""
    try:
        accounts = read(spec)
    except (OSError, ValueError) as error:
        raise ValueError("컨테이너의 계정 파일을 읽지 못했습니다. 잠시 뒤에 다시 시도하세요.") from error
    found = next((a for a in accounts if a["name"] == name and a["usable"]), None)
    if found is None:
        raise ValueError("컨테이너에서 이 계정을 찾지 못했습니다. 화면을 새로 열어 확인하세요.")
    return dict(found, others=[a for a in accounts if a is not found])


def chosen(req, running=True):
    """(policy, laboratory, container, account) of a request. The account need not be on the list of the dashboard."""
    spec = hotops.cfg()["labs"].get(req.get("lab")) or {}
    if not own_files(spec) or not spec.get("users"):
        raise ValueError("공용 컨테이너를 쓰는 연구실에서만 할 수 있습니다.")
    # The container is found through an account that is on the list.
    cfg, spec, _, obj = hotops.authorize(dict(req, user=spec["users"][0]["name"]))
    if running:
        validate_shared(spec, obj)
    return cfg, spec, obj, look(spec, req.get("user"))


def free_number(cfg, spec):
    """A number that nobody has: no account and no group of the container, no account on any list, not even one that is
    gone, and no folder that is left of one. Whoever got such a number would get those files with it."""
    root = pathlib.Path(spec["storage"]).resolve()
    with inside(root, ".admin", "shared", "etc") as etc:
        used = {row[2] for key in ("passwd", "group") for row in shared_etc.rows(key, etc) if len(row) > 2}
    with inside(root) as disk:
        found = [entry(disk, [name]) for name in os.listdir(disk)]
        used |= {str(stands.st_uid) for stands in found if stands}
    for lab in cfg["labs"].values():
        for user in lab["users"]:
            used |= {str(user.get("uid")), str((user.get("missing") or {}).get("uid"))}
    return next(number for number in range(12000, 60001) if str(number) not in used)


def idle(obj, account):
    """Refuses while something runs under the number of the account. No program of the server is touched."""
    rows = hotops.run("docker", "top", obj["Id"], "-eo", "uid,pid,comm").splitlines()[1:]
    if not any(row.split()[0] == str(account["uid"]) for row in rows if row.split()):
        return
    if account.get("twins"):
        raise ValueError("번호가 같은 계정(%s)의 작업과 구별할 수 없는 프로그램이 실행 중입니다. 먼저 새 번호를 주세요." % ", ".join(account["twins"][:3]))
    raise ValueError("이 계정의 접속 또는 실행 프로세스가 있습니다. 로그아웃·작업 종료 후 다시 시도하세요.")


def settled(spec):
    """Whether nobody is writing the account file at this moment. An editor may just have emptied it."""
    with inside(pathlib.Path(spec["storage"]).resolve(), ".admin", "shared", "etc") as etc:
        return abs(time.time() - os.stat("passwd", dir_fd=etc).st_mtime) > 2


def image_accounts(obj):
    """The names of the accounts that the image of a container brings along. Nothing of the image is run."""
    made = hotops.run("docker", "create", "--network=none", obj["Image"], "true")
    try:
        packed = subprocess.run(["docker", "cp", made + ":/etc/passwd", "-"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=60).stdout
    finally:
        hotops.run("docker", "rm", "-v", made)
    with tarfile.open(fileobj=io.BytesIO(packed)) as archive:
        text = archive.extractfile("passwd").read().decode("utf-8", "surrogateescape")
    return {line.split(":")[0] for line in text.split("\n")}


def system(obj, account):
    """Whether the container needs the account to work: root, nobody, and what else its image has below the numbers of people."""
    return account["name"] == "root" or account["uid"] == NOBODY or 0 < account["uid"] < 1000 and account["name"] in image_accounts(obj)


# ---------- the start of the container ----------


def free_text(text):
    """The start file of a container without the lines that end it when the account it was made with is gone."""
    return ASKS.sub("", text) if "AllowGroups " + GROUP in text else text


def bound_to_one(spec):
    """Whether the container does not start again without the account it was made with."""
    try:
        with inside(pathlib.Path(spec["storage"]).resolve(), ".admin", "shared") as folder:
            text = shared_etc.content(START, folder)
    except FileNotFoundError:
        return False
    return free_text(text) != text


def free_start(spec):
    """Let the container start without the account it was made with: that one can go like every other.

    The file is the dashboard's own and is read when the container starts. A new one takes its place, so nothing changes
    for a container that runs.
    """
    if not bound_to_one(spec):
        return
    with inside(pathlib.Path(spec["storage"]).resolve(), ".admin", "shared") as folder:
        text, draft = free_text(shared_etc.content(START, folder)), START + ".next"
        with contextlib.suppress(FileNotFoundError):
            os.unlink(draft, dir_fd=folder)
        with open(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o755, dir_fd=folder), "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fchmod(stream.fileno(), 0o755)
            os.fsync(stream.fileno())
        os.replace(draft, START, src_dir_fd=folder, dst_dir_fd=folder)


# ---------- the list of the dashboard ----------


def noted(user):
    """Whether somebody wrote down more about this account than its name."""
    return any(value for key, value in (user.get("profile") or {}).items() if key not in ("schema_version", "display_name"))


def adjust(spec, accounts, works=sudo_works):
    """Make the records of a laboratory say what its container says. Returns what there is to tell, as (account, what)."""
    users, told, now = spec["users"], [], time.strftime("%Y-%m-%d %H:%M")
    if not users:
        return told
    first, there = users[0], {a["name"]: a for a in accounts if a["there"]}
    left = {a["name"] for a in accounts if not a["there"] and a["folder"] != "none"}
    for user in list(users):
        name = user["name"]
        if name in there:
            if user.pop("missing", None):
                told.append((name, "account_found"))
            continue
        if "missing" not in user:
            user["missing"] = dict(since=now, uid=user.get("uid"))
            told.append((name, "account_gone"))
        # It came from the container and is gone from there with its files: nothing is left to look after. The last
        # record stays, because the container is found through it.
        if "found" in user and name not in left and not noted(user) and len(users) > 1:
            users.remove(user)
    known, room = {user["name"] for user in users}, MOST - sum("found" in user for user in users)
    new = [a for a in there.values() if a["person"] and a["usable"] and a["name"] not in known]
    for a in new[: max(0, room)]:
        users.append(dict(
            name=a["name"], uid=None, container=hotops.name(spec, first), port=first["port"], root_access=False,
            profile=account_profile.clean(dict(display_name=a["full_name"])), credential_dir=".admin/shared/etc", found=now,
        ))
        told.append((a["name"], "account_found"))
    # The use of processors and memory is counted by number. Where two accounts have the same one it can go to one of
    # them only: to the one that had it before, or else to the first. The number of root is nobody's.
    whose = {}
    for before in (True, False):
        for user in users:
            a = there.get(user["name"])
            if a and a["uid"] and (not before or user.get("uid") == a["uid"]):
                whose.setdefault(a["uid"], user["name"])
    can = None
    for user in users:
        a = there.get(user["name"])
        user["uid"] = a["uid"] if a and whose.get(a["uid"]) == user["name"] else None
        if a and a["admin"] not in (None, user.get("root_access")):
            can = works(spec) if can is None else can
            if can:
                if "root_access" in user:
                    told.append((user["name"], "account_admin" if a["admin"] else "account_plain"))
                user["root_access"] = a["admin"]
    return told


def compared(only=None):
    """The policy as the containers want it, what there is to tell about it, whether it is any different, and the
    laboratories whose container would not start again."""
    config, told, different, stuck = hotops.cfg(), [], False, []
    for lab, spec in config["labs"].items():
        if only not in (None, lab) or not own_files(spec):
            continue
        before = copy.deepcopy(spec["users"])
        try:
            accounts = read(spec)
            if settled(spec):
                told += [(name, what, lab) for name, what in adjust(spec, accounts)]
            if any("missing" in user for user in spec["users"]) and bound_to_one(spec):
                stuck.append(spec)
            FAILED.pop(lab, None)
        except (OSError, ValueError, LookupError, TypeError) as error:
            spec["users"] = before
            if FAILED.get(lab) != str(error):
                logging.warning("The accounts in the container of %s could not be read: %s", lab, error)
            FAILED[lab] = str(error)
        different = different or spec["users"] != before
    return config, told, different, stuck


def current(spec):
    """A laboratory with the accounts that its container has this moment. The list itself follows with the next look."""
    spec = copy.deepcopy(spec)
    if own_files(spec):
        adjust(spec, read(spec))
    return spec


def follow(only=None, held=False):
    """Bring the list of the dashboard in line with the accounts that are really there. True when it changed.

    While somebody makes another change nothing is done: the files and the list may be apart just then. The next look
    comes within a minute or with the next opening of the page. A change that begins with a look has the lock already,
    which `held` says.
    """
    if not any(compared(only)[2:]):
        return False
    with contextlib.nullcontext(True) if held else hotops.management() as free:
        if not free:
            return False
        config, told, different, stuck = compared(only)
        if different:
            hotops.save(hotops.ETC / "policy.json", config)
        for spec in stuck:
            free_start(spec)
    if told:
        __import__("telemetry").note(told)
    return different


def view(req):
    """The accounts of one laboratory for its page, with those of the system."""
    spec = hotops.cfg()["labs"].get(req.get("lab"))
    if spec is None:
        raise ValueError("등록된 연구실을 선택하세요.")
    if not own_files(spec):
        return dict(accounts=[], sudo=False)
    accounts, records = read(spec), {user["name"]: user for user in spec["users"]}
    for a in accounts:
        for inner in ("grounds", "groups", "own_group", "holder", "holder_group", "gid"):
            a.pop(inner, None)
        record = records.get(a["name"], {})
        # Of accounts with the same number one has it on the list, and what runs under that number is counted there.
        a.update(counted=record.get("uid") is not None, found=record.get("found", ""), missing=(record.get("missing") or {}).get("since", ""))
        a.update({key: [printable(name) for name in a[key][:20]] for key in ("twins", "guests")})
        a.update({key: printable(a[key]) for key in ("name", "home", "shell", "owner") if key in a})
    return dict(accounts=accounts, sudo=sudo_works(spec))
