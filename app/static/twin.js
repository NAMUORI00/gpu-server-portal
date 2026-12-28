/* 현황: whether all is well, how busy the server is, and which GPU belongs to which lab, as a map or as a list.
   A lab opens in a window from the right, a free GPU in a small one. live.js draws the moving lines. */
(() => {
  const root = document.getElementById("twin");
  if (!root) return;
  const U = window.OrviaUnits,
    P = window.OrviaParts,
    Live = window.OrviaLive,
    $ = (id) => document.getElementById(id),
    labWindow = $("lab-window"),
    assignWindow = $("assign-window");

  let data = JSON.parse(root.dataset.state),
    catalog = JSON.parse(root.dataset.catalog),
    openLab = null, // the id of the lab in the window
    lit = null, // whose wires the pointer or the keyboard is on
    allNotices = false,
    late = false,
    busy = false,
    timer = null,
    retry = 5000;

  /* ---------- small helpers ---------- */
  const t = (text) => (typeof tr === "function" ? tr(text) : text);
  const fill = (text, values) => Object.entries(values).reduce((s, [key, value]) => s.replace("{" + key + "}", value), t(text));
  const el = (tag, cls, ...content) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    n.append(...content);
    return n;
  };
  const button = (cls, use, ...content) => {
    const b = el("button", cls, ...content);
    b.type = "button";
    b.addEventListener("click", use);
    return b;
  };
  const link = (cls, href, ...content) => {
    const a = el("a", cls, ...content);
    a.href = href;
    return a;
  };
  const setText = (node, text) => {
    if (node.textContent !== String(text)) node.textContent = text;
  };
  // Every five seconds the values change, seldom the things they belong to. A row or a box is made anew only when
  // its sign changes, so that neither a press nor the keyboard loses it.
  const made = new Map();
  function lasting(key, sign, make) {
    if (made.get(key)?.sign !== sign) made.set(key, { sign, node: make() });
    return made.get(key).node;
  }
  function put(host, nodes) {
    if (nodes.length !== host.children.length || nodes.some((node, i) => node !== host.children[i])) host.replaceChildren(...nodes);
  }

  /* ---------- what the server says ---------- */
  const limit = (name) => data.settings?.[name] ?? 85; // from when on something is told (기록 설정)
  const pctOf = (used, total) => (Number(total) > 0 && !U.missing(used) ? (100 * Number(used)) / Number(total) : null);
  const gpus = () => [...data.gpus].sort((a, b) => a.index - b.index);
  const indices = (lab) => (lab.gpu_indices?.length ? lab.gpu_indices : [lab.gpu]).filter((n) => !U.missing(n)).map(Number);
  const owners = (gpu) => data.labs.filter((lab) => indices(lab).includes(gpu.index));
  const outside = (gpu) => gpu.external_containers || [];
  const hasWork = (gpu) => Boolean(gpu.unresolved_work) || Number(gpu.util || 0) > 0 || Number(gpu.used || 0) > 32;
  const isHeld = (gpu) => owners(gpu).length + outside(gpu).length > 0;
  const isFree = (gpu) => !isHeld(gpu) && !hasWork(gpu);
  const labAt = (id) => data.labs.find((lab) => lab.id === id);
  const labPath = (id, part) => "/labs/" + encodeURIComponent(id) + (part ? "/" + part : "");
  const memoryOf = (gpu) => U.memoryPair(gpu.used / 1024, gpu.total / 1024);
  const accounts = (n) => fill(n === 1 ? "#one-account" : "#many-accounts", { n });
  const degrees = (gpu) => (U.missing(gpu.temp) ? "" : gpu.temp + " °C");
  // On the map a lab keeps its colour: its mark, its wires and the lines of its GPUs.
  const labColor = (lab) => "var(--lab-" + (data.labs.indexOf(lab) % 6) + ")";
  const offAccounts = (lab) => lab.users.filter((u) => u.status !== "running");
  function labState(lab) {
    const off = offAccounts(lab).length;
    if (!lab.users.length) return ["", "계정 없음"];
    return off ? ["is-warn", off === lab.users.length ? "꺼져 있음" : "일부 꺼져 있음"] : ["is-ok", "실행 중"];
  }

  /* ---------- what needs doing ---------- */
  // Each: its picture, whose it is, which accounts, what is wrong, how much, and the place where it can be put right.
  function issues() {
    const list = [],
      add = (picture, whose, what, amount, place, href, who = "") => list.push({ picture, whose, who, what, amount, place, href }),
      unknown = gpus().filter((gpu) => gpu.unresolved_work || (hasWork(gpu) && !isHeld(gpu)));
    if (unknown.length)
      add("gpu", "GPU " + unknown.map((gpu) => gpu.index).join(", "), "어느 연구실의 작업인지 알 수 없습니다.", "", "장치 상태", "/records/state#gpu-attribution");
    for (const gpu of gpus()) if (gpu.temp >= limit("temp")) add("temp", "GPU " + gpu.index, "온도가 높습니다.", degrees(gpu), "장치 상태", "/records/state");
    for (const lab of data.labs) {
      const off = offAccounts(lab),
        who = off.length === lab.users.length ? "" : off.length > 3 ? accounts(off.length) : off.map((u) => u.name).join(", "),
        pct = pctOf(lab.used_gb, lab.storage_gb);
      if (off.length) add("container", lab.title, "컨테이너가 꺼져 있습니다.", "", "컨테이너", "/containers/" + encodeURIComponent(lab.id), who);
      if (Live.state.unmounted.includes(lab.id)) add("disk", lab.title, "디스크 연결이 끊겼습니다.", "", "디스크", labPath(lab.id, "storage"));
      else if (pct >= limit("disk")) add("disk", lab.title, "디스크가 거의 찼습니다.", U.diskPair(lab.used_gb, lab.storage_gb), "디스크 확장", labPath(lab.id, "storage"));
    }
    const disk = data.docker_disk;
    if (disk && pctOf(disk.used, disk.total) >= limit("disk"))
      add("disk", "", disk.system ? "시스템 디스크가 거의 찼습니다." : "Docker 디스크가 거의 찼습니다.", U.diskPair(disk.used / 1e9, disk.total / 1e9), "디스크 정리", "/containers/docker/cleanup");
    if (pctOf(data.memory_used_gib, data.memory_total_gib) >= limit("memory"))
      add("memory", "", "서버 메모리가 거의 찼습니다.", U.memoryPair(data.memory_used_gib, data.memory_total_gib), "사용량", "/records?hours=2&metric=memory");
    // Its average decides, so that the line does not come and go. The figure of this moment stands in its own place below.
    if (Live.steady("cpu") >= limit("cpu")) add("cpu", "", "CPU가 매우 바쁩니다.", "", "사용량", "/records?hours=2&metric=cpu");
    return list;
  }
  // The name and the sentence stay in one line where they fit, else the sentence begins the next one.
  function notice({ picture, whose, who, what, amount, place, href }) {
    const names = el("span", "", who);
    names.translate = false;
    return el("div", "notice is-warn",
      P.icon(picture),
      el("span", "", ...(whose ? [el("strong", "", P.labName(whose)), " "] : []), el("span", "", ...(who ? [names, ": "] : []), t(what), ...(amount ? [" ", el("span", "nowrap", amount)] : []))),
      link("", href, t(place)),
    );
  }
  function renderHead() {
    const found = issues(),
      free = gpus().filter(isFree).map((gpu) => gpu.index),
      [kind, text] = late
        ? ["is-bad", t("새 값을 받지 못함")]
        : found.length
          ? ["is-warn", fill("확인할 일 {n}건", { n: found.length })]
          : ["is-ok", t("모두 정상")];
    $("server-state").className = "state " + kind;
    setText($("server-state"), text);
    setText($("free-gpus"), free.length ? fill("빈 GPU {list}", { list: free.join(", ") }) : t("빈 GPU 없음"));
    setText($("server-time"), fill("{time} 기준", { time: data.updated }));
    if (!late) window.orviaSeen?.(data.updated);

    // Three at first; the rest comes when it is asked for.
    const shown = allNotices ? found : found.slice(0, 3),
      rest = found.length - shown.length,
      lines = shown.map((one, i) => lasting("notice-" + i, JSON.stringify(one), () => notice(one))),
      more = () => {
        allNotices = true;
        renderHead();
        $("notices").children[3]?.querySelector("a").focus();
      };
    if (rest) lines.push(lasting("notice-rest", String(rest), () => button("link-button", more, fill("외 {n}건", { n: rest }))));
    $("notices").hidden = !found.length;
    put($("notices"), lines);
  }

  /* ---------- the four resources of the server ---------- */
  const memoryPct = (gb) => pctOf(gb, data.memory_total_gib);
  function renderServer() {
    const sum = (key) => data.labs.reduce((n, lab) => n + Number(lab[key] || 0), 0),
      [used, size] = [sum("used_gb"), sum("storage_gb")],
      cpu = Live.value("cpu"),
      disk = size ? pctOf(used, size) : 0,
      cell = (key, pct, amount) => {
        const at = $("server-use").querySelector('[data-live="' + key + '"]');
        setText(at.querySelector("[data-figure]"), U.percent(pct));
        setText(at.querySelector("[data-amount]"), pct === null ? "" : amount);
        return at;
      };
    cell("gpu", Live.value("gpu"), fill("{n}장(평균)", { n: data.gpus.length }));
    cell("cpu", cpu, U.coresPair((cpu * data.cpu_count) / 100, data.cpu_count));
    cell("memory", memoryPct(data.memory_used_gib), U.memoryPair(data.memory_used_gib, data.memory_total_gib));
    P.setBar(cell("disk", disk, size ? U.diskPair(used, size) : "").querySelector(".bar"), disk, limit("disk"));
    for (const [key, top] of [["gpu", 100], ["cpu", 100], ["memory", data.memory_total_gib]]) Live.line("server-" + key, key, { top });
    $("live-failed").hidden = !Live.state.failed;
    for (const b of document.querySelectorAll("[data-live-span]")) b.setAttribute("aria-pressed", String(Number(b.dataset.liveSpan) === Live.minutes));
  }
  // Pointing at one of the three lines tells all three at that moment.
  function hangServerLines() {
    for (const [key, name] of [["gpu", "GPU"], ["cpu", "CPU"], ["memory", "메모리"]]) {
      const node = Live.line("server-" + key, key, { label: t(name) + ", " + t("시간에 따른 사용률") });
      $("server-use").querySelector('[data-live="' + key + '"] > div').append(node);
      Live.follow(node, "server-" + key, (at) =>
        ["GPU " + U.percent(at("gpu")), "CPU " + U.percent(at("cpu")), t("메모리") + " " + U.percent(memoryPct(at("memory")))].join("\n"),
      );
    }
  }

  /* ---------- the GPUs and who has them ---------- */
  // What one GPU did at the moment the pointer is on.
  const gpuThen = (gpu) => (at) => "GPU " + gpu.index + " " + U.percent(at("gpu-" + gpu.index)) + "\n" + t("GPU 메모리") + " " + U.memoryPair(at("held-" + gpu.index), gpu.total / 1024);
  // Full fans are at work, empty fans rest, a broken outline is free.
  const setPicture = (row, gpu) =>
    row.querySelector("use").setAttribute("href", "#i-gpu" + (isFree(gpu) ? "-free" : hasWork(gpu) || outside(gpu).some((one) => one.active) ? "-busy" : ""));
  const holderSign = (gpu) => JSON.stringify([isFree(gpu), owners(gpu).map((lab) => [lab.id, lab.title, labColor(lab)]), outside(gpu).map((one) => [one.id, one.name])]);
  // Where a name has to end in dots, the whole of it shows when the pointer rests on it.
  function holderName(gpu) {
    const names = [...owners(gpu).map((lab) => P.labName(lab.title)), ...outside(gpu).map((one) => el("span", "", one.name))];
    if (!names.length) return el("span", "note", t(isFree(gpu) ? "비어 있음" : "소속을 알 수 없는 작업"));
    const node = el("span", "", ...names.flatMap((name, i) => (i ? [", ", name] : [name])));
    node.translate = false;
    node.title = node.textContent;
    return node;
  }
  // A lab opens its window, a container outside the labs and unknown work have a page, a free GPU can be given to a lab.
  function gpuControl(gpu, cls, ...content) {
    const [lab] = owners(gpu),
      [service] = outside(gpu);
    if (lab) return button(cls, () => showLab(lab.id), ...content);
    if (service) return link(cls, "/containers/docker/" + encodeURIComponent(service.id), ...content);
    return isFree(gpu) ? button(cls, () => showAssign(gpu.index), ...content) : link(cls, "/records/state#gpu-attribution", ...content);
  }
  function mapRow(gpu) {
    const key = "map-gpu-" + gpu.index,
      [lab] = owners(gpu),
      [service] = outside(gpu),
      row = lasting(key, holderSign(gpu), () => {
        const who = holderName(gpu),
          line = Live.line(key, "gpu-" + gpu.index, { color: lab ? labColor(lab) : "var(--idle-mark)" }),
          node = gpuControl(gpu, "map-gpu", P.icon("gpu"), el("strong", "", "GPU " + gpu.index), who, line, el("span", "num"));
        who.classList.add("map-name");
        if (isFree(gpu)) who.append(" ", el("span", "map-assign", t("연구실에 배정")));
        node.dataset.key = "gpu-" + gpu.index;
        if (isHeld(gpu)) node.dataset.side = lab ? "lab-" + lab.id : "service-" + service.id;
        return Live.follow(node, key, gpuThen(gpu));
      });
    Live.line(key, "gpu-" + gpu.index);
    setPicture(row, gpu);
    setText(row.lastChild, U.percent(gpu.util));
    row.setAttribute("aria-label", ["GPU " + gpu.index, row.children[2].textContent, t("사용률") + " " + U.percent(gpu.util), t("GPU 메모리") + " " + memoryOf(gpu), degrees(gpu)].filter(Boolean).join(", "));
    return row;
  }
  // The other end of the wires: the labs, and the containers outside the labs that hold a GPU.
  // They stand in the order of their GPUs, so that the wires do not cross.
  function sides() {
    const services = new Map();
    for (const gpu of gpus())
      for (const service of outside(gpu)) {
        if (!services.has(service.id)) services.set(service.id, { key: "service-" + service.id, service, list: [] });
        services.get(service.id).list.push(gpu.index);
      }
    return [...data.labs.map((lab) => ({ key: "lab-" + lab.id, lab, list: indices(lab) })), ...services.values()].sort((a, b) => Math.min(...a.list, 999) - Math.min(...b.list, 999));
  }
  const mapSide = ({ key, lab, service, list }) =>
    lasting(key, JSON.stringify(lab ? [lab.title, labColor(lab), list, lab.users.length, labState(lab)] : [service.name, list]), () => {
      const name = el("strong", "map-name", lab ? P.labName(lab.title) : service.name),
        about = el("span", "note", el("span", "", list.length ? "GPU " + list.join(", ") : t("배정된 GPU 없음")), el("span", "", lab ? accounts(lab.users.length) : t("연구실 밖 컨테이너"))),
        box = lab
          ? button("map-side", () => showLab(lab.id), el("i", "map-mark"), name, about)
          : link("map-side", "/containers/docker/" + encodeURIComponent(service.id), P.icon("container"), name, about);
      if (lab) {
        box.style.setProperty("--line", labColor(lab));
        // Only what is wrong is said.
        if (labState(lab)[0] !== "is-ok") about.append(P.state(...labState(lab)));
      }
      name.translate = false;
      name.title = lab ? lab.title : service.name;
      box.dataset.key = box.dataset.side = key;
      return box;
    });
  function listRow(gpu) {
    const key = "list-gpu-" + gpu.index,
      [lab] = owners(gpu),
      row = lasting(key, holderSign(gpu), () => {
        const name = gpuControl(gpu, "link-button", isFree(gpu) ? t("연구실에 배정") : holderName(gpu)),
          node = el("tr", "row-link",
            el("td", "cell-title", el("span", "with-icon", P.icon("gpu"), "GPU " + gpu.index)),
            el("td", "", ...(isFree(gpu) ? [holderName(gpu)] : []), name),
            el("td", "", el("span", "with-line", Live.line(key, "gpu-" + gpu.index), el("span", "num"))),
            el("td", "", el("span", "with-bar", el("span"), P.bar(0, "GPU 메모리"))),
            el("td", "num"));
        name.dataset.key = key;
        if (lab) name.dataset.side = "lab-" + lab.id;
        if (isFree(gpu)) name.setAttribute("aria-label", "GPU " + gpu.index + ", " + name.textContent);
        return Live.follow(node, key, gpuThen(gpu));
      });
    Live.line(key, "gpu-" + gpu.index);
    setPicture(row, gpu);
    setText(row.querySelector(".with-line > .num"), U.percent(gpu.util));
    setText(row.querySelector(".with-bar > span"), memoryOf(gpu));
    P.setBar(row.querySelector(".bar"), pctOf(gpu.used, gpu.total));
    setText(row.lastChild, degrees(gpu));
    return row;
  }
  function renderGpus() {
    put($("map-gpus"), gpus().map(mapRow));
    put($("map-sides"), sides().map(mapSide));
    put($("list-gpus"), gpus().map(listRow));
    applyView();
  }

  /* ---------- the wires ---------- */
  // From the edge of the list to the edge of the box, so that they never touch a word.
  function drawWires() {
    const area = $("map-wires").getBoundingClientRect(),
      end = area.width;
    if (end < 1) return;
    const middle = (node) => {
        const box = node.getBoundingClientRect();
        return Math.round(box.top + box.height / 2 - area.top);
      },
      draw = (tag, attributes) => {
        const n = document.createElementNS("http://www.w3.org/2000/svg", tag);
        for (const [key, value] of Object.entries(attributes)) n.setAttribute(key, value);
        return n;
      };
    $("map-wires").replaceChildren(
      ...sides().map(({ key, lab, list }) => {
        const group = draw("g", { "data-side": key, class: lab ? "" : "is-outside" }),
          to = middle(made.get(key).node);
        if (lab) group.style.setProperty("--line", labColor(lab));
        for (const row of list.map((index) => made.get("map-gpu-" + index)?.node).filter(Boolean)) {
          const from = middle(row);
          group.append(
            draw("path", { class: "map-wire", d: ["M0", from, "C", end / 2, from, end / 2, to, end, to].join(" ") }),
            draw("circle", { class: "map-end", cx: 0, cy: from, r: 3 }),
            draw("circle", { class: "map-end", cx: end, cy: to, r: 3 }),
          );
        }
        return group;
      }),
    );
    light(lit);
  }
  // Marks what belongs together. Only the other wires fade, never words.
  function light(side) {
    lit = side;
    $("gpu-map").classList.toggle("has-lit", Boolean(side));
    for (const node of $("gpu-map").querySelectorAll("[data-side]")) node.classList.toggle("is-lit", node.dataset.side === side);
  }
  // The pointer goes first. Without it the keyboard says what is marked.
  for (const name of ["pointerover", "pointerleave", "focusin", "focusout"])
    $("gpu-map").addEventListener(name, (event) => {
      const at = name === "pointerover" ? event.target : $("gpu-map").querySelector(":focus-visible");
      light(at?.closest("[data-side]")?.dataset.side || null);
    });

  /* ---------- the window of one lab ---------- */
  const SPANS = { 10: "10분 전", 60: "1시간 전", 360: "6시간 전" };
  // The same span and pointer as the lines of the whole server. The lines of the lab's CPU, memory and network
  // reach up to their own highest value, which is written beside them: against the whole server they would lie flat.
  function usageRows(lab) {
    const row = (label, name, top, tell, now, most = "") => {
        const key = "use-" + name,
          node = lasting(key, "", () => {
            const line = Live.line(key, name, { label: label + ", " + t("시간에 따른 사용량") });
            return Live.follow(el("div", "", el("span", "", label), line, el("span", "num", el("span"), el("small"))), key, tell);
          });
        Live.line(key, name, { top });
        setText(node.lastChild.firstChild, now);
        setText(node.lastChild.lastChild, most);
        return node;
      },
      axis = lasting("window-axis", "", () => el("div", "note", el("span", "live-axis", el("span"), el("span", "", t("지금"))))),
      disk = lasting("window-disk", "", () => el("div", "", el("span", "", t("디스크")), P.bar(0, "디스크 사용량"), el("span", "num")));
    setText(axis.firstChild.firstChild, t(SPANS[Live.minutes]));
    P.setBar(disk.children[1], pctOf(lab.used_gb, lab.storage_gb), limit("disk"));
    setText(disk.lastChild, U.diskPair(lab.used_gb, lab.storage_gb));
    return [
      ...gpus().filter((gpu) => indices(lab).includes(gpu.index)).map((gpu) => row("GPU " + gpu.index, "gpu-" + gpu.index, 100, gpuThen(gpu), U.percent(gpu.util))),
      ...[["CPU", "cpu-" + lab.id, U.cores], [t("메모리"), "memory-" + lab.id, U.memory], [t("네트워크"), "network-" + lab.id, U.rate]].map(([label, name, write]) => {
        const peak = Live.peak(name);
        return row(label, name, peak || 1, (at) => label + " " + write(at(name)), write(Live.value(name)), peak ? t("최고") + " " + write(peak) : "");
      }),
      axis,
      disk,
    ];
  }
  function limits(lab) {
    const users = catalog.labs.find((one) => one.id === lab.id)?.users || [],
      limit = (key, write) => (users.some((u) => (u[key] || 0) !== (users[0][key] || 0)) ? t("계정마다 다름") : users[0][key] ? write(users[0][key]) : t("제한 없음"));
    if (!users.length) return "";
    const [cpu, memory] = [limit("cpu", U.cores), limit("ram", U.memory)];
    return cpu === memory ? cpu : "CPU " + cpu + ", " + t("메모리") + " " + memory;
  }
  function renderLab() {
    if (openLab === null) return;
    const lab = labAt(openLab);
    if (!lab) return labWindow.close();
    const containers = [...new Set(lab.users.map((u) => u.container).filter(Boolean))],
      about = [labState(lab), lab.account_layout === "shared" ? "공용 컨테이너" : "계정별 컨테이너", lab.writable],
      lead = (key, href, now) => {
        const a = labWindow.querySelector('[data-to="' + key + '"]');
        a.href = href;
        if (now !== undefined) setText(a.querySelector("[data-now]"), now);
      };
    put($("lab-window-name"), [lasting("window-name", lab.title, () => P.labName(lab.title))]);
    put($("lab-window-about"), [
      lasting("window-about", JSON.stringify(about), () =>
        el("p", "meta-line", P.state(...about[0]), el("span", "", t(about[1])), ...(about[2] ? [] : [el("span", "tag", t("읽기 전용"))])),
      ),
    ]);
    put($("lab-window-late"), late ? [
      lasting("window-late", data.updated, () =>
        el("p", "meta-line", P.state("is-warn", "새 값을 받지 못함"), el("span", "note", fill("{time} 기준", { time: data.updated }))),
      ),
    ] : []);
    put($("lab-window-usage"), usageRows(lab));
    lead("", labPath(lab.id));
    lead("records", "/records?lab=" + encodeURIComponent(lab.id));
    lead("accounts", labPath(lab.id, "accounts"), lab.users.length);
    lead("gpu", labPath(lab.id, "gpu"), indices(lab).join(", ") || t("없음"));
    lead("limits", labPath(lab.id, "limits"), limits(lab));
    lead("storage", labPath(lab.id, "storage"), U.diskPair(lab.used_gb, lab.storage_gb));
    lead("backups", labPath(lab.id, "backups"));
    lead("container", "/containers/" + encodeURIComponent(lab.id), containers.length > 1 ? containers.length : containers[0] || "");
    lead("manual", "/manual?lab=" + encodeURIComponent(lab.id));
  }

  /* ---------- opening and closing ---------- */
  let back = null; // gives the keyboard back to what opened the window
  function cover(dialog) {
    back = P.place(root);
    Live.leave();
    dialog.showModal();
  }
  // The address follows the window, so that it can be passed on and the language can be changed.
  function setAddress() {
    history.replaceState(null, "", openLab === null ? "/" : "/?lab=" + encodeURIComponent(openLab));
    window.orviaSyncLangLinks?.();
  }
  function showLab(id) {
    openLab = id;
    Live.keep(renderLab);
    cover(labWindow);
    labWindow.scrollTop = 0;
    setAddress();
  }
  labWindow.addEventListener("close", () => {
    const own = 'button[data-side="' + CSS.escape("lab-" + openLab) + '"]';
    openLab = null;
    setAddress();
    Live.leave();
    if (!back(true)) [...$("map-sides").querySelectorAll(own), ...$("list-gpus").querySelectorAll(own)].find((b) => b.getClientRects().length)?.focus();
  });

  // Leads on to the page of the lab with the GPU already chosen there. Nothing is changed here.
  function showAssign(index) {
    const labs = data.labs.filter((lab) => lab.writable),
      fresh = "/labs/add/new?gpu=" + index;
    if (!labs.length) return location.assign(fresh);
    setText($("assign-name"), fill("GPU {gpu} 배정", { gpu: index }));
    $("assign-lab").replaceChildren(new Option(t("연구실 선택"), ""), ...labs.map((lab) => new Option(lab.title, lab.id)));
    $("assign-new").href = fresh;
    $("assign-form").onsubmit = (event) => {
      event.preventDefault();
      location.assign(labPath($("assign-lab").value, "gpu") + "?add=" + index);
    };
    cover(assignWindow);
  }
  assignWindow.addEventListener("close", () => back(true));

  /* ---------- the map or the list, and how far back the lines go ---------- */
  const store = (key, value) => {
    try {
      if (value === undefined) return localStorage.getItem(key);
      localStorage.setItem(key, value);
    } catch (_) {
      /* Storage may be blocked. The choice just does not last. */
    }
  };
  const VIEW_KEY = "orvia.homeView",
    SPAN_KEY = "orvia.homeSpan";
  let view = store(VIEW_KEY) === "list" ? "list" : "map";
  if (SPANS[store(SPAN_KEY)]) Live.minutes = Number(store(SPAN_KEY));

  function applyView() {
    // Without a lab there is nothing to connect.
    const alone = !data.labs.length;
    root.dataset.view = alone ? "list" : view;
    root.querySelector(".switch").hidden = alone;
    $("no-labs").hidden = !alone;
    for (const b of root.querySelectorAll("[data-home-view]")) b.setAttribute("aria-pressed", String(b.dataset.homeView === view));
    drawWires();
  }
  for (const b of root.querySelectorAll("[data-home-view]"))
    b.addEventListener("click", () => {
      view = b.dataset.homeView;
      store(VIEW_KEY, view);
      applyView();
    });
  for (const b of document.querySelectorAll("[data-live-span]"))
    b.addEventListener("click", () => {
      Live.minutes = Number(b.dataset.liveSpan);
      store(SPAN_KEY, b.dataset.liveSpan);
      render();
      readRecords();
    });

  function render() {
    const place = P.place(document.querySelector("main"));
    Live.keep(() => {
      renderHead();
      renderServer();
      renderGpus();
      renderLab();
      place();
    });
  }

  /* ---------- keeping up with the server ---------- */
  async function sync() {
    if (document.hidden || busy) return;
    busy = true;
    try {
      const ask = (address) => fetch(address, { cache: "no-store", signal: AbortSignal.timeout(12000) }),
        [status, found] = await Promise.all([ask("/api/status"), ask("/api/catalog")]);
      if (!status.ok) throw Error();
      const now = await status.json();
      if (found.ok) catalog = await found.json();
      data = now;
      Live.take(data);
      if (late) readRecords(); // the minutes that were missed
      retry = 5000;
      late = false;
    } catch (_) {
      retry = Math.min(retry * 2, 30000);
      late = true;
    } finally {
      busy = false;
      render();
      clearTimeout(timer);
      if (!document.hidden) timer = setTimeout(sync, retry);
    }
  }
  // The minutes before now come from the same records as 기록, so both say the same.
  async function readRecords() {
    if (document.hidden) return;
    await Live.load();
    render();
  }
  // The records go first, unless they are slow to come: the CPU has no value of its own until the second answer.
  const inTime = (records) => Promise.race([records, new Promise((done) => setTimeout(done, 1000))]);
  document.addEventListener("visibilitychange", () => {
    clearTimeout(timer);
    if (!document.hidden) inTime(readRecords()).then(sync);
  });

  /* ---------- the address the page was opened with ---------- */
  const asked = new URLSearchParams(location.search),
    askedLab = labAt(asked.get("lab")),
    // What the window held before now has its own page.
    moved = { accounts: "accounts", resources: "gpu", backups: "backups" }[asked.get("tab")];
  if (asked.get("create") === "1") return location.replace("/labs/add/new" + (/^\d+$/.test(asked.get("gpu") || "") ? "?gpu=" + asked.get("gpu") : ""));
  if (askedLab && moved) return location.replace(labPath(askedLab.id, moved));

  Live.take(data);
  const records = Live.load();
  Promise.allSettled([window.orviaTrReady, inTime(records)]).then(() => {
    hangServerLines();
    render();
    new ResizeObserver(() => requestAnimationFrame(drawWires)).observe($("gpu-map"));
    if (askedLab) showLab(askedLab.id);
    else if (location.search) setAddress();
    records.then(render);
    setInterval(readRecords, 60000);
    timer = setTimeout(sync, 5000);
  });
})();
