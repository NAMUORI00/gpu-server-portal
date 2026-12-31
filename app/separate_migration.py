"""Split a shared lab into per-user containers without moving personal data."""
import contextlib
import copy
import logging
import os
import pathlib
import re
import shutil
import socket
import subprocess
import threading
import time
import uuid

import hotops
import lifecycle
import maintenance
import reconfigure
import recovery
import shared_etc
from shared_accounts import DATABASES, validate_shared
from shared_migration import require_idle


def account_database(text, key, name, members):
    rows = []
    for line in filter(None, text.split("\n")):
        row = line.split(":")
        if row[0] in members and row[0] != name:
            continue
        if key in ("group", "gshadow"):
            row[3] = ",".join(x for x in row[3].split(",") if x not in members or x == name)
        if key == "shadow" and row[0] != name:
            row[1] = "!"
        rows.append(":".join(row))
    return "\n".join(rows) + "\n"


def check(spec, container):
    """Where the SSH host keys are, the number of the laboratory's group and the account files of every account.

    Refuses whatever would go wrong with the accounts once the shared container is off. It is asked while that still
    runs and again when it is off: until then somebody can change a password, and whoever is root in the container can
    write to all of the laboratory's disk.
    """
    root = pathlib.Path(spec["storage"]).resolve()
    if os.path.lexists(root / "shared"):
        raise ValueError("공동 자료 폴더가 이미 있습니다. 연결 대상을 먼저 확인하세요.")
    for user in spec["users"]:
        home = root / user["name"]
        if home.is_symlink() or not home.is_dir() or home.stat().st_uid != user["uid"]:
            raise ValueError("개인 폴더 소유자와 경로를 확인하세요.")
    keys = next((pathlib.Path(m["Source"]) for m in container["Mounts"] if m["Destination"] == "/etc/research-ssh"), None)
    # On this disk a link can have taken the place of the folder. It would lead to a folder of the server.
    astray = keys and any(map(keys.is_relative_to, (spec["storage"], root))) and not keys.resolve().is_relative_to(root)
    if not keys or astray or not keys.is_dir():
        raise ValueError("공용 컨테이너의 영구 계정·저장 연결이 일치하지 않습니다.")
    # The new files are small, but on a full disk not even they could be written.
    if shutil.disk_usage(root).free < 64 * 1024**2:
        raise ValueError("연구실 디스크에 빈 공간이 부족해 나누지 않았습니다.")

    place = shared_etc.folder(spec, container) or root / ".admin/shared"
    registered = {user["name"]: (user["name"], str(user["uid"]), "/home/" + user["name"]) for user in spec["users"]}
    try:
        tables = {key: shared_etc.rows(place / key) for key in DATABASES}
        listed = [(row[0], row[2], row[5]) for row in tables["passwd"]]
        with_password = {row[0] for row in tables["shadow"] if row[1][:1] not in ("", "!", "*")}
        gid = next((int(row[2]) for row in tables["group"] if row[0] == "orvia-research"), None)
        texts = {key: "\n".join(map(":".join, table)) for key, table in tables.items()}
        files = {name: {key: account_database(texts[key], key, name, set(registered)) for key in DATABASES} for name in registered}
    except (OSError, ValueError, IndexError) as problem:
        raise ValueError("연구실의 계정 파일을 읽지 못해 나누지 않았습니다. 서버에서 확인하세요.") from problem
    if gid is None:
        raise ValueError("연구실 SSH 허용 그룹이 없습니다.")

    def refuse(reason, names):
        # Whoever was root in the container can have written anything into the files.
        if names:
            raise ValueError(reason + ": " + ", ".join(re.sub(r"[^\w.-]", "?", name) for name in dict.fromkeys(names)))

    def has_folder(home):
        """The laboratory's disk is the /home of the shared container."""
        parts = pathlib.PurePath(home).parts
        return parts[:2] == ("/", "home") and any(os.path.lexists(root / part) for part in parts[2:3])

    changed = set(registered.values()) ^ {entry for entry in listed if entry[0] in registered}
    refuse("컨테이너 안에서 지워졌거나 번호나 개인 폴더가 바뀐 계정이 있어 나누지 않았습니다", sorted(entry[0] for entry in changed))
    # Images bring accounts along that nobody uses: without a password, and without a folder on this disk.
    refuse("대시보드에 등록되지 않은 계정은 나눈 뒤에 쓸 컨테이너가 없어 나누지 않았습니다", [
        name for name, _, home in listed
        if name not in registered and name != "root" and (name in with_password or has_folder(home))
    ])
    return keys, gid, files


