"""Root-owned management boundary. Policy precedes every mutation."""

import errno, json, logging, os, pathlib, socketserver, subprocess, threading, time

ETC = pathlib.Path("/etc/h200-console")
STATE = pathlib.Path("/var/lib/h200-console")
SOCK = "/run/h200-console/control.sock"
LOCK = threading.Lock()
CACHE = {}


def run(*args, timeout=30):
    return subprocess.check_output(
        args, text=True, stderr=subprocess.PIPE, timeout=timeout
    ).strip()


def config():
    return json.loads((ETC / "policy.json").read_text())


def inspect(name):
    p = subprocess.run(
        ["docker", "inspect", name], capture_output=True, text=True, timeout=15
    )
    if p.returncode:
        return None
    return json.loads(p.stdout)[0]


def authorize(c, action, lab, user=None):
    if action in {"create", "recreate"}:
        raise PermissionError(
            "생성은 연구실 생성 화면에서, 재생성은 환경 관리 화면에서 실행하세요."
        )
    if action not in {"start", "stop", "password", "gpu_test", "grow"}:
        raise ValueError("지원하지 않는 작업입니다.")
    if lab not in c["labs"]:
        raise ValueError("등록되지 않은 연구실입니다.")
    if lab not in c["write_labs"]:
        raise PermissionError("관리 권한이 없는 연구실입니다.")
    spec = c["labs"][lab]
    if spec["gpu"] not in c["write_gpus"]:
        raise PermissionError("변경 허용 GPU가 아닙니다.")
    if user is not None and user not in [u["name"] for u in spec["users"]]:
        raise PermissionError("대상 계정이 연구실에 속하지 않습니다.")
    return spec


def audit(action, lab, user, result, changed=None):
    """One line in the log. `changed`: what was set before and what is now, by the name of the setting."""
    import syslog
    syslog.syslog(syslog.LOG_NOTICE, "orvia " + json.dumps(dict(actor=os.environ.get("SUDO_USER", "system"), actor_uid=os.environ.get("SUDO_UID"), action=action, lab=lab, target_user=user, result=result)))
    try:
        STATE.mkdir(exist_ok=True)
        with (STATE / "audit.jsonl").open("a") as f:
            f.write(
                json.dumps(
                    dict(
                        time=time.strftime("%Y-%m-%d %H:%M:%S"),
                        action=action,
                        lab=lab,
                        user=user,
                        result=result,
                        actor=os.environ.get("SUDO_USER", "system"),
                        actor_uid=os.environ.get("SUDO_UID"),
                        **(dict(changed=changed) if changed else {}),
                    ),
                    ensure_ascii=False,
                )
                + "\n"
            )
    except OSError as error:
        # On a disk without any room the line above is all there can be. Nobody could sign in to make room otherwise.
        if error.errno not in (errno.ENOSPC, errno.EDQUOT):
            raise


def checked_container(c, s, u):
    name = u.get("container", s["prefix"] + u["name"])
    obj = inspect(name)
    if not obj:
        return None
    if s.get("sandbox"):
        assert obj["Config"]["Labels"].get("h200.console") == "sandbox"
        assert obj["Image"] == c["sandbox_image"]
    requests = obj["HostConfig"]["DeviceRequests"]
    assert len(requests) == 1 and requests[0]["DeviceIDs"] == s.get("gpus", [s["gpu"]])
    assert obj["HostConfig"]["Privileged"] is False
    expected_devices = {
        *("/dev/nvidia" + str(i) for i in s.get("indices", [s["index"]])),
        "/dev/nvidiactl",
        "/dev/nvidia-uvm",
        "/dev/nvidia-uvm-tools",
    }
    assert {d["PathOnHost"] for d in obj["HostConfig"]["Devices"]} == expected_devices
    assert obj["HostConfig"]["PidMode"] != "host"
    expected = str(pathlib.Path(s["storage"]) / u["name"])
    if s.get("account_layout") == "shared":
        __import__("shared_accounts").validate_shared(s, obj)
        return obj
    assert any(
        m["Source"] == expected and m["Destination"] == "/home/" + u["name"]
        for m in obj["Mounts"]
    )
    assert all(m["Source"].startswith(s["storage"] + "/") for m in obj["Mounts"])
    return obj


