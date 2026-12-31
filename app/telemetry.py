"""Minute-level infrastructure metrics; no command arguments or packet payloads."""

import collections, json, logging, math, os, pathlib, sqlite3, subprocess, threading, time
import container_accounts
import hotops
import gpu_usage
import history_store
import storage_usage
import traffic
import usage_log

# Heavy use of the network by a lab is noted once, and again only after it was quiet for so many minutes. A disk is
# noted once, too, and again only after its use was so many points below the limit: files come and go on it.
QUIET_MINUTES, SLACK = 10, 2
# What an alert is measured against is part of its sample. These are the limits from before they could be set, and
# neither the samples nor the alerts of that time name them.
OLD_LIMITS = dict(disk=90, network=50, network_minutes=3)
KNOWN = dict(history_store.DEFAULT)


def database():
    p = hotops.STATE / "telemetry.sqlite3"
    c = sqlite3.connect(p, timeout=3)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute(
        "CREATE TABLE IF NOT EXISTS samples(ts INTEGER PRIMARY KEY, payload TEXT NOT NULL)"
    )
    c.execute(
        "CREATE TABLE IF NOT EXISTS events(ts INTEGER, subject TEXT, kind TEXT, detail TEXT)"
    )
    p.chmod(0o600)
    return c


def settings():
    """What is set about measuring and keeping. While that cannot be read, what was known last holds."""
    try:
        with database() as c:
            KNOWN.update(history_store.settings(c))
    except (sqlite3.Error, OSError) as error:
        logging.warning("The settings of the records could not be read: %s", error)
    return dict(KNOWN)


def docker_disk():
    """The disk that holds the images and containers. When it is full, nothing new can be made or written there."""
    try:
        return __import__("cleanup").disk(2)
    except (OSError, ValueError, LookupError):
        return None


def network(pid):
    values = dict(rx=0, tx=0, rx_packets=0, tx_packets=0, drops=0, errors=0)
    try:
        for line in (
            pathlib.Path(f"/proc/{int(pid)}/net/dev").read_text().splitlines()[2:]
        ):
            name, raw = line.split(":", 1)
            if name.strip() == "lo":
                continue
            x = [int(v) for v in raw.split()]
            for k, v in zip(
                values, [x[0], x[8], x[1], x[9], x[3] + x[11], x[2] + x[10]]
            ):
                values[k] += v
        return values
    except (OSError, ValueError):
        return None


connections = traffic.Watch(network)


def cgroup(pid, proc="/proc", root="/sys/fs/cgroup"):
    """Memory in use and disk read/write bytes of a container.

    Files it read earlier stay cached until something else needs the memory.
    docker stats still counts most of that cache; here it is left out, which
    matches the server total (MemTotal - MemAvailable). `programs` is the part
    held by processes. Reads cgroup v2 files of the container's init process;
    returns None on hosts or containers where they are not available.
    """
    try:
        lines = (pathlib.Path(proc) / str(int(pid)) / "cgroup").read_text().splitlines()
        relative = next(l.split(":", 2)[2] for l in lines if l.startswith("0::")).strip()
        if ".." in relative or relative in ("", "/"):
            return None
        base = pathlib.Path(root) / relative.lstrip("/")
        stat = dict(
            l.split() for l in (base / "memory.stat").read_text().splitlines() if len(l.split()) == 2
        )
        current = int((base / "memory.current").read_text())
        read = write = 0
        for row in (base / "io.stat").read_text().splitlines():
            for field in row.split()[1:]:
                key, _, value = field.partition("=")
                if key == "rbytes":
                    read += int(value)
                elif key == "wbytes":
                    write += int(value)
        total = lambda *names: sum(int(stat.get(name, 0)) for name in names)
        return dict(
            memory=max(0, current - total("inactive_file", "active_file", "slab_reclaimable")),
            programs=total("anon", "shmem"),
            read=read,
            write=write,
        )
    except (OSError, ValueError, StopIteration):
        return None


