"""Per-lab and per-account resource totals, for finding who used what and when.

Everything here is computed from the minute samples the broker already
collects. Nothing is started, stopped or changed in any container, and no
command lines, file contents or packet payloads are recorded.

A summary covers one stretch of samples and can be merged with others, so the
15-minute archive and the recent raw samples add up without counting any
interval twice.
"""

import re

INTERVAL = 60
GAP = INTERVAL * 3
# Format of stored totals. 2: container memory leaves out the file cache.
VERSION = 2

# Sums over the covered intervals. *_sum are value x seconds, *_s the seconds
# for which that value was known.
FIELDS = (
    "seconds",
    "cpu_sum",
    "cpu_s",
    "memory_sum",
    "memory_s",
    "gpu_sum",
    "gpu_s",
    "gpu_busy",
    "rx",
    "tx",
    "read",
    "write",
)
PEAKS = ("cpu", "memory", "gpu", "network", "io")
UNITS = {
    "B": 1,
    "KiB": 1024,
    "MiB": 1024**2,
    "GiB": 1024**3,
    "TiB": 1024**4,
    "kB": 1e3,
    "KB": 1e3,
    "MB": 1e6,
    "GB": 1e9,
    "TB": 1e12,
}


def size(text):
    """'1.2GiB' -> bytes; None when missing or unreadable."""
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*([A-Za-z]+)", text or "")
    if not m or m.group(2) not in UNITS:
        return None
    return float(m.group(1)) * UNITS[m.group(2)]


def counters(text):
    """docker stats BlockIO '1.23GB / 456MB' -> dict(read, write)."""
    parts = (text or "").split("/")
    if len(parts) != 2:
        return None
    read, write = size(parts[0]), size(parts[1])
    return None if read is None or write is None else dict(read=read, write=write)


def gpu(devices):
    """(memory MiB in use, busy) from one account's attributed GPU devices."""
    known = [d for d in devices or [] if d.get("memory_mib") is not None]
    memory = sum(d["memory_mib"] for d in known) if known else None
    busy = any((d.get("memory_mib") or 0) > 0 or d.get("process_count") for d in devices or [])
    return memory, busy


def hide_cached_memory(sample):
    """Blank the memory of a sample taken while it still included the file cache.

    That figure could be many times what the programs held, so it must not be
    shown next to newer ones.
    """
    for a in sample["accounts"] + list((sample.get("shared_totals") or {}).values()):
        if "memory_used" not in a:
            a["memory"] = None
    return sample


def subjects(sample):
    """Every account, plus one entry per shared container, keyed by (lab, user).

    A shared container's CPU, memory, network and disk counters belong to the
    whole container, so they are kept on the (lab, "") entry; its login users
    keep only what can be told apart per user (GPU processes, memory of their
    own processes and their own folder size).
    """
    disks = {d["lab"]: d for d in sample.get("disks", [])}
    out = {}
    for a in sample.get("accounts", []):
        member = a.get("scope") == "shared_container"
        disk = disks.get(a["lab"], {})
        stored = (disk.get("accounts") or {}).get(a["user"])
        gpu_memory, busy = gpu(a.get("gpu_usage"))
        out[(a["lab"], a["user"])] = dict(
            lab=a["lab"],
            user=a["user"],
            scope="shared_member" if member else "account",
            container=a.get("container", ""),
            running=bool(a.get("running")),
            identity=(a.get("identity"), a.get("started")),
            cpu=None if member else a.get("cpu"),
            memory=a.get("memory_used"),
            gpu=gpu_memory,
            gpu_busy=busy,
            network=None if member else a.get("network"),
            io=None if member else a.get("io") or counters(a.get("block_io")),
            storage=(stored, disk.get("scanned_at"))
            if stored is not None and disk.get("scanned_at")
            else None,
        )
    for lab, a in (sample.get("shared_totals") or {}).items():
        out[(lab, "")] = dict(
            lab=lab,
            user="",
            scope="shared_container",
            container=a.get("container", ""),
            running=bool(a.get("running")),
            identity=(a.get("identity"), a.get("started")),
            cpu=a.get("cpu"),
            memory=a.get("memory_used"),
            gpu=None,
            gpu_busy=False,
            network=a.get("network"),
            io=a.get("io") or counters(a.get("block_io")),
            storage=None,
        )
    return out


def blank(s):
    r = {k: s[k] for k in ("lab", "user", "scope", "container")}
    r.update({k: 0 for k in FIELDS})
    for p in PEAKS:
        r[p + "_peak"] = r[p + "_peak_ts"] = None
    r.update(storage_first=None, storage_first_ts=None, storage_last=None, storage_last_ts=None)
    return r


def peak(r, name, value, ts):
    if value is not None and (r[name + "_peak"] is None or value > r[name + "_peak"]):
        r[name + "_peak"], r[name + "_peak_ts"] = value, ts


