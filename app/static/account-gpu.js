/* What each account does on the GPUs now: one figure in its row, all of it in its window. lab-usage.js asks the server and passes the answer on. */
(() => {
  const t = (s) => (typeof tr === "function" ? tr(s) : s),
    U = window.OrviaUnits,
    G = window.OrviaGpuUsage,
    working = (d) => d.process_count > 0 || d.memory_mib > 0;

  window.orviaLabUsage = (data, stale) => {
    const devices = (user) => (stale ? null : (data.accounts || []).find((a) => a.user === user)?.gpu_usage);

    document.querySelectorAll("[data-gpu-row]").forEach((cell) => {
      const all = devices(cell.dataset.gpuRow),
        used = (all || []).filter(working),
        note = document.createElement("span"),
        held = document.createElement("span"),
        name = document.createElement("span");
      cell.replaceChildren();
      note.className = "note";
      if (used.length) {
        note.textContent = "GPU " + used.map((d) => d.index).join(", ");
        held.textContent = U.memoryMib(used.every((d) => U.missing(d.memory_mib)) ? null : used.reduce((sum, d) => sum + (d.memory_mib || 0), 0));
        cell.append(note, " ", held);
      } else if (!all || all.some((d) => d.status === "unavailable")) {
        // A phone shows no column titles.
        name.className = "on-phone";
        name.textContent = "GPU ";
        note.textContent = t("재지 못함");
        cell.append(name, note);
      }
    });

    document.querySelectorAll("[data-account-gpu]").forEach((part) => {
      const used = (devices(part.dataset.accountGpu) || []).filter(working);
      part.replaceChildren();
      if (used.length) G.renderAccount(part, used, { translate: t });
    });

    const others = document.querySelector("[data-gpu-unassigned]");
    others.replaceChildren();
    if (!stale && data.gpu_attribution?.unassigned?.length) G.renderUnassigned(others, data.gpu_attribution, { translate: t });
  };
})();
