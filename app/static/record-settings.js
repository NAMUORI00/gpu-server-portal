/* 기록 > 기록 설정: how often is measured, from when on something is told, how long records stay. The bar at the foot says
   what will change. A shorter period deletes records, so review.js asks before that; the rest is saved at once. */
(() => {
  const form = document.getElementById("record-settings"),
    fill = (text, values) => tr(text).replace(/\{(\w+)\}/g, (_, key) => values[key]),
    // A database takes a little more room than what is written into it.
    ROOM = 1.06;
  // A setting is a list, or a few choices side by side.
  const settings = [...form.querySelectorAll("select, .switch")].map((control) => {
    const choices = [...(control.options || control.querySelectorAll("input"))],
      set = (choice) => ({ value: Number(choice.value), text: (choice.text || choice.parentElement.textContent).trim() });
    return {
      key: control.name || choices[0].name,
      name: control.getAttribute("aria-label"),
      before: set(choices.find((choice) => choice.defaultSelected || choice.defaultChecked)),
      now: () => set(choices.find((choice) => choice.selected || choice.checked)),
    };
  });
  const is = (key) => settings.find((setting) => setting.key === key).now(),
    changed = () => settings.filter((setting) => setting.now().value !== setting.before.value);

  // How often there is a value, and what room they all take. "Less than 0.1 GB" is no estimate any more.
  function showRoom() {
    const { value: seconds, text: often } = is("interval");
    for (const [id, time, bytes] of [
      ["raw-room", often, ((form.dataset.sample * 86400) / seconds) * is("raw_days").value * ROOM],
      ["archive-room", fill("{n}분", { n: 15 }), form.dataset.quarter * 96 * is("archive_days").value * ROOM],
    ]) {
      const words = !bytes ? "{time} 간격" : bytes < 5e7 ? "{time} 간격, {size}" : "{time} 간격, 약 {size}";
      document.getElementById(id).textContent = fill(words, { time, size: OrviaUnits.diskBytes(bytes) });
    }
  }

  window.OrviaChange(form, {
    read() {
      const rows = changed(),
        shorter = rows.filter((setting) => setting.key.endsWith("_days") && setting.now().value < setting.before.value);
      showRoom();
      form.dataset.review = shorter.length ? "" : "none";
      form.dataset.facts = JSON.stringify(rows.map((setting) => [setting.name, setting.before.text + " → " + setting.now().text]));
      return { changes: rows.map((setting) => ({ name: setting.name, from: setting.before.text, to: setting.now().text })) };
    },
    restore: () => form.reset(),
  });
  // Only what was changed is sent. Somebody else may have set the rest in the meantime.
  form.addEventListener("formdata", ({ formData }) => {
    for (const setting of settings) if (setting.now().value === setting.before.value) formData.delete(setting.key);
  });
})();
