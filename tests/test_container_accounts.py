"""The accounts that are really in a shared container, and how the list of the dashboard follows them."""

import datetime
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app"))
import broker, container_accounts, hotops, i18n, session_worker, shared_accounts, telemetry

GROUP = container_accounts.GROUP
ENTRY = container_accounts.entry
# What an image brings along, and two people who got their accounts from the dashboard.
PASSWD = """\
root:x:0:0:root:/root:/bin/bash
daemon:x:1:1:daemon:/usr/sbin:/usr/sbin/nologin
sync:x:4:65534:sync:/bin:/bin/sync
nobody:x:65534:65534:nobody:/nonexistent:/usr/sbin/nologin
sshd:x:105:65534::/run/sshd:/usr/sbin/nologin
ubuntu:x:1000:1000:Ubuntu:/home/ubuntu:/bin/bash
alice:x:12001:12001::/home/alice:/bin/bash
bob:x:12002:12002::/home/bob:/bin/bash
"""
SHADOW = """\
root:*:20000:0:99999:7:::
daemon:*:20000:0:99999:7:::
sync:*:20000:0:99999:7:::
nobody:*:20000:0:99999:7:::
sshd:!:20000::::::
ubuntu:!:20000:0:99999:7:::
alice:$6$alice:20000:0:99999:7:::
bob:$6$bob:20000:0:99999:7:::
"""
GROUPS = """\
root:x:0:
daemon:x:1:
sudo:x:27:
nogroup:x:65534:
ubuntu:x:1000:
alice:x:12001:
bob:x:12002:
orvia-research:x:60001:alice,bob
"""
SUDOERS = """\
Defaults\tenv_reset
# User privilege specification
root\tALL=(ALL:ALL) ALL
%admin ALL=(ALL) ALL
%sudo\tALL=(ALL:ALL) ALL
@includedir /etc/sudoers.d
"""
START = """\
#!/usr/bin/env bash
set -Eeuo pipefail
[[ "$RESEARCH_USER" =~ ^[a-zA-Z][a-zA-Z0-9_-]{1,30}$ ]] || exit 64
mkdir -p /run/sshd
printf '%s\\n' 'UsePAM no' 'AllowGroups orvia-research' > /run/sshd/config
id "$RESEARCH_USER" >/dev/null
exec "$@"
"""


