"""Docker's share of the server's disk, and removing what nobody needs any more.

One list decides. A thing is offered only when nothing uses it, and the list is made again right before each thing goes.
What runs, what belongs to a lab, what a waiting lab or an unfinished task still names, and every volume is shown with
the reason and stays. Docker is never told to use force, so it refuses by itself what came into use in between.
"""

import datetime
import hashlib
import json
import logging
import os
import pathlib
import re
import threading
import time
import uuid
from urllib.parse import quote

import docker_console
import hotops
import lifecycle
import maintenance
import telemetry

# For the size of a container Docker walks through all of its files, so sizes are kept for a while.
TTL = 900
MEASURING = threading.Lock()
TRIED = [0]
# So many lines are listed at most, the largest first.
MOST = 300
OFF = {"created", "exited", "dead"}
# What a merge, a split or a change left behind: the containers of before, with the number of the task.
BEFORE = re.compile(r"(.+)-(merge|rollback)-([0-9a-f]{12})")
# The console's own second name for an image, and its copy of a container before a change.
ALIAS = "labharbor-base:"
COPY = re.compile(r"labharbor-snapshot:([0-9a-f]{12})(-\d+)?")
# Tasks that make or replace containers. While one of these did not end, all that carries the lab's name stays.
MAKING = {"account", "environment", "gpu", "layout", "provision"}
ENDED = {"complete", "failed", "rolled_back"}


# ---------------------------------------------------------------- asking Docker
def ask(method, path, timeout=20):
    """(status, answer) of one request. That Docker refuses something is no error here."""
    connection = maintenance.EngineConnection("localhost", timeout=timeout)
    try:
        connection.request(method, path)
        response = connection.getresponse()
        raw = response.read()
        return response.status, json.loads(raw) if raw else {}
    finally:
        connection.close()


def read(path, timeout=20):
    status, answer = ask("GET", path, timeout)
    if status != 200:
        raise ValueError("Docker에서 목록을 읽지 못했습니다.")
    return answer


def version():
    """The way of asking that every Docker from 25 on understands. Later ones name the sizes differently."""
    newest = read("/version")["ApiVersion"]
    return "/v" + min(newest, "1.44", key=lambda text: [int(n) for n in text.split(".")])


def look():
    """What Docker holds now. The sizes of containers and volumes take longer: they come from measure()."""
    api = version()
    found = read(api + "/system/df?type=image&type=build-cache", 60)
    images = {image["Id"]: image for image in found.get("Images") or []}
    for more in hotops.inspect_all(images, "image"):
        images[more["Id"]].update(parent=more.get("Parent"), tagged=(more.get("Metadata") or {}).get("LastTagTime"))
    return dict(
        api=api,
        containers=containers(),
        images=list(images.values()),
        layers=found.get("LayersSize") or 0,
        cache=found.get("BuildCache") or [],
        networks=read(api + "/networks"),
        volumes=read(api + "/volumes").get("Volumes") or [],
        sizes=sizes(),
    )


def containers():
    return hotops.inspect_all(hotops.run("docker", "ps", "-aq", "--no-trunc").split())


# ---------------------------------------------------------------- sizes that take long
def sizes_file():
    folder = hotops.STATE / "usage"
    folder.mkdir(mode=0o700, exist_ok=True)
    return folder / "docker.json"


def sizes():
    try:
        return json.loads(sizes_file().read_text())
    except (OSError, ValueError):
        return dict(time=0, containers={}, volumes={})


def measure(now):
    """Measures in the background when sizes are old or one is missing. True while that goes on."""
    known = now["sizes"]
    whole = all(c["Id"] in known["containers"] for c in now["containers"]) and all(v["Name"] in known["volumes"] for v in now["volumes"])
    if whole and time.time() - known["time"] < TTL:
        return False
    if time.time() - TRIED[0] < 60 or not MEASURING.acquire(blocking=False):
        return MEASURING.locked()
    TRIED[0] = time.time()

    def worker():
        try:
            found = read(now["api"] + "/system/df?type=container&type=volume", 900)
            result = dict(
                time=time.time(),
                containers={c["Id"]: c.get("SizeRw") or 0 for c in found.get("Containers") or []},
                volumes={v["Name"]: max(0, (v.get("UsageData") or {}).get("Size") or 0) for v in found.get("Volumes") or []},
            )
            hotops.save(sizes_file(), result)
        except Exception:
            logging.exception("Measuring what Docker keeps failed")
        finally:
            MEASURING.release()

    threading.Thread(target=worker, daemon=True).start()
    return True


