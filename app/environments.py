"""Prepare an official NVIDIA environment before interrupting any researcher."""

import json, pathlib, re, shutil, threading, time, uuid
import container_accounts, hotops, maintenance, permissions, reconfigure, shared_etc

PROVIDERS = {"cuda": "nvidia/cuda", "pytorch": "nvcr.io/nvidia/pytorch"}
# Takes the setuid and setgid bits from every program of an image but passwd.
ONLY_PASSWD = "find / -xdev -type f -perm /6000 ! -path /usr/bin/passwd -exec chmod a-s {} +"


def reference(provider, tag):
    if provider not in PROVIDERS or not re.fullmatch(
        "[A-Za-z0-9_.-]{1,100}", tag or ""
    ):
        raise ValueError("공식 이미지와 태그를 선택하세요.")
    if provider == "cuda" and "ubuntu" not in tag.lower():
        raise ValueError("SSH 연구환경 구성에는 Ubuntu 기반 이미지를 선택하세요.")
    return PROVIDERS[provider] + ":" + tag


def submit(req):
    key, profile = permissions.requested(req)
    req = dict(req, root_access="yes" if profile["container_sudo"] else "no")
    c, s, u, o = hotops.authorize(req)
    source = reference(req.get("image_provider"), req.get("image_tag"))
    if (
        req.get("ack_downtime") != "yes"
        or req.get("ack_recreate") != "yes"
        or req.get("ack_environment") != "yes"
    ):
        raise ValueError("개발환경 교체와 작업 중단을 확인하세요.")
    objects = [hotops.obj(hotops.name(s, account)) for account in s["users"]]
    if reconfigure.fingerprint(objects) != req.get("expected_fingerprint"):
        raise ValueError("환경 상태가 변경되었습니다. 화면을 새로 열어 확인하세요.")
    for account, original in zip(s["users"], objects):
        maintenance.validate(s, account, original)
    if not hotops.JOB_LOCK.acquire(blocking=False):
        raise ValueError("다른 관리 작업이 진행 중입니다.")
    job = dict(
        id=uuid.uuid4().hex[:12],
        kind="environment",
        lab=req["lab"],
        state="queued",
        time=time.strftime("%Y-%m-%d %H:%M:%S"),
        message="공식 개발환경 준비 중",
    )
    (hotops.STATE / "jobs").mkdir(exist_ok=True)
    try:
        hotops.save(hotops.STATE / "jobs" / (job["id"] + ".json"), job)
        threading.Thread(
            target=worker, args=(dict(req), source, objects, s, job), daemon=True
        ).start()
    except Exception:
        hotops.JOB_LOCK.release()
        raise
    return {
        "message": "공식 이미지 준비를 시작했습니다. 준비 검증 후 연구실 환경을 교체합니다."
    }


