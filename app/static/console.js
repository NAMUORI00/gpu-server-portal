let messages = {},
  translationPattern = null;
const tr = (text) =>
  typeof text === "string" && translationPattern
    ? text.replace(translationPattern, (m) => messages[m])
    : text;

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
        const keys = Object.keys(messages);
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

const helpBanner = document.getElementById("help-banner");
const helpToggle = document.querySelector("[data-help-toggle]");
if (helpBanner && helpToggle) {
  const setHelp = (open) => {
    helpBanner.hidden = !open;
    helpToggle.setAttribute("aria-expanded", String(open));
  };
  helpToggle.addEventListener("click", () => setHelp(helpBanner.hidden));
  document
    .querySelector("[data-help-close]")
    ?.addEventListener("click", () => setHelp(false));
}

document.querySelectorAll("[data-pair]").forEach((slider) => {
  const number = document.getElementById(slider.dataset.pair);
  if (!number) return;
  slider.addEventListener("input", () => (number.value = slider.value));
  number.addEventListener("input", () => (slider.value = number.value));
});

const provider = document.querySelector("#image-provider");
if (provider) {
  const tags = document.querySelector("#image-tag"),
    status = document.querySelector("#catalog-status"),
    presetBtns = [...document.querySelectorAll("[data-image-preset]")],
    selectedSummary = document.querySelector("[data-selected-image-summary]");
  let requestId = 0;
  const syncPresetCards = () => {
    presetBtns.forEach((btn) => {
      const on = btn.dataset.imagePreset === provider.value;
      btn.setAttribute("aria-pressed", String(on));
    });
  };
  const syncSelectedSummary = () => {
    if (!selectedSummary) return;
    const provLabel = provider.value === "pytorch" ? "NVIDIA PyTorch" : "NVIDIA CUDA";
    selectedSummary.textContent = tags.value
      ? provLabel + " · " + tags.value
      : provLabel;
  };
  const refresh = async () => {
    syncPresetCards();
    const id = ++requestId;
    tags.replaceChildren();
    tags.disabled = true;
    status.textContent = tr("공식 목록 조회 중");
    try {
      const response = await fetch("/api/images/" + provider.value);
      if (!response.ok) throw Error();
      const d = await response.json();
      if (id !== requestId) return;
      for (const item of d.tags) {
        const option = document.createElement("option");
        option.value = item.tag;
        option.textContent = item.tag;
        tags.append(option);
      }
      tags.disabled = !d.tags.length;
      status.textContent = d.error
        ? tr(d.error)
        : tr(d.stale ? "캐시된 목록" : "공식 목록") + " · " + d.tags.length;
      syncSelectedSummary();
    } catch (_) {
      status.textContent = tr("공식 목록 조회 실패");
    }
  };
  presetBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      if (provider.value !== btn.dataset.imagePreset) {
        provider.value = btn.dataset.imagePreset;
        refresh();
      } else {
        syncPresetCards();
      }
    });
  });
  tags.addEventListener("change", syncSelectedSummary);
  provider.addEventListener("change", refresh);
  refresh();
}

const jobs = document.querySelector("#backup-jobs");
if (jobs) {
  let timer;
  async function refreshJobs() {
    if (document.hidden) return;
    try {
      const res = await fetch("/api/catalog");
      if (res.ok) {
        const d = await res.json();
        const found = d.jobs.filter((j) => j.lab === jobs.dataset.lab && (!jobs.dataset.kind || j.kind === jobs.dataset.kind));
        if (found.length)
          jobs.replaceChildren(
            ...found.map((j) => {
              const p = document.createElement("p");
              p.textContent = j.time + " · " + tr(j.state) + " · " + tr(j.message);
              if (j.state === "failed") p.className = "is-bad";
              if (j.path) {
                const code = document.createElement("code");
                code.textContent = j.path;
                p.append(" ", code);
              }
              return p;
            }),
          );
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

(() => {
  const pop = document.getElementById("orvia-glossary-pop");
  const titleEl = document.getElementById("orvia-glossary-title");
  const bodyEl = document.getElementById("orvia-glossary-body");
  if (!pop || !titleEl || !bodyEl) return;
  const GLOSSARY = {
    gpu_load: {
      title: "사용률과 GPU 메모리",
      body: "사용률은 GPU가 지금 얼마나 바쁘게 계산하는지를 뜻합니다. GPU 메모리는 모델과 학습 데이터를 올려 두는 공간이며, 가득 차면 새 작업이 메모리 부족으로 멈출 수 있습니다.",
    },
    shared_container: {
      title: "공용 컨테이너와 개인 폴더",
      body: "같은 연구실 구성원이 실행 환경과 SSH 포트를 함께 씁니다. 개인 폴더(/home/<ID>)는 계정마다 따로 있어 다른 구성원이 볼 수 없습니다.",
    },
  };
  let activeBtn = null;
  const closePop = () => {
    pop.hidden = true;
    activeBtn?.setAttribute("aria-expanded", "false");
    activeBtn = null;
  };
  document.addEventListener("click", (e) => {
    const btn = e.target.closest?.("[data-glossary-key]");
    if (btn) {
      e.stopPropagation();
      const entry = GLOSSARY[btn.dataset.glossaryKey];
      if (!entry) return;
      if (activeBtn === btn && !pop.hidden) {
        closePop();
        return;
      }
      if (activeBtn) activeBtn.setAttribute("aria-expanded", "false");
      activeBtn = btn;
      btn.setAttribute("aria-expanded", "true");
      titleEl.textContent = tr(entry.title);
      bodyEl.textContent = tr(entry.body);
      pop.hidden = false;
      const r = btn.getBoundingClientRect();
      const pw = pop.offsetWidth || 300;
      const ph = pop.offsetHeight || 110;
      const left = Math.min(window.innerWidth - pw - 12, Math.max(12, r.left - pw / 2 + r.width / 2));
      const top = r.bottom + ph + 16 < window.innerHeight ? r.bottom + 8 : Math.max(12, r.top - ph - 8);
      pop.style.left = left + "px";
      pop.style.top = top + "px";
      return;
    }
    if (!pop.hidden && !pop.contains(e.target)) closePop();
  });
  pop.querySelector("[data-glossary-close]")?.addEventListener("click", closePop);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !pop.hidden) closePop();
  });
})();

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