def memory_text(used, docker):
    """docker stats text '566.7GiB / 2TiB' with its used part replaced."""
    units = ["B", "KiB", "MiB", "GiB", "TiB"]
    while used >= 1024 and len(units) > 1:
        used /= 1024
        units.pop(0)
    limit = (docker or "").partition("/")[2].strip()
    return "%.4g%s" % (used, units[0]) + (" / " + limit if limit else "")


def member_memory(container, identity, users, programs, proc="/proc"):
    """Memory held by each login user's own processes in one shared container.

    A process forked from another reports the memory they still share as its own,
    so adding a user's processes up can give several times what the container
    holds. The real amount lies between the largest process and that sum;
    `programs`, the container's own total, tells how far in between.
    """
    try:
        # Docker needs the PID column to find the container's processes.
        raw = hotops.run("nice", "-n", "19", "docker", "top", container, "-eo", "pid", timeout=5)
    except (subprocess.SubprocessError, OSError):
        return {}
    summed, largest = collections.Counter(), collections.Counter()
    for pid in raw.split()[1:]:
        owner = gpu_usage.identity(pid, pathlib.Path(proc))
        if not owner or owner[0] != identity:
            continue
        try:
            lines = (pathlib.Path(proc) / pid / "status").read_text().splitlines()
            held = sum(int(l.split()[1]) * 1024 for l in lines if l.startswith(("RssAnon:", "RssShmem:")))
        except (OSError, ValueError, IndexError):
            continue
        summed[owner[1]] += held
        largest[owner[1]] = max(largest[owner[1]], held)
    if not summed:
        return {}
    most, least = sum(summed.values()), sum(largest.values())
    separate = min(1, max(0, programs - least) / (most - least)) if most > least else 1
    return {
        u["name"]: round(largest[u["uid"]] + (summed[u["uid"]] - largest[u["uid"]]) * separate)
        for u in users
        if isinstance(u.get("uid"), int) and u["uid"] > 0
    }


def with_rates(used, before, now, dt, whole):
    """What an account's connections carried so far, and a second since the sample before.

    A look can have come late. No account moved more than its container did meanwhile, `whole` a second."""
    if used and dt > 0:
        if (now - dt) * 1000 <= used["since"] <= now * 1000:  # All of it was counted after that sample.
            before = dict(used, rx=0, tx=0)
        if before and used["since"] == before["since"]:
            used["rates"] = {k: min(max(0, used[k] - before[k]) / dt, (whole or {}).get(k, math.inf)) for k in ("rx", "tx")}
    return used


