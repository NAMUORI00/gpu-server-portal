/* What each account does on the GPUs now: one figure in its row, all of it in its window, there with its network use.
   lab-usage.js asks the server and passes the answer on. */
(() => {
  const t = (s) => (typeof tr === "function" ? tr(s) : s),
    U = window.OrviaUnits,
    G = window.OrviaGpuUsage,
    // What the network carried for an account in the last day, once its window was open, and its highest minute since then.
    days = new Map();

  /* The network use of one account: now, and what there was in the last day. */
  function network(user, rates) {
    const facts = [["네트워크", rates ? t("받음") + " " + U.rate(rates.rx) + ", " + t("보냄") + " " + U.rate(rates.tx) : t("재지 못함")]],
      { total: day, since } = days.get(user) || {};
    if (day?.rx != null) facts.push(["전송량(24시간)", U.transfer(day.rx + day.tx), day.network_partly && "일부 시간 재지 못함(계정별 값이 실제보다 적을 수 있음)"]);
    if (day?.network_peak != null) {
      const { value, ts } = since?.value > day.network_peak ? since : { value: day.network_peak, ts: day.network_peak_ts };
      facts.push(["최고 속도(24시간)", U.rate(value) + (value ? ", " + U.when(ts * 1000) : "")]);
    }
    return facts;
  }
  let latest = null;
  // The newest minute of an account, or nothing.
  function newest(user) {
    const [data, stale] = latest || [null, true],
      a = stale ? null : data.accounts.find((one) => one.user === user);
    return a?.rates && a.running !== false ? { ts: data.ts, value: a.rates.rx + a.rates.tx } : null;
  }
  function renderWindow(part) {
    const [data, stale] = latest,
      a = stale ? null : data.accounts.find((one) => one.user === part.dataset.accountUsage),
      more = [...(a?.gpu_usage ? [] : [["GPU", t("재지 못함")]]), ...network(part.dataset.accountUsage, a?.running === false ? { rx: 0, tx: 0 } : a?.rates)];
    part.replaceChildren();
    G.renderAccount(part, (a?.gpu_usage || []).filter(G.telling), { translate: t, more, href: part.dataset.records });
  }
  // An open window asks for the last day of its account, not more often than every ten minutes.
  async function readDay(part) {
    const user = part.dataset.accountUsage;
    if (Date.now() - (days.get(user)?.at || 0) < 600000) return;
    days.set(user, { ...days.get(user), at: Date.now() });
    try {
      const r = await fetch("/api/telemetry/trend?" + new URLSearchParams({ hours: 24, lab: part.closest("[data-usage-lab]").dataset.usageLab, user }));
      if (!r.ok) throw Error();
      days.set(user, { at: Date.now(), total: (await r.json()).total, since: newest(user) });
      if (latest) renderWindow(part);
    } catch (_) {
      days.delete(user);
    }
  }
  document.querySelectorAll("[data-account-usage]").forEach((part) => part.closest("dialog").addEventListener("opened", () => readDay(part)));

  window.orviaLabUsage = (data, stale) => {
    latest = [data, stale];
    for (const [user, day] of days) {
      const now = newest(user);
      if (now && !(day.since?.value >= now.value)) day.since = now;
    }
    const devices = (user) => (stale ? null : (data.accounts || []).find((a) => a.user === user)?.gpu_usage);

    document.querySelectorAll("[data-gpu-row]").forEach((cell) => {
      const all = devices(cell.dataset.gpuRow),
        used = (all || []).filter(G.working),
        note = document.createElement("span"),
        held = document.createElement("span"),
        name = document.createElement("span");
      cell.replaceChildren();
      note.className = "note";
      if (used.length) {
        note.textContent = "GPU " + used.map((d) => d.index).join(", ");
        held.textContent = U.memoryMib(used.every((d) => U.missing(d.memory_mib)) ? null : used.reduce((sum, d) => sum + (d.memory_mib || 0), 0));
        cell.append(note, " ", held);
      } else if (!all || all.some(G.telling)) {
        // A phone shows no column titles.
        name.className = "on-phone";
        name.textContent = "GPU ";
        note.textContent = t(!all || all.some((d) => d.status === "unavailable") ? "재지 못함" : "알 수 없음");
        cell.append(name, note);
      }
    });

    document.querySelectorAll("[data-account-usage]").forEach((part) => {
      renderWindow(part);
      if (part.closest("dialog").open) readDay(part);
    });

    const others = document.querySelector("[data-gpu-unassigned]");
    others.replaceChildren();
    if (!stale && data.gpu_attribution?.unassigned?.length) G.renderUnassigned(others, data.gpu_attribution, { translate: t });
  };
})();
