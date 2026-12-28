/* Who takes how much of a lab's disk, folder by folder. The server measures every 15 minutes; this asks once a minute
   for what it has, and every 4 seconds only while it is measuring. */
(async () => {
  const root = document.getElementById("usage-view");
  if (!root) return;
  await (window.orviaTrReady || Promise.resolve());
  const U = window.OrviaUnits,
    P = window.OrviaParts,
    el = (id) => document.getElementById(id),
    make = (tag, cls, text) => {
      const node = document.createElement(tag);
      if (cls) node.className = cls;
      if (text !== undefined) node.textContent = text;
      return node;
    };
  let path = "",
    listed = null, // the folder whose list is on the page
    moved = false,
    timer;

  // A long name goes on in the next line after one of its underscores.
  const breakable = (name) => name.split(/(?<=_)/).flatMap((part, i) => (i ? [make("wbr"), part] : [part]));

  function navigate(next) {
    path = next;
    moved = true;
    clearTimeout(timer);
    load();
  }
  const button = (name, target) => {
    const node = make("button", "link-button");
    node.append(...breakable(name));
    node.type = "button";
    node.translate = false;
    node.dataset.key = target;
    node.onclick = () => navigate(target);
    return node;
  };

  // One line: name, share of what is listed, amount. A folder opens when its line is pressed.
  function row(name, bytes, whole, target, own = true) {
    const line = make("tr", target === null ? "" : "row-link"),
      title = make("td", own ? "cell-title cell-wrap" : ""),
      share = make("td", "is-bar"),
      size = make("td", "num nowrap", U.diskBytes(bytes)),
      go = make("td", "cell-go"),
      pair = make("span", "bar-num"),
      pct = (100 * bytes) / Math.max(1, whole);
    if (target === null) {
      title.append(...(own ? breakable(name) : [P.whole(name)]));
      title.translate = !own;
    } else {
      title.append(button(name, target));
      go.append(P.icon("next"));
    }
    pair.append(P.bar(pct, "비중", false), make("span", "", U.percent(pct)));
    share.append(pair);
    line.append(title, share, size, go);
    return line;
  }

  // The folders from the top down to this one. Each of them leads back to itself.
  function trail(d) {
    const steps = path.split("/").filter(Boolean),
      top = button("", ""),
      nodes = [top];
    top.append(make("code", "", d.root));
    steps.forEach((name, i) => {
      const last = i === steps.length - 1,
        step = make("span"),
        node = last ? make("span", "", name) : button(name, steps.slice(0, i + 1).join("/"));
      node.translate = false;
      if (last) node.setAttribute("aria-current", "true");
      step.append(P.icon("next"), node);
      nodes.push(step);
    });
    el("usage-path").replaceChildren(...nodes);
    el("usage-path").hidden = !steps.length;
  }

  function render(d) {
    const back = P.place(root);
    el("usage-time").textContent = tr(d.refreshing ? "{time} 기준(다시 재는 중)" : "{time} 기준").replace("{time}", U.when(d.scanned_at * 1000));
    trail(d);
    if (path) {
      el("usage-rows").replaceChildren(...d.entries.map((e) => row(e.name, e.bytes, d.selected, e.directory ? e.path : null)));
      if (d.remaining > 0) el("usage-rows").append(row(tr("나머지 항목"), d.remaining, d.selected, null, false));
    } else {
      const other = Math.max(0, d.used - d.accounts.reduce((sum, a) => sum + a.bytes, 0));
      el("usage-rows").replaceChildren(
        ...d.accounts.map((a) => row(a.name, a.bytes, d.used, a.path)),
        row(tr(d.partial ? "그 밖의 파일(재지 못한 파일 포함)" : "그 밖의 파일(관리 영역 포함)"), other, d.used, null, false),
      );
    }
    const empty = Boolean(path) && !d.entries.length;
    el("usage-table").hidden = empty;
    say(empty ? (path.split("/").length > 3 ? "폴더 목록은 네 단계까지(더 안쪽은 이 폴더의 크기에 포함)" : "나누어 보여 줄 항목이 없습니다.") : "");
    remark(d.partial ? "일부 폴더 재지 못함" : "");
    // The pressed folder is gone from the list: go on from the way back up, or from the first folder.
    if (moved) (path ? [...el("usage-path").querySelectorAll("button")].pop() : el("usage-rows").querySelector("button"))?.focus({ preventScroll: true });
    else back();
    moved = false;
    listed = path;
  }
  function remark(text) {
    el("usage-remark").textContent = tr(text);
    el("usage-remark").hidden = !text;
  }
  // The line that stands in the frame while there is nothing to list.
  function say(text) {
    el("usage-state").hidden = !text;
    if (text) el("usage-state").querySelector("span").textContent = tr(text);
  }
  function schedule(delay) {
    clearTimeout(timer);
    timer = setTimeout(() => (document.hidden ? schedule(60000) : load()), delay);
  }
  async function load() {
    const asked = path;
    let delay = 60000,
      problem = "지금은 재지 못했습니다. 1분 뒤에 다시 잽니다.";
    try {
      const r = await fetch("/api/storage-usage/" + encodeURIComponent(root.dataset.lab) + "?path=" + encodeURIComponent(asked)),
        d = await r.json();
      // Meanwhile another folder was opened: its own answer is on the way.
      if (asked !== path) return;
      if (!r.ok) {
        problem = d.error || problem;
        throw Error(problem);
      }
      if (d.state !== "ready") {
        listed = null;
        el("usage-table").hidden = true;
        say(
          d.state === "queued"
            ? "대기 중(다른 연구실을 재는 중)"
            : d.state === "unavailable"
              ? "폴더 크기를 재지 못했습니다. 15분 안에 다시 잽니다."
              : "폴더 크기 재는 중",
        );
        delay = d.state === "unavailable" ? 60000 : 4000;
        return;
      }
      render(d);
      if (d.refreshing) delay = 4000;
    } catch (_) {
      if (asked !== path) return;
      moved = false;
      if (listed !== null) {
        path = listed;
        return remark(problem);
      }
      el("usage-table").hidden = true;
      say(problem);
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