def sample(previous=None, processes=None):
    config = hotops.cfg()
    known = settings()
    accounts = []
    shared_totals = {}
    programs = {}
    processes = processes if processes is not None else {}
    names = sorted({hotops.name(s, u) for s in config["labs"].values() for u in s["users"]})
    objects = hotops.inspect_all(hotops.run("docker", "ps", "-aq", timeout=10).split(), timeout=15)
    lookup = {o["Name"].lstrip("/"): o for o in objects}
    running = [n for n in names if n in lookup and lookup[n]["State"]["Running"]]
    # All counters are read at one moment, the time of the sample. What docker needs longer for comes after them.
    now = int(time.time())
    counted = {
        n: (network(pid), cgroup(pid), connections.read(lookup[n]["Id"], pid))
        for n, pid in ((n, lookup[n]["State"]["Pid"]) for n in running)
    }
    stats = {}
    if running:
        raw = hotops.run(
            "nice",
            "-n",
            "19",
            "docker",
            "stats",
            "--no-stream",
            "--format",
            "{{json .}}",
            *running,
            timeout=20,
        )
        stats = {x["Name"]: x for x in (json.loads(line) for line in raw.splitlines())}
    prior = {a["container"]: a for a in (previous or {}).get("accounts", [])}
    prior.update({a["container"]: a for a in (previous or {}).get("shared_totals", {}).values()})
    earlier = {(a["lab"], a["user"]): a.get("sockets") for a in (previous or {}).get("accounts", [])}
    dt = now - (previous or {}).get("ts", now)
    followed = {}
    for lab, s in config["labs"].items():
        for u in s["users"]:
            name = hotops.name(s, u)
            o = lookup.get(name)
            running = bool(o and o["State"]["Running"])
            a = dict(
                lab=lab,
                user=u["name"],
                container=name,
                running=running,
                identity=o["Id"] if o else "",
                started=o["State"]["StartedAt"] if o else "",
                cpu=None,
                memory=None,
                memory_used=None,
                io=None,
                block_io=None,
                network=None,
                rates=None,
                processes=[],
            )
            if running:
                st = stats.get(name, {})
                try:
                    a["cpu"] = float(st.get("CPUPerc", "").rstrip("%"))
                except ValueError:
                    pass
                a["memory"] = st.get("MemUsage")
                a["block_io"] = st.get("BlockIO")
                a["network"], exact, _ = counted[name]
                if exact:
                    a["memory_used"] = exact["memory"]
                    a["memory"] = memory_text(exact["memory"], a["memory"])
                    programs[name] = exact["programs"]
                    a["io"] = dict(read=exact["read"], write=exact["write"])
                old = prior.get(name)
                if (
                    old
                    and old["identity"] == a["identity"]
                    and old["started"] == a["started"]
                    and old.get("network")
                    and a["network"]
                    and dt > 0
                ):
                    a["rates"] = {
                        k: max(0, a["network"][k] - old["network"][k]) / dt
                        for k in a["network"]
                    }
                cached = processes.get(name, {})
                if (
                    cached.get("identity") != a["identity"]
                    or now - cached.get("time", 0) >= 300
                ):
                    try:
                        raw = hotops.run(
                            "nice",
                            "-n",
                            "19",
                            "docker",
                            "top",
                            name,
                            "-eo",
                            "pid,comm",
                            timeout=5,
                        )
                        counts = collections.Counter(
                            line.split(None, 1)[1]
                            for line in raw.splitlines()[1:]
                            if len(line.split(None, 1)) == 2
                        )
                        cached = dict(
                            identity=a["identity"],
                            time=now,
                            items=[
                                dict(name=k, count=v) for k, v in counts.most_common(10)
                            ],
                        )
                        processes[name] = cached
                    except subprocess.SubprocessError:
                        cached = {}
                a["processes"] = cached.get("items", [])
            if s.get("account_layout") == "shared":
                # Container counters cannot be attributed to individual login users.
                shared_totals.setdefault(lab, dict(a))
                a["scope"] = "shared_container"
                a["cpu"] = a["memory"] = a["network"] = a["rates"] = a["block_io"] = None
                a["memory_used"] = a["io"] = None
                a["processes"] = []
            accounts.append(a)
        if s.get("account_layout") == "shared":
            members = [a for a in accounts if a["lab"] == lab]
            if members and members[0]["container"] in programs:
                name = members[0]["container"]
                held = member_memory(name, members[0]["identity"], s["users"], programs[name])
                for a in members:
                    a["memory_used"] = held.get(a["user"])
            if members and members[0]["running"]:
                # The container has one counter for everybody. Its connections tell whose they are.
                container, pid = members[0]["identity"], lookup[members[0]["container"]]["State"]["Pid"]
                owners = {u["uid"]: u["name"] for u in s["users"] if isinstance(u.get("uid"), int) and u["uid"] > 0}
                followed[container] = pid, owners
                used = counted[members[0]["container"]][2] or {}
                for a in members:
                    a["sockets"] = with_rates(used.get(a["user"]), earlier.get((lab, a["user"])), now, dt, shared_totals[lab]["rates"])
    connections.follow(followed)
    gpus = []
    raw = hotops.run(
        "nvidia-smi",
        "--query-gpu=index,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw",
        "--format=csv,noheader,nounits",
        timeout=10,
    )
    for row in raw.splitlines():
        values = [v.strip() for v in row.split(",")]

        def num(v):
            try:
                return float(v)
            except ValueError:
                return None

        gpus.append(
            dict(
                zip(
                    ["index", "util", "used", "total", "temperature", "power"],
                    map(num, values),
                )
            )
        )
    mem = {
        l.split(":")[0]: int(l.split()[1]) * 1024
        for l in pathlib.Path("/proc/meminfo").read_text().splitlines()
        if l.startswith(("MemTotal:", "MemAvailable:"))
    }
    disks = []
    for lab, s in config["labs"].items():
        mounted = os.path.ismount(s["storage"])
        if mounted:
            st = os.statvfs(s["storage"])
            capacity = st.f_blocks * st.f_frsize
            used = (st.f_blocks - st.f_bfree) * st.f_frsize
        else:
            capacity = used = None
        scanned = storage_usage.cached_accounts(s) if mounted else None
        disks.append(
            dict(
                lab=lab,
                title=s["title"],
                mounted=mounted,
                capacity=capacity,
                used=used,
                gpu_indices=s.get("indices", [s.get("index")]),
                accounts=(scanned or {}).get("accounts"),
                scanned_at=(scanned or {}).get("scanned_at"),
                scan_partial=(scanned or {}).get("partial"),
            )
        )
    ticks = [
        int(x)
        for x in pathlib.Path("/proc/stat").read_text().splitlines()[0].split()[1:9]
    ]
    cpu_total = sum(ticks)
    cpu_idle = ticks[3] + ticks[4]
    cpu_util = None
    if previous and cpu_total > previous.get("cpu_total", cpu_total):
        cpu_util = max(
            0,
            min(
                100,
                100
                * (
                    1
                    - (cpu_idle - previous["cpu_idle"])
                    / (cpu_total - previous["cpu_total"])
                ),
            ),
        )
    gpu_attribution = gpu_usage.collect(config, objects, hotops.run)
    by_account = {(a['lab'], a['user']): a['devices'] for a in gpu_attribution.pop('accounts')}
    for account in accounts:
        account['gpu_usage'] = by_account.get((account['lab'], account['user']), [])
    result = dict(
        ts=now,
        gpu_attribution=gpu_attribution,
        cpu_total=cpu_total,
        cpu_idle=cpu_idle,
        cpu_util=cpu_util,
        accounts=accounts,
        shared_totals=shared_totals,
        gpus=gpus,
        disks=disks,
        load=os.getloadavg()[0],
        memory_used=mem["MemTotal"] - mem["MemAvailable"],
        memory_total=mem["MemTotal"],
        cpu_count=os.cpu_count(),
        # Without an answer the last one holds, or the disk would count as full for the first time a minute later.
        docker_disk=docker_disk() or (previous or {}).get("docker_disk"),
        interval=known["interval"],
        limits={name: known[name] for name in OLD_LIMITS},
    )
    result["network_heavy"] = heavy_network(previous or {}, result)
    result["disks_high"] = high_disks(previous or {}, result)
    return result


