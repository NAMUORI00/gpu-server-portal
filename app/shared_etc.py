"""The /etc of a laboratory whose accounts share one container, when that container gets another image.

passwd and useradd replace the account files, so the container has its whole /etc from the laboratory's disk. That
folder lies over the /etc of the image, and there an image also keeps its links to CUDA and to the compiler and the
list of its libraries. So a new image has to bring its own /etc along. It takes the place of the old folder, with the
people of the laboratory instead of the image's own.
"""

import os
import pathlib
import shutil
import stat
import subprocess

import hotops
from shared_accounts import DATABASES

# NVIDIA's images reach CUDA through links in /etc. Where there is such a link, it has to lead to a folder.
CUDA_CHECK = "{ test ! -L /usr/local/cuda || test -d /usr/local/cuda/; }"
# So much of an account file is read at most, in characters. They have a few thousand.
LIMIT = 1024**2


class Refused(ValueError):
    """Why the environment stays as it is, in the words of the screens."""


def folder(spec, container):
    """Where this container's /etc is on the laboratory's disk, or None when it has the one of its image."""
    source = next((m["Source"] for m in container.get("Mounts") or [] if m["Destination"] == "/etc"), None)
    if source is None:
        return None
    place = pathlib.Path(spec["storage"]).resolve() / ".admin/shared/etc"
    if pathlib.Path(source).resolve() != place:
        raise ValueError("공용 컨테이너의 영구 계정·저장 연결이 일치하지 않습니다.")
    return place


def unpack(image, stage):
    """The image's own /etc as a folder in stage, with its owners and rights. Nothing of the image is run."""
    container = hotops.run("docker", "create", "--network=none", image, "true")
    try:
        with (stage / "etc.tar").open("wb") as archive:
            subprocess.run(["docker", "cp", container + ":/etc", "-"], stdout=archive, stderr=subprocess.PIPE, check=True, timeout=300)
    finally:
        hotops.run("docker", "rm", "-v", container)
    hotops.run("tar", "--numeric-owner", "-xpf", str(stage / "etc.tar"), "-C", str(stage))
    (stage / "etc.tar").unlink()
    return stage / "etc"


def content(path, folder=None):
    """The text of a file that people in the container can write, from an open folder where one is given.

    Whoever is root in the container can write to the laboratory's disk. A link that was put in the place of the
    file is not followed: here it would lead to a file of the server. Nor does a file without an end fill the memory.
    """
    handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    with open(handle, encoding="utf-8", errors="surrogateescape", newline="\n") as stream:
        if not stat.S_ISREG(os.fstat(handle).st_mode):
            raise ValueError("An account file is not a regular file")
        text = stream.read(LIMIT + 1)
        if len(text) > LIMIT:
            raise ValueError("An account file is too large")
        return text


def rows(path, folder=None):
    """The lines of an account file, each split into its fields."""
    return [line.split(":") for line in content(path, folder).split("\n") if line]


def shells(place):
    """The names of the programs that this /etc knows as login shells. nologin is none."""
    listed = rows(place / "shells") if (place / "shells").exists() else []
    return {pathlib.PurePath(row[0]).name for row in listed if row[0].startswith("/")}


