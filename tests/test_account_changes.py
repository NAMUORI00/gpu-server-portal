"""What the dashboard does with an account of a shared container, whoever made it: each change, what is refused, and that
nothing stays half done."""

import json
import logging
import os
import pathlib
import re
import shutil
import sys
import tarfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app"))
import account_changes, container_accounts, hotops, i18n, native_accounts, recovery
from test_container_accounts import GROUP, START, Laboratory

ROOT_RULE = "%s ALL=(ALL) NOPASSWD:ALL"


class AtOnce:
    """In the place of a thread: work that takes long is done when it is started."""

    def __init__(self, target, args, daemon):
        self.start = lambda: target(*args)


class Changes(Laboratory):
    def setUp(self):
        super().setUp()
        self.config.update(ReadonlyRootfs=False)
        for whose, name, now in [(account_changes.threading, "Thread", AtOnce), (recovery, "install", lambda *a, **k: {})]:
            stub = patch.object(whose, name, now)
            stub.start()
            self.addCleanup(stub.stop)

    def ask(self, action, user, **more):
        """What the page would send, and what it is told: the end of the work where that takes long."""
        said = hotops.dispatch(dict(dict(action=action, lab="alpha", confirm="alpha", user=user), **more))["message"]
        self.assertFalse(hotops.JOB_LOCK.locked())
        for path in (self.root / "state/jobs").glob("*.json"):
            job = json.loads(path.read_text())
            path.unlink()
            self.assertEqual((job["lab"], job["account"], job["action"]), ("alpha", user, action))
            self.assertIn(job["state"], ("complete", "failed"))
            if job["state"] == "failed":
                raise ValueError(job["message"])
            said = job["message"]
        self.quiet()
        return said

    def home(self, user):
        return self.ask("account_home", user, expected=self.found(user)["folder"])

    def renumber(self, user):
        return self.ask("account_number", user, expected=self.found(user)["uid"])

    def delete(self, user):
        return self.ask("account_delete", user, confirm_user=user, ack_delete="yes")

    def refused(self, words, function, *args, **more):
        """It is refused with these words, and nothing is different afterwards."""
        before = self.state()
        with self.assertRaisesRegex(ValueError, words):
            function(*args, **more)
        self.assertEqual(self.state(), before)
        self.assertFalse(hotops.JOB_LOCK.locked())

    def way(self, *lines):
        (self.etc / "sudoers.d/lab").write_text("".join(line + "\n" for line in lines))


