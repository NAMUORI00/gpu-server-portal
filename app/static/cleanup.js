/* 디스크 정리: how the server's disk is used, what of it nobody needs any more, and removing that.
   The server says what may go (cleanup.py). This page shows it, adds up what is chosen and follows the work. */
(async () => {
  const root = document.getElementById("cleanup");
  if (!root) return;
  await (window.orviaTrReady || Promise.resolve());
  const U = window.OrviaUnits,
    P = window.OrviaParts,
    el = (id) => document.getElementById(id),
    form = el("cleanup-form"),
    all = el("pick-all").querySelector("input"),
    [line, none, remove] = el("picked").children,
    fill = (text, values) => Object.entries(values).reduce((s, [key, value]) => s.replace("{" + key + "}", value), tr(text)),
    make = (tag, cls, ...content) => {
      const node = document.createElement(tag);
      if (cls) node.className = cls;
      node.append(...content);
      return node;
    };

  // Its name, its sign, and its name when there are several.
  const KINDS = {
    container: ["컨테이너", "container", "#containers"],
    image: ["이미지", "image", "#images"],
    volume: ["볼륨", "volume", "#volumes"],
    cache: ["빌드 캐시", "cache", "빌드 캐시"],
    network: ["네트워크", "link", "#networks"],
  };
  // Containers that a merge, a split or a change put aside. What one of them left is one line.
  const BEFORE = {
    merge: ["합치기 전 컨테이너", "합치기 전 컨테이너 {n}개"],
    split: ["나누기 전 컨테이너", "나누기 전 컨테이너 {n}개"],
    change: ["바꾸기 전 컨테이너", "바꾸기 전 컨테이너 {n}개"],
  };
  const BECAUSE = {
    lab: "연구실 컨테이너",
    running: "실행 중",
    recovery: "서버를 다시 켤 때 사용",
    plan: "추가 중인 연구실에서 사용",
    lab_off: "꺼져 있는 연구실의 이전 컨테이너",
    base: "다른 이미지의 바탕",
    data: "데이터 보관",
    policy: "조회만 하는 서버",
  };

  let found = JSON.parse(root.dataset.found),
    side = "free",
    work = null, // the clean-up that is followed
    timer;
  const chosen = new Set();

  const free = () => found.rows.filter((row) => !row.why);
  const short = (number) => number.replace(/^sha256:/, "").slice(0, 12);
  const namesOf = (row) => (row.names.length ? row.names : [short(row.ids[0])]);
  const size = (bytes) => (U.missing(bytes) ? tr(found.measuring ? "재는 중" : "재지 못함") : U.diskBytes(bytes));

  /* ---------- one line of the list ---------- */
  // What it is called, and what else tells it from the others.
  function title(row) {
    const [name, ...more] = namesOf(row),
      n = row.ids.length;
    if (row.way) return [fill(BEFORE[row.way][n > 1 ? 1 : 0], { n }), row.title];
    if (row.kind === "container") return [name, P.imageName(row.image)];
    if (row.kind === "cache") return [tr("이미지를 만들고 남은 파일"), ""];
    if (row.kind === "network") return [fill("쓰지 않는 네트워크 {n}개", { n }), P.names(row.names)];
    // An older version lost its name to the one that came after it.
    if (row.kind === "image") return [row.names.length && !row.named ? fill("{name}(이전 버전)", { name }) : name, row.copy ? tr("바꾸기 전 사본") : more.length ? P.names(more) : ""];
    return [name, ""];
  }
  function date(row) {
    if (!row.at) return "";
    const text = {
      container: row.state === "created" ? "{time}(만듦)" : "{time}(꺼짐)",
      image: row.received ? "{time}(받음)" : "{time}(만듦)",
      cache: "{time}(마지막 사용)",
    }[row.kind];
    return fill(text, { time: U.day(row.at * 1000) });
  }
  // Why it stays, and who needs it.
  function reason(row) {
    const by = row.by || [],
      whole = by.join(", "),
      names = by.length > 1 && whole.length > 32 ? fill("{names} 외 {n}개", { names: by[0], n: by.length - 1 }) : whole;
    if (row.kind === "image" && by.length) return [tr(row.off ? "꺼진 컨테이너에서 사용" : "컨테이너에서 사용"), names];
    return [tr(BECAUSE[row.why] || "끝나지 않은 작업에서 사용"), names];
  }
  function item(row) {
    const pickable = !row.why,
      [name, more] = title(row),
      [word, picture] = KINDS[row.kind],
      words = make("span", "", make("span", "cell-wrap", name)),
      go = make("td", "cell-go"),
      about = pickable ? [date(row), ""] : reason(row),
      third = make("td", "pick-about", about[0]),
      node = make("tr");
    words.translate = false;
    if (more) words.append(make("span", "note", more));
    let first = words;
    if (pickable) {
      const box = make("input");
      box.type = "checkbox";
      box.checked = chosen.has(row.key);
      box.dataset.key = row.key;
      first = make("label", "", box, words);
    }
    if (about[1]) third.append(make("span", "note", about[1]));
    if (row.kind === "container" && row.ids.length === 1) {
      const link = make("a", "", P.icon("next"));
      link.href = "/containers/docker/" + row.ids[0];
      link.setAttribute("aria-label", fill("{name} 자세히", { name }));
      go.append(link);
    }
    node.append(
      make("td", "cell-title", first),
      make("td", "", make("span", "with-icon", P.icon(picture), make("span", "", tr(word)))),
      third,
      make("td", "num", size(pickable ? row.bytes : (row.whole ?? row.bytes))),
      go,
    );
    return node;
  }

  /* ---------- the parts of the page ---------- */
  function showDisk() {
    // Until the containers and volumes are measured, what else lies on the disk is not known either.
    const { disk, parts } = found,
      late = (kind) => !found.measured && ["container", "volume"].includes(kind),
      rest = found.measured ? Math.max(0, disk.used - parts.reduce((sum, part) => sum + part.bytes, 0)) : null,
      row = (name, picture, bytes, removable) => {
        const pct = U.missing(bytes) ? null : (100 * bytes) / Math.max(1, disk.used),
          share = make("span", "bar-num", P.bar(pct, "비중", false), make("span", "", U.missing(bytes) ? "" : U.percent(pct))),
          last = make("td", "num");
        if (removable) last.append(make("span", "on-phone", tr("정리 가능") + " "), U.diskBytes(removable));
        return make("tr", "", make("td", "cell-title", make("span", "with-icon", P.icon(picture), make("span", "", tr(name)))), make("td", "is-bar", share), make("td", "num", size(bytes)), last);
      },
      pct = (100 * disk.used) / disk.total;
    el("disk-name").textContent = tr(disk.system ? "시스템 디스크" : "Docker 디스크");
    el("disk-time").textContent = found.measuring ? tr("재는 중") : found.measured ? fill("{time} 기준", { time: U.when(found.measured * 1000) }) : "";
    el("disk-amount").textContent = U.diskPair(disk.used / 1e9, disk.total / 1e9);
    el("disk-share").textContent = U.percent(pct);
    el("disk-share").className = pct >= found.limit ? "is-bad" : "note";
    P.setBar(el("disk-bar"), pct, found.limit);
    el("disk-parts").replaceChildren(
      ...[...parts].sort((a, b) => b.bytes - a.bytes).map((part) => row(KINDS[part.kind][2], KINDS[part.kind][1], late(part.kind) ? null : part.bytes, part.free)),
      row("그 밖의 파일(Docker 제외)", "file", rest, 0),
    );
  }

  function showItems() {
    const back = P.place(el("items")),
      amount = (row) => (side === "free" ? row.bytes : (row.whole ?? row.bytes)) || 0,
      rows = found.rows.filter((row) => !row.why === (side === "free")).sort((a, b) => amount(b) - amount(a)),
      hidden = found.counts[side] - rows.length;
    for (const button of root.querySelectorAll("[data-side]")) {
      button.setAttribute("aria-pressed", String(button.dataset.side === side));
      button.querySelector("small").textContent = found.counts[button.dataset.side];
    }
    el("pick-all").hidden = side !== "free";
    el("name-head").hidden = side === "free";
    el("third-head").textContent = tr(side === "free" ? "날짜" : "이유");
    el("size-head").textContent = tr(side === "free" ? "확보 용량" : "용량");
    el("items").replaceChildren(...rows.map(item));
    el("items").parentElement.hidden = !rows.length;
    el("no-items").hidden = Boolean(rows.length);
    el("more-items").hidden = hidden <= 0;
    el("more-items").textContent = hidden > 0 ? fill("외 {n}개", { n: hidden }) : "";
    back();
    showChosen();
  }

  // What is chosen: in the bar, in the form, and in the words of the window that asks once more.
  function showChosen() {
    for (const key of [...chosen]) if (!free().some((row) => row.key === key)) chosen.delete(key);
    const rows = free().filter((row) => chosen.has(row.key)),
      bytes = U.diskBytes(rows.reduce((sum, row) => sum + (row.bytes || 0), 0)),
      facts = [],
      kinds = [];
    for (const kind of ["container", "image", "cache", "network"]) {
      const own = rows.filter((row) => row.kind === kind),
        // An image without a name of its own is called what it is called in the list.
        names = own.flatMap((row) => (kind === "cache" || (kind === "image" && !row.named) ? [title(row)[0]] : namesOf(row)));
      if (own.length) facts.push(names.length > 1 ? [KINDS[kind][2], names.length, names] : [KINDS[kind][0], names[0]]);
    }
    if (rows.some((row) => row.kind === "container" && !row.way)) kinds.push("container");
    if (rows.some((row) => row.way)) kinds.push("before");
    if (rows.some((row) => row.kind === "image" && !row.pulled)) kinds.push("own_image");
    if (rows.some((row) => row.kind === "image" && row.pulled)) kinds.push("image");
    if (rows.some((row) => row.kind === "cache")) kinds.push("cache");
    if (rows.length) facts.push(["확보 용량", fill("약 {size}", { size: bytes })]);
    form.elements.picks.value = rows.map((row) => row.key).join(".");
    form.dataset.facts = JSON.stringify(facts);
    form.dataset.kinds = kinds.join(" ");
    line.textContent = rows.length ? fill("선택 {n}개, 약 {size}", { n: rows.length, size: bytes }) : "";
    none.disabled = remove.disabled = !rows.length;
    // Nothing can be chosen among what is in use.
    el("picked").hidden = side !== "free" && !rows.length;
    all.checked = rows.length > 0 && rows.length === free().length;
    all.indeterminate = rows.length > 0 && !all.checked;
    for (const box of el("items").querySelectorAll("input")) box.checked = chosen.has(box.dataset.key);
  }

  function showWork() {
    const { total, done, freed } = found.job;
    el("work-done").textContent = fill("{n}/{total} 완료", { n: done, total }) + (freed ? ", " + fill("확보 {size}", { size: U.diskBytes(freed) }) : "");
    el("work-bar").value = (100 * done) / Math.max(1, total);
  }

  // How the clean-up that was followed has ended, in the same words as in the list below.
  async function tell(id) {
    const answer = await fetch("/api/catalog?kind=cleanup", { cache: "no-store" }),
      job = answer.ok && (await answer.json()).jobs.find((one) => one.id === id);
    if (!job) return;
    const good = job.state === "complete",
      words = make("span", "", make("strong", "", tr(good ? "정리 완료" : "정리 중단")), " ", tr(job.said)),
      said = make("p", "notice " + (good ? "is-ok" : "is-bad"), P.icon(good ? "check" : "warn"), words),
      begun = document.querySelector("main > .notice.is-ok");
    // It takes the place of the line that says the clean-up has started.
    said.setAttribute("role", "status");
    if (begun) begun.replaceWith(said);
    else el("cleanup-notice").replaceChildren(said);
  }

  function show() {
    el("cleanup-work").hidden = !found.job;
    el("cleanup-view").hidden = Boolean(found.job);
    if (el("cleanup-past")) el("cleanup-past").hidden = Boolean(found.job);
    if (found.job) return showWork();
    showDisk();
    showItems();
  }

  /* ---------- keeping up with the server ---------- */
  async function load() {
    clearTimeout(timer);
    try {
      const answer = await fetch("/api/docker/disk", { cache: "no-store" });
      if (!answer.ok) throw Error();
      found = await answer.json();
      const ended = work && !found.job && work;
      work = found.job?.id || null;
      // How it ended comes with the new list. Without that word the list still tells what is left.
      if (ended) await Promise.allSettled([tell(ended), window.orviaRefreshJobs?.()]);
      show();
    } catch (_) {
      if (!found.job) el("disk-time").textContent = tr("새 값을 받지 못함");
    }
    next();
  }
  function next() {
    clearTimeout(timer);
    // Nothing moves under an open window.
    timer = setTimeout(() => (document.hidden || document.querySelector("dialog[open]") ? next() : load()), found.job || found.measuring ? 3000 : 60000);
  }
  document.addEventListener("visibilitychange", () => !document.hidden && !document.querySelector("dialog[open]") && load());

  /* ---------- choosing ---------- */
  for (const button of root.querySelectorAll("[data-side]"))
    button.addEventListener("click", () => {
      side = button.dataset.side;
      showItems();
    });
  el("items").addEventListener("change", ({ target }) => {
    if (target.checked) chosen.add(target.dataset.key);
    else chosen.delete(target.dataset.key);
    showChosen();
  });
  // The whole line can be pressed, not only its name.
  el("items").addEventListener("click", ({ target }) => {
    if (!target.closest("a, label") && !String(getSelection())) target.closest("tr").querySelector("input")?.click();
  });
  all.addEventListener("change", () => {
    if (all.checked) for (const row of free()) chosen.add(row.key);
    else chosen.clear();
    showChosen();
  });
  none.addEventListener("click", () => {
    chosen.clear();
    showChosen();
    // The button is off again: the keyboard goes on from the list.
    el("items").querySelector("input")?.focus({ preventScroll: true });
  });

  work = found.job?.id || null;
  show();
  next();
})();