def lab_traffic(data):
    """Bytes a second of every lab, and of its accounts as far as they can be told: {lab: (all, {account: part})}."""
    total = lambda a: sum((a.get("rates") or (a.get("sockets") or {}).get("rates") or {}).get(k, 0) for k in ("rx", "tx"))
    accounts = {}
    for a in data["accounts"]:
        accounts.setdefault(a["lab"], {})[a["user"]] = total(a)
    shared = data.get("shared_totals") or {}
    return {lab: (total(shared[lab]) if lab in shared else sum(parts.values()), parts) for lab, parts in accounts.items()}


def limits_of(data):
    """What this sample is judged by."""
    return data.get("limits") or OLD_LIMITS


def heavy_so_far(old, new):
    """What the sample before says about heavy use. Minutes above a lower limit say nothing about a higher one."""
    return {} if limits_of(new)["network"] > limits_of(old)["network"] else old.get("network_heavy") or {}


def heavy_network(old, new):
    """How many minutes each lab has used the network heavily, and how many it has been quiet since that was noted."""
    limits, result, so_far = limits_of(new), {}, heavy_so_far(old, new)
    # A rate is the average since the sample before, so it counts for all the minutes in between.
    passed = max(1, round((new["ts"] - old["ts"]) / 60)) if old else 1
    for lab, (rate, _) in lab_traffic(new).items():
        was = so_far.get(lab) or dict(minutes=0, quiet=0, noted=False)
        if rate >= limits["network"] * 10**6:
            minutes = was["minutes"] + passed
            now = dict(minutes=minutes, quiet=0, noted=was["noted"] or minutes >= limits["network_minutes"])
        else:
            quiet = was["quiet"] + passed
            now = dict(minutes=0, quiet=quiet, noted=was["noted"] and quiet < QUIET_MINUTES)
        if now["minutes"] or now["noted"]:
            result[lab] = now
    return result