def size_of(container, known):
    """Its own files and what it printed. None while the files are not measured."""
    files = known["containers"].get(container["Id"])
    if files is None:
        return None
    log = pathlib.Path(container.get("LogPath") or "")
    try:
        return files + sum(part.stat().st_size for part in log.parent.glob(log.name + "*")) if log.name else files
    except OSError:
        return files


# ---------------------------------------------------------------- what is still needed
def saved(path):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {}


def needed(config):
    """{name or number: why} of all that is started again after a restart or that a waiting lab is made from."""
    held = {}
    try:
        for path in (hotops.STATE / "recovery").glob("*.json"):
            for one in saved(path).get("containers") or []:
                held.update(dict.fromkeys([one.get("name"), one.get("image"), *(one.get("bridges") or [])], "recovery"))
        for path in (hotops.STATE / "changes").glob("*-recovery.json"):
            held[saved(path).get("container")] = "recovery"
        for path in lifecycle.PLANS.glob("*.json"):
            plan = saved(path)
            made = ["lh-%s-%s" % (plan.get("id"), plan.get("user")), "lh-net-%s" % plan.get("uid")]
            held.update(dict.fromkeys([*made, *(plan.get(key) for key in ("source_image", "source_image_id", "official_image", "official_image_id"))], "plan"))
    except (OSError, ValueError):
        # Without knowing what is still needed, nothing can be offered.
        raise ValueError("관리 기록을 읽지 못해 정리할 항목을 정할 수 없습니다.") from None
    if any(spec.get("sandbox") for spec in config["labs"].values()):
        held[config.get("sandbox_image")] = "recovery"
    held.pop(None, None)
    return held


def tasks():
    """What was written down about every task, by its number."""
    found = {}
    for folder in ("maintenance", "jobs"):
        for path in (hotops.STATE / folder).glob("*.json"):
            try:
                found[path.stem] = saved(path)
            except (OSError, ValueError):
                found[path.stem] = {}
    return found


def unfinished(notes):
    """The labs with a task that was cut off or must be looked at. What it made or put aside may be all there is."""
    return {note.get("lab") for note in notes.values() if note.get("state") not in ENDED and note.get("kind", "gpu") in MAKING}


def in_the_way(container, note, config, running):
    """Why a container of before must stay. "" when its task ended well, names it, and the lab runs without it."""
    retained = note.get("retained") or []
    names = [retained] if isinstance(retained, str) else retained
    numbers = [(note.get("original") or {}).get("Id"), *(change.get("original") for change in note.get("changes") or [])]
    if note.get("state") != "complete" or not (container["Name"].lstrip("/") in names or container["Id"] in numbers):
        return "unsure"
    spec = config["labs"].get(note.get("lab"))
    return "lab_off" if spec and not {hotops.name(spec, user) for user in spec["users"]} <= running else ""


# ---------------------------------------------------------------- the list
def moment(text):
    """Docker's "2026-12-24T05:02:11.123Z" in seconds, None for what never happened."""
    found = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d+)?(Z|[+-]\d\d:\d\d)$", text or "")
    if not found or found[1] < "1971":
        return None
    return int(datetime.datetime.fromisoformat(found[1] + found[2].replace("Z", "+00:00")).timestamp())


def container_rows(found, known, config, held):
    labs, notes = docker_console.registered(config), tasks()
    open_labs = unfinished(notes)
    running = {c["Name"].lstrip("/") for c in found if c["State"]["Running"]}
    rows, together = [], {}
    for c in found:
        name, state = c["Name"].lstrip("/"), c["State"]["Status"]
        before, way = BEFORE.fullmatch(name), ""
        lab = labs.get(name)
        if lab:
            why = "lab"
        elif name in held:
            why = held[name]
        elif state not in OFF:
            why = "running"
        elif before:
            note = notes.get(before[3], {})
            lab, why = note.get("lab"), in_the_way(c, note, config, running)
            way = "merge" if before[2] == "merge" else "split" if note.get("kind") == "layout" else "change"
        else:
            lab = (c["Config"].get("Labels") or {}).get("labharbor.lab")
            why = "unsure" if lab in open_labs and lab else ""
        row = dict(
            kind="container",
            ids=[c["Id"]],
            names=[name],
            lab=lab,
            why=why,
            way=way,
            state=state,
            image=c["Config"]["Image"],
            at=moment(c["State"].get("FinishedAt")) or moment(c["Created"]),
            bytes=size_of(c, known),
        )
        # What one task put aside belongs together: one of them alone is no way back.
        first = together.setdefault((before[3], why), row) if way else row
        if first is row:
            rows.append(row)
        else:
            first["ids"].append(c["Id"])
            first["names"].append(name)
            first["bytes"] = None if None in (first["bytes"], row["bytes"]) else first["bytes"] + row["bytes"]
    return rows


