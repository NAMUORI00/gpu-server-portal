/* 기록 > 사용량: how much each lab and its accounts used over a period, the most first.
   A line opens how that went over the same period.
   기록 > 장치 상태: the GPUs and disks as they are now, and who uses them. */
(async () => {
  const el = (id) => document.getElementById(id),
    devices = el("records-view").dataset.view === "state";
  // Addresses from before the devices had their own page.
  if (!devices && ["#server-state", "#gpu-attribution"].includes(location.hash)) {
    location.replace("/records/state" + location.hash);
    return;
  }
  const messages = await window.orviaTrReady,
    t = (s) => messages[s] || s,
    fill = (text, values) => t(text).replace(/\{(\w+)\}/g, (_, key) => values[key]),
    U = window.OrviaUnits,
    P = window.OrviaParts,
    V = window.OrviaViz,
    G = window.OrviaGpuUsage;
  let data,
    query,
    late = false,
    timer;

  /* ---------- small pieces ---------- */
  const node = (tag, text, cls) => {
    const n = document.createElement(tag);
    n.textContent = text ?? "";
    if (cls) n.className = cls;
    return n;
  };
  const box = (tag, cls, ...content) => {
    const n = node(tag, "", cls);
    n.append(...content);
    return n;
  };
  // The name of an account or a container stays as it is in every language.
  const own = (name) => {
    const n = node("span", name);
    n.translate = false;
    return n;
  };
  const quiet = (word) => node("span", t(word), "note");
  const title = (picture, name) => box("h3", "with-icon", P.icon(picture), node("span", t(name)));
  const facts = (rows, more = "") =>
    box("dl", "facts" + more, ...rows.map(([label, value]) => box("div", "", node("dt", t(label)), box("dd", "", value))));
  const links = (rows) =>
    box(
      "ul",
      "link-list",
      ...rows.map(([picture, name, href]) => {
        const a = box("a", "", P.icon(picture), node("span", t(name)));
        a.href = href;
        return box("li", "", a);
      }),
    );
  // An amount and below it how full that is.
  const withBar = (text, pct, label, full) => box("span", "with-bar", node("span", text, "nowrap"), P.bar(pct ?? 0, label, full));

  const when = (ts) => U.when(ts * 1000),
    asOf = () => fill("{time} 기준", { time: data.historical ? when(data.latest.ts) : U.clock(data.latest.ts * 1000) });
  const plus = (a, b) => (a == null || b == null ? null : a + b);
  const over = (value, by) => (value == null ? null : value / by);
  const sum = (values) => (values.length && values.every((v) => Number.isFinite(v)) ? values.reduce((a, b) => a + b, 0) : null);
  const ratio = (used, whole) => (used == null || !(whole > 0) ? null : (100 * used) / whole);
  const cores = (pct) => U.cores(over(pct, 100));
  // Hours, so that one unit runs through the table; minutes only for less than one.
  const duration = (s) =>
    s > 0 && s < 3570
      ? fill("{n}분", { n: Math.max(1, Math.round(s / 60)) })
      : fill("{n}시간", { n: (s < 35820 ? Math.round(s / 360) / 10 : Math.round(s / 3600)).toLocaleString("en-US") });
  // Less than the smallest amount on the page is no change.
  const change = (bytes) => (Math.abs(bytes) < 5e7 ? "0 GB" : (bytes > 0 ? "+" : "-") + U.diskBytes(Math.abs(bytes)));
  function showError(text) {
    el("monitor-error-text").textContent = text;
    el("monitor-error").hidden = !text;
  }

  /* ---------- 사용량 ---------- */
  /* What can be looked at. members: it can be told apart inside a container that a lab shares.
     columns: name, value, how it is written, and a shorter name where that of the item stands above it;
     the lines are sorted by the first one, which has the bar.
     both: what that one is made of, told in the window only.
     peak: where the most of one minute and its time are found. point and write: the line over time. */
  const PEAK_TIME = "최대 사용 시각",
    FASTEST_TIME = "최고 속도 시각",
    // Where nothing was used there is no time of the most.
    at = (key) => (r) => (r[key + "_peak"] ? r[key + "_peak_ts"] : null),
    // What is missing in the values of an account, by the item.
    MISSING = {
      network: ["network_partly", "이 기간에는 계정별로 재지 못한 때가 있습니다."],
      storage: ["storage_partly", "일부 폴더를 재지 못해 계정별 크기가 실제보다 작을 수 있습니다."],
    },
    missing = (key, rows) => key in MISSING && rows.some((r) => r[MISSING[key][0]]) && MISSING[key][1];
  const ITEMS = {
    gpu: {
      name: "GPU 메모리",
      icon: "gpu",
      members: true,
      columns: [
        ["사용 시간", (r) => r.gpu_busy, duration],
        ["최대 GPU 메모리", (r) => r.gpu_peak, U.memoryMib, "최대 사용량"],
        [PEAK_TIME, at("gpu"), when],
      ],
      peak: "gpu",
      point: (p) => over(p.gpu, 1024),
      write: U.memory,
      note: "GPU 메모리를 잡고 있던 시간이며 계산을 쉰 시간도 들어갑니다. 연구실은 계정별 시간의 합입니다.",
    },
    storage: {
      name: "디스크",
      icon: "disk",
      members: true,
      columns: [
        ["사용량", (r) => r.storage_last, U.diskBytes],
        ["기간 중 증감", (r) => r.storage_change, change],
        ["측정 시각", (r) => r.storage_last_ts, when],
      ],
      point: (p) => over(p.storage, 1e9),
      write: U.disk,
      note: "연구실은 디스크 전체, 계정은 개인 폴더의 크기입니다.",
    },
    memory: {
      name: "메모리",
      icon: "memory",
      members: true,
      columns: [
        ["평균 사용량", (r) => r.memory_avg, U.memoryBytes],
        ["최대 사용량", (r) => r.memory_peak, U.memoryBytes],
        [PEAK_TIME, at("memory"), when],
      ],
      peak: "memory",
      point: (p) => over(p.memory, U.GIB),
      write: U.memory,
    },
    cpu: {
      name: "CPU",
      icon: "cpu",
      columns: [
        ["평균 사용량", (r) => r.cpu_avg, cores],
        ["최대 사용량", (r) => r.cpu_peak, cores],
        [PEAK_TIME, at("cpu"), when],
      ],
      peak: "cpu",
      point: (p) => over(p.cpu, 100),
      write: U.cores,
    },
    network: {
      name: "네트워크",
      icon: "network",
      members: true,
      columns: [
        ["전송량", (r) => plus(r.rx, r.tx), U.transfer],
        ["최고 속도", (r) => r.network_peak, U.rate],
        [FASTEST_TIME, at("network"), when],
      ],
      both: [
        ["받음", (r) => r.rx, U.transfer],
        ["보냄", (r) => r.tx, U.transfer],
      ],
      peak: "network",
      point: (p) => p.network,
      write: U.rate,
      note: "전송량은 받은 양과 보낸 양의 합이고, 최고 속도는 1분 평균 가운데 가장 높은 값입니다.",
    },
    disk: {
      name: "디스크 입출력",
      icon: "io",
      columns: [
        ["입출력량", (r) => plus(r.read, r.write), U.transfer],
        ["최고 속도", (r) => r.io_peak, U.rate],
        [FASTEST_TIME, at("io"), when],
      ],
      both: [
        ["읽기", (r) => r.read, U.transfer],
        ["쓰기", (r) => r.write, U.transfer],
      ],
      peak: "io",
      point: (p) => p.io,
      write: U.rate,
      note: "입출력량은 읽은 양과 쓴 양의 합이고, 최고 속도는 1분 평균 가운데 가장 높은 값입니다.",
    },
  };
  // One figure of a lab or an account. The disk of a lab is told together with its size.
  const figure = (item, [, read, write], row) =>
    read(row) == null
      ? null
      : item === ITEMS.storage && read === item.columns[0][1] && !row.user && row.capacity
        ? U.diskPair(read(row) / 1e9, row.capacity / 1e9)
        : write(read(row));

  /* The choices, kept in the address so that a page can be sent to somebody or opened again. */
  const PERIODS = { 168: "최근 7일", 24: "최근 24시간", 2: "최근 2시간" };
  const asked = new URLSearchParams(location.search),
    range = devices ? { value: "2" } : el("monitor-window"),
    dates = devices ? [] : [el("history-start"), el("history-end")],
    unfolded = new Set();
  let metric = Object.hasOwn(ITEMS, asked.get("metric")) ? asked.get("metric") : "gpu",
    lab = asked.get("lab") || "",
    opened = null;
  function remember() {
    const chosen = new URLSearchParams();
    if (range.value === "custom") {
      chosen.set("start", dates[0].value);
      chosen.set("end", dates[1].value);
    } else if (range.value !== "168") chosen.set("hours", range.value);
    if (metric !== "gpu") chosen.set("metric", metric);
    if (lab) chosen.set("lab", lab);
    history.replaceState(null, "", location.pathname + (String(chosen) && "?" + chosen) + location.hash);
    window.orviaSyncLangLinks?.();
    offerReset();
  }
  // The way back to all labs of the last days. Where nothing was found it stands there instead.
  function offerReset() {
    el("usage-reset").hidden = (range.value === "168" && !lab) || !el("usage-none").hidden;
    el("usage-reset").href = "/records" + (metric === "gpu" ? "" : "?metric=" + metric);
  }

  const titleOf = (id) => data.latest.disks.find((d) => d.lab === id)?.title || id;
  // The line of a whole lab. Its own disk is measured directly, so it is not the sum of its folders.
  const ofLab = (l) => ({ ...l, user: "", storage_last: l.used_last, storage_last_ts: l.used_last_ts });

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

  // One lab or account. The name is the button; console.js lets the whole line be pressed.
  function usageLine(item, row, highest) {
    const [first, ...rest] = item.columns,
      value = first[1](row),
      // Folders are drawn as a part of the disk they lie on, everything else against the largest value.
      size = item === ITEMS.storage && data.usage.labs.find((l) => l.lab === row.lab).capacity,
      bar = value == null ? "" : P.bar(ratio(value, size || highest), first[0], Boolean(size) && !row.user),
      name = box("button", "link-button", row.user ? own(row.user) : P.labName(titleOf(row.lab)));
    name.type = "button";
    name.dataset.key = row.lab + "/" + row.user;
    name.onclick = () => open(row.lab, row.user);
    if (bar && !size) bar.className += " is-bare";
    // On a phone the second figure stands below the bar with its name and, being a highest value, with its time.
    const [second, third] = rest.map((column) => figure(item, column, row)),
      none = () => (row.user ? quiet("재지 못함") : "");
    return box(
      "tr",
      "row-link" + (row.user ? "" : " is-lab"),
      box("td", "cell-title", name),
      box("td", "usage-bar", bar),
      box("td", "num usage-amount", figure(item, first, row) ?? quiet("재지 못함")),
      box("td", "num usage-more", node("span", t(rest[0][0]), "cell-label"), second ?? none(), item.peak && third ? node("span", ", " + third, "on-phone") : ""),
      box("td", "num usage-when", third ?? none()),
      box("td", "cell-go", P.icon("next")),
    );
  }
  // One cell over the whole width, below the accounts of a lab.
  function usageRest(item, ...content) {
    const td = box("td", "note", ...content);
    td.colSpan = item.columns.length + 3;
    return box("tr", "usage-rest", td);
  }
  function unfold(key, words, n) {
    const isOpen = unfolded.has(key),
      button = box("button", "link-button", node("span", isOpen ? t("접기") : fill(words, { n })), P.icon("down", isOpen ? "is-up" : ""));
    button.type = "button";
    button.dataset.key = key;
    button.setAttribute("aria-expanded", String(isOpen));
    button.onclick = () => {
      if (isOpen) unfolded.delete(key);
      else unfolded.add(key);
      const back = P.place(el("usage-rows"));
      renderUsage();
      back();
    };
    return button;
  }
  function renderUsage() {
    const item = ITEMS[metric],
      value = item.columns[0][1],
      { subjects, labs: all, complete } = data.usage,
      most = (a, b) => (value(b) ?? -1) - (value(a) ?? -1),
      labs = all.filter((l) => !lab || l.lab === lab).map(ofLab).sort(most),
      accounts = labs.map((l) =>
        subjects.filter((r) => r.lab === l.lab && (r.scope === "account" || (item.members && r.scope === "shared_member"))).sort(most),
      ),
      highest = Math.max(...[...labs, ...accounts.flat()].map(value)),
      lines = [];
    // Of a long row of accounts only the first are shown, until the rest is asked for or only this lab is.
    const some = (rows, first, key, words) => {
      const long = rows.length > first + 1 && !lab;
      return { shown: long && !unfolded.has(key) ? rows.slice(0, first) : rows, more: long ? [unfold(key, words, rows.length - first)] : [] };
    };
    labs.forEach((l, i) => {
      const used = some(accounts[i].filter((r) => value(r) > 0), 5, l.lab + "/used", "외 {n}개 계정");
      lines.push(usageLine(item, l, highest), ...used.shown.map((r) => usageLine(item, r, highest)));
      if (used.more.length) lines.push(usageRest(item, ...used.more));
      // Measured and nothing used is not the same as not measured, for the whole period or for most of it. Every account is named once.
      const unknown = (r) => value(r) == null || (value(r) === 0 && item === ITEMS.network && r.network_missed > r.network_s);
      for (const [word, is] of [
        ["사용 없음", (r) => value(r) === 0 && !unknown(r)],
        ["재지 못함", unknown],
      ]) {
        const rest = some(accounts[i].filter(is), 10, l.lab + "/" + word, "외 {n}개");
        if (rest.shown.length) lines.push(usageRest(item, node("span", t(word) + ": "), own(rest.shown.map((r) => r.user).join(", ") + " "), ...rest.more));
      }
    });
    const head = (text, cls, span = 1) => {
      const th = node("th", text && t(text), cls);
      th.colSpan = span;
      return th;
    };
    el("usage-head").replaceChildren(
      head("이름"),
      head(item.columns[0][0], "num", 2),
      ...item.columns.slice(1).map(([label]) => head(label, "num")),
      head("", "cell-go"),
    );
    el("usage-rows").replaceChildren(...lines);
    el("usage-item").value = metric;
    const shown = subjects.filter((r) => !lab || r.lab === lab),
      members = shown.filter((r) => r.scope === "shared_member");
    el("usage-note").textContent = [
      item.note,
      item === ITEMS.network && members.length && "시스템이 쓴 양과 아주 짧은 연결은 계정별 값에 들어가지 않습니다.",
      missing(metric, shown),
      !item.members && members.length && "컨테이너 하나를 함께 쓰는 연구실은 계정별로 잴 수 없어 연구실 합계만 보여 줍니다.",
      !complete && "이 기간의 앞부분은 계정별 기록을 시작하기 전이라 빠져 있습니다.",
    ]
      .filter(Boolean)
      .map(t)
      .join(" ");
    el("usage-note").hidden = !el("usage-note").textContent;
    el("usage-csv").href = "/api/telemetry/usage.csv?" + query;
  }

  function renderServer() {
    const d = data.latest,
      gib = (bytes) => over(bytes, U.GIB),
      series = (value) => data.history.map((p) => ({ ts: p.ts, value: value(p) })),
      // Older archived points only have the network per account.
      side = (p, key) => p[key] ?? sum(p.accounts.map((a) => a[key]).filter((v) => v != null)),
      network = series((p) => plus(side(p, "rx"), side(p, "tx"))),
      line = (picture, name, now, points, more) => {
        const part = box("div", "trend", box("div", "trend-head", title(picture, name), node("strong", now)));
        V.chart(part, points, { label: t(name), ...more });
        return part;
      };
    el("overview-time").textContent = asOf();
    el("monitor-overview").replaceChildren(
      line("gpu", "GPU 사용률", U.percent(over(sum(d.gpus.map((g) => g.util)), d.gpus.length)), series((p) => p.gpu), { format: U.percent, max: 100 }),
      line("cpu", "CPU 사용률", U.percent(d.cpu_util), series((p) => p.cpu_util), { format: U.percent, max: 100 }),
      line("memory", "메모리", U.memoryPair(gib(d.memory_used), gib(d.memory_total)), series((p) => gib(p.memory)), {
        format: U.memory,
        max: gib(d.memory_total),
      }),
      line("network", "네트워크", U.rate(network.filter((p) => p.value != null).pop()?.value), network, { format: U.rate }),
    );
  }

  /* The window of one account, or of a whole lab when no account is named. */
  let backToOpener = null,
    drawing = 0;
  const day = (text) =>
      new Date(text + "T00:00:00").toLocaleDateString(document.documentElement.lang === "en" ? "en-US" : "ko-KR", { month: "short", day: "numeric" }),
    periodText = () => (range.value === "custom" ? [...new Set(dates.map((at) => day(at.value)))].join(" ~ ") : t(PERIODS[range.value]));
  function open(id, user) {
    opened = { id, user };
    backToOpener = P.place(document.body);
    el("detail-title").replaceChildren(user ? own(user) : P.labName(titleOf(id)));
    el("detail-body").replaceChildren(node("p", t("불러오는 중입니다."), "note"));
    el("monitor-detail").showModal();
    renderOpened();
  }
  async function renderOpened() {
    const { id, user } = opened,
      mine = ++drawing,
      found = data.usage.labs.find((l) => l.lab === id),
      row = user ? data.usage.subjects.find((r) => r.lab === id && r.user === user) : found && ofLab(found),
      member = Boolean(user) && row?.scope === "shared_member",
      parts = [box("p", "meta-line", ...(user ? [P.labName(titleOf(id))] : []), node("span", periodText()))];
    let trend = null;
    try {
      const r = await fetch("/api/telemetry/trend?" + query + "&" + new URLSearchParams(user ? { lab: id, user } : { lab: id }));
      if (r.ok) trend = await r.json();
    } catch (_) {
      /* said below */
    }
    if (mine !== drawing) return;
    if (!trend || !row) parts.push(node("p", t(trend ? "이 기간에는 잰 값이 없습니다." : "기록을 불러오지 못했습니다."), "note"));
    else {
      const net = (data.network_usage || []).find((x) => x.lab === id && x.user === user),
        lost = net ? net.errors + net.drops : 0;
      // The item chosen on the page comes first.
      for (const key of Object.keys(ITEMS).sort((a, b) => (b === metric) - (a === metric))) {
        const item = ITEMS[key];
        if (member && !item.members) continue;
        const points = trend.points.map((p) => ({ ts: p.ts, value: item.point(p) })),
          [first, ...rest] = item.columns,
          known = [first, ...(item.both || []), ...rest].map((column) => [column[3] || column[0], figure(item, column, row)]).filter(([, text], i) => !i || text != null),
          peak = { ts: at(item.peak)(row), value: item.point({ [item.peak]: row[item.peak + "_peak"] }) },
          part = box("section", "trend", title(item.icon, item.name));
        if (item === ITEMS.network && lost) known.push(["오류와 버려진 조각", String(lost)]);
        part.append(facts(known.map(([label, text]) => [label, text ?? t("재지 못함")]), " is-inline"));
        if (missing(key, [row])) part.append(node("p", t(missing(key, [row])), "note"));
        // Folders are measured only now and then: join what there is instead of showing dots.
        V.chart(part, item === ITEMS.storage ? points.filter((p) => p.value != null) : points, {
          label: t(item.name),
          format: item.write,
          from: data.usage.from_ts,
          to: data.usage.to_ts,
          peak: peak.ts ? peak : null,
        });
        parts.push(part);
      }
      parts.push(
        node(
          "p",
          [
            fill("그래프는 {time} 평균이고, 점은 1분 평균이 가장 높았던 때입니다.", { time: duration(trend.step) }),
            member && t("CPU와 디스크 입출력은 컨테이너 전체로만 잴 수 있습니다."),
          ]
            .filter(Boolean)
            .join(" "),
          "note",
        ),
      );
    }
    parts.push(...(user ? accountNow(id, user) : labLinks(id)));
    const back = P.place(el("detail-body"));
    V.hide();
    el("detail-body").replaceChildren(...parts);
    back();
  }
  function accountNow(id, user) {
    const a = data.latest.accounts.find((x) => x.lab === id && x.user === user),
      about = "/labs/" + encodeURIComponent(id);
    if (!a) return []; // The account is gone; what it used is still in the record.
    const more = links([
      ["person", "계정 관리", about + "/accounts#account-" + encodeURIComponent(user)],
      ["folder", "폴더별 용량", about + "/files"],
    ]);
    if (data.historical || late) return [more];
    const gpus = (a.gpu_usage || []).map((g) => {
      const value = box("span", "", ...G.describe(g, t).split(", ").flatMap((text, i) => [...(i ? [", "] : []), node("span", text, "nowrap")]));
      if (g.status === "partial") value.append(node("p", t("재지 못한 작업이 있어 실제보다 적을 수 있습니다."), "note"));
      return ["GPU " + g.index, value];
    });
    // What is off uses nothing.
    const rates = a.running ? a.rates || a.sockets?.rates : { rx: 0, tx: 0 };
    return [
      box(
        "section",
        "section",
        box("div", "section-head", node("h3", t("현재")), node("p", asOf(), "note")),
        facts([
          ["상태", P.state(a.running ? "is-ok" : "is-warn", a.running ? "실행 중" : "꺼져 있음")],
          ...(gpus.length ? gpus : [["GPU", t(Array.isArray(a.gpu_usage) ? "배정된 GPU 없음" : "재지 못함")]]),
          ["메모리", U.memoryBytes(a.running ? (a.memory_used ?? U.dockerBytes(a.memory)[0]) : 0)],
          ["네트워크", rates ? t("받음") + " " + U.rate(rates.rx) + ", " + t("보냄") + " " + U.rate(rates.tx) : t("재지 못함")],
          ...(a.scope === "shared_container"
            ? []
            : [
                ["CPU", cores(a.running ? a.cpu : 0)],
                ["실행 중인 프로그램", own((a.processes || []).map((p) => p.name + " " + p.count).join(", ") || t("없음"))],
              ]),
        ]),
      ),
      more,
    ];
  }
  function labLinks(id) {
    const days = range.value === "custom" ? "days=custom&start=" + dates[0].value + "&end=" + dates[1].value + "&" : "";
    if (!data.latest.disks.some((d) => d.lab === id)) return [];
    return [
      links([
        ["lab", "연구실", "/labs/" + encodeURIComponent(id)],
        ["container", "컨테이너", "/containers/" + encodeURIComponent(id)],
        ["bell", "서버 알림", "/records/alerts?" + days + "lab=" + encodeURIComponent(id)],
      ]),
    ];
  }

  /* ---------- 장치 상태 ---------- */
  function renderDevices() {
    const d = data.latest,
      gb = (mib) => over(mib, 1024),
      known = (value, unit) => (value == null ? t("재지 못함") : Math.round(value) + " " + unit),
      // A phone leaves out who has nothing and nobody.
      names = (cls, list, unsure = false) =>
        list.length
          ? box("td", cls, ...list.flatMap((name, i) => (i ? [", ", name] : [name])))
          : box("td", cls + (unsure ? "" : " is-none"), quiet(unsure ? "재지 못함" : "없음")),
      unassigned = (!late && d.gpu_attribution?.unassigned) || [],
      // Which account a job belongs to could not be looked up: for all GPUs, or for this one.
      unsure = (g) =>
        d.gpu_attribution?.status === "unavailable" || d.accounts.some((a) => (a.gpu_usage || []).some((u) => u.index === g.index && u.status === "unavailable"));
    el("state-time").textContent = asOf();
    el("state-gpus").replaceChildren(
      ...d.gpus.map((g) => {
        const labs = d.disks.filter((l) => (l.gpu_indices || []).includes(g.index)),
          using = d.accounts.filter((a) => (a.gpu_usage || []).some((u) => u.index === g.index && (u.memory_mib > 0 || u.process_count > 0))),
          outside = (g.external_containers || []).filter((c) => c.active),
          unknown = g.unresolved_work || unassigned.some((w) => w.index === g.index);
        return box(
          "tr",
          "",
          node("td", "GPU " + g.index, "cell-title"),
          names("device-lab", [...labs.map((l) => P.labName(l.title)), ...(g.external_containers || []).map((c) => own(c.name))]),
          names("device-users", [
            ...using.map((a) => own(a.user)),
            ...outside.map((c) => own(c.name)),
            ...(unknown ? [P.state("is-warn", "알 수 없음")] : []),
          ], unsure(g)),
          box("td", "num device-load", node("span", t("사용률") + " ", "on-phone"), U.percent(g.util)),
          box("td", "device-amount", withBar(U.memoryPair(gb(g.used), gb(g.total)), ratio(g.used, g.total), "GPU 메모리", false)),
          box("td", "num device-heat", g.temperature >= 85 ? P.state("is-warn", known(g.temperature, "°C")) : known(g.temperature, "°C")),
          box("td", "num device-power", known(g.power, "W")),
        );
      }),
    );
    const first = (l) => Math.min(...(l.gpu_indices || []), 999);
    el("state-disks").replaceChildren(
      ...[...d.disks].sort((a, b) => first(a) - first(b)).map((s) => {
        const name = box("a", "", P.labName(s.title)),
          off = s.mounted === false,
          full = ratio(s.used, s.capacity),
          state = off ? ["is-bad", "연결 끊김"] : full >= 85 ? ["is-warn", "빠듯함"] : ["is-ok", "정상"];
        name.href = "/labs/" + encodeURIComponent(s.lab) + "/storage";
        return box(
          "tr",
          "row-link",
          box("td", "cell-title", name),
          box("td", "device-state", P.state(...state)),
          box("td", "device-amount", off ? "" : withBar(U.diskPair(over(s.used, 1e9), over(s.capacity, 1e9)), full, "사용량")),
          box("td", "cell-go", P.icon("next")),
        );
      }),
    );
    // Work whose account is unknown is told only when there is any.
    const REASONS = { mps: "여러 작업이 GPU를 함께 써서(MPS) 나눠 잴 수 없음" };
    el("gpu-attribution").hidden = !unassigned.length;
    el("unassigned").replaceChildren(
      ...unassigned.map((w) =>
        node(
          "li",
          [
            "GPU " + w.index,
            "PID " + w.pid,
            t("GPU 메모리") + " " + U.memoryMib(w.memory_mib),
            t("사용률") + " " + U.percent(w.sm_percent),
            ...(REASONS[w.reason] ? [t(REASONS[w.reason])] : []),
          ].join(", "),
        ),
      ),
    );
  }

  /* ---------- both ---------- */
  function render() {
    el("records-view").hidden = !data.latest;
    if (!devices) {
      // Older days have the figures of the whole server, but none of single accounts.
      const accounts = Boolean(data.latest && data.usage.labs.length),
        labless = !data.historical && data.latest?.disks.length === 0,
        way = el("usage-none-way");
      el("usage-none").hidden = accounts;
      el("usage-none-text").textContent = t(
        labless ? "등록된 연구실이 없습니다." : data.latest ? "이 기간은 계정별로 기록하기 전이라 서버 전체 추이만 보여 줍니다." : "선택한 기간에 기록이 없습니다.",
      );
      way.href = labless ? "/labs/add" : "/records";
      way.textContent = t(labless ? "연구실 추가" : "조건 지우기");
      el("usage-table").hidden = el("usage-csv").hidden = el("usage-lab").disabled = el("usage-item").disabled = !accounts;
    }
    if (!data.latest) {
      showError(devices ? t("최근 2시간 동안 잰 값이 없습니다.") : "");
      if (!devices && el("monitor-detail").open) el("monitor-detail").close();
      return;
    }
    late = !data.historical && Date.now() / 1000 - data.latest.ts > 180;
    if (!data.historical) window.orviaSeen?.(data.latest.ts * 1000);
    showError(late ? t("3분 넘게 새 값이 오지 않았습니다. 마지막 값을 보여 줍니다.") : "");
    const back = P.place(document.body);
    if (devices) renderDevices();
    else {
      renderLabChoice();
      renderUsage();
      renderServer();
      renderKept();
    }
    back();
    if (!devices && el("monitor-detail").open) renderOpened();
  }

  function schedule() {
    clearTimeout(timer);
    if (range.value === "custom") return;
    timer = setTimeout(() => (document.hidden ? schedule() : load()), range.value === "2" ? 60000 : 300000);
  }
  // waiting: the old values step back while those of another period are on their way.
  let loadSequence = 0;
  async function load(waiting = false) {
    const sequence = ++loadSequence;
    if (waiting) el("records-view").setAttribute("aria-busy", "true");
    try {
      let period = "hours=" + range.value;
      if (range.value === "custom") {
        const [start, end] = dates.map((at) => new Date(at.value + "T00:00:00"));
        end.setDate(end.getDate() + 1);
        const wrong = end <= start ? "종료 날짜가 시작 날짜보다 빠릅니다." : end - start <= 31 * 86400000 ? "" : "날짜 범위는 최대 31일입니다.";
        if (wrong) throw Object.assign(Error(t(wrong)), { wrong });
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
      if (!devices) remember();
      // Other pages link to one part of this one, which is only there once it is drawn.
      if (first && location.hash) el(location.hash.slice(1))?.scrollIntoView();
    } catch (e) {
      if (sequence !== loadSequence) return;
      showError(e.message);
      // Values of other days than the chosen ones would mislead. After a cut line the last ones stay.
      const nothing = e.wrong || !data;
      if (nothing) el("records-view").hidden = true;
      if (devices) return;
      if (nothing) el("usage-none").hidden = el("usage-csv").hidden = true;
      offerReset();
    } finally {
      if (sequence === loadSequence) el("records-view").setAttribute("aria-busy", "false");
      schedule();
    }
  }
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && range.value !== "custom") load();
  });
  if (devices) return load();

  /* ---------- 사용량: what can be chosen and pressed ---------- */
  const now = new Date(),
    today = new Date(+now - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  dates.forEach((at, i) => {
    at.max = today;
    at.value = asked.get(["start", "end"][i]) || today;
    at.value ||= today; // A date that does not exist is dropped by the box itself.
  });
  window.orviaDates(...dates, () => load(true));
  if (asked.has("start") && asked.has("end")) range.value = "custom";
  else if (["24", "2"].includes(asked.get("hours"))) range.value = asked.get("hours");
  range.onchange = () => load(true);
  el("history-range").onsubmit = (e) => {
    e.preventDefault();
    load(true);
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
  el("usage-item").onchange = () => {
    metric = el("usage-item").value;
    redraw();
  };
  el("monitor-detail").addEventListener("close", () => {
    drawing++;
    V.hide();
    backToOpener?.();
  });

  /* How long records are kept. It can be saved once it is different. */
  const keeping = [
      [el("raw-days"), "raw_days", el("kept-raw"), el("raw-change")],
      [el("archive-days"), "archive_days", el("kept-all"), el("archive-change")],
    ],
    inDays = (n) => (n === 1 ? t("1일") : fill("{n}일", { n }));
  function renderKept() {
    for (const [, key, shown] of keeping) shown.textContent = inDays(data.settings[key]);
  }
  function weigh() {
    for (const [choice, key, , change] of keeping)
      change.textContent = Number(choice.value) === data.settings[key] ? "" : inDays(data.settings[key]) + " → " + inDays(Number(choice.value));
    el("retention-save").disabled = keeping.every(([choice, key]) => Number(choice.value) === data.settings[key]);
    el("retention-shorter").hidden = keeping.every(([choice, key]) => Number(choice.value) >= data.settings[key]);
    el("retention-failed").hidden = true;
  }
  el("retention-open").onclick = () => {
    for (const [choice, key] of keeping) choice.value = String(data.settings[key]);
    weigh();
    el("retention-dialog").showModal();
  };
  for (const [choice] of keeping) choice.onchange = weigh;
  el("retention-form").onsubmit = async (e) => {
    e.preventDefault();
    const r = await fetch("/api/telemetry/retention", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": el("retention-form").elements.csrf.value },
      body: JSON.stringify(Object.fromEntries(keeping.map(([choice, key]) => [key, Number(choice.value)]))),
    }).catch(() => null);
    if (!r?.ok) {
      el("retention-failed").hidden = false;
      return;
    }
    data.settings = await r.json();
    renderKept();
    el("retention-dialog").close();
    window.orviaToast?.("저장되었습니다. 다음 수집부터 적용됩니다.");
  };
  load();
})();