def worker(req, source, objects, spec, job):
    stage = hotops.STATE / "image-builds" / job["id"]
    images, folders = {}, {}

    def progress(message):
        job.update(state="running", message=message)
        hotops.save(hotops.STATE / "jobs" / (job["id"] + ".json"), job)

    try:
        stage.mkdir(parents=True, mode=0o700)
        progress("공식 이미지 다운로드 중")
        hotops.run("docker", "pull", source, timeout=1800)
        base = hotops.build_source(source)
        built, boxes = set(), {user["name"]: box["Id"] for user, box in zip(spec["users"], objects)}
        elevated = req.get("root_access") == "yes"
        # People change their passwords with passwd where the accounts are in the laboratory's
        # own /etc, so its container runs without no-new-privileges. They also keep their
        # groups, and somebody may be in sudo from before. For ordinary users passwd is
        # therefore the only setuid program that stays in the image.
        only_passwd = spec.get("account_backend") == "native_etc" and not elevated
        for old in objects:
            if old["Id"] in built:
                continue
            built.add(old["Id"])
            etc = shared_etc.folder(spec, old)
            if etc:
                # The image can have taken half an hour, and people make and remove accounts in the container meanwhile.
                spec = container_accounts.current(spec)
            # The image is made with one account of the container. Its ID and number have to suit every image, and those
            # of an account that was made by hand need not. The first one with a number from here does.
            fit = [
                user for user in spec["users"]
                if boxes.get(user["name"], old["Id"]) == old["Id"] and "missing" not in user and user["uid"] and re.fullmatch("[a-zA-Z][a-zA-Z0-9_-]{1,30}", user["name"])
            ]
            if not fit:
                raise shared_etc.Refused("영어로 시작하는 ID의 계정이 하나는 있어야 개발환경을 바꿀 수 있습니다.")
            user = max(fit, key=lambda account: account["uid"] >= 12000)
            name = user["name"]
            uid = int(user["uid"])
            admins = permissions.administrators(spec) if spec.get("account_layout") == "shared" else [name]
            if not all(container_accounts.NAME.fullmatch(account) for account in admins):
                raise ValueError("Account name is not compatible")
            work = stage / name
            work.mkdir()
            (work / "entrypoint.sh").write_text(
                (pathlib.Path(__file__).parent / "research-entrypoint.sh").read_text()
            )
            (work / "research.sh").write_text(
                "export PATH=/opt/conda/bin:$PATH\nexport TMPDIR=$HOME/.tmp\nexport XDG_CACHE_HOME=$HOME/.cache\nexport CONDA_ENVS_PATH=$HOME/.conda/envs\n"
            )
            rules = " ".join(f"'{admin} ALL=(ALL) NOPASSWD:ALL'" for admin in admins)
            sudo = (
                f"RUN printf '%s\\n' {rules} > /etc/sudoers.d/research && chmod 440 /etc/sudoers.d/research\n"
                if elevated
                else ""
            )
            (work / "Dockerfile").write_text(
                f"FROM {base}\nUSER root\nRUN command -v apt-get && apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends openssh-server sudo python3 python3-venv python3-pip git ca-certificates && rm -rf /var/lib/apt/lists/*\nRUN groupadd -g {uid} {name} && useradd -u {uid} -g {uid} -M -s /bin/bash {name}\nCOPY entrypoint.sh /usr/local/sbin/research-entrypoint\nCOPY research.sh /etc/profile.d/research.sh\nRUN chmod 755 /usr/local/sbin/research-entrypoint && chmod 644 /etc/profile.d/research.sh\nENV RESEARCH_USER={name}\n"
                + sudo
                + (f"RUN {ONLY_PASSWD}\n" if only_passwd else "")
            )
            progress("사용자 개발환경 구성 중")
            image = hotops.run(
                "docker",
                "build",
                "-q",
                "--memory=4g",
                "--cpu-quota=200000",
                str(work),
                timeout=1800,
            )
            hotops.run(
                "docker",
                "run",
                "--rm",
                "--network=none",
                "--entrypoint",
                "/bin/sh",
                image,
                "-c",
                "id "
                + name
                + " && test -x /usr/sbin/sshd && test -x /usr/local/sbin/research-entrypoint"
                + (
                    ' && test -u /usr/bin/passwd && ! test -u "$(command -v sudo)"'
                    if only_passwd
                    else ""
                )
                + (" && " + shared_etc.CUDA_CHECK if etc else ""),
                timeout=30,
            )
            container = old["Name"].lstrip("/")
            images[container] = image
            if etc:
                folders[container] = shared_etc.unpack(image, work)
                shared_etc.check(etc, folders[container], container_accounts.current(spec)["users"])
        progress("개발환경 교체 중")
        request = dict(
            req,
            gpu_selection=",".join(
                str(i) for i in spec.get("indices", [spec["index"]])
            ),
        )
        reconfigure.apply(
            request,
            images=images,
            lock_owned=True,
            source_image=source,
            root_access=elevated,
            only_passwd=only_passwd,
            folders=folders,
        )
        # Persist only observed/configured environment facts, never carry old version text forward.
        try:
            info = hotops.run(
                "docker",
                "exec",
                objects[0]["Name"].lstrip("/"),
                "/bin/sh",
                "-c",
                "python3 --version; if command -v conda >/dev/null 2>&1; then conda --version; fi",
                timeout=20,
            )
            path = hotops.ETC / "web.json"
            config = json.loads(path.read_text())
            profile = config.setdefault("document_labs", {}).setdefault(req["lab"], {})
            profile.update(
                schema_version=1,
                environment_ko=source + "\n" + info,
                environment_en=source + "\n" + info,
                permissions_ko="컨테이너 내부 sudo 사용 가능. 호스트 Docker 관리 권한 없음."
                if req.get("root_access") == "yes"
                else "일반 사용자 환경. 호스트 Docker 관리 권한 없음.",
                permissions_en="Container sudo access. No host Docker administration."
                if req.get("root_access") == "yes"
                else "Standard user environment. No host Docker administration.",
            )
            meta = path.stat()
            temp = path.with_suffix(".next")
            temp.write_text(json.dumps(config, ensure_ascii=False, indent=2))
            __import__("os").chmod(temp, meta.st_mode & 0o777)
            __import__("os").chown(temp, meta.st_uid, meta.st_gid)
            temp.replace(path)
            job.update(state="complete", message="개발환경 교체 완료")
        except Exception:
            job.update(
                state="complete",
                message="개발환경 교체 완료 · 안내서 환경 정보 확인 필요",
            )
        shutil.rmtree(stage)
    except shared_etc.Refused as reason:
        job.update(state="failed", message=str(reason))
    except Exception:
        job.update(
            state="failed",
            message="개발환경 교체 중단. 작업 기록과 복구 상태를 확인하세요.",
        )
        __import__("logging").exception(
            "Environment update failed for lab %s", req["lab"]
        )
    finally:
        for unpacked in folders.values():
            shutil.rmtree(unpacked, ignore_errors=True)
        hotops.save(hotops.STATE / "jobs" / (job["id"] + ".json"), job)
        hotops.JOB_LOCK.release()
