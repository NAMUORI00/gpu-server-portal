"""Per-lab and per-account resource totals, for finding who used what and when.

Everything here is computed from the minute samples the broker already
collects. Nothing is started, stopped or changed in any container, and no
command lines, file contents or packet payloads are recorded.

A summary covers one stretch of samples and can be merged with others, so the
15-minute archive and the recent raw samples add up without counting any
interval twice.
"""

import math
import re

INTERVAL = 60  # Seconds between two samples before that could be set. Those samples do not say so themselves.
# Format of stored totals. 2: container memory leaves out the file cache. 3: labs have peaks of their own.
VERSION = 3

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
    "network_s",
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


def every(sample):
    """The seconds after which this sample was to come: what was set when it was taken."""
    return sample.get("interval") or INTERVAL


def gap(before, after):
    """The seconds between two samples up to which nothing was missed. One or two may fail, and more is a pause."""
    return 3 * max(every(before), every(after))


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
    own processes, their own network connections and their own folder size).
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
            network=a.get("sockets" if member else "network"),
            io=None if member else a.get("io") or counters(a.get("block_io")),
            storage=(stored, disk.get("scanned_at"), bool(disk.get("scan_partial")))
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


def no_peaks():
    return {p + end: None for p in PEAKS for end in ("_peak", "_peak_ts")}


def blank(s):
    r = {k: s[k] for k in ("lab", "user", "scope", "container")}
    r.update({k: 0 for k in FIELDS})
    r.update(no_peaks())
    r.update(storage_first=None, storage_first_ts=None, storage_first_partly=False)
    r.update(storage_last=None, storage_last_ts=None, storage_last_partly=False)
    return r


def entry(entries, s):
    """The totals of an account, or of a shared container, while it was what `s` says.

    An account gets entries of its own for the time in a container of its own and for the time in a
    shared one, because they add different things to its lab. What it is now comes last.
    """
    key = (s["lab"], s["user"], s["scope"])
    r = entries[key] = entries.pop(key, None) or blank(s)
    r["container"] = s["container"]
    return r


def add(r, e):
    """Counts a stretch in: sums and peaks."""
    for k in FIELDS:
        r[k] += e.get(k, 0)
    for p in PEAKS:
        peak(r, p, e.get(p + "_peak"), e.get(p + "_peak_ts"))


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


def scanned(r, value, ts, partly, since):
    """Keep the latest folder size, and the earliest one measured since `since`.

    Folder sizes are measured hours apart, so the size known at the start of a
    period can be weeks old and says nothing about the change within it.
    `partly` when some folders of the lab could not be measured, which may have been this one's.
    """
    if value is None or ts is None:
        return
    if r["storage_last_ts"] is None or ts >= r["storage_last_ts"]:
        r["storage_last"], r["storage_last_ts"], r["storage_last_partly"] = value, ts, partly
    if ts >= since and (r["storage_first_ts"] is None or ts < r["storage_first_ts"]):
        r["storage_first"], r["storage_first_ts"], r["storage_first_partly"] = value, ts, partly


def most(lab, now, before):
    """What a shared container moved between two samples. None of its accounts moved more, however late that was read."""
    now, before = (side.get((lab, ""), {}).get("network") for side in (now, before))
    return max(0, sum(now[k] - before[k] for k in ("rx", "tx"))) if now and before else math.inf