class Access(Changes):
    def test_ssh_is_turned_on_whatever_kept_the_account_out(self):
        for number, (name, more) in enumerate([
            ("plain", {}), ("shell", dict(shell="/usr/sbin/nologin")), ("expired", dict(expires="19000")), ("locked", dict(secret="!$6$word")),
            ("all", dict(shell="/bin/false", expires="19000", secret="!$6$word")), ("lab.guest", {}), ("홍길동", {}), ("service", dict(home="/srv/service")),
        ]):
            with self.subTest(name=name):
                self.add(name, 1100 + number, **more)
                self.assertFalse(self.found(name)["ssh"])
                self.assertEqual(self.ask("account_ssh_on", name), "SSH 접속을 켰습니다.")
                now = self.found(name)
                self.assertEqual((now["ssh"], now["shell"], now["password"]), (True, "/bin/bash", "set"))
                self.assertEqual(self.line("shadow", name)[1], "$6$word")
                # Off means out of the group. Everything else about the account stays.
                self.assertIn("이미 열려 있는 접속은 그대로", self.ask("account_ssh_off", name))
                self.assertEqual((self.found(name)["ssh"], self.line("shadow", name)[1]), (False, "$6$word"))
        # Those that are in it already are not touched, and the folders that the login settings name are there.
        self.assertEqual(self.line("group", GROUP)[3], "alice,bob")
        self.assertTrue(all((self.disk / "plain" / child).is_dir() for child in (".tmp", ".cache", ".conda")))

    def test_without_a_password_the_page_says_what_is_missing(self):
        self.add("carol", 12003, secret="!")
        self.assertIn("비밀번호가 없으니", self.ask("account_ssh_on", "carol"))
        self.assertIn("sudo가 비밀번호를 물으니", self.ask("account_admin_on", "carol"))
        self.assertEqual(self.found("carol")["password"], "none")

    def test_the_group_of_the_ssh_server_can_be_the_main_one_of_an_account(self):
        self.add("carol", 12003, gid=60001)
        self.assertTrue(self.found("carol")["ssh"])
        self.ask("account_ssh_off", "carol")
        group = self.line("group", "carol")
        self.assertEqual((self.line("passwd", "carol")[3], self.found("carol")["ssh"]), (group[2], False))
        self.assertNotIn(group[2], ("60001", "12001", "12002"))
        # With a group of its own that one is taken.
        self.write("group", self.table("group") + [["dave", "x", "12044", ""]])
        self.add("dave", 12044, gid=60001)
        self.ask("account_ssh_off", "dave")
        self.assertEqual(self.line("passwd", "dave")[3], "12044")

    def test_the_right_of_an_administrator_is_given_and_taken(self):
        self.add("carol", 12003, groups=["sudo"])
        self.way(ROOT_RULE % "bob", "Defaults:alice !authenticate", ROOT_RULE % "alice \\", " ", ROOT_RULE % "carol")
        self.way(ROOT_RULE % "bob", "alice ALL=(ALL) \\", " ALL", ROOT_RULE % "carol", ROOT_RULE % "alice")
        for name in ("alice", "bob", "carol"):
            self.assertIs(self.found(name)["admin"], True)
        self.assertIn("관리자 권한을 뺐습니다", self.ask("account_admin_off", "alice"))
        self.assertEqual((self.etc / "sudoers.d/lab").read_text(), "".join(ROOT_RULE % name + "\n" for name in ("bob", "carol")))
        self.assertEqual([self.found(name)["admin"] for name in ("alice", "bob", "carol")], [False, True, True])
        self.ask("account_admin_off", "carol")
        self.assertEqual((self.line("group", "sudo")[3], (self.etc / "sudoers.d/lab").read_text()), ("", ROOT_RULE % "bob" + "\n"))
        self.assertEqual(os.listdir(self.etc / "sudoers.d"), ["lab"])
        self.assertIn("관리자 권한을 주었습니다", self.ask("account_admin_on", "alice"))
        self.assertEqual((self.line("group", "sudo")[3], self.found("alice")["admin"], self.record("alice")["root_access"]), ("alice", True, True))
        self.ask("account_admin_off", "alice")
        self.assertIs(self.record("alice")["root_access"], False)

    def test_the_group_of_the_administrators_can_be_the_main_one_of_an_account(self):
        for number, (name, groups) in enumerate(dict(carol=["sudo"], dave=[]).items(), 12003):
            with self.subTest(name=name):
                self.add(name, number, gid=27, groups=groups)
                self.assertIs(self.found(name)["admin"], True)
                self.ask("account_admin_off", name)
                self.assertIs(self.found(name)["admin"], False)
                self.assertEqual((self.line("group", name)[2], self.line("group", "sudo")[3]), (self.line("passwd", name)[3], ""))

    def test_taking_the_right_from_one_never_changes_that_of_another(self):
        self.way(ROOT_RULE % "bob", ROOT_RULE % "alice")
        real = self.on_disk

        def careless(*words):
            return self.place(words[-1]).write_text("") and "" if words[0] == "sed" else real(*words)

        with patch.object(self, "on_disk", careless):
            self.refused("sudo 설정이 달라", self.ask, "account_admin_off", "alice")

    def test_a_rule_for_several_accounts_stays_with_the_administrators_of_the_container(self):
        self.way("alice, bob ALL=(ALL) ALL")
        self.refused("/etc/sudoers.d/lab.*다른 계정과 함께", self.ask, "account_admin_off", "alice")
        # Whoever leaves this group can no longer sign in by SSH either, and nobody asked for that.
        self.way(ROOT_RULE % ("%" + GROUP))
        before = self.state()
        self.refused("/etc/sudoers.d/lab.*다른 계정과 함께", self.ask, "account_admin_off", "alice")
        self.assertEqual(self.state(), before)
        # Any other group can be left.
        self.write("group", self.table("group") + [["staff", "x", "50", "alice,bob"]])
        self.write("gshadow", self.table("gshadow") + [["staff", "*", "", "alice,bob"]])
        self.way(ROOT_RULE % "%staff")
        self.ask("account_admin_off", "alice")
        self.assertEqual([(self.found(name)["admin"], self.found(name)["ssh"]) for name in ("alice", "bob")], [(False, True), (True, True)])

    def test_where_nothing_can_become_root_sudo_is_not_offered(self):
        self.config.update(ReadonlyRootfs=True)
        self.refused("개발환경 변경에서 컨테이너 관리자를 고르면", self.ask, "account_admin_on", "alice")
        # What is left of an earlier time can be taken all the same.
        self.edit("group", "sudo", 3, "alice")
        self.ask("account_admin_off", "alice")
        self.assertIs(self.found("alice")["admin"], False)

    def test_an_account_with_the_number_of_root_needs_another_one_first(self):
        self.add("toor", 0, home="/root")
        for action in ("account_ssh_on", "account_admin_on", "account_admin_off"):
            with self.subTest(action=action):
                self.refused("먼저 새 번호를 주세요", self.ask, action, "toor")
        self.renumber("toor")
        self.ask("account_ssh_on", "toor")
        self.assertTrue(self.found("toor")["ssh"])

    def test_a_password_is_changed_for_every_kind_and_nothing_else_is(self):
        self.add("twin", 12002, home="/home/bob", secret="!")
        self.add("lab.guest", 12004, secret="!$6$word")
        for name in ("alice", "twin", "lab.guest", "sshd", "root"):
            with self.subTest(name=name):
                before = self.table("shadow")
                self.assertIn("비밀번호를 변경했습니다", self.ask("account_password", name, password="a long secret", password_confirm="a long secret"))
                changed = [row[0] for row, old in zip(self.table("shadow"), before) if row != old]
                self.assertEqual((changed, self.line("shadow", name)[1][:3]), ([name], "$6$"))
        self.refused("일치하지 않습니다", self.ask, "account_password", "alice", password="a long secret", password_confirm="another one")
        self.refused("8~128자", self.ask, "account_password", "alice", password="short", password_confirm="short")
        self.assertNotIn("a long secret", str(self.calls))


