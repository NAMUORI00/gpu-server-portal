"""Docker inventory, workload attribution, and bounded log views. Nothing here changes a container."""
import json
import re
import subprocess

import gpu_usage
import hotops
import telemetry


def gpu_indices(obj, gpus):
    """Resolve explicit Docker GPU requests against the host inventory."""
    devices = set()
    for req in obj["HostConfig"].get("DeviceRequests") or []:
        if not any("gpu" in caps for caps in req.get("Capabilities", [])):
            continue
        ids = set(req.get("DeviceIDs") or [])
        for gpu in gpus:
            if req.get("Count") == -1 or str(gpu["index"]) in ids or gpu["uuid"] in ids:
                devices.add(gpu["index"])
    paths = {dev.get("PathOnHost") for dev in obj["HostConfig"].get("Devices") or []}
    for gpu in gpus:
        if "/dev/nvidia" + str(gpu["index"]) in paths:
            devices.add(gpu["index"])
    if obj["HostConfig"].get("Runtime") == "nvidia":
        visible = next((value.partition("=")[2] for value in obj["Config"].get("Env") or []
                        if value.startswith("NVIDIA_VISIBLE_DEVICES=")), "")
        for gpu in gpus:
            if visible == "all" or {str(gpu["index"]), gpu["uuid"]}.intersection(visible.split(",")):
                devices.add(gpu["index"])
    return sorted(devices)


def registered(config):
    return {hotops.name(spec, user): lab for lab, spec in config["labs"].items()
            for user in spec["users"]}


def gpu_processes(gpus):
    raw = hotops.run("nvidia-smi", "--query-compute-apps=gpu_uuid,pid,used_gpu_memory,process_name",
                     "--format=csv,noheader,nounits", timeout=8)
    return gpu_usage.parse_compute(raw, {g["uuid"]: g["index"] for g in gpus})


def inventory(objects, config, gpus):
    labs = registered(config)
    try:
        samples = gpu_processes(gpus)
    except (ValueError, OSError, subprocess.SubprocessError):
        samples = None
    running = {obj["Id"] for obj in objects.values() if obj["State"]["Running"]}
    by_container = {}
    unresolved = set()
    for (index, pid), sample in (samples or {}).items():
        ident = gpu_usage.identity(pid)
        if not ident or ident[0] not in running or sample["mps"]:
            unresolved.add(index)
        else:
            by_container.setdefault(ident[0], set()).add(index)
    for gpu in gpus:
        gpu["unresolved_work"] = gpu["index"] in unresolved
        gpu["gpu_process_sample"] = samples is not None
    rows = []
    for name, obj in objects.items():
        measured = by_container.get(obj["Id"], set())
        allocated = gpu_indices(obj, gpus)
        row = dict(id=obj["Id"], name=name, state=obj["State"]["Status"],
                   image=obj["Config"]["Image"], lab=labs.get(name), gpus=sorted(set(allocated) | measured))
        rows.append(row)
        if not row["lab"] and obj["State"]["Running"]:
            for gpu in gpus:
                if gpu["index"] in row["gpus"]:
                    gpu.setdefault("external_containers", []).append(
                        dict(id=row["id"], name=name, active=gpu["index"] in measured))
    return sorted(rows, key=lambda row: (row["state"] != "running", row["name"].casefold()))


def target(cid):
    if not isinstance(cid, str) or not re.fullmatch(r"[0-9a-f]{64}", cid):
        raise ValueError("유효하지 않은 컨테이너 ID입니다.")
    try:
        obj = hotops.obj(cid)
    except (IndexError, subprocess.CalledProcessError):
        raise ValueError("컨테이너를 찾을 수 없습니다.") from None
    if obj["Id"] != cid:
        raise ValueError("컨테이너를 찾을 수 없습니다.")
    return obj