def snapshot():
    if time.monotonic() - CACHE.get("time", 0) < 5:
        return CACHE["data"]
    c = config()
    labs = []
    found = __import__("hotops").inspect_all(run("docker", "ps", "-aq").split(), timeout=30)
    objects = {o["Name"].lstrip("/"): o for o in found}
    for key, s in c["labs"].items():
        users = []
        for u in s["users"]:
            obj = objects.get(u.get("container", s["prefix"] + u["name"]))
            users.append(
                dict(
                    name=u["name"],
                    profile=__import__("account_profile").public(u),
                    port=u["port"],
                    status=obj["State"]["Status"] if obj else "not_created",
                    started=obj["State"]["StartedAt"] if obj else "",
                    container=u.get("container", s["prefix"] + u["name"]),
                    missing=(u.get("missing") or {}).get("since", ""),
                )
            )
        st = os.statvfs(s["storage"])
        labs.append(
            dict(
                id=key,
                title=s["title"],
                storage_path=s["storage"],
                storage_file=s.get("disk", ""),
                account_layout=s.get('account_layout', 'separate'),
                account_backend=s.get('account_backend', 'bind_files'),
                home_only=s.get('account_layout') == 'shared' and not s.get('shared_folder'),
                shared_folder=bool(s.get('shared_folder')),
                gpu=s["index"],
                gpu_indices=s.get("indices", [s["index"]]),
                managed=s.get("managed", False),
                cpu=s.get("cpu"),
                ram=s.get("ram"),
                root_access=s.get("root_access", False),
                image=s.get("source_image", ""),
                users=users,
                sandbox=s.get("sandbox", False),
                writable=key in c["write_labs"] and s["gpu"] in c["write_gpus"],
                allocated_gb=round(pathlib.Path(s["disk"]).stat().st_size / 1e9, 1)
                if s.get("disk")
                else None,
                imported=s.get("imported", False),
                storage_gb=round(st.f_blocks * st.f_frsize / 1e9, 1),
                used_gb=round((st.f_blocks - st.f_bfree) * st.f_frsize / 1e9, 1),
            )
        )
    gpus = []
    for line in run(
        "nvidia-smi",
        "--query-gpu=index,uuid,utilization.gpu,memory.used,memory.total,temperature.gpu,name,driver_version",
        "--format=csv,noheader,nounits",
    ).splitlines():
        i, uuid, util, used, total, temp, name, driver = [
            x.strip() for x in line.split(",")
        ]
        gpus.append(
            dict(
                index=int(i),
                uuid=uuid,
                name=name,
                driver=driver,
                util=int(util),
                used=int(used),
                total=int(total),
                temp=int(temp),
            )
        )
    mem = {
        l.split(":")[0]: int(l.split()[1])
        for l in pathlib.Path("/proc/meminfo").read_text().splitlines()
        if l.startswith(("MemTotal:", "MemAvailable:"))
    }
    ticks = [int(n) for n in pathlib.Path("/proc/stat").read_text().split("\n", 1)[0].split()[1:9]]
    telemetry = __import__("telemetry")
    data = dict(
        labs=labs,
        gpus=gpus,
        engine_containers=__import__("docker_console").inventory(objects, c, gpus),
        host_storage=_host_storage_info(c, labs),
        docker_disk=telemetry.docker_disk(),
        settings=telemetry.settings(),
        load=os.getloadavg()[0],
        memory_used_gib=round((mem["MemTotal"] - mem["MemAvailable"]) / 1048576, 1),
        memory_total_gib=round(mem["MemTotal"] / 1048576),
        cpu_count=os.cpu_count(),
        # Counted since the start of the server. How busy it was is the difference of two answers.
        cpu_ticks=dict(total=sum(ticks), idle=ticks[3] + ticks[4]),
        cpu_model=next(
            (
                l.split(":", 1)[1].strip()
                for l in pathlib.Path("/proc/cpuinfo").read_text().splitlines()
                if l.startswith("model name")
            ),
            "N/A",
        )
        + " / "
        + str(os.cpu_count())
        + " threads",
        ts=int(time.time()),
        updated=time.strftime("%H:%M:%S"),
    )
    CACHE.update(time=time.monotonic(), data=data)
    return data