def accounts(old, new, users):
    """The account files for the new /etc: the system's accounts from the image, everybody else from the laboratory.

    The system's accounts have other numbers in every image, and the image's files belong to those. Root comes from
    the image as well, without a password.
    """
    lab, image = ({key: rows(place / key) for key in DATABASES} for place in (old, new))
    # Somebody can have removed an account in the container. Of those with one number between them only one has it on the list.
    numbers = {row[0]: row[2] for row in lab["passwd"]}
    registered = {
        user["name"]: numbers.get(user["name"], "") if user["uid"] is None else str(user["uid"]) for user in users if "missing" not in user
    }
    # The list can be a minute old. Whoever can sign in and did not come with an image is a person, whatever the number.
    signs_in = {row[0] for row in lab["shadow"] if row[1:2] and row[1][:1] not in ("", "!", "*")} - {row[0] for row in image["passwd"]}
    roots = [name for name, number in numbers.items() if number == "0" and (registered.get(name) == "0" or name in signs_in - registered.keys())]
    if roots:
        raise Refused("번호(UID)가 root와 같은 계정이 있어 개발환경을 바꾸지 않았습니다. 계정 화면에서 먼저 새 번호를 주세요: " + ", ".join(roots))

    def personal(row):
        # In Debian and Ubuntu the numbers of people start at 1000, and 65534 is nobody.
        return row[0] in registered or row[0] in signs_in or int(row[2]) >= 1000 and int(row[2]) != 65534

    system = [row for row in image["passwd"] if not personal(row)]
    people = [row for row in lab["passwd"] if personal(row)]
    common = [row for row in image["group"] if not personal(row)]
    services, names, known = ({row[0] for row in table} for table in (system, people, common))
    primary = {row[3] for row in people}
    # Whoever was root in the container could also have given an account of the laboratory the number of root.
    if registered.keys() - names or any(row[2] != registered.get(row[0], row[2]) for row in people):
        raise ValueError("A registered account is missing in the laboratory's /etc or has another number there")
    # Also a group from before with a low number, if somebody is in it and the image does not have it.
    groups = [
        row for row in lab["group"]
        if personal(row) or row[0] not in known and (row[2] in primary or names & set(row[3].split(",")))
    ]

    def taken(ours, theirs):
        used = {field for row in theirs for field in (row[0], row[2])}
        return [row[0] for row in ours if used & {row[0], row[2]}]

    before, after = ({row[2]: row[0] for row in table} for table in (lab["group"], common + groups))
    twice = taken(people, system) + taken(groups, common) + [row[0] for row in people if before.get(row[3]) != after.get(row[3])]
    if twice:
        raise Refused("새 이미지에 이름이나 번호가 같은 시스템 계정이나 그룹이 있어 개발환경을 바꾸지 않았습니다: " + ", ".join(dict.fromkeys(twice)))

    # The SSH server turns away everybody whose login shell does not exist.
    offered = shells(new)
    gone = shells(old) - offered if offered else set()
    for row in people:
        if pathlib.PurePath(row[6]).name in gone:
            row[6] = "/bin/bash"

    def members(key):
        """The system's groups with the people who were in them before, then the groups of the people."""
        earlier = {row[0]: row for row in lab[key]}
        for row in image[key]:
            if row[0] in known:
                there = [name for name in row[3].split(",") if name in services]
                there += [name for name in earlier.get(row[0], [""] * 4)[3].split(",") if name in names]
                yield row[:3] + [",".join(dict.fromkeys(there))]
        yield from (earlier[row[0]] for row in groups if row[0] in earlier)

    return dict(
        passwd=system + people,
        group=list(members("group")),
        shadow=[row for row in image["shadow"] if row[0] in services] + [row for row in lab["shadow"] if row[0] in names],
        gshadow=list(members("gshadow")),
    )


def check(old, new, users):
    """Whether replace() will succeed, asked while the laboratory still runs."""
    accounts(old, new, users)
    needed = int(hotops.run("du", "-sb", str(new)).split()[0])
    if shutil.disk_usage(old).free < needed + 64 * 1024**2:
        raise Refused("연구실 디스크에 빈 공간이 부족해 개발환경을 바꾸지 않았습니다.")


def beside(old, token):
    """Where the old folder is kept, and where the new one is made: next to the place of both."""
    return old.with_name("etc-rollback-" + token), old.with_name("etc-next-" + token)


def replace(old, new, users, token):
    """Put a copy of the new folder in the place of the old one, which is kept.

    Only for a container that is off. Before that somebody could still change a password, and whoever is root in
    the container could lead the server astray with links on the disk.
    """
    kept, draft = beside(old, token)
    if old.resolve() != old or not old.is_dir():
        raise ValueError("The /etc of the laboratory is not where it was")
    draft.mkdir()
    hotops.run("cp", "-aT", str(new), str(draft))
    for key, table in accounts(old, new, users).items():
        path = draft / key
        path.unlink()
        with path.open("x", encoding="utf-8", errors="surrogateescape") as stream:
            stream.write("".join(":".join(row) + "\n" for row in table))
            stream.flush()
            os.fsync(stream.fileno())
        path.chmod(0o600 if key in ("shadow", "gshadow") else 0o644)
    old.rename(kept)
    draft.rename(old)


def put_back(old, token):
    """Undo replace(), wherever it stopped."""
    kept, draft = beside(old, token)
    if kept.exists():
        if old.exists():
            old.rename(draft)
        kept.rename(old)
    shutil.rmtree(draft, ignore_errors=True)