def summarize(samples):
    """Totals for samples[1:]; samples[0] is only the baseline for the first interval.

    Levels (CPU, memory, GPU) count for the interval that ends at each sample
    and only when the gap is a normal collection interval. Counters (network,
    disk read/write) count whenever the same container ran on both sides, even
    across a collection gap, because they are cumulative since its start; a
    restart or a counter reset is never counted.
    """
    result, labs, intervals = {}, {}, set()
    previous = None
    for sample in samples:
        current = subjects(sample)
        if previous is None:
            since = sample["ts"]
            previous = (since, current, sample)
            continue
        ts = sample["ts"]
        dt = ts - previous[0]
        pace = every(sample)
        intervals.add(pace)
        paused = dt > gap(previous[2], sample)
        together = {}  # What the containers of each lab used at the same time.

        def note(r, name, value):
            peak(r, name, value, ts)
            if value is not None and name in LAB_PEAKS[r["scope"]]:
                sums = together.setdefault(r["lab"], {})
                sums[name] = sums.get(name, 0) + value

        for key, s in current.items():
            r = entry(result, s)
            if s["storage"]:
                scanned(r, *s["storage"], since)
            old = previous[1].get(key)
            if not old or dt <= 0:
                continue
            if not paused and s["running"]:
                r["seconds"] += dt
                for name in ("cpu", "memory", "gpu"):
                    value = s[name]
                    if value is None:
                        continue
                    r[name + "_sum"] += value * dt
                    r[name + "_s"] += dt
                    note(r, name, value)
                if s["gpu_busy"]:
                    r["gpu_busy"] += dt
            same = s["identity"][0] and s["identity"] == old["identity"]
            if not (same and s["running"] and old["running"]):
                continue
            for name, keys in (("network", ("rx", "tx")), ("io", ("read", "write"))):
                now, before, known = s[name], old[name], dt
                if now and now.get("since") != (before or {}).get("since"):
                    # Connections are counted from a certain moment on, which changes when the broker restarts.
                    begun = now.get("since", -math.inf) / 1000
                    if begun < previous[0]:
                        continue
                    before, known = dict(now, rx=0, tx=0), max(0, min(dt, ts - begun))
                if not now or not before:
                    continue
                delta = [now[k] - before[k] for k in keys]
                if any(d < 0 for d in delta):
                    continue
                for k, d in zip(keys, delta):
                    r[k] += d
                if name == "network":
                    r["network_s"] += known
                # The first sample after a restart can come seconds after the last one. The highest minute is told,
                # not the highest second.
                if not paused:
                    moved = min(sum(delta), most(s["lab"], current, previous[1]) if r["scope"] == "shared_member" else math.inf)
                    note(r, name, moved / (dt if dt >= pace / 2 else pace))
        for d in sample.get("disks", []):
            lab = labs.setdefault(
                d["lab"],
                dict(lab=d["lab"], used_first=None, used_first_ts=None, used_last=None, used_last_ts=None, **no_peaks()),
            )
            edges(lab, "used", d.get("used"), ts)
            lab["capacity"] = d.get("capacity")
            for name, value in together.get(d["lab"], {}).items():
                peak(lab, name, value, ts)
        previous = (ts, current, sample)
    # The highest rate is one of averages over the time between two samples, so that belongs to it.
    return dict(version=VERSION, intervals=sorted(intervals), subjects=list(result.values()), labs=list(labs.values()))