def metrics(obj, gpus):
    cid = obj["Id"]
    values = {"stats": {}, "processes": [], "gpu_memory": None}
    if not obj["State"]["Running"]:
        return values
    try:
        stats = json.loads(hotops.run("docker", "stats", "--no-stream", "--format", "{{json .}}", cid, timeout=12))
        values["stats"] = {key: stats.get(key) for key in ("CPUPerc", "MemUsage", "NetIO", "BlockIO", "PIDs")}
        # The same figure as on the laboratory pages, without the file cache docker stats counts.
        exact = telemetry.cgroup(obj["State"]["Pid"])
        if exact:
            values["stats"]["MemUsage"] = telemetry.memory_text(exact["memory"], stats.get("MemUsage"))
    except (ValueError, OSError, subprocess.SubprocessError):
        pass
    try:
        # Sample process membership on both sides of the GPU query to reject PID reuse.
        def processes():
            raw = hotops.run("docker", "top", cid, "-eo", "pid,comm", timeout=6)
            return {int(pid): comm for line in raw.splitlines()[1:] for pid, comm in [line.split(None, 1)]}
        first = processes()
        before = {pid: gpu_usage.identity(pid) for pid in first}
        rows = gpu_processes(gpus)
        last = processes()
        verified = []
        ambiguous = False
        allocated = set(gpu_indices(obj, gpus))
        for (index, pid), sample in rows.items():
            if sample["mps"] and index in allocated:
                ambiguous = True
            if pid not in first and pid not in last:
                continue
            ident = before.get(pid)
            if (not ident or ident[0] != cid or pid not in last or ident != gpu_usage.identity(pid)
                    or sample["mps"] or sample["memory_mib"] is None):
                ambiguous = True
                continue
            verified.append(dict(gpu=index, pid=pid, command=last[pid], memory=sample["memory_mib"]))
        values["processes"] = verified
        if not ambiguous:
            values["gpu_memory"] = sum(row["memory"] for row in verified)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return values


def detail(cid, status):
    obj = target(cid)
    config = hotops.cfg()
    state = obj["State"]
    name = obj["Name"].lstrip("/")
    lab = registered(config).get(name)
    ports = obj["NetworkSettings"].get("Ports") or obj["HostConfig"].get("PortBindings") or {}
    usage = metrics(obj, status["gpus"])
    indices = set(gpu_indices(obj, status["gpus"])) | {p["gpu"] for p in usage["processes"]}
    # What is off and belongs to no lab may be removed, or it says why not.
    line = None if lab or state["Running"] else __import__("cleanup").line_of(cid)
    return dict(id=cid, name=name, image=obj["Config"]["Image"], lab=lab, cleanup=line,
                state=state["Status"], started=state["StartedAt"], restarts=obj["RestartCount"],
                policy=obj["HostConfig"]["RestartPolicy"]["Name"], ports=ports,
                # Its limit, or the whole server as every screen gives it. docker stats rounds that to "1.968TiB".
                memory_gib=(obj["HostConfig"].get("Memory") or 0) / 2**30 or status["memory_total_gib"],
                networks=sorted(obj["NetworkSettings"]["Networks"]),
                mounts=[dict(source=m["Source"], destination=m["Destination"], rw=m["RW"]) for m in obj["Mounts"]],
                gpus=[g for g in status["gpus"] if g["index"] in indices], **usage)


def logs(cid):
    obj = target(cid)
    if obj["HostConfig"]["LogConfig"]["Type"] == "none":
        raise ValueError("이 컨테이너는 Docker 로그를 저장하지 않습니다.")
    with subprocess.Popen(["docker", "logs", "--timestamps", "--tail", "100", cid],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
        try:
            raw = subprocess.check_output(["head", "-c", "32769"], stdin=proc.stdout, timeout=8)
            proc.stdout.close()
            if len(raw) > 32768:
                proc.kill()
            elif proc.wait(timeout=3):
                raise ValueError("Docker 로그를 읽을 수 없습니다.")
        finally:
            if proc.poll() is None:
                proc.kill()
    return dict(text=raw[:32768].decode("utf8", "replace"), truncated=len(raw) > 32768)