class Laboratory(unittest.TestCase):
    """The disk of a laboratory with the account files of its container, and commands that change these files.

    Nothing of it needs the rights of root: whose a folder is stands in a file in it.
    """

    def setUp(self):
        place = tempfile.TemporaryDirectory()
        self.addCleanup(place.cleanup)
        self.root = pathlib.Path(place.name).resolve()
        self.disk, self.etc = self.root / "disk", self.root / "disk/.admin/shared/etc"
        (self.etc / "sudoers.d").mkdir(parents=True)
        for folder in ("policy", "state/jobs", "tools", "system"):
            (self.root / folder).mkdir(parents=True)
        (self.root / "tools/chown").write_text('#!/bin/sh\nprintf %s "$2" > "$3/.owner"\n')
        (self.root / "tools/chown").chmod(0o755)
        for name, text in dict(passwd=PASSWD, shadow=SHADOW, group=GROUPS, gshadow="", sudoers=SUDOERS).items():
            (self.etc / name).write_text(text)
        (self.etc.parent / "entrypoint.sh").write_text(START)
        for name, uid in (("alice", 12001), ("bob", 12002)):
            self.folder("/home/" + name, uid)
        self.quiet()
        users = [dict(name=n, uid=u, container="box", port=2208, profile={}, credential_dir=".admin/shared/etc") for n, u in (("alice", 12001), ("bob", 12002))]
        spec = dict(title="Alpha", prefix="x-", storage=str(self.disk), index=0, account_layout="shared", account_backend="native_etc", users=users)
        self.keep(dict(labs=dict(alpha=spec), write_labs=["alpha"], write_gpus=["GPU-1"]))
        # As a container is for ordinary users: nothing in it can become root.
        self.config = dict(DeviceRequests=[dict(DeviceIDs=["GPU-1"], Count=0)], Privileged=False, NetworkMode="lab", ReadonlyRootfs=True, SecurityOpt=[])
        self.running, self.programs, self.disks, self.calls, self.told = True, [], [], [], []
        self.refuse = lambda command: False
        image = {row.split(":")[0] for row in PASSWD.splitlines()} - {"alice", "bob"}
        for whose, name, now in [
            (hotops, "ETC", self.root / "policy"), (hotops, "STATE", self.root / "state"), (hotops, "MANAGEMENT", self.root / "management.lock"),
            (hotops, "run", self.command), (container_accounts, "entry", self.entry), (container_accounts, "FAILED", {}),
            (container_accounts, "image_accounts", lambda obj: image), (telemetry, "note", self.told.extend),
            (shared_accounts.os.path, "ismount", lambda path: True),
        ]:
            stub = patch.object(whose, name, now)
            stub.start()
            self.addCleanup(stub.stop)

    # ----- what stands on the disk -----

    def keep(self, config):
        (self.root / "policy/policy.json").write_text(json.dumps(config))

    @property
    def spec(self):
        return hotops.cfg()["labs"]["alpha"]

    def record(self, name):
        return next((user for user in self.spec["users"] if user["name"] == name), None)

    def found(self, name=None):
        accounts = {a["name"]: a for a in container_accounts.read(self.spec)}
        return accounts[name] if name else accounts

    def place(self, path):
        """Where the test has what the container has at this path."""
        for start, there in (("/home", self.disk), ("/etc", self.etc), ("", self.root / "system")):
            if path == start or path.startswith(start + "/"):
                return pathlib.Path(str(there) + path[len(start):])

    def owner(self, place):
        mark = place / ".owner"
        return tuple(map(int, mark.read_text().split(":"))) if not place.is_symlink() and mark.is_file() else (0, 0)

    def folder(self, path, uid, gid=None):
        self.place(path).mkdir(parents=True, exist_ok=True)
        (self.place(path) / ".owner").write_text("%d:%d" % (uid, uid if gid is None else gid))

    def entry(self, disk, way):
        """As the real one, with the owner that a folder has in this test."""
        found = ENTRY(disk, way)
        return found and os.stat_result((*found[:4], *self.owner(self.disk.joinpath(*way)), *found[6:]))

    def quiet(self):
        """Nobody has written the account file in the last seconds."""
        os.utime(self.etc / "passwd", (time.time() - 60,) * 2)

    def table(self, file):
        return [row.split(":") for row in (self.etc / file).read_text().split("\n") if row]

    def write(self, file, rows):
        (self.etc / file).write_text("".join(":".join(row) + "\n" for row in rows))

    def line(self, file, name):
        return next((row for row in self.table(file) if row[0] == name), None)

    def edit(self, file, name, place, value):
        rows = self.table(file)
        next(row for row in rows if row[0] == name)[place] = value
        self.write(file, rows)

    def add(self, name, uid, gid=None, home=None, shell="/bin/bash", secret="$6$word", groups=(), expires="", comment="", folder=True):
        """An account that somebody made with the commands of the container."""
        gid, home = uid if gid is None else gid, home or "/home/" + name
        self.write("passwd", self.table("passwd") + [[name, "x", str(uid), str(gid), comment, home, shell]])
        self.write("shadow", self.table("shadow") + [[name, secret, "20000", "0", "99999", "7", "", expires, ""]])
        rows = self.table("group")
        if not any(row[2] == str(gid) for row in rows):
            rows.append([name, "x", str(gid), ""])
        for row in rows:
            if row[0] in groups:
                row[3] = ",".join(filter(None, [row[3], name]))
        self.write("group", rows)
        if folder and home.startswith("/home/") and not self.place(home).exists():
            self.folder(home, uid, gid)
        self.quiet()

    def remove(self, name, folder=False):
        """As userdel does it, with its folder or without."""
        self.do_userdel(name)
        if folder:
            shutil.rmtree(self.disk / name)
        self.quiet()

    def state(self):
        """Everything that a change can touch: the account files, the folders with their owners, the start file, the list."""
        found = {}
        for path in sorted([*self.disk.rglob("*"), *(self.root / "system").rglob("*")]):
            found[str(path.relative_to(self.root))] = os.readlink(path) if path.is_symlink() else path.read_text() if path.is_file() else "folder"
        return dict(found, policy=hotops.cfg())

    # ----- the container -----

    def container(self):
        mounts = [dict(Destination="/home", Source=str(self.disk), RW=True), dict(Destination="/etc", Source=str(self.etc), RW=True)]
        return dict(Id="c1", Name="/box", Image="sha256:image", State=dict(Running=self.running), HostConfig=self.config, Mounts=mounts)

    def command(self, *args, timeout=120, input=None):
        """In the place of hotops.run. A command in the container is run on the files of this test."""
        if args[0] != "docker":
            return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, text=True, input=input).stdout.strip()
        if args[1] == "inspect":
            return json.dumps([self.container()])
        if args[1] == "top":
            return "\n".join(["UID PID COMMAND"] + ["%s %d %s" % (uid, 100 + i, program) for i, (uid, program) in enumerate(self.programs)])
        self.assertEqual(args[1], "exec", args)
        words, setting = list(args[2:]), None
        while words[0].startswith("-"):
            if words.pop(0) in ("-e", "--user"):
                setting = words.pop(0)
        self.assertEqual(words.pop(0), "c1")
        self.calls.append(tuple(words))
        if self.refuse(words):
            self.stop(*words)
        name, *rest = words
        if name in ("rm", "cp", "mv", "sed", "mkdir", "cat", "du"):
            return self.on_disk(name, *rest)
        return getattr(self, "do_" + name)(*rest, **{key: value for key, value in (("setting", setting), ("input", input)) if value}) or ""

    def stop(self, *command):
        raise subprocess.CalledProcessError(1, command, stderr="stopped by the test")

    def on_disk(self, *words, **more):
        """A command that is run as it is, with the paths of this test. Only chown is another one: these numbers are not ours."""
        words = [str(self.place(word)) if word.startswith("/") else word for word in words]
        settings = dict(os.environ, PATH=str(self.root / "tools") + ":" + os.environ["PATH"])
        return subprocess.run(words, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, text=True, env=settings).stdout.strip()

    def do_sh(self, *words):
        self.on_disk("sh", *words)

    def do_chown(self, option, whose, now, _, path):
        mark, (uid, gid) = self.place(path) / ".owner", self.owner(self.place(path))
        if whose[len("--from=") :] in (str(uid), "%d:%d" % (uid, gid)):
            number, _, group = now.partition(":")
            mark.write_text("%s:%s" % (number or uid, group or gid))

    def do_stat(self, option, form, _, path):
        if not os.path.lexists(self.place(path)):
            self.stop("stat", path)
        return "%d %x %s" % (self.owner(self.place(path))[0], os.lstat(self.place(path)).st_mode, path if path in self.disks else "/")

    def do_vipw(self, setting):
        """The editor is a line for the shell, which gets the path of the file behind it."""
        subprocess.run(["sh", "-c", "sleep() { :; }; " + setting.partition("=")[2] + " " + shlex.quote(str(self.etc / "passwd"))], check=True)

    def do_useradd(self, *options):
        *options, name = options
        said = dict(zip(options, options[1:]))
        if self.line("passwd", name) or "-o" not in options and any(row[2] == said["-u"] for row in self.table("passwd")):
            self.stop("useradd", name)
        if "-U" in options:
            self.do_groupadd("-g", said["-u"], name)
        gid = said["-u"] if "-U" in options else next(row[2] for row in self.table("group") if said["-g"] in (row[0], row[2]))
        self.write("passwd", self.table("passwd") + [[name, "x", said["-u"], gid, said.get("-c", ""), said.get("-d", "/home/" + name), said["-s"]]])
        self.write("shadow", self.table("shadow") + [[name, "!", "20000", "0", "99999", "7", "", "", ""]])
        for group in filter(None, said.get("-G", "").split(",")):
            self.do_usermod("-aG", group, name)

    def do_userdel(self, name):
        account = self.line("passwd", name) or self.stop("userdel", name)
        for file in ("passwd", "shadow"):
            self.write(file, [row for row in self.table(file) if row[0] != name])
        rows = [row[:3] + [",".join(member for member in row[3].split(",") if member != name)] for row in self.table("group")]
        # Its own group goes with it, unless that is the main group of somebody else.
        free = not any(row[3] == account[3] for row in self.table("passwd"))
        self.write("group", [row for row in rows if not (free and row[0] == name)])

    def do_usermod(self, option, *values):
        name = values[-1]
        secret = (self.line("shadow", name) or self.stop("usermod", name))[1]
        if option == "-aG":
            for group in values[0].split(","):
                members = (self.line("group", group) or self.stop("usermod", *values))[3]
                self.edit("group", group, 3, ",".join(dict.fromkeys(filter(None, members.split(",") + [name]))))
        elif option == "-s":
            self.edit("passwd", name, 6, values[0])
        elif option == "-e":
            self.edit("shadow", name, 7, str((datetime.date.fromisoformat(values[0]) - datetime.date(1970, 1, 1)).days) if values[0] else "")
        elif option == "-U":
            self.edit("shadow", name, 1, secret[1:] if len(secret) > 1 else self.stop("usermod", "-U"))
        elif option == "-L":
            self.edit("shadow", name, 1, "!" + secret)

    def do_gpasswd(self, option, name, group):
        members = self.line("group", group)[3].split(",")
        if name not in members:
            self.stop("gpasswd", name, group)
        self.edit("group", group, 3, ",".join(member for member in members if member != name))

    def do_groupadd(self, option, number, name):
        if any(row[0] == name or row[2] == number for row in self.table("group")):
            self.stop("groupadd", name)
        self.write("group", self.table("group") + [[name, "x", number, ""]])

    def do_groupdel(self, name):
        gid = self.line("group", name)[2]
        if any(row[3] == gid for row in self.table("passwd")):
            self.stop("groupdel", name)
        self.write("group", [row for row in self.table("group") if row[0] != name])

    def do_chpasswd(self, option, input):
        name, _, secret = input.strip().partition(":")
        self.edit("shadow", name, 1, secret)

    def do_visudo(self, option, path):
        """Whether sudo understands the file is not asked here."""

    def do_id(self, option, name):
        return self.line("passwd", name)[2]


