"""Low-priority, cached storage accounting. File contents are never read."""

import json
import os
import pathlib
import stat
import subprocess
import sys
import threading
import time

import hotops

LOCK = threading.Lock()
ACTIVE = set()
ATTEMPTS = {}
TTL = 900
SUMMARIES = {}


def scan(root, seconds=45, max_entries=10000000):
    start = time.monotonic()
    seen = set()
    nodes = {}
    count = 0
    partial = False
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK
    root_fd = os.open(root, flags)
    device = os.fstat(root_fd).st_dev

    def walk(fd, path, depth, listed=True):
        nonlocal count, partial
        total = os.fstat(fd).st_blocks * 512
        with os.scandir(fd) as iterator:
            for entry in iterator:
                if count >= max_entries or time.monotonic() - start > seconds:
                    partial = True
                    break
                count += 1
                if entry.name in {".admin", "lost+found"}:
                    continue
                # A name that no text can hold is counted, only not listed, nor is anything in it.
                named = listed and depth < 4 and not any(ord(c) < 32 or "\ud800" <= c <= "\udfff" for c in entry.name)
                child = path + "/" + entry.name if path else entry.name
                try:
                    meta = entry.stat(follow_symlinks=False)
                    if meta.st_dev != device or stat.S_ISLNK(meta.st_mode):
                        continue
                    key = (meta.st_dev, meta.st_ino)
                    if meta.st_nlink > 1 and stat.S_ISREG(meta.st_mode):
                        if key in seen:
                            continue
                        seen.add(key)
                    directory = stat.S_ISDIR(meta.st_mode)
                    size = meta.st_blocks * 512
                    if directory:
                        if depth >= 32:
                            partial = True
                        else:
                            child_fd = os.open(entry.name, flags, dir_fd=fd)
                            try:
                                opened = os.fstat(child_fd)
                                if (opened.st_dev, opened.st_ino) != key:
                                    partial = True
                                    continue
                                size = walk(child_fd, child, depth + 1, named)
                            finally:
                                os.close(child_fd)
                    total += size
                    # Store directory detail to four levels; scan all descendants. A folder comes after what is in
                    # it, so files take only half of the list: a data set of pictures would leave no room for folders.
                    if named:
                        if len(nodes) >= 20000 and depth == 0:
                            removable = next((p for p in nodes if "/" in p), None)
                            if removable is not None:
                                nodes.pop(removable)
                        if len(nodes) < (20000 if directory else 10000):
                            nodes[child] = dict(bytes=size, directory=directory)
                except FileNotFoundError:  # It was deleted meanwhile.
                    continue
                except OSError:
                    partial = True
        return total

    try:
        measured = walk(root_fd, "", 0)
        disk = os.fstatvfs(root_fd)
        return dict(
            schema_version=1,
            root=root,
            measured=measured,
            nodes=nodes,
            used=(disk.f_blocks - disk.f_bfree) * disk.f_frsize,
            capacity=disk.f_blocks * disk.f_frsize,
            partial=partial,
            entries=count,
            scanned_at=time.time(),
        )
    finally:
        os.close(root_fd)


def cache_path(root):
    folder = hotops.STATE / "usage"
    folder.mkdir(mode=0o700, exist_ok=True)
    return folder / (__import__("hashlib").sha256(root.encode()).hexdigest() + ".json")