def validate(req):
    c, spec, user, obj = hotops.authorize(req)
    validate_shared(spec, obj)
    if req.get("ack_downtime") != "yes" or req.get("ack_recreate") != "yes":
        raise ValueError("접속 종료와 사용자별 컨테이너 전환을 확인하세요.")
    if reconfigure.fingerprint([obj]) != req.get("expected_fingerprint"):
        raise ValueError("환경 상태가 변경되었습니다. 화면을 새로 열어 확인하세요.")
    if len({hotops.name(spec, u) for u in spec["users"]}) != 1:
        raise ValueError("단일 공용 컨테이너에서만 분리할 수 있습니다.")
    if not obj["HostConfig"].get("ReadonlyRootfs"):
        raise ValueError("시스템 변경 내용이 있는 환경은 별도 스냅샷 이전이 필요합니다.")
    # Before the people are asked to sign out for nothing.
    check(spec, obj)
    require_idle(spec)
    # Avoid interrupting an SSH/CPU job that began since the GPU check.
    uids = {str(u["uid"]) for u in spec["users"]}
    rows = hotops.run("docker", "top", obj["Id"], "-eo", "uid,pid,comm").splitlines()[1:]
    if any(row.split()[0] in uids for row in rows if row.split()):
        raise ValueError("접속 또는 사용자 실행 작업이 있습니다. 로그아웃·작업 종료 후 전환하세요.")
    return c, spec, user, obj


def submit(req):
    validate(req)
    if not hotops.JOB_LOCK.acquire(blocking=False):
        raise ValueError("다른 관리 작업이 진행 중입니다.")
    job = dict(id=uuid.uuid4().hex[:12], lab=req["lab"], kind="layout", state="queued", time=time.strftime("%Y-%m-%d %H:%M:%S"), message="사용자별 환경 준비 중")
    try:
        (hotops.STATE / "jobs").mkdir(exist_ok=True)
        hotops.save(hotops.STATE / "jobs" / (job["id"] + ".json"), job)
        threading.Thread(target=worker, args=(dict(req), job), daemon=True).start()
    except Exception:
        hotops.JOB_LOCK.release()
        raise
    return {"message": "사용자별 컨테이너 전환을 시작했습니다. 개인 파일과 비밀번호는 유지됩니다."}


def remove(networks, folder=None, shared=None):
    """Take away what a split has made that did not succeed. A shared folder that has files by now stays."""
    for network in networks:
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            hotops.run("docker", "network", "rm", network)
    if folder:
        shutil.rmtree(folder, ignore_errors=True)
    if shared:
        with contextlib.suppress(OSError):
            shared.rmdir()


