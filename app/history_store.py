"""Bounded retention and incremental 15-minute archives for telemetry."""

import copy
import json
import time

from usage_log import every, gap

STEP = 900
PAGE = 50
# What can be set about measuring and keeping: the usual value, and all that can be chosen. The page gets this table
# with its answer. The shortest interval is a minute: every look costs the server something, and the labs work on it.
# Minutes must never be kept longer than the quarters they are summed up in, or nothing new would be summed up.
SETTINGS = {
    "interval": (60, (60, 120, 300)),  # seconds from one look to the next
    "folder_hours": (6, (6, 12, 24)),  # how old the sizes of a lab's folders may become
    "disk": (85, (80, 85, 90, 95)),  # percent from which on something is told: this one also as an alert
    "memory": (85, (80, 85, 90, 95)),
    "cpu": (85, (80, 85, 90, 95)),
    "temp": (85, (75, 80, 85, 90)),  # degrees of a GPU
    "network": (50, (10, 25, 50, 100)),  # megabytes a second of one lab. The server's own line carries 125
    "network_minutes": (3, (1, 3, 5, 10)),  # for so many minutes in a row
    "raw_days": (7, (1, 3, 7)),
    "archive_days": (90, (30, 60, 90, 180, 365)),
    "event_days": (90, (30, 60, 90, 180, 365)),
}
DEFAULT = {name: usual for name, (usual, _) in SETTINGS.items()}


def schema(c):
    c.execute(
        "CREATE TABLE IF NOT EXISTS history_settings(id INTEGER PRIMARY KEY, payload TEXT)"
    )
    c.execute(
        "CREATE TABLE IF NOT EXISTS rollups(ts INTEGER PRIMARY KEY, payload TEXT NOT NULL)"
    )
    c.execute("CREATE INDEX IF NOT EXISTS events_time ON events(ts)")
    # Per-account usage totals per 15-minute bucket (see usage_log). Kept apart
    # from rollups so archives written before this table existed stay valid.
    c.execute(
        "CREATE TABLE IF NOT EXISTS usage_rollups(ts INTEGER PRIMARY KEY, payload TEXT NOT NULL)"
    )


def choice(name, value):
    """The value of SETTINGS that is meant, or None if it cannot be chosen."""
    return next((one for one in SETTINGS[name][1] if one == value), None)


def settings(c, values=None):
    """What is set about measuring and keeping. `values` changes some of it, and the rest stays.

    A row from before there was a setting, or one that cannot be read, is filled up with the usual values: it must not
    stop the collector.
    """
    schema(c)
    row = c.execute("SELECT payload FROM history_settings WHERE id=1").fetchone()
    try:
        stored = dict(json.loads(row[0])) if row else {}
    except (TypeError, ValueError):
        stored = {}
    # Alerts were kept as long as the summaries before they had a period of their own.
    stored.setdefault("event_days", stored.get("archive_days"))
    known = {name: choice(name, stored.get(name)) or usual for name, usual in DEFAULT.items()}
    if values is not None:
        if not isinstance(values, dict) or not set(values) <= set(SETTINGS):
            raise ValueError("알 수 없는 설정입니다. 화면을 새로 연 뒤 다시 하세요.")
        changed = {name: choice(name, value) for name, value in values.items()}
        if None in changed.values():
            raise ValueError("선택할 수 없는 값입니다. 화면을 새로 연 뒤 다시 하세요.")
        known.update(changed)
        c.execute("INSERT OR REPLACE INTO history_settings VALUES(1,?)", (json.dumps(known),))
    return known


def sizes(c):
    """About how many bytes one sample and one quarter of an hour take, from the newest of them. None: there is none yet."""
    typical = lambda table: c.execute(
        "SELECT avg(length(payload)) FROM (SELECT payload FROM " + table + " ORDER BY ts DESC LIMIT 20)"
    ).fetchone()[0]
    quarter = [typical(table) for table in ("rollups", "usage_rollups")]
    return dict(sample=typical("samples"), quarter=sum(n or 0 for n in quarter) or None)


def traffic(d):
    """Network rate of every container. A shared one has a single counter for all
    of its users, kept in shared_totals instead of on its accounts."""
    containers = d["accounts"] + list((d.get("shared_totals") or {}).values())
    rates = [a["rates"] for a in containers if a.get("rates")]
    return {k: sum(r[k] for r in rates) if rates else None for k in ("rx", "tx")}


def project(d):
    return dict(
        ts=d["ts"],
        load=d["load"],
        memory=d["memory_used"],
        cpu_util=d.get("cpu_util"),
        gpu=sum(g["util"] or 0 for g in d["gpus"]) / max(1, len(d["gpus"])),
        **traffic(d),
        accounts=[
            dict(
                user=a["user"],
                lab=a["lab"],
                cpu=a["cpu"],
                rx=(a["rates"] or {}).get("rx"),
                tx=(a["rates"] or {}).get("tx"),
            )
            for a in d["accounts"]
        ],
    )