def cached_accounts(spec):
    """Folder size per account from the last finished scan; never starts one."""
    try:
        root = str(pathlib.Path(spec["storage"]).resolve())
        cache = cache_path(root)
        mtime = cache.stat().st_mtime
    except (OSError, KeyError, TypeError):
        return None
    hit = SUMMARIES.get(cache)
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        data = json.loads(cache.read_text())
        nodes = data["nodes"]
        value = dict(
            scanned_at=data["scanned_at"],
            partial=bool(data.get("partial")),
            accounts={
                u["name"]: nodes[u["name"]]["bytes"]
                for u in spec["users"]
                if u["name"] in nodes
            },
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None
    SUMMARIES[cache] = (mtime, value)
    return value


def refresh_stalest(config, max_age=6 * 3600):
    """Queue one scan for the lab whose sizes are oldest, if older than max_age.

    The scan itself is the same nice/ionice-idle, time-limited, read-only walk
    the storage page uses, and only one runs at a time.
    """
    stalest, oldest = None, None
    for lab, spec in config["labs"].items():
        try:
            root = str(pathlib.Path(spec["storage"]).resolve())
        except (OSError, KeyError, TypeError):
            continue
        # Skip unmounted volumes and recent failures so one lab cannot starve the rest.
        if not os.path.ismount(root) or time.time() - ATTEMPTS.get(root, 0) < max_age:
            continue
        info = cached_accounts(spec)
        at = info["scanned_at"] if info else 0
        if oldest is None or at < oldest:
            stalest, oldest = lab, at
    if stalest is not None and time.time() - oldest > max_age:
        try:
            get(dict(lab=stalest))
        except (ValueError, OSError):
            pass
    return stalest


def get(req):
    lab = req.get("lab")
    spec = hotops.cfg()["labs"].get(lab)
    if not spec:
        raise ValueError("등록된 연구실을 선택하세요.")
    root = str(pathlib.Path(spec["storage"]).resolve())
    if not os.path.ismount(root):
        raise ValueError("영구 저장공간 연결을 확인하세요.")
    cache = cache_path(root)
    data = json.loads(cache.read_text()) if cache.exists() else None
    if (
        (not data or time.time() - data["scanned_at"] > TTL)
        and time.time() - ATTEMPTS.get(root, 0) > TTL
        and LOCK.acquire(False)
    ):
        ACTIVE.add(root)
        ATTEMPTS[root] = time.time()

        def worker():
            try:
                result = subprocess.check_output(
                    [
                        "nice",
                        "-n",
                        "19",
                        "ionice",
                        "-c",
                        "3",
                        sys.executable,
                        str(pathlib.Path(__file__).resolve()),
                        root,
                    ],
                    text=True,
                    timeout=60,
                    stderr=subprocess.PIPE,
                )
                hotops.save(cache, json.loads(result))
            except Exception:
                __import__("logging").exception("Storage accounting failed for %s", lab)
            finally:
                ACTIVE.discard(root)
                LOCK.release()

        threading.Thread(target=worker, daemon=True).start()
    if not data:
        return dict(
            state="scanning"
            if root in ACTIVE
            else "unavailable"
            if root in ATTEMPTS
            else "queued",
            root=root,
        )
    path = req.get("path", "")
    if path and (path not in data["nodes"] or not data["nodes"][path]["directory"]):
        raise ValueError("집계된 폴더를 선택하세요.")
    prefix = path + "/" if path else ""
    entries = [
        dict(path=p, name=p[len(prefix) :], **value)
        for p, value in data["nodes"].items()
        if p.startswith(prefix) and "/" not in p[len(prefix) :]
    ]
    entries.sort(key=lambda e: (-e["bytes"], e["name"]))
    selected = data["nodes"][path]["bytes"] if path else data["measured"]
    # What is counted and not listed, because there are too many names. A folder itself takes a little too.
    unlisted = selected - sum(e["bytes"] for e in entries)
    accounts = [
        dict(
            name=u["name"],
            path=u["name"],
            bytes=data["nodes"].get(u["name"], {}).get("bytes", 0),
        )
        for u in spec["users"]
    ]
    accounts.sort(key=lambda e: -e["bytes"])
    return dict(
        state="ready",
        refreshing=root in ACTIVE,
        root=root,
        path=path,
        parent=path.rpartition("/")[0],
        accounts=accounts,
        entries=entries[:30],
        remaining=sum(e["bytes"] for e in entries[30:]) + (unlisted if unlisted > max(10**6, selected / 100) else 0),
        selected=selected,
        **{
            k: data[k]
            for k in ["used", "capacity", "partial", "scanned_at", "measured"]
        },
    )


if __name__ == "__main__":
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
    print(json.dumps(scan(sys.argv[1])))
