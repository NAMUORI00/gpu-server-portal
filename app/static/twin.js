/* 현황: one sentence about the whole server and how busy it is, a map (or two lists) of which GPU belongs
   to which lab, and a side panel for the everyday jobs of one lab. live.js draws the moving lines. */
(() => {
  const root = document.getElementById("twin");
  if (!root) return;
  const U = window.OrviaUnits,
    P = window.OrviaParts,
    Live = window.OrviaLive,
    $ = (id) => document.getElementById(id);

  let data = JSON.parse(root.dataset.state),
    catalog = JSON.parse(root.dataset.catalog || '{"labs":[],"jobs":[],"storage_limit":100}');
  const csrf = root.dataset.csrf || "",
    accessHost = root.dataset.accessHost || location.hostname,
    storageMax = Number(root.dataset.storageMax || catalog.storage_limit || 1000);

  let mode = null, // null | "lab" | "create"
    activeLabId = null,
    activeTab = "summary", // summary | accounts | resources | backups
    createGpu = null,
    hoveredLabId = null,
    assigningGpu = null, // a free GPU waiting for a lab to be chosen
    stagedGpu = null, // { gpu, labId }: chosen, not applied yet
    late = false,
    busy = false,
    timer = null,
    retry = 5000;

  /* ---------- small helpers ---------- */
  const t = (text) => (typeof tr === "function" ? tr(String(text)) : String(text));
  const fill = (text, values) => Object.entries(values).reduce((s, [key, value]) => s.replace("{" + key + "}", value), t(text));
  const raw = (tag, text, cls) => {
    const n = document.createElement(tag);
    if (text !== undefined && text !== null) n.textContent = String(text);
    if (cls) n.className = cls;
    return n;
  };
  const el = (tag, text, cls) => raw(tag, text === undefined || text === null ? null : t(text), cls);
  const box = (tag, cls, ...content) => {
    const n = raw(tag, null, cls);
    n.append(...content);
    return n;
  };
  const button = (text, use, cls) => {
    const b = raw("button", text, cls);
    b.type = "button";
    b.addEventListener("click", use);
    return b;
  };
  const link = (text, href, cls) => {
    const a = el("a", text, cls);
    a.href = href;
    return a;
  };
  const svgNode = (tag, attrs) => {
    const n = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v));
    return n;
  };
  const facts = (rows) =>
    box("dl", "facts", ...rows.map(([label, ...value]) => box("div", "", el("dt", label), box("dd", "", ...value))));
  const setText = (node, text) => {
    if (node.textContent !== text) node.textContent = text;
  };
  const pctOf = (used, total) => (Number(total) > 0 && Number.isFinite(Number(used ?? NaN)) ? (100 * Number(used)) / Number(total) : null);

  /* ---------- what the server says ---------- */
  const indices = (lab) => (lab.gpu_indices?.length ? lab.gpu_indices : [lab.gpu]).map(Number).filter(Number.isFinite);
  const gpuText = (list) => (list.length ? "GPU " + list.join(", ") : t("배정된 GPU 없음"));
  const owners = (index) => data.labs.filter((l) => indices(l).includes(Number(index)));
  const outside = (gpu) => gpu.external_containers || [];
  const hasWork = (gpu) => Boolean(gpu.unresolved_work) || Number(gpu.util || 0) > 0 || Number(gpu.used || 0) > 32;
  const isFree = (gpu) => !owners(gpu.index).length && !outside(gpu).length && !hasWork(gpu);
  const gpus = () => [...data.gpus].sort((a, b) => a.index - b.index);
  const catalogLab = (id) => (catalog.labs || []).find((l) => l.id === id) || null;
  const labAt = (id) => data.labs.find((l) => l.id === id);
  const labPath = (lab, section) => "/labs/" + encodeURIComponent(lab.id) + (section ? "/" + section : "");
  const offAccounts = (lab) => lab.users.filter((u) => u.status !== "running");
  const labColor = (id) => "var(--lab-" + (Math.max(0, data.labs.findIndex((l) => l.id === id)) % 6) + ")";
  const memoryOf = (gpu) => U.memoryPair(gpu.used / 1024, gpu.total / 1024);
  const gpuFigures = (gpu) =>
    t("사용률") + " " + U.percent(gpu.util) + ", " + t("GPU 메모리") + " " + memoryOf(gpu) + (gpu.temp == null ? "" : ", " + gpu.temp + " °C");

  // While a GPU is staged for a lab the page already draws it there, but it stays free until the change is applied.
  const isStaged = (gpu) => stagedGpu?.gpu === gpu.index && Boolean(labAt(stagedGpu.labId));
  const ownerOf = (gpu) => (isStaged(gpu) && labAt(stagedGpu.labId)) || owners(gpu.index)[0] || null;
  function gpuInfo(gpu) {
    const owner = ownerOf(gpu),
      services = outside(gpu),
      working = hasWork(gpu) || services.some((s) => s.active),
      unknown = working && !owner && !services.length;
    const [kind, state] = unknown
      ? ["is-warn", "확인 필요"]
      : working
        ? ["is-ok", "사용 중"]
        : (owner && !isStaged(gpu)) || services.length
          ? ["is-idle", "쉬는 중"]
          : ["is-free", "비어 있음"];
    return { owner, services, unknown, free: !owner && kind === "is-free", kind, state };
  }
  // A lab whose container is off matters more than whether its GPUs are busy.
  function labState(lab) {
    const off = offAccounts(lab).length;
    if (!lab.users.length) return ["is-idle", "계정 없음"];
    if (off) return ["is-warn", off === lab.users.length ? "꺼져 있음" : "일부 꺼져 있음"];
    return data.gpus.some((g) => indices(lab).includes(g.index) && hasWork(g)) ? ["is-ok", "GPU 사용 중"] : ["is-idle", "GPU 쉬는 중"];
  }

  /* ---------- address ---------- */
  function syncUrlState() {
    const url = new URL(location.href);
    ["lab", "tab", "create", "gpu"].forEach((key) => url.searchParams.delete(key));
    if (mode === "lab" && activeLabId) {
      url.searchParams.set("lab", activeLabId);
      if (activeTab !== "summary") url.searchParams.set("tab", activeTab);
    } else if (mode === "create") {
      url.searchParams.set("create", "1");
      if (createGpu !== null) url.searchParams.set("gpu", String(createGpu));
    }
    history.replaceState(null, "", url.pathname + url.search);
    window.orviaSyncLangLinks?.();
  }
  function initFromUrl() {
    const q = new URLSearchParams(location.search),
      gpu = q.get("gpu"),
      tab = q.get("tab");
    if (q.get("create") === "1") {
      mode = "create";
      createGpu = gpu !== null && /^\d+$/.test(gpu) ? Number(gpu) : null;
    } else if (labAt(q.get("lab"))) {
      mode = "lab";
      activeLabId = q.get("lab");
      activeTab = ["summary", "accounts", "resources", "backups"].includes(tab) ? tab : "summary";
    }
  }

  /* ---------- opening and closing the side panel ---------- */
  let backToOpener = null;
  const focusBox = (key) => root.querySelector('[data-key="' + CSS.escape((homeView === "list" ? "list-" : "") + key) + '"]')?.focus();
  function show() {
    const panel = $("twin-panel");
    if (mode !== null && !panel.contains(document.activeElement)) backToOpener = P.place(root);
    syncUrlState();
    renderStage();
    renderPanel();
    if (panel.hidden) return;
    panel.focus({ preventScroll: true });
    const top = panel.getBoundingClientRect().top;
    if (top < 0 || top > innerHeight - 200) panel.scrollIntoView({ block: "start" });
  }
  function openLab(id, tab = "summary", keepStaged = false) {
    if (!labAt(id)) return;
    mode = "lab";
    activeLabId = id;
    activeTab = tab;
    assigningGpu = null;
    if (!keepStaged && stagedGpu?.labId !== id) stagedGpu = null;
    show();
  }
  function openCreate(gpu) {
    mode = "create";
    activeLabId = assigningGpu = stagedGpu = null;
    createGpu = gpu;
    show();
  }
  function closePanel() {
    const box = mode === "create" ? "gpu-" + createGpu : "lab-" + activeLabId;
    mode = activeLabId = hoveredLabId = assigningGpu = stagedGpu = null;
    show();
    if (!backToOpener?.(true)) focusBox(box);
    backToOpener = null;
  }
  function toggleAssign(gpu) {
    assigningGpu = assigningGpu === gpu.index ? null : gpu.index;
    renderStage();
  }
  function stageGpu(gpu, lab) {
    if (!lab.writable) {
      window.orviaToast?.("이 연구실은 보기만 할 수 있습니다.");
      return;
    }
    stagedGpu = { gpu: Number(gpu), labId: lab.id };
    openLab(lab.id, "resources", true);
  }
  function useGpu(gpu, info) {
    if (info.owner) openLab(info.owner.id, "resources");
    else if (info.services.length) location.assign("/containers/docker/" + encodeURIComponent(info.services[0].id));
    else if (info.unknown) location.assign("/records#gpu-attribution");
    else toggleAssign(gpu);
  }
  const useLab = (lab) => (assigningGpu !== null ? stageGpu(assigningGpu, lab) : openLab(lab.id));

  /* ---------- one sentence for the whole server, then what needs doing ---------- */
  function issues() {
    const list = [],
      unknown = gpus().filter((g) => g.unresolved_work || gpuInfo(g).unknown).map((g) => g.index);
    if (unknown.length) list.push([gpuText(unknown) + ": " + t("어느 연구실의 작업인지 알 수 없습니다."), "/records#gpu-attribution"]);
    for (const g of gpus()) if (g.temp >= 85) list.push(["GPU " + g.index + ": " + t("온도가 높습니다.") + " " + g.temp + " °C", "/records#server-state"]);
    for (const lab of data.labs) {
      const off = offAccounts(lab),
        pct = pctOf(lab.used_gb, lab.storage_gb);
      if (off.length)
        list.push([
          lab.title + ": " + (off.length === lab.users.length ? "" : off.map((u) => u.name).join(", ") + " ") + t("컨테이너가 꺼져 있어 접속할 수 없습니다."),
          "/containers/" + encodeURIComponent(lab.id),
        ]);
      if (Live.state.unmounted.includes(lab.id)) list.push([lab.title + ": " + t("디스크 연결이 끊겼습니다."), labPath(lab, "storage")]);
      else if (pct >= 85)
        list.push([lab.title + ": " + t("디스크가 거의 찼습니다.") + " " + U.diskPair(lab.used_gb, lab.storage_gb) + " (" + U.percent(pct) + ")", labPath(lab, "storage")]);
    }
    const memory = pctOf(data.memory_used_gib, data.memory_total_gib);
    if (memory >= 85) list.push([t("서버 메모리가 거의 찼습니다.") + " " + U.memoryPair(data.memory_used_gib, data.memory_total_gib), "/records?hours=2&metric=memory"]);
    const cpu = Live.steady("cpu");
    if (cpu >= 85) list.push([t("CPU가 매우 바쁩니다. 작업이 느려질 수 있습니다.") + " " + U.percent(cpu), "/records?hours=2&metric=cpu"]);
    return list;
  }
  function renderSummary() {
    const found = issues(),
      free = gpus().filter(isFree).map((g) => g.index);
    // Old values do not say that all is well now.
    if (late && Live.silence() > 30) {
      setText($("status-headline"), t("지금 상태를 알 수 없습니다"));
      setText($("status-subline"), fill("아래는 {time}에 잰 값입니다.", { time: data.updated }));
    } else {
      setText($("status-headline"), found.length ? fill("확인할 일이 {n}개 있습니다", { n: found.length }) : t("지금은 모두 정상입니다"));
      setText($("status-subline"), free.length ? fill("비어 있는 GPU는 {n}장입니다.", { n: free.length }) + " (" + gpuText(free) + ")" : t("비어 있는 GPU가 없습니다."));
    }
    const back = P.place($("status-items"));
    $("status-items").hidden = !found.length;
    $("status-items").replaceChildren(
      ...found.map(([text, href]) => {
        const a = raw("a", text);
        a.href = href;
        return box("li", "", a);
      }),
    );
    back();
    setText($("twin-sync"), (late ? t("새 값을 받지 못했습니다. 다시 시도하고 있습니다. 마지막 값") : t("5초마다 새로 잽니다. 마지막 값")) + " " + data.updated);
    $("twin-sync").classList.toggle("is-bad", late);
    if (!late) window.orviaSeen?.(data.updated);
  }

  /* ---------- the whole server: how busy it is now, and how it got there ---------- */
  const SPANS = {
    10: ["지난 10분", "10분 전", "지난 10분 사용률"],
    60: ["지난 1시간", "1시간 전", "지난 1시간 사용률"],
    360: ["지난 6시간", "6시간 전", "지난 6시간 사용률"],
  };
  const memoryPct = (gb) => pctOf(gb, data.memory_total_gib);
  function renderServer() {
    const used = data.labs.reduce((n, l) => n + Number(l.used_gb || 0), 0),
      size = data.labs.reduce((n, l) => n + Number(l.storage_gb || 0), 0),
      cpu = Live.value("cpu"),
      memory = memoryPct(data.memory_used_gib),
      disk = pctOf(used, size),
      busy = gpus().filter(hasWork).length,
      cell = (key, word, pct, amount) => {
        const at = $("live-server").querySelector('[data-live="' + key + '"]');
        at.querySelector("[data-word]").replaceChildren(word);
        setText(at.querySelector("[data-figure]"), U.percent(pct));
        setText(at.querySelector("[data-amount]"), amount);
        return at.querySelector("[data-line]");
      };
    cell("gpu", raw("span", busy ? fill("{n}장 사용 중", { n: busy }) : t("모두 쉬는 중"), "note"), Live.value("gpu"), fill("{n}장 평균", { n: data.gpus.length }));
    cell("cpu", P.room(cpu ?? NaN), cpu, U.coresPair(cpu == null ? null : (cpu * data.cpu_count) / 100, data.cpu_count));
    cell("memory", P.room(memory ?? NaN), memory, U.memoryPair(data.memory_used_gib, data.memory_total_gib));
    // Disks fill over weeks, so they get a bar and the lab that will run out first.
    const fullest = data.labs.map((l) => [l.title, pctOf(l.used_gb, l.storage_gb)]).sort((a, b) => b[1] - a[1])[0];
    cell("disk", P.room(disk ?? NaN), disk, U.diskPair(used, size)).replaceChildren(
      P.bar(disk ?? 0, "연구실 디스크"),
      ...(fullest ? [el("p", "가장 많이 찬 연구실", "note"), raw("p", fullest[0] + " " + U.percent(fullest[1]))] : []),
    );
    for (const [key, top] of [["gpu", 100], ["cpu", 100], ["memory", data.memory_total_gib]]) Live.line("server-" + key, key, { top });
    $("live-failed").hidden = !Live.state.failed;
    const [, from, use] = SPANS[Live.minutes];
    document.querySelectorAll("[data-live-from]").forEach((n) => setText(n, t(from)));
    setText($("twin-gpus-use"), t(use));
    document.querySelectorAll("[data-live-span]").forEach((b) => b.setAttribute("aria-pressed", String(Number(b.dataset.liveSpan) === Live.minutes)));
  }
  // The three lines of the server stay in the page. Pointing at one tells all three at that moment.
  function hangServerLines() {
    for (const [key, label] of [["gpu", "GPU"], ["cpu", "CPU"], ["memory", "메모리"]]) {
      const node = Live.line("server-" + key, key, { label: t(label) + ", " + t("시간에 따른 사용률") });
      $("live-server").querySelector('[data-live="' + key + '"] .chart-y').after(node);
      Live.follow(node, "server-" + key, (at) =>
        ["GPU " + U.percent(at("gpu")), "CPU " + U.percent(at("cpu")), t("메모리") + " " + U.percent(memoryPct(at("memory")))].join("\n"),
      );
    }
  }
  // What one GPU did at the moment the pointer is on.
  const gpuThen = (gpu) => (at) => "GPU " + gpu.index + " " + U.percent(at("gpu-" + gpu.index)) + "\n" + t("GPU 메모리") + " " + U.memoryPair(at("held-" + gpu.index), gpu.total / 1024);

  /* ---------- the map: server, its GPUs, and the labs they are wired to ---------- */
  function renderTopology() {
    const slots = gpus().map((gpu) => {
      const info = gpuInfo(gpu),
        waiting = assigningGpu === gpu.index,
        who = info.owner
          ? info.owner.title + (isStaged(gpu) ? " (" + t("적용 전") + ")" : "")
          : info.services.length
            ? info.services.map((s) => s.name).join(", ")
            : t(info.unknown ? "어느 연구실의 작업인지 알 수 없음" : waiting ? "배정할 연구실을 누르세요" : "눌러서 연구실에 배정"),
        slot = button(null, () => useGpu(gpu, info), "topo-gpu");
      slot.dataset.topoGpu = slot.dataset.key = "gpu-" + gpu.index;
      slot.append(
        raw("strong", "GPU " + gpu.index),
        raw("span", who, "topo-gpu-who" + (info.free || info.unknown ? " note" : "")),
        box("span", "topo-gpu-line", Live.line("map-gpu-" + gpu.index, "gpu-" + gpu.index, { color: info.owner ? labColor(info.owner.id) : "var(--muted)" })),
        raw("span", U.percent(gpu.util), "topo-gpu-now"),
        P.state(info.kind, info.state),
      );
      slot.setAttribute("aria-label", "GPU " + gpu.index + ", " + who + ", " + t(info.state) + ", " + gpuFigures(gpu));
      Live.follow(slot, "map-gpu-" + gpu.index, gpuThen(gpu));
      if (info.free) slot.setAttribute("aria-pressed", String(waiting));
      hoverable(slot, info.owner?.id);
      return slot;
    });
    const [, from, use] = SPANS[Live.minutes];
    $("topo-server").replaceChildren(
      box("div", "topo-gpus",
        box("div", "topo-gpus-head", el("h3", "GPU 서버"), el("span", use, "note")),
        ...slots,
        box("div", "topo-gpus-foot note", el("span", from), el("span", "지금"))),
    );

    // Labs and outside containers, ordered by their first GPU so the wires do not cross.
    const services = new Map();
    for (const gpu of data.gpus)
      for (const s of outside(gpu)) {
        const entry = services.get(s.id) || { service: s, list: [], active: false };
        entry.list.push(gpu.index);
        entry.active ||= Boolean(s.active);
        services.set(s.id, entry);
      }
    const nodes = [...data.labs.map((lab) => ({ lab, list: indices(lab) })), ...services.values()]
      .sort((a, b) => Math.min(...a.list, 999) - Math.min(...b.list, 999))
      .map(({ lab, service, list, active }) => {
        if (service) {
          const node = raw("a", null, "topo-node");
          node.href = "/containers/docker/" + encodeURIComponent(service.id);
          node.dataset.topoService = node.dataset.key = "service-" + service.id;
          node.append(raw("strong", service.name), raw("span", t("연구실에 속하지 않음") + ", " + gpuText(list), "note"), P.state(active ? "is-ok" : "is-idle", active ? "GPU 사용 중" : "GPU 쉬는 중"));
          return node;
        }
        const node = button(null, () => useLab(lab), "topo-node");
        node.dataset.topoLab = node.dataset.key = "lab-" + lab.id;
        node.classList.toggle("can-assign", assigningGpu !== null && lab.writable);
        node.setAttribute("aria-pressed", String(mode === "lab" && activeLabId === lab.id));
        const swatch = raw("i", null, "topo-swatch");
        swatch.style.background = labColor(lab.id);
        node.append(
          box("strong", "", swatch, lab.title),
          raw("span", gpuText(list) + ", " + t("계정") + " " + lab.users.length + ", " + t("디스크") + " " + U.percent(pctOf(lab.used_gb, lab.storage_gb)), "note"),
          assigningGpu !== null && lab.writable ? raw("span", fill("눌러서 GPU {gpu} 배정", { gpu: assigningGpu }), "topo-assign") : P.state(...labState(lab)),
        );
        hoverable(node, lab.id);
        return node;
      });
    if (assigningGpu !== null) {
      const add = button(fill("새 연구실을 만들어 GPU {gpu} 배정", { gpu: assigningGpu }), () => openCreate(assigningGpu), "topo-node can-assign");
      add.dataset.key = "lab-new";
      nodes.push(add);
    }
    $("topo-labs").replaceChildren(el("h3", "연구실"), ...nodes);
  }
  function hoverable(node, labId) {
    if (!labId) return;
    const focus = (id) => () => {
      hoveredLabId = id;
      highlight();
    };
    node.addEventListener("pointerenter", focus(labId));
    node.addEventListener("pointerleave", focus(null));
  }
  // Pointing at a lab or opening it marks its box and its GPUs. Only the other lines fade, never words.
  function highlight() {
    const lab = hoveredLabId || (mode === "lab" ? activeLabId : null);
    root.querySelectorAll("[data-topo-lab]").forEach((n) => n.classList.toggle("is-lit", n.dataset.topoLab === "lab-" + lab));
    root.querySelectorAll("[data-topo-gpu]").forEach((n) =>
      n.classList.toggle("is-lit", Boolean(lab) && ownerOf({ index: Number(n.dataset.topoGpu.slice(4)) })?.id === lab),
    );
    drawLinks(lab);
  }
  // Wires follow the real position of the boxes, whatever layout the CSS picks.
  function drawLinks(focus = hoveredLabId || (mode === "lab" ? activeLabId : null)) {
    const stage = $("topo-stage"),
      svg = $("topo-links"),
      area = stage.getBoundingClientRect(),
      parts = [];
    if (stage.hidden || area.width < 10 || getComputedStyle(svg).display === "none") return;
    svg.setAttribute("viewBox", "0 0 " + area.width + " " + area.height);
    const wire = (index, target, cls, color) => {
      const slot = stage.querySelector('[data-topo-gpu="gpu-' + index + '"]');
      if (!slot || !target) return;
      const a = slot.getBoundingClientRect(),
        b = target.getBoundingClientRect(),
        x1 = a.right - area.left,
        y1 = a.top + a.height / 2 - area.top,
        x2 = b.left - area.left,
        y2 = b.top + b.height / 2 - area.top,
        bend = Math.max(24, (x2 - x1) / 2),
        path = svgNode("path", { d: "M" + x1 + " " + y1 + "C" + (x1 + bend) + " " + y1 + " " + (x2 - bend) + " " + y2 + " " + x2 + " " + y2, class: "topo-link " + cls });
      if (color) path.style.stroke = color;
      parts.push(path);
      for (const [cx, cy] of [[x1, y1], [x2, y2]]) {
        const end = svgNode("circle", { cx, cy, r: 3.5, class: "topo-end " + cls });
        if (color) end.style.fill = color;
        parts.push(end);
      }
    };
    for (const lab of data.labs) {
      const target = stage.querySelector('[data-topo-lab="' + CSS.escape("lab-" + lab.id) + '"]'),
        dim = focus && focus !== lab.id ? " is-dimmed" : "";
      for (const index of indices(lab)) wire(index, target, dim, labColor(lab.id));
      if (stagedGpu?.labId === lab.id && !indices(lab).includes(stagedGpu.gpu)) wire(stagedGpu.gpu, target, "is-draft" + dim, labColor(lab.id));
    }
    for (const gpu of data.gpus)
      for (const s of outside(gpu))
        wire(gpu.index, stage.querySelector('[data-topo-service="' + CSS.escape("service-" + s.id) + '"]'), "is-outside" + (focus ? " is-dimmed" : ""), "");
    svg.replaceChildren(...parts);
  }

  /* ---------- the same as two lists ---------- */
  function cell(row, label, ...content) {
    const td = raw("td", null, label ? "" : "cell-title");
    if (label) td.append(el("span", label, "cell-label"));
    td.append(...content);
    row.append(td);
    return td;
  }
  const withBar = (text, pct, label, full) => box("span", "with-bar", raw("span", text), P.bar(pct ?? 0, label, full));
  const keyed = (node, key) => {
    node.dataset.key = "list-" + key;
    return node;
  };
  function renderLists() {
    $("twin-gpus").replaceChildren(
      ...gpus().map((gpu) => {
        const row = raw("tr"),
          info = gpuInfo(gpu),
          who = info.owner
            ? [button(info.owner.title, () => openLab(info.owner.id, "resources"), "link-button")]
            : info.services.length
              ? info.services.map((s) => {
                  const a = raw("a", s.name, "link-button");
                  a.href = "/containers/docker/" + encodeURIComponent(s.id);
                  return a;
                })
              : info.unknown
                ? [link("어느 연구실의 작업인지 알 수 없음", "/records#gpu-attribution", "link-button")]
                : [button(t(assigningGpu === gpu.index ? "배정할 연구실을 고르세요" : "연구실에 배정"), () => toggleAssign(gpu), "btn-sm")];
        cell(row, "", raw("span", "GPU " + gpu.index));
        cell(row, "쓰는 곳", keyed(who[0], "gpu-" + gpu.index), ...who.slice(1));
        cell(row, "상태", P.state(info.kind, info.state));
        cell(row, "사용률", box("span", "with-line", Live.line("list-gpu-" + gpu.index, "gpu-" + gpu.index), raw("span", U.percent(gpu.util))));
        cell(row, "GPU 메모리", withBar(memoryOf(gpu), pctOf(gpu.used, gpu.total), "GPU 메모리"));
        return Live.follow(row, "list-gpu-" + gpu.index, gpuThen(gpu));
      }),
    );
    const labs = data.labs.map((lab) => {
      const row = raw("tr", null, mode === "lab" && activeLabId === lab.id ? "is-selected" : ""),
        assign = assigningGpu !== null && lab.writable;
      cell(row, "", keyed(button(lab.title, () => useLab(lab), "link-button"), "lab-" + lab.id));
      cell(row, "상태", P.state(...labState(lab)));
      cell(row, "GPU", raw("span", gpuText(indices(lab))));
      cell(row, "디스크", withBar(U.diskPair(lab.used_gb, lab.storage_gb), pctOf(lab.used_gb, lab.storage_gb), "디스크"));
      cell(row, "계정", raw("span", lab.users.length));
      cell(row, "", assign
        ? button(fill("GPU {gpu} 배정", { gpu: assigningGpu }), () => stageGpu(assigningGpu, lab), "btn-sm")
        : button(t("관리"), () => openLab(lab.id), "btn-sm")).className = "cell-actions";
      return row;
    });
    if (assigningGpu !== null) {
      const row = raw("tr");
      cell(row, "", button(fill("새 연구실을 만들어 GPU {gpu} 배정", { gpu: assigningGpu }), () => openCreate(assigningGpu), "btn-sm")).colSpan = 6;
      labs.push(row);
    }
    $("twin-laboratories").replaceChildren(...labs);
  }

  const VIEW_KEY = "orvia.homeView";
  let homeView = "map";
  try {
    if (localStorage.getItem(VIEW_KEY) === "list") homeView = "list";
  } catch (_) {
    /* storage may be blocked; keep the map */
  }
  function applyHomeView() {
    const list = homeView === "list";
    $("home-list-view").hidden = !list;
    $("topo-stage").hidden = $("topo-note").hidden = list;
    setText($("topo-title"), t(list ? "GPU와 연구실 목록" : "서버 연결도"));
    root.querySelectorAll("[data-home-view]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.homeView === homeView)));
  }

  function renderPending() {
    $("twin-pending-bar").hidden = assigningGpu === null && !stagedGpu;
    $("twin-pending-apply").hidden = !stagedGpu;
    setText(
      $("twin-pending-label"),
      stagedGpu
        ? fill("GPU {gpu}번을 {lab}에 배정하려고 합니다. 아직 적용되지 않았습니다.", { gpu: stagedGpu.gpu, lab: labAt(stagedGpu.labId)?.title || stagedGpu.labId })
        : assigningGpu !== null
          ? fill("GPU {gpu}번을 배정할 연구실을 누르세요.", { gpu: assigningGpu })
          : "",
    );
  }
  function renderStage() {
    const back = P.place(root),
      usage = $("twin-panel").querySelector(".live-rows"),
      lab = labAt(activeLabId);
    root.classList.toggle("is-split", mode !== null);
    Live.keep(() => {
      if (usage && lab) usage.replaceWith(usageBlock(lab));
      renderSummary();
      renderServer();
      renderPending();
      renderTopology();
      renderLists();
      applyHomeView();
      highlight();
      back();
    });
  }

  /* ---------- side panel ---------- */
  function renderPanel() {
    const panel = $("twin-panel"),
      lab = mode === "lab" ? labAt(activeLabId) : null;
    if (mode === "lab" && !lab) return closePanel();
    panel.hidden = mode === null;
    panel.replaceChildren(...(mode === null ? [] : lab ? labPanel(lab) : createPanel()));
    window.orviaBindReview?.(panel);
  }
  const closeButton = () => button(t("닫기"), closePanel, "btn-sm");
  const block = (title, ...content) => box("section", "block", el("h3", title), ...content);
  const note = (text) => el("p", text, "note");

  let lastId = 0;
  function field(label, input) {
    input.id = "twin-field-" + ++lastId;
    const name = el("label", label);
    name.htmlFor = input.id;
    return box("div", "", name, input);
  }
  function input(name, type, attrs = {}) {
    const n = document.createElement("input");
    n.name = name;
    n.type = type;
    return Object.assign(n, attrs);
  }
  function select(name, options) {
    const n = document.createElement("select");
    if (name) n.name = name;
    n.append(
      ...options.map(([value, text, set]) => {
        const o = raw("option", text);
        o.value = value;
        Object.assign(o.dataset, set || {});
        return o;
      }),
    );
    return n;
  }
  function submit(text, allowed, cls) {
    const b = el("button", text, cls);
    b.type = "submit";
    b.disabled = !allowed;
    return b;
  }
  // Same addresses, field names and confirmation texts as the forms on the lab's own pages.
  function form(address, about, hidden, ...content) {
    const f = document.createElement("form");
    f.method = "post";
    f.action = address;
    for (const [key, value] of Object.entries(about)) if (value) f.dataset[key] = value;
    f.append(...Object.entries({ csrf, ...hidden }).map(([name, value]) => input(name, "hidden", { value: String(value ?? "") })), ...content);
    return f;
  }
  // One line per GPU: number, who has it, how much is used.
  function pick(control, gpu, who, figures = true) {
    const line = box("label", "pick", control, raw("strong", "GPU " + gpu.index), box("span", "pick-who", ...who));
    if (figures) line.append(raw("span", gpuFigures(gpu), "note"));
    return line;
  }
  const othersOn = (gpu, lab) => [...owners(gpu.index).filter((o) => o !== lab).map((o) => o.title), ...outside(gpu).map((s) => s.name)].join(", ");

  function labPanel(lab) {
    const next = "/?lab=" + encodeURIComponent(lab.id) + "&tab=" + encodeURIComponent(activeTab),
      affected = lab.users.map((u) => u.name).join(", "),
      about = { labTitle: lab.title, affectedAccounts: affected },
      own = { lab: lab.id, confirm: lab.id, next };
    const head = box("div", "panel-head",
      box("div", "", raw("h2", lab.title), box("p", "meta-line", P.state(...labState(lab)), raw("span", gpuText(indices(lab))), ...(lab.writable ? [] : [el("span", "보기만 가능")]))),
      box("div", "form-actions", link("연구실 화면", labPath(lab), "button btn-sm"), closeButton()));
    const tabs = box("div", "tabs is-sub");
    tabs.setAttribute("role", "tablist");
    for (const [key, label] of [
      ["summary", t("요약")],
      ["accounts", t("계정") + " " + lab.users.length],
      ["resources", t("자원 조절")],
      ["backups", t("백업과 안내서")],
    ]) {
      const tab = button(label, () => {
        activeTab = key;
        syncUrlState();
        renderPanel();
        $("twin-panel").querySelector('[role="tab"][aria-selected="true"]')?.focus();
      }, activeTab === key ? "active" : "");
      tab.setAttribute("role", "tab");
      tab.setAttribute("aria-selected", String(activeTab === key));
      tabs.append(tab);
    }
    return [head, tabs, ...{ summary: summaryTab, accounts: accountsTab, resources: resourcesTab, backups: backupsTab }[activeTab](lab, catalogLab(lab.id), about, own)];
  }

  // The same span and pointer as the lines of the whole server. The lines of the lab's CPU and memory reach
  // up to their own highest value, which is written beside them: against the whole server they would lie flat.
  function usageBlock(lab) {
    const [span, from] = SPANS[Live.minutes],
      row = (label, name, top, tell, ...now) => {
        const key = "lab-" + name;
        return Live.follow(box("div", "live-row", raw("span", label), Live.line(key, name, { top, label: label + ", " + t("시간에 따른 사용량") }), box("span", "", ...now)), key, tell);
      };
    return box("section", "block live-rows",
      box("div", "panel-head", el("h3", span), link("지난 사용량 보기", "/records?lab=" + encodeURIComponent(lab.id))),
      ...gpus().filter((g) => indices(lab).includes(g.index)).map((g) => row("GPU " + g.index, "gpu-" + g.index, 100, gpuThen(g), U.percent(g.util))),
      ...[["CPU", "cpu-" + lab.id, U.cores], ["메모리", "memory-" + lab.id, U.memory]].map(([label, name, write]) => {
        const peak = Live.peak(name);
        return row(t(label), name, peak || 1, (at) => t(label) + " " + write(at(name)), write(Live.value(name)), ...(peak ? [raw("small", t("최고") + " " + write(peak), "note")] : []));
      }),
      box("div", "live-row note", el("span", from), el("span", "지금")),
    );
  }

  function summaryTab(lab, cat) {
    const users = cat?.users || [],
      same = (key) => new Set(users.map((u) => u[key] || 0)).size === 1,
      limit = (key, write) => (!users.length ? t("계정 없음") : !same(key) ? t("계정마다 다름") : users[0][key] ? write(users[0][key]) : t("제한 없음")),
      pct = pctOf(lab.used_gb, lab.storage_gb);
    return [
      usageBlock(lab),
      block("몫과 쓰는 양",
        facts([
          ["GPU", gpuText(indices(lab))],
          ["디스크", withBar(U.diskPair(lab.used_gb, lab.storage_gb), pct, "디스크")],
          ["CPU 한도", limit("cpu", U.cores)],
          ["메모리 한도", limit("ram", U.memory)],
        ])),
      block("환경 구성",
        facts([
          ["실행 환경", t(cat?.account_layout === "shared" ? "공용 컨테이너 하나를 모든 계정이 함께 씁니다." : "계정마다 자기 컨테이너가 있습니다.")],
          ["개인 폴더", t("계정마다 따로 있습니다."), " ", raw("code", "/home/<ID>")],
          ["저장 경로", raw("code", lab.storage_path || "-")],
        ]),
        box("p", "form-actions", link("폴더별 용량", labPath(lab, "files"), "button btn-sm"), link("컨테이너 보기", "/containers/" + encodeURIComponent(lab.id), "button btn-sm"))),
    ];
  }

  const containerUsers = (cat) => (cat?.users || []).filter((u, i, all) => all.findIndex((x) => x.container === u.container) === i);

  function accountsTab(lab, cat, about, own) {
    const shared = cat?.account_layout === "shared",
      bases = containerUsers(cat),
      base = !shared && bases.length > 1
        ? field("같은 개발환경을 쓸 계정", select("user", bases.map((u) => [u.name, u.name + " · " + u.image])))
        : input("user", "hidden", { value: bases[0]?.name || lab.users[0]?.name || "" }),
      add = box("details", "fold", el("summary", "계정 추가"),
        form("/hot-action", {
          labTitle: lab.title,
          impact: shared ? "공용 컨테이너 계정 추가" : "개인 컨테이너 생성",
          reviewTone: "safe",
          submitLabel: "계정 생성",
          review: "개인 계정을 추가하고 연구실 자원을 연결합니다. 기존 사용자의 자료와 실행 환경은 유지됩니다.",
        }, { action: "account_create", ...own },
          base,
          box("div", "form-grid",
            field("새 계정 ID", input("new_user", "text", { required: true, pattern: "[a-zA-Z][a-zA-Z0-9_\\-]{1,30}", placeholder: "kim" })),
            field("새 비밀번호", input("password", "password", { required: true, minLength: 8, maxLength: 128, autocomplete: "new-password", placeholder: t("8자 이상") })),
            field("이름", input("display_name", "text", { maxLength: 100, placeholder: t("선택 입력") })),
            field("학번", input("student_id", "text", { maxLength: 40, placeholder: t("선택 입력") }))),
          submit("계정 생성 검토", lab.writable)));

    const people = lab.users.map((u) => {
      const p = u.profile || {},
        limits = cat?.users?.find((x) => x.name === u.name),
        command = "ssh -p " + (u.port || 22) + " " + u.name + "@" + accessHost,
        guide = [
          "[" + lab.title + "] " + t("GPU 서버 접속 안내"),
          "- " + t("사용자") + ": " + u.name,
          "- " + t("접속 명령") + ": " + command,
          "- " + t("개인 폴더") + ": /home/" + u.name,
        ].join("\n"),
        given = (value) => value || t("입력하지 않음"),
        person = box("details", "person",
          box("summary", "person-summary", raw("strong", u.name), P.state(u.status === "running" ? "is-ok" : "is-warn", u.status === "running" ? "실행 중" : "꺼져 있음")),
          box("div", "person-body",
            box("div", "form-actions",
              button(t("접속 안내 복사"), () => window.orviaCopy(guide, "접속 안내 문구를 복사했습니다."), "btn-sm"),
              button(t("접속 명령 복사"), () => window.orviaCopy(command, "SSH 접속 명령어를 복사했습니다."), "btn-sm")),
            facts([
              ["SSH 포트", u.port || t("알 수 없음")],
              ["이름", given(p.display_name)],
              ["학번", given(p.student_id)],
              ["이메일", given(p.email)],
              ...(shared ? [] : [["CPU 한도", limits?.cpu ? U.cores(limits.cpu) : t("제한 없음")], ["메모리 한도", limits?.ram ? U.memory(limits.ram) : t("제한 없음")]]),
            ]),
            box("p", "", link("정보 수정, 비밀번호, 삭제", labPath(lab, "accounts") + "#account-" + encodeURIComponent(u.name)))));
      person.dataset.search = [u.name, p.display_name, p.student_id, u.port].filter(Boolean).join(" ").toLowerCase();
      return person;
    });
    const none = el("p", "찾는 계정이 없습니다."),
      search = input("", "search", { placeholder: t("ID, 이름, 학번으로 찾기"), autocomplete: "off" });
    none.hidden = people.length > 0;
    search.setAttribute("aria-label", t("계정 찾기"));
    search.addEventListener("input", () => {
      const q = search.value.trim().toLowerCase();
      people.forEach((person) => (person.hidden = !person.dataset.search.includes(q)));
      none.hidden = people.some((person) => !person.hidden);
    });
    return [add, box("section", "block", search, box("div", "person-list", ...people), none)];
  }

  function resourcesTab(lab, cat, about, own) {
    const mine = indices(lab),
      chosen = new Set(stagedGpu?.labId === lab.id ? [...mine, stagedGpu.gpu] : mine);
    const picks = gpus().map((gpu) => {
      const others = othersOn(gpu, lab),
        isMine = mine.includes(gpu.index),
        working = hasWork(gpu),
        control = input("gpu_selection", "checkbox", { value: String(gpu.index), checked: chosen.has(gpu.index) });
      control.disabled = outside(gpu).length > 0 && !control.checked;
      control.dataset.ownerTitle = others;
      control.dataset.gpuBusy = (others || working) && !isMine ? "yes" : "no";
      return pick(control, gpu, isMine
        ? [P.state("is-ok", "이 연구실"), others ? " " + others : ""]
        : [others || (working ? P.state("is-warn", "소속을 알 수 없는 작업") : P.state("is-free", "비어 있음"))]);
    });
    const gpuForm = form("/hot-action", {
      ...about,
      impact: "연구실 환경 재생성",
      submitLabel: "경고 확인 및 적용",
      review: "이 연구실의 모든 사용자 접속과 실행 작업이 종료됩니다. 기존 저장공간과 개발환경은 유지됩니다.",
    }, { action: "gpu_reconfigure", ...own, ack_downtime: "yes", ack_recreate: "yes", ack_shared: "", expected_fingerprint: cat?.fingerprint || "" },
      box("div", "pick-list", ...picks), submit("GPU 배정 적용", lab.writable));

    const given = Math.round(Number(lab.allocated_gb || lab.storage_gb || 0)),
      size = input("size_gb", "number", { min: String(given + 1), max: String(storageMax), value: String(Math.min(storageMax, given + 500)), required: true }),
      canGrow = lab.writable && !lab.imported && given < storageMax,
      diskForm = form("/action", {
        labTitle: lab.title,
        current: given.toLocaleString("en-US") + " GB",
        impact: "재시작 없음",
        reviewTone: "safe",
        submitLabel: "용량 확장 적용",
        review: "저장공간을 확장합니다. 기존 파일과 실행 환경은 유지됩니다.",
      }, { action: "grow", ...own },
        choices([500, 1000, 2000].map((more) => ["+" + (more >= 1000 ? more / 1000 + " TB" : more + " GB"), given + more, canGrow && given + more <= storageMax]), size),
        field("늘린 뒤의 크기 (GB)", size),
        submit("저장공간 확장 적용", canGrow));

    return [
      block("GPU 배정", el("p", "적용하면 컨테이너를 새로 만듭니다. 연구실 전체의 접속과 작업이 끊기고, 저장한 파일은 남습니다."), gpuForm),
      block("디스크 늘리기",
        el("p", "켜 둔 채로 늘립니다. 파일과 실행 중인 작업은 그대로입니다. 늘린 크기는 이 화면에서 줄일 수 없습니다."),
        facts([["쓰는 양", U.diskPair(lab.used_gb, lab.storage_gb)], ["나눠 준 크기", given.toLocaleString("en-US") + " GB"]]),
        diskForm),
      block("CPU와 메모리 한도", ...limitForm(lab, cat, about, own)),
    ];
  }
  // Buttons that put a common amount into the number field next to them.
  function choices(list, target) {
    const buttons = list.map(([text, value, allowed]) => {
      const b = button(text, () => {
        target.value = String(value);
        target.dispatchEvent(new Event("input", { bubbles: true }));
      }, "btn-sm");
      b.disabled = !allowed;
      return b;
    });
    const mark = () => buttons.forEach((b, i) => b.setAttribute("aria-pressed", String(Number(target.value) === list[i][1])));
    target.addEventListener("input", mark);
    mark();
    return box("div", "choices", ...buttons);
  }
  function limitForm(lab, cat, about, own) {
    const shared = cat?.account_layout === "shared",
      users = containerUsers(cat),
      list = users.length ? users : lab.users.slice(0, 1),
      user = select("user", list.map((u) => [u.name, shared ? t("연구실 전체") : u.name, { cpu: u.cpu || 0, ram: Math.round(u.ram || 0) }])),
      scope = select("scope", [["all", t("모든 계정에 같은 한도")], ["one", t("한 계정만")]]),
      cpu = input("cpu", "number", { min: "0", max: String(data.cpu_count || 256), step: "0.25", value: String(list[0]?.cpu || 0), required: true }),
      ram = input("ram", "number", { min: "0", max: String(data.memory_total_gib || 2048), value: String(Math.round(list[0]?.ram || 0)), required: true }),
      userField = field("대상 계정", user),
      warning = el("p", "", "impact");
    if (shared) user.dataset.sharedLayout = "yes";
    const f = form("/hot-action", {
      ...about,
      impact: "CPU·메모리 한도 조절",
      submitLabel: "한도 적용",
      review: "메모리 축소 또는 한도 해제 시 실행 작업과 접속이 종료됩니다. 저장 파일은 유지됩니다. 0은 제한 없음을 뜻합니다.",
    }, { action: "resources", ...own, ack_downtime: "" });
    const sync = () => {
      const after = { cpu: Number(cpu.value), ram: Number(ram.value) },
        targets = shared || scope.value === "one" ? [...user.selectedOptions] : [...user.options];
      let how = "live";
      for (const { dataset: before } of targets) {
        if ((Number(before.cpu) > 0 && !after.cpu) || (Number(before.ram) > 0 && !after.ram)) how = "release";
        else if (how === "live" && after.ram > 0 && (!Number(before.ram) || after.ram < Number(before.ram))) how = "shrink";
      }
      f.dataset.limitTransition = how;
      userField.hidden = shared || scope.value === "all";
      warning.className = "impact " + { live: "is-ok", shrink: "is-warn", release: "is-bad" }[how];
      warning.textContent = t(
        {
          live: "접속과 작업을 그대로 둔 채 바로 바꿉니다.",
          shrink: "메모리를 줄이려면 다시 시작해야 합니다. 접속과 작업이 끊기고, 저장한 파일은 남습니다.",
          release: "한도를 없애려면 컨테이너를 새로 만들어야 합니다. 접속과 작업이 끊기고, 저장한 파일은 남습니다.",
        }[how],
      );
    };
    user.addEventListener("change", () => {
      const { cpu: c, ram: r } = user.selectedOptions[0].dataset;
      cpu.value = c;
      ram.value = r;
    });
    f.append(
      ...(shared ? [input("scope", "hidden", { value: "one" })] : [field("적용 범위", scope)]),
      userField,
      box("div", "form-grid", field("CPU (코어, 0은 제한 없음)", cpu), field("메모리 (GB, 0은 제한 없음)", ram)),
      warning,
      submit("한도 변경 적용", lab.writable),
    );
    f.addEventListener("input", sync);
    f.addEventListener("change", sync);
    sync();
    return [f];
  }

  function backupsTab(lab, cat, about, own) {
    const pdf = (language, text) => form("/manual/pdf", {}, { lab: lab.id, document_language: language }, submit(text, true, "btn-sm")),
      jobs = (catalog.jobs || []).filter((j) => j.lab === lab.id).slice(0, 3);
    return [
      block("이용 안내서",
        note("모든 계정의 접속 방법을 담은 PDF를 만듭니다."),
        box("div", "form-actions", pdf("ko", "한국어 PDF"), pdf("en", "English PDF"), link("미리보기", "/manual?lab=" + encodeURIComponent(lab.id), "button btn-sm"))),
      block("파일 백업",
        el("p", "컨테이너와 저장한 파일을 함께 보관합니다. 다시 시작하거나 멈추지 않습니다."),
        ...(lab.users.length
          ? [form("/hot-action", { ...about, impact: "무중단 라이브 백업", submitLabel: "백업 시작", review: "컨테이너를 정지하지 않고 파일시스템과 영구 저장공간을 백업합니다." },
              { action: "backup", ...own, consistency: "live", user: lab.users[0].name }, submit("백업 시작", lab.writable))]
          : [])),
      block("최근 작업",
        box("div", "job-list",
          ...(jobs.length
            ? jobs.map((j) => raw("p", j.time + " · " + t(j.state) + " · " + t(j.message), j.state === "failed" ? "is-bad" : ""))
            : [el("p", "작업 기록이 없습니다.")])),
        box("p", "form-actions", link("개발환경 바꾸기", "/containers/" + encodeURIComponent(lab.id) + "/images", "button btn-sm"), link("컨테이너 보기", "/containers/" + encodeURIComponent(lab.id), "button btn-sm"))),
    ];
  }

  function createPanel() {
    const first = createGpu ?? [...gpus()].reverse().find(isFree)?.index,
      picks = gpus().map((gpu) => {
        const others = othersOn(gpu),
          working = hasWork(gpu),
          control = input("gpu_index", "radio", { value: String(gpu.index), required: true, disabled: outside(gpu).length > 0 });
        control.checked = !control.disabled && gpu.index === first;
        control.dataset.ownerTitle = others;
        control.dataset.gpuBusy = working ? "yes" : "no";
        return pick(control, gpu, [others || (working ? P.state("is-warn", "소속을 알 수 없는 작업") : P.state("is-free", "비어 있음"))], false);
      }),
      id = "lab-" + Array.from(crypto.getRandomValues(new Uint8Array(4)), (n) => n.toString(16).padStart(2, "0")).join(""),
      size = input("storage_gb", "number", { min: "1", max: String(storageMax), value: String(Math.min(1000, storageMax)), required: true }),
      provider = select("image_provider", [["cuda", "NVIDIA CUDA"], ["pytorch", "NVIDIA PyTorch"]]),
      tag = select("image_tag", []),
      status = el("p", "공식 목록 조회 중", "note");
    tag.required = true;
    status.setAttribute("role", "status");
    let asked = 0;
    async function loadTags() {
      const turn = ++asked;
      tag.replaceChildren();
      tag.disabled = true;
      status.textContent = t("공식 목록 조회 중");
      try {
        const res = await fetch("/api/images/" + provider.value);
        if (!res.ok) throw Error();
        const found = await res.json();
        if (turn !== asked) return;
        const tags = (found.tags || []).filter((x) => provider.value !== "cuda" || x.tag.toLowerCase().includes("ubuntu"));
        tag.append(...tags.map((x) => new Option(x.tag, x.tag)));
        tag.disabled = !tags.length;
        status.textContent = t(found.error || (found.stale ? "캐시된 목록" : "공식 목록")) + " · " + tags.length;
      } catch (_) {
        if (turn === asked) status.textContent = t("공식 목록 조회 실패");
      }
    }
    provider.addEventListener("change", loadTags);
    loadTags();
    return [
      box("div", "panel-head", el("h2", "새 환경 만들기"), box("div", "form-actions", link("한 단계씩 만들기", "/labs/add/new" + (createGpu === null ? "" : "?gpu=" + createGpu), "button btn-sm"), closeButton())),
      el("p", "다른 연구실의 컨테이너는 그대로입니다."),
      form("/provision/prepare", {
        impact: "새 연구실 생성 준비",
        reviewTone: "safe",
        submitLabel: "생성 준비",
        review: "표시된 구성으로 연구실 생성 계획을 준비합니다. 기존 연구실에는 영향을 주지 않습니다.",
      }, { image_mode: "official", ack_shared: "" },
        field("연구실 이름", input("title", "text", { required: true, maxLength: 100, placeholder: t("예: 로보틱스 연구실") })),
        field("연구실 ID", input("id", "text", { required: true, pattern: "[a-z][a-z0-9\\-]{2,23}", value: id })),
        box("fieldset", "pick-list", el("legend", "배정할 GPU"), ...picks),
        choices([["500 GB", 500, storageMax >= 500], ["1 TB", 1000, storageMax >= 1000], ["5 TB", 5000, storageMax >= 5000]], size),
        field("디스크 크기 (GB)", size),
        box("div", "form-grid", field("이미지 종류", provider), field("이미지 버전", tag)),
        status,
        box("div", "form-grid",
          field("첫 계정 ID", input("new_user", "text", { required: true, pattern: "[a-z][a-z0-9_]{1,30}", placeholder: "researcher1" })),
          field("비밀번호", input("password", "password", { required: true, minLength: 8, maxLength: 128, autocomplete: "new-password" }))),
        submit("생성 설정 검토", true)),
    ];
  }

  /* ---------- keeping up with the server ---------- */
  async function sync() {
    if (document.hidden || busy) return;
    busy = true;
    try {
      const ask = (address) => fetch(address, { cache: "no-store", signal: AbortSignal.timeout(12000) }),
        [status, found] = await Promise.all([ask("/api/status"), ask("/api/catalog")]);
      if (!status.ok) throw Error();
      data = await status.json();
      Live.take(data);
      if (found.ok) catalog = await found.json();
      if (late) readRecords(); // the minutes that were missed
      retry = 5000;
      late = false;
    } catch (_) {
      retry = Math.min(retry * 2, 30000);
      late = true;
    } finally {
      busy = false;
      renderStage();
      clearTimeout(timer);
      if (!document.hidden) timer = setTimeout(sync, retry);
    }
  }
  // The minutes before now come from the same records as 기록, so both say the same.
  async function readRecords() {
    if (document.hidden) return;
    await Live.load();
    renderStage();
  }

  $("twin-pending-clear").addEventListener("click", () => {
    const staged = stagedGpu,
      gpu = assigningGpu ?? staged?.gpu;
    assigningGpu = stagedGpu = null;
    renderStage();
    if (staged) renderPanel();
    focusBox("gpu-" + gpu);
  });
  $("twin-pending-apply").addEventListener("click", () => stagedGpu && openLab(stagedGpu.labId, "resources", true));
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || document.querySelector("dialog[open]")) return;
    if (assigningGpu !== null) {
      const gpu = assigningGpu;
      assigningGpu = null;
      renderStage();
      focusBox("gpu-" + gpu);
    } else if (mode !== null) closePanel();
  });
  root.querySelectorAll("[data-home-view]").forEach((b) =>
    b.addEventListener("click", () => {
      homeView = b.dataset.homeView;
      try {
        localStorage.setItem(VIEW_KEY, homeView);
      } catch (_) {
        /* the choice just does not last */
      }
      applyHomeView();
      drawLinks();
    }),
  );
  const SPAN_KEY = "orvia.homeSpan";
  try {
    if (SPANS[localStorage.getItem(SPAN_KEY)]) Live.minutes = Number(localStorage.getItem(SPAN_KEY));
  } catch (_) {
    /* storage may be blocked; keep one hour */
  }
  document.querySelectorAll("[data-live-span]").forEach((b) =>
    b.addEventListener("click", () => {
      Live.minutes = Number(b.dataset.liveSpan);
      try {
        localStorage.setItem(SPAN_KEY, b.dataset.liveSpan);
      } catch (_) {
        /* the choice just does not last */
      }
      renderStage();
      readRecords();
    }),
  );
  new ResizeObserver(() => requestAnimationFrame(() => drawLinks())).observe($("topo-stage"));
  document.addEventListener("visibilitychange", () => {
    clearTimeout(timer);
    if (!document.hidden) {
      // The records first: the CPU has no value of its own again until the second answer.
      readRecords();
      sync();
    }
  });

  initFromUrl();
  Live.take(data);
  // The page opens with its lines already drawn, unless the records are slow to come.
  const records = Live.load();
  Promise.allSettled([window.orviaTrReady, Promise.race([records, new Promise((done) => setTimeout(done, 1000))])]).then(() => {
    hangServerLines();
    renderStage();
    renderPanel();
    syncUrlState();
    records.then(renderStage);
    setInterval(readRecords, 60000);
    timer = setTimeout(sync, 5000);
  });
})();