class Reading(Laboratory):
    def test_every_kind_of_account_is_told_as_it_is(self):
        long_ago, tomorrow = "19000", str((datetime.date.today() - datetime.date(1970, 1, 1)).days + 1)
        self.add("carol", 12003, groups=[GROUP], comment="Carol C,Room 1,,", expires=tomorrow)
        self.add("dave", 1001)
        self.add("erin", 12005, secret="!$6$word", groups=[GROUP])
        self.add("frank", 12006, secret="!", groups=[GROUP], folder=False)
        self.add("grace", 12007, groups=[GROUP], expires=long_ago)
        self.add("heidi", 12008, groups=[GROUP], shell="/usr/sbin/nologin")
        self.add("ivan", 12009, home="/srv/ivan", groups=[GROUP])
        self.add("judy", 12010, home="/home/team/judy")
        self.add("twin", 12002, home="/home/bob")
        self.add("toor", 0, home="/root", groups=[GROUP])
        self.add("svc", 300, home="/srv/svc")
        self.add("lab.guest", 12011)
        self.add("홍길동", 12012)
        self.add("a b", 12013)
        found = self.found()
        said = {name: (a["folder"], a["password"], a["ssh"], a["admin"], a["person"]) for name, a in found.items()}
        self.assertEqual(said, {
            "root": ("outside", "none", False, True, False), "daemon": ("outside", "none", False, False, False), "sync": ("outside", "none", False, False, False),
            "nobody": ("outside", "none", False, False, False), "sshd": ("outside", "none", False, False, False), "ubuntu": ("none", "none", False, False, False),
            "alice": ("own", "set", True, False, True), "bob": ("own", "set", True, False, True),
            "carol": ("own", "set", True, False, True), "dave": ("own", "set", False, False, True), "erin": ("own", "locked", False, False, True),
            "frank": ("none", "none", True, False, True), "grace": ("own", "set", False, False, True), "heidi": ("own", "set", False, False, True),
            "ivan": ("outside", "set", True, False, True), "judy": ("aside", "set", False, False, True), "twin": ("shared", "set", False, False, True),
            "toor": ("outside", "set", False, True, True), "svc": ("outside", "set", False, False, True), "lab.guest": ("own", "set", False, False, True),
            "홍길동": ("own", "set", False, False, True), "a b": ("own", "set", False, False, True),
        })
        self.assertEqual({name for name, a in found.items() if not a["usable"]}, {"a b"})
        self.assertEqual((found["carol"]["full_name"], found["carol"]["expired"], found["grace"]["expired"]), ("Carol C", False, True))
        self.assertEqual((found["twin"]["twins"], found["bob"]["twins"], found["toor"]["twins"]), (["bob"], ["twin"], ["root"]))
        self.assertEqual((found["twin"]["owner"], found["bob"]["guests"]), ("bob", ["twin"]))

    def test_a_folder_of_somebody_else_is_not_the_accounts_own(self):
        self.add("carol", 12003, folder=False)
        for owner, kind in [((12003, 12003), "own"), ((12009, 12009), "left"), ((0, 0), "left")]:
            with self.subTest(owner=owner):
                self.folder("/home/carol", *owner)
                self.assertEqual(self.found()["carol"]["folder"], kind)
        # A group that somebody else has as well keeps its files.
        self.folder("/home/carol", 12009, 60001)
        self.assertEqual([self.found()["carol"][key] for key in ("holder", "holder_group")], [12009, None])
        self.folder("/home/carol", 12002, 12002)
        self.assertEqual([self.found()["carol"][key] for key in ("holder", "holder_group", "owner")], [12002, 12002, "bob"])

    def test_a_link_leads_nowhere(self):
        """Whoever is root in the container can put links on the disk. Here they would lead to files of the server."""
        secret = self.root / "secret"
        secret.mkdir()
        for name, home in (("carol", "/home/carol"), ("dave", "/home/way/dave")):
            self.add(name, 12003 + len(name), home=home, folder=False)
        (self.disk / "carol").symlink_to(secret)
        (self.disk / "way").symlink_to(self.root)
        self.assertEqual([self.found()[name]["folder"] for name in ("carol", "dave")], ["blocked", "blocked"])
        for path in (self.etc / "passwd", self.etc / "shadow", self.etc / "group", self.etc, self.etc.parent):
            with self.subTest(path=path.name):
                kept = path.with_name("kept")
                path.rename(kept)
                path.symlink_to(kept)
                with self.assertRaises(OSError):
                    self.found()
                path.unlink()
                kept.rename(path)
        # The rules of sudo are not known then. They are not what the list of accounts depends on.
        for path in (self.etc / "sudoers", self.etc / "sudoers.d"):
            with self.subTest(path=path.name):
                kept = path.with_name("kept")
                path.rename(kept)
                path.symlink_to(kept)
                self.assertEqual([self.found()[name]["admin"] for name in ("root", "alice")], [True, None])
                path.unlink()
                kept.rename(path)

    def test_a_file_that_is_not_what_it_should_be_is_no_list_of_accounts(self):
        """Otherwise everybody would count as gone."""
        good = (self.etc / "passwd").read_text()
        many = "".join("u%d:x:%d:100::/home/u%d:/bin/sh\n" % (n, 13000 + n, n) for n in range(1001))
        for text in ("", "root", good.replace("root:x:0:", "root:x:7:"), good + many, "x" * 1024**2 + good):
            with self.subTest(text=text[:20], length=len(text)):
                (self.etc / "passwd").write_text(text)
                with self.assertRaises((ValueError, OSError)):
                    self.found()
        # Single lines that make no sense are passed over, and of two with one name Linux takes the first.
        (self.etc / "passwd").write_text(good + "\n:::\nhalf:x:12\nword:x:one:1::/:\nbob:x:1:1::/:/bin/sh\n\x1b[2J:x:12020:1::/home/\x07:/bin/sh\n")
        found = self.found()
        self.assertNotIn("half", found)
        self.assertEqual(found["bob"]["uid"], 12002)
        shown = container_accounts.view(dict(lab="alpha"))["accounts"][-1]
        self.assertEqual((shown["name"], shown["home"], shown["usable"]), ("?[2J", "/home/?", False))

    def test_the_answer_for_the_page_holds_no_password_and_stays_small(self):
        for number in range(900):
            self.add("user%d" % number, 13000 + number, folder=False)
        answer = json.dumps(container_accounts.view(dict(lab="alpha")), ensure_ascii=False)
        self.assertNotIn("$6$", answer)
        self.assertLess(len(answer.encode()), 1024**2)

    def test_other_laboratories_have_nothing_to_tell(self):
        config = hotops.cfg()
        for change in (dict(account_backend="bind_files"), dict(account_layout="separate")):
            with self.subTest(**change):
                self.keep(dict(config, labs=dict(alpha=dict(config["labs"]["alpha"], **change))))
                self.assertEqual(container_accounts.view(dict(lab="alpha")), dict(accounts=[], sudo=False))
                with self.assertRaisesRegex(ValueError, "공용 컨테이너를 쓰는 연구실"):
                    container_accounts.chosen(dict(lab="alpha", confirm="alpha", user="alice"))
        with self.assertRaises(ValueError):
            container_accounts.view(dict(lab="other"))


