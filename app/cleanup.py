"""Docker's share of the server's disk, and removing what nobody needs any more.

One list decides. A thing is offered only when nothing uses it, and the list is made again right before each thing goes.
What runs, what belongs to a lab, what a waiting lab or an unfinished task still names, and every volume is shown with
the reason and stays. Docker is never told to use force, so it refuses by itself what came into use in between.
"""

import datetime
import errno
import hashlib
import json
import logging
import os
import pathlib
import re
import threading
import time
import uuid
from urllib.parse import quote, urlencode

import docker_console
import hotops
import lifecycle
import maintenance
import telemetry

# For the size of a container Docker walks through all of its files, so sizes are kept for a while. After a try that
# came to nothing the next one waits, too. MEASURED holds them for a disk that is too full to take the file.
TTL, PAUSE = 900, 300
MEASURING = threading.Lock()
TRIED, MEASURED = [0], [None]
# Docker's folder, and when it was asked for.
ROOT = [None, 0]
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
    except json.JSONDecodeError:
        return response.status, dict(message=raw.decode("utf8", "replace"))
    finally:
        connection.close()


class Refused(ValueError):
    """Docker could not remove something. `said` has its own words, for the record."""

    def __init__(self, status, answer):
        super().__init__("Docker가 삭제하지 못했습니다.")
        self.said = str(answer.get("message") or status)


