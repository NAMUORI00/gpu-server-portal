/* One line chart for every trend: values on the left, times below. Pointing at it, pressing it or
   moving with the arrow keys shows one value and its time. Times without a value are left empty,
   also at both ends when the chart is told its period (from, to). No point is ever left outside. */
(() => {
  const ns = "http://www.w3.org/2000/svg";
  const t = (s) => (typeof tr === "function" ? tr(s) : s);
  const locale = () => (document.documentElement.lang === "en" ? "en-US" : "ko-KR");
  const svg = (tag, attrs = {}) => {
    const n = document.createElementNS(ns, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    return n;
  };
  const html = (tag, cls, ...content) => {
    const n = document.createElement(tag);
    n.className = cls;
    n.append(...content);
    return n;
  };

  const tooltip = html("div", "chart-value");
  tooltip.hidden = true;
  document.body.append(tooltip);
  function show(text, target, event) {
    const host = target.closest("dialog") || document.body;
    if (tooltip.parentNode !== host) host.append(tooltip);
    tooltip.textContent = text;
    tooltip.hidden = false;
    const box = target.getBoundingClientRect(),
      x = event?.clientX ?? box.right - tooltip.offsetWidth - 12,
      y = event?.clientY ?? box.top;
    tooltip.style.left = Math.max(8, Math.min(innerWidth - tooltip.offsetWidth - 8, x + 12)) + "px";
    tooltip.style.top = Math.max(8, Math.min(innerHeight - tooltip.offsetHeight - 8, y + 14)) + "px";
  }
  const hide = () => {
    tooltip.hidden = true;
  };

  // The next round number whose half is still right with one decimal: 1, 2, 3 or 5 and zeros, or 0.2, 0.4 to 1.
  function ceiling(value) {
    const power = Math.max(0.1, 10 ** Math.floor(Math.log10(value)));
    return (power < 1 ? [2, 4, 6, 8, 10] : [1, 2, 3, 5, 10]).map((m) => m * power).find((n) => n >= value);
  }
  function clock(ts, span) {
    const day = { month: "numeric", day: "numeric" },
      time = { hour: "2-digit", minute: "2-digit", hourCycle: "h23" };
    return new Date(ts * 1000).toLocaleString(locale(), span <= 4 * 3600 ? time : span <= 3 * 86400 ? { ...day, ...time } : day);
  }

  function chart(container, points, { label, format, max = null, from = Infinity, to = 0 }) {
    const box = html("div", "chart"),
      known = points.filter((p) => Number.isFinite(p.value));
    container.append(box);
    if (!known.length) {
      box.append(html("p", "note", t("이 기간에는 잰 값이 없습니다.")));
      return box;
    }
    from = Math.min(from, points[0].ts);
    to = Math.max(to, points[points.length - 1].ts);
    const top = max || ceiling(Math.max(...known.map((p) => p.value)) || 1),
      span = Math.max(1, to - from),
      steps = points.slice(1).map((p, i) => p.ts - points[i].ts).sort((a, b) => a - b),
      gap = 3 * (steps[steps.length >> 1] || span),
      x = (ts) => (400 * (ts - from)) / span,
      y = (value) => 100 - 100 * Math.max(0, Math.min(1, value / top));

    const plot = svg("svg", {
      viewBox: "0 0 400 100",
      preserveAspectRatio: "none",
      role: "img",
      tabindex: "0",
      "aria-label": label + ", " + t("마지막 값") + " " + format(known[known.length - 1].value),
    });
    plot.dataset.key = "chart-" + label;
    for (const at of [0, 50, 100]) plot.append(svg("line", { class: "chart-grid", x1: 0, x2: 400, y1: at, y2: at }));
    let line = [],
      before = null;
    const flush = () => {
      if (!line.length) return;
      const path = line.map((p) => p.join(",")).join(" ");
      plot.append(
        svg("polygon", { class: "chart-area", points: line[0][0] + ",100 " + path + " " + line[line.length - 1][0] + ",100" }),
        svg("polyline", { class: "chart-line", points: line.length > 1 ? path : path + " " + path }),
      );
      line = [];
    };
    for (const p of points) {
      if (!Number.isFinite(p.value) || (before != null && p.ts - before > gap)) flush();
      if (Number.isFinite(p.value)) line.push([x(p.ts).toFixed(1), y(p.value).toFixed(1)]);
      before = p.ts;
    }
    flush();
    const guide = svg("line", { class: "chart-guide", y1: 0, y2: 100, visibility: "hidden" });
    plot.append(guide);

    const label3 = (ts) => html("span", "", clock(ts, span));
    box.append(
      html("div", "chart-y", html("span", "", format(top)), html("span", "", format(top / 2)), html("span", "", "0")),
      plot,
      html("div", "chart-x", label3(from), label3(from + span / 2), label3(from + span)),
    );

    let index = points.length - 1;
    const reveal = (i, event) => {
      index = Math.max(0, Math.min(points.length - 1, i));
      const p = points[index],
        at = x(p.ts);
      guide.setAttribute("x1", at);
      guide.setAttribute("x2", at);
      guide.setAttribute("visibility", "visible");
      show(
        window.OrviaUnits.when(p.ts * 1000) + "\n" + (Number.isFinite(p.value) ? format(p.value) : t("재지 못함")),
        plot,
        event,
      );
    };
    const nearest = (event) => {
      const area = plot.getBoundingClientRect(),
        ts = from + (span * (event.clientX - area.left)) / area.width;
      let best = 0;
      points.forEach((p, i) => {
        if (Math.abs(p.ts - ts) < Math.abs(points[best].ts - ts)) best = i;
      });
      return best;
    };
    const leave = () => {
      guide.setAttribute("visibility", "hidden");
      hide();
    };
    plot.onpointermove = plot.onclick = (event) => reveal(nearest(event), event);
    plot.onpointerleave = plot.onblur = leave;
    plot.onfocus = () => reveal(index);
    plot.onkeydown = (event) => {
      const next = { ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: points.length - 1 }[event.key];
      if (next !== undefined) {
        event.preventDefault();
        event.stopPropagation();
        reveal(next);
      } else if (event.key === "Escape") leave();
    };
    return box;
  }
  window.OrviaViz = { chart, hide };
  window.addEventListener("scroll", hide, true);
  document.addEventListener("visibilitychange", hide);
})();