class Sudo(Laboratory):
    def admins(self, *lines, **more):
        (self.etc / "sudoers.d/lab").write_text("\n".join(lines) + "\n")
        return {a["name"]: [why["kind"] for why in a["grounds"]] for a in container_accounts.read(self.spec) if a["admin"] is not False and a["name"] != "root"}

    def test_who_may_become_root_and_why(self):
        self.add("carol", 12003, groups=["sudo"])
        for lines, found in [
            ([], dict(carol=["group"])),
            (["alice ALL=(ALL) NOPASSWD:ALL"], dict(carol=["group"], alice=["line"])),
            (["alice ALL = (ALL:ALL) \\", "  ALL"], dict(carol=["group"], alice=["line"])),
            (["#12001 ALL=(ALL) ALL"], dict(carol=["group"], alice=["other"])),
            (["alice, bob ALL=(ALL) ALL"], dict(carol=["group"], alice=["other"], bob=["other"])),
            (["alice, %nogroup ALL=(ALL) ALL"], dict(carol=["group"], alice=["other"], nobody=["group"], sshd=["group"], sync=["group"])),
            (["User_Alias STAFF = alice, bob", "STAFF ALL=(root) ALL"], dict(carol=["group"], alice=["other"], bob=["other"])),
            (["ALL, !bob, !carol ALL=(ALL) ALL"], None),
            (["%orvia-research ALL=(ALL) ALL"], dict(carol=["group"], alice=["other"], bob=["other"])),
            (["%#60001 ALL=(ALL) ALL"], dict(carol=["group"], alice=["other"], bob=["other"])),
            # These allow single commands, or not as root.
            (["alice ALL=(ALL) /usr/bin/apt", "bob ALL=(alice) ALL"], dict(carol=["group"])),
            (["# alice ALL=(ALL) ALL", "Defaults:alice !authenticate"], dict(carol=["group"])),
        ]:
            with self.subTest(lines=lines):
                if found is None:
                    everybody = self.admins(*lines)
                    self.assertIn("alice", everybody)
                    self.assertNotIn("bob", everybody)
                    self.assertEqual(everybody["carol"], ["group"])
                else:
                    self.assertEqual(self.admins(*lines), found)

    def test_a_rule_that_is_not_understood_leaves_it_open(self):
        for line in ('"odd name" ALL=(ALL) ALL', "a\\ b ALL=(ALL) ALL", "@include /srv/more", "nonsense"):
            with self.subTest(line=line):
                self.admins(line)
                found = {a["name"]: a["admin"] for a in container_accounts.read(self.spec)}
                self.assertEqual((found["root"], found["alice"]), (True, None))
        # sudo itself passes over these files.
        self.admins()
        for name in ("lab.off", "lab~"):
            (self.etc / "sudoers.d" / name).write_text("alice ALL=(ALL) ALL\n")
        self.assertIs({a["name"]: a["admin"] for a in container_accounts.read(self.spec)}["alice"], False)
        (self.etc / "sudoers").unlink()
        self.assertIs({a["name"]: a["admin"] for a in container_accounts.read(self.spec)}["alice"], False)

    def test_sudo_needs_a_container_in_which_a_program_can_become_root(self):
        for config, works in [
            (dict(ReadonlyRootfs=False, SecurityOpt=[]), True), (dict(ReadonlyRootfs=False, SecurityOpt=None), True), (dict(ReadonlyRootfs=True, SecurityOpt=[]), False),
            (dict(ReadonlyRootfs=False, SecurityOpt=["no-new-privileges:true"]), False), (dict(ReadonlyRootfs=False, SecurityOpt=["no-new-privileges"]), False),
        ]:
            with self.subTest(**config):
                self.config.update(config)
                self.assertIs(container_accounts.sudo_works(self.spec), works)
        with patch.object(hotops, "obj", side_effect=subprocess.CalledProcessError(1, "docker")):
            self.assertIs(container_accounts.sudo_works(self.spec), False)


