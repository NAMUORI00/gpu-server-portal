"""Short-lived, root-reviewed maintenance exceptions for known idle sessions only."""

import json, os, pathlib, re, time
import hotops, reconfigure


def load(lab):
    if not re.fullmatch(r"[a-z][a-z0-9-]{1,40}", lab):
        return None
    p = hotops.STATE / "merge-reviews" / (lab + ".json")
    try:
        st = p.stat()
        if p.is_symlink() or st.st_uid != 0 or st.st_mode & 0o077:
            return None
        d = json.loads(p.read_text())
        return d if d["expires"] > time.time() and d["lab"] == lab else None
    except (OSError, ValueError, KeyError):
        return None


def available():
    return {
        lab: {k: d[k] for k in ("token", "expires", "hostname")}
        for lab, spec in hotops.cfg()["labs"].items()
        if spec.get("account_layout") != "shared" and (d := load(lab))
    }


def signature(pid):
    p = pathlib.Path("/proc") / str(pid)
    fields = (p / "stat").read_text().rsplit(")", 1)[1].split()
    return {
        "start": fields[19],
        "exe": os.readlink(p / "exe"),
        "uid": next(
            l.split()[1]
            for l in (p / "status").read_text().splitlines()
            if l.startswith("Uid:")
        ),
        "ppid": int(fields[1]),
        "ticks": int(fields[11]) + int(fields[12]),
    }


def processes(objects):
    found = {}
    for obj in objects.values():
        for row in hotops.run(
            "docker", "top", obj["Id"], "-eo", "pid,uid,comm"
        ).splitlines()[1:]:
            pid, uid, name = row.split(None, 2)
            try:
                found[int(pid)] = {**signature(int(pid)), "name": name}
            except FileNotFoundError:
                continue
    return found


def reviewed_helper(pid, item, approved):
    parent = approved.get(str(item["ppid"]))
    if not parent or item["uid"] != parent["uid"]:
        return False
    if item["name"] in ("sleep", "pgrep") and item["exe"] in (
        "/usr/bin/" + item["name"],
        "/bin/" + item["name"],
    ):
        return True
    if (
        item["name"] in parent.get("helper_commands", [])
        and item["name"] in ("head", "tail", "df", "who")
        and item["exe"] == "/usr/bin/" + item["name"]
    ):
        return True
    if item["name"] == "nvidia-smi" and item["exe"] == "/usr/bin/nvidia-smi":
        try:
            args = (
                (pathlib.Path("/proc") / str(pid) / "cmdline")
                .read_bytes()
                .decode()
                .split(chr(0))[1:]
            )
        except FileNotFoundError:
            return True
        return all(
            not a
            or a == "-L"
            or a.startswith(("--query-gpu=", "--query-compute-apps=", "--format="))
            for a in args
        )
    return False


def gpu_idle(spec, allowed):
    selected = set(spec.get("gpus", [spec["gpu"]]))
    memory = {g: 0 for g in selected}
    for row in hotops.run(
        "nvidia-smi",
        "--query-compute-apps=gpu_uuid,pid,used_gpu_memory",
        "--format=csv,noheader,nounits",
    ).splitlines():
        gpu, pid, used = [x.strip() for x in row.split(",")]
        if gpu not in selected:
            continue
        item = allowed.get(int(pid))
        if not item or item["name"] != "nvidia-cuda-mps":
            raise ValueError("GPU 연구 프로세스가 감지되어 통합을 중단했습니다.")
        memory[gpu] += int(used)
    seen = set()
    for row in hotops.run(
        "nvidia-smi",
        "--query-gpu=uuid,utilization.gpu,memory.used",
        "--format=csv,noheader,nounits",
    ).splitlines():
        gpu, util, used = [x.strip() for x in row.split(",")]
        if gpu in selected:
            seen.add(gpu)
            if int(util) != 0 or int(used) > memory[gpu] + 32:
                raise ValueError("GPU 사용량이 있어 통합을 중단했습니다.")
    if seen != selected:
        raise ValueError("GPU 유휴 상태를 확인할 수 없습니다.")


def check(req, spec, objects):
    d = load(req["lab"])
    if (
        not d
        or req.get("review_token") != d["token"]
        or req.get("ack_idle_sessions") != "yes"
    ):
        raise ValueError("유효한 관리자 사전 검토와 접속 종료 확인이 필요합니다.")
    if d["fingerprint"] != reconfigure.fingerprint(list(objects.values())):
        raise ValueError("사전 검토 이후 환경이 변경되었습니다.")
    before = processes(objects)
    approved = d["processes"]
    for pid, item in before.items():
        old = approved.get(str(pid))
        if item["uid"] == "0" and item["name"] in ("sshd", "tini"):
            continue
        if old and all(item[k] == old[k] for k in ("start", "exe", "uid")):
            continue
        if reviewed_helper(pid, item, approved):
            continue
        raise ValueError("사전 검토에 없던 프로세스가 있습니다. 재확인 후 진행하세요.")
    gpu_idle(spec, before)
    time.sleep(2)
    after = processes(objects)
    hz = os.sysconf("SC_CLK_TCK")
    for pid, item in after.items():
        old = before.get(pid)
        if (
            old
            and item["start"] == old["start"]
            and (item["ticks"] - old["ticks"]) / hz > 0.5
        ):
            raise ValueError("CPU 작업이 감지되어 통합을 중단했습니다.")
        if (
            not old
            and item["name"] != "sshd"
            and not reviewed_helper(pid, item, approved)
        ):
            raise ValueError("새 실행 작업이 감지되었습니다.")
    gpu_idle(spec, after)
    return d
