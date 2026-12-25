/* 기록 > 사용량: which account used how much over a period, the biggest first.
   A line opens how that account or lab went over the same period. */
(async () => {
  const messages = await window.orviaTrReady,
    t = (s) => messages[s] || s,
    U = window.OrviaUnits,
    P = window.OrviaParts,
    V = window.OrviaViz,
    G = window.OrviaGpuUsage;

  const el = (id) => document.getElementById(id);
  const node = (tag, text, cls) => {
    const n = document.createElement(tag);
    n.textContent = text ?? "";
    if (cls) n.className = cls;
    return n;
  };
  // One cell of a table that turns into one block per row on a phone; the label shows only there.
  const cell = (row, label, ...content) => {
    const td = node("td", "", label ? "" : "cell-title");
    if (label) td.append(node("span", t(label), "cell-label"));
    td.append(...content);
    row.append(td);
    return td;
  };
  const withBar = (text, pct, label, full = false) => {
    const box = node("span", "", "with-bar");
    box.append(node("span", text), P.bar(pct ?? 0, label, full));
    return box;
  };
  const facts = (rows) => {
    const list = node("dl", "", "facts");
    for (const [label, value] of rows) {
      const row = node("div");
      row.append(node("dt", t(label)), node("dd", value));
      list.append(row);
    }
    return list;
  };
  const link = (text, href) => {
    const a = node("a", t(text), "button");
    a.href = href;
    return a;
  };

  const english = () => document.documentElement.lang === "en",
    when = (ts) => U.when(ts * 1000),
    measured = (text = "{time}에 잰 값") =>
      t(text).replace("{time}", data.historical ? when(data.latest.ts) : U.clock(data.latest.ts * 1000));
  const duration = (s) =>
    s == null
      ? t("재지 못함")
      : s < 3600
        ? Math.round(s / 60) + (english() ? " min" : "분")
        : (s / 3600).toFixed(1).replace(".0", "") + (english() ? " h" : "시간");
  const plus = (a, b) => (a == null || b == null ? null : a + b);
  const over = (value, by) => (value == null ? null : value / by);
  const sum = (values) => (values.length && values.every((v) => Number.isFinite(v)) ? values.reduce((a, b) => a + b, 0) : null);
  const ratio = (used, whole) => (used == null || !(whole > 0) ? null : (100 * used) / whole);
  const flow = (received, sent, write) =>
    received == null || sent == null ? t("재지 못함") : t("받음") + " " + write(received) + ", " + t("보냄") + " " + write(sent);
  const disk = (read, written, write) =>
    read == null || written == null ? t("재지 못함") : t("읽음") + " " + write(read) + ", " + t("씀") + " " + write(written);
  const mean = (value, write) => (value == null ? t("재지 못함") : t("평균") + " " + write(value));
  const change = (bytes) =>
    bytes ? ", " + t(bytes > 0 ? "기간 중 {size} 늘어남" : "기간 중 {size} 줄어듦").replace("{size}", U.diskBytes(Math.abs(bytes))) : "";

  /* What can be looked at. `members`: it can be told apart inside a container that a lab shares.
     value: what the lines are ranked by, text: how it reads, peak: when it was highest and how high,
     point and write: the line over time. */
  const cores = (pct) => U.cores(over(pct, 100)),
    HIGHEST = "가장 많았던 때",
    FASTEST = "가장 빨랐던 때";
  const ITEMS = {
    gpu: {
      name: "GPU",
      members: true,
      value: (r) => r.gpu_busy,
      text: (r) => duration(r.gpu_busy),
      top: "GPU 메모리를 가장 많이 쓴 때",
      peak: (r) => [r.gpu_peak_ts, U.memoryMib(r.gpu_peak)],
      line: "GPU 메모리",
      about: "그래프는 GPU 메모리를 쓴 양입니다.",
      point: (p) => over(p.gpu, 1024),
      write: U.memory,
      note: "GPU 메모리를 잡고 있던 시간입니다. 계산을 쉬고 있던 시간도 들어갑니다.",
    },
    storage: {
      name: "저장 공간",
      members: true,
      value: (r) => r.storage_last,
      text: (r) => U.diskBytes(r.storage_last) + change(r.storage_change),
      top: "잰 때",
      peak: (r) => [r.storage_last_ts],
      point: (p) => over(p.storage, 1e9),
      write: U.disk,
      note: "몇 시간마다 잰 폴더 크기입니다.",
    },
    memory: {
      name: "메모리",
      members: true,
      value: (r) => r.memory_avg,
      text: (r) => mean(r.memory_avg, U.memoryBytes),
      top: HIGHEST,
      peak: (r) => [r.memory_peak_ts, U.memoryBytes(r.memory_peak)],
      point: (p) => over(p.memory, U.GIB),
      write: U.memory,
      note: "프로그램이 실제로 쓴 양의 평균입니다.",
    },
    cpu: {
      name: "CPU",
      value: (r) => r.cpu_avg,
      text: (r) => mean(r.cpu_avg, cores),
      top: HIGHEST,
      peak: (r) => [r.cpu_peak_ts, cores(r.cpu_peak)],
      point: (p) => over(p.cpu, 100),
      write: U.cores,
      note: "쓴 코어 수의 평균입니다. 스레드 하나를 1코어로 셉니다.",
    },
    network: {
      name: "네트워크",
      value: (r) => plus(r.rx, r.tx),
      text: (r) => flow(r.rx, r.tx, U.transfer),
      top: FASTEST,
      peak: (r) => [r.network_peak_ts, U.rate(r.network_peak)],
      point: (p) => p.network,
      write: U.rate,
      note: "컨테이너가 받고 보낸 양입니다.",
    },
    disk: {
      name: "디스크 읽기와 쓰기",
      value: (r) => plus(r.read, r.write),
      text: (r) => disk(r.read, r.write, U.transfer),
      top: FASTEST,
      peak: (r) => [r.io_peak_ts, U.rate(r.io_peak)],
      point: (p) => p.io,
      write: U.rate,
      note: "컨테이너가 디스크에서 읽고 쓴 양입니다.",
    },
  };
  // A lab's own disk is measured directly, so it is not the sum of its folders.
  const inLab = (l) => ({ ...l, storage_last: l.used_last, storage_last_ts: l.used_last_ts });

  /* The choices, kept in the address so that a page can be sent to somebody or opened again. */
  const asked = new URLSearchParams(location.search),
    range = el("monitor-window"),
    dates = [el("history-start"), el("history-end")],
    now = new Date(),
    today = new Date(+now - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  let data,
    query,
    late = false,
    timer,
    metric = Object.hasOwn(ITEMS, asked.get("metric")) ? asked.get("metric") : "gpu",
    lab = asked.get("lab") || "",
    opened = null;
  dates.forEach((box, i) => {
    box.max = today;
    box.value = asked.get(["start", "end"][i]) || today;
  });
  if (asked.has("start") && asked.has("end")) range.value = "custom";
  else if (["24", "2"].includes(asked.get("hours"))) range.value = asked.get("hours");
  function remember() {
    const kept = new URLSearchParams();
    if (range.value === "custom") {
      kept.set("start", dates[0].value);
      kept.set("end", dates[1].value);
    } else if (range.value !== "168") kept.set("hours", range.value);
    if (metric !== "gpu") kept.set("metric", metric);
    if (lab) kept.set("lab", lab);
    history.replaceState(null, "", location.pathname + (String(kept) && "?" + kept) + location.hash);
    window.orviaSyncLangLinks?.();
  }

  const titleOf = (id) => data.latest.disks.find((d) => d.lab === id)?.title || id;
  const accountsOf = (item) => data.usage.subjects.filter((r) => r.scope === "account" || (item.members && r.scope === "shared_member"));
  const periodText = () => when(data.usage.from_ts) + " ~ " + when(data.usage.to_ts);
  function showError(text) {
    el("monitor-error").textContent = text;
    el("monitor-error").hidden = !text;
  }

  let offered = "";
  function renderLabChoice() {
    const ids = [...new Set([...data.latest.disks, ...data.usage.labs].map((l) => l.lab))];
    if (!ids.includes(lab)) lab = "";
    if (offered !== ids.join()) {
      offered = ids.join();
      el("usage-lab").replaceChildren(
        ...["", ...ids].map((id) => {
          const choice = node("option", id ? titleOf(id) : t("모든 연구실"));
          choice.value = id;
          return choice;
        }),
      );
    }
    el("usage-lab").value = lab;
  }

  // The name is the button; console.js lets the whole line be pressed.
  const line = (text, id, user) => {
    const row = node("tr", "", "row-link"),
      name = node("button", text, "link-button");
    name.type = "button";
    name.dataset.key = id + "/" + (user || "");
    name.onclick = () => open(id, user);
    cell(row, "", name);
    return row;
  };
  function renderUsage() {
    const item = ITEMS[metric],
      { subjects, complete, labs: all } = data.usage,
      labs = all.filter((l) => !lab || l.lab === lab),
      rows = accountsOf(item).filter((r) => !lab || r.lab === lab),
      most = Math.max(...rows.map(item.value)),
      name = (r) => r.user + (rows.some((o) => o !== r && o.user === r.user) ? " (" + titleOf(r.lab) + ")" : "");
    // Older days have the figures of the whole server, but none of single accounts.
    el("usage-none").hidden = all.length > 0;
    for (const id of ["usage-items", "usage-csv", "usage-coverage", "usage-by-lab"]) el(id).hidden = !all.length;
    if (!all.length) el("server-trend").open = true;
    el("usage-body").querySelectorAll("[data-metric]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.metric === metric)));
    el("usage-csv").href = "/api/telemetry/usage.csv?" + query;
    el("usage-coverage").textContent = [
      periodText() + ".",
      t(item.note),
      complete ? "" : t("이 기간의 앞부분은 계정별 기록을 시작하기 전이라 빠져 있습니다."),
    ].join(" ");
    el("usage-reason").hidden = item.members || !subjects.some((r) => r.scope === "shared_member" && (!lab || r.lab === lab));

    el("usage-table").hidden = !rows.length;
    el("usage-top").textContent = t(item.top);
    const lines = rows
      .filter((r) => item.value(r) > 0)
      .sort((a, b) => item.value(b) - item.value(a))
      .map((r) => {
        const row = line(r.user, r.lab, r.user),
          [ts, peak] = item.peak(r);
        cell(row, "연구실", node("span", titleOf(r.lab)));
        cell(row, "사용량", withBar(item.text(r), ratio(item.value(r), most), "사용량"));
        cell(row, item.top, node("span", ts ? [peak, when(ts)].filter(Boolean).join(", ") : t("재지 못함")));
        return row;
      });
    for (const [label, group] of [
      ["쓰지 않음", rows.filter((r) => item.value(r) === 0)],
      ["재지 못함", rows.filter((r) => item.value(r) == null)],
    ]) {
      if (!group.length) continue;
      const row = node("tr"),
        names = node("td", t(label) + ": " + group.map(name).join(", "), "note");
      names.colSpan = 4;
      row.append(names);
      lines.push(row);
    }
    el("usage-rows").replaceChildren(...lines);

    const totals = labs.map(inLab).sort((a, b) => (item.value(b) ?? -1) - (item.value(a) ?? -1)),
      top = Math.max(...totals.map(item.value));
    el("usage-labs-note").hidden = metric !== "gpu";
    el("usage-labs").replaceChildren(
      ...totals.map((l) => {
        const row = line(titleOf(l.lab), l.lab),
          gpus = data.latest.disks.find((d) => d.lab === l.lab)?.gpu_indices || [],
          value = item.value(l),
          stored = metric === "storage" && value != null;
        cell(row, "GPU 배정", node("span", gpus.length ? "GPU " + gpus.join(", ") : t("배정된 GPU 없음")));
        cell(
          row,
          "사용량",
          stored
            ? withBar(U.diskPair(over(value, 1e9), over(l.capacity, 1e9)) + change(l.storage_change), ratio(value, l.capacity), "사용량", true)
            : value
              ? withBar(item.text(l), ratio(value, top), "사용량")
              : node("span", t(value === 0 ? "쓰지 않음" : "재지 못함")),
        );
        return row;
      }),
    );
  }

  /* One item over the period: its name, one figure, a word about it and the line. */
  function drawLine(name, figure, note, points, { label = name, write, ...more }) {
    const box = node("div", "", "trend");
    box.append(node("h3", t(name)), node("strong", figure, "figure"), node("p", note, "note"));
    V.chart(box, points, { label: t(label), format: write, ...more });
    return box;
  }
  function renderServer() {
    const d = data.latest,
      gib = (bytes) => over(bytes, U.GIB),
      gpu = sum(d.gpus.map((g) => g.util)),
      series = (value) => data.history.map((p) => ({ ts: p.ts, value: value(p) })),
      // Older archived points only have the network per account.
      side = (p, key) => p[key] ?? sum(p.accounts.map((a) => a[key]).filter((v) => v != null)),
      network = series((p) => plus(side(p, "rx"), side(p, "tx")));
    el("overview-time").textContent = measured("큰 숫자는 {time}에 잰 값입니다.");
    el("monitor-overview").replaceChildren(
      drawLine("GPU 평균 사용률", U.percent(over(gpu, d.gpus.length)),
        t("GPU 메모리") + " " + U.memoryPair(sum(d.gpus.map((g) => g.used / 1024)), sum(d.gpus.map((g) => g.total / 1024))),
        series((p) => p.gpu), { write: U.percent, max: 100 }),
      drawLine("CPU 사용률", U.percent(d.cpu_util), U.coresPair(d.cpu_util == null ? null : (d.cpu_util * d.cpu_count) / 100, d.cpu_count),
        series((p) => p.cpu_util), { write: U.percent, max: 100 }),
      drawLine("메모리", U.percent(ratio(d.memory_used, d.memory_total)), U.memoryPair(gib(d.memory_used), gib(d.memory_total)),
        series((p) => gib(p.memory)), { write: U.memory, max: gib(d.memory_total) }),
      drawLine("네트워크", U.rate(network.filter((p) => p.value != null).pop()?.value), t("모든 컨테이너가 받고 보낸 양을 더한 값"), network, { write: U.rate }),
    );
  }
  function renderHardware() {
    const table = (heads, rows) => {
      const box = node("table", "", "stack-phone"),
        head = node("thead"),
        titles = node("tr"),
        list = node("tbody");
      heads.forEach((h) => titles.append(node("th", t(h))));
      head.append(titles);
      rows.forEach((values) => {
        const row = node("tr");
        values.forEach((value, i) => cell(row, i ? heads[i] : "", typeof value === "string" ? node("span", value) : value));
        list.append(row);
      });
      box.append(head, list);
      return box;
    };
    const known = (value, unit) => (value == null ? t("재지 못함") : Math.round(value) + " " + unit);
    el("hardware").replaceChildren(
      node("p", measured(), "note"),
      table(
        ["GPU", "사용률", "GPU 메모리", "온도", "쓰는 전력"],
        data.latest.gpus.map((g) => [
          "GPU " + g.index,
          U.percent(g.util),
          U.memoryPair(over(g.used, 1024), over(g.total, 1024)),
          g.temperature >= 85 ? P.state("is-warn", known(g.temperature, "°C")) : known(g.temperature, "°C"),
          known(g.power, "W"),
        ]),
      ),
      node("h3", t("연구실 디스크")),
      table(
        ["연구실", "쓰는 양"],
        data.latest.disks.map((s) => [s.title, s.mounted === false ? P.state("is-bad", "연결 끊김") : U.diskPair(over(s.used, 1e9), over(s.capacity, 1e9))]),
      ),
    );
  }

  function render() {
    el("usage-body").hidden = !data.latest;
    if (!data.latest) {
      showError(t("선택한 기간에 기록이 없습니다."));
      if (el("monitor-detail").open) el("monitor-detail").close();
      return;
    }
    late = !data.historical && Date.now() / 1000 - data.latest.ts > 180;
    if (!data.historical) window.orviaSeen?.(data.latest.ts * 1000);
    showError(late ? t("3분 넘게 새 값이 오지 않았습니다. 마지막 값을 보여 줍니다.") : "");
    const back = P.place(document.body),
      days = (n) => n + (english() ? " days" : "일");
    renderLabChoice();
    renderUsage();
    renderServer();
    renderHardware();
    el("kept-raw").textContent = days(data.settings.raw_days);
    el("kept-all").textContent = days(data.settings.archive_days);
    // Work whose account is unknown is listed only when there is any.
    el("gpu-attribution").replaceChildren();
    if (!late && data.latest.gpu_attribution?.unassigned?.length)
      G.renderUnassigned(el("gpu-attribution"), data.latest.gpu_attribution, { translate: t });
    back();
    if (el("monitor-detail").open) renderOpened();
  }

  /* The window of one account, or of a whole lab when no account is named. */
  let backToOpener = null,
    drawing = 0;
  function open(id, user) {
    opened = { id, user };
    backToOpener = P.place(document.body);
    el("detail-title").textContent = user || titleOf(id);
    el("detail-body").replaceChildren(node("p", t("불러오는 중입니다.")));
    el("monitor-detail").showModal();
    renderOpened();
  }
  async function renderOpened() {
    const { id, user } = opened,
      mine = ++drawing,
      parts = [];
    let trend = null;
    try {
      const r = await fetch("/api/telemetry/trend?" + query + "&" + new URLSearchParams(user ? { lab: id, user } : { lab: id }));
      if (r.ok) trend = await r.json();
    } catch (_) {
      /* said below */
    }
    if (mine !== drawing) return;
    const inside = data.usage.subjects.filter((r) => r.lab === id),
      found = data.usage.labs.find((l) => l.lab === id),
      // The highest values of a whole lab are known only where all its accounts share one container.
      whole = inside.every((r) => r.scope !== "account") && inside.find((r) => r.scope === "shared_container"),
      row = user ? inside.find((r) => r.user === user) : found && { ...whole, ...inLab(found) },
      member = row?.scope === "shared_member",
      items = Object.keys(ITEMS)
        .filter((key) => !member || ITEMS[key].members)
        .sort((a, b) => (b === metric) - (a === metric))
        .map((key) => ITEMS[key]);
    parts.push(node("p", (user ? titleOf(id) + ", " : "") + periodText(), "note"));
    if (!trend || !row) parts.push(node("p", t(trend ? "이 기간에는 잰 값이 없습니다." : "기록을 불러오지 못했습니다.")));
    else {
      const grid = node("div", "", "trend-grid"),
        net = (data.network_usage || []).find((x) => x.lab === id && x.user === user),
        lost = net ? net.errors + net.drops : 0;
      for (const item of items) {
        const [ts, peak] = item.peak(row),
          points = trend.points.map((p) => ({ ts: p.ts, value: item.point(p) })),
          about = [
            ts ? t(item.top) + ": " + [peak, when(ts)].filter(Boolean).join(", ") + "." : "",
            item === ITEMS.network && lost ? t("오류와 버려진 조각") + ": " + lost + "." : "",
            t(item.about),
          ];
        grid.append(
          drawLine(item.name, item.text(row), about.filter(Boolean).join(" "),
            // Folders are measured only now and then: join what there is instead of showing dots.
            item === ITEMS.storage ? points.filter((p) => p.value != null) : points,
            { label: item.line, write: item.write, from: data.usage.from_ts, to: data.usage.to_ts }),
        );
      }
      parts.push(grid, node("p", t("그래프의 점 하나는 {time} 평균입니다.").replace("{time}", duration(trend.step)), "note"));
      if (member) parts.push(node("p", t("컨테이너 하나를 함께 쓰므로 CPU, 네트워크, 디스크 읽기와 쓰기는 연구실 합계만 잴 수 있습니다.")));
    }
    parts.push(...(user ? accountNow(id, user) : [labLinks(id)]));
    const back = P.place(el("detail-body"));
    V.hide();
    el("detail-body").replaceChildren(...parts);
    back();
  }
  function accountNow(id, user) {
    const a = data.latest.accounts.find((x) => x.lab === id && x.user === user),
      about = "/labs/" + encodeURIComponent(id),
      links = node("p", "", "form-actions");
    if (!a) return []; // The account is gone; what it used is still in the record.
    links.append(link("계정 관리", about + "/accounts#account-" + encodeURIComponent(user)), link("폴더별 용량", about + "/files"));
    if (data.historical || late) return [links];
    const gpus = (a.gpu_usage || []).map((g) => [
        "GPU " + g.index,
        G.describe(g, t) + (g.status === "partial" ? ". " + t("재지 못한 작업이 있어 실제보다 적을 수 있습니다.") : ""),
      ]);
    return [
      node("h3", t("지금 쓰는 양")),
      facts([
        ["상태", t(a.running ? "실행 중" : "꺼져 있음")],
        ...(gpus.length ? gpus : [["GPU", t(Array.isArray(a.gpu_usage) ? "배정된 GPU 없음" : "재지 못함")]]),
        ["메모리", U.memoryBytes(a.memory_used ?? U.dockerBytes(a.memory)[0])],
        ...(a.scope === "shared_container"
          ? []
          : [
              ["CPU", cores(a.cpu)],
              ["네트워크", flow(a.rates?.rx, a.rates?.tx, U.rate)],
              ["실행 중인 프로그램", (a.processes || []).map((p) => p.name + " " + p.count).join(", ") || t("없습니다.")],
            ]),
      ]),
      node("p", measured(), "note"),
      links,
    ];
  }
  function labLinks(id) {
    const links = node("p", "", "form-actions"),
      days = range.value === "custom" ? "days=custom&start=" + dates[0].value + "&end=" + dates[1].value + "&" : "";
    if (data.latest.disks.some((d) => d.lab === id))
      links.append(
        link("연구실 보기", "/labs/" + encodeURIComponent(id)),
        link("컨테이너 보기", "/containers/" + encodeURIComponent(id)),
        link("서버 알림 보기", "/records/alerts?" + days + "lab=" + encodeURIComponent(id)),
      );
    return links;
  }
  el("detail-close").onclick = () => el("monitor-detail").close();
  el("monitor-detail").addEventListener("close", () => {
    drawing++;
    V.hide();
    backToOpener?.();
  });

  function schedule() {
    clearTimeout(timer);
    if (range.value === "custom") return;
    timer = setTimeout(() => (document.hidden ? schedule() : load()), range.value === "2" ? 60000 : 300000);
  }
  let loadSequence = 0;
  async function load() {
    const sequence = ++loadSequence;
    try {
      let period = "hours=" + range.value;
      if (range.value === "custom") {
        const [start, end] = dates.map((box) => new Date(box.value + "T00:00:00"));
        end.setDate(end.getDate() + 1);
        if (!Number.isFinite(+start) || !Number.isFinite(+end) || end <= start || end - start > 31 * 86400000)
          throw Error(t("날짜 범위는 최대 31일입니다."));
        period = "start=" + Math.floor(+start / 1000) + "&end=" + Math.floor(+end / 1000);
      }
      const r = await fetch("/api/telemetry?" + period).catch(() => null);
      if (!r?.ok) throw Error(t("기록을 불러오지 못했습니다."));
      const next = await r.json();
      if (sequence !== loadSequence) return;
      const first = !data;
      data = next;
      query = period;
      render();
      remember();
      if (first) goToPart();
    } catch (e) {
      if (sequence !== loadSequence) return;
      showError(e.message);
      if (!data) el("usage-body").hidden = true;
    } finally {
      schedule();
    }
  }
  // The start page links to one part of this page, which is only there once it is drawn.
  function goToPart() {
    const part = location.hash && el(location.hash.slice(1));
    if (!part) return;
    if (part.tagName === "DETAILS") part.open = true;
    part.scrollIntoView();
  }

  range.onchange = load;
  el("history-range").onsubmit = (e) => {
    e.preventDefault();
    load();
  };
  const redraw = () => {
    if (!data?.latest) return;
    renderUsage();
    remember();
  };
  el("usage-lab").onchange = () => {
    lab = el("usage-lab").value;
    redraw();
  };
  el("usage-body")
    .querySelectorAll("[data-metric]")
    .forEach((b) => {
      b.onclick = () => {
        metric = b.dataset.metric;
        redraw();
      };
    });

  el("retention-open").onclick = () => {
    el("raw-days").value = data?.settings?.raw_days || 7;
    el("archive-days").value = data?.settings?.archive_days || 90;
    el("retention-result").textContent = "";
    el("retention-dialog").showModal();
  };
  el("retention-close").onclick = () => el("retention-dialog").close();
  el("retention-form").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const r = await fetch("/api/telemetry/retention", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": el("retention-form").elements.csrf.value },
        body: JSON.stringify({ raw_days: Number(el("raw-days").value), archive_days: Number(el("archive-days").value) }),
      }).catch(() => null);
      if (!r?.ok) throw Error(t("저장 실패"));
      data.settings = await r.json();
      render();
      el("retention-result").textContent = t("저장되었습니다. 다음 수집부터 적용됩니다.");
    } catch (e) {
      el("retention-result").textContent = e.message;
    }
  };
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && range.value !== "custom") load();
  });
  load();
})();