def _host_storage_info(c, labs):
    """Return host storage pool capacity and unallocated free headroom."""
    allocated_gb = round(
        sum((l.get("allocated_gb") or l.get("storage_gb") or 0) for l in labs), 1
    )
    used_gb = round(sum((l.get("used_gb") or 0) for l in labs), 1)
    candidates = []
    if c.get("provision_root"):
        candidates.append(pathlib.Path(c["provision_root"]))
    for s in (c.get("labs") or {}).values():
        if s.get("disk"):
            candidates.append(pathlib.Path(s["disk"]).parent)
        elif s.get("storage"):
            candidates.append(pathlib.Path(s["storage"]).parent)
    candidates.append(pathlib.Path("/"))
    for candidate in candidates:
        try:
            st = os.statvfs(str(candidate))
            return dict(
                path=str(candidate),
                total_gb=round(st.f_blocks * st.f_frsize / 1e9, 1),
                free_gb=round(st.f_bavail * st.f_frsize / 1e9, 1),
                allocated_gb=allocated_gb,
                used_gb=used_gb,
            )
        except OSError:
            continue
    return dict(
        path="/",
        total_gb=allocated_gb,
        free_gb=0.0,
        allocated_gb=allocated_gb,
        used_gb=used_gb,
    )


GPU_PROBE = """import ctypes,json
c=ctypes.CDLL('libcuda.so.1')
def ok(v):assert v==0,v
ok(c.cuInit(0));n=ctypes.c_int();ok(c.cuDeviceGetCount(ctypes.byref(n)));assert n.value>=1
d=ctypes.c_int();ok(c.cuDeviceGet(ctypes.byref(d),0));ctx=ctypes.c_void_p();ok(c.cuCtxCreate_v2(ctypes.byref(ctx),0,d))
p=ctypes.c_uint64();ok(c.cuMemAlloc_v2(ctypes.byref(p),ctypes.c_size_t(16)))
ok(c.cuMemsetD8_v2(p,65,16));b=ctypes.create_string_buffer(16);ok(c.cuMemcpyDtoH_v2(b,p,16));assert b.raw==b'A'*16
ok(c.cuMemFree_v2(p));ok(c.cuCtxDestroy_v2(ctx));print('CUDA PASS: allocation and transfer; visible GPUs:',n.value)"""


