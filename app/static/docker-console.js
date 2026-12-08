(() => {
  const root = document.getElementById("docker-metrics");
  const auto = document.getElementById("docker-auto");
  const status = document.getElementById("docker-sample-status");
  const t = (key) => typeof tr === "function" ? tr(key) : key;
  const api = "/api/docker/" + root.dataset.cid;
  async function read(kind) {
    const res = await fetch(api + "/" + kind, { cache: "no-store" });
    if (!res.ok) throw new Error(String(res.status));
    return res.json();
  }
  async function refresh() {
    if (auto.checked && !document.hidden) {
      try {
        const data = await read("metrics");
        const STATE = { running: "실행 중", exited: "중지됨", created: "만들어만 둠", paused: "일시 정지", restarting: "다시 시작 중", dead: "오류", removing: "지우는 중" };
        const values = { ...data.stats, state: t(STATE[data.state] || data.state), gpu_memory: data.gpu_memory == null ? "—" : data.gpu_memory + " MiB" };
        root.querySelectorAll("[data-metric]").forEach(node => { node.textContent = values[node.dataset.metric] ?? "—"; });
        const rows = data.gpus.map(g => {
          const row = document.createElement("tr");
          for (const value of ["GPU " + g.index, g.util + "%", g.used + " / " + g.total + " MiB"]) {
            const cell = document.createElement("td"); cell.textContent = value; row.append(cell);
          }
          return row;
        });
        document.getElementById("docker-devices").replaceChildren(...rows);
        document.getElementById("docker-processes").textContent = data.processes.map(p =>
          "GPU " + p.gpu + " · PID " + p.pid + " · " + p.command + " · " + p.memory + " MiB").join("\n") || "—";
        status.textContent = new Date().toLocaleTimeString();
        if (root.dataset.state !== data.state || root.dataset.started !== data.started) {
          window.location.reload(); return;
        }
      } catch { status.textContent = t("갱신 실패 · 마지막 조회값"); }
    }
    window.setTimeout(refresh, 10000);
  }
  window.setTimeout(refresh, 10000);
  document.getElementById("docker-logs").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const out = document.getElementById("docker-log-output");
    button.disabled = true;
    try {
      const logs = await read("logs");
      out.textContent = (logs.text || t("로그 없음")) + (logs.truncated ? "\n[… 32 KiB]" : "");
    } catch { out.textContent = t("로그 조회 실패"); }
    finally { out.hidden = false; button.disabled = false; }
  });
})();