def disks_of(data):
    """The disks of the labs by their lab, and under no name the one of Docker, whose images and containers all share."""
    found = {d["lab"]: d for d in data.get("disks", [])}
    if data.get("docker_disk"):
        found[""] = dict(lab="", title="", mounted=True, capacity=data["docker_disk"]["total"], used=data["docker_disk"]["used"])
    return found


def full(disk, percent):
    return bool(disk.get("capacity") and disk["used"] / disk["capacity"] >= percent / 100)


def disks_noted(data):
    """The disks this sample counts as too full. Samples from before that was written down tell it by their limit."""
    if "disks_high" in data:
        return data["disks_high"]
    return [lab for lab, disk in disks_of(data).items() if full(disk, limits_of(data)["disk"])]


def high_disks(old, new):
    """The disks that are too full. One that was noted stays so until it is clearly below the limit."""
    limit, noted = limits_of(new)["disk"], disks_noted(old)
    lower = limit - SLACK if limit == limits_of(old)["disk"] else limit
    # What cannot be read at the moment stays as it was.
    return [lab for lab, disk in disks_of(new).items() if (full(disk, lower if lab in noted else limit) if disk.get("capacity") else lab in noted)]


def changes(old, new):
    """What happened between two samples, as (whom it is about, what, which lab).

    An alert names the limit it was measured against behind its kind. Without one it is from before that could be set.
    """
    events, limits, so_far = [], limits_of(new), heavy_so_far(old, new)
    for lab, state in (new.get("network_heavy") or {}).items():
        if state["noted"] and not so_far.get(lab, {}).get("noted"):
            rate, accounts = lab_traffic(new)[lab]
            # Who had a good part in it, the most first. Nobody where that cannot be told.
            most = sorted((user for user in accounts if accounts[user] >= rate / 5), key=accounts.get, reverse=True)
            usual = all(limits[name] == OLD_LIMITS[name] for name in ("network", "network_minutes"))
            kind = "network_heavy:%d" % rate + ("" if usual else ":%dx%d" % (limits["network"], limits["network_minutes"]))
            events += [(user, kind, lab) for user in most or [""]]
    prior = {a["container"]: a for a in old.get("accounts", [])}
    for a in new["accounts"]:
        p = prior.get(a["container"])
        if p and p["running"] != a["running"]:
            events.append(
                (a["user"], "started" if a["running"] else "stopped", a["lab"])
            )
        elif p and p["started"] != a["started"] and a["running"]:
            events.append((a["user"], "restarted", a["lab"]))
    # The sample before counts by its own limit, so a lower one tells at once which disks are over it.
    prior, noted = disks_of(old), disks_noted(old)
    for lab, d in disks_of(new).items():
        p = prior.get(lab)
        if not d["mounted"] and (not p or p["mounted"]):
            events.append((d["title"], "mount_missing", lab))
        if lab in disks_noted(new) and lab not in noted:
            events.append((d["title"], "storage_high" + ("" if limits["disk"] == OLD_LIMITS["disk"] else ":%d%%" % limits["disk"]), lab))
    return events


def note(found):
    """Write down what was found out between two samples, as (whom it is about, what, which lab)."""
    try:
        with database() as c:
            c.executemany("INSERT INTO events VALUES(?,?,?,?)", [(int(time.time()), *event) for event in found])
    except (sqlite3.Error, OSError) as error:
        logging.warning("The records do not say what was found out: %s %s", found, error)


def pause(began):
    """Waits for the next look. The setting is read again meanwhile, so that a shorter interval counts at once."""
    rested = time.monotonic() + 5
    while (left := max(rested, began + settings()["interval"]) - time.monotonic()) > 0:
        time.sleep(min(left, 30))


