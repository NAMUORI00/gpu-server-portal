/* What accounts do on the GPUs, in words: used by the accounts of a lab and by the records. */
(() => {
  const U = window.OrviaUnits;
  const node = (tag, text, cls) => {
    const el = document.createElement(tag);
    el.textContent = text;
    if (cls) el.className = cls;
    return el;
  };
  const why = (options, t) => t(options.stale ? "재지 못함(새 값을 받지 못함)" : "재지 못함");
  // Measured and nothing there, which is not the same as not measured.
  const idle = (d) => d.status === "ok" && d.process_count === 0 && d.memory_mib === 0 && d.sm_max_percent === 0;
  const WORDS = { unattributed: "소속을 알 수 없는 작업", unavailable: "재지 못함" };
  // Is there anything to say about this GPU: work of the account, or that it is not known whether there is any?
  const working = (d) => d.process_count > 0 || d.memory_mib > 0;
  const telling = (d) => working(d) || Boolean(WORDS[d.status]);
  const REASONS = {
    mps: "작업별로 재지 못함(MPS로 함께 쓰는 GPU)",
    identity_unverified: "어떤 작업인지 확인할 수 없음",
    account_unverified: "어느 계정인지 확인할 수 없음",
  };
  const amounts = (percent, mib, t) => [
    t("사용률") + " " + (U.missing(percent) ? t("재지 못함") : U.percent(percent)),
    t("메모리") + " " + (U.missing(mib) ? t("재지 못함") : U.memoryMib(mib)),
  ];
  const parts = (d, t) =>
    WORDS[d.status] || idle(d)
      ? [t(WORDS[d.status] || "쓰지 않음")]
      : [...amounts(d.sm_max_percent, d.memory_mib, t), t("작업 수") + " " + (d.process_count == null ? t("재지 못함") : d.process_count)];
  const describe = (d, t) => parts(d, t).join(", ");

  // What the reader should know about figures, each in one piece: "전송량(받음 + 보냄)  최고 속도(1분 평균)".
  const notes = (texts) => {
    const all = node("p", "", "note meta-line");
    all.append(...texts.map(window.OrviaParts.whole));
    return all;
  };
  // One fact, and below it what the reader should know about the figures.
  const fact = (name, value, note) => {
    const row = node("div", ""),
      told = node("dd", "");
    told.append(value);
    if (note) told.append(node("p", note, "note"));
    row.append(node("dt", name), told);
    return row;
  };
  // One line per GPU: which one, and what is done on it.
  const line = (index, amounts, note) => {
    const all = node("span", "", "meta-line");
    all.append(...amounts.map((text) => node("span", text, "nowrap")));
    return fact("GPU " + index, all, note);
  };
  const list = (rows) => {
    const facts = node("dl", "", "facts");
    facts.append(...rows);
    return facts;
  };

  // more: further facts below the GPUs, as [name, value, remark]. href: where the days before are found.
  function renderAccount(target, devices, options = {}) {
    const t = options.translate || ((s) => s),
      more = options.more || [],
      box = node("section", "", "section"),
      head = node("h3", t(more.length ? "현재 사용량" : "GPU 사용량"));
    if (options.href) {
      const top = node("div", "", "section-head"),
        past = node("a", t("지난 사용량"));
      past.href = options.href;
      top.append(head, past);
      box.append(top);
    } else box.append(head);
    if (options.stale || !Array.isArray(devices)) box.append(node("p", why(options, t), "note"));
    else if (!devices.length && !more.length) box.append(node("p", t("배정된 GPU 없음"), "note"));
    else
      box.append(
        list([
          ...devices.map((d) => line(d.index, parts(d, t), d.status === "partial" && t("일부 작업 재지 못함(실제보다 적을 수 있음)"))),
          ...more.map(([name, value, note]) => fact(t(name), node("span", value), note && t(note))),
        ]),
      );
    target.append(box);
  }

  function renderUnassigned(target, meta, options = {}) {
    const t = options.translate || ((s) => s),
      missing = options.stale || !meta?.ts || meta.status === "unavailable",
      rows = missing ? [] : (meta.unassigned || []).filter((r) => !options.lab || r.labs?.includes(options.lab));
    if (!missing && !rows.length) return;
    const box = node("section", "", "section");
    box.append(node("h2", t("소속을 알 수 없는 GPU 작업")));
    if (missing) box.append(node("p", why(options, t), "note"));
    else
      box.append(
        list(rows.map((r) => line(r.index, ["PID " + r.pid, ...amounts(r.sm_percent, r.memory_mib, t)], t(REASONS[r.reason] || REASONS.account_unverified)))),
        notes(["계정별 사용량에서 제외", "서로 더할 수 없음(같은 메모리가 두 번 잡힐 수 있음)"].map(t)),
      );
    target.append(box);
  }

  window.OrviaGpuUsage = { describe, working, telling, notes, renderAccount, renderUnassigned };
})();
