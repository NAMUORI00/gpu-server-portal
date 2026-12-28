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
  // Up to a day and a half the hour tells the marks apart, over a longer time the day does.
  const clock = (ts, span) =>
    new Date(ts * 1000).toLocaleString(
      locale(),
      span <= 36 * 3600 ? { hour: "2-digit", minute: "2-digit", hourCycle: "h23" } : { month: "short", day: "numeric" },
    );

  // The drawing of a chart: its grid, one line with the area below it, and the pointer.
  // draw() may be called again and again while the drawing stays where it is on the page.
  function sheet(marks) {
    const node = svg("svg", { viewBox: "0 0 400 100", preserveAspectRatio: "none" }),
      area = svg("path", { class: "chart-area" }),
      line = svg("path", { class: "chart-line" }),
      dot = svg("path", { class: "chart-end" }),
      guide = svg("line", { class: "chart-guide", y1: 0, y2: 100, visibility: "hidden" });
    node.append(...marks.map((at) => svg("line", { class: "chart-grid", x1: 0, x2: 400, y1: at, y2: at })), area, line, dot, guide);
    let x;
    return {
      node,
      dot, // where one value of the line is marked, such as its last or its highest one
      // gap: seconds without a value after which the line is left empty. Gives back where the line ends.
      // A line that began before `from` comes in from the left edge.
      draw(points, { from, to, top, gap }) {
        x = (ts) => ((400 * (ts - from)) / Math.max(1, to - from)).toFixed(1);
        const at = (ts, value) => x(ts) + " " + (100 - 100 * Math.max(0, Math.min(1, value / top))).toFixed(1),
          pieces = [];
        this.mark = (p) => dot.setAttribute("d", p ? "M" + at(p.ts, p.value) + "h0" : "");
        let before = null;
        for (const p of points) {
          const measured = Number.isFinite(p.value);
          if (measured && p.ts >= from) {
            if (!before || p.ts - before.ts > gap) pieces.push([]);
            else if (before.ts < from) pieces.push([at(from, before.value + ((p.value - before.value) * (from - before.ts)) / (p.ts - before.ts))]);
            pieces[pieces.length - 1].push(at(p.ts, p.value));
          }
          before = measured ? p : null;
        }
        line.setAttribute("d", pieces.map((piece) => "M" + piece.join("L") + (piece.length > 1 ? "" : "h0")).join(""));
        area.setAttribute("d", pieces.map((piece) => "M" + piece.join("L") + "V100H" + piece[0].split(" ")[0] + "Z").join(""));
        return pieces.length ? pieces[pieces.length - 1].slice(-1)[0] : "";
      },
      point(ts) {
        guide.setAttribute("visibility", ts === null ? "hidden" : "visible");
        if (ts === null) return;
        guide.setAttribute("x1", x(ts));
        guide.setAttribute("x2", x(ts));
      },
    };
  }

  // peak: { ts, value } of the highest single minute, which the averages drawn here do not show. A dot stands
  // at its time and height, and the words at the point of the line that holds it tell it.
  // pace: how many seconds lie between two values at most, where some of them were taken more often.
  function chart(container, points, { label, format, max = null, from = Infinity, to = 0, peak = null, pace = 0 }) {
    const box = html("div", "chart"),
      known = points.filter((p) => Number.isFinite(p.value));
    container.append(box);
    if (!known.length) {
      box.append(html("p", "note", t("이 기간에는 잰 값이 없습니다.")));
      return box;
    }
    from = Math.min(from, points[0].ts);
    to = Math.max(to, points[points.length - 1].ts);
    const top = max || ceiling(Math.max(...known.map((p) => p.value), peak?.value || 0) || 1),
      span = Math.max(1, to - from),
      steps = points.slice(1).map((p, i) => p.ts - points[i].ts).sort((a, b) => a - b),
      drawing = sheet([0, 50, 100]),
      plot = drawing.node;
    plot.setAttribute("role", "img");
    plot.setAttribute("tabindex", "0");
    plot.setAttribute("aria-label", label + ", " + t("마지막 값") + " " + format(known[known.length - 1].value));
    plot.dataset.key = "chart-" + label;
    drawing.draw(points, { from, to, top, gap: 3 * Math.max(pace, steps[steps.length >> 1] || span) });
    drawing.mark(peak);
    // A point stands for the time before it.
    const highest = peak && (known.find((p) => p.ts >= peak.ts) || known[known.length - 1]);

    const label3 = (ts) => html("span", "", clock(ts, span));
    box.append(
      html("div", "chart-y", html("span", "", format(top)), html("span", "", format(top / 2)), html("span", "", "0")),
      plot,
      html("div", "chart-x", label3(from), label3(from + span / 2), label3(from + span)),
    );

    let index = points.length - 1;
    const reveal = (i, event) => {
      index = Math.max(0, Math.min(points.length - 1, i));
      const p = points[index];
      drawing.point(p.ts);
      show(
        window.OrviaUnits.when(p.ts * 1000) +
          "\n" +
          (Number.isFinite(p.value) ? format(p.value) : t("재지 못함")) +
          (p === highest ? "\n" + t("최고") + " " + format(peak.value) + ", " + window.OrviaUnits.when(peak.ts * 1000) : ""),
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
      drawing.point(null);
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
      } else if (event.key === "Escape" && !tooltip.hidden) {
        // Only the words go, not the window the chart stands in.
        event.preventDefault();
        event.stopPropagation();
        leave();
      }
    };
    return box;
  }
  window.OrviaViz = { chart, sheet, show, hide };
  window.addEventListener("scroll", hide, true);
  document.addEventListener("visibilitychange", hide);
})();
