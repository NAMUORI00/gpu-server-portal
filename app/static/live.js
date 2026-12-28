/* The moving lines of 현황: how busy the server, each GPU and each lab was in the last minutes or hours.
   The records give one value in every measuring interval (기록 설정). The page's own answers, every five seconds, carry
   the lines on to now.
   All lines share one span of time and one pointer, so one moment can be read across all of them. */
window.OrviaLive = (() => {
  const U = window.OrviaUnits,
    V = window.OrviaViz;

  let minutes = 60, // how far back the lines go
    every = 60, // seconds from one record to the next
    past = { ts: [] }, // the records: one list per line, all as long as ts
    fresh = [], // the page's own answers of the last minutes, the oldest first
    ticks = null, // the CPU count of the answer before
    arrived = 0, // when the newest answer came, by this computer's clock
    moment = null, // the time the pointer is on
    drawing = false;
  const lines = new Map(),
    state = { unmounted: [], failed: false }; // failed: the page's own answers cannot stand in for the records

  // The seconds without a value after which a line is left empty.
  const gap = () => 3 * every;
  const say = (text) => (typeof tr === "function" ? tr(text) : text);
  const last = (list) => list[list.length - 1];
  const known = (n) => n !== null && n !== undefined;
  const mean = (list) => {
    const own = list.filter(known);
    return own.length ? own.reduce((sum, n) => sum + n, 0) / own.length : null;
  };
  const nearest = (list, ts) => list.reduce((best, p) => (Math.abs(p.ts - ts) < Math.abs(best.ts - ts) ? p : best));

  /* ---------- the values ---------- */
  // One answer of the server. The names of the lines are the same as in the records.
  function take(status) {
    const before = last(fresh);
    if (before && status.ts <= before.ts) return;
    const now = { ts: status.ts, memory: status.memory_used_gib, gpu: mean(status.gpus.map((g) => g.util)) };
    for (const g of status.gpus) {
      now["gpu-" + g.index] = g.util;
      now["held-" + g.index] = g.used / 1024;
    }
    const count = status.cpu_ticks;
    if (before && now.ts - before.ts < 60 && count.total > ticks.total) now.cpu = 100 * (1 - (count.idle - ticks.idle) / (count.total - ticks.total));
    ticks = count;
    arrived = performance.now();
    fresh = [...fresh.filter((p) => p.ts > now.ts - 660), now];
  }
  async function load() {
    const hours = minutes > 60 ? 6 : 1;
    try {
      const res = await fetch("/api/telemetry/live?hours=" + hours, { cache: "no-store", signal: AbortSignal.timeout(12000) });
      if (!res.ok) throw Error();
      const found = await res.json();
      if (minutes > 60 && hours < 6) return; // a longer span was chosen meanwhile
      const gpus = Object.keys(found.lines).filter((name) => name.startsWith("gpu-"));
      past = { ts: [], ...found.lines };
      every = found.interval || 60;
      past.gpu = past.ts.map((_, i) => mean(gpus.map((name) => past[name][i])));
      state.unmounted = isYoung() ? found.unmounted : [];
      state.failed = false;
    } catch (_) {
      state.failed = !past.ts.length || end() - last(past.ts) > 10 * every;
    }
  }
  // The server's own time goes on while no answer comes, so a stopped line drifts away from "now".
  const silence = () => (performance.now() - arrived) / 1000;
  const end = () => (fresh.length ? last(fresh).ts + silence() : Date.now() / 1000);
  const isYoung = () => past.ts.length > 0 && end() - last(past.ts) < gap();

  // The records, and after them the page's own answers. Ten minutes are short enough to draw every answer,
  // so there the records only fill the time when the page was not open.
  // lead: seconds before the span, so that a line comes in from the left edge.
  function measured(name, lead = 0) {
    const from = end() - minutes * 60 - lead,
      close = minutes === 10,
      recorded = last(past.ts) || 0,
      own = fresh.filter((p) => known(p[name]) && (close || p.ts > recorded)),
      older = past.ts.map((ts, i) => ({ ts, value: past[name]?.[i] ?? null }));
    return [...older.filter((p) => !close || own.every((q) => Math.abs(q.ts - p.ts) > every / 2)), ...own.map((p) => ({ ts: p.ts, value: p[name] }))]
      .filter((p) => p.ts >= from)
      .sort((a, b) => a.ts - b.ts);
  }
  // Six hours of single values would be a thicket, so they are drawn as the average of every five minutes.
  function points(name, lead) {
    const all = measured(name, lead);
    if (minutes <= 60) return all;
    const fives = new Map();
    for (const p of all) fives.set(Math.floor(p.ts / 300), [...(fives.get(Math.floor(p.ts / 300)) || []), p]);
    return [...fives.values()].map((some) => ({ ts: mean(some.map((p) => p.ts)), value: mean(some.map((p) => p.value)) }));
  }
  // The newest value. What only the records hold counts as "now" while it is young.
  const value = (name) => last(fresh)?.[name] ?? (isYoung() ? (last(past[name] || []) ?? null) : null);
  // The average since the last record or the one before it, for words that must not flicker.
  const steady = (name) => mean(measured(name).filter((p) => p.ts > end() - 1.5 * every).map((p) => p.value));
  function peak(name) {
    const own = measured(name).map((p) => p.value).filter(known);
    return own.length ? Math.max(...own) : null;
  }
  function valueAt(name, ts) {
    const all = points(name),
      p = all.length ? nearest(all, ts) : null;
    return p && Math.abs(p.ts - ts) <= Math.max(minutes > 60 ? 300 : 0, 1.5 * every) ? p.value : null;
  }

  /* ---------- the drawings ---------- */
  // The same key gets the same drawing back, so the page can be built anew around it.
  // top: the value at the upper edge. label: gives the drawing a name and makes it a stop for the keyboard.
  function line(key, name, { top = 100, color, label } = {}) {
    let one = lines.get(key);
    if (!one) {
      const sheet = V.sheet([0, 100]),
        about = label ? { role: "img", tabindex: 0, "aria-label": label, "data-key": key } : { "aria-hidden": true };
      for (const [attribute, value] of Object.entries(about)) sheet.node.setAttribute(attribute, value);
      lines.set(key, (one = { name, sheet }));
    }
    if (color) one.sheet.node.style.setProperty("--line", color);
    const to = end(),
      own = points(name, 2 * gap()),
      now = known(value(name)) ? [{ ts: Math.max(last(fresh)?.ts || 0, last(past.ts) || 0), value: value(name) }] : [],
      tip = one.sheet.draw([...own.filter((p) => !now.length || p.ts < now[0].ts), ...now], { from: to - minutes * 60, to, top, gap: Math.max(minutes > 60 ? 540 : 0, gap()) });
    // The dot is the newest value, the same as the figure beside the line. It goes when no new one comes.
    one.sheet.dot.setAttribute("d", now.length && to - now[0].ts < 90 ? "M" + tip + "h0" : "");
    one.sheet.point(moment);
    return one.sheet.node;
  }

  /* ---------- one pointer for all of them ---------- */
  function pointAt(ts, host, tell, place) {
    moment = ts;
    for (const { sheet } of lines.values()) if (sheet.node.isConnected) sheet.point(ts);
    if (ts === null) V.hide();
    else V.show((minutes === 10 ? U.clock : U.when)(ts * 1000) + (minutes > 60 ? ", " + say("5분(평균)") : "") + "\n" + tell((name) => valueAt(name, ts)), host, place);
  }
  const leave = () => drawing || moment === null || pointAt(null);
  // host takes the pointer and the keys: the drawing itself, or the button or row around it.
  function follow(host, key, tell) {
    const { name, sheet } = lines.get(key),
      atPointer = (event) => {
        const area = sheet.node.getBoundingClientRect(),
          all = points(name);
        if (!all.length || event.clientX < area.left || event.clientX > area.right) return leave();
        pointAt(nearest(all, end() - minutes * 60 * (1 - (event.clientX - area.left) / area.width)).ts, host, tell, event);
      },
      atPoint = (p) => {
        const area = sheet.node.getBoundingClientRect(),
          left = area.right - (area.width * (end() - p.ts)) / (minutes * 60);
        if (area.width) pointAt(p.ts, host, tell, { clientX: left, clientY: area.bottom });
      };
    host.addEventListener("pointermove", atPointer);
    host.addEventListener("pointerleave", leave);
    // A finger does not hover. Where pressing leads somewhere, it does only that.
    if (!host.matches("a, button, .row-link")) host.addEventListener("click", atPointer);
    host.addEventListener("focusin", (event) => {
      if (!drawing && event.target === sheet.node && points(name).length) atPoint(last(points(name)));
    });
    host.addEventListener("focusout", leave);
    host.addEventListener("keydown", (event) => {
      const all = points(name),
        now = moment === null ? -1 : all.findIndex((p) => p.ts >= moment),
        i = now < 0 ? all.length : now,
        next = { ArrowLeft: i - 1, ArrowRight: i + 1, Home: 0, End: all.length - 1 }[event.key];
      if (next !== undefined && all.length) {
        event.preventDefault();
        atPoint(all[Math.max(0, Math.min(all.length - 1, next))]);
      } else if (event.key === "Escape" && moment !== null) {
        // Only the words go, not the window the line stands in.
        event.preventDefault();
        event.stopPropagation();
        pointAt(null);
      }
    });
    return host;
  }

  return {
    state,
    take,
    load,
    line,
    follow,
    leave, // takes the words away, such as before a window covers the line
    value,
    steady,
    peak,
    silence, // seconds since the newest answer
    // What is drawn anew inside does not count as the pointer or the keyboard leaving.
    keep(render) {
      drawing = true;
      try {
        render();
      } finally {
        drawing = false;
      }
    },
    get minutes() {
      return minutes;
    },
    set minutes(n) {
      minutes = n;
    },
  };
})();