def edges(r, prefix, value, ts):
    """Keep the earliest and latest point measurement."""
    if value is None or ts is None:
        return
    if r[prefix + "_first_ts"] is None or ts < r[prefix + "_first_ts"]:
        r[prefix + "_first"], r[prefix + "_first_ts"] = value, ts
    if r[prefix + "_last_ts"] is None or ts >= r[prefix + "_last_ts"]:
        r[prefix + "_last"], r[prefix + "_last_ts"] = value, ts


def scanned(r, value, ts, since):
    """Keep the latest folder size, and the earliest one measured since `since`.

    Folder sizes are measured hours apart, so the size known at the start of a
    period can be weeks old and says nothing about the change within it.
    """
    if value is None or ts is None:
        return
    if r["storage_last_ts"] is None or ts >= r["storage_last_ts"]:
        r["storage_last"], r["storage_last_ts"] = value, ts
    if ts >= since and (r["storage_first_ts"] is None or ts < r["storage_first_ts"]):
        r["storage_first"], r["storage_first_ts"] = value, ts


def summarize(samples):
    """Totals for samples[1:]; samples[0] is only the baseline for the first interval.

    Levels (CPU, memory, GPU) count for the interval that ends at each sample
    and only when the gap is a normal collection interval. Counters (network,
    disk read/write) count whenever the same container ran on both sides, even
    across a collection gap, because they are cumulative since its start; a
    restart or a counter reset is never counted.
    """
    result, labs = {}, {}
    previous = None
    for sample in samples:
        current = subjects(sample)
        if previous is None:
            since = sample["ts"]
            previous = (since, current)
            continue
        ts = sample["ts"]
        dt = ts - previous[0]
        for key, s in current.items():
            r = result.setdefault(key, blank(s))
            r["scope"], r["container"] = s["scope"], s["container"]
            if s["storage"]:
                scanned(r, *s["storage"], since)
            old = previous[1].get(key)
            if not old or dt <= 0:
                continue
            if dt <= GAP and s["running"]:
                r["seconds"] += dt
                for name in ("cpu", "memory", "gpu"):
                    value = s[name]
                    if value is None:
                        continue
                    r[name + "_sum"] += value * dt
                    r[name + "_s"] += dt
                    peak(r, name, value, ts)
                if s["gpu_busy"]:
                    r["gpu_busy"] += dt
            same = s["identity"][0] and s["identity"] == old["identity"]
            if not (same and s["running"] and old["running"]):
                continue
            for name, keys in (("network", ("rx", "tx")), ("io", ("read", "write"))):
                now, before = s[name], old[name]
                if not now or not before:
                    continue
                delta = [now[k] - before[k] for k in keys]
                if any(d < 0 for d in delta):
                    continue
                for k, d in zip(keys, delta):
                    r[k] += d
                if dt <= GAP:
                    peak(r, name, sum(delta) / dt, ts)
        for d in sample.get("disks", []):
            lab = labs.setdefault(
                d["lab"],
                dict(lab=d["lab"], used_first=None, used_first_ts=None, used_last=None, used_last_ts=None),
            )
            edges(lab, "used", d.get("used"), ts)
            lab["capacity"] = d.get("capacity")
        previous = (ts, current)
    return dict(
        version=VERSION, subjects=list(result.values()), labs=list(labs.values())
    )


def merge(groups, since):
    """Combine summaries of consecutive, non-overlapping stretches from `since` on."""
    subjects_, labs = {}, {}
    for group in groups:
        group = group or {}
        for e in group.get("subjects", []):
            if group.get("version", 1) < 2:
                # Its memory included the file cache: count it as not recorded.
                e = dict(e, memory_sum=0, memory_s=0, memory_peak=None, memory_peak_ts=None)
            r = subjects_.setdefault((e["lab"], e["user"]), blank(e))
            for k in FIELDS:
                r[k] += e.get(k, 0)
            for p in PEAKS:
                peak(r, p, e.get(p + "_peak"), e.get(p + "_peak_ts"))
            for side in ("first", "last"):
                scanned(r, e.get("storage_" + side), e.get("storage_%s_ts" % side), since)
            r["scope"], r["container"] = e["scope"], e["container"]
        for e in group.get("labs", []):
            r = labs.get(e["lab"])
            if r is None:
                labs[e["lab"]] = dict(e)
                continue
            for side in ("first", "last"):
                edges(r, "used", e.get("used_" + side), e.get("used_%s_ts" % side))
            if e.get("capacity") is not None:
                r["capacity"] = e["capacity"]
    return dict(subjects=list(subjects_.values()), labs=list(labs.values()))