def collect_forever():
    previous = None
    try:
        with database() as connection:
            latest = connection.execute(
                "SELECT payload FROM samples ORDER BY ts DESC LIMIT 1"
            ).fetchone()
            if latest:
                previous = json.loads(latest[0])
    except (sqlite3.Error, ValueError):
        pass
    processes = {}
    scanned = 0
    while True:
        start = time.monotonic()
        try:
            # Whoever got an account in a container since the last look is measured from now on.
            container_accounts.follow()
        except Exception:
            logging.exception("Following the accounts of the containers failed")
        try:
            current = sample(previous, processes)
            with database() as c:
                c.execute(
                    "INSERT OR REPLACE INTO samples VALUES(?,?)",
                    (current["ts"], json.dumps(current)),
                )
                for subject, kind, detail in changes(previous or {}, current):
                    c.execute(
                        "INSERT INTO events VALUES(?,?,?,?)",
                        (current["ts"], subject, kind, detail),
                    )
                history_store.maintain(c, current["ts"], network_summary, usage_log)
            previous = current
        except Exception:
            logging.exception("Infrastructure sample failed")
        if time.time() - scanned >= 3600:
            # At most one low-priority, read-only folder-size scan per hour.
            scanned = time.time()
            try:
                storage_usage.refresh_stalest(hotops.cfg(), KNOWN["folder_hours"] * 3600)
            except Exception:
                logging.exception("Storage accounting refresh failed")
        pause(start)


def network_summary(samples):
    """Integrate raw counter deltas, never decimated graph points or reset counters."""
    result = {}
    previous = None
    for current in samples:
        prior = {(a["lab"], a["user"]): a for a in (previous or {}).get("accounts", [])}
        dt = current["ts"] - previous["ts"] if previous else 0
        for a in current["accounts"]:
            key = (a["lab"], a["user"])
            r = result.setdefault(
                key,
                dict(
                    lab=a["lab"],
                    user=a["user"],
                    rx=0,
                    tx=0,
                    rx_packets=0,
                    tx_packets=0,
                    errors=0,
                    drops=0,
                    seconds=0,
                    peak=0,
                    peak_ts=None,
                    incidents=[],
                ),
            )
            old = prior.get(key)
            if not (
                old
                and 0 < dt <= usage_log.gap(previous, current)
                and a.get("network")
                and old.get("network")
                and a.get("identity") == old.get("identity")
                and a.get("started") == old.get("started")
            ):
                continue
            delta = {
                k: a["network"][k] - old["network"][k]
                for k in ("rx", "tx", "rx_packets", "tx_packets", "errors", "drops")
            }
            if any(v < 0 for v in delta.values()):
                continue
            r["seconds"] += dt
            for k, v in delta.items():
                r[k] += v
            rate = (delta["rx"] + delta["tx"]) / dt
            if r["peak_ts"] is None or rate > r["peak"]:
                r["peak"], r["peak_ts"] = rate, current["ts"]
            if delta["errors"] or delta["drops"]:
                r["incidents"].append(
                    dict(ts=current["ts"], errors=delta["errors"], drops=delta["drops"])
                )
                r["incidents"] = r["incidents"][-20:]
        previous = current
    return sorted(result.values(), key=lambda r: r["rx"] + r["tx"], reverse=True)


def window(hours=2, start=None, end=None):
    """(since, until, whether it is a chosen past period) in seconds."""
    now = int(time.time())
    if start is not None or end is not None:
        since, until = int(start), int(end)
        if (
            since < 0
            or until <= since
            or until - since > 31 * 86400
            or until > now + 86400
        ):
            raise ValueError("Select a date range of at most 31 days")
        return since, until, True
    hours = int(hours)
    if hours not in (2, 24, 168):
        raise ValueError("Invalid history window")
    return now - hours * 3600, now + 1, False


def read(hours=2, start=None, end=None):
    since, until, historical = window(hours, start, end)
    with database() as c:
        result = history_store.query(c, since, until, network_summary, usage_log)
    result["historical"] = historical
    result["host_summary"] = _host_summary()
    return result


def trend(req):
    """The use of one account or one lab over the period of the usage table."""
    since, until, _ = window(req.get("hours") or 2, req.get("start"), req.get("end"))
    with database() as c:
        return history_store.trend(c, since, until, req.get("lab"), req.get("user"), usage_log)


