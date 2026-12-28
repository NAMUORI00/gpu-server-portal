/* One way to write amounts, so the same value reads the same on every screen.
   Disk:   decimal, the way it is bought and set (1 TB = 1,000 GB). GB, then TB from 1,000 GB.
   Memory: binary, the way it is installed and limited (1 GB = 1,024 MB). Always GB, server and GPU alike.
   templates/_units.html writes the same numbers on the server side; keep the two in step. */
window.OrviaUnits = (() => {
  const GIB = 1073741824;
  const say = (text) => (typeof tr === "function" ? tr(text) : text);
  const missing = (n) => n === null || n === undefined || n === "" || !Number.isFinite(Number(n));
  const comma = (n) => n.toLocaleString("en-US", { maximumFractionDigits: 1 });
  const amount = (n) => (n < 99.95 ? comma(Math.round(n * 10) / 10) : comma(Math.round(n)));
  const tb = (gb) => (Math.round(gb / 100) / 10).toFixed(1);
  const tiny = (n) => n > 0 && n < 0.05;
  const NONE = "재지 못함";

  const inGb = (gb) => (tiny(gb) ? say("0.1 GB 미만") : amount(gb) + " GB");

  const disk = (gb) => {
    if (missing(gb)) return say(NONE);
    gb = Number(gb);
    return gb >= 999.5 ? tb(gb) + " TB" : inGb(gb);
  };
  const memory = (gb) => (missing(gb) ? say(NONE) : inGb(Number(gb)));

  // "1.9 / 5.0 TB": one unit for both numbers, unless the first would round to nothing.
  const pair = (used, total, one, big) => {
    if (missing(total)) return one(used);
    if (missing(used)) return say(NONE) + " / " + one(total);
    used = Number(used);
    total = Number(total);
    if (big && total >= 999.5) return (used === 0 ? "0" : used < 50 ? one(used) : tb(used)) + " / " + tb(total) + " TB";
    return (tiny(used) ? one(used) : amount(used)) + " / " + amount(total) + " GB";
  };
  const diskPair = (used, total) => pair(used, total, disk, true);
  const memoryPair = (used, total) => pair(used, total, memory, false);

  // Network and disk traffic is not a capacity, so small amounts keep a small unit.
  const transfer = (bytes) => {
    if (missing(bytes)) return say(NONE);
    let n = Number(bytes);
    if (n < 1000) return Math.round(n) + " B";
    let unit = "";
    for (unit of ["KB", "MB", "GB", "TB"]) {
      n /= 1000;
      if (n < 999.95) break;
    }
    return (unit === "TB" ? n.toFixed(1) : amount(n)) + " " + unit;
  };
  const rate = (bytes) => (missing(bytes) ? say(NONE) : transfer(bytes) + "/s");

  const cores = (n) => {
    if (missing(n)) return say(NONE);
    n = Number(n);
    return tiny(n) ? say("0.1 코어 미만") : amount(n) + " " + say(amount(n) === "1" ? "#core" : "코어");
  };
  const coresPair = (used, total) =>
    missing(total) ? cores(used) : missing(used) ? say(NONE) + " / " + cores(total) : (tiny(Number(used)) ? cores(used) : amount(Number(used))) + " / " + cores(total);

  const percent = (n) => {
    if (missing(n)) return say(NONE);
    n = Number(n);
    return tiny(n) ? say("0.1% 미만") : (n < 9.95 ? comma(Math.round(n * 10) / 10) : comma(Math.round(n))) + "%";
  };

  // Times read "17:30" on every screen, the way the server writes them, never "오후 5:30".
  const lang = () => (document.documentElement.lang === "en" ? "en-US" : "ko-KR");
  const two = { hour: "2-digit", minute: "2-digit", hourCycle: "h23" };
  const when = (ms) => {
    const at = new Date(ms),
      year = at.getFullYear() === new Date().getFullYear() ? {} : { year: "numeric" };
    return at.toLocaleString(lang(), { ...year, month: "short", day: "numeric", ...two });
  };
  const day = (ms) => {
    const at = new Date(ms);
    return at.toLocaleDateString(lang(), { ...(at.getFullYear() === new Date().getFullYear() ? {} : { year: "numeric" }), month: "short", day: "numeric" });
  };
  // The time of a value to the second. One of another day carries its date.
  const clock = (ms) => {
    const at = new Date(ms);
    return at.toDateString() === new Date().toDateString() ? at.toLocaleTimeString(lang(), { ...two, second: "2-digit" }) : when(ms);
  };

  // Docker writes "64MiB / 8GiB" or "1.2MB / 3.4GB": KiB, MiB, GiB count in 1,024s, the others in 1,000s.
  const dockerBytes = (text) =>
    String(text || "")
      .split("/")
      .map((part) => {
        const m = /^\s*([\d.]+)\s*([kKMGT]?)(i?)B/.exec(part);
        return m ? Number(m[1]) * (m[3] ? 1024 : 1000) ** " KMGT".indexOf(m[2].toUpperCase() || " ") : null;
      });

  return {
    dockerBytes,
    disk,
    diskPair,
    diskBytes: (bytes) => (missing(bytes) ? say(NONE) : disk(Number(bytes) / 1e9)),
    memory,
    memoryPair,
    memoryMib: (mib) => (missing(mib) ? say(NONE) : memory(Number(mib) / 1024)),
    memoryBytes: (bytes) => (missing(bytes) ? say(NONE) : memory(Number(bytes) / GIB)),
    transfer,
    rate,
    cores,
    coresPair,
    percent,
    clock,
    when,
    day,
    missing,
    GIB,
  };
})();

