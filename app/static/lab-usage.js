/* What a lab uses, and the CPU the server has left: the newest record of the collector, asked for once a minute. */
(() => {
  const root = document.querySelector("[data-usage-lab]"),
    room = document.querySelector("[data-host-free-cpu]"),
    lab = root?.dataset.usageLab || room?.dataset.hostFreeCpu;
  if (!lab) return;
  const t = (s) => (typeof tr === "function" ? tr(s) : s),
    U = window.OrviaUnits,
    P = window.OrviaParts;
  const lineAt = root?.querySelector("[data-network-line]"),
    line = lineAt && window.OrviaViz.sheet([0, 100]);
  let timer,
    loading = false,
    asked = false,
    day = null, // the network's last day, read every ten minutes
    drawn = 0, // when it was read
    minute = null, // the newest minute
    since = null; // the highest one since that day was read, which may be higher than all of that day

  const gib = (text) => {
    const [used] = U.dockerBytes(text);
    return used == null ? null : used / U.GIB;
  };
  const put = (scope, name, key, text) =>
    scope.querySelectorAll("[data-" + name + '="' + key + '"]').forEach((node) => (node.textContent = text));

  // "5.6 / 224 코어": the page keeps the second number, only the first one changes.
  const first = (pair) => pair.split(" / ")[0];
  // One amount of the lab: its figure, its share of what the lab can use, its bar. full: see OrviaParts.setBar.
  function amount(key, text, pct, full) {
    put(root, "usage-now", key, text ?? t("재지 못함"));
    root.querySelectorAll('[data-usage-now="' + key + '"]').forEach((node) => node.classList.toggle("is-none", text == null));
    root.querySelectorAll('[data-usage-bar="' + key + '"]').forEach((bar) => P.setBar(bar, pct ?? 0, full));
  }
  // Compared with the limit where the page names one (data-limit-cpu, data-limit-memory), otherwise with the whole server.
  function total(key, used, server, pair) {
    const whole = Number(root.dataset[key === "cpu" ? "limitCpu" : "limitMemory"]) || server,
      pct = used != null && whole > 0 ? (100 * used) / whole : null;
    put(root, "total-detail", key, pct == null ? t("재지 못함") : pair(used, whole));
    put(root, "usage-total", key, pct == null ? "" : U.percent(pct));
    amount(key, pct == null ? null : first(pair(used, whole)), pct);
  }

  // Received and sent together, of one container or of all of them.
  const both = (rates) => (rates ? rates.rx + rates.tx : null);
  function traffic(data) {
    if (data.shared) return data.shared.running ? both(data.shared.rates) : 0;
    const known = data.accounts.map((a) => (a.running ? both(a.rates) : 0));
    return known.length && !known.includes(null) ? known.reduce((sum, n) => sum + n, 0) : null;
  }

  function render(data) {
    const stale = !data.ts || Date.now() / 1000 - data.ts > 3 * (data.interval || 60);
    if (room) {
      const free = stale || data.cpu_util == null ? null : data.cpu_count * (1 - data.cpu_util / 100);
      room.textContent = U.coresPair(free, data.cpu_count);
    }
    if (!root) return;
    if (data.ts) window.orviaSeen?.(data.ts * 1000);
    root.querySelectorAll("[data-usage-time]").forEach((node) => {
      const at = data.ts && U.clock(data.ts * 1000);
      node.textContent = at ? t(stale ? "{time} 기준(새 값을 받지 못함)" : "{time} 기준").replace("{time}", at) : t("재지 못함");
    });
    // What a container uses: nothing while it is off, unknown when it could not be measured.
    const use = (a) => (stale || !a ? [null, null] : a.running ? [a.cpu == null ? null : a.cpu / 100, gib(a.memory)] : [0, 0]);
    // A page that came with the states names them (data-usage-state="running"). An older measurement does not take them back.
    const newer = typeof performance === "object" && data.ts * 1000 > performance.timeOrigin;
    let known = !stale && root.dataset.usageShared !== "yes",
      cpu = 0,
      memory = 0;
    root.querySelectorAll("[data-usage-user]").forEach((line) => {
      const a = data.accounts.find((x) => x.user === line.dataset.usageUser),
        [cores, used] = use(a);
      if (!a) known = false;
      if (a)
        line.querySelectorAll("[data-usage-state]").forEach((node) => {
          if (node.dataset.usageState && !newer) return;
          node.textContent = t(a.running ? "실행 중" : "꺼져 있음");
          if (node.classList.contains("state")) node.className = "state " + (a.running ? "is-ok" : "is-warn");
        });
      put(line, "usage-value", "cpu", U.cores(cores));
      put(line, "usage-value", "memory", U.memory(used));
      line.querySelectorAll('[data-usage-value="cpu"]').forEach((node) => node.classList.toggle("is-none", cores == null));
      line.querySelectorAll('[data-usage-value="memory"]').forEach((node) => node.classList.toggle("is-none", used == null));
      line.querySelectorAll("[data-usage-pair]").forEach((node) => {
        node.textContent = node.dataset.usagePair === "cpu" ? U.coresPair(cores, node.dataset.limit) : U.memoryPair(used, node.dataset.limit);
      });
    });
    // A lab on one shared container has a single figure.
    if (data.shared) [cpu, memory, known] = [...use(data.shared), !stale];
    else
      for (const [cores, used] of data.accounts.map(use)) {
        if (cores == null || used == null) known = false;
        cpu += cores;
        memory += used;
      }
    total("cpu", known ? cpu : null, data.cpu_count, U.coresPair);
    total("memory", known ? memory : null, (data.memory_total || 0) / U.GIB, U.memoryPair);
    const now = stale ? null : traffic(data);
    amount("network", now == null ? null : U.rate(now));
    minute = now == null ? null : { ts: data.ts, value: now };
    if (minute && !(since?.value >= now)) since = minute;
    renderNetwork();
    window.orviaLabUsage?.(data, stale);
  }

  // The page comes with the amounts of GPU and disk. As it stays open they are read again with the others.
  function renderStatus(data) {
    const own = data.labs.find((l) => l.id === lab),
      gpus = data.gpus.filter((g) => (own?.gpu_indices || [own?.gpu]).includes(g.index)),
      util = gpus.length ? gpus.reduce((sum, g) => sum + g.util, 0) / gpus.length : null;
    amount("gpu", util == null ? null : U.percent(util), util, false);
    amount("disk", own?.used_gb == null ? null : first(U.diskPair(own.used_gb, own.storage_gb)), own?.used_gb == null ? null : (100 * own.used_gb) / own.storage_gb, data.settings?.disk);
  }

  function highest(rate, ts) {
    const at = root.querySelector("[data-network-peak]");
    at.textContent = U.rate(rate);
    at.classList.toggle("is-none", rate == null);
    root.querySelector("[data-network-when]").textContent = rate ? U.when(ts * 1000) : "";
  }
  // The last day of the network. Its highest minute is written beside it.
  function renderNetwork() {
    if (!day) return;
    const known = day.points.filter((p) => p.network != null).map((p) => ({ ts: p.ts, value: p.network })),
      { network_peak: value, network_peak_ts: ts } = day.total,
      // A day without any traffic, or without any measurement, has no other highest than the newest minutes.
      peak = since && (ts ? value < since.value : !known.some((p) => p.value)) ? since : ts ? { ts, value } : null;
    if (!line.node.isConnected) lineAt.prepend(line.node);
    line.node.setAttribute("aria-hidden", "true");
    // The line is one of averages. It leads over the highest minute, so that the dot does not stand beside it.
    if (peak) known.splice(known.filter((p) => p.ts < peak.ts).length, 0, peak);
    line.draw(known, { from: day.from_ts, to: Math.max(day.to_ts, minute?.ts || 0), top: Math.max(...known.map((p) => p.value), peak?.value || 0) || 1, gap: 3600 });
    line.mark(peak?.value ? peak : null);
    highest(peak?.value, peak?.ts);
  }

  const get = async (address) => {
    const r = await fetch(address);
    if (!r.ok) throw Error();
    return r.json();
  };
  async function refresh() {
    clearTimeout(timer);
    if (document.hidden || loading) return;
    loading = true;
    try {
      render(await get("/api/lab-usage/" + encodeURIComponent(lab)));
    } catch (_) {
      render({ ts: null, accounts: [] });
    }
    if (asked && root?.querySelectorAll('[data-usage-now="disk"]').length)
      try {
        renderStatus(await get("/api/status"));
      } catch (_) {
        renderStatus({ labs: [], gpus: [] });
      }
    if (lineAt && Date.now() - drawn > 600000)
      try {
        day = await get("/api/telemetry/trend?hours=24&lab=" + encodeURIComponent(lab));
        drawn = Date.now();
        since = minute;
        renderNetwork();
      } catch (_) {
        if (!drawn) highest(null);
      }
    asked = true;
    loading = false;
    timer = setTimeout(refresh, 60000);
  }
  document.addEventListener("visibilitychange", () => {
    clearTimeout(timer);
    if (!document.hidden) refresh();
  });
  (window.orviaTrReady || Promise.resolve()).finally(refresh);
})();