def average(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def aggregate(samples, predecessor, summarize):
    points = [project(d) for d in samples]
    point = copy.deepcopy(points[-1])
    peak = {}
    for key in ("load", "memory", "cpu_util", "gpu", "rx", "tx"):
        values = [p[key] for p in points if p[key] is not None]
        point[key] = average(values)
        peak[key] = max(values) if values else None
    accounts = {}
    for p in points:
        for a in p["accounts"]:
            accounts.setdefault((a["lab"], a["user"]), []).append(a)
    point["accounts"] = []
    for entries in accounts.values():
        a = entries[-1].copy()
        for key in ("cpu", "rx", "tx"):
            a[key] = average([e[key] for e in entries])
        a["cpu_peak"] = max(
            (e["cpu"] for e in entries if e["cpu"] is not None), default=None
        )
        point["accounts"].append(a)
    point["peak"] = peak
    latest = copy.deepcopy(samples[-1])
    for a in latest["accounts"]:
        a["processes"] = []
        a["network"] = None
    return dict(
        point=point,
        latest=latest,
        network=summarize(([predecessor] if predecessor else []) + samples),
    )


def bucket_samples(c, ts):
    samples = [
        json.loads(r[0])
        for r in c.execute(
            "SELECT payload FROM samples WHERE ts>=? AND ts<? ORDER BY ts",
            (ts, ts + STEP),
        )
    ]
    prior = c.execute(
        "SELECT payload FROM samples WHERE ts<? ORDER BY ts DESC LIMIT 1", (ts,)
    ).fetchone()
    return samples, json.loads(prior[0]) if prior else None


def maintain(c, now, summarize, usage=None):
    """At most one hour of source samples per collection cycle; no full vacuum."""
    cfg = settings(c)
    closed = int(now) // STEP * STEP
    buckets = c.execute(
        "SELECT CAST(s.ts/? AS INTEGER)*? AS bucket FROM samples s LEFT JOIN rollups r ON r.ts=CAST(s.ts/? AS INTEGER)*? WHERE s.ts<? AND r.ts IS NULL GROUP BY bucket ORDER BY bucket LIMIT 4",
        (STEP, STEP, STEP, STEP, closed),
    ).fetchall()
    for (ts,) in buckets:
        samples, prior = bucket_samples(c, ts)
        c.execute(
            "INSERT OR REPLACE INTO rollups VALUES(?,?)",
            (ts, json.dumps(aggregate(samples, prior, summarize))),
        )
    if usage is not None:
        # Oldest first, so samples written before usage totals existed are
        # summarized before raw retention removes them (two hours per cycle).
        missing = c.execute(
            "SELECT CAST(s.ts/? AS INTEGER)*? AS bucket FROM samples s LEFT JOIN usage_rollups u ON u.ts=CAST(s.ts/? AS INTEGER)*? WHERE s.ts<? AND u.ts IS NULL GROUP BY bucket ORDER BY bucket LIMIT 8",
            (STEP, STEP, STEP, STEP, closed),
        ).fetchall()
        for (ts,) in missing:
            samples, prior = bucket_samples(c, ts)
            c.execute(
                "INSERT OR REPLACE INTO usage_rollups VALUES(?,?)",
                (ts, json.dumps(usage.summarize(([prior] if prior else []) + samples))),
            )
    # Never prune unarchived samples. Keep a predecessor for interval deltas.
    cutoff = (int(now) - cfg["raw_days"] * 86400) // STEP * STEP
    pending = c.execute(
        "SELECT 1 FROM samples s LEFT JOIN rollups r ON r.ts=CAST(s.ts/? AS INTEGER)*? WHERE s.ts<? AND r.ts IS NULL LIMIT 1",
        (STEP, STEP, cutoff),
    ).fetchone()
    if not pending:
        c.execute(
            "DELETE FROM samples WHERE ts<? AND ts<(SELECT MAX(ts) FROM samples WHERE ts<?)",
            (cutoff, cutoff),
        )
    for table, period in (("rollups", "archive_days"), ("usage_rollups", "archive_days"), ("events", "event_days")):
        c.execute("DELETE FROM " + table + " WHERE ts<?", ((int(now) - cfg[period] * 86400) // STEP * STEP,))


def merge_network(groups):
    result = {}
    for group in groups:
        for a in group:
            key = (a["lab"], a["user"])
            if key not in result:
                result[key] = copy.deepcopy(a)
                continue
            r = result[key]
            for k in (
                "rx",
                "tx",
                "rx_packets",
                "tx_packets",
                "errors",
                "drops",
                "seconds",
            ):
                r[k] += a[k]
            if a["peak_ts"] is not None and (
                r["peak_ts"] is None or a["peak"] > r["peak"]
            ):
                r["peak"], r["peak_ts"] = a["peak"], a["peak_ts"]
            r["incidents"] = (r["incidents"] + a["incidents"])[-20:]
    return sorted(result.values(), key=lambda a: a["rx"] + a["tx"], reverse=True)


def query(c, since, until, summarize, usage=None):
    cfg = settings(c)
    raw_start = since
    if until - since > 2 * 86400:
        last = c.execute(
            "SELECT MAX(ts) FROM rollups WHERE ts>=? AND ts+?<=?", (since, STEP, until)
        ).fetchone()[0]
        if last is not None:
            raw_start = last + STEP
    raw = [
        json.loads(r[0])
        for r in c.execute(
            "SELECT payload FROM samples WHERE ts>=? AND ts<? ORDER BY ts",
            (raw_start, until),
        )
    ]
    boundary = raw[0]["ts"] // STEP * STEP if raw else until
    archived_ts = []
    archived = []
    for ts, payload in c.execute(
        "SELECT ts, payload FROM rollups WHERE ts>=? AND ts<? ORDER BY ts",
        (since, min(boundary, until)),
    ):
        archived_ts.append(ts)
        archived.append(json.loads(payload))
    # The oldest sample of all is kept for the difference to the next one. It then stands alone in its quarter, and
    # what the quarter really held is in the summary.
    alone = raw and all(d["ts"] >= boundary + STEP for d in raw[1:2])
    extra = c.execute("SELECT payload FROM rollups WHERE ts=?", (boundary,)).fetchone() if alone else None
    if extra and not c.execute("SELECT 1 FROM samples WHERE ts<? LIMIT 1", (raw[0]["ts"],)).fetchone():
        archived.append(json.loads(extra[0]))
        archived_ts.append(boundary)
        raw = [d for d in raw if d["ts"] >= boundary + STEP]
    prior = (
        c.execute(
            "SELECT payload FROM samples WHERE ts<? ORDER BY ts DESC LIMIT 1",
            (raw[0]["ts"],),
        ).fetchone()
        if raw
        else None
    )
    # The minute that ends in the period belongs to it, as in the stored quarters and in the line. A longer pause that
    # began before the period does not: most of what it carried is older.
    predecessor = json.loads(prior[0]) if prior else None
    if predecessor and predecessor["ts"] < since - gap(predecessor, raw[0]):
        predecessor = None
    networks = [a["network"] for a in archived]
    networks.append(summarize(([predecessor] if predecessor else []) + raw))
    totals = {}
    if usage is not None:
        for ts in archived_ts:
            row = c.execute("SELECT payload FROM usage_rollups WHERE ts=?", (ts,)).fetchone()
            if row:
                totals[ts] = json.loads(row[0])
    for ts, a in zip(archived_ts, archived):
        # Points archived before they carried the traffic of shared containers.
        rows = [e for e in totals.get(ts, {}).get("subjects", []) if e["seconds"]]
        if rows and "rx" not in a["point"]:
            a["point"].update({k: sum(e[k] for e in rows) / STEP for k in ("rx", "tx")})
    points = [a["point"] for a in archived] + [project(d) for d in raw]
    bucket = max(60, (until - since) // 120)
    reduced = {}
    for point in points:
        reduced[int((point["ts"] - since) // bucket)] = point
    latest = raw[-1] if raw else archived[-1]["latest"] if archived else None
    if latest and usage is not None:
        latest = usage.hide_cached_memory(latest)
    usage_report = None
    if usage is not None:
        groups, covered = list(totals.values()), list(totals)
        if raw:
            groups.append(usage.summarize(([predecessor] if predecessor else []) + raw))
            covered.append(raw[0]["ts"])
        # Archives from before usage totals existed leave the start uncovered.
        end = raw[-1]["ts"] if raw else (covered[-1] + STEP if covered else since)
        usage_report = usage.report(
            usage.merge(groups, since), min(covered) if covered else since, min(until, end)
        )
        usage_report["complete"] = bool(covered) and min(covered) <= since + STEP
    return dict(
        latest=latest,
        history=list(reduced.values()),
        usage=usage_report,
        network_usage=merge_network(networks),
        settings=cfg,
        archive=bool(archived),
        from_ts=since,
        to_ts=until,
        # The next value comes by what is set now. The newest one can still be from before that.
        interval=max(cfg["interval"], every(latest or {})),
    )


def alerts(c, since, until, lab=None, page=1):
    """One page of container and disk events, newest first.

    When a shared container stops, that is noted once for each of its accounts. It is one event.
    """
    where, values = "ts>=? AND ts<?", [since, until]
    if lab:
        where, values = where + " AND detail=?", values + [lab]
    grouped = " FROM events WHERE " + where + " GROUP BY ts,kind,detail"
    total = c.execute("SELECT count(*) FROM (SELECT 1" + grouped + ")", values).fetchone()[0]
    pages = max(1, -(-total // PAGE))
    page = min(max(1, page), pages)
    rows = c.execute(
        "SELECT ts,kind,detail,group_concat(subject,char(10))" + grouped + " ORDER BY ts DESC,detail,kind LIMIT ? OFFSET ?",
        values + [PAGE, (page - 1) * PAGE],
    )
    return dict(
        events=[dict(ts=r[0], kind=r[1], lab=r[2], subjects=r[3].split("\n")) for r in rows],
        total=total,
        page=page,
        pages=pages,
        kept=settings(c)["event_days"],
    )


def quarters(c, since, until, usage):
    """(from, to, usage totals) of every quarter of an hour in a period: the stored ones, and
    fresh ones where nothing is stored yet."""
    for ts in range(-(-since // STEP) * STEP, until, STEP):
        row = c.execute("SELECT payload FROM usage_rollups WHERE ts=?", (ts,)).fetchone()
        if row:
            yield ts, ts + STEP, json.loads(row[0])
            continue
        samples, prior = bucket_samples(c, ts)
        if samples and samples[-1]["ts"] > ts:
            yield ts, samples[-1]["ts"], usage.summarize(([prior] if prior else []) + samples)


def recent(c, since, until):
    """The minutes of the last hours as the start page draws them: one list per line, all as long as "ts".

    Percent for the CPU and the GPUs, cores for a lab's CPU, GB of 1,024 MB for memory, bytes a second for
    a lab's network. None was not measured, and a container that is off uses nothing. Samples are large, so
    only these figures are kept of each one while the next is read.
    """
    rows, last, interval = [], {}, settings(c)["interval"]
    figure = lambda value, unit=1: None if value is None else round(value / unit, 1)
    for (payload,) in c.execute("SELECT payload FROM samples WHERE ts>=? AND ts<? ORDER BY ts", (since, until)):
        last = json.loads(payload)
        interval = max(interval, every(last))
        row = dict(ts=last["ts"], cpu=figure(last.get("cpu_util")), memory=figure(last["memory_used"], 2**30))
        for g in last["gpus"]:
            row["gpu-%d" % g["index"]] = figure(g["util"])
            row["held-%d" % g["index"]] = figure(g["used"], 1024)
        shared = last.get("shared_totals") or {}
        parts = {lab: [total] for lab, total in shared.items()}
        for a in last["accounts"]:
            if a["lab"] not in shared:
                parts.setdefault(a["lab"], []).append(a)
        for lab, containers in parts.items():
            on = [a for a in containers if a.get("running")]
            for name, key, unit in (("cpu", "cpu", 100), ("memory", "memory_used", 2**30)):
                known = [a[key] for a in on if a.get(key) is not None]
                row[name + "-" + lab] = figure(sum(known), unit) if known or not on else None
            known = [a["rates"]["rx"] + a["rates"]["tx"] for a in on if a.get("rates")]
            row["network-" + lab] = round(sum(known)) if known or not on else None
        rows.append(row)
    return dict(
        lines={name: [row.get(name) for row in rows] for name in sorted({name for row in rows for name in row})},
        unmounted=[d["lab"] for d in last.get("disks", []) if d.get("mounted") is False],
        interval=interval,
    )


def trend(c, since, until, lab, user, usage):
    """How the use of one account, or of a whole lab without `user`, went over a period, and its totals.

    At most 125 points. Hours are drawn from the minute samples, longer periods from the
    quarter-hour totals behind the usage table.
    """
    until = min(until, int(time.time()) + 1)
    if until - since > 6 * 3600:
        unit, pieces = STEP, list(quarters(c, since, until, usage))
    else:
        samples = [
            json.loads(r[0])
            for r in c.execute("SELECT payload FROM samples WHERE ts>=? AND ts<? ORDER BY ts", (since, until))
        ]
        unit = max(map(every, samples), default=60)
        pieces = [(a["ts"], b["ts"], usage.summarize([a, b])) for a, b in zip(samples, samples[1:]) if b["ts"] - a["ts"] <= gap(a, b)]
    step = max(1, -(-(until - since) // (125 * unit))) * unit
    totals = usage.report(usage.merge([usage.only(p[2], lab) for p in pieces], since), since, until)
    if user is None:
        row = next((l for l in totals["labs"] if l["lab"] == lab), {})
    else:
        row = next((e for e in totals["subjects"] if (e["lab"], e["user"]) == (lab, user)), {})
    return dict(
        step=step,
        from_ts=since,
        to_ts=until,
        points=usage.trend(pieces, lab, user, step),
        total={k: row.get(k) for k in ("rx", "tx", "network_partly", *usage.no_peaks())},
    )
