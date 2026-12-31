"""What the accounts page of a laboratory says about each account.

Where a shared container has account files of its own, container_accounts tells what is really there. Here that gets its
words: what is out of the ordinary, for the list, and what can be done about it, for the window of the account. In every
other laboratory an account is what the dashboard has on its list, and nothing is added.
"""

# A folder that is not where it is measured and backed up: a few words, what that means, and the button that puts it right
# with its title.
FOLDERS = {
    "none": ("개인 폴더 없음", "용량을 재거나 백업할 폴더가 없습니다.", "폴더 만들기", "개인 폴더 만들기"),
    "left": ("개인 폴더 주인 다름", "폴더의 주인이 이 계정이 아니라 파일을 저장하지 못할 수 있습니다.", "주인 바꾸기", "개인 폴더 주인 바꾸기"),
    "aside": ("개인 폴더 위치 다름", "{home}에 있어 용량을 재거나 백업할 수 없습니다.", "폴더 옮기기", "개인 폴더 옮기기"),
    "outside": ("개인 폴더 위치 다름", "{home}에 있어 백업할 수 없고, 개발환경을 바꾸면 사라집니다.", "폴더 옮기기", "개인 폴더 옮기기"),
    "shared": ("개인 폴더 함께 사용", "{home}에 있어 다른 계정의 폴더를 함께 씁니다.", "폴더 만들기", "개인 폴더 만들기"),
    "blocked": ("개인 폴더 확인 필요", "{home}에 폴더 대신 파일이나 링크가 있습니다. 컨테이너에서 확인하세요.", "", ""),
}
SAME_NUMBER = "번호(UID) 겹침"
LOW_NUMBER = "시스템 번호(UID) 사용"


def number(a, there):
    """What is wrong with the number of an account: (a few words, what that means, its names, whether it gets a new one here)."""
    others = [name for name in a["twins"] if name != "root"]
    if a["uid"] == 0:
        return SAME_NUMBER, "root와 번호가 같아 root와 같은 권한을 가집니다.", {}, True
    if others:
        names = dict(names=", ".join(others[:3]))
        # Everything is counted for one of them. The others are those that should get a new one.
        if a["counted"] and any(there[name]["person"] for name in others if name in there):
            return SAME_NUMBER, "{names} 계정과 번호가 같아 사용량이 여기에 함께 표시됩니다. 그 계정에 새 번호를 주세요.", names, False
        return SAME_NUMBER, "{names} 계정과 번호가 같아 파일과 사용량이 구분되지 않습니다.", names, True
    if a["uid"] < 1000:
        return LOW_NUMBER, "1000보다 작은 번호는 시스템 계정이 씁니다. 번호가 겹치는 이미지로는 개발환경을 바꿀 수 없습니다.", {}, True
    return None


def marks(a, there, sudo, listed):
    """What is out of the ordinary about an account, for its line in the list: (a few words, whether to have a look)."""
    if not a["there"]:
        return [("컨테이너에 없음", True)]
    said = []
    if not a["usable"]:
        said.append(("ID에 쓸 수 없는 문자", True))
    if a["person"]:
        wrong = number(a, there)
        if wrong:
            said.append((wrong[0], True))
        if a["folder"] in FOLDERS:
            said.append((FOLDERS[a["folder"]][0], True))
        if a["admin"] and a["uid"] and sudo:
            said.append(("컨테이너 관리자", False))
        if not a["ssh"]:
            said.append(("사용 기간 끝남" if a["expired"] else "잠김" if a["password"] == "locked" else "SSH 꺼짐", False))
        if a["password"] == "none":
            said.append(("비밀번호 없음", False))
        if a["usable"] and not listed:
            said.append(("사용량 기록 안 함", False))
    if a["found"]:
        said.append(("컨테이너에서 만듦", False))
    return said


def button(action, label, title="", kinds="", expected=None):
    """label is on the button in its row, title says it where the row cannot be seen. kinds: see review.js."""
    return dict(action=action, label=label, title=title or label, kinds=kinds, expected=expected)


def tasks(a, there):
    """What can be put right about an account, for its window: the words, a sentence with its names, and the buttons."""
    name = a["name"]
    if not a["there"]:
        left = a["folder"] == "left"
        return [dict(
            title="컨테이너에 없는 계정", names={},
            text="컨테이너에서 계정이 삭제되었습니다. 개인 폴더는 남아 있습니다." if left else "컨테이너에서 계정이 삭제되었습니다.",
            buttons=[
                button("account_restore", "다시 만들기", "계정 다시 만들기", "left" if left else "new"),
                button("account_forget", "목록에서 빼기", "목록에서 계정 빼기", "left" if left else ""),
            ],
        )]
    found = []
    if not a["person"]:
        return found
    wrong = number(a, there)
    if wrong:
        title, text, names, here = wrong
        # The files move over to the new number where the folder is the account's own. Where it has none it gets one.
        files = a["folder"] == "own" or a["uid"] and a["folder"] in ("aside", "outside")
        kinds = ("other" if a["uid"] else "root") + (" files" if files else "" if a["folder"] == "left" else " new")
        found.append(dict(title=title, text=text, names=names, buttons=[button("account_number", "새 번호 주기", kinds=kinds, expected=a["uid"])] if here else []))
    # An account with the number of root gets a folder together with its new number.
    if a["folder"] in FOLDERS and a["uid"]:
        title, text, label, whole = FOLDERS[a["folder"]]
        found.append(dict(
            title=title, text=text, names=dict(home=a["home"], name=name),
            buttons=[button("account_home", label, whole, a["folder"], a["folder"])] if label else [],
        ))
    return found


