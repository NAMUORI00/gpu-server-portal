/* What each account does on the GPUs now: one figure in its row, all of it in its window, there with its network use.
   lab-usage.js asks the server and passes the answer on. */
(() => {
  const t = (s) => (typeof tr === "function" ? tr(s) : s),
    U = window.OrviaUnits,
    G = window.OrviaGpuUsage,
    working = (d) => d.process_count > 0 || d.memory_mib > 0,
    days = new Map(); // what the network carried for an account in the last day, once its window was open

  /* The network use of one account: now, and what there was in the last day. */
  function network(user, rates) {
    const facts = [["네트워크", rates ? t("받음") + " " + U.rate(rates.rx) + ", " + t("보냄") + " " + U.rate(rates.tx) : t("재지 못함")]],
      day = days.get(user)?.total;
    if (day?.rx != null) facts.push(["24시간 전송량", U.transfer(day.rx + day.tx)]);
    if (day?.network_peak != null) facts.push(["24시간 최고", U.rate(day.network_peak) + ", " + U.when(day.network_peak_ts * 1000)]);
    return facts;
  }
  let latest = null;
  function renderWindow(part) {
    const [data, stale] = latest,
      a = stale ? null : data.accounts.find((one) => one.user === part.dataset.accountUsage);
    part.replaceChildren();
    G.renderAccount(part, (a?.gpu_usage || []).filter(working), { translate: t, more: network(part.dataset.accountUsage, a?.rates), href: part.dataset.records });
  }
  // An open window asks for the last day of its account, not more often than every ten minutes.
  async function readDay(part) {
    const user = part.dataset.accountUsage;
    if (Date.now() - (days.get(user)?.at || 0) < 600000) return;
    days.set(user, { ...days.get(user), at: Date.now() });
    try {
      const r = await fetch("/api/telemetry/trend?" + new URLSearchParams({ hours: 24, lab: part.closest("[data-usage-lab]").dataset.usageLab, user }));
      if (!r.ok) throw Error();
      days.set(user, { at: Date.now(), total: (await r.json()).total });
      if (latest) renderWindow(part);
    } catch (_) {
      days.delete(user);
    }
  }
  document.querySelectorAll("[data-account-usage]").forEach((part) => part.closest("dialog").addEventListener("opened", () => readDay(part)));

  window.orviaLabUsage = (data, stale) => {
    latest = [data, stale];
    const devices = (user) => (stale ? null : (data.accounts || []).find((a) => a.user === user)?.gpu_usage);

    document.querySelectorAll("[data-gpu-row]").forEach((cell) => {
      const all = devices(cell.dataset.gpuRow),
        used = (all || []).filter(working),
        note = document.createElement("span"),
        held = document.createElement("span"),
        name = document.createElement("span");
      cell.replaceChildren();
      note.className = "note";
      if (used.length) {
        note.textContent = "GPU " + used.map((d) => d.index).join(", ");
        held.textContent = U.memoryMib(used.every((d) => U.missing(d.memory_mib)) ? null : used.reduce((sum, d) => sum + (d.memory_mib || 0), 0));
        cell.append(note, " ", held);
      } else if (!all || all.some((d) => d.status === "unavailable")) {
        // A phone shows no column titles.
        name.className = "on-phone";
        name.textContent = "GPU ";
        note.textContent = t("재지 못함");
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