class Gone(Changes):
    def setUp(self):
        super().setUp()
        self.add("carol", 12003, groups=[GROUP], comment="Carol")
        container_accounts.follow()

    def test_an_account_that_was_removed_can_be_made_again(self):
        self.ask("account_metadata", "carol", display_name="Carol", student_id="20260001")
        (self.disk / "carol/work.txt").write_text("results")
        self.remove("carol")
        container_accounts.follow()
        self.assertEqual((self.found("carol")["there"], self.found("carol")["folder"]), (False, "left"))
        self.assertIn("비밀번호를 정하세요", self.ask("account_restore", "carol"))
        now = self.found("carol")
        self.assertEqual((now["uid"], now["folder"], now["password"], now["shell"]), (12003, "own", "none", "/bin/bash"))
        self.assertEqual((self.disk / "carol/work.txt").read_text(), "results")
        user = self.record("carol")
        self.assertEqual((user["uid"], user["profile"]["student_id"], "missing" in user), (12003, "20260001", False))
        self.assertFalse(container_accounts.follow())

    def test_without_its_folder_it_gets_a_new_one_and_without_its_number_another(self):
        self.ask("account_metadata", "carol", notes="keep")
        self.remove("carol", folder=True)
        container_accounts.follow()
        self.add("dave", 12003)
        self.ask("account_restore", "carol")
        now = self.found("carol")
        self.assertNotIn(now["uid"], (12001, 12002, 12003))
        self.assertEqual((now["folder"], now["twins"], self.record("carol")["uid"]), ("own", [], now["uid"]))
        self.assertIn("research.sh", (self.disk / "carol/.bashrc").read_text())

    def test_it_can_be_taken_from_the_list_and_its_folder_stays(self):
        self.remove("carol")
        container_accounts.follow()
        (self.etc.parent / "entrypoint.sh").write_text(START)
        self.running = False  # Nothing in the container is needed for it.
        self.assertIn("개인 폴더는 그대로 있습니다", self.ask("account_forget", "carol"))
        self.assertIsNone(self.record("carol"))
        self.assertTrue((self.disk / "carol").is_dir())
        # From now on nothing tells that an account is missing. The container has to start without it.
        self.assertFalse(container_accounts.bound_to_one(self.spec))
        self.refused("컨테이너에 있는 계정", self.ask, "account_forget", "alice")
        self.refused("찾지 못했습니다", self.ask, "account_forget", "carol")

    def test_the_last_account_on_the_list_cannot_leave_it(self):
        config = hotops.cfg()
        config["labs"]["alpha"]["users"] = [self.record("carol")]
        self.keep(config)
        for name in ("alice", "bob", "carol"):
            self.remove(name)
        container_accounts.follow()
        self.refused("마지막 계정", self.ask, "account_forget", "carol")
        self.refused("마지막 계정", self.delete, "carol")

    def test_nothing_else_can_be_done_with_an_account_that_is_not_there(self):
        self.remove("carol")
        container_accounts.follow()
        for action, more in [
            ("account_ssh_on", {}), ("account_ssh_off", {}), ("account_admin_on", {}), ("account_admin_off", {}), ("account_home", dict(expected="left")),
            ("account_number", dict(expected=12003)), ("account_password", dict(password="a long secret", password_confirm="a long secret")),
        ]:
            with self.subTest(action=action):
                self.refused("컨테이너에 없는 계정입니다", self.ask, action, "carol", **more)
        self.refused("이미 존재하는 계정", self.ask, "account_restore", "alice")