def access(a, sudo):
    """The two switches of an account, for SSH and for sudo: how each stands, why, and what turning it does."""
    kinds = [kind for kind, so in (
        ("locked", a["password"] == "locked"), ("expired", a["expired"]), ("empty", a["password"] == "none"),
        ("shell", a["shell"].endswith(("nologin", "false"))),
    ) if so]
    if a["uid"] == 0:
        ssh = dict(on=False, why="root로는 SSH에 접속할 수 없습니다.", button=None)
    elif a["ssh"]:
        ssh = dict(on=True, why="", button=button("account_ssh_off", "끄기", "SSH 접속 끄기"))
    else:
        why = "사용 기간이 끝난 계정입니다." if a["expired"] else "잠긴 계정입니다." if a["password"] == "locked" else ""
        ssh = dict(on=False, why=why, button=button("account_ssh_on", "켜기", "SSH 접속 켜기", " ".join(kinds)))
    if a["uid"] == 0:
        return dict(ssh=ssh, admin=None)  # It is root, with or without sudo.
    admin = dict(on=a["admin"], why="" if sudo else "지금 개발환경에서는 쓸 수 없습니다.", button=None)
    if a["admin"]:
        admin["button"] = button("account_admin_off", "빼기", "관리자 권한 빼기")
    elif sudo and a["admin"] is False:
        admin["button"] = button("account_admin_on", "주기", "관리자 권한 주기", "empty" if "empty" in kinds else "")
    return dict(ssh=ssh, admin=admin)


def ending(a, last):
    """How an account is deleted, in sentences with their names, and whether it can be deleted and backed up at all."""
    kept, saved = a["folder"] in ("own", "left"), "백업은 연구실 디스크에 남습니다."
    if last:
        kind, said = "", ["마지막 계정은 삭제할 수 없습니다."]
    elif a["guests"]:
        kind, said = "", ["{names} 계정의 개인 폴더가 이 계정의 폴더에 있습니다.", "먼저 그 계정에 개인 폴더를 만들어 주세요."]
    elif not a["there"]:
        kind, said = "left", ["남은 개인 폴더를 백업한 뒤 지우고 목록에서 뺍니다.", saved]
    elif a["uid"] == 0:
        # Programs of root always run, and nobody can tell those of this account from them.
        kind, said = "", ["번호가 root와 같은 계정입니다. 먼저 새 번호를 주세요."]
    elif kept:
        kind, said = "whole", ["백업한 뒤 계정과 개인 폴더를 지웁니다.", saved]
    elif not a["person"]:
        kind, said = "bare", ["계정만 지웁니다.", "컨테이너가 쓰는 계정이면 지우지 않습니다."]
    elif a["folder"] == "none":
        kind, said = "bare", ["계정만 지웁니다."]
    else:
        kind, said = "apart", ["계정만 지웁니다.", "{home}에 있는 파일은 남습니다."]
    return dict(kind=kind, said=said, names=dict(home=a.get("home", ""), names=", ".join(a["guests"][:3])), backup=kept)


def rows(users, seen):
    """Everybody the page lists: first who is on the list of the dashboard, then whoever else the container has.

    seen is the answer to "container_accounts", or None when the accounts could not be read.
    """
    there = {a["name"]: a for a in (seen or {}).get("accounts", [])}
    sudo, listed = bool(seen and seen["sudo"]), {u["name"] for u in users}
    lines = [dict(u, now=there.get(u["name"]), listed=True) for u in users]
    lines += [dict(name=name, profile=dict(display_name=a["full_name"]), now=a, listed=False) for name, a in there.items() if name not in listed]
    for u in lines:
        a, who = u["now"], u.get("profile") or {}
        u.update(usable=a is None or a["usable"], system=a is not None and not a["person"])
        kinds = ["system"] if u["system"] else ["people"]
        if u["listed"]:
            kinds += ["blank"] * (not all(who.get(key) for key in ("display_name", "student_id", "email"))) + ["dated"] * bool(who.get("expires_on"))
        if a is not None:
            u["marks"] = marks(a, there, sudo, u["listed"])
            kinds += ["made"] * bool(a["found"]) + ["look"] * any(look for _, look in u["marks"])
            if u["usable"]:
                u.update(tasks=tasks(a, there), ending=ending(a, u["listed"] and len(users) <= 1))
                if a["there"]:
                    u.update(access(a, sudo))
        u["kinds"] = " ".join(kinds)
    return lines