def operate(req):
    c = config()
    action = req.get("action")
    lab = req.get("lab")
    user = req.get("user") or None
    s = authorize(c, action, lab, user)
    if s.get("imported"):
        raise PermissionError("등록된 환경은 연구실 설정 화면에서 관리하세요.")
    assert req.get("confirm") == lab, "대상 연구실 확인이 필요합니다."
    members = [u for u in s["users"] if user is None or u["name"] == user]
    if action == "gpu_test":
        # An account that is gone from its container or has the number of another one cannot be tried.
        members = [u for u in members if u["uid"]]
        assert members, "점검할 수 있는 계정이 없습니다."
    for u in members:
        checked_container(c, s, u)
    if action == "password":
        assert (
            user
            and isinstance(req.get("password"), str)
            and 10 <= len(req["password"]) <= 128
        ), "비밀번호는 10~128자입니다."
        __import__("shared_accounts").password(dict(req, password_confirm=req["password"]))
    elif action in {"start", "stop"} and not s.get("sandbox"):
        assert user is None, (
            "기존 복구 서비스와 연동하려면 연구실 전체 작업을 선택하세요."
        )
        run("systemctl", action, s["service"], timeout=120)
    elif action == "grow":
        assert user is None
        target = int(req["size_gb"]) * 1000000000
        disk = pathlib.Path(s["disk"])
        assert disk.stat().st_size < target <= c["max_storage_gb"] * 1000000000
        assert os.path.ismount(s["storage"])
        # Online ext4 growth: only append capacity; no shrink or unmount.
        source = run("findmnt", "-n", "-o", "SOURCE", "--target", s["storage"])
        assert (
            source.startswith("/dev/loop")
            and run("findmnt", "-n", "-o", "FSTYPE", "--target", s["storage"]) == "ext4"
        )
        assert json.loads(run("losetup", "--list", "--json", source))["loopdevices"][0][
            "back-file"
        ] == str(disk)
        free = os.statvfs(disk.parent)
        assert (
            free.f_bavail * free.f_frsize > target - disk.stat().st_size + 10000000000
        )
        run("fallocate", "-l", str(target), str(disk))
        run("losetup", "-c", source)
        run("resize2fs", source, timeout=120)
    else:
        for u in members:
            n = u.get("container", s["prefix"] + u["name"])
            obj = checked_container(c, s, u)
            if action == "start":
                run("docker", "start", n)
            elif action == "stop" and obj:
                run("docker", "stop", "-t", "15", n)
            elif action == "gpu_test":
                assert obj and obj["State"]["Running"]
                run(
                    "docker",
                    "exec",
                    "--workdir",
                    "/",
                    "--user",
                    str(u["uid"]),
                    n,
                    "python",
                    "-c",
                    GPU_PROBE,
                )
    CACHE.clear()
    return {"message": "작업이 완료되었습니다."}


def look_first(lab, held=False):
    """Bring the list of accounts in line with the container of a laboratory. What was asked for goes on without it, too."""
    try:
        if __import__("container_accounts").follow(lab, held):
            CACHE.clear()
    except Exception:
        # The next look tries again.
        logging.exception("The list of accounts could not be brought in line")


