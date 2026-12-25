/* One container: what it uses now, measured every 10 seconds, and its last log lines. */
(async () => {
  const root = document.getElementById("docker-metrics"),
    auto = document.getElementById("docker-auto"),
    status = document.getElementById("docker-sample-status"),
    U = window.OrviaUnits,
    first = JSON.parse(root.dataset.sample),
    api = "/api/docker/" + root.dataset.cid;
  await (window.orviaTrReady || Promise.resolve());
  const t = (key) => (typeof tr === "function" ? tr(key) : key);

  const put = (key, text) => (root.querySelector('[data-metric="' + key + '"]').textContent = text);

  function render(d) {
    const s = d.stats || {},
      cpu = parseFloat(s.CPUPerc),
      [used, limit] = U.dockerBytes(s.MemUsage),
      [received, sent] = U.dockerBytes(s.NetIO),
      [readBytes, written] = U.dockerBytes(s.BlockIO),
      off = d.state !== "running",
      say = (missing, text) => (off ? t("꺼져 있어 재지 않음") : missing ? t("재지 못함") : text);
    put("cpu", say(Number.isNaN(cpu), U.cores(cpu / 100)));
    put("memory", say(used == null, U.memoryPair(used / U.GIB, limit == null ? null : limit / U.GIB)));
    put("gpu_memory", say(d.gpu_memory == null, U.memoryMib(d.gpu_memory)));
    put("network", say(received == null, t("받음") + " " + U.transfer(received) + ", " + t("보냄") + " " + U.transfer(sent)));
    put("disk", say(readBytes == null, t("읽음") + " " + U.transfer(readBytes) + ", " + t("씀") + " " + U.transfer(written)));
    put("processes", say(s.PIDs == null, s.PIDs));
    document.getElementById("docker-devices").replaceChildren(
      ...(d.gpus.length ? d.gpus : [null]).map((g) => {
        const row = document.createElement("tr");
        const cell = (label, text, cls) => {
          const td = document.createElement("td");
          if (cls) td.className = cls;
          if (label) {
            const name = document.createElement("span");
            name.className = "cell-label";
            name.textContent = t(label);
            td.append(name);
          }
          const value = document.createElement("span");
          value.textContent = text;
          td.append(value);
          row.append(td);
          return td;
        };
        if (!g) cell("", t("연결된 GPU가 없습니다.")).colSpan = 3;
        else {
          cell("", "GPU " + g.index, "cell-title");
          cell("사용률", U.percent(g.util));
          cell("GPU 메모리", U.memoryPair(g.used / 1024, g.total / 1024));
        }
        return row;
      }),
    );
    const lines = d.processes.map((p) => "GPU " + p.gpu + " · " + p.command + " · PID " + p.pid + " · " + U.memoryMib(p.memory));
    document.getElementById("docker-processes").replaceChildren(
      ...(lines.length ? lines : [t("없습니다.")]).map((line) => {
        const p = document.createElement("p");
        p.textContent = line;
        return p;
      }),
    );
  }

  async function read(kind) {
    const res = await fetch(api + "/" + kind, { cache: "no-store" });
    if (!res.ok) throw new Error(String(res.status));
    return res.json();
  }
  async function refresh() {
    if (auto.checked && !document.hidden) {
      try {
        const data = await read("metrics");
        if (first.state !== data.state || first.started !== data.started) {
          window.location.reload();
          return;
        }
        render(data);
        window.orviaSeen?.(Date.now());
        status.textContent = t("{time}에 잰 값").replace("{time}", U.clock(Date.now()));
      } catch {
        status.textContent = t("새 값을 받지 못했습니다. 마지막 값을 보여 줍니다.");
      }
    }
    window.setTimeout(refresh, 10000);
  }

  const started = new Date(first.started);
  document.getElementById("docker-started").textContent = started.getFullYear() > 1 ? U.when(started) : t("켜진 적 없음");
  render(first);
  window.setTimeout(refresh, 10000);
  document.getElementById("docker-logs").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const out = document.getElementById("docker-log-output");
    button.disabled = true;
    try {
      const logs = await read("logs");
      out.textContent = (logs.text || t("로그가 없습니다.")) + (logs.truncated ? "\n" + t("(길어서 앞부분만 보여 줍니다)") : "");
    } catch {
      out.textContent = t("로그를 읽지 못했습니다.");
    } finally {
      out.hidden = false;
      button.disabled = false;
    }
  });
})();
