/* CPU and memory limits: the switch, the slider and the number of a row belong together. The bar says what will change
   and what that costs, before anything is sent. */
(() => {
  const form = document.querySelector("[data-limits]");
  if (!form) return;
  const P = window.OrviaParts,
    limits = JSON.parse(form.dataset.limits),
    target = form.querySelector("[data-limit-target]"),
    names = document.querySelectorAll("[data-limit-user]"),
    rows = ["cpu", "ram"].map((kind) => {
      const row = form.querySelector('[data-limit="' + kind + '"]');
      return {
        kind,
        name: kind === "cpu" ? "CPU" : "메모리",
        // Somebody set this number, so it is written in full and not rounded like a measured one.
        amount: (n) => n.toLocaleString("en-US") + " " + (kind === "cpu" ? tr(n === 1 ? "#core" : "코어") : "GB"),
        toggle: row.querySelector(".toggle"),
        off: row.querySelector("[data-limit-off]"),
        slider: row.querySelector("input[type=range]"),
        number: row.querySelector("input[type=number]"),
        field: form.elements[kind],
      };
    });
  const on = (row) => row.toggle.getAttribute("aria-checked") === "true";
  // Whom the change is for: one account, or all of them.
  const chosen = () => limits.filter((l) => !target || !target.value || l.user === target.value);

  // The field that is sent holds 0 while there is no limit. The number beside the slider keeps what was there before.
  function put(row, value) {
    row.toggle.setAttribute("aria-checked", String(value > 0));
    if (value > 0) row.slider.value = row.number.value = value;
  }
  function draw(row) {
    const limited = on(row);
    row.off.hidden = limited;
    row.slider.hidden = row.number.parentElement.hidden = !limited;
    row.slider.disabled = row.number.disabled = !limited;
    row.field.value = limited ? row.number.value : 0;
  }
  function load(limit) {
    for (const row of rows) {
      put(row, limit[row.kind]);
      draw(row);
    }
  }

  function read() {
    const whom = chosen(),
      changes = [];
    let release = false,
      shrink = false;
    form.elements.scope.value = target && !target.value ? "all" : "one";
    if (target?.value) form.elements.user.value = target.value;
    names.forEach((name) => {
      const mine = whom.some((l) => l.user === name.dataset.limitUser);
      name.closest("tr").classList.toggle("is-selected", mine);
      name.setAttribute("aria-pressed", String(mine));
    });
    for (const row of rows) {
      draw(row);
      if (on(row) && !row.number.validity.valid) return { wrong: row.number };
      const then = Number(row.field.value),
        now = whom.map((l) => l[row.kind]),
        say = (value) => (value === 0 ? tr("제한 없음") : row.amount(value));
      for (const before of now) {
        if (before === then) continue;
        if (before > 0 && then === 0) release = true;
        else if (row.kind === "ram" && (before === 0 || then < before)) shrink = true;
      }
      if (now.some((before) => before !== then))
        changes.push({ name: tr(row.name), from: now.every((before) => before === now[0]) ? say(now[0]) : tr("계정마다 다름"), to: say(then) });
    }
    form.dataset.limitTransition = release ? "release" : shrink ? "shrink" : "live";
    return {
      changes,
      mark: release ? P.state("is-warn", "다시 만들기 필요") : shrink ? P.state("is-warn", "다시 시작 필요") : P.state("is-ok", "바로 적용"),
    };
  }

  const render = window.OrviaChange(form, {
    read,
    restore() {
      const whom = chosen(),
        alike = rows.every((row) => whom.every((l) => l[row.kind] === whom[0][row.kind]));
      // All accounts with limits that differ have no single state to go back to. The first account has one.
      if (!alike) target.value = limits[0].user;
      load(chosen()[0]);
    },
  });
  for (const row of rows)
    row.toggle.addEventListener("click", () => {
      // Switched on again, a limit begins with the number that stood there, unless that cannot be used.
      if (!on(row) && !row.number.validity.valid) row.slider.value = row.number.value = row.number.defaultValue;
      row.toggle.setAttribute("aria-checked", String(!on(row)));
      render({ target: row.toggle });
    });
  // One account brings its own limits along. All accounts begin with what stands there already.
  target?.addEventListener("change", () => target.value && load(chosen()[0]));
  names.forEach((name) =>
    name.addEventListener("click", () => {
      target.value = name.dataset.limitUser;
      target.dispatchEvent(new Event("change", { bubbles: true }));
      // The form may be further down than the window reaches.
      target.focus({ preventScroll: true });
      form.scrollIntoView({ block: "nearest" });
    }),
  );
})();
