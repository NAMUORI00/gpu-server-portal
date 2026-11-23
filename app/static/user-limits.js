(() => {
  const root = document.querySelector(".user-limit-comparison"),
    select = document.querySelector("[data-resource-user]");
  if (!root || !select) return;
  const cpu = document.getElementById("cpu-value"),
    ram = document.getElementById("ram-value"),
    scopeSelect = document.querySelector("[data-limit-scope]"),
    form = select.form,
    cpuPresets = [...document.querySelectorAll("[data-cpu-preset]")],
    ramPresets = [...document.querySelectorAll("[data-ram-preset]")],
    cpuSlider = document.querySelector('[data-pair="cpu-value"]'),
    ramSlider = document.querySelector('[data-pair="ram-value"]'),
    previewBox = document.getElementById("resource-preview"),
    previewTitle = document.getElementById("resource-preview-title"),
    previewBadge = document.getElementById("resource-preview-badge"),
    previewDesc = document.getElementById("resource-preview-desc"),
    previewTarget = document.getElementById("resource-preview-target");
  const trText = (s) => (typeof tr === "function" ? tr(s) : s);
  const isShared = select.dataset.sharedLayout === "yes";
  const labTitle = select.dataset.labTitle || "";
  const memberCount = Number(select.dataset.memberCount || 0);

  const lastPositive = {
    cpu: Number(cpu.value) > 0 ? Number(cpu.value) : Math.min(16, Number(root.dataset.cpuTotal) || 16),
    ram: Number(ram.value) > 0 ? Number(ram.value) : Math.min(64, Number(root.dataset.ramTotal) || 64),
  };

  function syncModeUI(kind, inputEl, sliderEl) {
    const val = Number(inputEl.value);
    const isUnlim = inputEl.value !== "" && val === 0;
    if (val > 0) lastPositive[kind] = val;
    document.querySelectorAll('[data-limit-cap-wrap="' + kind + '"]').forEach((el) => {
      el.hidden = isUnlim;
    });
    document.querySelectorAll('[data-limit-unlim-note="' + kind + '"]').forEach((el) => {
      el.hidden = !isUnlim;
    });
    if (!isUnlim && sliderEl && val > 0) sliderEl.value = String(val);
    document.querySelectorAll('[data-limit-switch="' + kind + '"]').forEach((sw) => {
      sw.setAttribute("aria-checked", String(!isUnlim));
    });
    document.querySelectorAll('[data-limit-mode="' + kind + '"]').forEach((btn) => {
      const on = btn.dataset.mode === (isUnlim ? "unlimited" : "cap");
      btn.classList.toggle("active", on);
      btn.setAttribute("aria-pressed", String(on));
    });
  }

  function syncPresetHighlights() {
    cpuPresets.forEach((btn) => {
      btn.classList.toggle("active", Number(btn.dataset.cpuPreset) === Number(cpu.value));
    });
    ramPresets.forEach((btn) => {
      btn.classList.toggle("active", Number(btn.dataset.ramPreset) === Number(ram.value));
    });
  }

  function formatTargetSummary(isAll) {
    if (isShared) {
      return (
        (labTitle ? labTitle + " " : "") +
        trText("공용 환경") +
        (memberCount ? " (" + memberCount + trText("명 공동 사용") + ")" : "")
      );
    }
    if (isAll) return trText("연구실 전체 계정");
    return select.value;
  }

  function render() {
    syncModeUI("cpu", cpu, cpuSlider);
    syncModeUI("ram", ram, ramSlider);

    const isAll = scopeSelect?.value === "all";
    let impact = "변경 없음";
    let allValid = true;
    let anyChanged = false;
    let anyReleasing = false;
    let anyShrinking = false;

    root.querySelectorAll("[data-limit-user]").forEach((card) => {
      const selected = isAll || card.dataset.limitUser === select.value;
      card.classList.toggle("selected", selected);
      card
        .querySelector("[data-select-limit-user]")
        .setAttribute("aria-pressed", String(selected));
      const oldCpu = Number(card.dataset.cpu),
        oldRam = Number(card.dataset.ram);
      const newCpu = selected ? Number(cpu.value) : oldCpu,
        newRam = selected ? Number(ram.value) : oldRam;
      const valid =
        !selected ||
        (cpu.value !== "" &&
          ram.value !== "" &&
          cpu.validity.valid &&
          ram.validity.valid);
      const changed = selected && (newCpu !== oldCpu || newRam !== oldRam);
      card.querySelector(".limit-edit-state").textContent = trText(
        selected ? "편집 대상" : "유지",
      );
      card.classList.toggle("has-changes", changed);

      for (const [kind, before, after, max, unit] of [
        ["cpu", oldCpu, newCpu, Number(root.dataset.cpuTotal), trText("코어")],
        ["ram", oldRam, newRam, Number(root.dataset.ramTotal), "GiB"],
      ]) {
        for (const [side, value] of [
          ["before", before],
          ["after", after],
        ]) {
          const ok = side === "before" || valid,
            bar = card.querySelector(
              '[data-limit-bar="' + kind + "-" + side + '"]',
            );
          card.querySelector(
            '[data-limit-value="' + kind + "-" + side + '"]',
          ).textContent = !ok
            ? "—"
            : value === 0
              ? trText("제한 없음")
              : value.toLocaleString() + " " + unit;
          bar.classList.toggle("unlimited", ok && value === 0);
          const pct = !ok
            ? 0
            : value === 0
              ? 100
              : Math.min(100, Math.max(0, (value / max) * 100));
          bar.querySelector(".limit-track-fill")?.setAttribute("width", pct.toFixed(1));
        }
      }

      if (selected) {
        if (!valid) allValid = false;
        if (changed) anyChanged = true;
        if ((oldCpu > 0 && newCpu === 0) || (oldRam > 0 && newRam === 0)) {
          anyReleasing = true;
        } else if (newRam > 0 && (oldRam === 0 || newRam < oldRam)) {
          anyShrinking = true;
        }
      }
    });

    form.dataset.limitTransition = anyReleasing
      ? "release"
      : anyShrinking
        ? "shrink"
        : "live";

    impact = !allValid
      ? "입력값 확인 필요"
      : !anyChanged
        ? "변경 없음"
        : anyReleasing
          ? "한도 해제 · 환경 재생성"
          : anyShrinking
            ? "메모리 축소 · 재시작 필요"
            : "한도 변경 · 재시작 없음";

    const shortLabel = isShared || isAll ? trText("연구실 전체") : select.value;
    root.querySelector("[data-limit-impact]").textContent =
      shortLabel + " · " + trText(impact);

    if (previewBox && previewTitle && previewBadge && previewDesc && previewTarget) {
      const cpuStr =
        Number(cpu.value) === 0 ? trText("제한 없음") : cpu.value + " " + trText("코어");
      const ramStr =
        Number(ram.value) === 0 ? trText("제한 없음") : ram.value + " GiB";
      previewTarget.textContent =
        trText("적용 대상") +
        ": " +
        formatTargetSummary(isAll) +
        " · CPU " +
        cpuStr +
        " / RAM " +
        ramStr;

      previewBox.classList.remove("is-idle", "is-safe", "is-warn", "is-crit");
      if (!allValid) {
        previewBox.classList.add("is-crit");
        previewTitle.textContent = trText("입력값 확인 필요");
        previewBadge.className = "sig-badge sig-crit";
        previewBadge.textContent = trText("확인 필요");
        previewDesc.textContent = trText("허용 범위 내의 숫자를 입력해 주세요.");
      } else if (!anyChanged) {
        previewBox.classList.add("is-idle");
        previewTitle.textContent = trText("현재 한도와 동일");
        previewBadge.className = "sig-badge sig-idle";
        previewBadge.textContent = trText("변경 없음");
        previewDesc.textContent = trText("값 변경 시 작업 중단 여부를 바로 표시합니다.");
      } else if (anyReleasing) {
        previewBox.classList.add("is-crit");
        previewTitle.textContent = trText("환경 재생성 필요");
        previewBadge.className = "sig-badge sig-crit";
        previewBadge.textContent = trText("작업 중단 · 파일 유지");
        previewDesc.textContent = trText("한도 해제 시 컨테이너를 재생성하며 실행 작업이 중단됩니다. 저장 파일은 유지됩니다.");
      } else if (anyShrinking) {
        previewBox.classList.add("is-warn");
        previewTitle.textContent = trText("재시작 필요");
        previewBadge.className = "sig-badge sig-warn";
        previewBadge.textContent = trText("작업 중단 · 파일 유지");
        previewDesc.textContent = trText("메모리 축소 시 접속과 실행 작업이 중단됩니다. 저장 파일은 유지됩니다.");
      } else {
        previewBox.classList.add("is-safe");
        previewTitle.textContent = trText("무중단 적용");
        previewBadge.className = "sig-badge sig-safe";
        previewBadge.textContent = trText("작업 유지 · 안전");
        previewDesc.textContent = trText("실행 작업과 접속을 유지한 채 즉시 반영합니다.");
      }
    }

    syncPresetHighlights();
  }

  document.querySelectorAll("[data-limit-switch]").forEach((sw) => {
    sw.addEventListener("click", () => {
      const kind = sw.dataset.limitSwitch;
      const currentlyOn = sw.getAttribute("aria-checked") === "true";
      const inputEl = kind === "cpu" ? cpu : ram;
      const sliderEl = kind === "cpu" ? cpuSlider : ramSlider;
      if (currentlyOn) {
        inputEl.value = "0";
      } else {
        const minVal = kind === "cpu" ? 1 : 4;
        const maxVal = Number(inputEl.max) || (kind === "cpu" ? 64 : 256);
        const restored = Math.min(maxVal, Math.max(minVal, Number(lastPositive[kind]) || minVal));
        inputEl.value = String(restored);
        if (sliderEl) sliderEl.value = String(restored);
      }
      inputEl.dispatchEvent(new Event("input", { bubbles: true }));
    });
  });

  document.querySelectorAll("[data-limit-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const kind = btn.dataset.limitMode;
      const toUnlim = btn.dataset.mode === "unlimited";
      const inputEl = kind === "cpu" ? cpu : ram;
      const sliderEl = kind === "cpu" ? cpuSlider : ramSlider;
      if (toUnlim) {
        inputEl.value = "0";
      } else {
        const minVal = kind === "cpu" ? 1 : 4;
        const maxVal = Number(inputEl.max) || (kind === "cpu" ? 64 : 256);
        const restored = Math.min(maxVal, Math.max(minVal, Number(lastPositive[kind]) || minVal));
        inputEl.value = String(restored);
        if (sliderEl) sliderEl.value = String(restored);
      }
      inputEl.dispatchEvent(new Event("input", { bubbles: true }));
    });
  });

  cpuPresets.forEach((btn) => {
    btn.addEventListener("click", () => {
      cpu.value = btn.dataset.cpuPreset;
      if (cpuSlider) cpuSlider.value = cpu.value;
      cpu.dispatchEvent(new Event("input", { bubbles: true }));
    });
  });

  ramPresets.forEach((btn) => {
    btn.addEventListener("click", () => {
      ram.value = btn.dataset.ramPreset;
      if (ramSlider) ramSlider.value = ram.value;
      ram.dispatchEvent(new Event("input", { bubbles: true }));
    });
  });

  form.addEventListener("input", render);
  form.addEventListener("change", render);
  root.querySelectorAll("[data-select-limit-user]").forEach((button) => {
    button.onclick = () => {
      if (scopeSelect) scopeSelect.value = "one";
      select.value = button.dataset.selectLimitUser;
      select.dispatchEvent(new Event("change", { bubbles: true }));
    };
  });
  root.querySelector("[data-reset-user-limits]").onclick = () => {
    select.dispatchEvent(new Event("change", { bubbles: true }));
    render();
  };
  (window.orviaTrReady || Promise.resolve()).finally(render);
  render();
})();