def merge(groups, since):
    """Combine summaries of consecutive, non-overlapping stretches from `since` on."""
    subjects_, labs, unknown, intervals = {}, {}, set(), set()
    for group in groups:
        group = group or {}
        intervals.update(group.get("intervals", [INTERVAL] if group.get("subjects") else []))
        for e in group.get("subjects", []):
            if group.get("version", 1) < 2:
                # Its memory included the file cache: count it as not recorded.
                e = dict(e, memory_sum=0, memory_s=0, memory_peak=None, memory_peak_ts=None)
            r = entry(subjects_, e)
            add(r, e)
            for side in ("first", "last"):
                scanned(r, *(e.get("storage_" + side + end) for end in ("", "_ts", "_partly")), since)
        for e in group.get("labs", []):
            r = labs.setdefault(e["lab"], dict(e, **no_peaks()))
            for side in ("first", "last"):
                edges(r, "used", e.get("used_" + side), e.get("used_%s_ts" % side))
            if e.get("capacity") is not None:
                r["capacity"] = e["capacity"]
            for p in PEAKS:
                peak(r, p, e.get(p + "_peak"), e.get(p + "_peak_ts"))
        if group.get("version", 1) < 3:
            # From before labs had peaks of their own. One container for all tells them, except for the GPUs.
            for e in group.get("subjects", []):
                if e["scope"] == "account" and e.get("seconds"):
                    unknown.update((e["lab"], p) for p in PEAKS)
                elif e["scope"] == "shared_member" and e.get("gpu_busy"):
                    unknown.add((e["lab"], "gpu"))
                elif e["scope"] == "shared_container" and e["lab"] in labs:
                    for p in LAB_PEAKS["shared_container"]:
                        if p != "memory" or group.get("version", 1) == 2:
                            peak(labs[e["lab"]], p, e.get(p + "_peak"), e.get(p + "_peak_ts"))
    for lab, p in unknown:
        if lab in labs:
            labs[lab].update({p + "_peak": None, p + "_peak_ts": None})
    return dict(intervals=sorted(intervals), subjects=list(subjects_.values()), labs=list(labs.values()))


