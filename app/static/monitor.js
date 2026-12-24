(async () => {
  const messages = await fetch("/api/translations").then((r) => r.json()),
    t = (s) => messages[s] || s,
    V = window.OrviaViz;
  const el = (id) => document.getElementById(id),
    node = (tag, value, cls) => {
      const n = document.createElement(tag);
      n.textContent = value || "";
      if (cls) n.className = cls;
      return n;
    };
  const size = (n) =>
    n == null
      ? "N/A"
      : n >= 1e12
        ? (n / 1e12).toFixed(2) + " TB"
        : n >= 1e9
          ? (n / 1e9).toFixed(1) + " GB"
          : n >= 1e6
            ? (n / 1e6).toFixed(1) + " MB"
            : (n / 1024).toFixed(1) + " KiB";
  const colors = ["var(--lab-0)", "var(--lab-1)", "var(--lab-2)", "var(--lab-3)"];
  let selectedLab = null;
  let data,
    timer,
    selected = null,
    dialogKind = null;

  const totals = (h, key) => {
    const a = h.accounts.map((a) => a[key]).filter((v) => v != null);
    return a.length ? a.reduce((a, b) => a + b, 0) : null;
  };
  // Network rate of all containers. Older archived points only have it per account.
  const traffic = (h) => {
    const rx = h.rx ?? totals(h, "rx"),
      tx = h.tx ?? totals(h, "tx");
    return rx == null ? null : rx + tx;
  };
  function series(container, label, points, format, color, max) {
    const graph = V.svg("svg", { class: "insight-chart" });
    container.append(graph);
    V.chart(graph, points, { label, format, color, max });
    return graph;
  }
  // Same flat bar as the 현황 tables (twin.js makeFlatBarSvg): one bar style everywhere.
  function flatBar(pct, high = false) {
    const w = pct == null ? 0 : Math.max(0, Math.min(100, pct));
    const svg = V.svg("svg", {
      class: "cloud-bar-svg",
      viewBox: "0 0 100 6",
      preserveAspectRatio: "none",
      "aria-hidden": "true",
    });
    svg.append(
      V.svg("rect", { x: 0, y: 0, width: 100, height: 6, rx: 3, fill: "var(--track-bg)" }),
      V.svg("rect", { x: 0, y: 0, width: w.toFixed(1), height: 6, rx: 3, class: "cloud-bar-fill" + (high ? " is-high" : "") }),
    );
    return svg;
  }
  function buildSvgBar(pct, fillCls = "meter-svg-fill-teal") {
    const w = pct == null ? 0 : Math.max(0, Math.min(100, pct));
    const svg = V.svg("svg", {
      class: "meter-svg",
      viewBox: "0 0 100 9",
      preserveAspectRatio: "none",
      "aria-hidden": "true",
    });
    svg.append(
      V.svg("rect", { class: "meter-svg-bg", x: 0, y: 0, width: 100, height: 9, rx: 4.5 }),
      V.svg("rect", { class: fillCls, x: 0, y: 0, width: w.toFixed(1), height: 9, rx: 4.5 }),
    );
    return svg;
  }
  function issues() {
    const d = data.latest;
    return [
      ...d.accounts
        .filter((a) => !a.running)
        .map((a) => a.user + " · " + t("환경 정지")),
      ...d.disks
        .filter((d) => !d.mounted || (d.capacity && d.used / d.capacity >= 0.9))
        .map(
          (d) =>
            d.title +
            " · " +
            t(d.mounted ? "저장공간 90% 이상" : "저장공간 연결 끊김"),
        ),
      ...d.gpus
        .filter((g) => g.temperature >= 85)
        .map((g) => "GPU " + g.index + " · " + t("온도 확인")),
    ];
  }
  function memoryBytes(value) {
    const m = /^\s*([\d.]+)\s*(B|KiB|MiB|GiB|TiB|kB|MB|GB|TB)/.exec(
      value || "",
    );
    return m
      ? Number(m[1]) *
          {
            B: 1,
            KiB: 1024,
            MiB: 1024 ** 2,
            GiB: 1024 ** 3,
            TiB: 1024 ** 4,
            kB: 1000,
            MB: 1e6,
            GB: 1e9,
            TB: 1e12,
          }[m[2]]
      : null;
  }
  function sumKnown(values) {
    return values.length && values.every((v) => v != null && Number.isFinite(v))
      ? values.reduce((a, b) => a + b, 0)
      : null;
  }
  function sharedLab(lab) {
    return Boolean(data.latest.shared_totals?.[lab]) ||
      data.latest.accounts.some((a) => a.lab === lab && a.scope === "shared_container");
  }
  function labResourceAccounts(lab) {
    if (sharedLab(lab)) {
      const shared = data.latest.shared_totals?.[lab];
      return shared ? [shared] : [];
    }
    return data.latest.accounts.filter((a) => a.lab === lab);
  }
  function sharedNetworkText(lab) {
    const shared = data.latest.shared_totals?.[lab];
    const rates = shared?.rates;
    return t("측정 시점 전송률") + " · " + t("수신") + " " +
      size(rates?.rx) + "/s · " + t("송신") + " " + size(rates?.tx) + "/s";
  }
  function meter(parent, label, value, max, format, extra = "") {
    const box = node("div", "", "resource-meter");
    box.append(node("span", t(label)));
    const pct = value == null || !(max > 0) ? 0 : (value / max) * 100;
    const svg = buildSvgBar(pct, "meter-svg-fill-teal");
    svg.setAttribute("tabindex", "0");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", t(label));
    const text =
      t(label) +
      " · " +
      (value == null ? "N/A" : format(value)) +
      (max > 0 ? " / " + format(max) : "") +
      (extra ? "\n" + extra : "");
    V.hint(svg, text);
    svg.onclick = () => V.show(text, svg);
    box.append(svg);
    if (value == null || !(max > 0)) box.append(node("small", "N/A"));
    parent.append(box);
  }
  function renderLabs() {
    const d = data.latest,
      grid = el("monitor-labs");
    grid.replaceChildren();
    if (!d.disks.some((s) => s.lab === selectedLab)) selectedLab = d.disks[0]?.lab || null;
    const network = data.network_usage || [];

    d.disks.forEach((s) => {
      const card = node("article", "", "trend-lab-row");
      card.classList.toggle("selected", s.lab === selectedLab);
      card.setAttribute("role", "button");
      card.setAttribute("tabindex", "0");
      card.setAttribute("aria-pressed", String(s.lab === selectedLab));
      card.onclick = () => {
        selectedLab = s.lab;
        render();
      };
      card.onkeydown = (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          card.click();
        }
      };

      const accounts = d.accounts.filter((a) => a.lab === s.lab);
      const resourceAccounts = labResourceAccounts(s.lab);
      const shared = sharedLab(s.lab);
      const runningCnt = accounts.filter((a) => a.running).length;
      const gpus = d.gpus.filter((g) => (s.gpu_indices || []).includes(g.index));

      const gpuPct =
        gpus.length && gpus.every((g) => g.util != null)
          ? sumKnown(gpus.map((g) => g.util)) / gpus.length
          : null;
      const cpuSum = sumKnown(
        resourceAccounts.map((a) => (a.running ? (a.cpu == null ? null : a.cpu / 100) : 0)),
      );
      const cpuPct = cpuSum != null && d.cpu_count > 0 ? (cpuSum / d.cpu_count) * 100 : null;
      const ramSum = sumKnown(
        resourceAccounts.map((a) => (a.running ? memoryBytes(a.memory) : 0)),
      );
      const ramPct = ramSum != null && d.memory_total > 0 ? (ramSum / d.memory_total) * 100 : null;
      const diskPct = s.used != null && s.capacity > 0 ? (s.used / s.capacity) * 100 : null;

      const net = network.filter((a) => a.lab === s.lab);
      const netBytes = net.some((a) => a.seconds)
        ? net.reduce((n, a) => n + a.rx + a.tx, 0)
        : null;

      const name = node("div", "", "trend-lab-name");
      name.append(
        node("strong", s.title),
        node(
          "small",
          "GPU " + ((s.gpu_indices || []).join(", ") || "—") + " · " +
            runningCnt + " / " + accounts.length + " " + t("실행 중"),
        ),
        node(
          "small",
          shared
            ? t("공용 컨테이너 전체 사용량") + " · " + sharedNetworkText(s.lab)
            : t("네트워크") + " " + (netBytes == null ? "N/A" : size(netBytes)),
        ),
      );
      card.append(name);

      const metric = (label, value, pct, high) => {
        const cell = node("div", "", "trend-lab-metric");
        cell.setAttribute("aria-label", t(label));
        cell.append(node("span", value), flatBar(pct, high));
        card.append(cell);
      };
      metric("GPU", gpuPct == null ? "N/A" : Math.round(gpuPct) + "% · " + gpus.length + "×", gpuPct, gpuPct >= 75);
      metric("CPU", cpuSum == null ? "N/A" : cpuSum.toFixed(1) + "c", cpuPct, cpuPct >= 85);
      metric(
        "메모리",
        ramSum == null ? "N/A" : shared ? size(ramSum) : (ramSum / 1073741824).toFixed(0) + "G",
        ramPct,
        ramPct >= 85,
      );
      metric(
        "디스크",
        (s.used == null ? "N/A" : size(s.used)) + " / " + (s.capacity == null ? "N/A" : size(s.capacity)),
        diskPct,
        diskPct >= 85,
      );
      grid.append(card);
    });

    el("lab-users-panel").hidden = !selectedLab;
    el("lab-users-title").textContent =
      d.disks.find((s) => s.lab === selectedLab)?.title || "";
    const scopeNote = el("lab-users-panel").querySelector(":scope > p.muted");
    if (scopeNote) scopeNote.textContent = t(sharedLab(selectedLab)
      ? "CPU·네트워크는 공용 컨테이너 기준이며, GPU와 메모리는 확인된 프로세스의 계정별 수치입니다."
      : "CPU·메모리는 계정 환경 기준이며 GPU·연구실 디스크는 연구실 단위 공동 자원입니다.");
  }
  function render() {
    if (!data?.latest) {
      [
        "monitor-overview",
        "monitor-labs",
        "monitor-users",
        "network-ranking",
        "gpu-attribution",
        "selected-gpu-unassigned",
      ].forEach((id) => el(id)?.replaceChildren());
      el("monitor-health").textContent = t("기록 없음");
      el("monitor-time").textContent = "—";
      el("monitor-error").textContent = t("선택한 기간에 기록이 없습니다.");
      el("history-summary").textContent = "";
      el("usage-panel").hidden = true;
      if (el("monitor-detail").open) el("monitor-detail").close();
      return;
    }
    const d = data.latest,
      h = data.history,
      stale = !data.historical && Date.now() / 1000 - d.ts > 180;
    el("history-summary").textContent =
      t(
        data.archive
          ? "15분 요약 포함 · 네트워크 합계와 최고 전송률 유지"
          : "1분 상세 기록",
      ) +
      " · " +
      t("기록 보관") +
      " " +
      data.settings.archive_days +
      " " +
      t("일");
    const loc = document.documentElement.lang === "en" ? "en-US" : "ko-KR";
    el("monitor-time").textContent = new Date(d.ts * 1000).toLocaleString(loc);
    el("monitor-error").textContent = stale
      ? t("수집 지연 · 마지막 기록 표시")
      : "";
    const warning = issues();
    el("monitor-health").textContent = t(
      data.historical
        ? "과거 기록"
        : stale
          ? "수집 지연"
          : warning.length
            ? "확인 필요"
            : "모든 환경 실행 중",
    );
    el("monitor-health").classList.toggle(
      "attention",
      stale || !!warning.length,
    );

    const avgGpuPct =
      d.gpus.length && d.gpus.every((g) => g.util != null)
        ? sumKnown(d.gpus.map((g) => g.util)) / d.gpus.length
        : null;
    const totalVramUsedGb = d.gpus.reduce((n, g) => n + (g.used || 0) / 1024, 0);
    const totalVramCapGb = d.gpus.reduce((n, g) => n + (g.total || 0) / 1024, 0);
    const totalPowerW = d.gpus.reduce((n, g) => n + (g.power || 0), 0);

    const memTotalGib = (d.memory_total || 0) / 1073741824;
    const memUsedGib = (d.memory_used || 0) / 1073741824;
    const memPct = memTotalGib > 0 ? (memUsedGib / memTotalGib) * 100 : null;

    const labDiskUsed = sumKnown(d.disks.map((s) => s.used));
    const labDiskCap = sumKnown(d.disks.map((s) => s.capacity));
    const hs = data.host_summary || {};

    const panels = [
      {
        name: "평균 GPU 사용률",
        key: "gpu",
        color: colors[1],
        max: 100,
        centerMain: avgGpuPct == null ? "N/A" : avgGpuPct.toFixed(0) + "%",
        detailTop: "VRAM " + totalVramUsedGb.toFixed(0) + " / " + totalVramCapGb.toFixed(0) + " GB",
        detailSub: t("여유") + " " + Math.max(0, totalVramCapGb - totalVramUsedGb).toFixed(0) + " GB · " + totalPowerW.toFixed(0) + " W",
        format: (v) => v.toFixed(1) + "%",
        values: h.map((p) => ({ ts: p.ts, value: p.gpu })),
      },
      {
        name: "서버 CPU 사용률",
        key: "cpu",
        color: colors[0],
        max: 100,
        centerMain: d.cpu_util == null ? "N/A" : d.cpu_util.toFixed(1) + "%",
        detailTop: t("사용량") + " " + ((d.cpu_util || 0) * (d.cpu_count || 0) / 100).toFixed(1) + " / " + (d.cpu_count || 0),
        detailSub: t("여유") + " " + ((100 - (d.cpu_util || 0)) * (d.cpu_count || 0) / 100).toFixed(1) + " " + t("코어"),
        format: (v) => v.toFixed(1) + "%",
        values: h.map((p) => ({ ts: p.ts, value: p.cpu_util })),
      },
      {
        name: "시스템 메모리",
        key: "memory",
        color: colors[2],
        max: memTotalGib,
        centerMain: memPct == null ? "N/A" : memPct.toFixed(1) + "%",
        detailTop: memUsedGib.toFixed(1) + " / " + memTotalGib.toFixed(0) + " GiB",
        detailSub: t("여유") + " " + Math.max(0, memTotalGib - memUsedGib).toFixed(0) + " GiB",
        format: (v) => v.toFixed(1) + " GiB",
        values: h.map((p) => ({ ts: p.ts, value: p.memory / 1073741824 })),
      },
      {
        name: "연구실 디스크 · 네트워크",
        key: "network",
        color: colors[3],
        detailTop: t("연구실 디스크") + " " + (labDiskUsed == null ? "N/A" : size(labDiskUsed)) + " / " + (labDiskCap == null ? "N/A" : size(labDiskCap)),
        detailSub: hs.pool_free_bytes ? t("서버 여유") + " " + size(hs.pool_free_bytes) : "",
        format: (v) => size(v) + "/s",
        values: h.map((p) => ({ ts: p.ts, value: traffic(p) })),
      },
    ];

    const overview = el("monitor-overview");
    overview.replaceChildren();
    panels.forEach((p) => {
      const card = node("section", "", "trend-card");
      const head = node("div", "", "trend-card-head");
      const button = node("button", t(p.name), "metric-title");
      button.type = "button";
      button.onclick = () => open(p.key === "network" ? "network" : "hardware");
      // Panels without a current value (network) headline the latest charted point.
      const latest = [...p.values].reverse().find((v) => v.value != null);
      const headline = p.centerMain ?? (latest ? p.format(latest.value) : "N/A");
      head.append(button, node("strong", headline, "trend-card-value"));
      card.append(head);
      card.append(
        node("p", p.detailTop + (p.detailSub ? " · " + p.detailSub : ""), "trend-card-figure"),
      );
      series(card, t(p.name), p.values, p.format, p.color, p.max);
      overview.append(card);
    });

    el("gpu-attribution").replaceChildren();
    // Only show the unattributed-work card when there is something to look at.
    if (!stale && d.gpu_attribution?.unassigned?.length) {
      window.OrviaGpuUsage.renderUnassigned(el("gpu-attribution"), d.gpu_attribution, {translate:t, stale});
    }
    renderLabs();

    const users = el("monitor-users");
    users.replaceChildren();
    d.accounts
      .filter((a) => a.lab === selectedLab)
      .forEach((a) => {
        const card = node("article", "", "account-tile");
        const button = node("button", "", "account-select");
        button.type = "button";
        const status = node(
          "span",
          "",
          "presence " + (a.running ? "online" : "offline"),
        );
        status.setAttribute("aria-label", t(a.running ? "실행 중" : "정지"));
        // Account ID ONLY in summary header
        button.append(
          status,
          node("strong", a.user),
          node("span", "›", "account-arrow"),
        );
        button.onclick = () => open("account", a.lab + "/" + a.user);
        card.append(button);
        window.OrviaGpuUsage.renderAccount(card, a.gpu_usage, {translate:t, stale});
        if (sharedLab(a.lab)) {
          const own = a.memory_used;
          if (own != null) card.append(node("p", t("메모리") + " " + size(own), "metric-caption"));
          card.append(node("p", "CPU · " + (own == null ? "RAM · " : "") + t("네트워크") + ": " + t("개별 집계 미지원"), "metric-caption"));
          card.append(node("p", t("CPU·네트워크는 공용 컨테이너 기준이며, GPU와 메모리는 확인된 프로세스의 계정별 수치입니다."), "muted"));
          users.append(card);
          return;
        }
        const p = h.map((row) => {
          const match = row.accounts.find((u) => u.user === a.user && u.lab === a.lab);
          return {
            ts: row.ts,
            value: match?.cpu == null ? null : match.cpu / 100,
          };
        });
        series(
          card,
          a.user + " · CPU",
          p,
          (v) => v.toFixed(2) + " " + t("코어"),
          a.running ? colors[0] : "var(--muted)",
          d.cpu_count,
        );
        card.append(node("span", t("CPU 사용 추이"), "metric-caption"));
        meter(card, "메모리", memoryBytes(a.memory), d.memory_total, size);
        const rates = a.rates;
        const traffic = node("button", t("네트워크 상세"), "secondary");
        V.hint(
          traffic,
          t("수신") +
            " " +
            size(rates?.rx) +
            "/s · " +
            t("송신") +
            " " +
            size(rates?.tx) +
            "/s",
        );
        traffic.onclick = () => open("network-account", a.lab + "/" + a.user);
        card.append(traffic);
        users.append(card);
      });
    el("selected-gpu-unassigned").replaceChildren();
    window.OrviaGpuUsage.renderUnassigned(el("selected-gpu-unassigned"), d.gpu_attribution, {translate:t, stale, lab:selectedLab});
    renderNetwork(el("network-ranking"), selectedLab);
    renderUsage();
    if (el("monitor-detail").open) renderDetail();
  }
  function renderNetwork(target, lab = null) {
    target.replaceChildren();
    const sharedLabs = data.latest.disks.filter((s) =>
      (lab === null || s.lab === lab) && sharedLab(s.lab));
    sharedLabs.forEach((s) => {
      const box = node("section", "", "metric-card");
      box.append(node("strong", s.title + " · " + t("공용 컨테이너 전체 사용량")),
        node("p", sharedNetworkText(s.lab)),
        node("p", t("개별 집계 미지원"), "muted"));
      target.append(box);
    });
    const usage = (data.network_usage || []).filter(
      (a) => (lab === null || a.lab === lab) && !sharedLab(a.lab),
    );
    const max = Math.max(1, ...usage.map((a) => a.rx + a.tx));
    usage.forEach((a) => {
      const button = node("button", "", "network-account");
      button.type = "button";
      button.append(node("strong", a.user));
      const rxW = (100 * a.rx) / max;
      const txW = (100 * a.tx) / max;
      const bar = V.svg("svg", {
        class: "network-bar-svg",
        viewBox: "0 0 100 14",
        preserveAspectRatio: "none",
        "aria-hidden": "true",
      });
      bar.append(
        V.svg("rect", { class: "net-svg-bg", x: 0, y: 0, width: 100, height: 14, rx: 5 }),
        V.svg("rect", { class: "net-svg-rx", x: 0, y: 0, width: rxW.toFixed(2), height: 14 }),
        V.svg("rect", { class: "net-svg-tx", x: rxW.toFixed(2), y: 0, width: txW.toFixed(2), height: 14 }),
      );
      button.append(bar, node("span", a.seconds ? "›" : "N/A"));
      V.hint(
        button,
        () =>
          a.user +
          "\n" +
          t("수신") +
          " " +
          (a.seconds ? size(a.rx) : "N/A") +
          " · " +
          t("송신") +
          " " +
          (a.seconds ? size(a.tx) : "N/A"),
      );
      button.onclick = () => open("network-account", a.lab + "/" + a.user);
      target.append(button);
    });
  }
  function networkDetail(body, a) {
    const list = node("dl", "", "detail-values");
    row(list, "기간 수신량", a.seconds ? size(a.rx) : "N/A");
    row(list, "기간 송신량", a.seconds ? size(a.tx) : "N/A");
    row(
      list,
      "수신 / 송신 패킷",
      a.seconds
        ? a.rx_packets.toLocaleString() + " / " + a.tx_packets.toLocaleString()
        : "N/A",
    );
    row(list, "최고 전송률", a.seconds ? size(a.peak) + "/s" : "N/A");
    row(
      list,
      "최고 전송 시점",
      a.peak_ts ? new Date(a.peak_ts * 1000).toLocaleString() : "N/A",
    );
    row(list, "집계 시간", (a.seconds / 3600).toFixed(2) + " h");
    row(
      list,
      "패킷 오류 / 드롭",
      a.seconds ? a.errors + " / " + a.drops : "N/A",
    );
    body.append(
      list,
      node(
        "p",
        t(
          "확인된 연속 기록만 합산합니다. 재시작·수집 공백은 제외하며 최고 전송률은 수집 간격의 평균입니다.",
        ),
        "muted",
      ),
    );
    const grid = node("div", "", "network-detail-charts");
    const scale = Math.max(
      1,
      ...data.history.flatMap((p) => {
        const u = p.accounts.find((u) => u.user === a.user && u.lab === a.lab);
        return [u?.rx || 0, u?.tx || 0];
      }),
    );
    ["rx", "tx"].forEach((key, i) => {
      const card = node("section", "", "metric-card");
      card.append(node("h3", t(key === "rx" ? "수신" : "송신")));
      series(
        card,
        t(key === "rx" ? "수신" : "송신"),
        data.history.map((p) => ({
          ts: p.ts,
          value:
            p.accounts.find((u) => u.user === a.user && u.lab === a.lab)?.[
              key
            ] ?? null,
        })),
        (v) => size(v) + "/s",
        colors[i],
        scale,
      );
      grid.append(card);
    });
    body.append(grid, node("h3", t("패킷 오류·드롭 기록")));
    if (!a.incidents.length)
      body.append(
        node("p", t(a.seconds ? "선택 기간 내 기록 없음" : "수집 대기")),
      );
    [...a.incidents]
      .reverse()
      .forEach((e) =>
        body.append(
          node(
            "p",
            new Date(e.ts * 1000).toLocaleString() +
              " · " +
              t("오류") +
              " " +
              e.errors +
              " · " +
              t("드롭") +
              " " +
              e.drops,
          ),
        ),
      );
  }
  // Per-lab and per-account totals for the selected period (usage_log.py).
  let usageMetric = "network",
    usageQuery = "hours=2";
  const english = () => document.documentElement.lang === "en";
  const amount = (n) => (n == null ? "—" : n === 0 ? "0" : size(n));
  const duration = (s) =>
    s == null
      ? "—"
      : s < 3600
        ? Math.round(s / 60) + (english() ? " min" : "분")
        : (s / 3600).toFixed(1) + (english() ? " h" : "시간");
  const cores = (pct) =>
    pct == null ? "—" : (pct / 100).toFixed(1) + (english() ? " cores" : "코어");
  const mib = (v) => (v == null ? "—" : amount(v * 1048576));
  const when = (ts) =>
    ts
      ? new Date(ts * 1000).toLocaleString(english() ? "en-US" : "ko-KR", {
          month: "short",
          day: "numeric",
          hour: "2-digit",
          minute: "2-digit",
          hourCycle: "h23",
        })
      : "—";
  const signed = (n) => (n > 0 ? "+" : "−") + amount(Math.abs(n));
  const USAGE = {
    network: {
      scopes: ["account", "shared_container"],
      value: (r) => r.rx + r.tx,
      text: (r) => t("수신") + " " + amount(r.rx) + " · " + t("송신") + " " + amount(r.tx),
      peak: (r) => r.network_peak_ts && when(r.network_peak_ts) + " · " + amount(r.network_peak) + "/s",
      lab: (l) => t("합계") + " " + amount(l.rx + l.tx),
      labValue: (l) => l.rx + l.tx,
    },
    gpu: {
      scopes: ["account", "shared_member"],
      value: (r) => r.gpu_busy,
      text: (r) => duration(r.gpu_busy) + " " + t("점유") + " · " + t("최고") + " " + mib(r.gpu_peak),
      peak: (r) => r.gpu_peak_ts && when(r.gpu_peak_ts) + " · " + mib(r.gpu_peak),
      lab: (l) => t("점유 시간 합계") + " " + duration(l.gpu_busy),
      labValue: (l) => l.gpu_busy,
    },
    memory: {
      scopes: ["account", "shared_container", "shared_member"],
      value: (r) => r.memory_avg,
      text: (r) => t("기간 평균") + " " + amount(r.memory_avg) + " · " + t("최고") + " " + amount(r.memory_peak),
      peak: (r) => r.memory_peak_ts && when(r.memory_peak_ts) + " · " + amount(r.memory_peak),
      lab: (l) => t("기간 평균 합계") + " " + amount(l.memory_avg),
      labValue: (l) => l.memory_avg,
    },
    disk: {
      scopes: ["account", "shared_container"],
      value: (r) => r.read + r.write,
      text: (r) => t("읽기") + " " + amount(r.read) + " · " + t("쓰기") + " " + amount(r.write),
      peak: (r) => r.io_peak_ts && when(r.io_peak_ts) + " · " + amount(r.io_peak) + "/s",
      lab: (l) => t("합계") + " " + amount(l.read + l.write),
      labValue: (l) => l.read + l.write,
    },
    storage: {
      scopes: ["account", "shared_member"],
      value: (r) => r.storage_last,
      text: (r) =>
        amount(r.storage_last) +
        (r.storage_change ? " · " + t("기간 중") + " " + signed(r.storage_change) : ""),
      peak: (r) => r.storage_last_ts && t("조사 시각") + " " + when(r.storage_last_ts),
      lab: (l) =>
        t("연구실 전체") + " " + amount(l.used_last) +
        (l.storage_change ? " · " + t("기간 중") + " " + signed(l.storage_change) : ""),
      labValue: (l) => l.used_last,
    },
    cpu: {
      scopes: ["account", "shared_container"],
      value: (r) => r.cpu_avg,
      text: (r) => t("기간 평균") + " " + cores(r.cpu_avg) + " · " + t("최고") + " " + cores(r.cpu_peak),
      peak: (r) => r.cpu_peak_ts && when(r.cpu_peak_ts) + " · " + cores(r.cpu_peak),
      lab: (l) => t("기간 평균 합계") + " " + cores(l.cpu_avg),
      labValue: (l) => l.cpu_avg,
    },
  };
  function renderUsage() {
    const usage = data?.usage,
      panel = el("usage-panel");
    panel.hidden = !usage;
    el("usage-csv").href = "/api/telemetry/usage.csv?" + usageQuery;
    if (!usage) return;
    panel.querySelectorAll("[data-metric]").forEach((b) =>
      b.setAttribute("aria-pressed", String(b.dataset.metric === usageMetric)),
    );
    const m = USAGE[usageMetric],
      titles = Object.fromEntries((data.latest?.disks || []).map((d) => [d.lab, d.title])),
      rows = usage.subjects.filter((r) => m.scopes.includes(r.scope)),
      max = Math.max(1, ...rows.map((r) => m.value(r) || 0)),
      body = el("usage-rows");
    body.replaceChildren();
    const labs = [...usage.labs].sort((a, b) => (m.labValue(b) || 0) - (m.labValue(a) || 0));
    labs.forEach((l) => {
      const mine = rows
        .filter((r) => r.lab === l.lab)
        // A shared container's own row first; its users' rows break it down.
        .sort((a, b) =>
          (b.scope === "shared_container") - (a.scope === "shared_container") ||
          (m.value(b) || 0) - (m.value(a) || 0));
      const used = mine.filter((r) => m.value(r) > 0),
        idle = mine.filter((r) => !(m.value(r) > 0));
      if (!mine.length && m.labValue(l) == null) return;
      const head = node("tr", "", "usage-lab-row"),
        name = node("th", "");
      name.scope = "rowgroup";
      name.append(node("strong", titles[l.lab] || l.lab));
      head.append(name, node("td", m.lab(l)), node("td", ""));
      body.append(head);
      used.forEach((r) => {
        const tr = node("tr", "", "usage-row"),
          who = node("td", "", "usage-who"),
          value = node("td", "", "usage-value");
        who.append(
          node("span", r.scope === "shared_container" ? t("공용 컨테이너 전체") : r.user),
        );
        if (r.scope === "shared_member") who.append(node("small", t("공용 컨테이너 사용자")));
        value.append(flatBar((100 * m.value(r)) / max), node("span", m.text(r)));
        tr.append(who, value, node("td", m.peak(r) || "—", "usage-peak"));
        body.append(tr);
      });
      if (idle.length) {
        const tr = node("tr", "", "usage-idle"),
          cell = node("td", t("기록 없음") + " · " + idle.map((r) => r.scope === "shared_container" ? t("공용 컨테이너 전체") : r.user).join(", "));
        cell.colSpan = 3;
        tr.append(cell);
        body.append(tr);
      }
    });
    const notes = [t("집계 구간") + " " + when(usage.from_ts) + " – " + when(usage.to_ts)];
    if (!usage.complete) notes.push(t("이 기간의 앞부분은 계정별 사용량이 기록되기 전입니다."));
    if (usage.subjects.some((r) => r.scope === "shared_container"))
      notes.push(t("공용 컨테이너는 네트워크·디스크·CPU를 계정별로 나눌 수 없어 컨테이너 전체로 기록합니다."));
    if (usageMetric === "gpu")
      notes.push(t("점유 시간은 GPU 메모리를 잡고 있던 시간입니다. 계산을 쉬고 있던 시간도 들어갑니다."));
    if (usageMetric === "memory")
      notes.push(
        t("메모리는 프로그램이 쓰고 있는 양입니다. 필요하면 바로 비워지는 파일 캐시는 빼고, 여러 프로세스가 함께 쓰는 부분은 한 번만 셉니다."),
        t("이 기준으로 기록한 시간만 평균에 넣습니다."),
      );
    if (usageMetric === "storage")
      notes.push(
        t("저장 공간은 몇 시간마다 낮은 우선순위로 조사한 폴더 크기입니다."),
        t("늘거나 준 양은 이 기간에 두 번 이상 조사한 계정에만 표시합니다."),
      );
    el("usage-coverage").textContent = notes.join(" ");
  }
  el("usage-panel").querySelectorAll("[data-metric]").forEach((b) => {
    b.onclick = () => {
      usageMetric = b.dataset.metric;
      renderUsage();
    };
  });
  function open(kind, user = null) {
    dialogKind = kind;
    selected = user;
    V.hide();
    renderDetail();
    if (!el("monitor-detail").open) el("monitor-detail").showModal();
  }
  function row(list, label, value) {
    const box = node("div", "", "detail-value");
    box.append(node("dt", t(label)), node("dd", value));
    list.append(box);
  }
  function renderDetail() {
    if (!data?.latest) return;
    const body = el("detail-body");
    body.replaceChildren();
    const d = data.latest;
    let title = "";
    if (dialogKind === "network") {
      title = t("네트워크 사용량");
      renderNetwork(body);
    } else if (dialogKind === "network-account") {
      const a = (data.network_usage || []).find(
        (a) => a.lab + "/" + a.user === selected,
      );
      if (!a) return;
      title = a.user + " · " + t("네트워크");
      if (sharedLab(a.lab)) {
        body.append(node("p", t("개별 집계 미지원")));
        el("detail-title").textContent = title;
        return;
      }
      networkDetail(body, a);
    } else if (dialogKind === "account") {
      const a = d.accounts.find((a) => a.lab + "/" + a.user === selected);
      if (!a) return;
      title = a.user;
      window.OrviaGpuUsage.renderAccount(body, a.gpu_usage, {translate:t,
        stale:!data.historical && Date.now()/1000-d.ts>180});
      if (sharedLab(a.lab)) {
        const list = node("dl", "", "detail-values");
        row(list, "공용 컨테이너", t(a.running ? "실행 중" : "정지"));
        for (const label of ["CPU 사용량", "메모리", "네트워크", "디스크 읽기 / 쓰기", "주요 프로세스"]) {
          row(list, label, label === "메모리" && a.memory_used != null ? size(a.memory_used) : t("개별 집계 미지원"));
        }
        body.append(list, node("p", t("CPU·네트워크는 공용 컨테이너 기준이며, GPU와 메모리는 확인된 프로세스의 계정별 수치입니다."), "muted"));
        const link = node("a", t("연구실"), "button");
        link.href = "/labs/" + encodeURIComponent(a.lab);
        body.append(link);
        el("detail-title").textContent = title;
        return;
      }
      const list = node("dl", "", "detail-values");
      row(list, "상태", t(a.running ? "실행 중" : "정지"));
      row(
        list,
        "CPU 사용량",
        a.cpu == null ? "N/A" : (a.cpu / 100).toFixed(2) + " " + t("코어"),
      );
      row(list, "메모리", a.memory || "N/A");
      row(list, "연구실", d.disks.find((s) => s.lab === a.lab)?.title || a.lab);
      row(
        list,
        "수신 / 송신",
        a.rates ? size(a.rates.rx) + "/s / " + size(a.rates.tx) + "/s" : "N/A",
      );
      row(
        list,
        "패킷 / 초",
        a.rates ? (a.rates.rx_packets + a.rates.tx_packets).toFixed(1) : "N/A",
      );
      row(list, "디스크 읽기 / 쓰기", a.block_io || "N/A");
      row(
        list,
        "패킷 오류 / 드롭",
        a.network ? a.network.errors + " / " + a.network.drops : "N/A",
      );
      body.append(
        list,
        node("h3", t("주요 프로세스")),
        node(
          "p",
          a.processes.map((p) => p.name + " ×" + p.count).join(" · ") || "—",
        ),
      );
      const link = node("a", t("계정 관리"), "button");
      link.href = "/labs/" + encodeURIComponent(a.lab) + "/accounts#account-" + encodeURIComponent(a.user);
      body.append(link);
      const filesLink = node("a", t("저장공간 분석"), "button secondary");
      filesLink.href = "/labs/" + encodeURIComponent(a.lab) + "/files";
      body.append(filesLink);
      const net = node("button", t("네트워크 상세"), "secondary");
      net.onclick = () => open("network-account", a.lab + "/" + a.user);
      body.append(net);
      body.append(node("h3", t("CPU 사용 추이")));
      series(
        body,
        "CPU",
        data.history.map((p) => {
          const match = p.accounts.find((u) => u.lab + "/" + u.user === selected);
          return {
            ts: p.ts,
            value: match?.cpu == null ? null : match.cpu / 100,
          };
        }),
        (v) => v.toFixed(2) + " " + t("코어"),
        colors[0],
      );
    } else if (dialogKind === "hardware") {
      title = t("하드웨어 상태");
      const grid = node("div", "", "monitor-hardware");
      d.gpus.forEach((g) => {
        const box = node("div");
        box.append(
          node("strong", "GPU " + g.index),
          node(
            "span",
            (g.util ?? "N/A") + "% · " + (g.temperature ?? "N/A") + " °C",
          ),
          node("span", (g.used ?? "N/A") + " / " + (g.total ?? "N/A") + " MiB"),
          node("span", (g.power ?? "N/A") + " W"),
        );
        grid.append(box);
      });
      d.disks.forEach((s) => {
        const box = node("div");
        box.append(
          node("strong", s.title),
          node(
            "span",
            s.mounted
              ? size(s.used) + " / " + size(s.capacity)
              : t("저장공간 연결 끊김"),
          ),
        );
        grid.append(box);
      });
      body.append(grid);
    } else if (dialogKind === "events") {
      title = t("상태 변경 기록");
      const names = {
        started: "환경 시작",
        stopped: "환경 정지",
        restarted: "환경 재시작",
        mount_missing: "저장공간 연결 끊김",
        storage_high: "저장공간 90% 이상",
      };
      data.events.forEach((e) =>
        body.append(
          node(
            "p",
            new Date(e.ts * 1000).toLocaleString() +
              " · " +
              e.subject +
              " · " +
              t(names[e.kind] || e.kind),
          ),
        ),
      );
      if (!data.events.length) body.append(node("p", t("상태 변경 기록 없음")));
    } else if (dialogKind === "health") {
      title = t("상태 확인");
      const messages = issues();
      body.append(
        ...(messages.length ? messages : [t("모든 환경 실행 중")]).map((s) =>
          node("p", s),
        ),
      );
    } else {
      title = t("집계 기준");
      body.append(
        node(
          "p",
          t("상세 기록") +
            " " +
            data.settings.raw_days +
            " " +
            t("일") +
            " · " +
            t("전체 보관 기간") +
            " " +
            data.settings.archive_days +
            " " +
            t("일"),
        ),
        node(
          "p",
          t(
            "CPU 사용량은 논리 CPU 개수로 환산합니다. 송수신량은 컨테이너 네트워크 인터페이스 기준이며 패킷 본문·접속 목적지·명령 인자·파일 내용은 수집하지 않습니다. 실행 상태는 외부 SSH 접속 성공 여부를 뜻하지 않습니다. 프로세스 이름만으로 연구 내용이나 작업 목적을 판단하지 않습니다.",
          ),
        ),
      );
    }
    el("detail-title").textContent = title;
  }
  el("detail-close").onclick = () => el("monitor-detail").close();
  el("lab-users-close").onclick = () => {
    selectedLab = null;
    el("lab-users-panel").hidden = true;
    el("monitor-labs")?.querySelectorAll(".selected").forEach((n) => n.classList.remove("selected"));
  };
  el("monitor-detail").addEventListener("close", V.hide);
  el("monitor-hardware-open").onclick = () => open("hardware");
  el("monitor-events-open").onclick = () => open("events");
  el("monitor-info-open").onclick = () => open("info");
  el("monitor-health").onclick = () => data?.latest && open("health");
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
        const start = new Date(el("history-start").value + "T00:00:00");
        const end = new Date(el("history-end").value + "T00:00:00");
        end.setDate(end.getDate() + 1);
        if (
          !Number.isFinite(+start) ||
          !Number.isFinite(+end) ||
          end <= start ||
          end - start > 31 * 86400000
        )
          throw Error(t("날짜 범위는 최대 31일입니다."));
        query =
          "start=" +
          Math.floor(+start / 1000) +
          "&end=" +
          Math.floor(+end / 1000);
      }
      const r = await fetch("/api/telemetry?" + query);
      if (!r.ok) throw Error(t("지표를 불러오지 못했습니다."));
      const next = await r.json();
      if (sequence !== loadSequence) return;
      data = next;
      usageQuery = query;
      render();
    } catch (e) {
      el("monitor-error").textContent = e.message;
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
    dateValue = new Date(+today - today.getTimezoneOffset() * 60000)
      .toISOString()
      .slice(0, 10);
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
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": el("retention-form").elements.csrf.value,
        },
        body: JSON.stringify({
          raw_days: Number(el("raw-days").value),
          archive_days: Number(el("archive-days").value),
        }),
      });
      if (!r.ok) throw Error(t("저장 실패"));
      const cfg = await r.json();
      if (data) data.settings = cfg;
      el("retention-result").textContent = t(
        "저장되었습니다. 다음 수집부터 적용됩니다.",
      );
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
