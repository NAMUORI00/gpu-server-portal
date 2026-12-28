let messages = {},
  translationPattern = null;
/* A text in the language of the reader: all of it as one, or the Korean words in it (see pieces() in i18n.py). */
const tr = (text) => {
  if (typeof text !== "string" || !translationPattern) return text;
  return Object.hasOwn(messages, text) ? messages[text] : text.replace(translationPattern, (m) => messages[m]);
};

/* A sign-in lasts 30 minutes. Once it is over every answer is 401, so the numbers on the page
   stop: cover the page, say from when the numbers are and lead back to this page. */
(() => {
  const dialog = document.getElementById("session-ended");
  if (!dialog) return;
  const clock = (value) => (typeof value === "string" ? value : window.OrviaUnits.clock(value));
  let seen = Date.now(),
    answered = Date.now(),
    ended = false;
  const ask = window.fetch.bind(window);

  function signInEnded() {
    if (ended) return;
    ended = true;
    dialog.querySelector("[data-session-login]").href =
      "/login?next=" + encodeURIComponent(location.pathname + location.search);
    const note = () => {
      dialog.querySelector("[data-session-seen]").textContent = tr("보이는 숫자는 {time} 값이며 더 바뀌지 않습니다.").replace("{time}", clock(seen));
    };
    note();
    window.orviaTrReady.finally(note);
    document.querySelectorAll("dialog[open]").forEach((other) => other !== dialog && other.close());
    if (!dialog.open) dialog.showModal();
  }
  dialog.addEventListener("cancel", (event) => event.preventDefault());
  dialog.addEventListener("close", () => ended && dialog.showModal());

  // A page that measures tells us the time of what it shows: "HH:MM:SS" or milliseconds.
  window.orviaSeen = (time) => {
    if (time && !ended) seen = time;
  };
  window.fetch = async (...args) => {
    if (ended) return new Response(null, { status: 401 });
    const response = await ask(...args);
    if (response.status === 401) signInEnded();
    else answered = Date.now();
    return response;
  };
  // Pages that never ask again still have to notice. Asking does not make the sign-in last longer.
  setInterval(() => {
    if (!document.hidden && Date.now() - answered > 60000)
      window.fetch("/api/document-defaults", { cache: "no-store" }).catch(() => {});
  }, 20000);
})();

window.orviaTrReady = document.body.classList.contains("unauth")
  ? Promise.resolve({})
  : fetch("/api/translations")
      .then((r) => (r.ok ? r.json() : {}))
      .then((d) => {
        messages = d || {};
        const escape = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
        const keys = Object.keys(messages).filter((key) => /[가-힣]/.test(key));
        if (!keys.length) return messages;
        translationPattern = new RegExp(
          keys
            .sort((a, b) => b.length - a.length)
            .map(escape)
            .join("|"),
          "g",
        );
        return messages;
      })
      .catch(() => ({}));

let toastTimer = null;
window.orviaToast = (message) => {
  const el = document.getElementById("orvia-toast");
  if (!el || !message) return;
  el.textContent = tr(message);
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    el.hidden = true;
  }, 2600);
};

window.orviaCopy = async (text, successMsg) => {
  const value = String(text || "");
  if (!value) return;
  let copied = false;
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(value);
      copied = true;
    }
  } catch (_) {
    copied = false;
  }
  if (!copied) {
    const area = document.createElement("textarea");
    area.value = value;
    area.setAttribute("readonly", "");
    area.className = "sr-copy-buffer";
    document.body.append(area);
    area.select();
    try {
      copied = document.execCommand("copy");
    } catch (_) {
      copied = false;
    }
    area.remove();
  }
  window.orviaToast(
    copied ? successMsg || "클립보드에 복사했습니다." : "복사를 완료하지 못했습니다. 직접 선택해 복사하세요.",
  );
};

window.orviaSyncLangLinks = () => {
  const next = location.pathname + location.search;
  document.querySelectorAll("a.language-link[data-lang-code]").forEach((a) => {
    a.href =
      "/language?lang=" +
      encodeURIComponent(a.dataset.langCode) +
      "&next=" +
      encodeURIComponent(next);
  });
};

/* A menu closes when something else is pressed or something in it is chosen, or with Escape. The keyboard goes back to its button. */
document.addEventListener("click", (event) => {
  for (const menu of document.querySelectorAll(".menu[open]")) if (!menu.contains(event.target)) menu.open = false;
});
document.querySelectorAll(".menu button.menu-item").forEach((item) =>
  item.addEventListener("click", () => {
    const menu = item.closest(".menu");
    menu.querySelector("summary").focus();
    menu.open = false;
  }),
);
document.addEventListener("keydown", (event) => {
  const menu = event.key === "Escape" && document.querySelector(".menu[open]");
  if (!menu) return;
  menu.open = false;
  menu.querySelector("summary").focus();
});

