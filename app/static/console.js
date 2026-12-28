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
    looking = false,
    ended = false;
  const ask = window.fetch.bind(window);

  function signInEnded() {
    if (ended) return;
    ended = true;
    dialog.querySelector("[data-session-login]").href =
      "/login?next=" + encodeURIComponent(location.pathname + location.search);
    const note = () => {
      dialog.querySelector("[data-session-seen]").textContent = tr("화면의 숫자: {time} 기준(더 바뀌지 않음)").replace("{time}", clock(seen));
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
    if (response.status === 401 || (response.redirected && new URL(response.url).pathname === "/login")) signInEnded();
    else if (response.status === 403) look();
    else answered = Date.now();
    return response;
  };
  // Pages that never ask again still have to notice, and a form that is sent too late is refused before anybody asks
  // who sends it. Looking does not make the sign-in last longer.
  async function look() {
    if (looking) return;
    looking = true;
    await window.fetch("/api/document-defaults", { cache: "no-store" }).catch(() => {});
    looking = false;
  }
  setInterval(() => {
    if (!document.hidden && Date.now() - answered > 60000) look();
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

/* While a window is open, only what stands in it can be seen, marked and read aloud. */
const front = () => [...document.querySelectorAll("dialog[open]")].pop() || document.body;

let toastTimer = null;
window.orviaToast = (message) => {
  const el = document.getElementById("orvia-toast");
  if (!el || !message) return;
  if (el.parentNode !== front()) front().append(el);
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
    const area = document.createElement("textarea"),
      pressed = document.activeElement;
    area.value = value;
    area.setAttribute("readonly", "");
    area.className = "sr-copy-buffer";
    front().append(area);
    area.select();
    try {
      copied = document.execCommand("copy");
    } catch (_) {
      copied = false;
    }
    area.remove();
    pressed?.focus({ preventScroll: true });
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

/* A menu closes when something else is pressed or takes the keyboard, when something in it is chosen, or with Escape.
   Then the keyboard goes back to its button. */
for (const leaving of ["click", "focusin"])
  document.addEventListener(leaving, (event) => {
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

/* data-open shows the window with that id, data-close closes the one it stands in. A press beside a window closes it too,
   if it began there: marking the text of a field can end outside. */
(() => {
  const beside = ({ target, clientX, clientY }) => {
    if (!(target instanceof HTMLDialogElement) || target.id === "session-ended") return false;
    const box = target.getBoundingClientRect();
    return clientX < box.left || clientX > box.right || clientY < box.top || clientY > box.bottom;
  };
  let began = false;
  document.addEventListener("pointerdown", (event) => (began = beside(event)));
  document.addEventListener("click", (event) => {
    const opener = event.target.closest?.("[data-open]");
    if (opener) return document.getElementById(opener.dataset.open)?.showModal();
    if (event.target.closest?.("[data-close]")) return event.target.closest("dialog")?.close();
    if (began && beside(event)) event.target.close();
  });
})();

/* What is sent from a window goes out once, however often its button is pressed.
   The server can refuse it. Then the window opens again with the reason and with what was typed, but never with a password. */
(() => {
  const KEPT = "refused-form",
    FIELDS = "input:not([type=hidden], [type=password], [type=radio], [type=checkbox]), select, textarea",
    // The windows of all labs and containers have the same names. These two tell whose window it was, unless one of
    // them is chosen in the window itself: then it is one of the things to be put back.
    whose = (form) => [...form.querySelectorAll("[type=hidden]")].filter((field) => ["lab", "user"].includes(field.name)).map((field) => field.value).join("/");
  let sent = new WeakSet();
  window.addEventListener("pageshow", () => (sent = new WeakSet()));
  document.addEventListener("submit", (event) => {
    const form = event.target,
      dialog = form.closest("dialog[id]");
    if (event.defaultPrevented || form.method !== "post" || !dialog) return;
    if (sent.has(form)) return event.preventDefault();
    sent.add(form);
    const values = [...form.querySelectorAll(FIELDS)].filter((field) => field.name).map((field) => [field.name, field.value]);
    try {
      sessionStorage.setItem(KEPT, JSON.stringify({ at: Date.now(), dialog: dialog.id, form: [...dialog.querySelectorAll("form")].indexOf(form), whose: whose(form), values }));
    } catch (_) {
      /* Without it the window stays closed. */
    }
  });
  let kept = null;
  try {
    // Whoever signs in next can be somebody else.
    if (location.pathname === "/login") sessionStorage.clear();
    // The guide has no window. When its file is refused, its page takes back itself what was sent (manual.js).
    const guide = location.pathname === "/manual/pdf" && sessionStorage.getItem("guide-sent");
    if (guide) sessionStorage.setItem("guide-refused", guide);
    kept = JSON.parse(sessionStorage.getItem(KEPT));
    // While another action runs no page opens (web.py, refused). What was typed waits for the one with the window, and
    // that has this address.
    if (kept && document.querySelector("main > .no-answer")) return sessionStorage.setItem(KEPT, JSON.stringify({ page: location.pathname, ...kept, at: Date.now() }));
    sessionStorage.removeItem(KEPT);
    if (kept?.page && kept.page !== location.pathname) kept = null;
  } catch (_) {
    /* Nothing was kept. */
  }
  const reason = document.querySelector("main > .notice.is-bad"),
    dialog = kept && reason && Date.now() - kept.at < 600000 && document.getElementById(kept.dialog),
    form = dialog && dialog.querySelectorAll("form")[kept.form];
  if (!form || "again" in dialog.dataset || whose(form) !== kept.whose) return;
  for (const [name, value] of kept.values) if (form.elements[name]) form.elements[name].value = value;
  const copy = reason.cloneNode(true);
  copy.setAttribute("role", "alert");
  form.before(copy);
  form.closest("details")?.setAttribute("open", "");
  // As long as the window is open the reason stands in it and not on the page behind it.
  dialog.dataset.again = "";
  dialog.addEventListener("close", () => {
    delete dialog.dataset.again;
    copy.remove();
  }, { once: true });
  // The window of an account opens by its address (accounts.js).
  if (dialog.classList.contains("drawer")) {
    const show = () => copy.scrollIntoView({ block: "center" }),
      usage = dialog.querySelector("[data-account-usage]");
    dialog.addEventListener("opened", show, { once: true });
    // What the account uses is written above the form a moment later. Until somebody goes on, the reason stays in sight.
    if (usage) {
      const grown = new ResizeObserver(show);
      grown.observe(usage);
      for (const end of ["wheel", "pointerdown", "keydown", "close"]) dialog.addEventListener(end, () => grown.disconnect(), { once: true });
    }
    history.replaceState(null, "", "#" + dialog.id);
  } else {
    dialog.showModal();
    // The link of the reason stands first, but the fields are what is needed now.
    form.querySelector(FIELDS)?.focus();
  }
})();

/* data-copy puts its text on the clipboard. */
document.addEventListener("click", (event) => {
  const source = event.target.closest?.("[data-copy]");
  if (source) window.orviaCopy(source.dataset.copy, "복사했습니다.");
});

/* A choice that loads the page anew takes the keyboard away from its field. Whoever chose with the keys gets it back. */
(() => {
  const KEY = "kept-field";
  let keys = false,
    kept = null;
  window.addEventListener("keydown", () => (keys = true), true);
  window.addEventListener("pointerdown", () => (keys = false), true);
  window.orviaKeepField = (field) => {
    try {
      if (keys) sessionStorage.setItem(KEY, JSON.stringify([location.pathname, field.name]));
    } catch (_) {
      /* Without it the keyboard begins at the top of the page. */
    }
  };
  try {
    kept = JSON.parse(sessionStorage.getItem(KEY));
    sessionStorage.removeItem(KEY);
  } catch (_) {
    /* Nothing was kept. */
  }
  if (kept?.[0] === location.pathname) document.querySelector('main [name="' + CSS.escape(kept[1]) + '"]')?.focus({ preventScroll: true });
})();

/* Two dates, the first and the last day of a period. A day that is picked counts at once. One that is typed changes with
   every key, so it counts with Enter or once both boxes are left. If the first day comes after the last one, the other
   moves along. then: gets the field the keyboard is on afterwards. */
window.orviaDates = (first, last, then) => {
  const both = [first, last],
    opensCalendar = ({ key, altKey }) => key === " " || key === "F4" || (altKey && key === "ArrowDown");
  let typing = false,
    changed = null;
  function done(next) {
    const date = changed;
    if (!date || !first.value || !last.value) return;
    // A day that cannot be is told once. Whoever wants to go on all the same is let through.
    changed = null;
    if (!both.every((one) => one.reportValidity())) return;
    if (first.value > last.value) both.find((one) => one !== date).value = date.value;
    then(next?.name ? next : date);
  }
  for (const date of both) {
    date.addEventListener("pointerdown", () => (typing = false));
    date.addEventListener("keydown", (event) => {
      typing = event.key !== "Enter" && !opensCalendar(event);
      if (event.key !== "Enter") return;
      event.preventDefault();
      done();
    });
    date.addEventListener("change", () => {
      changed = date;
      if (!typing) done();
    });
    // Another program in front takes nothing away: then the box is still the active one.
    date.addEventListener("focusout", (event) => {
      if (document.activeElement !== date && !both.includes(event.relatedTarget)) done(event.relatedTarget);
    });
  }
};

/* A list follows its choices at once: form data-auto. */
document.querySelectorAll("form[data-auto]").forEach((form) => {
  const { days, start, end } = form.elements;
  const send = (field) => {
    if (days.value === "custom" && !(start.value && end.value)) return;
    window.orviaKeepField(field);
    form.requestSubmit();
  };
  form.addEventListener("change", (event) => event.target.matches("select") && send(event.target));
  window.orviaDates(start, end, send);
});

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
    let over = false;
    for (const row of running) {
      const job = jobs.find((j) => j.id === row.dataset.job);
      if (!job) continue;
      row.querySelector("[data-job-message]").textContent = tr(job.message);
      if (["queued", "running"].includes(job.state)) continue;
      row.querySelector(".state").replaceWith(window.OrviaParts.jobState(job.state));
      over = true;
    }
    // Not while a window is open: somebody is reading or typing in it. The next look comes soon.
    if (over && !document.querySelector("dialog[open]")) location.reload();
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
    code.textContent = window.OrviaParts.imageName(image);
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
    else line.replaceChildren(changed ? tr("버전을 선택하세요.") : "");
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
    hint.textContent = found ? tr("{time} 기준").replace("{time}", window.OrviaUnits.when(found.time * 1000)) : tr("공식 이미지 목록을 가져오지 못했습니다.");
    if (!found) return;
    // A CUDA image can be used when it stands on Ubuntu.
    for (const { tag: version } of found.tags.filter((one) => from !== "cuda" || one.tag.includes("ubuntu")))
      tag.add(new Option(now.endsWith(from + ":" + version) ? version + " (" + tr("사용 중") + ")" : version, version));
    tag.disabled = false;
  }
  form.addEventListener("change", (event) => (event.target.name === "image_provider" ? show() : say()));
  again.addEventListener("click", async () => {
    await show();
    if (document.activeElement === document.body) (tag.disabled ? again : tag).focus();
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
  // A name that was refused stands there again.
  check();
});

/* The list of past and running work that _parts.html writes as job_list, kept up to date. */
const jobs = document.querySelector("#backup-jobs");
if (jobs) {
  let timer,
    asking = false;
  const line = (job) => {
    const item = document.createElement("li"),
      time = document.createElement("time"),
      text = document.createElement("span");
    if (job.time) time.textContent = window.OrviaUnits.when(Date.parse(job.time.replace(" ", "T")));
    text.textContent = tr(job.name);
    for (const [kind, words] of [["span", tr(job.said)], ["code", job.path]]) {
      if (!words) continue;
      const more = document.createElement(kind);
      if (kind === "span") more.className = "note";
      more.textContent = words;
      text.append(more);
    }
    item.append(time, text, window.OrviaParts.jobState(job.state));
    return item;
  };
  async function refreshJobs() {
    if (document.hidden || asking) return;
    asking = true;
    try {
      const res = await fetch("/api/catalog?" + new URLSearchParams({ lab: jobs.dataset.lab, kind: jobs.dataset.kind }));
      if (res.ok) {
        const found = (await res.json()).jobs;
        if (found.length) jobs.replaceChildren(...found.slice(0, Number(jobs.dataset.limit) || undefined).map(line));
      }
    } catch (_) {
      /* The next one may come through. */
    } finally {
      asking = false;
      clearTimeout(timer);
      timer = setTimeout(refreshJobs, 5000);
    }
  }
  document.addEventListener("visibilitychange", () => {
    clearTimeout(timer);
    if (!document.hidden) refreshJobs();
  });
  timer = setTimeout(refreshJobs, 5000);
  window.orviaRefreshJobs = refreshJobs;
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
