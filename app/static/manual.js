/* The access guide (templates/manual.html). The server draws the sheet, so it says what the file will say:
   every change sends the settings once more, a moment after the last one, and takes the new sheet in. */
(() => {
  const form = document.getElementById("manual-form");
  const part = (name, root = document) => root.querySelector(`[data-guide="${name}"]`);
  const all = part("all")?.querySelector("input"), search = part("search")?.querySelector("input");
  const boxes = [...form.querySelectorAll('[name="selected_account"]')], line = (box) => box.closest("label");
  const note = form.elements.note, sheet = part("sheet");
  const shown = () => boxes.filter((box) => !line(box).hidden);
  let timer, asked;

  const show = () => {
    const count = boxes.filter((box) => box.checked).length;
    part("length").textContent = note.value.length + " / 600";
    part("save").disabled = !count;
    if (!count) sheet.classList.add("is-old");
    if (!all) return;
    const on = shown().filter((box) => box.checked).length;
    all.checked = on > 0 && on === shown().length;
    all.indeterminate = on > 0 && on < shown().length;
    part("count").textContent = count + " / " + boxes.length;
    part("none").hidden = count > 0;
  };

  const draw = async () => {
    const { signal } = (asked = new AbortController());
    let page;
    try {
      const answer = await fetch("/manual", { method: "POST", body: new URLSearchParams(new FormData(form)), signal });
      page = answer.ok && new DOMParser().parseFromString(await answer.text(), "text/html");
    } catch (_) {
      if (signal.aborted) return;
    }
    const next = page && part("sheet", page);
    part("failed").hidden = Boolean(next);
    sheet.classList.toggle("is-old", !next);
    if (!next) return;
    sheet.lang = next.lang;
    sheet.replaceChildren(...next.childNodes);
    part("pages").textContent = part("pages", page).textContent;
  };

  const change = () => {
    show();
    clearTimeout(timer);
    asked?.abort();
    if (!part("save").disabled) timer = setTimeout(draw, 250);
  };

  // Another lab is another page. What was written for the readers goes along.
  form.elements.lab.addEventListener("change", (event) => {
    try {
      sessionStorage.setItem("guide-note", note.value);
    } catch (_) {}
    window.orviaKeepField(event.target);
    const values = new URLSearchParams({ lab: event.target.value, document_language: form.elements.document_language.value });
    location.href = "/manual?" + values;
  });
  all?.addEventListener("change", () => {
    for (const box of shown()) box.checked = all.checked;
    change();
  });
  search?.addEventListener("input", () => {
    const words = search.value.trim().toLowerCase();
    for (const box of boxes) line(box).hidden = !line(box).textContent.toLowerCase().includes(words);
    part("nothing").hidden = shown().length > 0;
    show();
  });
  search?.addEventListener("keydown", (event) => event.key === "Enter" && event.preventDefault());
  form.addEventListener("change", (event) => event.target.name && event.target !== note && event.target.name !== "lab" && change());
  note.addEventListener("input", change);

  for (const name of ["all", "search", "length"]) if (part(name)) part(name).hidden = false;
  try {
    note.value ||= sessionStorage.getItem("guide-note") || "";
    sessionStorage.removeItem("guide-note");
  } catch (_) {}
  if (note.value === note.defaultValue) show();
  else change();
})();