class Folder(Changes):
    def test_every_state_of_a_folder_is_put_right(self):
        self.add("none", 12010, folder=False)
        self.add("left", 12011, folder=False)
        self.folder("/home/left", 12099, 12099)
        self.add("aside", 12012, home="/home/team/aside")
        self.add("outside", 12013, home="/srv/outside")
        self.folder("/srv/outside", 12013)
        self.add("away", 12014, home="/root")
        self.add("shared", 12015, home="/home/bob")
        for name in ("aside", "outside"):
            (self.place(self.found(name)["home"]) / "work.txt").write_text(name)
        for name, words, link in [
            ("none", "개인 폴더 만들기 완료", ""), ("left", "개인 폴더의 주인 변경 완료", ""), ("aside", "개인 폴더 옮기기 완료", "/home/team/aside"),
            ("outside", "개인 폴더 옮기기 완료", "/srv/outside"), ("away", "개인 폴더 만들기 완료", ""), ("shared", "개인 폴더 만들기 완료", ""),
        ]:
            with self.subTest(name=name):
                before = {key: account for key, account in self.found().items() if key != name}
                self.assertEqual(self.home(name), words)
                now = self.found(name)
                self.assertEqual((now["folder"], now["home"], self.owner(self.disk / name)), ("own", "/home/" + name, (now["uid"], now["gid"])))
                if link:
                    # Programs that have the path from before in them go on working.
                    self.assertTrue(self.place(link).is_symlink())
                    self.assertEqual((self.disk / name / "work.txt").read_text(), name)
                others = {key: account for key, account in self.found().items() if key != name}
                self.assertEqual({key: (a["home"], a["folder"]) for key, a in others.items()}, {key: (a["home"], a["folder"]) for key, a in before.items()})
        self.assertEqual(self.owner(self.disk / "bob"), (12002, 12002))
        self.refused("계정 상태가 바뀌었습니다", self.ask, "account_home", "alice", expected="own")

    def test_a_folder_with_others_in_it_is_not_moved(self):
        self.add("carol", 12003, home="/home/team/carol")
        self.add("dave", 12004, home="/home/team/carol/dave")
        said = self.home("carol")
        self.assertEqual(said, "개인 폴더 만들기 완료, 이전 폴더 확인 필요: /home/team/carol")
        self.assertEqual((self.found("carol")["folder"], self.place("/home/team/carol/dave").is_dir()), ("own", True))
        # A disk of its own cannot be moved either.
        self.add("erin", 12005, home="/srv/erin")
        self.folder("/srv/erin", 12005)
        self.disks.append("/srv/erin")
        self.assertIn("이전 폴더 확인 필요: /srv/erin", self.home("erin"))
        self.assertTrue(self.place("/srv/erin").is_dir())

    def test_what_stands_in_the_way_is_left_alone(self):
        self.add("carol", 12003, home="/home/team/carol")
        (self.disk / "carol").write_text("a file")
        self.refused("/home/carol에 이미 다른 파일이나 폴더가 있습니다", self.home, "carol")
        self.add("dave", 12004, folder=False)
        (self.disk / "dave").symlink_to(self.root)
        self.refused("/home/dave에 이미 다른 파일이나 폴더가 있습니다", self.home, "dave")
        self.refused("/home/dave에 이미 다른 파일이나 폴더가 있습니다", self.renumber, "dave")
        # A folder of its own that it only does not use is taken into use.
        self.add("erin", 12005, home="/home/bob")
        self.folder("/home/erin", 12005)
        self.assertEqual(self.home("erin"), "개인 폴더 연결 완료")

    def test_a_folder_that_is_copied_waits_for_the_work_of_the_account_and_for_room(self):
        self.add("carol", 12003, home="/srv/carol")
        self.folder("/srv/carol", 12003)
        self.programs = [(12003, "python")]
        self.refused("접속 또는 실행 프로세스", self.home, "carol")
        self.assertFalse([command for command in self.calls if account_changes.COPY in command])
        self.programs = [(12001, "python")]
        with patch.object(account_changes.shutil, "disk_usage", return_value=shutil._ntuple_diskusage(10, 9, 1)):
            self.refused("빈 공간이 부족해", self.home, "carol")
        self.assertEqual(self.home("carol"), "개인 폴더 옮기기 완료")

    def test_the_old_folder_that_cannot_be_removed_is_named(self):
        self.add("carol", 12003, home="/srv/carol")
        self.folder("/srv/carol", 12003)
        self.refuse = lambda command: account_changes.COPIED in command
        with self.assertLogs(level="ERROR"):
            self.assertEqual(self.home("carol"), "개인 폴더 옮기기 완료, 이전 폴더 확인 필요: /srv/carol")
        self.assertEqual(self.found("carol")["folder"], "own")