/* Small pieces every screen draws the same way: one bar, one state mark, one word for how much room is left. */
window.OrviaParts = (() => {
  const say = (text) => (typeof tr === "function" ? tr(text) : text);
  const level = (pct) => (pct >= 85 ? "is-tight" : pct >= 60 ? "is-mid" : "is-free");
  // full: the bar is how full something is, and from 85% on that is a warning, or from the share given here.
  // For disks it can be set (기록 설정). A busy GPU, a share or a place in a ranking is no reason to worry: false.
  const setBar = (node, pct, full = true) => {
    node.value = Number.isFinite(pct) ? Math.max(0, Math.min(100, pct)) : 0;
    node.className = "bar" + (full && pct >= (full === true ? 85 : full) ? " is-tight" : "");
  };
  const bar = (pct, label, full = true) => {
    const node = document.createElement("progress");
    node.max = 100;
    setBar(node, pct, full);
    if (label) node.setAttribute("aria-label", say(label));
    return node;
  };
  // A picture of templates/_icons.html. It stands beside words; alone in a button, the button carries the name.
  const icon = (name, more = "") => {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"),
      use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    svg.setAttribute("class", ("icon " + more).trim());
    svg.setAttribute("aria-hidden", "true");
    use.setAttribute("href", "#i-" + name);
    svg.append(use);
    return svg;
  };
  // Without a name an image is known by the start of its number.
  const imageName = (image) => (image.startsWith("sha256:") ? image.slice(7, 19) : image.split("/").pop());
  // A text whose bracket moves to the next line as one: "최고 속도(1분 평균)".
  const whole = (text) => {
    const node = document.createElement("span"),
      at = text.endsWith(")") ? text.indexOf("(") : -1;
    if (at < 1) node.textContent = text;
    else {
      const part = document.createElement("span");
      part.className = "part";
      part.textContent = text.slice(at);
      node.append(text.slice(0, at), part);
    }
    return node;
  };
  const labName = (title) => Object.assign(whole(title), { translate: false });
  // kind: is-ok, is-busy, is-done, is-warn, is-bad, or nothing for something at rest
  const state = (kind, text) => {
    const node = document.createElement("span");
    node.className = "state " + kind;
    node.textContent = say(text);
    return node;
  };
  const JOBS = { running: ["is-busy", "진행 중"], complete: ["is-done", "완료"], queued: ["", "대기 중"], failed: ["is-bad", "실패"], interrupted: ["is-bad", "중단됨"] };
  const jobState = (name) => state(...(JOBS[name] || ["", name]));
  const room = (pct) => {
    const node = document.createElement("span");
    if (!Number.isFinite(pct)) return node;
    node.className = "room " + level(pct);
    node.textContent = say(pct >= 85 ? "빠듯함" : pct >= 60 ? "보통" : "여유 있음");
    return node;
  };
  // Remembers which control has the keyboard before a part of the page is drawn again or a window covers it.
  // Calling the result gives the keyboard back to that control, found by its data-key or by its words.
  const place = (root) => {
    const at = document.activeElement;
    if (!at || at === root || !root.contains(at)) return () => false;
    const name = (n) => n.dataset.key || n.textContent,
      own = name(at),
      alike = () => [...root.querySelectorAll(at.tagName)].filter((n) => name(n) === own),
      nth = alike().indexOf(at);
    return (scroll = false) => {
      const target = at.isConnected ? at : alike()[nth];
      if (target && target !== document.activeElement) target.focus({ preventScroll: !scroll });
      return Boolean(target);
    };
  };
  // Several names in a line. Each stays in one piece as long as it fits.
  const names = (found) => {
    const node = document.createDocumentFragment();
    found.forEach((name, i) => {
      const part = document.createElement("span");
      part.className = "part";
      part.textContent = name + (i < found.length - 1 ? "," : "");
      node.append(...(i ? [" ", part] : [part]));
    });
    return node;
  };
  return { bar, setBar, icon, imageName, whole, labName, names, state, jobState, room, place };
})();