def read(path, timeout=20):
    try:
        status, answer = ask("GET", path, timeout)
    except OSError as error:
        raise ValueError("Docker에서 목록을 읽지 못했습니다.") from error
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
        images[more["Id"]].update(tagged=(more.get("Metadata") or {}).get("LastTagTime"))
    return dict(
        api=api,
        containers=containers(),
        images=list(images.values()),
        # Only this list has the nameless steps between two images, too.
        parents={image["Id"]: image.get("ParentId") for image in read(api + "/images/json?all=1", 60)},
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
        known = json.loads(sizes_file().read_text())
    except (OSError, ValueError):
        known = dict(time=0, containers={}, volumes={})
    return max(MEASURED[0] or known, known, key=lambda one: one["time"])


def keep(known):
    """Writes the sizes down. A disk that is too full to take them must not hide them: this process knows them still."""
    MEASURED[0] = known
    try:
        hotops.save(sizes_file(), known)
    except OSError:
        logging.exception("The sizes of what Docker keeps could not be written down")


def stop_of(container):
    """When it was stopped, "" while it is not. From then on its files stay as they are until somebody starts it."""
    return container["State"].get("FinishedAt") or "" if container["State"]["Status"] in OFF else ""


def unmeasured(container, known):
    """Whether its size is not known, or is from before it was stopped: until then it may have written more."""
    stopped = known["containers"].get(container["Id"], (None, None))[1]
    return stopped is None or stop_of(container) not in ("", stopped)


def alone(container):
    """[size, stop] of this one, measured right now. For one alone Docker need not walk through the files of all."""
    size = None
    try:
        status, found = ask("GET", "%s/containers/%s/json?size=1" % (version(), container["Id"]), 900)
        size = (found.get("SizeRw") or 0) if status == 200 else None
    except (OSError, ValueError) as error:
        logging.warning("Docker did not tell the size of a container: %s", error)
    return [size, stop_of(container)]


def everything(now):
    """Has Docker walk through the files of all containers and volumes."""
    found = read(now["api"] + "/system/df?type=container&type=volume", 900)
    stops = {c["Id"]: stop_of(c) for c in now["containers"]}
    # Docker says nothing about volumes that lie elsewhere. They are not asked for again and again.
    volumes = {v["Name"]: None for v in now["volumes"]}
    for v in found.get("Volumes") or []:
        size = (v.get("UsageData") or {}).get("Size")
        volumes[v["Name"]] = size if (size or 0) >= 0 else None
    keep(dict(time=time.time(), containers={c["Id"]: [c.get("SizeRw") or 0, stops.get(c["Id"], "")] for c in found.get("Containers") or []}, volumes=volumes))


def these(some):
    """Has these containers measured, one after the other."""
    for one in some:
        size = alone(one)
        known = sizes()
        keep(dict(known, containers=dict(known["containers"], **{one["Id"]: size})))


def behind(work, *what):
    """Measures in the background, so that no page waits for it. None while another measurement goes on."""
    if not MEASURING.acquire(blocking=False):
        return None

    def worker():
        try:
            work(*what)
        except Exception:
            logging.exception("Measuring what Docker keeps failed")
        finally:
            MEASURING.release()

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    return thread


def measure(now):
    """Measures in the background when the sizes are old or miss a container. True while that goes on."""
    known, clock = now["sizes"], time.time()
    old = clock - known["time"] >= TTL
    fresh = [c for c in now["containers"] if unmeasured(c, known)]
    if not old and not fresh:
        return False
    if old and clock - TRIED[0] < PAUSE:
        return MEASURING.locked()
    if (behind(everything, now) if old else behind(these, fresh)) and old:
        TRIED[0] = clock
    return True


def size_of(container, known):
    """Its own files and what it printed. None while the files are not measured."""
    files = None if unmeasured(container, known) else known["containers"][container["Id"]][0]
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
    """What was written down about every task, by its number. Changes of GPUs and backups are written down without a kind."""
    found = {}
    for folder, kind in (("maintenance", "gpu"), ("jobs", "backup")):
        for path in (hotops.STATE / folder).glob("*.json"):
            try:
                found[path.stem] = dict(dict(kind=kind), **saved(path))
            except (OSError, ValueError):
                found[path.stem] = {}
    return found


def unfinished(notes):
    """The labs with a task that was cut off or must be looked at. What it made or put aside may be all there is."""
    return {note.get("lab") for note in notes.values() if note.get("state") not in ENDED and note.get("kind") in MAKING} - {None}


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


def lab_of(container, labs):
    """The lab a container was made for, or whose files it holds."""
    made = (container["Config"].get("Labels") or {}).get("labharbor.lab")
    places = [pathlib.PurePosixPath(mount.get("Source") or "/") for mount in container.get("Mounts") or []]
    return made or next((lab for lab, spec in labs.items() if spec.get("storage") and any(place.is_relative_to(spec["storage"]) for place in places)), None)


def container_rows(found, known, config, held):
    labs, notes = docker_console.registered(config), tasks()
    open_labs = unfinished(notes)
    names = {c["Name"].lstrip("/") for c in found}
    running = {c["Name"].lstrip("/") for c in found if c["State"]["Running"]}
    # Where the container of a lab is not there under its name, somebody may have renamed it on the server.
    lost = {lab for name, lab in labs.items() if name not in names}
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
            lab = lab_of(c, config["labs"])
            why = "unsure" if lab in open_labs else "lost" if lab in lost else ""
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


def full_name(image):
    """An image's name as Docker lists it: "python" stands for "python:latest"."""
    short = re.sub(r"^(docker\.io/)?(library/)?", "", image)
    return short if re.search(r"[:@][^/]*$", short) else short + ":latest"


def image_rows(now, held, labs):
    notes, bases, users = tasks(), set(now["parents"].values()), {}
    for c in now["containers"]:
        names = {c["Image"]}
        # A newer version may have taken the name since. The console still looks a lab's image up by it. An environment
        # chosen here has no name, only the number: then both are the same.
        if c["Name"].lstrip("/") in labs:
            names.add(full_name(c["Config"]["Image"]))
        for text in names:
            users.setdefault(text, []).append(c)
    rows = []
    for image in now["images"]:
        tags = [tag for tag in image.get("RepoTags") or [] if "<none>" not in tag]
        names = [tag for tag in tags if not tag.startswith(ALIAS)]
        # An older version has lost its name, but the place it came from is still known.
        places = [text.partition("@")[0] for text in image.get("RepoDigests") or [] if "<none>" not in text]
        copies = [part[1] for part in map(COPY.fullmatch, tags) if part]
        by = next((users[text] for text in (image["Id"], *tags) if text in users), [])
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
                lab=next((notes[number].get("lab") for number in copies if number in notes), None),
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
        # One container can have the same volume at several places.
        for name in {mount.get("Name") for mount in c.get("Mounts") or [] if mount.get("Type") == "volume"}:
            users.setdefault(name, []).append(c)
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
    # The labs that the policy keeps from changes: one of several GPUs is enough, as for all other work on a lab.
    allowed = set(config["write_gpus"])
    protected = {lab for lab, spec in config["labs"].items() if lab not in config["write_labs"] or not allowed.issuperset(spec.get("gpus", [spec["gpu"]]))}
    for row in rows:
        row["key"] = key_of(row["ids"])
        # Without a single GPU in the policy this console only watches the server.
        if not config["write_gpus"]:
            row["why"] = row["why"] or "policy"
        elif row.get("lab") in protected:
            row["why"] = row["why"] or "protected"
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
    rows = container_rows(now["containers"], now["sizes"], config, held) + image_rows(now, held, docker_console.registered(config))
    return finished(rows + cache_rows(now) + network_rows(now, held) + volume_rows(now), config)


def line_of(number):
    """The line in which one container stands, for its own page. That page opens too when a record cannot be read."""
    config = hotops.cfg()
    try:
        held = needed(config)
    except ValueError:
        return dict(why="unread", ids=[number])
    there, known = containers(), sizes()
    late = [c for c in there if c["Id"] == number and unmeasured(c, known)]
    measuring = late and behind(these, late)
    if measuring:
        # A small one is measured at once. For a large one the page does not wait: it does without the size this time.
        measuring.join(3)
        known = sizes()
    return next((row for row in finished(container_rows(there, known, config, held), config) if number in row["ids"]), None)


# ---------------------------------------------------------------- the page
def disk(wait=20):
    """The disk on which Docker keeps its files. The disks of the labs lie elsewhere."""
    # The folder changes only when Docker is set up anew, and a busy Docker tells it late: it is asked now and then.
    if not ROOT[0] or time.time() - ROOT[1] >= TTL:
        try:
            ROOT[0] = read("/info", wait)["DockerRootDir"]
        except (OSError, ValueError, LookupError):
            if not ROOT[0]:
                raise
        ROOT[1] = time.time()
    st = os.statvfs(ROOT[0])
    return dict(
        path=ROOT[0],
        system=os.stat(ROOT[0]).st_dev == os.stat("/").st_dev,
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
        volume=sum(known["volumes"].get(volume["Name"]) or 0 for volume in now["volumes"]),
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
        chosen = sorted((offered[key] for key in asked), key=lambda row: ORDER.index(row["kind"]))
        job = dict(
            id=uuid.uuid4().hex[:12],
            lab=None,
            kind="cleanup",
            state="queued",
            time=time.strftime("%Y-%m-%d %H:%M:%S"),
            message="정리 준비 중",
            total=sum(len(row["ids"]) for row in chosen),
            done=0,
            removed=[],
            left=[],
            freed=0,
        )
        write(job)
        threading.Thread(target=worker, args=(job, chosen), daemon=True).start()
    except Exception:
        hotops.JOB_LOCK.release()
        raise
    return {"message": "정리를 시작했습니다."}


def write(job):
    """The record of a clean-up. A disk without any room takes none, and that must not keep anybody from making room:
    then the record follows as soon as something has gone."""
    try:
        (hotops.STATE / "jobs").mkdir(exist_ok=True)
        hotops.save(hotops.STATE / "jobs" / (job["id"] + ".json"), job)
    except OSError as error:
        if error.errno not in (errno.ENOSPC, errno.EDQUOT):
            raise


def called(row):
    """The names of a line for the record. The build cache has none."""
    return row["names"] or [number.rpartition(":")[2][:12] for number in row["ids"] if row["kind"] == "image"]


def worker(job, chosen):
    waiting = [dict(kind=row["kind"], names=called(row)) for row in chosen]
    try:
        job.update(state="running", message="정리 중")
        write(job)
        for row in chosen:
            lines = {}
            for names, went, freed, said in remove(row):
                where = "removed" if went else "left"
                if where not in lines:
                    lines[where] = dict(kind=row["kind"], names=[])
                    job[where].append(lines[where])
                lines[where]["names"] += names
                if said:
                    lines[where]["said"] = said[:300]
                waiting[0]["names"] = [name for name in waiting[0]["names"] if name not in names]
                job["done"] += 1
                if freed is None:
                    job["more"] = True  # than `freed` says: the size of something was not to be had
                else:
                    job["freed"] += freed
                write(job)
            del waiting[0]
        job.update(state="complete", message="정리 완료")
    except Exception as error:
        logging.exception("Cleaning up failed")
        job.update(state="failed", message=str(error) if isinstance(error, ValueError) else "정리가 중단되었습니다. 남은 항목은 그대로입니다.")
        if isinstance(error, Refused):
            waiting[0]["said"] = error.said[:300]
        # The record names what was not reached any more, too.
        job["left"] += [line for line in waiting if line["names"] or line["kind"] == "cache"]
    finally:
        try:
            write(job)
        finally:
            hotops.JOB_LOCK.release()


def remove(row):
    """Removes a line thing by thing: (names, whether it went, bytes that became free, Docker's words if it refused) of
    each. The bytes are None if nobody knows how many they were."""
    now, kind = look(), row["kind"]
    api, there = now["api"], {thing["Id"]: thing for key in ("containers", "images", "networks") for thing in now[key]}
    # Time has passed since the choice. Only what the list still offers may go.
    offered = {number: line for line in listing(now) if not line["why"] for number in line["ids"]}
    taken = {number for number in row["ids"] if number in there and number not in offered}
    if kind == "image":
        yield called(row), *((False, 0, "") if taken else remove_image(row["ids"][0], now))
    elif kind == "cache":
        status, answer = ask("POST", api + "/build/prune?all=1", 3600)
        if status != 200:
            raise Refused(status, answer)
        # Docker's own figure counts the parts too that images go on using.
        yield [], True, offered["cache"]["bytes"] if "cache" in offered else 0, ""
    else:
        # Networks stand alone. What one task put aside is a way back only as a whole. v=0: volumes hold data and stay.
        path, how = ("/containers/", "?force=0&v=0") if kind == "container" else ("/networks/", "")
        kept = taken if kind == "network" else set(row["ids"] if taken else [])
        for number, name in zip(row["ids"], row["names"]):
            one, known, size = there.get(number), now["sizes"], 0
            if one and kind == "container" and number not in kept:
                size = size_of(one, dict(containers={number: alone(one)}) if unmeasured(one, known) else known)
            went, said = (False, "") if number in kept else delete(api + path + number + how)
            yield [name], went, size if went else 0, said


def delete(path):
    """Removes one thing: (whether it went, Docker's words if it refused). What somebody else has removed already is gone, too."""
    status, answer = ask("DELETE", path, 3600)
    if status in (200, 204, 404):
        return True, ""
    if status in (403, 409):
        return False, Refused(status, answer).said
    raise Refused(status, answer)


def remove_image(number, now):
    """An image goes with its last name: (whether it went, bytes that became free, Docker's words if it refused).
    By its number Docker would need force as soon as it has several."""
    api, held = now["api"], needed(hotops.cfg())
    above, line, cut, stays = number, set(), [], True
    while above := now["parents"].get(above):
        line.add(above)
    # The nameless images it was made from go along, unless one of them is still needed.
    how = "?force=0&noprune=" + ("1" if line & set(held) else "0")
    try:
        while True:
            found = hotops.inspect_all([number], "image")
            if not found:
                stays = False
                return True, max(0, now["layers"] - (read(api + "/system/df?type=image", 60).get("LayersSize") or 0)), ""
            names = [name for key in ("RepoTags", "RepoDigests") for name in found[0].get(key) or [] if "<none>" not in name]
            went, said = delete(api + "/images/" + quote(names[0] if names else number, safe="") + how)
            if not went or len(cut) > 200:
                return False, 0, said
            cut += names[:1]
    finally:
        # One that stays keeps the names it had: Docker may take them off before it refuses the image itself.
        for name in cut if stays else []:
            repo, _, tag = name.rpartition(":")
            if "@" not in name:
                ask("POST", "%s/images/%s/tag?%s" % (api, number, urlencode(dict(repo=repo, tag=tag))))
