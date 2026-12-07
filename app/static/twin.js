(() => {
  const root = document.getElementById("twin");
  if (!root) return;

  let data = JSON.parse(root.dataset.state);
  let catalog = JSON.parse(root.dataset.catalog || '{"labs":[],"jobs":[],"storage_limit":100}');
  const csrf = root.dataset.csrf || "";
  const accessHost = root.dataset.accessHost || "";
  const storageMax = Number(root.dataset.storageMax || catalog.storage_limit || 1000);

  let mode = null; // null | "lab" | "create"
  let activeLabId = null;
  let activeTab = "summary"; // summary | accounts | resources | backups
  let createGpu = null;
  let hoveredLabId = null;
  let assigningGpu = null;
  let stagedGpu = null; // { gpu: number, labId: string }
  let dragging = null; // { gpu, x, y, targetLabId }
  let autoOpenAddAccount = false;
  let busy = false;
  let timer = null;
  let retry = 5000;

  const t = (value) => (typeof tr === "function" ? tr(String(value)) : String(value));
  const el = (tag, text, cls) => {
    const n = document.createElement(tag);
    if (text !== undefined && text !== null) n.textContent = t(text);
    if (cls) n.className = cls;
    return n;
  };
  const rawEl = (tag, rawText, cls) => {
    const n = document.createElement(tag);
    if (rawText !== undefined && rawText !== null) n.textContent = String(rawText);
    if (cls) n.className = cls;
    return n;
  };
  const svgNode = (tag, attrs = {}) => {
    const n = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v));
    return n;
  };
  const svgCloseIcon = () => {
    const svg = svgNode("svg", {
      viewBox: "0 0 24 24",
      width: 15,
      height: 15,
      fill: "none",
      stroke: "currentColor",
      "stroke-width": "2",
      "stroke-linecap": "round",
      "stroke-linejoin": "round",
      "aria-hidden": "true",
    });
    svg.append(
      svgNode("path", { d: "M18 6 6 18" }),
      svgNode("path", { d: "m6 6 12 12" }),
    );
    return svg;
  };
  const vramGb = (usedMib, totalMib) =>
    (Number(usedMib || 0) / 1024).toFixed(1) + " / " + Math.round(Number(totalMib || 0) / 1024) + " GB";

  const indices = (lab) => (lab.gpu_indices && lab.gpu_indices.length ? lab.gpu_indices : [Number(lab.gpu)]).map(Number);
  const owners = (gpuIdx) => data.labs.filter((l) => indices(l).includes(Number(gpuIdx)));
  const external = (gpu) => gpu.external_containers || [];
  const hasWork = (gpu) => Boolean(gpu.unresolved_work) || Number(gpu.util || 0) > 0 || Number(gpu.used || 0) > 32;
  const isFree = (gpu) => !owners(gpu.index).length && !external(gpu).length && !hasWork(gpu);
  const catalogLab = (labId) => (catalog.labs || []).find((l) => l.id === labId) || null;
  const cssVar = (name) =>
    getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const accentClass = (labId) => {
    const i = data.labs.findIndex((l) => l.id === labId);
    return "lab-accent-" + (i >= 0 ? i % 6 : 0);
  };
  const labColor = (labId) => {
    const i = data.labs.findIndex((l) => l.id === labId);
    return cssVar("--lab-" + (i >= 0 ? i % 6 : 0)) || "#2f786c";
  };
  const capGb = (gb) => {
    const v = Number(gb || 0);
    return v >= 1000 ? (v / 1000).toFixed(1) + " TB" : v.toFixed(0) + " GB";
  };
  const capUsage = (gb) => {
    const v = Number(gb || 0);
    return v >= 1000 ? (v / 1000).toFixed(2) + " TB" : v.toFixed(1) + " GB";
  };
  const maxLabGpuUtil = (lab) => {
    const idxs = indices(lab);
    const utils = data.gpus.filter((g) => idxs.includes(g.index)).map((g) => Number(g.util || 0));
    return utils.length ? Math.max(...utils) : 0;
  };
  const maxLabGpuVram = (lab) => {
    const idxs = indices(lab);
    let maxUsed = 0;
    let maxPct = 0;
    for (const g of data.gpus) {
      if (!idxs.includes(g.index)) continue;
      const used = Number(g.used || 0);
      const pct = g.total ? Math.round((used / Number(g.total)) * 100) : 0;
      if (used > maxUsed) maxUsed = used;
      if (pct > maxPct) maxPct = pct;
    }
    return { usedMib: maxUsed, vramPct: maxPct };
  };

  function syncUrlState() {
    const url = new URL(location.href);
    url.searchParams.delete("lab");
    url.searchParams.delete("tab");
    url.searchParams.delete("create");
    url.searchParams.delete("gpu");
    if (mode === "lab" && activeLabId) {
      url.searchParams.set("lab", activeLabId);
      if (activeTab && activeTab !== "summary") url.searchParams.set("tab", activeTab);
    } else if (mode === "create") {
      url.searchParams.set("create", "1");
      if (createGpu !== null && createGpu !== undefined) url.searchParams.set("gpu", String(createGpu));
    }
    history.replaceState(null, "", url.pathname + url.search);
    window.orviaSyncLangLinks?.();
  }

  function initFromUrl() {
    const q = new URLSearchParams(location.search);
    const labParam = q.get("lab");
    const tabParam = q.get("tab");
    const createParam = q.get("create");
    const gpuParam = q.get("gpu");
    if (createParam === "1") {
      mode = "create";
      createGpu = gpuParam !== null && /^\d+$/.test(gpuParam) ? Number(gpuParam) : null;
    } else if (labParam && data.labs.some((l) => l.id === labParam)) {
      mode = "lab";
      activeLabId = labParam;
      activeTab = ["summary", "accounts", "resources", "backups"].includes(tabParam) ? tabParam : "summary";
    }
  }

  function openLab(labId, tab = "summary", keepStaged = false) {
    if (!data.labs.some((l) => l.id === labId)) return;
    mode = "lab";
    activeLabId = labId;
    activeTab = tab;
    assigningGpu = null;
    if (!keepStaged && stagedGpu && stagedGpu.labId !== labId) stagedGpu = null;
    syncUrlState();
    renderStage();
    renderPanel();
  }

  function openCreate(gpuIdx = null) {
    if (gpuIdx === null) { window.location.assign("/labs/add"); return; }
    mode = "create";
    activeLabId = null;
    assigningGpu = null;
    stagedGpu = null;
    createGpu = gpuIdx;
    syncUrlState();
    renderStage();
    renderPanel();
  }

  function closePanel() {
    mode = null;
    activeLabId = null;
    hoveredLabId = null;
    assigningGpu = null;
    stagedGpu = null;
    syncUrlState();
    renderStage();
    renderPanel();
  }

  function hiddenInput(name, value) {
    const inp = document.createElement("input");
    inp.type = "hidden";
    inp.name = name;
    inp.value = String(value ?? "");
    return inp;
  }

  function makeSignalBadge(safe, label) {
    return el("span", label, "sig-badge " + (safe ? "sig-safe" : "sig-warn"));
  }

  function stageAssignGpu(gpuIdx, labId) {
    const lab = data.labs.find((l) => l.id === labId);
    if (!lab) return;
    if (!lab.writable) {
      window.orviaToast?.("이 연구실은 현재 변경 보호 대상입니다.");
      return;
    }
    stagedGpu = { gpu: Number(gpuIdx), labId };
    openLab(labId, "resources", true);
  }

  /* ===================== STAGE RENDERING ===================== */
  const pctOf = (used, total) =>
    Number(total) > 0 ? Math.round((Number(used || 0) / Number(total)) * 100) : null;
  // One plain word per resource level so a reader does not have to judge raw numbers.
  const LEVEL_TEXT = { low: "여유 있음", mid: "보통", high: "빠듯함" };
  const levelOf = (pct) => (pct == null ? null : pct >= 85 ? "high" : pct >= 60 ? "mid" : "low");
  const unattributedGpus = () =>
    data.gpus
      .filter((g) => {
        const services = external(g);
        const active = hasWork(g) || services.some((s) => s.active);
        return Boolean(g.unresolved_work) || (active && !owners(g.index).length && !services.length);
      })
      .map((g) => g.index);

  let lastMetrics = null;

  function setText(id, value) {
    const node = document.getElementById(id);
    if (node) node.textContent = value;
  }

  function setLevel(id, pct) {
    const node = document.getElementById(id);
    if (!node) return;
    const level = levelOf(pct);
    node.textContent = level ? t(LEVEL_TEXT[level]) : "";
    node.className = "kpi-level" + (level ? " is-" + level : "");
  }

  function renderMetrics() {
    const free = data.gpus.filter(isFree).map((g) => g.index).sort((a, b) => a - b);
    const totalUsers = data.labs.reduce((n, l) => n + l.users.length, 0);
    const liveUsers = data.labs.reduce(
      (n, l) => n + l.users.filter((u) => u.status === "running").length,
      0,
    );
    const stopped = totalUsers - liveUsers;
    const usedStorage = data.labs.reduce((n, l) => n + Number(l.used_gb || 0), 0);
    const totalStorage = data.labs.reduce((n, l) => n + Number(l.storage_gb || 0), 0);
    const cpuCount = Number(data.cpu_count || 0);
    const load = Number(data.load);
    const cpuPct = cpuCount > 0 && Number.isFinite(load) ? Math.round((load / cpuCount) * 100) : null;
    const memPct = pctOf(data.memory_used_gib, data.memory_total_gib);
    const diskPct = pctOf(usedStorage, totalStorage);

    setText("twin-labs", data.labs.length);
    setText("twin-users", totalUsers);
    setText("twin-users-live", "· " + (stopped > 0 ? t("꺼짐") + " " + stopped : t("모두 켜짐")));
    setText("twin-free", free.length);
    setText(
      "twin-free-detail",
      (free.length ? "GPU " + free.join(", ") : t("모두 배정됨")) + " · " + t("전체") + " " + data.gpus.length,
    );
    setText("twin-cpu-pct", cpuPct == null ? "N/A" : cpuPct + "%");
    setText("twin-cpu-detail", t("최근 1분 평균") + (cpuCount ? " · " + cpuCount + " " + t("스레드") : ""));
    setLevel("twin-cpu-level", cpuPct);
    const memStr = data.memory_used_gib + " / " + data.memory_total_gib + " GiB";
    setText("twin-memory-pct", memPct == null ? "N/A" : memPct + "%");
    setText("twin-memory-text", memStr);
    setLevel("twin-memory-level", memPct);
    setText("twin-host-ram", memStr);
    setText("twin-storage-pct", diskPct == null ? "N/A" : diskPct + "%");
    setText("twin-storage-text", capGb(usedStorage) + " / " + capGb(totalStorage));
    setLevel("twin-storage-level", diskPct);
    setText("twin-time", data.updated);
    lastMetrics = {
      free,
      stopped,
      totalUsers,
      cpuPct,
      memPct,
      diskPct,
      cpuDetail: t("최근 1분 평균") + (cpuCount ? " · " + cpuCount + " " + t("스레드") : ""),
      memStr,
      storageStr: capGb(usedStorage) + " / " + capGb(totalStorage),
    };
    renderSummary({ free, stopped, cpuPct, memPct });
  }

  // "지금 상태": one sentence for the whole server, then only the items someone should act on.
  function renderSummary({ free, stopped, cpuPct, memPct }) {
    const box = document.getElementById("status-summary");
    const list = document.getElementById("status-items");
    if (!box || !list) return;
    const warns = [];
    const unknown = unattributedGpus();
    if (unknown.length) {
      warns.push({
        title: t("소속을 알 수 없는 GPU 작업") + " · GPU " + unknown.join(", "),
        text: "어느 연구실의 작업인지 확인되지 않았습니다. 사용 기록에서 확인하세요.",
        action: "사용 기록 보기",
        href: "/monitor",
      });
    }
    for (const lab of data.labs) {
      const pct = pctOf(lab.used_gb, lab.storage_gb);
      if (pct == null || pct < 85) continue;
      warns.push({
        title: lab.title + " · " + t("디스크") + " " + pct + "%",
        text: "연구실 디스크가 거의 찼습니다. 용량을 늘리거나 파일을 정리해야 합니다.",
        action: "용량 관리",
        href: "/labs/" + encodeURIComponent(lab.id) + "/storage",
      });
    }
    if (memPct != null && memPct >= 85) {
      warns.push({
        title: t("서버 메모리") + " " + memPct + "%",
        text: "서버 메모리가 거의 찼습니다. 메모리를 많이 쓰는 연구실을 확인하세요.",
        action: "사용 기록 보기",
        href: "/monitor",
      });
    }
    if (cpuPct != null && cpuPct >= 85) {
      warns.push({
        title: t("CPU 부하") + " " + cpuPct + "%",
        text: "CPU가 매우 바쁩니다. 작업이 평소보다 느려질 수 있습니다.",
        action: "사용 기록 보기",
        href: "/monitor",
      });
    }
    const notes = [];
    if (free.length) notes.push(t("비어 있는 GPU") + " " + free.length);
    if (stopped > 0) notes.push(t("꺼져 있는 계정") + " " + stopped);

    box.classList.toggle("is-warn", warns.length > 0);
    box.classList.toggle("is-ok", warns.length === 0);
    setText(
      "status-headline",
      warns.length ? t("확인이 필요한 일이 있습니다") + " · " + warns.length : t("지금은 모두 정상입니다"),
    );
    const subline = document.getElementById("status-subline");
    if (subline) {
      subline.replaceChildren(
        el("span", warns.length ? "아래 항목을 누르면 확인할 화면으로 갑니다." : "급하게 확인할 문제는 없습니다."),
        ...notes.map((n) => rawEl("span", n, "status-note")),
      );
    }
    list.hidden = warns.length === 0;
    list.replaceChildren(
      ...warns.map((item) => {
        const li = el("li", null, "status-item is-warn");
        const link = el("a", null, "status-item-link");
        link.href = item.href;
        const body = el("div", null, "status-item-body");
        body.append(rawEl("strong", item.title), el("span", item.text));
        link.append(el("i", null, "vm-dot"), body, el("span", item.action + " ›", "status-item-go"));
        li.append(link);
        return li;
      }),
    );
  }

  function renderChassis() {}

  /* ===================== DIGITAL TWIN: server -> GPU -> lab ===================== */
  const VIEW_KEY = "orvia.homeView";
  let homeView = "map";
  try {
    if (localStorage.getItem(VIEW_KEY) === "list") homeView = "list";
  } catch (e) {
    /* storage may be blocked; keep the map */
  }
  const GPU_STATE_TEXT = { warn: "확인 필요", active: "사용 중", idle: "쉬는 중", free: "비어 있음" };

  const ownerFor = (gpu) => {
    if (stagedGpu && stagedGpu.gpu === gpu.index) {
      return data.labs.find((l) => l.id === stagedGpu.labId) || owners(gpu.index)[0] || null;
    }
    return owners(gpu.index)[0] || null;
  };

  function gpuInfo(gpu) {
    const owner = ownerFor(gpu);
    const services = external(gpu);
    const activeWork = hasWork(gpu) || services.some((s) => s.active);
    const assigned = Boolean(owner) || services.length > 0 || activeWork;
    const key = activeWork && !owner && !services.length ? "warn" : activeWork ? "active" : assigned ? "idle" : "free";
    return { owner, services, activeWork, key, text: GPU_STATE_TEXT[key] };
  }

  function onGpuClick(gpu, info) {
    if (info.owner) openLab(info.owner.id, "resources");
    else if (info.services.length) window.location.assign("/containers/docker/" + encodeURIComponent(info.services[0].id));
    else if (info.activeWork) window.location.assign("/monitor");
    else {
      assigningGpu = assigningGpu === gpu.index ? null : gpu.index;
      renderStage();
    }
  }

  function levelChip(pct) {
    const level = levelOf(pct);
    return el("span", level ? LEVEL_TEXT[level] : null, "kpi-level" + (level ? " is-" + level : ""));
  }

  function stateLine(key, text) {
    const line = el("span", null, "topo-state is-" + key);
    line.append(el("i", null, "vm-dot"), el("span", text));
    return line;
  }

  function applyHomeView() {
    const list = document.getElementById("home-list-view");
    const stage = document.getElementById("topo-stage");
    const legend = document.querySelector(".topo-legend");
    if (list) list.hidden = homeView !== "list";
    if (stage) stage.hidden = homeView !== "map";
    if (legend) legend.hidden = homeView !== "map";
    document.querySelectorAll("[data-home-view]").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.homeView === homeView));
    });
  }

  function renderTopology() {
    const serverBox = document.getElementById("topo-server");
    const labsBox = document.getElementById("topo-labs");
    if (!serverBox || !labsBox) return;
    const m = lastMetrics || {};
    const focusLabId = hoveredLabId || (mode === "lab" ? activeLabId : null);

    // Server node: the physical box with its shared CPU, memory and disk, and its GPU slots.
    const card = el("div", null, "topo-server-card");
    const head = el("div", null, "topo-node-head");
    head.append(
      el("strong", "GPU 서버"),
      rawEl("small", (data.gpus[0]?.name || "GPU") + " × " + data.gpus.length),
    );
    const stats = el("div", null, "topo-stats");
    for (const [label, pct, detail] of [
      ["CPU 부하", m.cpuPct, m.cpuDetail],
      ["서버 메모리", m.memPct, m.memStr],
      ["연구실 디스크", m.diskPct, m.storageStr],
    ]) {
      const row = el("div", null, "topo-stat");
      const top = el("div", null, "topo-stat-top");
      top.append(el("span", label), rawEl("strong", pct == null ? "N/A" : pct + "%"), levelChip(pct));
      row.append(top, makeFlatBarSvg(pct ?? 0, (pct ?? 0) >= 85), rawEl("small", detail || ""));
      stats.append(row);
    }
    const gpuHead = el("div", null, "topo-sub-head");
    gpuHead.append(
      el("span", "GPU"),
      rawEl("small", t("비어 있음") + " " + (m.free ? m.free.length : 0) + " / " + data.gpus.length),
    );
    const gpuList = el("div", null, "topo-gpu-list");
    for (const gpu of [...data.gpus].sort((a, b) => a.index - b.index)) {
      const info = gpuInfo(gpu);
      const util = Math.max(0, Math.min(100, Number(gpu.util || 0)));
      const slot = el("button", null, "topo-gpu is-" + info.key);
      slot.type = "button";
      slot.dataset.topoGpu = String(gpu.index);
      if (info.owner) slot.classList.add(accentClass(info.owner.id), "has-owner");
      if (assigningGpu === gpu.index) slot.classList.add("is-assigning");
      if (focusLabId) slot.classList.toggle("is-dimmed", !(info.owner && info.owner.id === focusLabId));
      const top = el("span", null, "topo-gpu-top");
      top.append(rawEl("strong", "GPU " + gpu.index), stateLine(info.key, info.text));
      if (info.key !== "free") top.append(rawEl("span", util + "%", "topo-gpu-util"));
      slot.append(top);
      const ownerText = info.owner ? info.owner.title : info.services.map((sv) => sv.name).join(", ");
      if (ownerText) slot.append(rawEl("small", "→ " + ownerText, "topo-gpu-owner"));
      else if (info.key === "free") {
        slot.append(
          el("small", assigningGpu === gpu.index ? "연결할 연구실을 누르세요" : "눌러서 연구실에 배정", "topo-gpu-hint"),
        );
      } else if (info.key === "warn") slot.append(el("small", "소속 미확인 작업", "topo-gpu-hint"));
      slot.title =
        "GPU " + gpu.index + " · " + t("사용률") + " " + util + "% · " + t("GPU 메모리") + " " +
        vramGb(gpu.used, gpu.total) + (gpu.temp != null ? " · " + gpu.temp + " °C" : "");
      slot.setAttribute("aria-label", slot.title + " · " + t(info.text) + (ownerText ? " · " + ownerText : ""));
      slot.addEventListener("click", () => onGpuClick(gpu, info));
      slot.addEventListener("pointerenter", () => {
        if (!info.owner) return;
        hoveredLabId = info.owner.id;
        updateHighlightClasses();
      });
      slot.addEventListener("pointerleave", () => {
        if (!hoveredLabId) return;
        hoveredLabId = null;
        updateHighlightClasses();
      });
      gpuList.append(slot);
    }
    card.append(head, stats, gpuHead, gpuList);
    serverBox.replaceChildren(card);

    // Right column: labs and outside services, ordered by their first GPU so wires do not cross.
    const entries = [];
    for (const lab of data.labs) {
      const idxs = indices(lab).filter(Number.isFinite);
      entries.push({ kind: "lab", lab, idxs, key: idxs.length ? Math.min(...idxs) : 999 });
    }
    const services = new Map();
    for (const gpu of data.gpus) {
      for (const sv of external(gpu)) {
        const entry = services.get(sv.id) || { kind: "service", service: sv, idxs: [], active: false };
        entry.idxs.push(gpu.index);
        entry.active = entry.active || Boolean(sv.active);
        services.set(sv.id, entry);
      }
    }
    for (const entry of services.values()) entries.push({ ...entry, key: Math.min(...entry.idxs) });
    entries.sort((a, b) => a.key - b.key);

    const colHead = el("div", null, "topo-sub-head");
    colHead.append(
      el("span", "연구실"),
      rawEl("small", data.labs.length + " · " + t("계정") + " " + (m.totalUsers ?? 0)),
    );
    const nodes = [colHead];
    for (const entry of entries) {
      if (entry.kind === "service") {
        const sv = entry.service;
        const node = el("a", null, "topo-node topo-service");
        node.href = "/containers/docker/" + encodeURIComponent(sv.id);
        node.dataset.topoService = sv.id;
        node.append(
          rawEl("strong", sv.name, "topo-node-title"),
          rawEl("small", t("외부 서비스") + " · GPU " + entry.idxs.join(", "), "topo-node-meta"),
          stateLine(entry.active ? "active" : "idle", entry.active ? "GPU 사용 중" : "쉬는 중"),
        );
        if (focusLabId) node.classList.add("is-dimmed");
        nodes.push(node);
        continue;
      }
      const lab = entry.lab;
      const util = maxLabGpuUtil(lab);
      const vram = maxLabGpuVram(lab);
      const busy = util >= 80 || vram.vramPct >= 90;
      const active = util > 0 || vram.usedMib > 32;
      const diskPct = pctOf(lab.used_gb, lab.storage_gb) ?? 0;
      const node = el("button", null, "topo-node topo-lab " + accentClass(lab.id));
      node.type = "button";
      node.dataset.topoLab = lab.id;
      const isSelected = mode === "lab" && activeLabId === lab.id;
      node.classList.toggle("is-selected", isSelected);
      if (focusLabId) node.classList.toggle("is-dimmed", focusLabId !== lab.id);
      const canAssign = assigningGpu !== null && lab.writable;
      node.classList.toggle("can-assign", canAssign);
      const foot = el("span", null, "topo-node-foot");
      const disk = rawEl("span", t("디스크") + " " + diskPct + "%", "topo-disk" + (diskPct >= 85 ? " is-high" : ""));
      foot.append(
        stateLine(busy ? "busy" : active ? "active" : "idle", busy ? "GPU 많이 사용 중" : active ? "GPU 사용 중" : "쉬는 중"),
        disk,
      );
      node.append(
        rawEl("strong", lab.title, "topo-node-title"),
        rawEl(
          "small",
          t("계정") + " " + lab.users.length + " · " + (entry.idxs.length ? "GPU " + entry.idxs.join(", ") : "GPU —"),
          "topo-node-meta",
        ),
        foot,
      );
      if (canAssign) node.append(rawEl("span", "+ GPU " + assigningGpu + " " + t("연결"), "topo-assign-hint"));
      node.setAttribute("aria-pressed", String(isSelected));
      node.addEventListener("click", () => {
        if (assigningGpu !== null) stageAssignGpu(assigningGpu, lab.id);
        else openLab(lab.id, "summary");
      });
      node.addEventListener("pointerenter", () => {
        hoveredLabId = lab.id;
        updateHighlightClasses();
      });
      node.addEventListener("pointerleave", () => {
        hoveredLabId = null;
        updateHighlightClasses();
      });
      nodes.push(node);
    }
    if (assigningGpu !== null) {
      const add = rawEl("button", "+ GPU " + assigningGpu + " · " + t("새 연구실 추가"), "topo-node topo-add");
      add.type = "button";
      add.addEventListener("click", () => openCreate(assigningGpu));
      nodes.push(add);
    }
    labsBox.replaceChildren(...nodes);
  }

  // Wires are drawn from real box positions, so they follow any layout the CSS picks.
  function drawTopoLinks() {
    const stage = document.getElementById("topo-stage");
    const svg = document.getElementById("topo-links");
    if (!stage || !svg) return;
    if (stage.hidden || getComputedStyle(svg).display === "none") {
      svg.replaceChildren();
      return;
    }
    const r = stage.getBoundingClientRect();
    if (r.width < 10 || r.height < 10) return;
    svg.setAttribute("viewBox", "0 0 " + r.width + " " + r.height);
    const focusLabId = hoveredLabId || (mode === "lab" ? activeLabId : null);
    const parts = [];
    const wire = (gpuIdx, target, cls, color) => {
      const slot = stage.querySelector('[data-topo-gpu="' + gpuIdx + '"]');
      if (!slot || !target) return;
      const a = slot.getBoundingClientRect();
      const b = target.getBoundingClientRect();
      const x1 = a.right - r.left;
      const y1 = a.top + a.height / 2 - r.top;
      const x2 = b.left - r.left;
      const y2 = b.top + b.height / 2 - r.top;
      const cp = Math.max(24, (x2 - x1) * 0.5);
      const path = svgNode("path", {
        d: "M " + x1 + " " + y1 + " C " + (x1 + cp) + " " + y1 + ", " + (x2 - cp) + " " + y2 + ", " + x2 + " " + y2,
        class: "topo-link " + cls,
      });
      if (color) path.style.stroke = color;
      parts.push(path);
      for (const [cx, cy] of [[x1, y1], [x2, y2]]) {
        const end = svgNode("circle", { cx, cy, r: 3.5, class: "topo-link-end " + cls });
        if (color) end.style.fill = color;
        parts.push(end);
      }
    };
    for (const lab of data.labs) {
      const target = stage.querySelector('[data-topo-lab="' + CSS.escape(lab.id) + '"]');
      const idxs = new Set(indices(lab).filter(Number.isFinite));
      if (stagedGpu && stagedGpu.labId === lab.id) idxs.add(stagedGpu.gpu);
      for (const idx of idxs) {
        const gpu = data.gpus.find((g) => g.index === idx);
        let cls = gpu && hasWork(gpu) ? "is-active" : "is-idle";
        if (stagedGpu && stagedGpu.gpu === idx && stagedGpu.labId === lab.id) cls = "is-draft";
        if (focusLabId) cls += focusLabId === lab.id ? " is-focus" : " is-dim";
        wire(idx, target, cls, labColor(lab.id));
      }
    }
    for (const gpu of data.gpus) {
      for (const sv of external(gpu)) {
        const target = stage.querySelector('[data-topo-service="' + CSS.escape(sv.id) + '"]');
        wire(gpu.index, target, "is-service" + (sv.active ? " is-active" : "") + (focusLabId ? " is-dim" : ""), "");
      }
    }
    svg.replaceChildren(...parts);
  }

  function makeFlatBarSvg(pct, high = false, tone = "") {
    const clamped = Math.max(0, Math.min(100, Math.round(Number(pct || 0))));
    const svg = svgNode("svg", {
      viewBox: "0 0 100 6",
      preserveAspectRatio: "none",
      class: "cloud-bar-svg",
      "aria-hidden": "true",
    });
    const fillCls = "cloud-bar-fill" + (tone ? " " + tone : "") + (high ? " is-high" : "");
    svg.append(
      svgNode("rect", { x: 0, y: 0, width: 100, height: 6, rx: 3, fill: "var(--track-bg)" }),
      svgNode("rect", {
        x: 0,
        y: 0,
        width: clamped,
        height: 6,
        rx: 3,
        class: fillCls,
      }),
    );
    return svg;
  }

  function renderStage() {
    root.classList.toggle("is-split", mode !== null);
    const mapEl = document.getElementById("twin-map");
    mapEl?.classList.toggle("is-assign-mode", assigningGpu !== null);
    const resetBtn = document.getElementById("twin-reset");
    if (resetBtn) {
      resetBtn.hidden = mode === null;
      resetBtn.textContent = t("패널 접기");
    }
    renderMetrics();

    const pendingBar = document.getElementById("twin-pending-bar");
    const pendingApply = document.getElementById("twin-pending-apply");
    const pendingClear = document.getElementById("twin-pending-clear");
    if (assigningGpu !== null) {
      const lbl = document.getElementById("twin-pending-label");
      lbl.replaceChildren(
        rawEl("strong", "GPU " + assigningGpu),
        document.createTextNode(" · "),
        el("span", "연결할 연구실을 누르세요"),
      );
      if (pendingApply) pendingApply.hidden = true;
      if (pendingClear) pendingClear.textContent = t("취소");
      pendingBar.hidden = false;
    } else if (stagedGpu) {
      const target = data.labs.find((l) => l.id === stagedGpu.labId);
      const lbl = document.getElementById("twin-pending-label");
      lbl.replaceChildren(
        rawEl("strong", "GPU " + stagedGpu.gpu),
        document.createTextNode(" -> "),
        rawEl("span", target ? target.title : stagedGpu.labId),
        document.createTextNode(" · "),
        el("span", "배정 대기"),
      );
      if (pendingApply) pendingApply.hidden = false;
      if (pendingClear) pendingClear.textContent = t("초기화");
      pendingBar.hidden = false;
    } else {
      pendingBar.hidden = true;
    }

    const focusLabId = hoveredLabId || (mode === "lab" ? activeLabId : null);

    // 1. Left Panel: NVIDIA H200 8-GPU Rack Table (hardware slot order 0..N)
    const gpuContainer = document.getElementById("twin-gpus");
    const gpuFragments = [];
    const effectiveOwnerFor = (gpu) => {
      if (stagedGpu && stagedGpu.gpu === gpu.index) {
        return data.labs.find((l) => l.id === stagedGpu.labId) || owners(gpu.index)[0] || null;
      }
      return owners(gpu.index)[0] || null;
    };
    const sortedGpus = [...(data.gpus || [])].sort((a, b) => a.index - b.index);

    for (const gpu of sortedGpus) {
      const gpuOwners = owners(gpu.index);
      const effectiveOwner = effectiveOwnerFor(gpu);
      const services = external(gpu);
      const activeWork = hasWork(gpu) || services.some((s) => s.active);
      const assigned = Boolean(effectiveOwner) || services.length > 0 || activeWork;
      const isAssigning = assigningGpu === gpu.index;
      const highlighted =
        isAssigning ||
        (focusLabId &&
          (gpuOwners.some((o) => o.id === focusLabId) ||
            (stagedGpu && stagedGpu.gpu === gpu.index && stagedGpu.labId === focusLabId)));
      const utilPct = Math.max(0, Math.min(100, Number(gpu.util || 0)));
      const vramPct = gpu.total ? Math.round((Number(gpu.used || 0) / Number(gpu.total)) * 100) : 0;

      const row = document.createElement("div");
      row.dataset.gpuRow = String(gpu.index);
      row.setAttribute("role", "button");
      row.setAttribute("tabindex", "0");
      row.className = "rack-row";
      if (!assigned) row.classList.add("is-idle");
      if (isAssigning) row.classList.add("is-assigning");
      if (highlighted) row.classList.add("is-selected");
      if (focusLabId && !highlighted) row.classList.add("is-dimmed");
      const ownerSummary = [effectiveOwner?.title, ...services.map((s) => s.name)]
        .filter(Boolean)
        .join(", ");
      row.setAttribute(
        "aria-label",
        "GPU " + gpu.index + " · " + (ownerSummary || t(activeWork ? "소속 미확인 작업" : "비어 있음")),
      );

      const slotCol = rawEl("strong", "GPU " + gpu.index, "rack-slot");

      const unattributed = activeWork && !effectiveOwner && !services.length;
      const statusStateCls = unattributed
        ? "is-warn"
        : activeWork
          ? "is-active"
          : assigned
            ? "is-running"
            : "is-idle";
      const statusText = unattributed ? "확인 필요" : activeWork ? "사용 중" : assigned ? "쉬는 중" : "비어 있음";
      const statusCol = el("span", null, "rack-status " + statusStateCls);
      statusCol.append(el("i", null, "vm-dot"), el("span", statusText));

      const computeCol = el("div", null, "rack-metric rack-compute");
      const computeHead = el("div", null, "rack-metric-head");
      computeHead.append(
        el("small", "사용률", "rack-mobile-label"),
        rawEl("strong", utilPct + "%", "rack-metric-val" + (utilPct > 0 ? " is-live" : "")),
      );
      computeCol.append(computeHead, makeFlatBarSvg(utilPct, utilPct >= 85, "is-compute"));

      const vramCol = el("div", null, "rack-metric rack-vram-col");
      const vramHead = el("div", null, "rack-metric-head");
      vramHead.append(
        el("small", "GPU 메모리", "rack-mobile-label"),
        rawEl(
          "span",
          vramGb(gpu.used, gpu.total),
          "rack-metric-val" + (Number(gpu.used || 0) > 32 ? " is-live" : ""),
        ),
      );
      vramCol.append(vramHead, makeFlatBarSvg(vramPct, vramPct >= 85, "is-vram"));

      const ownerCol = el("div", null, "rack-owner");
      if (effectiveOwner) {
        const nameEl = rawEl("span", effectiveOwner.title, "rack-owner-name");
        nameEl.title = effectiveOwner.title;
        ownerCol.append(nameEl);
      }
      for (const service of services) {
        const label = service.name + (service.active ? " · " + t("GPU 작업") : "");
        const link = rawEl("a", label, "rack-owner-link");
        link.href = "/containers/docker/" + encodeURIComponent(service.id);
        link.title = label;
        link.addEventListener("click", (event) => event.stopPropagation());
        ownerCol.append(link);
      }
      if (gpu.unresolved_work || (activeWork && !effectiveOwner && !services.length)) {
        ownerCol.append(el("span", "소속 미확인 작업", "rack-owner-name is-muted"));
      }
      if (!assigned) {
        const assignBtn = el(
          "button",
          isAssigning ? "대상 선택" : "+ 배정",
          "gpu-assign-btn" + (isAssigning ? " active" : ""),
        );
        assignBtn.type = "button";
        assignBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          assigningGpu = assigningGpu === gpu.index ? null : gpu.index;
          renderStage();
        });
        ownerCol.append(assignBtn);
      }

      row.append(slotCol, statusCol, computeCol, vramCol, ownerCol);
      row.addEventListener("pointerenter", () => {
        if (effectiveOwner) {
          hoveredLabId = effectiveOwner.id;
          updateHighlightClasses();
        }
      });
      row.addEventListener("pointerleave", () => {
        if (hoveredLabId) {
          hoveredLabId = null;
          updateHighlightClasses();
        }
      });
      row.addEventListener("click", () => {
        if (effectiveOwner) {
          openLab(effectiveOwner.id, "resources");
        } else if (services.length) {
          window.location.assign("/containers/docker/" + encodeURIComponent(services[0].id));
        } else if (activeWork) {
          window.location.assign("/monitor");
        } else {
          assigningGpu = assigningGpu === gpu.index ? null : gpu.index;
          renderStage();
        }
      });
      row.addEventListener("keydown", (e) => {
        if (e.target !== row) return;
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          row.click();
        }
      });
      if (window.OrviaViz?.hint) {
        window.OrviaViz.hint(
          row,
          "GPU " +
            gpu.index +
            " · " +
            t("사용률") +
            " " +
            gpu.util +
            "%\n" +
            t("GPU 메모리") +
            " " +
            vramGb(gpu.used, gpu.total) +
            " · " +
            gpu.temp +
            " °C",
        );
      }
      gpuFragments.push(row);
    }
    gpuContainer.replaceChildren(...gpuFragments);

    // 2. Right Panel: University Labs Allocation Table
    const labContainer = document.getElementById("twin-laboratories");
    const labFragments = [];
    for (const lab of data.labs) {
      const cat = catalogLab(lab.id);
      const isShared = cat?.account_layout === "shared";
      const isSelected = mode === "lab" && activeLabId === lab.id;
      const isDimmed = Boolean(focusLabId && focusLabId !== lab.id);
      const idxs = indices(lab);
      const util = maxLabGpuUtil(lab);
      const vram = maxLabGpuVram(lab);
      const hasActiveVram = vram.usedMib > 32;
      const diskPct = Math.min(
        100,
        Math.max(0, Math.round((Number(lab.used_gb || 0) / Math.max(1, Number(lab.storage_gb || 1))) * 100)),
      );

      const row = document.createElement("div");
      row.className =
        "alloc-row" +
        (isSelected ? " is-selected" : "") +
        (isDimmed ? " is-dimmed" : "") +
        (assigningGpu !== null && lab.writable ? " can-assign" : "");
      row.dataset.labNode = lab.id;
      row.setAttribute("tabindex", "0");
      row.setAttribute("role", "button");
      row.setAttribute("aria-pressed", String(isSelected));

      const nameCol = el("div", null, "alloc-name");
      const subText = isShared ? t("공용 컨테이너") : t("개별 컨테이너");
      const titleEl = rawEl("strong", lab.title);
      titleEl.title = lab.title;
      const subEl = rawEl("small", subText);
      subEl.title = isShared
        ? t("실행환경은 공유하지만 개인 폴더(/home)는 계정별로 격리 보호됩니다.")
        : t("계정마다 독립된 컨테이너와 SSH 포트를 사용합니다.");
      nameCol.append(titleEl, subEl);

      const accCol = rawEl("span", String(lab.users.length), "alloc-num");
      accCol.dataset.label = t("계정");
      const gpuCol = rawEl("span", idxs.length ? "GPU " + idxs.join(", ") : "—", "alloc-mono");

      const diskCol = el("div", null, "alloc-disk");
      const diskText = el("span", null, "alloc-disk-text");
      diskText.append(
        rawEl("strong", diskPct + "%"),
        rawEl("small", capUsage(lab.used_gb) + " / " + capGb(lab.storage_gb)),
      );
      diskCol.append(diskText, makeFlatBarSvg(diskPct, diskPct >= 85));

      const labBusyWarn = util >= 80 || vram.vramPct >= 90;
      const labActive = util > 0 || hasActiveVram;
      const stateCol = el(
        "span",
        null,
        "alloc-status " + (labBusyWarn ? "is-warn" : labActive ? "is-running" : "is-idle"),
      );
      // Plain words in the list; the exact GPU numbers stay in the GPU table and the hover hint.
      const stateText = labBusyWarn ? "GPU 많이 사용 중" : labActive ? "GPU 사용 중" : "쉬는 중";
      stateCol.append(el("i", null, "vm-dot"), el("span", stateText));
      stateCol.title = t("사용률") + " " + util + "% · " + t("GPU 메모리") + " " + vram.vramPct + "%";

      const actionsCol = el("div", null, "alloc-actions");
      if (assigningGpu !== null && lab.writable) {
        const targetGpu = assigningGpu;
        const assignTargetBtn = rawEl(
          "button",
          "+ GPU " + targetGpu + " " + t("연결"),
          "alloc-assign-btn",
        );
        assignTargetBtn.type = "button";
        assignTargetBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          stageAssignGpu(targetGpu, lab.id);
        });
        actionsCol.append(assignTargetBtn);
      } else {
        // One clear entry point; accounts, resources and guides are tabs inside the panel.
        const manageBtn = el("button", "관리 ›", "alloc-link-btn");
        manageBtn.type = "button";
        manageBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          openLab(lab.id, "summary");
        });
        actionsCol.append(manageBtn);
      }

      row.append(nameCol, accCol, gpuCol, diskCol, stateCol, actionsCol);
      row.addEventListener("pointerenter", () => {
        hoveredLabId = lab.id;
        updateHighlightClasses();
      });
      row.addEventListener("pointerleave", () => {
        hoveredLabId = null;
        updateHighlightClasses();
      });
      row.addEventListener("click", () => openLab(lab.id, "summary"));
      row.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          openLab(lab.id, "summary");
        }
      });
      labFragments.push(row);
    }

    const freeCount = data.gpus.filter(isFree).length;
    const createRow = document.createElement("button");
    createRow.type = "button";
    createRow.className = "alloc-create-row";
    createRow.append(
      rawEl(
        "strong",
        assigningGpu !== null
          ? "+ GPU " + assigningGpu + " · " + t("새 연구실 추가")
          : "+ " + t("연구실 추가"),
      ),
      rawEl("span", t("여유 GPU") + " " + freeCount, "alloc-create-meta"),
    );
    createRow.addEventListener("click", () => openCreate(assigningGpu));
    labFragments.push(createRow);

    labContainer.replaceChildren(...labFragments);

    renderTopology();
    applyHomeView();
    requestAnimationFrame(drawTopoLinks);
  }

  function updateHighlightClasses() {
    const focusLabId = hoveredLabId || (mode === "lab" ? activeLabId : null);
    document.querySelectorAll("[data-topo-lab]").forEach((n) => {
      n.classList.toggle("is-dimmed", Boolean(focusLabId && n.dataset.topoLab !== focusLabId));
    });
    document.querySelectorAll("[data-topo-service]").forEach((n) => n.classList.toggle("is-dimmed", Boolean(focusLabId)));
    document.querySelectorAll("[data-topo-gpu]").forEach((n) => {
      const owner = ownerFor({ index: Number(n.dataset.topoGpu) });
      n.classList.toggle("is-dimmed", Boolean(focusLabId && !(owner && owner.id === focusLabId)));
    });
    drawTopoLinks();
    document.querySelectorAll("[data-lab-node]").forEach((row) => {
      row.classList.toggle("is-dimmed", Boolean(focusLabId && row.dataset.labNode !== focusLabId));
    });
    document.querySelectorAll("[data-gpu-row]").forEach((row) => {
      const idx = Number(row.dataset.gpuRow);
      const ownerMatch =
        owners(idx).some((o) => o.id === focusLabId) ||
        (stagedGpu && stagedGpu.gpu === idx && stagedGpu.labId === focusLabId);
      row.classList.toggle("is-selected", Boolean(focusLabId && ownerMatch));
      row.classList.toggle("is-dimmed", Boolean(focusLabId && !ownerMatch));
    });
  }

  function bindPinDrag(pin, gpuIdx) {
    pin.addEventListener("pointerdown", (e) => {
      e.stopPropagation();
      assigningGpu = null;
      dragging = { gpu: gpuIdx, x: e.clientX, y: e.clientY, targetLabId: null };
      pin.setPointerCapture(e.pointerId);

      const onMove = (ev) => {
        if (!dragging) return;
        dragging.x = ev.clientX;
        dragging.y = ev.clientY;
        let hit = null;
        document.querySelectorAll("[data-lab-node]").forEach((card) => {
          const r = card.getBoundingClientRect();
          const inside =
            ev.clientX >= r.left - 14 &&
            ev.clientX <= r.right + 12 &&
            ev.clientY >= r.top - 10 &&
            ev.clientY <= r.bottom + 10;
          card.classList.toggle("drop-ready", inside);
          if (inside) hit = card.dataset.labNode;
        });
        dragging.targetLabId = hit;
        drawWires();
      };

      const onUp = () => {
        pin.removeEventListener("pointermove", onMove);
        pin.removeEventListener("pointerup", onUp);
        pin.removeEventListener("pointercancel", onUp);
        const target = dragging?.targetLabId;
        dragging = null;
        document.querySelectorAll("[data-lab-node]").forEach((c) => c.classList.remove("drop-ready"));
        if (target) stageAssignGpu(gpuIdx, target);
        else drawWires();
      };

      pin.addEventListener("pointermove", onMove);
      pin.addEventListener("pointerup", onUp);
      pin.addEventListener("pointercancel", onUp);
    });
  }

  function drawWires() {
    const canvas = document.getElementById("twin-map");
    const svg = document.getElementById("twin-wires");
    if (!canvas || !svg) return;
    if (getComputedStyle(svg).display === "none") {
      svg.replaceChildren();
      return;
    }
    const r = canvas.getBoundingClientRect();
    if (r.width < 10 || r.height < 10) return;
    svg.setAttribute("viewBox", "0 0 " + r.width + " " + r.height);
    const focusLabId = hoveredLabId || (mode === "lab" ? activeLabId : null);
    const paths = [];

    for (const lab of data.labs) {
      const pinEl = document.querySelector(`[data-lab-pin="${CSS.escape(lab.id)}"]`);
      const cardEl = document.querySelector(`[data-lab-node="${CSS.escape(lab.id)}"]`);
      const endBox = (pinEl || cardEl)?.getBoundingClientRect();
      if (!endBox) continue;
      const tx = endBox.left + (pinEl ? endBox.width / 2 : 0) - r.left;
      const ty = endBox.top + endBox.height / 2 - r.top;

      const labGpus = new Set(indices(lab));
      if (stagedGpu && stagedGpu.labId === lab.id) labGpus.add(stagedGpu.gpu);

      for (const idx of labGpus) {
        const gPin = document.querySelector(`[data-gpu-pin="${idx}"]`);
        const gRow = document.querySelector(`[data-gpu-row="${idx}"]`);
        const startBox = (gPin || gRow)?.getBoundingClientRect();
        if (!startBox) continue;
        const x = startBox.left + (gPin ? startBox.width / 2 : startBox.width) - r.left;
        const y = startBox.top + startBox.height / 2 - r.top;
        const cp = Math.max(22, Math.abs(tx - x) * 0.48);

        const p = svgNode("path", {
          d: `M ${x} ${y} C ${x + cp} ${y}, ${tx - cp} ${ty}, ${tx} ${ty}`,
        });
        const accent = accentClass(lab.id);
        p.classList.add(accent);
        const isActive = focusLabId === lab.id;
        const isDim = Boolean(focusLabId && focusLabId !== lab.id);
        if (isActive) p.classList.add("active");
        else if (isDim) p.classList.add("dimmed");
        if (stagedGpu && stagedGpu.gpu === idx && stagedGpu.labId === lab.id) {
          p.classList.add("draft-wire");
        }
        const c1 = svgNode("circle", { cx: x, cy: y, r: 3.2, class: "wire-end " + accent + (isActive ? " active" : isDim ? " dimmed" : "") });
        const c2 = svgNode("circle", { cx: tx, cy: ty, r: 3.2, class: "wire-end " + accent + (isActive ? " active" : isDim ? " dimmed" : "") });
        paths.push(p, c1, c2);
      }
    }

    if (dragging) {
      const gPin = document.querySelector(`[data-gpu-pin="${dragging.gpu}"]`);
      const startBox = gPin?.getBoundingClientRect();
      if (startBox) {
        const x = startBox.left + startBox.width / 2 - r.left;
        const y = startBox.top + startBox.height / 2 - r.top;
        const tx = dragging.x - r.left;
        const ty = dragging.y - r.top;
        const cp = Math.max(32, Math.abs(tx - x) * 0.45);
        const draft = svgNode("path", {
          d: `M ${x} ${y} C ${x + cp} ${y}, ${tx - cp} ${ty}, ${tx} ${ty}`,
          class: "draft-wire",
        });
        paths.push(draft);
      }
    }

    svg.replaceChildren(...paths);
  }

  /* ===================== RIGHT SPLIT PANEL ===================== */
  function renderPanel() {
    const panel = document.getElementById("twin-panel");
    if (!panel) return;
    if (mode === null) {
      panel.hidden = true;
      panel.replaceChildren();
      return;
    }
    panel.hidden = false;
    if (mode === "create") {
      panel.replaceChildren(...buildCreatePanel());
      window.orviaBindReview?.(panel);
      return;
    }
    const lab = data.labs.find((l) => l.id === activeLabId);
    if (!lab) {
      closePanel();
      return;
    }
    panel.replaceChildren(...buildLabPanel(lab));
    window.orviaBindReview?.(panel);
  }

  function buildLabPanel(lab) {
    const cat = catalogLab(lab.id);
    const idxs = indices(lab);
    const nextUrl = "/?lab=" + encodeURIComponent(lab.id) + "&tab=" + encodeURIComponent(activeTab);

    // Header
    const head = el("div", null, "split-panel-head");
    const top = el("div", null, "split-head-top");
    const titleBox = el("div", null, "split-head-title");
    const dot = el("span", null, "split-head-dot " + accentClass(lab.id));
    const titleMeta = document.createElement("div");
    titleMeta.append(
      rawEl("h2", lab.title),
      rawEl(
        "p",
        (idxs.length ? "GPU " + idxs.join(", ") : t("미배정")) +
          " · " +
          capUsage(lab.used_gb) +
          " / " +
          capGb(lab.storage_gb),
        "split-head-sub",
      ),
    );
    titleBox.append(dot, titleMeta);

    const actions = el("div", null, "split-head-actions");
    actions.append(
      el("span", lab.writable ? "편집 허용" : "조회 전용", "badge " + (lab.writable ? "running" : "")),
    );
    const fullLink = document.createElement("a");
    fullLink.className = "split-full-link";
    fullLink.href = "/labs/" + encodeURIComponent(lab.id);
    fullLink.textContent = t("전체 보기") + " ›";
    const closeBtn = document.createElement("button");
    closeBtn.className = "split-close-btn";
    closeBtn.type = "button";
    closeBtn.setAttribute("aria-label", t("닫기"));
    closeBtn.append(svgCloseIcon());
    closeBtn.addEventListener("click", closePanel);
    actions.append(fullLink, closeBtn);
    top.append(titleBox, actions);

    const tabs = el("div", null, "split-tabs");
    const tabDefs = [
      ["summary", t("요약")],
      ["accounts", t("계정") + " (" + lab.users.length + ")"],
      ["resources", t("자원 할당")],
      ["backups", t("백업 · 안내서")],
    ];
    for (const [key, label] of tabDefs) {
      const btn = rawEl("button", label, "split-tab-btn" + (activeTab === key ? " active" : ""));
      btn.type = "button";
      btn.addEventListener("click", () => {
        activeTab = key;
        syncUrlState();
        renderPanel();
      });
      tabs.append(btn);
    }
    head.append(top, tabs);

    // Body
    const body = el("div", null, "split-panel-body");
    if (activeTab === "summary") renderSummaryTab(body, lab, cat, idxs);
    else if (activeTab === "accounts") renderAccountsTab(body, lab, cat, nextUrl);
    else if (activeTab === "resources") renderResourcesTab(body, lab, cat, idxs, nextUrl);
    else renderBackupsTab(body, lab, nextUrl);

    return [head, body];
  }

  function renderSummaryTab(body, lab, cat, idxs) {
    const isoCard = el("div", null, "panel-section-card");
    const isoHead = el("div", null, "panel-card-head");
    isoHead.append(el("strong", "접근 및 저장 격리 구조"));
    isoCard.append(isoHead);

    const stack = el("div", null, "iso-stack");
    const mkIso = (title, pathTag, desc, pill, shared) => {
      const r = el("div", null, "iso-row" + (shared ? " is-shared" : ""));
      const l = document.createElement("div");
      const titleLine = document.createElement("div");
      titleLine.className = "iso-title-line";
      titleLine.append(el("strong", title));
      if (pathTag) titleLine.append(rawEl("code", pathTag, "iso-code"));
      l.append(titleLine, el("span", desc));
      r.append(l, rawEl("span", t(pill), "iso-pill"));
      return r;
    };
    stack.append(
      mkIso(
        "배정 GPU 공동 사용",
        "",
        "할당된 GPU만 컨테이너에 연결",
        idxs.length ? "GPU " + idxs.join(", ") : t("미배정"),
        false,
      ),
      mkIso("개인 홈", "/home/<ID>", "일반 계정은 본인 홈 폴더만 접근", "개인 격리", false),
      mkIso("연구실 저장공간", "", "전체 계정이 하나의 저장공간을 함께 사용", "단일 저장공간", true),
    );
    isoCard.append(stack);
    body.append(isoCard);

    const quotaCard = el("div", null, "panel-section-card soft");
    const qHead = el("div", null, "panel-card-head");
    qHead.append(el("strong", "자원 요약"));
    quotaCard.append(qHead);

    const mkKv = (k, v) => {
      const row = el("div", null, "stat-kv-row");
      row.append(el("span", k), rawEl("strong", v));
      return row;
    };
    const catUsers = cat?.users || [];
    const cpuSet = [...new Set(catUsers.map((u) => u.cpu || 0))];
    const ramSet = [...new Set(catUsers.map((u) => u.ram || 0))];
    let quotaLabel = t("확인 필요");
    if (catUsers.length) {
      if (cpuSet.length === 1 && ramSet.length === 1) {
        const cVal = cpuSet[0] ? cpuSet[0] + " " + t("코어") : t("제한 없음");
        const rVal = ramSet[0] ? ramSet[0] + " GiB" : t("제한 없음");
        quotaLabel = cVal + " · RAM " + rVal;
      } else {
        quotaLabel = t("계정별 한도 설정");
      }
    }
    const runningCnt = lab.users.filter((u) => u.status === "running").length;
    quotaCard.append(
      mkKv("실행 계정", runningCnt + " / " + lab.users.length),
      mkKv(
        "구성 방식",
        t(cat?.account_layout === "shared" ? "공용 컨테이너" : "계정별 컨테이너"),
      ),
      mkKv("CPU · 메모리 한도", quotaLabel),
      mkKv(
        "연구실 디스크",
        capUsage(lab.used_gb) + " / " + capGb(lab.storage_gb),
      ),
    );
    body.append(quotaCard);

    const pathCard = el("div", null, "panel-section-card");
    pathCard.append(
      el("span", "서버 저장 경로 (관리자 SFTP 기준)", "muted"),
      rawEl("code", lab.storage_path || "N/A", "host-storage-path"),
    );
    body.append(pathCard);

    const links = el("div", null, "split-links-row");
    const filesA = document.createElement("a");
    filesA.className = "split-nav-tile";
    filesA.href = "/labs/" + encodeURIComponent(lab.id) + "/files";
    filesA.textContent = t("저장공간 분석") + " ›";
    const maintA = document.createElement("a");
    maintA.className = "split-nav-tile";
    maintA.href = "/containers/" + encodeURIComponent(lab.id);
    maintA.textContent = t("컨테이너 관리") + " ›";
    links.append(filesA, maintA);
    body.append(links);
  }

  function renderAccountsTab(body, lab, cat, nextUrl) {
    const toolbar = el("div", null, "panel-acc-toolbar");
    const search = document.createElement("input");
    search.type = "search";
    search.placeholder = t("ID · 이름 · 포트 검색");
    search.autocomplete = "off";
    const toggleAdd = el("button", "+ 계정 추가", "btn-sm");
    toggleAdd.type = "button";
    if (!lab.writable) toggleAdd.disabled = true;
    toolbar.append(search, toggleAdd);
    body.append(toolbar);
    if (cat?.account_backend === "native_etc") {
      body.append(el("p", "비밀번호는 이 대시보드 또는 서버 접속 후 직접 변경할 수 있습니다.", "safe-edit"));
    }

    // Collapsible Create Account Form (real /hot-action submit)
    const addBox = el("div", null, "panel-section-card soft");
    addBox.hidden = !autoOpenAddAccount;
    autoOpenAddAccount = false;
    const addHead = el("div", null, "panel-card-head");
    addHead.append(el("strong", "새 계정 생성"), makeSignalBadge(true, "무중단 · 즉시 적용"));
    addBox.append(addHead);

    const addForm = document.createElement("form");
    addForm.method = "post";
    addForm.action = "/hot-action";
    addForm.className = "panel-inline-form";
    addForm.dataset.labTitle = lab.title;
    addForm.dataset.impact = t(
      cat?.account_layout === "shared" ? "공용 컨테이너 계정 추가" : "개인 컨테이너 생성",
    );
    addForm.dataset.review = t(
      "개인 계정을 추가하고 연구실 자원을 연결합니다. 기존 사용자의 자료와 실행 환경은 유지됩니다.",
    );
    addForm.dataset.reviewTone = "safe";

    const uniqueContainers = [];
    const seenContainers = new Set();
    for (const u of cat?.users || []) {
      if (seenContainers.has(u.container)) continue;
      seenContainers.add(u.container);
      uniqueContainers.push(u);
    }
    const baseUser = uniqueContainers[0]?.name || lab.users[0]?.name || "";

    addForm.append(
      hiddenInput("csrf", csrf),
      hiddenInput("action", "account_create"),
      hiddenInput("lab", lab.id),
      hiddenInput("confirm", lab.id),
      hiddenInput("next", nextUrl),
    );
    if (cat?.account_layout !== "shared" && uniqueContainers.length > 1) {
      const lbl = el("label", "기준 개발환경");
      const sel = document.createElement("select");
      sel.name = "user";
      for (const u of uniqueContainers) {
        const opt = rawEl("option", u.name + " · " + u.image);
        opt.value = u.name;
        sel.append(opt);
      }
      addForm.append(lbl, sel);
    } else {
      addForm.append(hiddenInput("user", baseUser));
    }

    const row1 = el("div", null, "panel-form-2col");
    const c1 = document.createElement("div");
    const inNewUser = document.createElement("input");
    inNewUser.name = "new_user";
    inNewUser.required = true;
    inNewUser.pattern = "[a-zA-Z][a-zA-Z0-9_-]{1,30}";
    inNewUser.placeholder = "kim";
    c1.append(el("label", "새 계정 ID"), inNewUser);

    const c2 = document.createElement("div");
    const inPw = document.createElement("input");
    inPw.type = "password";
    inPw.name = "password";
    inPw.minLength = 8;
    inPw.maxLength = 128;
    inPw.required = true;
    inPw.autocomplete = "new-password";
    inPw.placeholder = t("8자 이상");
    c2.append(el("label", "새 비밀번호"), inPw);
    row1.append(c1, c2);

    const row2 = el("div", null, "panel-form-2col");
    const c3 = document.createElement("div");
    const inDisp = document.createElement("input");
    inDisp.name = "display_name";
    inDisp.maxLength = 100;
    inDisp.placeholder = t("선택 입력");
    c3.append(el("label", "사용자명"), inDisp);

    const c4 = document.createElement("div");
    const inSid = document.createElement("input");
    inSid.name = "student_id";
    inSid.maxLength = 40;
    inSid.placeholder = t("선택 입력");
    c4.append(el("label", "학번"), inSid);
    row2.append(c3, c4);

    const addBtn = el("button", "계정 생성", "btn-sm");
    addBtn.type = "submit";
    if (!lab.writable) addBtn.disabled = true;

    addForm.append(row1, row2, addBtn);
    addBox.append(addForm);
    body.append(addBox);

    toggleAdd.addEventListener("click", () => {
      addBox.hidden = !addBox.hidden;
    });

    // Account List
    const list = el("div", null, "panel-acc-list");
    const emptyMsg = el("p", "검색 결과 없음", "muted");
    emptyMsg.hidden = lab.users.length > 0;

    const hostAddr = accessHost || location.hostname;
    const itemEls = [];
    for (const u of lab.users) {
      const item = el("div", null, "panel-acc-item");
      const displayName = u.profile?.display_name || u.name;
      item.dataset.search =
        (u.name + " " + displayName + " " + (u.port || "") + " " + (u.profile?.student_id || "")).toLowerCase();

      const sum = el("div", null, "panel-acc-summary");
      const ident = el("div", null, "panel-acc-identity");
      const nameRow = el("div", null, "panel-acc-name-row");
      const dot = el(
        "span",
        null,
        "presence " + (u.status === "running" ? "online" : "offline"),
      );
      nameRow.append(dot, rawEl("strong", u.name));
      const portMeta = rawEl(
        "div",
        t("포트") + " " + (u.port || "—") + " · " + t(u.status === "running" ? "실행 중" : "중지"),
        "panel-acc-port",
      );
      ident.append(nameRow, portMeta);

      const btns = el("div", null, "panel-acc-btns");
      const cmdBtn = el("button", "명령어", "btn-chip");
      cmdBtn.type = "button";
      const sshCmd = "ssh -p " + (u.port || 22) + " " + u.name + "@" + hostAddr;
      cmdBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        window.orviaCopy?.(sshCmd, "SSH 접속 명령어를 복사했습니다.");
      });

      const guideBtn = el("button", "접속 안내 복사", "btn-chip teal");
      guideBtn.type = "button";
      const guideText = [
        "[" + lab.title + "] " + t("GPU 서버 접속 안내"),
        "- " + t("사용자") + ": " + u.name,
        "- " + t("접속 명령") + ": " + sshCmd,
        "- " + t("개인 폴더") + ": /home/" + u.name,
      ].join("\n");
      guideBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        window.orviaCopy?.(guideText, "접속 안내 문구를 복사했습니다.");
      });

      btns.append(cmdBtn, guideBtn);
      sum.append(ident, btns);

      const exp = el("div", null, "panel-acc-expand");
      exp.hidden = true;
      const catUser = cat?.users?.find((cu) => cu.name === u.name);
      const facts = el("div", null, "panel-acc-facts");
      facts.append(
        rawEl("span", t("사용자명") + ": " + (u.profile?.display_name || "N/A")),
        rawEl("span", t("학번") + ": " + (u.profile?.student_id || "N/A")),
        rawEl("span", t("이메일") + ": " + (u.profile?.email || "N/A")),
        rawEl(
          "span",
          "CPU: " +
            (catUser?.cpu ? catUser.cpu + " " + t("코어") : t("제한 없음")) +
            " · RAM: " +
            (catUser?.ram ? catUser.ram + " GiB" : t("제한 없음")),
        ),
      );
      const editLink = document.createElement("a");
      editLink.className = "split-nav-tile";
      editLink.href =
        "/labs/" + encodeURIComponent(lab.id) + "/accounts#account-" + encodeURIComponent(u.name);
      editLink.textContent = t("계정 관리에서 편집 · 비밀번호 변경 · 삭제") + " ›";
      exp.append(facts, editLink);

      sum.addEventListener("click", () => {
        exp.hidden = !exp.hidden;
      });

      item.append(sum, exp);
      list.append(item);
      itemEls.push(item);
    }

    search.addEventListener("input", () => {
      const q = search.value.trim().toLowerCase();
      let shown = 0;
      for (const node of itemEls) {
        const match = !q || node.dataset.search.includes(q);
        node.hidden = !match;
        if (match) shown++;
      }
      emptyMsg.hidden = shown > 0;
    });

    body.append(list, emptyMsg);
  }

  function renderResourcesTab(body, lab, cat, idxs, nextUrl) {
    // 1. GPU Allocation Card
    const gpuCard = el("div", null, "panel-section-card");
    const gpuHead = el("div", null, "panel-card-head");
    gpuHead.append(el("strong", "GPU 배정"), makeSignalBadge(false, "환경 재생성 · 저장 자료 유지"));
    gpuCard.append(gpuHead);

    const affected = lab.users.map((u) => u.name).join(", ");
    const gpuForm = document.createElement("form");
    gpuForm.method = "post";
    gpuForm.action = "/hot-action";
    gpuForm.className = "panel-inline-form";
    gpuForm.dataset.labTitle = lab.title;
    gpuForm.dataset.impact = t("연구실 환경 재생성");
    if (affected) gpuForm.dataset.affectedAccounts = affected;
    gpuForm.dataset.submitLabel = t("경고 확인 및 적용");
    gpuForm.dataset.review = t(
      "이 연구실의 모든 사용자 접속과 실행 작업이 종료됩니다. 기존 저장공간과 개발환경은 유지됩니다.",
    );

    gpuForm.append(
      hiddenInput("csrf", csrf),
      hiddenInput("action", "gpu_reconfigure"),
      hiddenInput("lab", lab.id),
      hiddenInput("confirm", lab.id),
      hiddenInput("ack_downtime", "yes"),
      hiddenInput("ack_recreate", "yes"),
      hiddenInput("ack_shared", ""),
      hiddenInput("expected_fingerprint", cat?.fingerprint || ""),
      hiddenInput("next", nextUrl),
    );

    const selectedGpus = new Set(idxs);
    if (stagedGpu && stagedGpu.labId === lab.id) selectedGpus.add(stagedGpu.gpu);

    const gpuGrid = el("div", null, "gpu-toggle-grid");
    for (const g of data.gpus) {
      const pill = document.createElement("label");
      pill.className = "gpu-toggle-pill";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.name = "gpu_selection";
      cb.value = String(g.index);
      cb.checked = selectedGpus.has(g.index);

      const other = owners(g.index).filter((o) => o.id !== lab.id);
      const otherTitles = [...other.map((o) => o.title), ...external(g).map((s) => s.name)].join(", ");
      cb.disabled = external(g).length > 0 && !cb.checked;
      const isBusyOther = !idxs.includes(g.index) && (Number(g.util) > 0 || Number(g.used) > 32);
      if (otherTitles) cb.dataset.ownerTitle = otherTitles;
      cb.dataset.gpuBusy = isBusyOther ? "yes" : "no";

      const subText = otherTitles
        ? otherTitles
        : Number(g.util) > 0
          ? g.util + "%"
          : t("미배정");

      pill.append(cb, rawEl("span", "GPU " + g.index), rawEl("small", subText));
      gpuGrid.append(pill);
    }

    const gpuSubmit = el("button", "GPU 변경 적용", "btn-sm");
    gpuSubmit.type = "submit";
    if (!lab.writable) gpuSubmit.disabled = true;

    gpuForm.append(
      gpuGrid,
      gpuSubmit,
    );
    gpuCard.append(gpuForm);
    body.append(gpuCard);

    // 2. Lab Disk Expansion Card
    const stCard = el("div", null, "panel-section-card");
    const stHead = el("div", null, "panel-card-head");
    stHead.append(el("strong", "연구실 디스크"), makeSignalBadge(true, "무중단 · 즉시 적용"));
    stCard.append(stHead);

    const curGb = Math.round(Number(lab.allocated_gb || lab.storage_gb || 0));
    stCard.append(
      rawEl(
        "p",
        t("사용량") + ": " + capUsage(lab.used_gb) + " / " + curGb.toLocaleString() + " GB",
        "muted",
      ),
    );

    const stForm = document.createElement("form");
    stForm.method = "post";
    stForm.action = "/action";
    stForm.className = "panel-inline-form";
    stForm.dataset.labTitle = lab.title;
    stForm.dataset.current = curGb + " GB";
    stForm.dataset.impact = t("재시작 없음");
    stForm.dataset.reviewTone = "safe";
    stForm.dataset.review = t("저장공간을 확장합니다. 기존 파일과 실행 환경은 유지됩니다.");

    stForm.append(
      hiddenInput("csrf", csrf),
      hiddenInput("action", "grow"),
      hiddenInput("lab", lab.id),
      hiddenInput("confirm", lab.id),
      hiddenInput("next", nextUrl),
    );

    const sizeInput = document.createElement("input");
    sizeInput.type = "number";
    sizeInput.name = "size_gb";
    sizeInput.min = String(curGb + 1);
    sizeInput.max = String(storageMax);
    sizeInput.value = String(Math.min(storageMax, curGb + 500));
    sizeInput.required = true;

    const presets = el("div", null, "preset-3col");
    for (const delta of [500, 1000, 2000]) {
      const targetGb = curGb + delta;
      const b = rawEl("button", "+" + (delta >= 1000 ? delta / 1000 + " TB" : delta + " GB"), "preset-btn");
      b.type = "button";
      b.disabled = !lab.writable || lab.imported || targetGb > storageMax;
      b.addEventListener("click", () => {
        sizeInput.value = String(targetGb);
        presets.querySelectorAll(".preset-btn").forEach((x) => x.classList.toggle("active", x === b));
      });
      presets.append(b);
    }

    const stBtn = el("button", "저장공간 확장", "btn-sm");
    stBtn.type = "submit";
    stBtn.disabled = !lab.writable || lab.imported || curGb >= storageMax;

    stForm.append(
      presets,
      el("label", "확대 후 용량 (GB)"),
      sizeInput,
      stBtn,
    );
    stCard.append(stForm);
    body.append(stCard);

    // 3. CPU & RAM Limits Card
    const limCard = el("div", null, "panel-section-card soft");
    const limHead = el("div", null, "panel-card-head");
    limHead.append(el("strong", "CPU · 메모리 한도"));

    const scopeWrap = el("div", null, "seg-toggle");
    const btnAll = el("button", "전체 일괄", "active");
    btnAll.type = "button";
    const btnOne = el("button", "개별 계정", "");
    btnOne.type = "button";
    const isSharedLayout = cat?.account_layout === "shared";
    if (!isSharedLayout) {
      scopeWrap.append(btnAll, btnOne);
      limHead.append(scopeWrap);
    }
    limCard.append(limHead);

    const limForm = document.createElement("form");
    limForm.method = "post";
    limForm.action = "/hot-action";
    limForm.className = "panel-inline-form";
    limForm.dataset.labTitle = lab.title;
    limForm.dataset.impact = t("메모리 축소 시 재시작");
    if (affected) limForm.dataset.affectedAccounts = affected;
    limForm.dataset.review = t(
      "메모리 축소 또는 한도 해제 시 실행 작업과 접속이 종료됩니다. 저장 파일은 유지됩니다. 0은 제한 없음을 뜻합니다.",
    );

    const scopeHidden = hiddenInput("scope", isSharedLayout ? "one" : "all");
    const userWrap = document.createElement("div");
    userWrap.hidden = true;

    const catUsers = [];
    const seenU = new Set();
    for (const u of cat?.users || []) {
      if (seenU.has(u.container)) continue;
      seenU.add(u.container);
      catUsers.push(u);
    }

    const userSelect = document.createElement("select");
    userSelect.name = "user";
    if (catUsers.length) {
      for (const u of catUsers) {
        const opt = rawEl("option", isSharedLayout ? t("연구실 전체") : u.name);
        opt.value = u.name;
        opt.dataset.cpu = String(u.cpu || 0);
        opt.dataset.ram = String(Math.round(u.ram || 0));
        userSelect.append(opt);
      }
    } else if (lab.users[0]) {
      const opt = rawEl("option", lab.users[0].name);
      opt.value = lab.users[0].name;
      opt.dataset.cpu = "0";
      opt.dataset.ram = "0";
      userSelect.append(opt);
    }
    userWrap.append(el("label", "대상 계정"), userSelect);

    const allDesc = rawEl(
      "p",
      lab.title + " (" + catUsers.length + ") — " + t("연구실 전체 계정에 동일한 한도를 적용합니다."),
      "muted",
    );

    const limRow = el("div", null, "panel-form-2col");
    const cpuDiv = document.createElement("div");
    const cpuInp = document.createElement("input");
    cpuInp.type = "number";
    cpuInp.name = "cpu";
    cpuInp.min = "0";
    cpuInp.max = String(data.cpu_count || 256);
    cpuInp.step = "0.25";
    cpuInp.value = String(catUsers[0]?.cpu || 0);
    cpuInp.required = true;
    cpuDiv.append(el("label", "CPU (코어, 0=제한 없음)"), cpuInp);

    const ramDiv = document.createElement("div");
    const ramInp = document.createElement("input");
    ramInp.type = "number";
    ramInp.name = "ram";
    ramInp.min = "0";
    ramInp.max = String(data.memory_total_gib || 2048);
    ramInp.value = String(Math.round(catUsers[0]?.ram || 0));
    ramInp.required = true;
    ramDiv.append(el("label", "메모리 (GiB, 0=제한 없음)"), ramInp);
    limRow.append(cpuDiv, ramDiv);

    const limBtn = el("button", "한도 변경 적용", "btn-sm");
    limBtn.type = "submit";
    if (!lab.writable) limBtn.disabled = true;

    const syncLimitTransition = () => {
      const isAll = scopeHidden.value === "all";
      const targetOpts = isAll
        ? [...userSelect.options]
        : userSelect.selectedOptions[0]
          ? [userSelect.selectedOptions[0]]
          : [];
      const newCpu = Number(cpuInp.value);
      const newRam = Number(ramInp.value);
      let anyRelease = false;
      let anyShrink = false;
      for (const opt of targetOpts) {
        const oldCpu = Number(opt.dataset.cpu || 0);
        const oldRam = Number(opt.dataset.ram || 0);
        if ((oldCpu > 0 && newCpu === 0) || (oldRam > 0 && newRam === 0)) {
          anyRelease = true;
        } else if (newRam > 0 && (oldRam === 0 || newRam < oldRam)) {
          anyShrink = true;
        }
      }
      limForm.dataset.limitTransition = anyRelease ? "release" : anyShrink ? "shrink" : "live";
    };

    btnAll.addEventListener("click", () => {
      scopeHidden.value = "all";
      btnAll.classList.add("active");
      btnOne.classList.remove("active");
      userWrap.hidden = true;
      allDesc.hidden = false;
      syncLimitTransition();
    });
    btnOne.addEventListener("click", () => {
      scopeHidden.value = "one";
      btnOne.classList.add("active");
      btnAll.classList.remove("active");
      userWrap.hidden = isSharedLayout;
      allDesc.hidden = true;
      syncLimitTransition();
    });
    userSelect.addEventListener("change", () => {
      const opt = userSelect.selectedOptions[0];
      if (!opt) return;
      cpuInp.value = opt.dataset.cpu || "0";
      ramInp.value = opt.dataset.ram || "0";
      syncLimitTransition();
    });
    cpuInp.addEventListener("input", syncLimitTransition);
    ramInp.addEventListener("input", syncLimitTransition);
    syncLimitTransition();

    limForm.append(
      hiddenInput("csrf", csrf),
      hiddenInput("action", "resources"),
      hiddenInput("lab", lab.id),
      hiddenInput("confirm", lab.id),
      hiddenInput("ack_downtime", ""),
      hiddenInput("next", nextUrl),
      scopeHidden,
      isSharedLayout ? document.createTextNode("") : allDesc,
      userWrap,
      limRow,
      limBtn,
    );
    limCard.append(limForm);
    body.append(limCard);
  }

  function renderBackupsTab(body, lab, nextUrl) {
    // 1. Access Guide PDF Card
    const pdfCard = el("div", null, "panel-section-card");
    const pdfHead = el("div", null, "panel-card-head");
    pdfHead.append(el("strong", "이용 안내서 (PDF)"), makeSignalBadge(true, "무중단"));
    pdfCard.append(
      pdfHead,
      el("p", "연구실 설정을 기준으로 접속 안내서를 생성합니다.", "muted"),
    );

    const pdfGrid = el("div", null, "panel-form-2col");
    for (const [langCode, label] of [
      ["ko", "한국어 PDF"],
      ["en", "English PDF"],
    ]) {
      const f = document.createElement("form");
      f.method = "post";
      f.action = "/manual/pdf";
      f.append(
        hiddenInput("csrf", csrf),
        hiddenInput("lab", lab.id),
        hiddenInput("document_language", langCode),
      );
      const b = rawEl("button", label, langCode === "ko" ? "btn-sm" : "secondary btn-sm");
      b.type = "submit";
      f.append(b);
      pdfGrid.append(f);
    }
    const previewLink = document.createElement("a");
    previewLink.className = "split-nav-tile";
    previewLink.href = "/manual?lab=" + encodeURIComponent(lab.id);
    previewLink.textContent = t("안내서 미리보기 · 추가 안내 입력") + " ›";
    pdfCard.append(pdfGrid, previewLink);
    body.append(pdfCard);

    // 2. Live Backup Form Card
    const bkpCard = el("div", null, "panel-section-card soft");
    const bkpHead = el("div", null, "panel-card-head");
    bkpHead.append(el("strong", "연구실 파일 백업"), makeSignalBadge(true, "재시작 없음"));
    bkpCard.append(
      bkpHead,
      el("p", "컨테이너 파일시스템과 영구 저장공간을 함께 저장합니다. 재시작·일시정지는 수행하지 않습니다.", "muted"),
    );

    if (lab.users.length) {
      const bf = document.createElement("form");
      bf.method = "post";
      bf.action = "/hot-action";
      bf.className = "panel-inline-form";
      bf.dataset.labTitle = lab.title;
      bf.dataset.impact = t("무중단 라이브 백업");
      bf.dataset.submitLabel = t("백업 시작");
      bf.dataset.review = t("컨테이너 파일시스템과 영구 저장공간을 무중단으로 백업합니다.");

      const bSubmit = el("button", "백업 시작", "secondary btn-sm");
      bSubmit.type = "submit";
      if (!lab.writable) bSubmit.disabled = true;

      bf.append(
        hiddenInput("csrf", csrf),
        hiddenInput("action", "backup"),
        hiddenInput("lab", lab.id),
        hiddenInput("confirm", lab.id),
        hiddenInput("consistency", "live"),
        hiddenInput("user", lab.users[0].name),
        hiddenInput("next", nextUrl),
        bSubmit,
      );
      bkpCard.append(bf);
    }

    const recentJobs = (catalog.jobs || []).filter((j) => j.lab === lab.id).slice(0, 3);
    if (recentJobs.length) {
      for (const j of recentJobs) {
        bkpCard.append(rawEl("p", j.time + " · " + t(j.state) + " · " + t(j.message), "muted"));
      }
    }
    body.append(bkpCard);

    // 3. Links to Images & Maintenance
    const links = el("div", null, "split-links-row");
    const imgA = document.createElement("a");
    imgA.className = "split-nav-tile";
    imgA.href = "/containers/" + encodeURIComponent(lab.id) + "/images";
    imgA.textContent = t("환경 템플릿") + " ›";
    const mA = document.createElement("a");
    mA.className = "split-nav-tile";
    mA.href = "/containers/" + encodeURIComponent(lab.id);
    mA.textContent = t("컨테이너 관리") + " ›";
    links.append(imgA, mA);
    body.append(links);
  }

  function buildCreatePanel() {
    const head = el("div", null, "split-panel-head");
    const top = el("div", null, "split-head-top");
    const titleBox = el("div", null, "split-head-title");
    const titleMeta = document.createElement("div");
    titleMeta.append(
      rawEl("span", "NEW LABORATORY", "host-eyebrow"),
      el("h2", "새 환경 만들기"),
    );
    titleBox.append(titleMeta);

    const actions = el("div", null, "split-head-actions");
    const wizardLink = document.createElement("a");
    wizardLink.className = "split-full-link";
    wizardLink.href =
      createGpu !== null ? "/labs/add/new?gpu=" + encodeURIComponent(createGpu) : "/labs/add/new";
    wizardLink.textContent = t("전체 마법사") + " ›";
    const closeBtn = document.createElement("button");
    closeBtn.className = "split-close-btn";
    closeBtn.type = "button";
    closeBtn.setAttribute("aria-label", t("닫기"));
    closeBtn.append(svgCloseIcon());
    closeBtn.addEventListener("click", closePanel);
    actions.append(wizardLink, closeBtn);
    top.append(titleBox, actions);
    head.append(top);

    const body = el("div", null, "split-panel-body");
    const safeCard = el("div", "무중단 · 기존 연구실 컨테이너에는 영향을 주지 않습니다.", "safe-edit");
    body.append(safeCard);

    const form = document.createElement("form");
    form.method = "post";
    form.action = "/provision/prepare";
    form.className = "panel-inline-form panel-section-card";
    form.dataset.impact = t("새 연구실 생성 준비");
    form.dataset.reviewTone = "safe";
    form.dataset.submitLabel = t("생성 준비");
    form.dataset.review = t("표시된 구성으로 연구실 생성 계획을 준비합니다. 기존 연구실에는 영향을 주지 않습니다.");

    const genId =
      "lab-" +
      Array.from(crypto.getRandomValues(new Uint8Array(4)), (n) =>
        n.toString(16).padStart(2, "0"),
      ).join("");

    form.append(
      hiddenInput("csrf", csrf),
      hiddenInput("image_mode", "official"),
      hiddenInput("ack_shared", ""),
    );

    const titleInp = document.createElement("input");
    titleInp.name = "title";
    titleInp.required = true;
    titleInp.maxLength = 100;
    titleInp.placeholder = t("예: 로보틱스 연구실");

    const idInp = document.createElement("input");
    idInp.name = "id";
    idInp.required = true;
    idInp.pattern = "[a-z][a-z0-9-]{2,23}";
    idInp.value = genId;

    // GPU Selection
    const defaultIdx =
      createGpu !== null
        ? createGpu
        : [...data.gpus]
            .sort((a, b) => b.index - a.index)
            .find((g) => isFree(g) && !g.util && g.used <= 32)?.index;

    const gpuGrid = el("div", null, "gpu-toggle-grid");
    for (const g of data.gpus) {
      const pill = document.createElement("label");
      pill.className = "gpu-toggle-pill";
      const rb = document.createElement("input");
      rb.type = "radio";
      rb.name = "gpu_index";
      rb.value = String(g.index);
      rb.required = true;
      rb.disabled = external(g).length > 0;
      rb.checked = !rb.disabled && g.index === defaultIdx;
      const gOwners = owners(g.index);
      const ownerTitles = [...gOwners.map((o) => o.title), ...external(g).map((s) => s.name)].join(", ");
      if (ownerTitles) rb.dataset.ownerTitle = ownerTitles;
      rb.dataset.gpuBusy = Number(g.util) > 0 || Number(g.used) > 32 ? "yes" : "no";
      pill.append(
        rb,
        rawEl("span", "GPU " + g.index),
        rawEl("small", ownerTitles || t("미배정")),
      );
      gpuGrid.append(pill);
    }

    // Storage Selection
    const stInp = document.createElement("input");
    stInp.type = "number";
    stInp.name = "storage_gb";
    stInp.min = "1";
    stInp.max = String(storageMax);
    stInp.value = String(Math.min(1000, storageMax));
    stInp.required = true;

    const stPresets = el("div", null, "preset-3col");
    for (const [gb, lbl] of [
      [500, "500 GB"],
      [1000, "1 TB"],
      [5000, "5 TB"],
    ]) {
      const b = rawEl("button", lbl, "preset-btn" + (Number(stInp.value) === gb ? " active" : ""));
      b.type = "button";
      b.disabled = gb > storageMax;
      b.addEventListener("click", () => {
        stInp.value = String(gb);
        stPresets.querySelectorAll(".preset-btn").forEach((x) => x.classList.toggle("active", x === b));
      });
      stPresets.append(b);
    }

    // Official Image Picker
    const imgRow = el("div", null, "panel-form-2col");
    const pDiv = document.createElement("div");
    const provSel = document.createElement("select");
    provSel.name = "image_provider";
    provSel.append(
      Object.assign(document.createElement("option"), { value: "cuda", textContent: "NVIDIA CUDA" }),
      Object.assign(document.createElement("option"), { value: "pytorch", textContent: "NVIDIA PyTorch" }),
    );
    pDiv.append(el("label", "공급자"), provSel);

    const tDiv = document.createElement("div");
    const tagSel = document.createElement("select");
    tagSel.name = "image_tag";
    tagSel.required = true;
    tDiv.append(el("label", "이미지 버전"), tagSel);
    imgRow.append(pDiv, tDiv);

    const imgStatus = el("p", "공식 목록 조회 중", "muted");
    let tagSeq = 0;
    const loadCreateTags = async () => {
      const seq = ++tagSeq;
      tagSel.replaceChildren();
      tagSel.disabled = true;
      imgStatus.textContent = t("공식 목록 조회 중");
      try {
        const res = await fetch("/api/images/" + provSel.value);
        if (!res.ok) throw Error();
        const payload = await res.json();
        if (seq !== tagSeq) return;
        const tags = (payload.tags || []).filter(
          (x) => provSel.value !== "cuda" || x.tag.toLowerCase().includes("ubuntu"),
        );
        for (const item of tags) {
          const o = document.createElement("option");
          o.value = item.tag;
          o.textContent = item.tag;
          tagSel.append(o);
        }
        tagSel.disabled = !tags.length;
        imgStatus.textContent =
          t(payload.error || (payload.stale ? "캐시된 목록" : "공식 목록")) + " · " + tags.length;
      } catch (_) {
        if (seq !== tagSeq) return;
        imgStatus.textContent = t("공식 목록 조회 실패");
      }
    };
    provSel.addEventListener("change", loadCreateTags);
    loadCreateTags();

    // First Account
    const accRow = el("div", null, "panel-form-2col");
    const uDiv = document.createElement("div");
    const uInp = document.createElement("input");
    uInp.name = "new_user";
    uInp.required = true;
    uInp.pattern = "[a-z][a-z0-9_]{1,30}";
    uInp.placeholder = "researcher1";
    uDiv.append(el("label", "첫 계정 ID"), uInp);

    const pwDiv = document.createElement("div");
    const pwInp = document.createElement("input");
    pwInp.type = "password";
    pwInp.name = "password";
    pwInp.minLength = 8;
    pwInp.maxLength = 128;
    pwInp.required = true;
    pwInp.autocomplete = "new-password";
    pwDiv.append(el("label", "비밀번호"), pwInp);
    accRow.append(uDiv, pwDiv);

    const submitBtn = el("button", "생성 설정 검토", "");
    submitBtn.type = "submit";

    form.append(
      el("label", "연구실 이름"),
      titleInp,
      el("label", "연구실 ID"),
      idInp,
      el("label", "배정 GPU"),
      gpuGrid,
      el("label", "공유 저장공간 (GB)"),
      stPresets,
      stInp,
      imgRow,
      imgStatus,
      accRow,
      submitBtn,
    );
    body.append(form);
    return [head, body];
  }

  /* ===================== SYNC & EVENTS ===================== */
  async function sync() {
    if (document.hidden || busy) return;
    busy = true;
    try {
      const [statusRes, catRes] = await Promise.all([
        fetch("/api/status", { cache: "no-store", signal: AbortSignal.timeout(12000) }),
        fetch("/api/catalog", { cache: "no-store", signal: AbortSignal.timeout(12000) }),
      ]);
      if (!statusRes.ok) {
        throw Error(statusRes.status === 401 ? "세션 만료 · 다시 로그인" : "연결 지연 · 자동 재시도");
      }
      data = await statusRes.json();
      if (catRes.ok) catalog = await catRes.json();
      renderStage();
      retry = 5000;
      document.getElementById("twin-sync").textContent = t("실시간 동기화");
    } catch (e) {
      retry = Math.min(retry * 2, 30000);
      document.getElementById("twin-sync").textContent = t(
        e.message && e.message.startsWith("세션") ? e.message : "연결 지연 · 자동 재시도",
      );
    } finally {
      busy = false;
      clearTimeout(timer);
      if (!document.hidden) timer = setTimeout(sync, retry);
    }
  }

  document.getElementById("twin-open-create")?.addEventListener("click", (e) => {
    e.preventDefault();
    openCreate(null);
  });
  document.getElementById("twin-reset")?.addEventListener("click", closePanel);
  document.getElementById("twin-pending-clear")?.addEventListener("click", () => {
    assigningGpu = null;
    stagedGpu = null;
    renderStage();
    if (mode === "lab" && activeTab === "resources") renderPanel();
  });
  document.getElementById("twin-pending-apply")?.addEventListener("click", () => {
    if (stagedGpu) openLab(stagedGpu.labId, "resources", true);
  });

  document.querySelectorAll("[data-quick-task]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const task = btn.dataset.quickTask;
      const targetLab =
        (activeLabId && data.labs.find((l) => l.id === activeLabId)) ||
        data.labs.find((l) => l.writable) ||
        data.labs[0];
      if (task === "assign-gpu") {
        const free = data.gpus.find(isFree);
        if (!free) {
          window.orviaToast?.("현재 미배정 여유 GPU가 없습니다.");
          return;
        }
        assigningGpu = free.index;
        renderStage();
        document.getElementById("twin-pending-bar")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
      } else if (task === "add-account" && targetLab) {
        autoOpenAddAccount = true;
        openLab(targetLab.id, "accounts");
        document.querySelector("#twin-panel input[name='new_user']")?.focus();
      } else if (task === "grow-disk" && targetLab) {
        openLab(targetLab.id, "resources");
        const stInput = document.querySelector("#twin-panel input[name='size_gb']");
        stInput?.scrollIntoView({ behavior: "smooth", block: "center" });
      }
    });
  });

  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || document.querySelector("dialog[open]")) return;
    if (assigningGpu !== null) {
      assigningGpu = null;
      renderStage();
    } else if (mode !== null) {
      closePanel();
    }
  });

  document.querySelectorAll("[data-home-view]").forEach((btn) => {
    btn.addEventListener("click", () => {
      homeView = btn.dataset.homeView === "list" ? "list" : "map";
      try {
        localStorage.setItem(VIEW_KEY, homeView);
      } catch (e) {
        /* ignore */
      }
      applyHomeView();
      requestAnimationFrame(drawTopoLinks);
    });
  });
  const topoStage = document.getElementById("topo-stage");
  if (topoStage) new ResizeObserver(() => requestAnimationFrame(drawTopoLinks)).observe(topoStage);

  new ResizeObserver(() => requestAnimationFrame(drawWires)).observe(
    document.getElementById("twin-map"),
  );
  window.addEventListener("orvia:themechange", () => {
    renderChassis();
    renderTopology();
    requestAnimationFrame(drawWires);
    requestAnimationFrame(drawTopoLinks);
  });
  document.addEventListener("visibilitychange", () => {
    clearTimeout(timer);
    if (!document.hidden) sync();
  });

  initFromUrl();
  renderStage();
  renderPanel();
  (window.orviaTrReady || Promise.resolve()).finally(() => {
    renderStage();
    renderPanel();
    syncUrlState();
    timer = setTimeout(sync, 5000);
  });
})();
