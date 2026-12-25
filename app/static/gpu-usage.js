(() => {
  const node = (tag, text, cls) => {
    const el = document.createElement(tag); el.textContent = text;
    if (cls) el.className = cls;
    return el;
  };
  const U = window.OrviaUnits;
  const why = (options, t) => t("재지 못함") + ". " + t(options.stale ? "3분 넘게 새 값이 오지 않았습니다." : "1분 안에 처음 잽니다.");
  // Measured and nothing there, which is not the same as not measured.
  const idle = (d) => d.status === "ok" && d.process_count === 0 && d.memory_mib === 0 && d.sm_max_percent === 0;
  const WORDS = { unattributed: "누구의 작업인지 알 수 없음", unavailable: "재지 못함" };
  const describe = (d, t) =>
    WORDS[d.status] || idle(d)
      ? t(WORDS[d.status] || "쓰지 않음")
      : [
          t("GPU 메모리") + " " + (U.missing(d.memory_mib) ? t("재지 못함") : U.memoryMib(d.memory_mib)),
          t("GPU 사용률") + " " + (U.missing(d.sm_max_percent) ? t("재지 못함") : U.percent(d.sm_max_percent)),
          t("작업 수") + " " + (d.process_count == null ? t("재지 못함") : d.process_count),
        ].join(", ");
  function renderAccount(target, devices, options = {}) {
    const t = options.translate || ((s) => s);
    const box = node("section", "", "gpu-account");
    box.append(node("h3", t("이 계정의 GPU 사용량")));
    if (options.stale || !Array.isArray(devices)) box.append(node("p", why(options, t)));
    else if (!devices.length) box.append(node("p", t("배정된 GPU 없음")));
    else {
      const list = node("dl", "", "facts");
      for (const d of devices) {
        const row = node("div", ""), value = node("dd", "");
        row.append(node("dt", "GPU " + d.index), value);
        value.append(node("span", describe(d, t)));
        if (d.status === "partial") value.append(node("p", t("재지 못한 작업이 있어 실제보다 적을 수 있습니다."), "note"));
        list.append(row);
      }
      box.append(list);
      if (!devices.every(idle)) box.append(node("p", t("사용률은 이 계정의 작업 가운데 가장 높은 값입니다. GPU에서 차지하는 몫이 아닙니다."), "note"));
    }
    target.append(box);
  }
  function renderUnassigned(target, meta, options = {}) {
    const t = options.translate || ((s) => s);
    const missing = options.stale || !meta?.ts || meta.status === "unavailable";
    const rows = missing ? [] : (meta.unassigned || []).filter((r) => !options.lab || r.labs?.includes(options.lab));
    if (!missing && !rows.length) return;
    const box = node("section", "", "panel");
    box.append(node("h2", t("누구의 것인지 알 수 없는 GPU 작업")));
    if (missing) box.append(node("p", why(options, t)));
    else {
      for (const r of rows) {
        const reason = {mps:"여러 작업이 GPU를 함께 써서(MPS) 나눠 잴 수 없음",identity_unverified:"어떤 작업인지 확인할 수 없음",account_unverified:"어느 계정인지 확인할 수 없음"}[r.reason] || "어느 계정인지 확인할 수 없음";
        box.append(node("p", ["GPU " + r.index, "PID " + r.pid, t(reason),
          t("GPU 메모리") + " " + (U.missing(r.memory_mib) ? t("재지 못함") : U.memoryMib(r.memory_mib)),
          t("GPU 사용률") + " " + (U.missing(r.sm_percent) ? t("재지 못함") : U.percent(r.sm_percent))].join(" · ")));
      }
      box.append(node("p", t("계정별 사용량에 넣지 않았습니다. 같은 메모리가 두 번 잡힐 수 있어 서로 더하지 마세요."), "note"));
    }
    target.append(box);
  }
  window.OrviaGpuUsage = {describe, renderAccount, renderUnassigned};
})();