def process_request(req):
    changed = None
    try:
        with LOCK:
            if req.get("action") == "status":
                result = snapshot()
            elif req.get("action") == "docker_detail":
                result = __import__("docker_console").detail(req["cid"], snapshot())
            elif req.get("action") == "docker_logs":
                result = __import__("docker_console").logs(req["cid"])
            elif req.get("action") == "records":
                result = __import__("activity_view").search(req, STATE, config()["labs"])
            elif req.get("action") == "telemetry":
                telemetry = __import__("telemetry")
                if req.get("usage_lab"):
                    result = telemetry.latest_lab(req["usage_lab"])
                elif req.get("live"):
                    result = telemetry.live(req["live"])
                elif req.get("trend"):
                    result = telemetry.trend(req["trend"])
                elif req.get("alerts"):
                    result = telemetry.alerts(req["alerts"])
                elif req.get("settings"):
                    result = telemetry.choices()
                else:
                    result = telemetry.read(req.get("hours", 2), req.get("start"), req.get("end"))
                if not req.get("usage_lab") and not result.get("historical") and result.get("latest"):
                    try:
                        live = {g["index"]: g for g in snapshot()["gpus"]}
                    except (OSError, ValueError, subprocess.SubprocessError):
                        live = {}
                    for gpu in result["latest"]["gpus"]:
                        current = live.get(gpu["index"])
                        gpu["connections_known"] = current is not None
                        if current is not None:
                            gpu["external_containers"] = current.get("external_containers", [])
                            gpu["unresolved_work"] = current.get("unresolved_work", False)
            elif req.get("action") == "provision_sources":
                result = __import__("lifecycle").sources()
            elif req.get("action") == "telemetry_retention":
                result = __import__("telemetry").retention(req.get("values"))
                changed = result["changed"]
                CACHE.clear()
            elif req.get("action") == "storage_usage":
                result = __import__("storage_usage").get(req)
            elif req.get("action") == "docker_disk":
                result = __import__("cleanup").view()
            elif req.get("action") == "disk_cleanup":
                result = __import__("cleanup").submit(req)
                CACHE.clear()
            elif req.get("action") == "files":
                import filebrowser

                result = filebrowser.inspect(req)
            elif req.get("action") == "catalog":
                import hotops

                result = hotops.catalog()
            elif req.get("action") == "container_accounts":
                # Somebody looks at the accounts of a lab: those who are new in its container are on the list from now on.
                look_first(req.get("lab"))
                result = __import__("container_accounts").view(req)
            elif req.get("action") in {
                "provision_plans",
                "provision_submit",
                "provision_prepare",
            }:
                import lifecycle

                result = (
                    lifecycle.plans()
                    if req["action"] == "provision_plans"
                    else lifecycle.prepare(req)
                    if req["action"] == "provision_prepare"
                    else lifecycle.submit(req)
                )
                CACHE.clear()
            elif req.get("action") in {
                "metadata",
                "container_rename",
                "account_metadata",
                "account_create",
                "account_ssh_on",
                "account_ssh_off",
                "account_admin_on",
                "account_admin_off",
                "account_home",
                "account_number",
                "account_restore",
                "account_forget",
                "lab_separate",
                "account_backup",
                "account_delete",
                "lab_restart",
                "account_password",
                "lab_share",
                "environment_apply",
                "gpu_reconfigure",
                "maintenance_restart",
                "maintenance_recreate",
                "resources",
                "backup",
                "adduser",
                "profile_save",
                "register",
            }:
                import hotops

                look_first(req.get("lab") or "", held=True)
                result = hotops.dispatch(req)
                CACHE.clear()
            else:
                look_first(req.get("lab") or "", held=True)
                result = operate(req)
        if req.get("action") not in {
            "status",
            "docker_detail",
            "docker_logs",
            "docker_disk",
            "catalog",
            "container_accounts",
            "provision_sources",
            "records",
            "telemetry",
            "storage_usage",
            "files",
        }:
            audit(req.get("action"), req.get("lab"), req.get("user"), "ok", changed)
        response = {"ok": True, "data": result}
    except Exception as e:
        if req.get("action") not in {
            "status",
            "docker_detail",
            "docker_logs",
            "docker_disk",
            "catalog",
            "container_accounts",
            "provision_sources",
            "records",
            "telemetry",
            "storage_usage",
            "files",
        }:
            audit(
                req.get("action"),
                req.get("lab"),
                req.get("user"),
                "denied" if isinstance(e, PermissionError) else "failed",
            )
        response = {
            "ok": False,
            "error": str(e)
            if isinstance(e, (PermissionError, ValueError, AssertionError))
            else "관리 작업 실패. 서버 로그를 확인하세요.",
        }
    return response


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            self.connection.settimeout(150)
            raw = self.rfile.readline(8193)
            if len(raw)>8192: raise ValueError("Request too large")
            import linux_auth
            response = linux_auth.handle(json.loads(raw))
        except Exception:
            response = {"ok": False, "error": "Linux 계정 인증 또는 관리 요청을 확인하세요."}
        self.wfile.write((json.dumps(response, ensure_ascii=False)+"\n").encode())


if __name__ == "__main__":
    os.umask(0o077)
    pathlib.Path(SOCK).unlink(missing_ok=True)
    with socketserver.ThreadingUnixStreamServer(SOCK, Handler) as server:
        import grp

        os.chown(SOCK, 0, grp.getgrnam("h200-console").gr_gid)
        os.chmod(SOCK, 0o660)
        __import__("telemetry").start()
        __import__("certificate").start()
        server.serve_forever()
