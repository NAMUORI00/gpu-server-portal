"""GPU-idle checks and guarded laboratory restart."""

import hotops
import maintenance
import recovery


def require_idle(spec):
    selected = set(spec.get("gpus", [spec["gpu"]]))
    raw = hotops.run(
        "nvidia-smi",
        "--query-compute-apps=gpu_uuid,pid",
        "--format=csv,noheader,nounits",
    )
    if any(row.split(",")[0].strip() in selected for row in raw.splitlines()):
        raise ValueError(
            "GPU 실행 프로세스가 있어 전환을 중단했습니다. 작업 종료 후 다시 시도하세요."
        )
    raw = hotops.run(
        "nvidia-smi",
        "--query-gpu=uuid,utilization.gpu,memory.used",
        "--format=csv,noheader,nounits",
    )
    observed = set()
    for row in raw.splitlines():
        gpu, utilization, memory = [v.strip() for v in row.split(",")]
        if gpu in selected:
            observed.add(gpu)
            if int(utilization) > 0 or int(memory) > 32:
                raise ValueError(
                    "GPU 사용량이 감지되어 전환을 중단했습니다. 작업 종료 후 다시 시도하세요."
                )
    if observed != selected:
        raise ValueError("GPU 사용 상태를 확인할 수 없어 전환을 중단했습니다.")


def restart(req):
    c, spec, user, original = hotops.authorize(req)
    if req.get("ack_downtime") != "yes":
        raise ValueError("연구실 전체의 접속·실행 작업 종료를 확인하세요.")
    objects = {}
    for member in spec["users"]:
        _, _, _, obj = hotops.authorize(dict(req, user=member["name"]))
        objects[obj["Id"]] = obj
    import reconfigure

    if reconfigure.fingerprint(list(objects.values())) != req.get(
        "expected_fingerprint"
    ):
        raise ValueError("연구실 환경이 변경되었습니다. 화면을 새로 열어 확인하세요.")
    if not hotops.JOB_LOCK.acquire(blocking=False):
        raise ValueError("다른 관리 작업이 진행 중입니다.")
    paused = False
    active = False
    try:
        require_idle(spec)
        active = recovery.pause(spec)
        paused = True
        for obj in objects.values():
            hotops.run("docker", "restart", "--time", "15", obj["Id"], timeout=90)
            after = hotops.obj(obj["Id"])
            if not after["State"]["Running"] or maintenance.mount_signature(
                after
            ) != maintenance.mount_signature(obj):
                raise ValueError("연구실 재시작 결과를 확인하세요.")
        return {
            "message": "연구실 환경을 재시작했습니다. 계정과 영구 저장 자료는 유지됩니다."
        }
    finally:
        try:
            if paused:
                recovery.resume(spec, active)
        finally:
            hotops.JOB_LOCK.release()
