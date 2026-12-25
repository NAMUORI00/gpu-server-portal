/* 사용 기록: what the server, each lab and each account used over the chosen period. */
(async () => {
  const messages = await fetch("/api/translations").then((r) => r.json()),
    t = (s) => messages[s] || s,
    U = window.OrviaUnits,
    P = window.OrviaParts,
    V = window.OrviaViz,
    G = window.OrviaGpuUsage;
  await (window.orviaTrReady || Promise.resolve());

  const el = (id) => document.getElementById(id);
  const node = (tag, text, cls) => {
    const n = document.createElement(tag);
    n.textContent = text ?? "";
    if (cls) n.className = cls;
    return n;
  };
  const button = (text, use, cls) => {
    const n = node("button", text, cls);
    n.type = "button";
    n.onclick = use;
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
  const withBar = (text, pct, label, full = true) => {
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

  const english = () => document.documentElement.lang === "en",
    when = (ts) => U.when(ts * 1000);
  const measured = (time) => t("{time}에 잰 값").replace("{time}", time);
  const duration = (s) =>
    s == null
      ? t("재지 못함")
      : s < 3600
        ? Math.round(s / 60) + (english() ? " min" : "분")
        : (s / 3600).toFixed(1).replace(".0", "") + (english() ? " h" : "시간");
  const plus = (a, b) => (a == null || b == null ? null : a + b);
  const sum = (values) => (values.length && values.every((v) => Number.isFinite(v)) ? values.reduce((a, b) => a + b, 0) : null);
  const ratio = (used, whole) => (used == null || !(whole > 0) ? null : (100 * used) / whole);
  const flow = (received, sent, write, between = ", ") =>
    received == null || sent == null ? t("재지 못함") : t("받음") + " " + write(received) + between + t("보냄") + " " + write(sent);
  const disk = (read, written, write) =>
    read == null || written == null ? t("재지 못함") : t("읽음") + " " + write(read) + ", " + t("씀") + " " + write(written);
  const memoryOf = (a) => a.memory_used ?? U.dockerBytes(a.memory)[0];

  let data,
    timer,
    selectedLab = null,
    detail = null;
  const stale = () => !data.historical && Date.now() / 1000 - data.latest.ts > 180;
  const titleOf = (lab) => data.latest.disks.find((d) => d.lab === lab)?.title || lab;
  const sharedLab = (lab) =>
    Boolean(data.latest.shared_totals?.[lab]) || data.latest.accounts.some((a) => a.lab === lab && a.scope === "shared_container");
  // A lab on one shared container has one figure for the whole container; the others add up their accounts.
  const sources = (lab) => {
    if (!sharedLab(lab)) return data.latest.accounts.filter((a) => a.lab === lab);
    const shared = data.latest.shared_totals?.[lab];
    return shared ? [shared] : [];
  };
  const SHARED = "컨테이너 하나를 함께 쓰므로 CPU와 네트워크는 연구실 합계만 잴 수 있습니다.";

  /* What needs a look, one line each, leading to the page where it is settled. */
  function issues() {
    const d = data.latest,
      list = [],
      off = d.accounts.filter((a) => !a.running);
    for (const lab of new Set(off.map((a) => a.lab))) {
      const names = off.filter((a) => a.lab === lab).map((a) => a.user);
      list.push([titleOf(lab) + (sharedLab(lab) ? "" : " " + names.join(", ")) + ": " + t("컨테이너가 꺼져 있습니다."), "/containers/" + encodeURIComponent(lab)]);
    }
    for (const s of d.disks) {
      if (!s.mounted) list.push([s.title + ": " + t("디스크 연결이 끊겼습니다."), "/labs/" + encodeURIComponent(s.lab) + "/storage"]);
      else if (s.capacity && s.used / s.capacity >= 0.9)
        list.push([s.title + ": " + t("디스크가 90% 넘게 찼습니다."), "/labs/" + encodeURIComponent(s.lab) + "/storage"]);
    }
    for (const g of d.gpus) if (g.temperature >= 85) list.push(["GPU " + g.index + ": " + t("온도가 높습니다.") + " " + g.temperature + " °C", null]);
    return list;
  }

  function renderState() {
    const d = data.latest,
      found = issues(),
      [kind, text] = data.historical
        ? ["is-idle", t("지난 기록")]
        : stale()
          ? ["is-warn", t("새 값이 오지 않음")]
          : found.length
            ? ["is-warn", t("확인할 일") + " " + found.length]
            : ["is-ok", t("모두 실행 중")];
    el("monitor-health").className = "state " + kind;
    el("monitor-health").textContent = text;
    el("monitor-time").textContent = measured(data.historical ? when(d.ts) : U.clock(d.ts * 1000));
    el("history-summary").textContent = t(data.archive ? "오래된 부분은 15분마다 줄인 요약입니다." : "1분마다 잰 값입니다.");
    showError(stale() ? t("3분 넘게 새 값이 오지 않았습니다. 마지막 값을 보여 줍니다.") : "");
    el("monitor-issues").hidden = !found.length;
    el("monitor-issues").replaceChildren(
      ...found.map(([text, href]) => {
        const li = node("li"),
          line = node(href ? "a" : "span", text);
        if (href) line.href = href;
        li.append(line);
        return li;
      }),
    );
  }
  function showError(text) {
    el("monitor-error").textContent = text;
    el("monitor-error").hidden = !text;
  }

  function renderTrends() {
    const d = data.latest,
      h = data.history,
      gib = (bytes) => (bytes == null ? null : bytes / U.GIB),
      gpu = sum(d.gpus.map((g) => g.util)),
      // Older archived points only have the network per account.
      side = (p, key) => p[key] ?? sum(p.accounts.map((a) => a[key]).filter((v) => v != null)),
      network = h.map((p) => ({ ts: p.ts, value: plus(side(p, "rx"), side(p, "tx")) })),
      now = network.filter((p) => p.value != null).pop();
    const trends = [
      ["GPU 평균 사용률", U.percent(gpu == null ? null : gpu / d.gpus.length),
        t("GPU 메모리") + " " + U.memoryPair(sum(d.gpus.map((g) => g.used / 1024)), sum(d.gpus.map((g) => g.total / 1024))),
        h.map((p) => ({ ts: p.ts, value: p.gpu })), U.percent, 100],
      ["CPU 사용률", U.percent(d.cpu_util), U.coresPair(d.cpu_util == null ? null : (d.cpu_util * d.cpu_count) / 100, d.cpu_count),
        h.map((p) => ({ ts: p.ts, value: p.cpu_util })), U.percent, 100],
      ["메모리", U.percent(ratio(d.memory_used, d.memory_total)), U.memoryPair(gib(d.memory_used), gib(d.memory_total)),
        h.map((p) => ({ ts: p.ts, value: gib(p.memory) })), U.memory, gib(d.memory_total)],
      ["네트워크", U.rate(now?.value), t("모든 컨테이너가 받고 보낸 양을 더한 값"), network, U.rate, null],
    ];
    el("monitor-overview").replaceChildren(
      ...trends.map(([name, value, note, points, format, max]) => {
        const box = node("div", "", "trend"),
          head = node("div", "", "panel-head");
        head.append(node("h3", t(name)), node("strong", value, "figure"));
        box.append(head, node("p", note, "note"));
        V.chart(box, points, { label: t(name), format, max });
        return box;
      }),
    );
  }

  function renderLabs() {
    const d = data.latest;
    if (!d.disks.some((s) => s.lab === selectedLab)) selectedLab = null;
    el("monitor-labs").replaceChildren(
      ...d.disks.map((s) => {
        const row = node("tr", "", s.lab === selectedLab ? "is-selected" : ""),
          who = sources(s.lab),
          gpus = d.gpus.filter((g) => (s.gpu_indices || []).includes(g.index)),
          load = sum(gpus.map((g) => g.util)),
          gpuPct = load == null ? null : load / gpus.length,
          cores = sum(who.map((a) => (!a.running ? 0 : a.cpu == null ? null : a.cpu / 100))),
          memory = sum(who.map((a) => (a.running ? U.dockerBytes(a.memory)[0] : 0))),
          name = button(s.title, () => select(s.lab), "link-button");
        name.setAttribute("aria-pressed", String(s.lab === selectedLab));
        cell(row, "", name, node("span", " " + (s.gpu_indices?.length ? "GPU " + s.gpu_indices.join(", ") : t("배정된 GPU 없음")), "note"));
        cell(row, "GPU 사용률", gpus.length ? withBar(U.percent(gpuPct), gpuPct, "GPU 사용률", false) : node("span", t("배정된 GPU 없음")));
        cell(row, "CPU", withBar(U.coresPair(cores, d.cpu_count), ratio(cores, d.cpu_count), "CPU"));
        cell(row, "메모리", withBar(U.memoryPair(memory == null ? null : memory / U.GIB, d.memory_total / U.GIB), ratio(memory, d.memory_total), "메모리"));
        cell(row, "디스크", s.mounted === false
          ? P.state("is-bad", "연결 끊김")
          : withBar(U.diskPair(s.used == null ? null : s.used / 1e9, s.capacity == null ? null : s.capacity / 1e9), ratio(s.used, s.capacity), "디스크"));
        cell(row, "네트워크", node("span", flow(sum(who.map((a) => (a.running ? a.rates?.rx : 0))), sum(who.map((a) => (a.running ? a.rates?.tx : 0))), U.rate, "\n"), "lines"));
        return row;
      }),
    );
  }
  function select(lab) {
    const back = P.place(document.body);
    selectedLab = lab;
    renderLabs();
    renderAccounts();
    back();
    el("lab-users-panel").scrollIntoView?.({ block: "nearest" });
  }

  function renderAccounts() {
    const panel = el("lab-users-panel"),
      d = data.latest;
    panel.hidden = !selectedLab;
    el("selected-gpu-unassigned").replaceChildren();
    if (!selectedLab) return;
    const shared = sharedLab(selectedLab),
      head = node("tr");
    el("lab-users-title").textContent = titleOf(selectedLab);
    el("lab-users-note").textContent = t(shared ? SHARED : "계정별 값은 그 계정의 컨테이너가 쓰는 양입니다.");
    for (const label of shared ? ["계정", "GPU", "메모리"] : ["계정", "GPU", "CPU", "메모리"]) head.append(node("th", t(label)));
    el("monitor-users-head").replaceChildren(head);
    el("monitor-users").replaceChildren(
      ...d.accounts
        .filter((a) => a.lab === selectedLab)
        .map((a) => {
          const row = node("tr");
          cell(row, "", button(a.user, () => open("account", a.lab + "/" + a.user), "link-button"));
          if (!a.running) {
            cell(row, "상태", P.state("is-warn", "꺼져 있음")).colSpan = shared ? 2 : 3;
            return row;
          }
          const gpus = node("span", "", "lines");
          if (stale() || !Array.isArray(a.gpu_usage)) gpus.append(node("span", t("재지 못함")));
          else if (!a.gpu_usage.length) gpus.append(node("span", t("배정된 GPU 없음")));
          else gpus.append(...a.gpu_usage.map((g) => node("span", "GPU " + g.index + ": " + G.describe(g, t))));
          cell(row, "GPU", gpus);
          if (!shared) cell(row, "CPU", node("span", U.cores(a.cpu == null ? null : a.cpu / 100)));
          cell(row, "메모리", node("span", U.memoryBytes(memoryOf(a))));
          return row;
        }),
    );
    renderNetwork();
    G.renderUnassigned(el("selected-gpu-unassigned"), d.gpu_attribution, { translate: t, stale: stale(), lab: selectedLab });
  }

  function renderNetwork() {
    const target = el("network-ranking");
    if (sharedLab(selectedLab)) {
      const rates = data.latest.shared_totals?.[selectedLab]?.rates;
      target.replaceChildren(node("p", t("연구실 합계") + ": " + flow(rates?.rx, rates?.tx, U.rate)));
      return;
    }
    const rows = (data.network_usage || []).filter((a) => a.lab === selectedLab),
      most = Math.max(1, ...rows.map((a) => a.rx + a.tx)),
      table = node("table", "", "stack-phone"),
      body = node("tbody");
    rows.forEach((a) => {
      const row = node("tr");
      cell(row, "", button(a.user, () => open("network", a.lab + "/" + a.user), "link-button"));
      cell(row, "고른 기간", a.seconds ? withBar(flow(a.rx, a.tx, U.transfer), (100 * (a.rx + a.tx)) / most, "네트워크", false) : node("span", t("재지 못함")));
      body.append(row);
    });
    table.append(body);
    target.replaceChildren(rows.length ? table : node("p", t("이 기간에는 잰 값이 없습니다.")));
  }

  /* Totals of the chosen period for each account (usage_log.py), the biggest first. */
  let usageMetric = "network",
    usageQuery = "hours=2";
  const OWN = "account",
    MEMBER = "shared_member",
    WHOLE = "shared_container";
  const mib = U.memoryMib,
    core = (pct) => U.cores(pct == null ? null : pct / 100),
    stored = U.diskBytes,
    average = (value, most) => t("평균") + " " + value + ", " + t("최고") + " " + most,
    change = (bytes) => (bytes ? ", " + t(bytes > 0 ? "기간 중 {size} 늘어남" : "기간 중 {size} 줄어듦").replace("{size}", stored(Math.abs(bytes))) : "");
  const USAGE = {
    network: {
      scopes: [OWN, WHOLE],
      value: (r) => plus(r.rx, r.tx),
      text: (r) => flow(r.rx, r.tx, U.transfer),
      peak: (r) => [r.network_peak_ts, U.rate(r.network_peak)],
      lab: (l) => flow(l.rx, l.tx, U.transfer),
    },
    gpu: {
      scopes: [OWN, MEMBER],
      value: (r) => r.gpu_busy,
      text: (r) => duration(r.gpu_busy) + ", " + t("GPU 메모리 최고") + " " + mib(r.gpu_peak),
      peak: (r) => [r.gpu_peak_ts, mib(r.gpu_peak)],
      lab: (l) => duration(l.gpu_busy),
    },
    memory: {
      scopes: [OWN, WHOLE, MEMBER],
      value: (r) => r.memory_avg,
      text: (r) => average(U.memoryBytes(r.memory_avg), U.memoryBytes(r.memory_peak)),
      peak: (r) => [r.memory_peak_ts, U.memoryBytes(r.memory_peak)],
      lab: (l) => t("평균") + " " + U.memoryBytes(l.memory_avg),
    },
    disk: {
      scopes: [OWN, WHOLE],
      value: (r) => plus(r.read, r.write),
      text: (r) => disk(r.read, r.write, U.transfer),
      peak: (r) => [r.io_peak_ts, U.rate(r.io_peak)],
      lab: (l) => disk(l.read, l.write, U.transfer),
    },
    storage: {
      scopes: [OWN, MEMBER],
      value: (r) => r.storage_last,
      text: (r) => stored(r.storage_last) + change(r.storage_change),
      peak: (r) => [r.storage_last_ts, null],
      lab: (l) => stored(l.used_last) + change(l.storage_change),
      labValue: (l) => l.used_last,
    },
    cpu: {
      scopes: [OWN, WHOLE],
      value: (r) => r.cpu_avg,
      text: (r) => average(core(r.cpu_avg), core(r.cpu_peak)),
      peak: (r) => [r.cpu_peak_ts, core(r.cpu_peak)],
      lab: (l) => t("평균") + " " + core(l.cpu_avg),
    },
  };
  const NOTES = {
    network: ["컨테이너 하나를 함께 쓰는 연구실은 계정별로 잴 수 없어 연구실 합계만 보여 줍니다."],
    disk: ["컨테이너 하나를 함께 쓰는 연구실은 계정별로 잴 수 없어 연구실 합계만 보여 줍니다."],
    cpu: ["컨테이너 하나를 함께 쓰는 연구실은 계정별로 잴 수 없어 연구실 합계만 보여 줍니다."],
    gpu: ["GPU 메모리를 잡고 있던 시간입니다. 계산을 쉬고 있던 시간도 들어갑니다."],
    memory: ["프로그램이 실제로 쓰는 양입니다. 필요하면 바로 비워지는 파일 캐시는 빼고, 여러 프로그램이 함께 쓰는 부분은 한 번만 셉니다.", "이 기준으로 기록한 시간만 평균에 넣습니다."],
    storage: ["몇 시간마다 잰 폴더 크기입니다. 늘거나 준 양은 이 기간에 두 번 이상 잰 계정에만 나옵니다."],
  };
  function renderUsage() {
    const usage = data?.usage,
      panel = el("usage-panel");
    panel.hidden = !usage;
    el("usage-csv").href = "/api/telemetry/usage.csv?" + usageQuery;
    if (!usage) return;
    panel.querySelectorAll("[data-metric]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.metric === usageMetric)));
    const m = USAGE[usageMetric],
      labValue = m.labValue || m.value,
      rows = usage.subjects.filter((r) => m.scopes.includes(r.scope)),
      most = Math.max(1, ...rows.map((r) => m.value(r) || 0)),
      nameOf = (r) => (r.scope === WHOLE ? t("컨테이너 전체") : r.user),
      lines = [];
    [...usage.labs]
      .sort((a, b) => (labValue(b) || 0) - (labValue(a) || 0))
      .forEach((l) => {
        // The shared container's own row first; the rows of its accounts break it down.
        const mine = rows
          .filter((r) => r.lab === l.lab)
          .sort((a, b) => (b.scope === WHOLE) - (a.scope === WHOLE) || (m.value(b) || 0) - (m.value(a) || 0));
        if (!mine.length && labValue(l) == null) return;
        const head = node("tr", "", "group-row"),
          name = node("th", titleOf(l.lab), "cell-title");
        name.scope = "rowgroup";
        head.append(name);
        cell(head, "연구실 합계", node("span", m.lab(l))).colSpan = 2;
        lines.push(head);
        mine
          .filter((r) => m.value(r) > 0)
          .forEach((r) => {
            const row = node("tr"),
              [ts, text] = m.peak(r);
            cell(row, "", node("span", nameOf(r)));
            cell(row, "사용량", withBar(m.text(r), (100 * m.value(r)) / most, "사용량", false));
            cell(row, "가장 많았던 때", node("span", !ts ? t("재지 못함") : text ? when(ts) + ", " + text : measured(when(ts))));
            lines.push(row);
          });
        for (const [label, group] of [
          ["쓰지 않음", mine.filter((r) => m.value(r) === 0)],
          ["재지 못함", mine.filter((r) => m.value(r) == null)],
        ]) {
          if (!group.length) continue;
          const row = node("tr", "", "note");
          cell(row, "", node("span", t(label) + ": " + group.map(nameOf).join(", "))).colSpan = 3;
          lines.push(row);
        }
      });
    el("usage-rows").replaceChildren(...lines);
    el("usage-coverage").textContent = [
      t("기간") + ": " + when(usage.from_ts) + " ~ " + when(usage.to_ts) + ".",
      ...(usage.complete ? [] : [t("이 기간의 앞부분은 계정별 기록을 시작하기 전이라 빠져 있습니다.")]),
      ...NOTES[usageMetric].map(t),
    ].join(" ");
  }
  el("usage-panel")
    .querySelectorAll("[data-metric]")
    .forEach((b) => {
      b.onclick = () => {
        usageMetric = b.dataset.metric;
        renderUsage();
      };
    });

  function render() {
    if (!data?.latest) {
      ["monitor-overview", "monitor-labs", "monitor-users", "network-ranking", "gpu-attribution", "selected-gpu-unassigned", "monitor-issues"].forEach((id) =>
        el(id).replaceChildren(),
      );
      el("monitor-health").className = "state is-idle";
      el("monitor-health").textContent = t("기록 없음");
      el("monitor-time").textContent = el("history-summary").textContent = "";
      showError(t("선택한 기간에 기록이 없습니다."));
      el("usage-panel").hidden = el("lab-users-panel").hidden = true;
      if (el("monitor-detail").open) el("monitor-detail").close();
      return;
    }
    if (!data.historical) window.orviaSeen?.(data.latest.ts * 1000);
    const back = P.place(document.body);
    renderState();
    renderTrends();
    renderLabs();
    renderAccounts();
    renderUsage();
    el("gpu-attribution").replaceChildren();
    // Work whose account is unknown is listed only when there is any.
    if (!stale() && data.latest.gpu_attribution?.unassigned?.length)
      G.renderUnassigned(el("gpu-attribution"), data.latest.gpu_attribution, { translate: t, stale: false });
    if (el("monitor-detail").open) renderDetail();
    back();
  }

  let backToOpener = null;
  function open(kind, subject = null) {
    const already = el("monitor-detail").open;
    if (!already) backToOpener = P.place(document.body);
    detail = { kind, subject };
    V.hide();
    renderDetail();
    if (already) el("detail-close").focus();
    else el("monitor-detail").showModal();
  }
  const EVENTS = {
    started: "컨테이너가 켜짐",
    stopped: "컨테이너가 꺼짐",
    restarted: "컨테이너가 다시 시작됨",
    mount_missing: "디스크 연결이 끊김",
    storage_high: "디스크가 90% 넘게 참",
  };
  const DETAILS = {
    account(body, subject) {
      const a = data.latest.accounts.find((x) => x.lab + "/" + x.user === subject);
      if (!a) return "";
      const shared = sharedLab(a.lab),
        lab = "/labs/" + encodeURIComponent(a.lab),
        links = node("p", "", "form-actions");
      G.renderAccount(body, a.gpu_usage, { translate: t, stale: stale() });
      body.append(
        facts([
          ["연구실", titleOf(a.lab)],
          ["상태", t(a.running ? "실행 중" : "꺼져 있음")],
          ["메모리", U.memoryBytes(memoryOf(a))],
          ...(shared
            ? []
            : [
                ["CPU", U.cores(a.cpu == null ? null : a.cpu / 100)],
                ["네트워크", flow(a.rates?.rx, a.rates?.tx, U.rate)],
                ["디스크 읽기와 쓰기", disk(...U.dockerBytes(a.block_io), U.transfer)],
                ["실행 중인 프로그램", (a.processes || []).map((p) => p.name + " " + p.count).join(", ") || t("없습니다.")],
              ]),
        ]),
      );
      if (shared) body.append(node("p", t(SHARED), "note"));
      else {
        body.append(node("h3", t("CPU 사용 추이")));
        V.chart(
          body,
          data.history.map((p) => {
            const match = p.accounts.find((u) => u.lab + "/" + u.user === subject);
            return { ts: p.ts, value: match?.cpu == null ? null : match.cpu / 100 };
          }),
          { label: "CPU", format: U.cores },
        );
      }
      for (const [text, href] of [
        ["계정 관리", lab + "/accounts#account-" + encodeURIComponent(a.user)],
        ["폴더별 용량", lab + "/files"],
      ]) {
        const link = node("a", t(text), "button");
        link.href = href;
        links.append(link);
      }
      if (!shared) links.append(button(t("네트워크 상세"), () => open("network", subject)));
      body.append(links);
      return a.user;
    },
    network(body, subject) {
      const a = (data.network_usage || []).find((x) => x.lab + "/" + x.user === subject);
      if (!a) return "";
      const known = (value) => (a.seconds ? value : t("재지 못함")),
        history = (key) =>
          data.history.map((p) => ({ ts: p.ts, value: p.accounts.find((u) => u.lab + "/" + u.user === subject)?.[key] ?? null })),
        received = history("rx"),
        sent = history("tx"),
        most = Math.max(1, ...received.map((p) => p.value || 0), ...sent.map((p) => p.value || 0));
      body.append(
        facts([
          ["받은 양", known(U.transfer(a.rx))],
          ["보낸 양", known(U.transfer(a.tx))],
          ["가장 빨랐던 때", a.peak_ts ? when(a.peak_ts) + ", " + U.rate(a.peak) : t("재지 못함")],
          ["잰 시간", duration(a.seconds)],
          ["받고 보낸 조각(패킷) 수", known(a.rx_packets?.toLocaleString() + " / " + a.tx_packets?.toLocaleString())],
          ["오류와 버려진 조각", known(a.errors + " / " + a.drops)],
        ]),
        node("p", t("이어서 잰 시간만 더합니다. 다시 시작하거나 재지 못한 동안은 빠집니다. 속도는 1분 동안의 평균입니다."), "note"),
      );
      for (const [name, points] of [["받음", received], ["보냄", sent]]) {
        body.append(node("h3", t(name)));
        V.chart(body, points, { label: t(name), format: U.rate, max: most });
      }
      body.append(node("h3", t("오류 기록")));
      if (!a.incidents?.length) body.append(node("p", t(a.seconds ? "없습니다." : "재지 못함")));
      [...(a.incidents || [])]
        .reverse()
        .forEach((e) => body.append(node("p", when(e.ts) + " · " + t("오류") + " " + e.errors + ", " + t("버려진 조각") + " " + e.drops)));
      return a.user + " " + t("네트워크");
    },
    hardware(body) {
      const table = (heads, rows) => {
        const box = node("table", "", "stack-phone"),
          head = node("thead"),
          line = node("tr"),
          list = node("tbody");
        heads.forEach((h) => line.append(node("th", t(h))));
        head.append(line);
        rows.forEach((values) => {
          const row = node("tr");
          values.forEach((value, i) => cell(row, i ? heads[i] : "", node("span", value)));
          list.append(row);
        });
        box.append(head, list);
        return box;
      };
      const known = (value, unit) => (value == null ? t("재지 못함") : Math.round(value) + " " + unit);
      body.append(
        table(
          ["GPU", "사용률", "GPU 메모리", "온도", "쓰는 전력"],
          data.latest.gpus.map((g) => ["GPU " + g.index, U.percent(g.util), U.memoryPair(g.used == null ? null : g.used / 1024, g.total / 1024), known(g.temperature, "°C"), known(g.power, "W")]),
        ),
        node("h3", t("연구실 디스크")),
        table(
          ["연구실", "쓰는 양"],
          data.latest.disks.map((s) => [s.title, s.mounted ? U.diskPair(s.used == null ? null : s.used / 1e9, s.capacity / 1e9) : t("연결 끊김")]),
        ),
      );
      return t("GPU와 디스크 상태");
    },
    events(body) {
      if (!data.events.length) body.append(node("p", t("이 기간에는 알림이 없습니다.")));
      data.events.forEach((e) =>
        body.append(node("p", when(e.ts) + " · " + titleOf(e.lab) + (e.subject && e.subject !== titleOf(e.lab) ? " " + e.subject : "") + " · " + t(EVENTS[e.kind] || e.kind))),
      );
      return t("서버 알림");
    },
    info(body) {
      const days = (n) => n + (english() ? " days" : "일");
      body.append(
        facts([
          ["상세 기록", days(data.settings.raw_days)],
          ["전체 보관 기간", days(data.settings.archive_days)],
        ]),
        ...[
          "디스크는 1 TB를 1,000 GB로, 메모리와 GPU 메모리는 1 GB를 1,024 MB로 셉니다.",
          "CPU는 스레드 하나를 1코어로 셉니다.",
          "네트워크는 컨테이너가 받고 보낸 양입니다. 주고받은 내용이나 상대 주소는 기록하지 않습니다.",
          "명령에 붙인 값과 파일 내용은 모으지 않습니다. 프로그램 이름만으로 무슨 연구를 하는지 판단하지 않습니다.",
          "실행 중이라는 표시는 컨테이너가 켜져 있다는 뜻입니다. 밖에서 SSH로 접속되는지는 따로 확인해야 합니다.",
        ].map((text) => node("p", t(text))),
      );
      return t("집계 기준");
    },
  };
  function renderDetail() {
    if (!data?.latest || !detail) return;
    const body = el("detail-body");
    body.replaceChildren();
    el("detail-title").textContent = DETAILS[detail.kind](body, detail.subject);
  }

  el("detail-close").onclick = () => el("monitor-detail").close();
  el("monitor-detail").addEventListener("close", () => {
    V.hide();
    backToOpener?.();
  });
  el("lab-users-close").onclick = () => {
    const title = titleOf(selectedLab);
    selectedLab = null;
    renderLabs();
    renderAccounts();
    [...el("monitor-labs").querySelectorAll("button")].find((b) => b.textContent === title)?.focus();
  };
  for (const kind of ["hardware", "events", "info"]) el("monitor-" + kind + "-open").onclick = () => data?.latest && open(kind);

  function schedule() {
    clearTimeout(timer);
    if (el("monitor-window").value === "custom") return;
    timer = setTimeout(() => (document.hidden ? schedule() : load()), 60000);
  }
  let loadSequence = 0;
  async function load() {
    const sequence = ++loadSequence;
    try {
      let query = "hours=" + el("monitor-window").value;
      if (el("monitor-window").value === "custom") {
        const start = new Date(el("history-start").value + "T00:00:00"),
          end = new Date(el("history-end").value + "T00:00:00");
        end.setDate(end.getDate() + 1);
        if (!Number.isFinite(+start) || !Number.isFinite(+end) || end <= start || end - start > 31 * 86400000)
          throw Error(t("날짜 범위는 최대 31일입니다."));
        query = "start=" + Math.floor(+start / 1000) + "&end=" + Math.floor(+end / 1000);
      }
      const r = await fetch("/api/telemetry?" + query);
      if (!r.ok) throw Error(t("기록을 불러오지 못했습니다."));
      const next = await r.json();
      if (sequence !== loadSequence) return;
      data = next;
      usageQuery = query;
      render();
    } catch (e) {
      if (sequence === loadSequence) showError(e.message);
    } finally {
      schedule();
    }
  }
  el("monitor-window").onchange = () => {
    clearTimeout(timer);
    el("history-range").hidden = el("monitor-window").value !== "custom";
    load();
  };
  const today = new Date(),
    dateValue = new Date(+today - today.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  ["history-start", "history-end"].forEach((id) => {
    el(id).value = dateValue;
    el(id).max = dateValue;
  });
  el("history-range").onsubmit = (e) => {
    e.preventDefault();
    load();
  };

  el("retention-open").onclick = () => {
    el("raw-days").value = data?.settings?.raw_days || 7;
    el("archive-days").value = data?.settings?.archive_days || 90;
    el("retention-ack").checked = false;
    el("retention-result").textContent = "";
    el("retention-dialog").showModal();
  };
  el("retention-close").onclick = () => el("retention-dialog").close();
  el("retention-form").onsubmit = async (e) => {
    e.preventDefault();
    if (!el("retention-ack").checked) {
      el("retention-result").textContent = t("자동 삭제 안내를 확인해 주세요.");
      return;
    }
    try {
      const r = await fetch("/api/telemetry/retention", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": el("retention-form").elements.csrf.value },
        body: JSON.stringify({ raw_days: Number(el("raw-days").value), archive_days: Number(el("archive-days").value) }),
      });
      if (!r.ok) throw Error(t("저장 실패"));
      const cfg = await r.json();
      if (data) data.settings = cfg;
      el("retention-result").textContent = t("저장되었습니다. 다음 수집부터 적용됩니다.");
    } catch (e) {
      el("retention-result").textContent = e.message;
    }
  };
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && el("monitor-window").value !== "custom") {
      clearTimeout(timer);
      load();
    }
  });
  load();
})();