# What each kind of entry adds to its lab's total. A shared container's members
# only add what is theirs alone, so the container's memory is not counted twice.
LAB_PARTS = {
    "account": ("cpu_avg", "memory_avg", "gpu_avg", "gpu_busy", "rx", "tx", "read", "write"),
    "shared_container": ("cpu_avg", "memory_avg", "rx", "tx", "read", "write"),
    "shared_member": ("gpu_avg", "gpu_busy"),
}
# What cannot be measured for each kind of entry. It is reported as empty, because
# a zero would read as "used nothing".
NOT_MEASURED = {
    "shared_container": ("gpu_avg", "gpu_busy"),
    "shared_member": ("cpu_avg", "rx", "tx", "read", "write"),
}


def average(r, name, span):
    """Mean over the whole period, or None when the value was never recorded.

    Time the container was stopped counts as zero. Time it ran without a
    recorded value is taken to be like the time that has one.
    """
    if span <= 0 or (r["seconds"] and not r[name + "_s"]):
        return None
    if not r["seconds"]:
        return 0
    # Stored stretches start at the sample before them, so the running time can
    # be a few seconds longer than the period.
    return r[name + "_sum"] / r[name + "_s"] * min(1, r["seconds"] / span)


def report(summary, since, until):
    """Rows for the screen and the CSV file, with per-lab totals.

    Averages are over the covered stretch (from_ts..to_ts) so a lab's average
    is the sum of its accounts' averages.
    """
    span = max(0, until - since)
    rows = []
    for e in summary.get("subjects", []):
        r = dict(e)
        # A change needs two measurements inside the period.
        r["storage_change"] = (
            e["storage_last"] - e["storage_first"]
            if e["storage_first_ts"] is not None and e["storage_last_ts"] > e["storage_first_ts"]
            else None
        )
        for name in ("cpu", "memory", "gpu"):
            r[name + "_avg"] = average(e, name, span)
        r.update({k: None for k in NOT_MEASURED.get(e["scope"], ())})
        rows.append(r)
    rows.sort(key=lambda r: (r["lab"], r["user"]))
    labs = {e["lab"]: dict(e) for e in summary.get("labs", [])}
    for r in rows:
        labs.setdefault(r["lab"], dict(lab=r["lab"]))
    for lab in labs.values():
        for k in ("used_first", "used_first_ts", "used_last", "used_last_ts", "capacity"):
            lab.setdefault(k, None)
        lab["storage_change"] = (
            lab["used_last"] - lab["used_first"]
            if lab["used_first"] is not None and lab["used_last"] is not None
            else None
        )
        lab.update({k: None for k in LAB_PARTS["account"]})
        lab["accounts_storage"] = None
    for r in rows:
        lab = labs[r["lab"]]
        for k in LAB_PARTS.get(r["scope"], ()):
            if r[k] is not None:
                lab[k] = (lab[k] or 0) + r[k]
        if r["storage_last"] is not None:
            lab["accounts_storage"] = (lab["accounts_storage"] or 0) + r["storage_last"]
    return dict(
        from_ts=since,
        to_ts=until,
        span=span,
        subjects=rows,
        labs=sorted(labs.values(), key=lambda l: l["lab"]),
    )


def trend(pieces, lab, user, step):
    """One point per `step` seconds for one account, or for a whole lab without `user`.

    `pieces` are (from, to, summary) of stretches that do not overlap. A step nobody measured
    gives no point, and what cannot be told apart per account is empty, as in report().
    """
    steps = {}
    for piece in pieces:
        steps.setdefault(piece[0] // step, []).append(piece)
    points = []
    for _, group in sorted(steps.items()):
        long = measured = 0
        mine = []
        for start, end, summary in group:
            long += end - start
            # Collecting may have paused for a part of it. No time at all means that nothing ran.
            ran = max((e["seconds"] for e in summary["subjects"]), default=0)
            measured += min(ran, end - start) or end - start
            mine.append(
                dict(
                    summary,
                    subjects=[e for e in summary["subjects"] if e["lab"] == lab and user in (None, e["user"])],
                    labs=[e for e in summary["labs"] if e["lab"] == lab],
                )
            )
        totals = report(merge(mine, 0), 0, measured)
        row = next(iter(totals["labs" if user is None else "subjects"]), None)
        if row is None:
            continue
        parts = [e for e in totals["subjects"] if e["scope"] != "shared_member" and e["seconds"]]

        def rate(name, keys):
            if any(row[k] is None for k in keys):
                return None
            if not parts:
                return 0
            # Counters also grow while nothing is collected. That must not show as a burst afterwards.
            fastest = [e[name + "_peak"] for e in parts if e[name + "_peak"] is not None]
            return min(sum(row[k] for k in keys) / long, sum(fastest)) if fastest else None

        points.append(
            dict(
                ts=group[-1][1],
                gpu=row["gpu_avg"],
                memory=row["memory_avg"],
                cpu=row["cpu_avg"],
                network=rate("network", ("rx", "tx")),
                io=rate("io", ("read", "write")),
                storage=row["used_last" if user is None else "storage_last"],
            )
        )
    return points