/* data-open shows the window with that id, data-close closes the one it stands in. A press beside a window closes it too. */
document.addEventListener("click", (event) => {
  const opener = event.target.closest?.("[data-open]");
  if (opener) return document.getElementById(opener.dataset.open)?.showModal();
  if (event.target.closest?.("[data-close]")) return event.target.closest("dialog")?.close();
  if (event.target instanceof HTMLDialogElement && event.target.id !== "session-ended") {
    const box = event.target.getBoundingClientRect();
    if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) event.target.close();
  }
});

/* data-copy puts its text on the clipboard. */
document.addEventListener("click", (event) => {
  const source = event.target.closest?.("[data-copy]");
  if (source) window.orviaCopy(source.dataset.copy, "복사했습니다.");
});

/* A list follows its choices at once: form data-auto. Two dates are waited for until both are there. */
document.querySelectorAll("form[data-auto]").forEach((form) =>
  form.addEventListener("change", (event) => {
    if (!event.target.matches("select, input[type=date], input[type=checkbox]")) return;
    const dated = form.elements.days?.value === "custom";
    if (dated && !(form.elements.start?.value && form.elements.end?.value)) return;
    form.requestSubmit();
  }),
);

/* A line that leads somewhere can be pressed anywhere, not only on its name. Marking text presses nothing. */
document.addEventListener("click", (event) => {
  const row = event.target.closest?.("tr.row-link");
  if (row && !event.target.closest("a, button") && !String(getSelection())) row.querySelector("a, button").click();
});

/* The address of a filtered list names only what was chosen. */
document.querySelector('.record-filter[method="get"]')?.addEventListener("formdata", ({ formData }) => {
  const dated = formData.get("days") === "custom";
  for (const [name, value] of [...formData]) if (!value || (!dated && ["start", "end"].includes(name))) formData.delete(name);
});

/* Work that is still going on in the list of records: follow it, and show the list again once it has ended. */
(() => {
  const running = [...document.querySelectorAll("[data-job]")];
  if (!running.length) return;
  setInterval(async () => {
    const res = !document.hidden && (await fetch("/api/catalog").catch(() => null));
    if (!res || !res.ok) return;
    const { jobs } = await res.json();
    for (const row of running) {
      const job = jobs.find((j) => j.id === row.dataset.job);
      if (job && !["queued", "running"].includes(job.state)) return location.reload();
      if (job) row.querySelector("[data-job-message]").textContent = tr(job.message);
    }
  }, 5000);
})();

document.querySelectorAll("[data-pair]").forEach((slider) => {
  const number = document.getElementById(slider.dataset.pair);
  if (!number) return;
  slider.addEventListener("input", () => (number.value = slider.value));
  number.addEventListener("input", () => (slider.value = number.value));
});

/* The software of a lab's containers: the versions belong to the chosen base image, and the bar says what comes in place of what. */
(() => {
  const form = document.querySelector(".environment-form");
  if (!form) return;
  const { image_provider: base, image_tag: tag } = form.elements,
    hint = document.getElementById("image-list"),
    again = document.getElementById("image-again"),
    line = form.querySelector(".apply-bar > p"),
    [undo, apply] = form.querySelectorAll(".apply-bar > button"),
    now = form.dataset.image,
    lists = {};
  const load = async (from) => {
    const res = await fetch("/api/images/" + from),
      found = res.ok ? await res.json() : { tags: [] };
    if (!found.tags.length) throw new Error();
    return found;
  };
  // "pytorch:26.08-py3 → pytorch:26.09-py3". Each name stays whole when the line is too short for both.
  const name = (image, kind = "span", end = "") => {
    const node = document.createElement(kind),
      code = document.createElement("code");
    node.className = "nowrap";
    node.translate = false;
    code.textContent = image.startsWith("sha256:") ? image.slice(7, 19) : image.split("/").pop();
    node.append(code, end);
    return node;
  };

  function say() {
    const chosen = tag.value && base.value + ":" + tag.value,
      changed = [...form.querySelectorAll("input[type=radio]")].some((one) => one.checked !== one.defaultChecked),
      resting = apply.disabled;
    apply.disabled = !chosen;
    undo.disabled = !chosen && !changed;
    if (chosen) line.replaceChildren(...(now ? [name(now, "span", " →"), " "] : []), name(chosen, "strong"));
    else line.replaceChildren(now && !changed ? name(now) : tr("버전을 선택하세요."));
    // From here on the bar covers the lower edge of the window. The version must not lie behind it.
    if (chosen && resting) tag.scrollIntoView({ block: "nearest" });
  }
  // The list of a base image is asked for once while the page is open, and again after it failed.
  async function show() {
    const from = base.value;
    tag.disabled = true;
    tag.replaceChildren(new Option(tr("버전 선택"), ""));
    hint.textContent = tr("목록을 불러오는 중입니다.");
    again.hidden = true;
    say();
    const found = await (lists[from] ||= load(from)).catch(() => (lists[from] = null));
    if (from !== base.value) return;
    again.hidden = Boolean(found);
    hint.textContent = found ? tr("목록 기준 시각") + " " + window.OrviaUnits.when(found.time * 1000) : tr("공식 이미지 목록을 가져오지 못했습니다.");
    if (!found) return;
    // A CUDA image can be used when it stands on Ubuntu.
    for (const { tag: version } of found.tags.filter((one) => from !== "cuda" || one.tag.includes("ubuntu")))
      tag.add(new Option(now.endsWith(from + ":" + version) ? version + " (" + tr("사용 중") + ")" : version, version));
    tag.disabled = false;
  }
  form.addEventListener("change", (event) => (event.target.name === "image_provider" ? show() : say()));
  again.addEventListener("click", async () => {
    await show();
    (tag.disabled ? again : tag).focus();
  });
  undo.addEventListener("click", () => {
    const other = base.value;
    form.reset();
    if (base.value === other) say();
    else show();
    // The button is off again: the keyboard goes on from the first choice.
    form.querySelector("input[type=radio]:checked").focus({ preventScroll: true });
  });
  window.orviaTrReady.then(show);
})();

