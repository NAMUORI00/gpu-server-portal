/* The window that opens before anything on the server changes: what will be done and to whom, what stops and what stays.
   Every form with data-review passes through it, unless that says "none" because nothing is lost by what was chosen.
   data-review-note adds a warning that only this one form needs, data-shared-with names the GPUs a lab keeps sharing and
   with whom. */
(() => {
  const approved = new WeakSet();
  const bound = new WeakSet();
  // These touch every account of the lab, listed under 계정; naming one of them would mislead.
  const WHOLE_LAB = ["lab_restart", "maintenance_restart", "maintenance_recreate", "container_rename", "environment_apply", "backup", "lab_separate", "lab_share"];
  // data-current of a form is what one of its fields holds now. The window shows it as "now → then".
  const CURRENT = { grow: "size_gb", metadata: "title", container_rename: "container_name", gpu_reconfigure: "gpu_selection" };

  // What a change does, the hard part first: bad and warn stop or remove something, info is good to know, ok stays as it is.
  const CUT = "컨테이너를 새로 만드는 동안 접속과 실행 중인 작업이 끊깁니다.",
    KEPT = "저장한 파일은 그대로입니다.",
    LEFT_ALONE = "접속 중인 계정이나 실행 중인 작업이 있으면 시작하지 않습니다.",
    OLD_KEPT = "계정, 비밀번호, 개인 폴더는 그대로입니다. 이전 컨테이너는 디스크 정리에서 지울 때까지 보관합니다.";
  const RESTART = [
    ["warn", "모든 계정의 접속과 실행 중인 작업이 끊깁니다."],
    ["info", "GPU를 쓰는 작업이 있으면 시작하지 않습니다."],
    ["ok", "저장한 파일과 설치한 패키지는 남습니다."],
  ];
  const EFFECTS = {
    gpu_reconfigure: [
      ["warn", CUT],
      ["ok", "계정, SSH 포트, 저장한 파일, 설치한 패키지는 그대로입니다."],
    ],
    grow: [
      ["ok", "켜 둔 채로 늘립니다. 파일과 실행 중인 작업은 그대로입니다."],
      ["info", "늘린 용량은 다시 줄일 수 없습니다."],
    ],
    provision_prepare: [["ok", "아직 만들지 않습니다. 다음 화면에서 확인한 뒤 만듭니다."]],
    provision_apply: [["ok", "새 연구실을 만듭니다. 다른 연구실은 그대로입니다."]],
    container_rename: [["ok", "컨테이너 이름만 바뀝니다. SSH 포트와 실행 중인 작업은 그대로입니다."]],
    lab_restart: RESTART,
    maintenance_restart: RESTART,
    maintenance_recreate: [
      ["warn", CUT],
      ["ok", "계정, SSH 포트, 저장한 파일, 설치한 패키지는 그대로입니다."],
      ["ok", "이전 컨테이너는 디스크 정리에서 지울 때까지 보관합니다."],
    ],
    lab_separate: [
      ["warn", "SSH 포트가 계정마다 달라집니다."],
      ["info", LEFT_ALONE],
      ["ok", OLD_KEPT],
    ],
    lab_share: [
      ["warn", "SSH 포트가 하나로 바뀝니다."],
      ["info", LEFT_ALONE],
      ["ok", OLD_KEPT],
    ],
    environment_apply: [
      ["warn", CUT],
      ["warn", "기본 개발도구와 시스템 패키지는 새 이미지의 것으로 바뀝니다."],
      ["ok", "계정과 개인 폴더의 파일은 그대로입니다."],
    ],
    backup: [
      ["ok", "접속과 실행 중인 작업은 끊기지 않습니다."],
      ["info", "백업하는 동안 바뀐 파일은 앞뒤가 맞지 않을 수 있습니다. 학습 결과를 저장한 뒤에 시작하세요."],
    ],
    account_create: [["ok", "다른 계정과 실행 중인 작업은 그대로입니다."]],
    account_ssh_on: [
      ["info", "이 계정으로 SSH에 접속할 수 있게 됩니다."],
      ["ok", "비밀번호, 파일, 다른 계정은 그대로입니다."],
    ],
    account_ssh_off: [
      ["warn", "이 계정으로 새로 접속할 수 없게 됩니다."],
      ["ok", "이미 열려 있는 접속과 실행 중인 작업은 끊기지 않습니다."],
    ],
    account_admin_on: [
      ["warn", "컨테이너의 모든 설정과 다른 계정의 파일을 보고 바꿀 수 있게 됩니다."],
      ["info", "다음 접속부터 sudo를 쓸 수 있습니다."],
      ["ok", "서버와 다른 연구실은 바꿀 수 없습니다."],
    ],
    account_admin_off: [
      ["warn", "다음 접속부터 sudo를 쓸 수 없습니다."],
      ["ok", "이미 관리자로 하고 있는 작업은 끊기지 않습니다."],
    ],
    account_home: [["ok", "계정 ID와 비밀번호는 그대로입니다."]],
    account_number: [["ok", "계정 ID와 비밀번호는 그대로입니다."]],
    account_restore: [
      ["info", "비밀번호는 다시 정해야 합니다."],
      ["ok", "다른 계정과 실행 중인 작업은 그대로입니다."],
    ],
    account_forget: [
      ["warn", "이 화면에 적어 둔 이름, 학번 같은 계정 정보도 지웁니다."],
      ["ok", "컨테이너는 그대로입니다."],
    ],
    account_password: [["ok", "다음 접속부터 새 비밀번호를 씁니다. 지금 열려 있는 접속은 끊기지 않습니다."]],
    account_backup: [
      ["ok", "개인 폴더와 계정 정보를 보관합니다."],
      ["info", "이 계정의 접속이나 실행 중인 작업이 있으면 시작하지 않습니다."],
    ],
    account_delete: [["ok", "다른 계정은 그대로입니다."]],
    telemetry_retention: [
      ["bad", "새 보관 기간보다 오래된 기록을 영구 삭제합니다."],
      ["info", "기록 파일의 크기는 줄지 않고, 빈자리는 새 기록에 다시 씁니다."],
    ],
  };
  const LIMITS = {
    release: [
      ["warn", "한도를 없애려면 컨테이너를 새로 만들어야 합니다. 접속과 실행 중인 작업이 끊깁니다."],
      ["ok", KEPT],
    ],
    shrink: [
      ["warn", "메모리 한도를 줄이려면 다시 시작해야 합니다. 접속과 실행 중인 작업이 끊깁니다."],
      ["ok", KEPT],
    ],
    live: [["ok", "다시 시작하지 않고 바로 적용합니다."]],
  };
  // The same action where it does something else than usual.
  const instead = (action, form, fields) =>
    action === "lab_restart" && form.dataset.stopped !== undefined
      ? [["ok", "꺼져 있는 컨테이너를 켭니다."]]
      : action === "lab_share" && fields.get("ack_idle_sessions") === "yes"
        ? EFFECTS.lab_share.map((line) => (line[1] === LEFT_ALONE ? ["warn", "확인한 접속과 쉬고 있는 프로그램을 끝냅니다."] : line))
        : action === "disk_cleanup"
          ? [...linesOf(form, CLEANED), ["ok", "실행 중인 컨테이너, 연구실 파일, 볼륨은 그대로입니다."]]
          : OF_ACCOUNT[action]
            ? [...linesOf(form, OF_ACCOUNT[action]).flat(), ...EFFECTS[action]].sort((a, b) => HARD.indexOf(a[0]) - HARD.indexOf(b[0]))
            : null;
  // The lines that only some of these forms need, as their data-kinds says.
  const linesOf = (form, lines) => (form.dataset.kinds || "").split(" ").flatMap((kind) => (lines[kind] ? [lines[kind]] : []));
  // What a change does to an account depends on how the account is (account_view.py).
  const SAVED = ["info", "지우기 전에 백업을 만들고 확인합니다. 백업은 연구실 디스크에 남아 빈 용량이 늘지 않습니다."],
    BARE = [
      ["bad", "로그인 계정을 지웁니다."],
      ["info", "지우기 전에 계정 정보를 백업합니다."],
    ];
  const HARD = ["bad", "warn", "info", "ok"];
  const OF_ACCOUNT = {
    account_ssh_on: {
      locked: [["warn", "잠긴 계정입니다. 잠금도 함께 풀립니다."]],
      expired: [["warn", "사용 기간이 끝난 계정입니다. 기간 제한도 함께 없앱니다."]],
      empty: [["warn", "비밀번호가 없는 계정입니다. 켠 뒤 비밀번호 변경에서 정하세요."]],
      shell: [["warn", "로그인하지 않게 만든 계정입니다. 로그인할 수 있게 바꿉니다."]],
    },
    account_admin_on: { empty: [["warn", "비밀번호가 없는 계정입니다. sudo를 쓰려면 비밀번호 변경에서 정하세요."]] },
    account_home: {
      none: [["info", "개인 폴더를 새로 만듭니다."]],
      shared: [["info", "이 계정만 쓰는 개인 폴더를 새로 만듭니다. 지금 함께 쓰는 폴더는 그대로 둡니다."]],
      left: [["warn", "개인 폴더에 있는 파일의 주인을 이 계정으로 바꿉니다."]],
      aside: [["info", "개인 폴더를 제자리로 옮기고, 이전 위치에서도 열리게 연결해 둡니다."]],
      outside: [
        ["info", "개인 폴더를 연구실 디스크로 옮기고, 이전 위치에서도 열리게 연결해 둡니다."],
        ["info", "이 계정의 접속이나 실행 중인 작업이 있으면 시작하지 않습니다."],
      ],
    },
    account_number: {
      root: [["warn", "root와 같은 권한이 없어집니다. 관리자 권한이 필요하면 따로 주세요."]],
      other: [["warn", "실행 중인 이 계정의 작업은 개인 폴더에 더 저장하지 못합니다. 작업을 끝낸 뒤에 바꾸세요."]],
      files: [["info", "개인 폴더에 있는 파일의 주인도 새 번호로 바꿉니다. 다른 곳에 있는 파일은 바꾸지 않습니다."]],
      new: [["info", "개인 폴더도 새로 만듭니다."]],
    },
    account_restore: {
      new: [["info", "개인 폴더도 새로 만듭니다."]],
      left: [["ok", "남아 있는 개인 폴더를 다시 씁니다."]],
    },
    account_forget: { left: [["ok", "개인 폴더는 연구실 디스크에 남습니다."]] },
    account_delete: {
      whole: [["bad", "로그인 계정과 개인 폴더를 지웁니다."], SAVED],
      left: [["bad", "남아 있는 개인 폴더를 지웁니다."], SAVED],
      bare: BARE,
      apart: [...BARE, ["ok", "지금 쓰는 폴더의 파일은 그대로 남습니다."]],
    },
  };
  // A clean-up says what goes with the kinds of things that were chosen.
  const CLEANED = {
    container: ["bad", "컨테이너 안에만 저장한 파일도 함께 삭제됩니다. 되돌릴 수 없습니다."],
    before: ["warn", "합치거나 바꾸기 전의 컨테이너로 되돌릴 수 없게 됩니다."],
    own_image: ["warn", "이 서버에서 만든 이미지는 다시 내려받을 수 없습니다."],
    image: ["info", "내려받은 이미지는 필요할 때 다시 내려받을 수 있습니다."],
    cache: ["info", "다음에 이미지를 만들 때 시간이 더 걸릴 수 있습니다."],
  };
  const ICONS = { bad: "warn", warn: "warn", info: "info", ok: "check" };

  const translate = (value) => (typeof tr === "function" ? tr(value) : value);

  const node = (tag, value, cls, raw = false) => {
    const n = document.createElement(tag);
    if (value !== undefined && value !== null) {
      n.textContent = raw ? String(value) : translate(String(value));
    }
    if (cls) n.className = cls;
    return n;
  };

  function handleSubmit(event) {
    const form = event.currentTarget;
    if (form.id === "create-lab-form") {
      const wizardSubmit = document.getElementById("wizard-submit");
      if (wizardSubmit && wizardSubmit.hidden) return;
      const step2 = form.querySelector('[data-wizard-step="2"]');
      if (step2) {
        for (const inp of step2.querySelectorAll("input,select")) {
          if (!inp.checkValidity()) {
            const det = inp.closest("details");
            if (det) det.open = true;
            event.preventDefault();
            inp.reportValidity();
            return;
          }
        }
      }
    }
    if (approved.has(form) || form.dataset.review === "none") {
      approved.delete(form);
      return;
    }
    event.preventDefault();

    const fields = new FormData(form);
    const action =
      String(fields.get("action") || "") ||
      (fields.get("plan")
        ? "provision_apply"
        : form.id === "create-lab-form" || form.action.endsWith("/provision/prepare")
          ? "provision_prepare"
          : "");
    const label = form.dataset.submitLabel || "적용";

    const dialog = document.createElement("dialog");
    dialog.className = "review-dialog";
    const title = node("h2", label);
    title.id = "change-review-title";
    dialog.setAttribute("aria-labelledby", title.id);
    dialog.append(title);

    const list = document.createElement("dl");
    list.className = "facts";
    const add = (name, value, rawVal = false) => {
      const row = document.createElement("div"),
        text = node("dd", value, "", rawVal);
      if (rawVal) text.translate = false;
      row.append(node("dt", name), text);
      list.append(row);
      return text;
    };
    // The value now and the value then in one line, where the form says what it is now.
    const change = (name, key, value, before = CURRENT[action] === key && form.dataset.current) => {
      const text = add(name, value, true);
      if (before && before !== value) text.prepend(node("span", before, "note", true), " → ");
      return text.parentElement;
    };
    // The limits of the accounts the form is for, if they all have the same one.
    const limits = JSON.parse(form.dataset.limits || "[]").filter((l) => fields.get("scope") === "all" || l.user === fields.get("user"));
    const limit = {
      cpu: (n) => (Number(n) === 0 ? translate("제한 없음") : Number(n).toLocaleString("en-US") + " " + translate(Number(n) === 1 ? "#core" : "코어")),
      ram: (n) => (Number(n) === 0 ? translate("제한 없음") : Number(n).toLocaleString("en-US") + " GB"),
    };

    if (form.dataset.labTitle || fields.get("lab")) add("연구실", "", true).append(window.OrviaParts.labName(form.dataset.labTitle || fields.get("lab")));
    const lists = [];
    const addNames = (text, names) => {
      const line = node("p", "", "note", true);
      line.append(window.OrviaParts.names(names));
      text.append(line);
      lists.push(line);
    };
    if (fields.get("scope") === "all") {
      add("#accounts", "모든 계정");
    } else if (form.dataset.affectedAccounts) {
      const names = form.dataset.affectedAccounts.split(",").map((n) => n.trim()),
        whom = add(names.length > 1 ? "#accounts" : "계정", names.length > 1 ? names.length : names[0], true);
      if (names.length > 1) addNames(whom, names);
    }
    // What only the page knows: how many are chosen in a list, and their names. Then its fields need not be read.
    const facts = JSON.parse(form.dataset.facts || "[]");
    for (const [name, value, names] of facts) {
      const text = add(name, value, true);
      if (names) addNames(text, names);
    }
    // Here "user" is not a person affected but whose port everybody will use from now on.
    if (action === "lab_share") {
      add("함께 쓸 SSH 포트", form.elements.user?.selectedOptions?.[0]?.textContent.trim() || fields.get("user"), true);
    }

    const rows = {};
    for (const [key, name] of [
      ["title", "연구실 이름"],
      ["user", "계정"],
      ["new_user", "계정 ID"],
      ["container_name", "컨테이너 이름"],
      ["cpu", "CPU 한도"],
      ["ram", "메모리 한도"],
      ["size_gb", "배정 용량"],
      ["storage_name", "저장 폴더 이름"],
      ["storage_gb", "디스크"],
    ]) {
      const val = facts.length ? null : fields.get(key);
      // data-review-skip: this field names an account that the change does not touch.
      if (key === "user" && (WHOLE_LAB.includes(action) || fields.get("scope") === "all" || form.elements.user?.dataset?.sharedLayout === "yes" || form.elements.user?.dataset?.reviewSkip !== undefined)) continue;
      if (val === null || val === "") continue;
      if (limit[key]) {
        // Only what changes. Accounts with limits that differ have no single one to compare with.
        const same = limits.length && limits.every((l) => l[key] === limits[0][key]);
        if (!same || Number(val) !== limits[0][key]) change(name, key, limit[key](val), same && limit[key](limits[0][key]));
        continue;
      }
      rows[key] = change(name, key, key === "size_gb" || key === "storage_gb" ? Number(val).toLocaleString("en-US") + " GB" : String(val));
    }

    const gpus = fields.getAll("gpu_selection");
    if (gpus.length) change("GPU 번호", "gpu_selection", gpus.join(", "));
    else if (fields.get("gpu_index")) rows.gpu = add("GPU 번호", fields.get("gpu_index"), true).parentElement;
    const knownImage = fields.get("source_container") && form.elements.source_container?.selectedOptions?.[0]?.textContent.trim();
    if (fields.get("image_provider") && fields.get("image_tag"))
      rows.image = form.dataset.image
        ? change("이미지", "image", fields.get("image_provider") + ":" + fields.get("image_tag"), window.OrviaParts.imageName(form.dataset.image))
        : change("이미지", "image", (fields.get("image_provider") === "pytorch" ? "NVIDIA PyTorch" : "NVIDIA CUDA") + " " + fields.get("image_tag"));
    else if (knownImage) rows.image = change("이미지", "image", knownImage);
    // A new lab is read back in the order of its three steps.
    if (action === "provision_prepare") for (const key of ["image", "gpu", "storage_gb", "storage_name", "new_user"]) if (rows[key]) list.append(rows[key]);
    if (fields.get("permission_profile")) {
      const admin = fields.get("permission_profile") === "container_admin",
        right = add("권한", admin ? "컨테이너 관리자" : "일반 사용자");
      if (admin && form.dataset.adminOnly) right.append(node("p", form.dataset.adminOnly, "note", true));
    }
    dialog.append(list);

    // What stops, then what stays.
    const effects = document.createElement("ul");
    effects.className = "effects";
    const say = (kind, text, more = "") => {
      const item = node("li", undefined, "is-" + kind),
        words = node("span", text);
      if (more) words.append(" " + more);
      item.append(window.OrviaParts.icon(ICONS[kind]), words);
      effects.append(item);
    };
    let needsAckShared = false,
      needsAckDowntime = false,
      nothingChosen = false,
      grave = ["account_delete", "disk_cleanup", "telemetry_retention"].includes(action);

    if (action === "gpu_reconfigure" && !gpus.length) {
      nothingChosen = true;
      say("bad", "GPU를 하나 이상 고르세요.");
    } else {
      // A GPU that somebody else works on: name it and whose it is.
      const chosen = action === "gpu_reconfigure" ? form.querySelectorAll('input[name="gpu_selection"]:checked') : action === "provision_prepare" ? form.querySelectorAll('input[name="gpu_index"]:checked') : [];
      const shared = [...chosen]
        .filter((i) => (i.dataset.ownerTitle || "").trim() || i.dataset.gpuBusy === "yes")
        .map((i) => "GPU\u00a0" + i.value + ": " + ((i.dataset.ownerTitle || "").trim() || translate("실행 중인 작업 있음")));
      if (shared.length) {
        needsAckShared = true;
        grave = action === "gpu_reconfigure";
        say(grave ? "bad" : "warn", "다른 곳에서도 쓰는 GPU입니다. 함께 쓰게 됩니다.", shared.join(", "));
      }
      const known = action === "resources" ? LIMITS[form.dataset.limitTransition || "live"] || LIMITS.live : instead(action, form, fields) || EFFECTS[action];
      const lines = known ? [...known] : form.dataset.review ? [["info", form.dataset.review]] : [];
      // What the form adds stands after the worst of it.
      if (form.dataset.reviewNote) lines.splice(lines[0]?.[0] === "bad" ? 1 : 0, 0, ["warn", form.dataset.reviewNote]);
      for (const [kind, text] of lines) say(kind, text);
      // The GPUs stay as they are, and so does the lab that shares them.
      if (form.dataset.sharedWith) {
        needsAckShared = true;
        say("info", "다른 연구실과 함께 쓰는 GPU는 계속 함께 씁니다.", form.dataset.sharedWith);
      }
      needsAckDowntime =
        (action === "resources" && ["release", "shrink"].includes(form.dataset.limitTransition)) ||
        ["gpu_reconfigure", "lab_restart", "maintenance_restart", "maintenance_recreate", "lab_separate", "lab_share", "environment_apply"].includes(action);
    }
    dialog.append(effects);

    const buttons = document.createElement("div");
    buttons.className = "form-actions";
    const back = node("button", "취소"),
      apply = node("button", label);
    back.type = apply.type = "button";
    apply.className = grave ? "danger" : "primary";
    apply.disabled = nothingChosen;
    buttons.append(back, apply);
    dialog.append(buttons);

    back.addEventListener("click", () => dialog.close());
    dialog.addEventListener("close", () => dialog.remove());
    apply.addEventListener("click", () => {
      if (form.elements.ack_shared) {
        form.elements.ack_shared.value = needsAckShared ? "yes" : "";
      }
      if (form.elements.ack_downtime) {
        if (action === "resources") {
          form.elements.ack_downtime.value = needsAckDowntime ? "yes" : "";
        } else if (needsAckDowntime) {
          form.elements.ack_downtime.value = "yes";
        }
      }
      if (
        form.elements.ack_recreate &&
        [
          "gpu_reconfigure",
          "maintenance_recreate",
          "lab_separate",
          "lab_share",
          "environment_apply",
        ].includes(action)
      ) {
        form.elements.ack_recreate.value = "yes";
      }
      if (form.elements.ack_environment && action === "environment_apply") {
        form.elements.ack_environment.value = "yes";
      }
      if (form.elements.ack_delete && ["account_delete", "disk_cleanup"].includes(action)) {
        form.elements.ack_delete.value = "yes";
      }
      if (form.elements.consistency && action === "backup") {
        form.elements.consistency.value = "live";
      }
      approved.add(form);
      dialog.close();
      form.requestSubmit();
    });

    document.body.append(dialog);
    dialog.showModal();
    // A window taller than the screen is read from its title on, though the keyboard starts at the button.
    back.focus({ preventScroll: true });
    dialog.scrollTop = 0;
    // A long list of names scrolls by itself. The keyboard has to get there, too.
    for (const names of lists) if (names.scrollHeight > names.clientHeight) names.tabIndex = 0;
  }

  window.orviaBindReview = (root = document) => {
    root.querySelectorAll("form[data-review]").forEach((form) => {
      if (bound.has(form)) return;
      bound.add(form);
      form.addEventListener("submit", handleSubmit);
    });
  };

  window.orviaBindReview(document);
})();