class Number(Changes):
    def test_every_account_can_get_a_number_of_its_own(self):
        self.add("twin", 12002, gid=12002, home="/home/bob")
        self.add("toor", 0, gid=0, home="/root")
        self.add("service", 300, home="/srv/service")
        self.add("double", 12001)
        self.add("aside", 12002, gid=12002, home="/home/team/aside")
        container_accounts.follow()
        for name in ("twin", "toor", "service", "double", "aside"):
            with self.subTest(name=name):
                before = self.found(name)
                self.assertRegex(self.renumber(name), r"^계정 번호 변경 완료: \d+$")
                now = self.found(name)
                self.assertGreaterEqual(now["uid"], 12000)
                self.assertEqual((now["twins"], self.record(name)["uid"], now["folder"]), ([], now["uid"], "aside" if name == "aside" else "own"))
                self.assertEqual(self.owner(self.place(now["home"])), (now["uid"], now["gid"]))
                self.assertEqual((now["password"], now["ssh"]), (before["password"], False))
        # The one whose number it was has everything as before, and a group of its own.
        self.assertEqual((self.found("bob")["uid"], self.found("bob")["gid"], self.found("bob")["twins"]), (12002, 12002, []))
        self.assertEqual(self.owner(self.disk / "bob"), (12002, 12002))
        self.assertEqual(len({self.found(name)["gid"] for name in ("bob", "twin", "aside")}), 3)
        # What was done from here is no news from the container.
        self.told.clear()
        self.assertFalse(container_accounts.follow())
        self.assertEqual(self.told, [])

    def test_the_page_must_know_the_account_as_it_is(self):
        """Its window says what will be done. It does not fit when somebody changed the account in between."""
        self.add("twin", 12002, home="/home/bob")
        for more in (dict(expected=12044), {}):
            self.refused("계정 상태가 바뀌었습니다", self.ask, "account_number", "twin", **more)
        self.refused("계정 상태가 바뀌었습니다", self.ask, "account_home", "twin", expected="none")

    def test_only_the_line_of_the_account_is_written(self):
        """Signs in an ID must not mean anything else to the editor."""
        for number, name in enumerate(("a.b", "a+b", "a$b", "axb", "a@b")):
            self.add(name, 12002, gid=12002, home="/home/bob")
        before = {row[0]: row for row in self.table("passwd")}
        for name in ("a.b", "a+b", "a$b", "a@b"):
            with self.subTest(name=name):
                self.renumber(name)
                rows = {row[0]: row for row in self.table("passwd")}
                self.assertEqual([key for key, row in rows.items() if row != before[key]], [name])
                before = rows


