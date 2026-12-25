(async () => {
  const root = document.getElementById("usage-view");
  if (!root) return;
  await (window.orviaTrReady || Promise.resolve());
  const U = window.OrviaUnits,
    P = window.OrviaParts,
    el = (id) => document.getElementById(id);
  let path = "",
    parent = "",
    moved = false,
    timer;

  function navigate(next) {
    path = next;
    moved = true;
    clearTimeout(timer);
    load();
  }
  el("usage-up").onclick = () => navigate(parent);

  // One line: name, share of what is listed, amount. A folder opens when it is pressed.
  function row(name, bytes, whole, target) {
    const line = document.createElement(target === null ? "div" : "button");
    line.className = "usage-row";
    const pct = (100 * bytes) / Math.max(1, whole);
    const title = document.createElement("strong"),
      amount = document.createElement("span");
    title.textContent = name;
    amount.textContent = U.diskBytes(bytes) + ", " + U.percent(pct);
    line.append(title, P.bar(pct, "차지하는 비율", false), amount);
    if (target !== null) {
      line.type = "button";
      line.onclick = () => navigate(target);
    }
    return line;
  }

  function render(d) {
    const back = P.place(el("usage-rows"));
    parent = d.parent;
    el("usage-time").textContent = tr("{time}에 잰 값").replace("{time}", U.when(d.scanned_at * 1000));
    const pct = d.capacity ? (100 * d.used) / d.capacity : NaN;
    el("usage-amount").textContent = U.diskPair(d.used / 1e9, d.capacity / 1e9) + " (" + U.percent(pct) + ")";
    el("usage-room").replaceChildren(P.room(pct));
    P.setBar(el("usage-bar"), pct);
    el("usage-path-head").hidden = !path;
    el("usage-path").textContent = d.root + "/" + path;
    el("usage-hint").hidden = Boolean(path);
    if (path) el("usage-rows").replaceChildren(...d.entries.map((e) => row(e.name, e.bytes, d.selected, e.directory ? e.path : null)));
    else {
      const other = Math.max(0, d.used - d.accounts.reduce((sum, a) => sum + a.bytes, 0));
      el("usage-rows").replaceChildren(
        ...d.accounts.map((a) => row(a.name, a.bytes, d.used, a.path)),
        row(tr(d.partial ? "재지 못한 파일과 그 밖의 파일" : "그 밖의 파일과 관리 영역"), other, d.used, null),
      );
    }
    // The pressed folder is gone from the list: go on from the way back up, or from the first account.
    if (moved) (path ? el("usage-up") : el("usage-rows").querySelector("button"))?.focus({ preventScroll: true });
    else back();
    moved = false;
    el("usage-state").textContent = tr(
      path && !d.entries.length
        ? "더 안쪽은 재지 않습니다. 네 단계까지만 잽니다."
        : d.partial
          ? "일부 폴더는 재지 못했습니다."
          : d.refreshing
            ? "지난번에 잰 값입니다. 다시 재고 있습니다."
            : "",
    );
  }
  function schedule(delay) {
    timer = setTimeout(() => (document.hidden ? schedule(60000) : load()), delay);
  }
  async function load() {
    let delay = 60000;
    try {
      const r = await fetch("/api/storage-usage/" + encodeURIComponent(root.dataset.lab) + "?path=" + encodeURIComponent(path)),
        d = await r.json();
      if (!r.ok) throw Error(d.error);
      if (d.state !== "ready") {
        el("usage-state").textContent = tr(
          d.state === "queued"
            ? "다른 연구실을 재고 있어 차례를 기다립니다."
            : d.state === "unavailable"
              ? "지금은 재지 못했습니다. 1분 뒤에 다시 잽니다."
              : "폴더 크기를 재고 있습니다.",
        );
        delay = d.state === "unavailable" ? 60000 : 4000;
        return;
      }
      render(d);
      if (d.refreshing) delay = 4000;
    } catch (e) {
      el("usage-state").textContent = tr(e.message);
    } finally {
      schedule(delay);
    }
  }
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      clearTimeout(timer);
      load();
    }
  });
  load();
})();