def by_name(users):
    """The names of the containers that use something, first those that run."""
    return [c["Name"].lstrip("/") for c in sorted(users, key=lambda c: (c["State"]["Status"] in OFF, c["Name"]))]


def image_rows(now, held):
    notes, bases, users = tasks(), {image.get("parent") for image in now["images"]}, {}
    for c in now["containers"]:
        users.setdefault(c["Image"], []).append(c)
    rows = []
    for image in now["images"]:
        tags = [tag for tag in image.get("RepoTags") or [] if "<none>" not in tag]
        names = [tag for tag in tags if not tag.startswith(ALIAS)]
        # An older version has lost its name, but the place it came from is still known.
        places = [text.partition("@")[0] for text in image.get("RepoDigests") or [] if "<none>" not in text]
        copies = [part[1] for part in map(COPY.fullmatch, tags) if part]
        by = users.get(image["Id"], [])
        if by:
            why = "used"
        elif image["Id"] in bases:
            why = "base"
        elif any(notes.get(number, {}).get("state") not in ("complete", "rolled_back") for number in copies):
            why = "unsure"
        else:
            why = next((held[text] for text in (image["Id"], *tags) if text in held), "")
        rows.append(
            dict(
                kind="image",
                ids=[image["Id"]],
                names=names or places[:1],
                named=bool(names),
                copy=bool(copies),
                # What came from somewhere can be received again. What was made here cannot.
                pulled=bool(places),
                why=why,
                by=by_name(by),
                off=all(c["State"]["Status"] in OFF for c in by),
                # The day it came to this server, or the day it was made when that is not known.
                at=moment(image.get("tagged")) or image.get("Created"),
                received=bool(places and moment(image.get("tagged"))),
                # What really becomes free: other images go on using the layers they share.
                bytes=max(0, image["Size"] - max(0, image.get("SharedSize") or 0)),
                whole=image["Size"],
            )
        )
    return rows


def network_rows(now, held):
    """Networks that no container has. One that is off counts as well: without its network it could not start again."""
    used = set(held)
    for c in now["containers"]:
        used.add(c["HostConfig"].get("NetworkMode"))
        for name, end in (c["NetworkSettings"].get("Networks") or {}).items():
            used.update((name, (end or {}).get("NetworkID")))
    free = [
        n
        for n in now["networks"]
        if n["Driver"] == "bridge"
        and n["Name"] != "bridge"
        and not n.get("Ingress")
        and not used & {n["Id"], n["Name"], (n.get("Options") or {}).get("com.docker.network.bridge.name")}
    ]
    return [dict(kind="network", ids=[n["Id"] for n in free], names=[n["Name"] for n in free], why="", at=None, bytes=0)] if free else []


def volume_rows(now):
    users = {}
    for c in now["containers"]:
        for mount in c.get("Mounts") or []:
            if mount.get("Type") == "volume":
                users.setdefault(mount.get("Name"), []).append(c)
    return [
        dict(
            kind="volume",
            ids=[volume["Name"]],
            names=[volume["Name"]],
            why="data",
            by=by_name(users.get(volume["Name"], [])),
            at=moment(volume.get("CreatedAt")),
            bytes=now["sizes"]["volumes"].get(volume["Name"]),
        )
        for volume in now["volumes"]
    ]


def own_cache(now):
    """What earlier builds left. The parts that belong to an image are counted there."""
    return [part for part in now["cache"] if not part.get("Shared")]


def cache_rows(now):
    free = [part for part in own_cache(now) if not part.get("InUse")]
    last = [moment(part.get("LastUsedAt") or part.get("CreatedAt")) or 0 for part in free]
    return [dict(kind="cache", ids=["cache"], names=[], why="", at=max(last) or None, bytes=sum(part["Size"] for part in free))] if free else []