class Failures(Changes):
    """Every command of every change fails once. Afterwards everything is as it was before."""

    def everything(self):
        self.add("carol", 12003, gid=60001, shell="/usr/sbin/nologin", expires="19000", secret="!$6$word")
        self.add("dave", 12004, groups=[GROUP, "sudo"], comment="Dave D")
        self.add("erin", 12005, gid=60001)
        self.add("aside", 12012, home="/home/team/aside")
        self.add("outside", 12013, home="/srv/outside")
        self.folder("/srv/outside", 12013)
        self.add("shared", 12015, home="/home/bob")
        self.add("twin", 12002, gid=12002)
        self.add("toor", 0, gid=0, home="/root")
        self.add("gone", 12016)
        self.way(ROOT_RULE % "dave", ROOT_RULE % "alice")
        container_accounts.follow()
        self.remove("gone", folder=True)
        config = hotops.cfg()
        next(user for user in config["labs"]["alpha"]["users"] if user["name"] == "gone")["profile"]["notes"] = "kept"
        self.keep(config)
        container_accounts.follow()

    def test_a_command_that_fails_leaves_nothing_half_done(self):
        logging.disable()
        self.addCleanup(logging.disable, logging.NOTSET)
        self.everything()
        before, copy = self.state(), self.root / "copy"
        for part in ("disk", "system", "policy"):
            shutil.copytree(self.root / part, copy / part, symlinks=True)

        def back():
            for part in ("disk", "system", "policy"):
                shutil.rmtree(self.root / part)
                shutil.copytree(copy / part, self.root / part, symlinks=True)
            self.quiet()
            self.calls.clear()

        tried = 0
        for change in [
            lambda: self.ask("account_ssh_on", "carol"), lambda: self.ask("account_ssh_off", "dave"), lambda: self.ask("account_ssh_off", "erin"),
            lambda: self.ask("account_admin_on", "erin"), lambda: self.ask("account_admin_off", "dave"), lambda: self.ask("account_restore", "gone"),
            lambda: self.home("aside"), lambda: self.home("outside"), lambda: self.home("shared"),
            lambda: self.renumber("twin"), lambda: self.renumber("toor"), lambda: self.delete("dave"), lambda: self.delete("twin"),
        ]:
            change()
            commands = list(self.calls)
            self.assertNotEqual(self.state(), before)
            back()
            for place, command in enumerate(commands):
                if command[0] == "stat" or command[0] in ("mkdir", "rm") and place >= len(commands) - 1 or account_changes.COPIED in command:
                    continue  # A question, or the tidying up behind a change that is done.
                with self.subTest(command=command):
                    self.refuse = lambda words, place=place: len(self.calls) == place + 1
                    with self.assertRaises(ValueError):
                        change()
                    self.refuse = lambda words: False
                    self.assertEqual(self.without_backups(), before)
                    tried += 1
                back()
        self.assertGreater(tried, 25)

    def without_backups(self):
        return {key: value for key, value in self.state().items() if "account-backups" not in key}

    def test_what_a_command_did_not_do_is_found_out(self):
        """It said nothing, and the account is as before."""
        self.add("carol", 12003, secret="!$6$word")
        for action in ("account_ssh_on", "account_admin_on"):
            with self.subTest(action=action), patch.object(self, "do_usermod", lambda *words: None), self.assertLogs(level="ERROR"):
                self.refused("바꾸지 못했습니다", self.ask, action, "carol")
        self.edit("passwd", "carol", 5, "/home/bob")
        with patch.object(self, "do_vipw", lambda setting: None):
            self.refused("바꾸지 못했습니다", self.ask, "account_home", "carol", expected="shared")
            self.refused("바꾸지 못했습니다", self.ask, "account_number", "carol", expected=12003)

    def test_only_one_change_at_a_time(self):
        self.add("twin", 12002, home="/home/bob")
        before = self.state()
        with hotops.JOB_LOCK:
            for action, more in [
                ("account_ssh_on", {}), ("account_admin_on", {}), ("account_restore", {}), ("account_forget", {}), ("account_home", dict(expected="shared")),
                ("account_number", dict(expected=12002)), ("account_password", dict(password="a long secret", password_confirm="a long secret")),
                ("account_delete", dict(confirm_user="twin", ack_delete="yes")),
            ]:
                with self.subTest(action=action), self.assertRaisesRegex(ValueError, "다른 관리 작업이 진행 중입니다"):
                    hotops.dispatch(dict(action=action, lab="alpha", confirm="alpha", user="twin", **more))
        self.assertEqual(self.state(), before)

    def test_the_rules_for_every_change_count_here_as_well(self):
        self.add("carol", 12003)
        for change, words in [
            (dict(confirm="other"), "연구실 ID를 입력하여"), (dict(user="nobody else"), "찾지 못했습니다"), (dict(user=None), "찾지 못했습니다"),
            (dict(lab="beta", confirm="beta"), "공용 컨테이너를 쓰는 연구실"),
        ]:
            with self.subTest(change=change):
                self.refused(words, self.ask, "account_ssh_on", **dict(dict(user="carol"), **change))
        self.running = False
        self.refused("먼저 시작하세요", self.ask, "account_ssh_on", "carol")
        self.running = True
        for change in (dict(write_labs=[]), dict(write_gpus=[])):
            with self.subTest(change=change):
                config = hotops.cfg()
                self.keep(dict(config, **change))
                with self.assertRaises(PermissionError):
                    self.ask("account_ssh_on", "carol")
                self.keep(config)
        self.assertEqual(self.calls, [])