class Following(Laboratory):
    def follow(self):
        self.told.clear()
        return container_accounts.follow()

    def names(self):
        return [user["name"] for user in self.spec["users"]]

    def test_a_new_account_comes_onto_the_list_by_itself(self):
        self.assertFalse(self.follow())
        self.add("carol", 12003, groups=[GROUP], comment="Carol C,,,")
        self.assertTrue(self.follow())
        self.assertEqual(self.told, [("carol", "account_found", "alpha")])
        carol = self.record("carol")
        self.assertRegex(carol.pop("found"), r"^\d{4}-\d\d-\d\d \d\d:\d\d$")
        profile = carol.pop("profile")
        self.assertEqual(profile["display_name"], "Carol C")
        self.assertEqual(carol, dict(name="carol", uid=12003, container="box", port=2208, root_access=False, credential_dir=".admin/shared/etc"))
        # Nothing was run in the container, and the second look finds nothing new.
        self.assertEqual(self.calls, [])
        self.assertFalse(self.follow())
        self.assertEqual(self.told, [])

    def test_accounts_of_the_system_stay_off_the_list(self):
        self.add("postgres", 110, home="/var/lib/postgresql", secret="!", shell="/bin/bash")
        self.add("messagebus", 998, home="/nonexistent", secret="!", shell="/usr/sbin/nologin")
        self.add("helper", 1005, home="/srv/helper", secret="!", shell="/bin/bash")
        self.assertFalse(self.follow())
        self.assertEqual(self.names(), ["alice", "bob"])
        # One that signs in with a key only has no password, and may have any number.
        self.add("keys", 400, secret="*", groups=[GROUP])
        self.assertTrue(self.follow())
        self.assertEqual(self.names(), ["alice", "bob", "keys"])

    def test_an_account_that_is_gone_is_marked_and_comes_back(self):
        self.remove("bob")
        self.assertTrue(self.follow())
        self.assertEqual(self.told, [("bob", "account_gone", "alpha")])
        self.assertEqual((self.record("bob")["uid"], self.record("bob")["missing"]["uid"]), (None, 12002))
        self.assertFalse(self.follow())
        self.add("bob", 12044)
        self.assertTrue(self.follow())
        self.assertEqual(self.told, [("bob", "account_found", "alpha")])
        self.assertEqual((self.record("bob")["uid"], "missing" in self.record("bob")), (12044, False))
        # Whoever got the account from the dashboard is not taken from its list by anybody else, even without a folder.
        self.remove("bob", folder=True)
        self.follow()
        self.assertIn("missing", self.record("bob"))

    def test_what_came_from_the_container_leaves_the_list_with_its_files(self):
        for name in ("carol", "dave", "erin"):
            self.add(name, 12003 + len(self.names()))
            self.follow()
        config = hotops.cfg()
        next(u for u in config["labs"]["alpha"]["users"] if u["name"] == "erin")["profile"]["student_id"] = "20260001"
        self.keep(config)
        self.remove("carol", folder=True)
        self.remove("dave")
        self.remove("erin", folder=True)
        # A folder that is left, or what somebody wrote down, is still something to look after.
        self.assertTrue(self.follow())
        self.assertEqual(self.names(), ["alice", "bob", "dave", "erin"])
        self.assertEqual(sorted(self.told), [(name, "account_gone", "alpha") for name in ("carol", "dave", "erin")])

    def test_the_last_record_stays_because_the_container_is_found_through_it(self):
        self.add("carol", 12003)
        self.follow()
        config = hotops.cfg()
        config["labs"]["alpha"]["users"] = config["labs"]["alpha"]["users"][2:]
        self.keep(config)
        for name in ("alice", "bob", "carol"):
            self.remove(name, folder=True)
        self.assertTrue(self.follow())
        self.assertEqual([(u["name"], "missing" in u) for u in self.spec["users"]], [("carol", True)])

    def test_of_accounts_with_one_number_one_is_counted(self):
        self.add("twin", 12002, home="/home/bob")
        self.add("toor", 0, home="/root")
        self.follow()
        self.assertEqual([(u["name"], u["uid"]) for u in self.spec["users"]], [("alice", 12001), ("bob", 12002), ("twin", None), ("toor", None)])
        # It is the one that had it before, wherever that stands on the list.
        config = hotops.cfg()
        config["labs"]["alpha"]["users"].reverse()
        self.keep(config)
        self.assertFalse(self.follow())
        config["labs"]["alpha"]["users"].reverse()
        self.keep(config)
        # The number goes over when the one that had it is gone or got another.
        self.edit("passwd", "bob", 2, "12077")
        self.quiet()
        self.follow()
        self.assertEqual([(u["name"], u["uid"]) for u in self.spec["users"]][1:3], [("bob", 12077), ("twin", 12002)])

    def test_who_is_administrator_is_followed_where_sudo_works(self):
        self.edit("group", "sudo", 3, "alice")
        self.follow()
        self.assertNotIn("root_access", self.record("alice"))
        self.config.update(ReadonlyRootfs=False)
        self.assertTrue(self.follow())
        # What was so before anybody looked is no news.
        self.assertEqual((self.record("alice")["root_access"], self.record("bob")["root_access"], self.told), (True, False, []))
        self.edit("group", "sudo", 3, "bob")
        self.follow()
        self.assertEqual(self.told, [("alice", "account_plain", "alpha"), ("bob", "account_admin", "alpha")])
        # Rules that are not understood change nothing.
        (self.etc / "sudoers.d/lab").write_text("nonsense\n")
        self.edit("group", "sudo", 3, "")
        self.assertFalse(self.follow())

    def test_a_flood_of_accounts_does_not_get_onto_the_list(self):
        for number in range(150):
            self.add("user%d" % number, 13000 + number, folder=False)
        self.follow()
        self.assertEqual(len(self.names()), 2 + container_accounts.MOST)
        self.assertFalse(self.follow())
        # There is room again for as many as go.
        for number in range(10):
            self.remove("user%d" % number)
        self.follow()
        self.assertEqual(len(self.names()), 2 + container_accounts.MOST)

    def test_nothing_happens_while_the_files_are_written_or_another_change_runs(self):
        self.add("carol", 12003)
        before = hotops.cfg()
        os.utime(self.etc / "passwd")
        self.assertFalse(self.follow())
        self.quiet()
        with hotops.management() as free:
            self.assertTrue(free)
            self.assertTrue(hotops.management_busy())
            self.assertFalse(self.follow())
        self.assertEqual((hotops.cfg(), self.told), (before, []))
        self.assertFalse(hotops.management_busy())
        self.assertTrue(self.follow())

    def test_a_change_can_look_although_it_has_the_lock(self):
        self.add("carol", 12003)
        with hotops.management():
            self.assertTrue(container_accounts.follow("alpha", held=True))
            self.assertTrue(hotops.management_busy())
        self.assertEqual((self.names(), self.told), (["alice", "bob", "carol"], [("carol", "account_found", "alpha")]))

    def test_the_accounts_of_this_moment_without_a_change_of_the_list(self):
        self.add("carol", 12003)
        self.remove("bob")
        os.utime(self.etc / "passwd")
        before = hotops.cfg()
        spec = self.spec
        now = container_accounts.current(spec)
        self.assertEqual([(user["name"], user["uid"]) for user in now["users"]], [("alice", 12001), ("bob", None), ("carol", 12003)])
        self.assertEqual((hotops.cfg(), spec, self.told), (before, before["labs"]["alpha"], []))
        # Where the dashboard writes the account files itself its list is right.
        other = dict(spec, account_backend="bind_files", storage="/nowhere")
        self.assertEqual(container_accounts.current(other), other)

    def test_a_laboratory_that_cannot_be_read_does_not_hold_up_the_others(self):
        config = hotops.cfg()
        config["labs"] = dict(broken=dict(config["labs"]["alpha"], storage=str(self.root / "nowhere")), **config["labs"])
        self.keep(config)
        self.add("carol", 12003)
        with self.assertLogs(level="WARNING") as log:
            self.assertTrue(self.follow())
            self.follow()
        # The log says it once and not at every look.
        self.assertEqual(len(log.output), 1)
        self.assertIn("carol", self.names())
        self.assertEqual(hotops.cfg()["labs"]["broken"], config["labs"]["broken"])

    def test_a_list_that_cannot_be_brought_in_line_stays_as_it_is(self):
        """Not half of it: one account is gone, and the record of the new one cannot be made."""
        config = hotops.cfg()
        del config["labs"]["alpha"]["users"][0]["port"]
        self.keep(config)
        self.remove("bob")
        self.add("carol", 12003)
        with self.assertLogs(level="WARNING"):
            self.assertFalse(self.follow())
        self.assertEqual((hotops.cfg(), self.told), (config, []))

    def test_an_id_from_a_container_is_free_in_other_laboratories(self):
        config = hotops.cfg()
        config["labs"]["beta"] = dict(users=[dict(name="carol", uid=12003, found="2026-01-01 10:00"), dict(name="dave", uid=12004)])
        for name, lab, taken in [("carol", "alpha", False), ("carol", "beta", True), ("carol", None, False), ("dave", "alpha", True), ("alice", "beta", True), ("erin", "alpha", False)]:
            with self.subTest(name=name, lab=lab):
                self.assertIs(hotops.taken(config, name, lab), taken)

    def test_a_new_number_is_nobodys(self):
        self.write("group", self.table("group") + [["team", "x", "12000", ""]])
        self.folder("/home/old", 12003)
        config = hotops.cfg()
        config["labs"]["beta"] = dict(users=[dict(name="far", uid=12004), dict(name="gone", uid=None, missing=dict(uid=12005))])
        self.assertEqual(container_accounts.free_number(config, self.spec), 12006)