def key_of(numbers):
    """A short name for exactly these things. With one more or one less it is another line."""
    return hashlib.sha256("\n".join(sorted(numbers)).encode()).hexdigest()[:8]


def finished(rows, config):
    for row in rows:
        row["key"] = key_of(row["ids"])
        # Without a single GPU in the policy this console only watches the server.
        if not config["write_gpus"]:
            row["why"] = row["why"] or "policy"
        if len(row["ids"]) > 1:
            row["names"], row["ids"] = map(list, zip(*sorted(zip(row["names"], row["ids"]))))
        else:
            row["names"].sort()
        if row.get("lab"):
            row["title"] = config["labs"].get(row["lab"], {}).get("title") or row["lab"]
    return rows


def listing(now):
    config = hotops.cfg()
    held = needed(config)
    rows = container_rows(now["containers"], now["sizes"], config, held)
    return finished(rows + image_rows(now, held) + cache_rows(now) + network_rows(now, held) + volume_rows(now), config)


def line_of(number):
    """The line in which one container stands, for its own page."""
    config = hotops.cfg()
    return next((row for row in finished(container_rows(containers(), sizes(), config, needed(config)), config) if number in row["ids"]), None)


# ---------------------------------------------------------------- the page
def disk():
    """The disk on which Docker keeps its files. The disks of the labs lie elsewhere."""
    root = read("/info")["DockerRootDir"]
    st = os.statvfs(root)
    return dict(
        path=root,
        system=os.stat(root).st_dev == os.stat("/").st_dev,
        total=st.f_blocks * st.f_frsize,
        used=(st.f_blocks - st.f_bfree) * st.f_frsize,
    )


def going_on():
    """The clean-up that runs now, whoever started it."""
    if not hotops.JOB_LOCK.locked() and not hotops.management_busy():
        return None
    for path in sorted((hotops.STATE / "jobs").glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:20]:
        try:
            job = saved(path)
        except (OSError, ValueError):
            continue
        if job.get("kind") == "cleanup" and job.get("state") in ("queued", "running"):
            return job
    return None


def view():
    """All of it for the page. While things are removed Docker answers late, so then only how far that is."""
    job = going_on()
    if job:
        return dict(job=job)
    now = look()
    measuring, known = measure(now), now["sizes"]
    rows = sorted(listing(now), key=lambda row: -(row["bytes"] or 0))
    parts = dict(
        image=now["layers"],
        container=sum(size_of(c, known) or 0 for c in now["containers"]),
        volume=sum(known["volumes"].get(volume["Name"], 0) for volume in now["volumes"]),
        cache=sum(part["Size"] for part in own_cache(now)),
    )
    free, stay = [row for row in rows if not row["why"]], [row for row in rows if row["why"]]
    return dict(
        disk=disk(),
        limit=telemetry.settings()["disk"],  # from this share on the disk counts as nearly full
        parts=[dict(kind=kind, bytes=whole, free=sum(row["bytes"] or 0 for row in free if row["kind"] == kind)) for kind, whole in parts.items()],
        rows=free[:MOST] + stay[:MOST],
        counts=dict(free=len(free), stay=len(stay)),
        measured=known["time"] or None,
        measuring=measuring,
    )


# ---------------------------------------------------------------- removing
ORDER = ["container", "image", "network", "cache"]


def submit(req):
    asked = list(dict.fromkeys(filter(None, str(req.get("picks") or "").split("."))))
    if not asked:
        raise ValueError("삭제할 항목을 선택하세요.")
    if req.get("ack_delete") != "yes":
        raise ValueError("삭제할 항목을 확인해야 합니다.")
    if not hotops.JOB_LOCK.acquire(blocking=False):
        raise ValueError("다른 관리 작업이 진행 중입니다.")
    try:
        offered = {row["key"]: row for row in listing(look()) if not row["why"]}
        if not offered.keys() >= set(asked):
            raise ValueError("목록이 바뀌었습니다. 다시 확인한 뒤 삭제하세요.")
        job = dict(
            id=uuid.uuid4().hex[:12],
            lab=None,
            kind="cleanup",
            state="queued",
            time=time.strftime("%Y-%m-%d %H:%M:%S"),
            message="정리 준비 중",
            total=len(asked),
            done=0,
            removed=[],
            left=[],
            freed=0,
        )
        (hotops.STATE / "jobs").mkdir(exist_ok=True)
        hotops.save(hotops.STATE / "jobs" / (job["id"] + ".json"), job)
        chosen = sorted((offered[key] for key in asked), key=lambda row: ORDER.index(row["kind"]))
        threading.Thread(target=worker, args=(job, chosen), daemon=True).start()
    except Exception:
        hotops.JOB_LOCK.release()
        raise
    return {"message": "정리를 시작했습니다."}


