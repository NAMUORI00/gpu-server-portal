/* One container outside the labs: what it uses now, measured every 10 seconds while the page is in sight, and its last log lines. */
(async () => {
  const root = document.getElementById("docker-live"),
    time = document.getElementById("docker-time"),
    gpus = document.querySelector("#docker-gpus tbody"),
    U = window.OrviaUnits,
    P = window.OrviaParts,
    first = JSON.parse(root.dataset.sample),
    api = "/api/docker/" + root.dataset.cid;
  await window.orviaTrReady;

  // One figure of the strip: the amount, the whole beside it and how much of it is taken.
  function put(key, amount, whole = "", pct = null) {
    const box = root.querySelector('[data-use="' + key + '"]'),
      bar = box.querySelector("progress");
    box.querySelector("strong").textContent = amount;
    box.querySelector(".amount > span").textContent = whole;
    if (bar) P.setBar(bar, pct);
  }
  function cell(row, label, cls, ...content) {
    const td = document.createElement("td");
    td.className = cls;
    if (label) {
      const name = document.createElement("span");
      name.className = "cell-label";
      name.textContent = tr(label);
      td.append(name);
    }
    td.append(...content);
    row.append(td);
  }
  function withBar(text, pct, label, full = false) {
    const node = document.createElement("span");
    node.className = "with-bar";
    node.append(text, P.bar(pct, label, full));
    return node;
  }

  function render({ stats, gpu_memory: held, gpus: cards, processes }) {
    const cores = U.cores(stats?.CPUPerc ? parseFloat(stats.CPUPerc) / 100 : null),
      long = /^(\D+[\d.]+) (.+)$/.exec(cores),
      [used, limit] = U.dockerBytes(stats?.MemUsage),
      traffic = U.dockerBytes(stats?.NetIO),
      total = cards.reduce((sum, card) => sum + card.total, 0);
    // "Under 0.1 cores" is long for a figure: there the unit stands beside the number.
    put("cpu", long ? long[1] : cores, long ? long[2] : "");
    put("memory", U.memoryBytes(used), limit ? "/ " + U.memoryBytes(limit) : "", (used / limit) * 100);
    root.querySelectorAll('[data-use="network"] dd').forEach((dd, i) => (dd.textContent = U.transfer(traffic[i])));
    if (!gpus) return;
    put("gpu", U.memoryMib(held), "/ " + U.memoryMib(total), (held / total) * 100);
    const rows = [];
    for (const card of cards) {
      const row = document.createElement("tr");
      cell(row, "", "cell-title", "GPU " + card.index);
      cell(row, "사용률", "", withBar(U.percent(card.util), card.util, "사용률"));
      cell(row, "GPU 메모리", "", withBar(U.memoryPair(card.used / 1024, card.total / 1024), (card.used / card.total) * 100, "GPU 메모리", true));
      rows.push(row);
      // Under a GPU the programs of this container that hold memory on it.
      for (const own of processes.filter((one) => one.gpu === card.index)) {
        const line = document.createElement("tr"),
          name = document.createElement("span");
        line.className = "is-part";
        name.translate = false;
        name.textContent = own.command;
        cell(line, "", "cell-title", name);
        cell(line, "", "is-blank");
        cell(line, "GPU 메모리", "", U.memoryMib(own.memory));
        rows.push(line);
      }
    }
    gpus.replaceChildren(...rows);
  }

  async function read(kind) {
    const res = await fetch(api + "/" + kind, { cache: "no-store" });
    if (!res.ok) throw new Error(String(res.status));
    return res.json();
  }
  let seen = Date.now();
  const say = (late) =>
    time.replaceChildren(...(late ? [P.state("is-warn", "새 값을 받지 못함")] : []), tr("{time} 기준").replace("{time}", U.clock(seen)));
  async function refresh() {
    if (!document.hidden) {
      try {
        const now = await read("metrics");
        if (first.state !== now.state || first.started !== now.started) return window.location.reload();
        render(now);
        seen = Date.now();
        window.orviaSeen?.(seen);
        say(false);
      } catch {
        say(true);
      }
    }
    window.setTimeout(refresh, 10000);
  }
  render(first);
  say(false);
  window.setTimeout(refresh, 10000);

  document.getElementById("docker-logs").addEventListener("click", async (event) => {
    const button = event.currentTarget,
      frame = document.getElementById("docker-log"),
      copy = document.getElementById("docker-copy"),
      out = frame.querySelector("pre");
    button.disabled = true;
    const logs = await read("logs").catch(() => null);
    out.textContent = !logs ? tr("로그를 읽지 못했습니다.") : (logs.text || tr("로그가 없습니다.")) + (logs.truncated ? "\n" + tr("(길어서 앞부분만 보여 줍니다)") : "");
    copy.dataset.copy = logs?.text || "";
    copy.hidden = !logs?.text;
    frame.hidden = button.disabled = false;
    out.scrollTop = out.scrollHeight;
  });
})();
