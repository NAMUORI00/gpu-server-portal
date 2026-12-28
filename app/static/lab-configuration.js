/* Why a number cannot be applied. */
function faultOf({ min, max, step, validity, nextElementSibling: unit }) {
  const count = (n) => Number(n).toLocaleString("en-US");
  if (validity.stepMismatch && !validity.rangeUnderflow && !validity.rangeOverflow) return tr("{step} 단위로 입력하세요.").replace("{step}", (step || 1) + " " + unit.textContent);
  return tr("{low}부터 {high}까지 입력할 수 있습니다.").replace("{low}", count(min)).replace("{high}", count(max));
}

/* The forms that change what a lab may use. Once something was changed, the bar at their foot says what holds now and what
   will hold then, and its two buttons work. Nothing is sent from here: review.js asks first. */
window.OrviaChange = (form, { read, restore }) => {
  const bar = form.querySelector(".apply-bar");
  if (!bar) return () => {};
  const [text, undo, apply] = bar.children;

  // "GPU 3, 4 → GPU 1, 3". Each side stays whole when the line is too short for both.
  function change({ name = "", from, to }) {
    const line = document.createElement("span"),
      before = document.createElement("span"),
      after = document.createElement("strong");
    line.className = "part";
    before.className = after.className = "nowrap";
    before.textContent = (name && name + " ") + from + " →";
    after.textContent = to;
    line.append(before, " ", after);
    return line;
  }

  // read() gives the changes and in `mark` what they cost. `wrong` says why they cannot be applied: a sentence, or the
  // field with the wrong number.
  function render(event) {
    const { changes = [], wrong = null, mark = null } = read();
    form.querySelectorAll("input[type=number]").forEach((field) => field.setAttribute("aria-invalid", String(field === wrong)));
    if (wrong) text.textContent = wrong.validity ? faultOf(wrong) : wrong;
    else if (changes.length) text.replaceChildren(...changes.map(change), ...(mark ? [mark] : []));
    else text.replaceChildren();
    text.classList.toggle("is-bad", Boolean(wrong));
    undo.disabled = !wrong && !changes.length;
    apply.disabled = Boolean(wrong) || !changes.length;
    // The bar covers the lower edge of the window, and more of it with every change. What was just changed must not lie behind it.
    const hidden = event && !undo.disabled ? event.target.getBoundingClientRect().bottom - bar.getBoundingClientRect().top : 0;
    if (hidden > 0) scrollBy(0, hidden + 16);
  }

  undo.addEventListener("click", () => {
    restore();
    render();
    // The button that was pressed is off again: the keyboard goes on from the first control.
    form.querySelector("input:not([type=hidden]):enabled, select:enabled, .toggle")?.focus({ preventScroll: true });
  });
  form.addEventListener("input", render);
  form.addEventListener("change", render);
  (window.orviaTrReady || Promise.resolve()).finally(render);
  render();
  return render;
};

/* The GPUs of a lab: a row can be pressed anywhere. ?add=1 in the address ticks GPU 1 in addition. */
(() => {
  const form = document.querySelector("[data-gpu-form]");
  if (!form) return;
  const boxes = [...form.querySelectorAll('input[name="gpu_selection"]')],
    names = (chosen) => (chosen.length ? "GPU " + chosen.map((box) => box.value).join(", ") : ""),
    before = names(boxes.filter((box) => box.defaultChecked)),
    wanted = new URLSearchParams(location.search).get("add"),
    added = boxes.find((box) => box.value === wanted && !box.disabled);
  if (added) added.checked = true;

  form.querySelector("tbody").addEventListener("click", (event) => {
    if (event.target.closest("label") || String(getSelection())) return;
    event.target.closest("tr").querySelector("input:enabled")?.click();
  });
  window.OrviaChange(form, {
    read() {
      const after = names(boxes.filter((box) => box.checked));
      if (!after) return { wrong: tr("GPU를 하나 이상 고르세요.") };
      return { changes: after === before ? [] : [{ from: before, to: after }] };
    },
    restore: () => form.reset(),
  });
})();

/* The size of a lab's disk: the amount to add and the size after it follow each other. */
(() => {
  const form = document.querySelector("[data-grow-form]");
  if (!form) return;
  const size = form.elements.size_gb,
    more = form.querySelector("[data-grow-by]"),
    next = form.querySelector(".primary"),
    rule = document.getElementById("grow-rule"),
    said = rule.textContent,
    now = Number(form.dataset.growForm);
  function check() {
    const same = Number(size.value) === now && size.value !== "",
      wrong = !same && !size.validity.valid;
    size.setAttribute("aria-invalid", String(wrong));
    rule.textContent = wrong ? faultOf(size) : said;
    rule.classList.toggle("is-bad", wrong);
    next.disabled = same || wrong;
  }
  more.addEventListener("change", () => {
    if (more.value === "other") size.select();
    else size.value = now + Number(more.value);
    check();
  });
  size.addEventListener("input", () => {
    more.value = String(Number(size.value) - now);
    if (more.selectedIndex < 0) more.value = "other";
    check();
  });
  form.closest("dialog").addEventListener("close", () => {
    form.reset();
    check();
  });
  check();
})();