# What each kind of entry adds to its lab's total. A shared container's members
# only add what is theirs alone, so the container's memory is not counted twice.
LAB_PARTS = {
    "account": ("cpu_avg", "memory_avg", "gpu_avg", "gpu_busy", "rx", "tx", "read", "write"),
    "shared_container": ("cpu_avg", "memory_avg", "rx", "tx", "read", "write"),
    "shared_member": ("gpu_avg", "gpu_busy"),
}
# The same for the most that was used at one time.
LAB_PEAKS = {
    "account": PEAKS,
    "shared_container": ("cpu", "memory", "network", "io"),
    "shared_member": ("gpu",),
}
# What cannot be measured for each kind of entry. It is reported as empty, because
# a zero would read as "used nothing".
NOT_MEASURED = {
    "shared_container": ("gpu_avg", "gpu_busy"),
    "shared_member": ("cpu_avg", "read", "write"),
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


def joined(entries):
    """One entry for each account, as what it is now, with all it used before as well."""
    whole = {}
    for e in entries:
        key = (e["lab"], e["user"])
        r = blank(e)
        for part in (whole.get(key), e):
            if part:
                add(r, part)
                for end, later in (("first", False), ("last", True)):
                    at, known = part["storage_%s_ts" % end], r["storage_%s_ts" % end]
                    if at is not None and (known is None or (at >= known) == later):
                        # Older totals do not say whether folders were left out.
                        r.update({k: part.get(k, False) for k in ("storage_" + end, "storage_%s_ts" % end, "storage_%s_partly" % end)})
        whole[key] = r
    return sorted(whole.values(), key=lambda r: (r["lab"], r["user"]))


def report(summary, since, until):
    """Rows for the screen and the CSV file, with per-lab totals.

    Averages are over the covered stretch (from_ts..to_ts) so a lab's average
    is the sum of its accounts' averages.
    """
    span = max(0, until - since)

    def measured(e):
        r = dict(e)
        # A change needs two measurements inside the period.
        r["storage_change"] = (
            e["storage_last"] - e["storage_first"]
            if e["storage_first_ts"] is not None and e["storage_last_ts"] > e["storage_first_ts"]
            else None
        )
        r["storage_partly"] = bool(e["storage_last_partly"] or e["storage_first_partly"] and r["storage_change"] is not None)
        for name in ("cpu", "memory", "gpu"):
            r[name + "_avg"] = average(e, name, span)
        r.update({k: None for k in NOT_MEASURED.get(e["scope"], ())})
        if e["scope"] == "shared_member" and not e["network_s"]:
            r.update(rx=None, tx=None)
        return r

    entries = summary.get("subjects", [])
    rows = [measured(e) for e in joined(entries)]
    # The counters of a shared container go on while nothing is collected, its connections are not counted then.
    pauses = {e["lab"]: max(0, e["network_s"] - e["seconds"]) for e in entries if e["scope"] == "shared_container"}
    # The seconds for which the network use of an account is not known. By now it can have a container of its own.
    missed = {
        (e["lab"], e["user"]): max(0, e["seconds"] + pauses.get(e["lab"], 0) - e["network_s"])
        for e in entries
        if e["scope"] == "shared_member"
    }
    for r in rows:
        r["network_missed"] = missed.get((r["lab"], r["user"]), 0)
        # Half an hour can hold more than the rest of a week, so it is told in a long period as well.
        r["network_partly"] = r["network_missed"] > min(1800, 0.1 * (r["seconds"] + pauses.get(r["lab"], 0)))
    labs = {e["lab"]: dict(e) for e in summary.get("labs", [])}
    for r in rows:
        labs.setdefault(r["lab"], dict(lab=r["lab"]))
    for lab in labs.values():
        for k in ("used_first", "used_first_ts", "used_last", "used_last_ts", "capacity", *no_peaks()):
            lab.setdefault(k, None)
        lab["storage_change"] = (
            lab["used_last"] - lab["used_first"]
            if lab["used_first"] is not None and lab["used_last"] is not None
            else None
        )
        lab.update({k: None for k in LAB_PARTS["account"]})
        lab["accounts_storage"] = None
    ran = {e["lab"] for e in entries if e["seconds"]}
    for r in map(measured, entries):
        lab = labs[r["lab"]]
        for k in LAB_PARTS.get(r["scope"], ()):
            # What was off used nothing, but that does not tell what the others used.
            if r[k] is not None and (r["seconds"] or r[k] or r["lab"] not in ran):
                lab[k] = (lab[k] or 0) + r[k]
    for r in rows:
        lab = labs[r["lab"]]
        if r["storage_last"] is not None:
            lab["accounts_storage"] = (lab["accounts_storage"] or 0) + r["storage_last"]
    return dict(
        from_ts=since,
        to_ts=until,
        span=span,
        intervals=summary.get("intervals", []),
        subjects=rows,
        labs=sorted(labs.values(), key=lambda l: l["lab"]),
    )


def only(summary, lab):
    """The part of a summary that is about one lab."""
    return dict(summary, **{part: [e for e in summary[part] if e["lab"] == lab] for part in ("subjects", "labs")})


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
        measured = counted = 0
        mine = []
        for start, end, summary in group:
            # A sample counts for the time since the one before, so the first may reach back over the start.
            most = end - start + max(summary.get("intervals") or [INTERVAL])
            # Collecting may have paused for a part of it. No time at all means that nothing ran.
            entries = joined(summary["subjects"])
            ran = max((e["seconds"] for e in entries), default=0)
            measured += min(ran, most) or end - start
            # Counters also tell what was moved meanwhile. Older totals do not say for how long they counted.
            told = max((e["network_s"] for e in entries), default=0) or ran
            counted += min(told, most) or end - start
            mine.append(only(summary, lab))
        whole = merge(mine, 0)
        totals = report(whole, 0, measured)
        row = next((r for r in totals["labs" if user is None else "subjects"] if r.get("user") == user), None)
        if row is None:
            continue
        parts = [e for e in whole["subjects"] if (e["user"] == user if user is not None else e["scope"] != "shared_member") and e["seconds"]]

        def rate(name, keys):
            if any(row[k] is None for k in keys):
                return None
            if not parts:
                return 0
            # What was moved in a long pause is counted at its end. That must not show as a burst.
            fastest = [e[name + "_peak"] for e in parts if e[name + "_peak"] is not None]
            # An account is not known for the pause, but for all the time that it was counted.
            known = counted if user is None else max(counted - row["network_missed"], min(counted, row["network_s"]))
            return min(sum(row[k] for k in keys) / max(1, known), sum(fastest)) if fastest else None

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