def worker(job, chosen):
    path = hotops.STATE / "jobs" / (job["id"] + ".json")
    try:
        job.update(state="running", message="정리 중")
        hotops.save(path, job)
        for row in chosen:
            lines = {}
            for names, went, freed in remove(row):
                where = "removed" if went else "left"
                if where not in lines:
                    lines[where] = dict(kind=row["kind"], names=[])
                    job[where].append(lines[where])
                lines[where]["names"] += names
                job["freed"] += freed
                hotops.save(path, job)
            job["done"] += 1
            hotops.save(path, job)
        job.update(state="complete", message="정리 완료")
    except Exception as error:
        logging.exception("Cleaning up failed")
        job.update(state="failed", message=str(error) if isinstance(error, ValueError) else "정리가 중단되었습니다. 남은 항목은 그대로입니다.")
    finally:
        try:
            hotops.save(path, job)
        finally:
            hotops.JOB_LOCK.release()


def remove(row):
    """Removes a line thing by thing: (names, whether it went, bytes that became free) of each."""
    now, kind = look(), row["kind"]
    api, there = now["api"], {thing["Id"]: thing for key in ("containers", "images", "networks") for thing in now[key]}
    # Time has passed since the choice. Only what the list still offers may go.
    offered = {number: line for line in listing(now) if not line["why"] for number in line["ids"]}
    taken = {number for number in row["ids"] if number in there and number not in offered}
    if kind == "image":
        freed = None if taken else remove_image(row["ids"][0], now)
        yield row["names"] or [row["ids"][0].rpartition(":")[2][:12]], freed is not None, freed or 0
    elif kind == "cache":
        status, _ = ask("POST", api + "/build/prune?all=1", 3600)
        if status != 200:
            raise ValueError("Docker가 삭제하지 못했습니다. 서버 로그를 확인하세요.")
        # Docker's own figure counts the parts too that images go on using.
        yield [], True, offered["cache"]["bytes"] if "cache" in offered else 0
    else:
        # Networks stand alone. What one task put aside is a way back only as a whole. v=0: volumes hold data and stay.
        path, how = ("/containers/", "?force=0&v=0") if kind == "container" else ("/networks/", "")
        kept = taken if kind == "network" else set(row["ids"] if taken else [])
        for number, name in zip(row["ids"], row["names"]):
            went = number not in kept and gone(api + path + number + how)
            yield [name], went, size_of(there[number], now["sizes"]) or 0 if went and kind == "container" and number in there else 0


def gone(path):
    """Removes one thing. False when Docker refuses. What somebody else has removed already is gone, too."""
    status, answer = ask("DELETE", path, 3600)
    if status in (200, 204, 404):
        return True
    logging.warning("Docker did not remove %s: %s %s", path, status, answer)
    if status in (403, 409):
        return False
    raise ValueError("Docker가 삭제하지 못했습니다. 서버 로그를 확인하세요.")


def remove_image(number, now):
    """An image goes with its last name. By its number Docker would need force as soon as it has several."""
    api, held = now["api"], needed(hotops.cfg())
    above, parents = number, {image["Id"]: image.get("parent") for image in now["images"]}
    line = []
    while above := parents.get(above):
        line.append(above)
    # The nameless images it was made from go along, unless one of them is still needed.
    how = "?force=0&noprune=" + ("1" if set(line) & set(held) else "0")
    for _ in range(100):
        found = hotops.inspect_all([number], "image")
        if not found:
            return max(0, now["layers"] - (read(api + "/system/df?type=image", 60).get("LayersSize") or 0))
        names = [name for key in ("RepoTags", "RepoDigests") for name in found[0].get(key) or [] if "<none>" not in name]
        if not gone(api + "/images/" + quote(names[0] if names else number, safe="") + how):
            return None
    return None