def worker(req, job):
    created = []
    networks = []
    made = {}
    files = {}
    renamed = False
    paused = False
    policy_saved = False
    api = ""
    try:
        c, spec, selected, original = validate(req)
        previous = copy.deepcopy(c)
        root = pathlib.Path(spec["storage"])
        token = job["id"]
        admin_root = root / ".admin" / ("separate-" + token)
        common = root / "shared"
        # The account that keeps the port also keeps the name of the container, unless another account gets that name.
        old_name = original["Name"].lstrip("/")
        names = {u["name"]: "lh-" + req["lab"] + "-" + u["name"] for u in spec["users"]}
        if old_name not in names.values():
            names[selected["name"]] = old_name
        bind_ip = original["HostConfig"]["PortBindings"]["2222/tcp"][0].get("HostIp") or "0.0.0.0"
        reserved = {u["port"] for s in c["labs"].values() for u in s["users"]}
        prepared = []
        for i, user in enumerate(spec["users"]):
            name = user["name"]
            if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{1,30}", name):
                raise ValueError("계정 ID 형식을 확인하세요.")
            home = root / name
            admin = admin_root / name
            container = names[name]
            if name == selected["name"]:
                port = selected["port"]
            else:
                port = None
                for candidate in range(2201, 65000):
                    if candidate in reserved:
                        continue
                    with socket.socket() as probe:
                        try:
                            probe.bind((bind_ip, candidate))
                            port = candidate
                            break
                        except OSError:
                            continue
                if port is None:
                    raise ValueError("사용 가능한 SSH 포트가 없습니다.")
            reserved.add(port)
            net = "ov-" + token + "-" + str(i)
            networks.append(net)
            bridge = "ov" + token[:8] + str(i)
            hotops.run("docker", "network", "create", "--driver", "bridge", "--label", "labharbor.lab=" + req["lab"], "--opt", "com.docker.network.bridge.name=" + bridge, "--opt", "com.docker.network.bridge.enable_icc=false", net)
            lifecycle.firewall(dict(uid=user["uid"], bridge=bridge, chain="OV" + token[:8] + str(i)))
            body = maintenance.create_payload(original)
            body.update(Hostname=container, WorkingDir="/home/" + name, Entrypoint=["/usr/local/sbin/research-entrypoint"], Cmd=[])
            body["Env"] = [e for e in body.get("Env", []) if e.split("=",1)[0] not in ("RESEARCH_USER","HOME","USER","LOGNAME")] + ["RESEARCH_USER=" + name,"HOME=/home/" + name,"USER=" + name,"LOGNAME=" + name]
            body["Labels"] = {**body.get("Labels", {}), "labharbor.lab": req["lab"], "orvia.account": name}
            h = body["HostConfig"]
            h["Binds"] = None
            h["Mounts"] = [dict(Type="bind", Source=str(home), Target="/home/" + name, ReadOnly=False),dict(Type="bind",Source=str(common),Target="/shared",ReadOnly=False)]
            h["Mounts"] += [dict(Type="bind",Source=str(admin/key),Target="/etc/"+key,ReadOnly=True) for key in DATABASES]
            h["Mounts"] += [dict(Type="bind",Source=str(admin/"entrypoint.sh"),Target="/usr/local/sbin/research-entrypoint",ReadOnly=True),dict(Type="bind",Source=str(admin/"ssh"),Target="/etc/research-ssh",ReadOnly=True)]
            if spec.get("account_backend") == "native_etc" and not user.get("root_access", spec.get("root_access")):
                # The merge left this option out for passwd, which cannot write to account files of this kind.
                h["SecurityOpt"] = [v for v in h.get("SecurityOpt") or [] if not v.startswith("no-new-privileges")] + ["no-new-privileges:true"]
            h["NetworkMode"] = net
            h["PortBindings"] = {"2222/tcp":[dict(HostIp=bind_ip,HostPort=str(port))]}
            body["NetworkingConfig"] = {"EndpointsConfig":{net:{}}}
            prepared.append((dict(user,container=container,port=port,credential_dir=str(admin.relative_to(root))),body))
        # No existing environment is stopped before everything that can be refused has been asked once more.
        validate(req)
        active = recovery.pause(spec)
        paused = True
        api = "/v" + maintenance.engine("GET", "/version")["ApiVersion"]
        retained = old_name + "-rollback-" + token
        maintenance.engine("POST",api+"/containers/"+original["Id"]+"/stop?t=15")
        maintenance.engine("POST",api+"/containers/"+original["Id"]+"/rename?name="+retained)
        renamed = True
        # Nothing is written to the laboratory's disk before this: see check().
        old_keys, gid, accounts = check(spec, original)
        admin_root.mkdir(mode=0o700)
        made["folder"] = admin_root
        hotops.save(admin_root / "policy-before.json", previous["labs"][req["lab"]])
        hotops.save(admin_root / "container-before.json", original)
        common.mkdir(mode=0o2770)
        made["shared"] = common
        os.chown(common, 0, gid)
        common.chmod(0o2770)
        for name, databases in accounts.items():
            admin = admin_root / name
            admin.mkdir(mode=0o700)
            for key, text in databases.items():
                path = admin / key
                path.write_text(text, encoding="utf-8", errors="surrogateescape")
                path.chmod(0o600 if key in ("shadow", "gshadow") else 0o644)
            entry = admin / "entrypoint.sh"
            entry.write_text(pathlib.Path(__file__).with_name("research-entrypoint.sh").read_text())
            entry.chmod(0o755)
            if name == selected["name"]:
                # A link stays a link: here it could lead to a file of the server.
                shutil.copytree(old_keys, admin / "ssh", symlinks=True)
            else:
                (admin / "ssh").mkdir(mode=0o700)
                hotops.run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(admin / "ssh/ssh_host_ed25519_key"))
        for user, body in prepared:
            job.update(state="running",message="사용자별 환경 시작: " + user["name"])
            hotops.save(hotops.STATE/"jobs"/(token+".json"),job)
            new = maintenance.engine("POST",api+"/containers/create?name="+user["container"],body)["Id"]
            created.append(new)
            maintenance.engine("POST",api+"/containers/"+new+"/start")
            for attempt in range(20):
                try:
                    hotops.run("docker","exec",new,"/usr/sbin/sshd","-t","-f","/run/sshd_config")
                    break
                except Exception:
                    if attempt==19: raise
                    time.sleep(0.5)
            visible = hotops.run("docker","exec","--user",str(user["uid"]),new,"nvidia-smi","--query-gpu=uuid","--format=csv,noheader")
            if set(visible.splitlines()) != set(spec.get("gpus",[spec["gpu"]])):
                raise ValueError("GPU 격리 검증 실패")
            after = hotops.obj(new)
            if not after["State"]["Running"] or after["Image"] != original["Image"]:
                raise ValueError("개발환경 검증 실패")
        spec["users"] = [u for u, _ in prepared]
        spec["account_layout"] = "separate"
        spec["shared_folder"] = str(common)
        spec["shared_gid"] = gid
        spec.pop("shared_container",None)
        # Every account has files of its own now, whatever the shared container had.
        spec.pop("account_backend",None)
        files = recovery.install(req["lab"],spec,[hotops.obj(n) for n in created])
        latest = hotops.cfg()
        if latest["labs"][req["lab"]] != previous["labs"][req["lab"]]:
            raise ValueError("연구실 설정이 변경되어 이전 환경으로 복구합니다.")
        latest["labs"][req["lab"]] = spec
        hotops.save(hotops.ETC/"policy.json",latest)
        policy_saved = True
        job.update(state="complete",message="사용자별 컨테이너 전환 완료 · 개인 자료와 비밀번호 유지",ports={u["name"]:u["port"] for u,_ in prepared},retained=retained)
    except Exception as error:
        logging.exception("Laboratory split failed for %s", req.get("lab"))
        try:
            if files: recovery.restore(files)
            if policy_saved:
                latest = hotops.cfg()
                latest["labs"][req["lab"]] = previous["labs"][req["lab"]]
                hotops.save(hotops.ETC/"policy.json",latest)
            for new in reversed(created):
                maintenance.engine("DELETE",api+"/containers/"+new+"?force=true&v=false")
            if renamed:
                maintenance.engine("POST",api+"/containers/"+original["Id"]+"/rename?name="+old_name)
            if paused and not hotops.obj(original["Id"])["State"]["Running"]:
                maintenance.engine("POST",api+"/containers/"+original["Id"]+"/start")
            remove(networks, **made)
            job.update(state="failed",message=str(error) if isinstance(error,ValueError) else "분리 실패 · 기존 환경 복구 상태를 확인하세요.")
        except Exception:
            logging.exception("The way back from a failed split failed for %s", req.get("lab"))
            job.update(state="failed",message="분리 복구 확인 필요 · 관리 기록을 확인하세요.")
    finally:
        try:
            if paused: recovery.resume(spec,active)
            hotops.save(hotops.STATE/"jobs"/(job["id"]+".json"),job)
        finally:
            hotops.JOB_LOCK.release()