/* A new name for a container: its window opens with the present one, and goes on once it is another one. */
document.querySelectorAll('form[data-current] [name="container_name"]').forEach((name) => {
  const next = name.form.querySelector(".primary"),
    check = () => (next.disabled = name.value === name.defaultValue);
  name.addEventListener("input", check);
  name.addEventListener("focus", () => name.select());
  name.closest("dialog").addEventListener("close", () => {
    name.form.reset();
    check();
  });
});

/* The list of past and running work that _parts.html writes as job_list, kept up to date. */
const jobs = document.querySelector("#backup-jobs");
if (jobs) {
  let timer;
  const line = (job) => {
    const item = document.createElement("li"),
      time = document.createElement("time"),
      text = document.createElement("span");
    if (job.time) time.textContent = window.OrviaUnits.when(Date.parse(job.time.replace(" ", "T"))).replace(/, (?=\d\d:)/, " ");
    text.textContent = tr(job.message);
    if (job.path) {
      const code = document.createElement("code");
      code.textContent = job.path;
      text.append(" ", code);
    }
    item.append(time, text, window.OrviaParts.jobState(job.state));
    return item;
  };
  async function refreshJobs() {
    if (document.hidden) return;
    try {
      const res = await fetch("/api/catalog");
      if (res.ok) {
        const d = await res.json();
        const found = d.jobs.filter((j) => j.lab === jobs.dataset.lab && (!jobs.dataset.kind || (j.kind || "backup") === jobs.dataset.kind));
        if (found.length) jobs.replaceChildren(...found.slice(0, Number(jobs.dataset.limit) || undefined).map(line));
      }
    } finally {
      timer = setTimeout(refreshJobs, 5000);
    }
  }
  document.addEventListener("visibilitychange", () => {
    clearTimeout(timer);
    if (!document.hidden) refreshJobs();
  });
  timer = setTimeout(refreshJobs, 5000);
}

/* On a phone a row of tabs can be longer than the window. It begins with the open one in sight. */
for (const tabs of document.querySelectorAll(".tabs")) {
  const open = tabs.querySelector(".active");
  if (open) tabs.scrollLeft += open.getBoundingClientRect().left - tabs.getBoundingClientRect().left - (tabs.clientWidth - open.offsetWidth) / 2;
}

(() => {
  const buttons = [...document.querySelectorAll("[data-set-theme]")];
  if (!buttons.length) return;
  const syncButtons = (theme) => {
    buttons.forEach((btn) => btn.setAttribute("aria-pressed", String(btn.dataset.setTheme === theme)));
  };
  const applyTheme = (theme, persist = true) => {
    const next = theme === "dark" ? "dark" : "light";
    document.documentElement.dataset.theme = next;
    syncButtons(next);
    if (persist) {
      try {
        localStorage.setItem("orvia-theme", next);
      } catch (_) {}
    }
    window.dispatchEvent(new CustomEvent("orvia:themechange", { detail: { theme: next } }));
  };
  buttons.forEach((btn) => {
    btn.addEventListener("click", () => applyTheme(btn.dataset.setTheme, true));
  });
  syncButtons(document.documentElement.dataset.theme || "light");
})();