def live(hours):
    """What the start page draws before its own readings take over."""
    hours = int(hours)
    if hours not in (1, 6):
        raise ValueError("Invalid history window")
    now = int(time.time())
    with database() as c:
        # One value more, so that a line comes in from the edge.
        return history_store.recent(c, now - hours * 3600 - history_store.settings(c)["interval"], now + 1)


def alerts(req):
    with database() as c:
        return history_store.alerts(c, int(req["start"]), int(req["end"]), req.get("lab"), int(req.get("page") or 1))


def _host_summary():
    """Return non-sensitive host storage pool headroom and GPU ownership map."""
    try:
        c = hotops.cfg()
    except (OSError, ValueError):
        return {}
    gpu_owners = {}
    gpu_lab_ids = {}
    candidates = []
    if c.get("provision_root"):
        candidates.append(pathlib.Path(c["provision_root"]))
    for lab_id, s in (c.get("labs") or {}).items():
        for idx in s.get("indices", [s.get("index")]):
            if idx is not None:
                gpu_owners[str(idx)] = s.get("title", lab_id)
                gpu_lab_ids[str(idx)] = lab_id
        if s.get("disk"):
            candidates.append(pathlib.Path(s["disk"]).parent)
        elif s.get("storage"):
            candidates.append(pathlib.Path(s["storage"]).parent)
    pool_path, total_bytes, free_bytes = None, None, None
    for candidate in candidates + [pathlib.Path("/")]:
        try:
            st = os.statvfs(str(candidate))
            pool_path = str(candidate)
            total_bytes = st.f_blocks * st.f_frsize
            free_bytes = st.f_bavail * st.f_frsize
            break
        except OSError:
            continue
    return dict(
        pool_path=pool_path,
        pool_total_bytes=total_bytes,
        pool_free_bytes=free_bytes,
        gpu_owners=gpu_owners,
        gpu_lab_ids=gpu_lab_ids,
    )


def choices():
    """For the page with the settings: what is set, what can be chosen, and how much room the records take."""
    with database() as c:
        found = dict(history_store.sizes(c), settings=history_store.settings(c))
    return dict(found, choices={name: known for name, (_, known) in history_store.SETTINGS.items()})


def retention(values):
    """Saves what was changed on that page. Gives all that is set now, and what it was before for the log."""
    with database() as c:
        before = history_store.settings(c)
        now = history_store.settings(c, values)
    KNOWN.update(now)
    return dict(settings=now, changed={name: [before[name], now[name]] for name in now if now[name] != before[name]})


def start():
    threading.Thread(target=collect_forever, daemon=True, name="orvia-metrics").start()
    threading.Thread(target=connections.run, daemon=True, name="orvia-connections").start()


def latest_lab(lab):
    config = hotops.cfg()
    if lab not in config["labs"]:
        raise ValueError("Unknown laboratory")
    names = {u["name"] for u in config["labs"][lab]["users"]}
    with database() as c:
        row = c.execute("SELECT payload FROM samples ORDER BY ts DESC LIMIT 1").fetchone()
    interval = settings()["interval"]
    if not row:
        return dict(ts=None, interval=interval, cpu_count=None, memory_total=None, accounts=[])
    data = json.loads(row[0])
    meta = data.get('gpu_attribution', {})
    meta = dict(meta, unassigned=[r for r in meta.get('unassigned', []) if lab in r.get('labs', [])])
    # What an account sends and receives now, by its container or by its own connections.
    now = lambda a: a.get("rates") or (a.get("sockets") or {}).get("rates")
    return dict(ts=data["ts"], interval=max(interval, usage_log.every(data)), cpu_count=data.get("cpu_count"), cpu_util=data.get("cpu_util"), memory_total=data.get("memory_total"), shared=data.get("shared_totals", {}).get(lab),
        gpu_attribution=meta,
        accounts=[dict({k:a.get(k) for k in ("user","running","cpu","memory","gpu_usage")}, rates=now(a)) for a in data.get("accounts",[]) if a["lab"]==lab and a["user"] in names])