class Ending(Changes):
    def backups(self, name):
        return sorted((self.disk / ".admin/account-backups").glob(name + "-*"))

    def test_an_account_from_the_container_is_deleted_like_every_other(self):
        self.add("lab.guest", 12011, groups=[GROUP])
        (self.disk / "lab.guest/work.txt").write_text("results")
        self.ask("account_backup", "lab.guest")
        self.assertEqual(self.delete("lab.guest"), "계정과 개인 폴더 삭제 완료 · 복구 백업 보관")
        self.assertNotIn("lab.guest", self.found())
        self.assertFalse((self.disk / "lab.guest").exists())
        one, two = self.backups("lab.guest")
        for place in (one, two):
            with tarfile.open(place / "home.tar") as archive:
                self.assertEqual(archive.extractfile("lab.guest/work.txt").read(), b"results")
            self.assertIn("lab.guest:x:12011:", (place / "passwd").read_text())
            self.assertEqual(json.loads((place / "account.json").read_text())["user"]["uid"], 12011)
        self.assertEqual(self.line("group", GROUP)[3], "alice,bob")

    def test_only_a_folder_in_its_place_goes_with_the_account(self):
        self.add("outside", 12013, home="/srv/outside")
        self.folder("/srv/outside", 12013)
        self.add("shared", 12015, home="/home/bob")
        self.add("none", 12016, folder=False)
        for name in ("outside", "shared", "none"):
            with self.subTest(name=name):
                self.refused("백업할 수 없습니다", self.ask, "account_backup", name)
                self.assertEqual(self.delete(name), "계정 삭제 완료 · 복구 백업 보관")
                self.assertEqual((name in self.found(), (self.backups(name)[0] / "home.tar").exists()), (False, False))
        self.assertTrue(self.place("/srv/outside").is_dir())
        self.assertTrue((self.disk / "bob").is_dir())

    def test_what_is_left_of_an_account_that_is_gone_can_be_backed_up_and_deleted(self):
        self.remove("bob")
        container_accounts.follow()
        self.ask("account_backup", "bob")
        self.assertEqual(self.delete("bob"), "계정과 개인 폴더 삭제 완료 · 복구 백업 보관")
        self.assertEqual((self.record("bob"), (self.disk / "bob").exists(), len(self.backups("bob"))), (None, False, 2))
        self.assertNotIn("userdel", [command[0] for command in self.calls])

    def test_what_the_container_works_with_stays(self):
        self.add("service", 300, home="/srv/service")
        for name in ("daemon", "sshd", "nobody", "root"):
            with self.subTest(name=name):
                self.refused("시스템 계정은 삭제할 수 없습니다", self.delete, name)
        # One with such a number that somebody made is not among those of the image.
        self.delete("service")
        self.assertNotIn("service", self.found())

    def test_nothing_is_deleted_under_the_feet_of_others(self):
        self.add("guest", 12013, home="/home/bob/guest")
        self.refused(r"다른 계정\(guest\)의 개인 폴더", self.delete, "bob")
        self.add("twin", 12001, home="/home/alice")
        self.programs = [(12001, "python")]
        self.refused(r"번호가 같은 계정\(alice\)의 작업과 구별할 수 없는", self.delete, "twin")
        self.programs = [(12002, "python")]
        self.refused("다른 계정", self.delete, "bob")
        self.home("guest")
        self.refused("접속 또는 실행 프로세스", self.delete, "bob")

    def test_an_account_comes_back_when_the_list_cannot_be_kept(self):
        """It is gone from the container already when that shows."""
        self.add("dave", 12004, groups=[GROUP, "sudo"], comment="Dave D", expires="19000")
        self.add("twin", 12002, home="/srv/twin", shell="/bin/sh", comment="Twin")
        self.add("empty", 12005, secret="")
        for name in ("dave", "twin", "empty"):
            self.calls.clear()
            with self.subTest(name=name):
                before = self.found(name), self.line("shadow", name)[1] or "!", hotops.cfg()
                with patch.object(recovery, "install", side_effect=RuntimeError("test")), self.assertRaisesRegex(ValueError, "계정 작업을 완료하지 못했습니다"):
                    self.delete(name)
                self.assertIn("userdel", [command[0] for command in self.calls])
                self.assertEqual((self.found(name), self.line("shadow", name)[1], hotops.cfg()), before)

    def test_the_account_that_the_container_was_made_with_can_go(self):
        self.assertEqual((self.etc.parent / "entrypoint.sh").read_text(), START)
        self.delete("alice")
        self.assertNotIn("RESEARCH_USER", (self.etc.parent / "entrypoint.sh").read_text())

    def test_links_in_the_place_of_the_backups_lead_nowhere(self):
        """Whoever is root in the container can put them on the disk."""
        outside = self.root / "outside"
        outside.mkdir()
        (self.disk / ".admin/account-backups").symlink_to(outside)
        with self.assertRaises(ValueError):
            self.delete("bob")
        self.assertEqual((list(outside.iterdir()), "bob" in self.found()), ([], True))


