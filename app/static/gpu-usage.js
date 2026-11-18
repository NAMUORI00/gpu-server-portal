(() => {
  const node = (tag, text, cls) => {
    const el = document.createElement(tag); el.textContent = text;
    if (cls) el.className = cls;
    return el;
  };
  const metric = (value, suffix, t) => value == null ? t("측정 불가") : Number(value).toFixed(1) + suffix;
  function renderAccount(target, devices, options = {}) {
    const t = options.translate || ((s) => s);
    const box = node("section", "", "gpu-account-usage");
    box.append(node("strong", t("개인별 GPU 사용량")));
    if (options.stale || !Array.isArray(devices)) {
      box.append(node("p", t("측정 불가") + " · " + t(options.stale ? "수집 지연" : "수집 대기"), "muted"));
    } else if (!devices.length) {
      box.append(node("p", t("배정된 GPU 없음"), "muted"));
    } else for (const d of devices) {
      const row = node("div", "", "gpu-account-device");
      row.append(node("strong", "GPU " + d.index));
      if (d.status === "unattributed") {
        row.append(node("span", t("공용·귀속 미확인"), "sig-badge sig-warn"));
      } else {
        row.append(node("span", t("GPU 메모리") + ": " + metric(d.memory_mib, " MiB", t)),
          node("span", t("SM 활동률 최댓값") + ": " + metric(d.sm_max_percent, "%", t)),
          node("span", t("확인된 GPU 프로세스") + ": " + (d.process_count == null ? t("측정 불가") : d.process_count)));
        if (d.status === "partial") row.append(node("small", t("일부 측정 불가 또는 귀속 미확인 포함"), "muted"));
      }
      box.append(row);
    }
    box.append(node("small", t("연산 활동률은 계정 프로세스의 최댓값이며, GPU 전체 지분을 뜻하지 않습니다."), "muted"));
    target.append(box);
  }
  function renderUnassigned(target, meta, options = {}) {
    const t = options.translate || ((s) => s);
    const box = node("section", "", "card card-pad gpu-unassigned");
    box.append(node("h3", t("공용·귀속 미확인")));
    if (options.stale || !meta?.ts || meta.status === "unavailable") {
      box.append(node("p", t("측정 불가") + " · " + t(options.stale ? "수집 지연" : "수집 대기")));
    } else {
      const rows = (meta.unassigned || []).filter((r) => !options.lab || r.labs?.includes(options.lab));
      if (!rows.length) box.append(node("p", t("해당 측정 시점에 귀속 미확인 항목 없음"), "muted"));
      for (const r of rows) {
        const reason = {mps:"MPS 공유: 개인별 분리 미확인",identity_unverified:"프로세스 식별 확인 불가",account_unverified:"계정 연결 확인 불가"}[r.reason] || "계정 연결 확인 불가";
        box.append(node("p", "GPU " + r.index + " · PID " + r.pid + " · " + t(reason) + " · " +
          t("GPU 메모리") + " " + metric(r.memory_mib, " MiB", t) + " · SM " + metric(r.sm_percent, "%", t)));
      }
      box.append(node("small", t("공용 항목은 개인 합계에서 제외하며, 항목끼리도 합산하지 않습니다."), "muted"));
    }
    target.append(box);
  }
  window.OrviaGpuUsage = {renderAccount, renderUnassigned};
})();
