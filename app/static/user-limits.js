/* CPU and memory limits: the switch, the slider and the number move together, and the page says
   before anything is sent whether the change would stop running work. */
(() => {
  const root = document.querySelector(".user-limit-comparison"),
    select = document.querySelector("[data-resource-user]");
  if (!root || !select) return;
  const $ = (s) => document.querySelector(s),
    t = (s) => (typeof tr === "function" ? tr(s) : s),
    form = select.form,
    scope = $("[data-limit-scope]"),
    userField = $("[data-limit-user-field]"),
    shared = select.dataset.sharedLayout === "yes",
    U = window.OrviaUnits,
    P = window.OrviaParts;
  const kinds = {
    cpu: { input: $("#cpu-value"), slider: $('[data-pair="cpu-value"]'), total: Number(root.dataset.cpuTotal), low: 1, start: 16, text: U.cores },
    ram: { input: $("#ram-value"), slider: $('[data-pair="ram-value"]'), total: Number(root.dataset.ramTotal), low: 4, start: 64, text: U.memory },
  };
  for (const kind of Object.values(kinds)) kind.last = Number(kind.input.value) || Math.min(kind.start, kind.total || kind.start);
  const amount = (kind, value) => (value === 0 ? t("제한 없음") : kind.text(value));
  const all = (s, use) => document.querySelectorAll(s).forEach(use);

  function set(kind, value) {
    kind.input.value = String(value);
    kind.input.dispatchEvent(new Event("input", { bubbles: true }));
  }

  function render() {
    const everyone = scope?.value === "all";
    if (userField) userField.hidden = everyone || shared;
    for (const [name, kind] of Object.entries(kinds)) {
      const value = Number(kind.input.value),
        open = kind.input.value !== "" && value === 0;
      if (value > 0) {
        kind.last = value;
        kind.slider.value = String(value);
      }
      all('[data-limit-cap-wrap="' + name + '"]', (n) => (n.hidden = open));
      all('[data-limit-unlim-note="' + name + '"]', (n) => (n.hidden = !open));
      all('[data-limit-switch="' + name + '"]', (n) => n.setAttribute("aria-checked", String(!open)));
      all("[data-" + name + "-preset]", (n) => n.setAttribute("aria-pressed", String(Number(n.getAttribute("data-" + name + "-preset")) === value)));
    }

    const valid = Object.values(kinds).every((k) => k.input.value !== "" && k.input.validity.valid);
    let changed = false,
      opening = false,
      shrinking = false;
    root.querySelectorAll("[data-limit-user]").forEach((card) => {
      const chosen = everyone || card.dataset.limitUser === select.value;
      card.querySelector("[data-select-limit-user]")?.setAttribute("aria-pressed", String(chosen));
      const note = card.querySelector(".limit-edit-state");
      if (note) note.textContent = t(chosen ? "바꾸는 중" : "그대로");
      for (const [name, kind] of Object.entries(kinds)) {
        const before = Number(card.dataset[name]),
          after = chosen ? Number(kind.input.value) : before;
        for (const [side, value] of [["before", before], ["after", after]]) {
          const ok = side === "before" || !chosen || valid,
            bar = card.querySelector('[data-limit-bar="' + name + "-" + side + '"]');
          card.querySelector('[data-limit-value="' + name + "-" + side + '"]').textContent = ok ? amount(kind, value) : t("입력값 확인 필요");
          bar.hidden = !ok || value === 0;
          P.setBar(bar, (100 * value) / kind.total, false);
        }
        if (chosen && valid && after !== before) {
          changed = true;
          if (before > 0 && after === 0) opening = true;
          else if (name === "ram" && (before === 0 || after < before)) shrinking = true;
        }
      }
    });
    root.querySelector("[data-limit-bar-note]").hidden = !root.querySelector("[data-limit-bar]:not([hidden])");
    form.dataset.limitTransition = opening ? "release" : shrinking ? "shrink" : "live";

    const [kind, title, text] = !valid
      ? ["is-bad", "입력값 확인 필요", "정해진 범위 안의 숫자를 넣어 주세요."]
      : !changed
        ? ["", "지금 한도와 같습니다", "값을 바꾸면 작업이 끊기는지 여기에 나옵니다."]
        : opening
          ? ["is-bad", "작업이 끊깁니다", "한도를 없애려면 컨테이너를 새로 만들어야 합니다. 연구실 전체의 접속과 작업이 끊기고, 저장한 파일은 남습니다."]
          : shrinking
            ? ["is-warn", "작업이 끊깁니다", "메모리를 줄이려면 다시 시작해야 합니다. 접속과 작업이 끊기고, 저장한 파일은 남습니다."]
            : ["is-ok", "작업이 끊기지 않습니다", "접속과 작업을 그대로 둔 채 바로 바꿉니다."];
    const who = shared || everyone ? t("연구실 전체") : select.value;
    root.querySelector("[data-limit-impact]").textContent = who + ": " + t(title);
    $("#resource-preview").className = "impact " + kind;
    $("#resource-preview-title").textContent = t(title);
    $("#resource-preview-desc").textContent = t(text);
    $("#resource-preview-target").textContent = [
      who,
      "CPU " + amount(kinds.cpu, Number(kinds.cpu.input.value)),
      t("메모리") + " " + amount(kinds.ram, Number(kinds.ram.input.value)),
    ].join(" · ");
  }

  for (const [name, kind] of Object.entries(kinds)) {
    all('[data-limit-switch="' + name + '"]', (button) =>
      button.addEventListener("click", () =>
        set(kind, button.getAttribute("aria-checked") === "true" ? 0 : Math.min(Number(kind.input.max) || kind.total, Math.max(kind.low, kind.last))),
      ),
    );
    all("[data-" + name + "-preset]", (button) => button.addEventListener("click", () => set(kind, button.getAttribute("data-" + name + "-preset"))));
  }
  select.addEventListener("change", () => {
    const option = select.selectedOptions[0];
    kinds.cpu.input.value = option?.dataset.cpu || "0";
    kinds.ram.input.value = option?.dataset.ram || "0";
    render();
  });
  root.querySelectorAll("[data-select-limit-user]").forEach((button) => {
    button.onclick = () => {
      if (scope) scope.value = "one";
      select.value = button.dataset.selectLimitUser;
      select.dispatchEvent(new Event("change", { bubbles: true }));
    };
  });
  root.querySelector("[data-reset-user-limits]").onclick = () => select.dispatchEvent(new Event("change", { bubbles: true }));
  form.addEventListener("input", render);
  form.addEventListener("change", render);
  (window.orviaTrReady || Promise.resolve()).finally(render);
  render();
})();