class StartFile(Laboratory):
    def text(self):
        return (self.etc.parent / "entrypoint.sh").read_text()

    def test_a_container_starts_without_the_account_it_was_made_with(self):
        container_accounts.follow()
        self.assertEqual(self.text(), START)
        self.remove("bob")
        container_accounts.follow()
        self.assertEqual(self.text(), "".join(line for line in START.splitlines(True) if "RESEARCH_USER" not in line))
        self.assertEqual((self.etc.parent / "entrypoint.sh").stat().st_mode & 0o777, 0o755)
        subprocess.run(["sh", "-n", str(self.etc.parent / "entrypoint.sh")], check=True)
        # A file that somebody else made is not touched.
        (self.etc.parent / "entrypoint.sh").write_text('id "$RESEARCH_USER" >/dev/null\n')
        container_accounts.free_start(self.spec)
        self.assertEqual(self.text(), 'id "$RESEARCH_USER" >/dev/null\n')

    def test_the_start_file_of_this_version_can_do_without_it_as_well(self):
        entry = (pathlib.Path(hotops.__file__).parent / "research-entrypoint.sh").read_text()
        # A container of one's own is not made without its account.
        self.assertEqual(container_accounts.free_text(entry), entry)
        shared = container_accounts.free_text(entry.replace("AllowUsers $RESEARCH_USER", "AllowGroups " + GROUP))
        self.assertNotIn("$RESEARCH_USER", shared)
        self.assertEqual(len(entry.splitlines()) - len(shared.splitlines()), 2)

    def test_a_link_in_its_place_is_left_alone(self):
        path = self.etc.parent / "entrypoint.sh"
        other = self.root / "other"
        path.rename(other)
        path.symlink_to(other)
        with self.assertRaises(OSError):
            container_accounts.free_start(self.spec)
        self.assertEqual(other.read_text(), START)
        path.unlink()
        self.assertFalse(container_accounts.bound_to_one(self.spec))


