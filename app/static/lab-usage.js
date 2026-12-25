/* CPU and memory a lab uses, and the CPU the server has left. Measured once a minute. */
(() => {
  const root = document.querySelector("[data-usage-lab]"),
    room = document.querySelector("[data-host-free-cpu]"),
    lab = root?.dataset.usageLab || room?.dataset.hostFreeCpu;
  if (!lab) return;
  const t = (s) => (typeof tr === "function" ? tr(s) : s),
    U = window.OrviaUnits,
    P = window.OrviaParts;
  let timer,
    loading = false;

  const gib = (text) => {
    const [used] = U.dockerBytes(text);
    return used == null ? null : used / U.GIB;
  };
  const put = (scope, name, key, text) =>
    scope.querySelectorAll("[data-" + name + '="' + key + '"]').forEach((node) => (node.textContent = text));

  function total(key, used, whole, pair) {
    const pct = used != null && whole > 0 ? (100 * used) / whole : null;
    put(root, "total-detail", key, pct == null ? t("재지 못함") : pair(used, whole));
    put(root, "usage-total", key, pct == null ? "" : U.percent(pct));
    root.querySelectorAll('[data-usage-bar="' + key + '"]').forEach((bar) => P.setBar(bar, pct ?? 0));
  }

  function render(data) {
    const stale = !data.ts || Date.now() / 1000 - data.ts > 180;
    if (room) {
      const free = stale || data.cpu_util == null ? null : data.cpu_count * (1 - data.cpu_util / 100);
      room.textContent = U.coresPair(free, data.cpu_count);
    }
    if (!root) return;
    if (data.ts) window.orviaSeen?.(data.ts * 1000);
    root.querySelectorAll("[data-usage-time]").forEach((node) => {
      const at = data.ts && U.clock(data.ts * 1000);
      node.textContent = !at ? t("재지 못함") : stale ? t("새 값이 오지 않음. 마지막 값") + " " + at : t("{time}에 잰 값").replace("{time}", at);
    });
    // A lab on one shared container has a single figure. Without it the use is unknown, not zero.
    let cpu = 0,
      memory = 0,
      known = !stale && root.dataset.usageShared !== "yes";
    root.querySelectorAll("[data-usage-user]").forEach((line) => {
      const a = stale ? null : data.accounts.find((x) => x.user === line.dataset.usageUser),
        cores = !a ? null : !a.running ? 0 : a.cpu == null ? null : a.cpu / 100,
        used = !a ? null : !a.running ? 0 : gib(a.memory);
      if (cores == null || used == null) known = false;
      else {
        cpu += cores;
        memory += used;
      }
      if (a) line.querySelectorAll("[data-usage-state]").forEach((node) => (node.textContent = t(a.running ? "실행 중" : "꺼져 있음")));
      put(line, "usage-value", "cpu", U.cores(cores));
      put(line, "usage-value", "memory", U.memory(used));
    });
    if (data.shared) {
      cpu = data.shared.cpu == null ? null : data.shared.cpu / 100;
      memory = gib(data.shared.memory);
      known = !stale;
    }
    total("cpu", known ? cpu : null, data.cpu_count, U.coresPair);
    total("memory", known ? memory : null, (data.memory_total || 0) / U.GIB, U.memoryPair);
  }

  async function refresh() {
    clearTimeout(timer);
    if (document.hidden || loading) return;
    loading = true;
    try {
      const r = await fetch("/api/lab-usage/" + encodeURIComponent(lab));
      if (!r.ok) throw Error();
      render(await r.json());
    } catch (_) {
      render({ ts: null, accounts: [] });
    } finally {
      loading = false;
      timer = setTimeout(refresh, 60000);
    }
  }
  document.addEventListener("visibilitychange", () => {
    clearTimeout(timer);
    if (!document.hidden) refresh();
  });
  (window.orviaTrReady || Promise.resolve()).finally(refresh);
})();
