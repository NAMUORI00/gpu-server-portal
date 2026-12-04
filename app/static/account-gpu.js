(() => {
  const root = document.querySelector("[data-gpu-lab]");
  if (!root) return;
  const t = (s) => typeof tr === "function" ? tr(s) : s;
  const summary = document.querySelector("[data-gpu-unassigned]");
  let timer, busy = false;
  function render(data) {
    const stale = !data.ts || Date.now() / 1000 - data.ts > 180;
    root.querySelectorAll("[data-account-gpu]").forEach((target) => {
      const account = (data.accounts || []).find((a) => a.user === target.dataset.accountGpu);
      target.replaceChildren();
      window.OrviaGpuUsage.renderAccount(target, account?.gpu_usage, {translate:t, stale});
    });
    if (summary) {
      summary.replaceChildren();
      window.OrviaGpuUsage.renderUnassigned(summary, data.gpu_attribution, {translate:t, stale});
    }
  }
  async function refresh() {
    clearTimeout(timer);
    if (busy || document.hidden) return;
    busy = true;
    try {
      const r = await fetch("/api/lab-usage/" + encodeURIComponent(root.dataset.gpuLab));
      if (!r.ok) throw Error();
      render(await r.json());
    } catch (_) { render({}); }
    finally { busy = false; timer = setTimeout(refresh, 60000); }
  }
  document.addEventListener("visibilitychange", () => { clearTimeout(timer); if (!document.hidden) refresh(); });
  refresh();
})();