class Asking(Laboratory):
    """The page asks through the broker, which brings the list in line first."""

    def ask(self, **req):
        with patch.object(broker, "ETC", self.root / "policy"), patch.object(broker, "STATE", self.root / "state"):
            return json.loads(json.dumps(broker.process_request(dict(req))))

    def test_the_page_gets_the_accounts_and_the_list_follows(self):
        self.add("carol", 12003, groups=[GROUP])
        broker.CACHE["old"] = True
        answer = self.ask(action="container_accounts", lab="alpha")
        self.assertTrue(answer["ok"], answer)
        found = {a["name"]: a for a in answer["data"]["accounts"]}
        self.assertEqual((found["carol"]["counted"], bool(found["carol"]["found"]), found["alice"]["found"]), (True, True, ""))
        self.assertIsNotNone(self.record("carol"))
        self.assertEqual(broker.CACHE, {})
        # It is a look and no change: no line in the log of what was done, and no lock of the changes.
        self.assertFalse((self.root / "state/audit.jsonl").exists())
        self.assertIn("container_accounts", session_worker.READS)

    def test_the_page_is_answered_even_when_the_list_cannot_follow(self):
        with patch.object(container_accounts, "follow", side_effect=RuntimeError("test")), self.assertLogs(level="ERROR"):
            self.assertTrue(self.ask(action="container_accounts", lab="alpha")["ok"])
        (self.etc / "passwd").unlink()
        with self.assertLogs(level="WARNING"):
            answer = self.ask(action="container_accounts", lab="alpha")
        self.assertFalse(answer["ok"])

    def test_every_change_begins_with_a_look(self):
        """Somebody just removed the account the container was made with, and it is to start again."""
        def change(req):
            seen.append((req["action"], [user["name"] for user in self.spec["users"] if "missing" in user], container_accounts.bound_to_one(self.spec)))
            return dict(message="")

        config = hotops.cfg()
        self.remove("alice")
        for action, whose, name in (("lab_restart", hotops, "dispatch"), ("start", broker, "operate")):
            with self.subTest(action=action):
                seen = []
                self.keep(config)
                (self.etc.parent / "entrypoint.sh").write_text(START)
                broker.CACHE["old"] = True
                # As the session has it when a change comes.
                with hotops.management(), patch.object(whose, name, change):
                    self.assertTrue(self.ask(action=action, lab="alpha", confirm="alpha")["ok"])
                self.assertEqual((seen, broker.CACHE), ([(action, ["alice"], False)], {}))
                with patch.object(whose, name, change), patch.object(container_accounts, "follow", side_effect=RuntimeError("test")), self.assertLogs(level="ERROR"):
                    self.assertTrue(self.ask(action=action, lab="alpha", confirm="alpha")["ok"])
        # Work without a laboratory is no reason to look into all of them.
        with patch.object(hotops, "dispatch", return_value=dict(message="")), patch.object(container_accounts, "follow", return_value=False) as look:
            self.assertTrue(self.ask(action="register")["ok"])
        look.assert_called_once_with("", True)

    def test_the_words_of_a_refusal_are_in_both_languages(self):
        code = pathlib.Path(container_accounts.__file__).read_text(encoding="utf-8")
        said = [text for text in re.findall(r'ValueError\(\s*"([^"]*[가-힣][^"]*)"', code)]
        self.assertGreater(len(said), 4)
        for text in said:
            for piece in text.split("%s"):
                self.assertIn(piece, i18n.TRANSLATIONS["en"])


if __name__ == "__main__":
    unittest.main()