class Adding(Changes):
    def test_an_id_from_the_container_of_another_laboratory_is_free_here(self):
        config = hotops.cfg()
        others = [dict(name="carol", uid=12003, container="other", port=2209, found="2026-01-01 10:00"), dict(name="dave", uid=12004, container="other", port=2209)]
        config["labs"]["beta"] = dict(config["labs"]["alpha"], storage=str(self.root / "beta"), users=others)
        self.keep(config)
        # What somebody left on the disk belongs to a number, and nobody else gets that.
        self.folder("/home/left", 12000, 12000)
        with patch.object(native_accounts.os, "chown"):
            said = hotops.dispatch(dict(action="account_create", lab="alpha", confirm="alpha", user="alice", new_user="carol", password="a long secret"))["message"]
        self.assertIn("계정을 추가했습니다", said)
        self.assertEqual((self.record("carol")["uid"], self.found("carol")["ssh"]), (12005, True))
        for name in ("carol", "dave"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "이미 등록된 계정"):
                hotops.dispatch(dict(action="account_create", lab="alpha", confirm="alpha", user="alice", new_user=name, password="a long secret"))


    def test_an_empty_folder_of_root_is_not_in_the_way(self):
        """Docker makes one at each start of a container that was made with an account, also when that is gone."""
        real, mine = pathlib.Path.lstat, os.getuid()

        def lstat(path):
            found = real(path)
            return os.stat_result((*found[:4], 0 if found.st_uid == mine else found.st_uid, *found[5:]))

        def create(name):
            return hotops.dispatch(dict(action="account_create", lab="alpha", confirm="alpha", user="alice", new_user=name, password="a long secret"))

        for name in ("carol", "dave", "erin"):
            (self.disk / name).mkdir()
        (self.disk / "dave/work").write_text("kept")
        with patch.object(native_accounts.os, "chown"):
            with patch.object(native_accounts.pathlib.Path, "lstat", lstat):
                create("carol")
                with self.assertRaisesRegex(ValueError, "이미 존재"):
                    create("dave")
            # The one of somebody else is not taken away, empty or not.
            with patch.object(native_accounts.pathlib.Path, "lstat", lambda path: os.stat_result((*real(path)[:4], 12044, *real(path)[5:]))):
                with self.assertRaisesRegex(ValueError, "이미 존재"):
                    create("erin")
        self.assertTrue((self.disk / "carol/.bashrc").is_file())
        self.assertEqual(((self.disk / "dave/work").read_text(), list((self.disk / "erin").iterdir())), ("kept", []))
        self.assertEqual([self.record(name) is None for name in ("carol", "dave", "erin")], [False, True, True])


class Words(unittest.TestCase):
    def test_everything_that_is_said_is_in_both_languages(self):
        code = pathlib.Path(account_changes.__file__).read_text(encoding="utf-8")
        said = {text for text in re.findall(r'"([^"\n]*[가-힣][^"\n]*)"', code)}
        self.assertGreater(len(said), 30)
        for text in said:
            for piece in re.split(r"%[sd]", text):
                piece = piece.strip(" :,") if piece not in i18n.TRANSLATIONS["en"] else piece
                if re.search("[가-힣]", piece):
                    with self.subTest(piece=piece):
                        self.assertTrue(piece in i18n.TRANSLATIONS["en"] or any(piece in key for key in i18n.TRANSLATIONS["en"]))


if __name__ == "__main__":
    unittest.main()
