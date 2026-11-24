let messages = {},
  translationPattern = null;
const tr = (text) =>
  typeof text === "string" && translationPattern
    ? text.replace(translationPattern, (m) => messages[m])
    : text;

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

document
  .querySelector("[data-refresh]")
  ?.addEventListener("click", () => location.reload());

const helpBanner = document.getElementById("help-banner");
const helpToggle = document.querySelector("[data-help-toggle]");
if (helpBanner && helpToggle) {
  const setHelp = (open) => {
    helpBanner.hidden = !open;
    helpToggle.setAttribute("aria-expanded", String(open));
    document.getElementById("twin")?.classList.toggle("help-active", open);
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
      btn.classList.toggle("active", on);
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
        const found = d.jobs.filter((j) => j.lab === jobs.dataset.lab);
        if (found.length)
          jobs.replaceChildren(
            ...found.map((j) => {
              const p = document.createElement("p");
              p.textContent = j.time + " · " + tr(j.state) + " · " + tr(j.message);
              if (j.path) {
                const code = document.createElement("code");
                code.textContent = j.path;
                p.append(code);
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

const resourceUser = document.querySelector("[data-resource-user]");
if (resourceUser) {
  const cpu = document.querySelector("#cpu-value"),
    ram = document.querySelector("#ram-value"),
    scopeSelect = document.querySelector("[data-limit-scope]"),
    userRow = document.querySelector("[data-limit-user-field]");
  const preview = () => {
    const isAll = scopeSelect?.value === "all";
    const isShared = resourceUser.dataset.sharedLayout === "yes";
    if (userRow) userRow.hidden = isAll || isShared;
    const previewEl = document.querySelector("#resource-preview");
    if (!previewEl || document.getElementById("resource-preview-title")) return;
    const targetLabel = isShared
      ? (resourceUser.dataset.labTitle || tr("연구실 전체")) + " " + tr("공용 환경")
      : isAll
        ? tr("연구실 전체")
        : resourceUser.value;
    previewEl.textContent =
      targetLabel +
      " → CPU " +
      (Number(cpu.value) === 0 ? tr("제한 없음") : cpu.value + " " + tr("코어")) +
      " / RAM " +
      (Number(ram.value) === 0 ? tr("제한 없음") : ram.value + " GiB");
  };
  scopeSelect?.addEventListener("change", preview);
  resourceUser.addEventListener("change", () => {
    cpu.value = resourceUser.selectedOptions[0].dataset.cpu;
    ram.value = resourceUser.selectedOptions[0].dataset.ram;
    cpu.dispatchEvent(new Event("input", { bubbles: true }));
    ram.dispatchEvent(new Event("input", { bubbles: true }));
    preview();
  });
  cpu.addEventListener("input", preview);
  ram.addEventListener("input", preview);
  document
    .querySelectorAll("[data-pair]")
    .forEach((s) => s.addEventListener("input", preview));
  preview();
}

(() => {
  const pop = document.getElementById("orvia-glossary-pop");
  const titleEl = document.getElementById("orvia-glossary-title");
  const bodyEl = document.getElementById("orvia-glossary-body");
  if (!pop || !titleEl || !bodyEl) return;
  const GLOSSARY = {
    gpu_load: {
      title: "GPU 연산 부하 · GPU 메모리 (VRAM)",
      body: "연산 부하(%)는 GPU가 AI 학습·계산을 얼마나 바쁘게 수행 중인지 뜻합니다. GPU 메모리(VRAM)는 모델과 학습 데이터를 올려두는 전용 공간이며 100%에 가까워지면 메모리 부족 오류가 발생할 수 있습니다.",
    },
    shared_container: {
      title: "공용 컨테이너와 개인 폴더 격리",
      body: "같은 연구실 구성원이 Python·CUDA 같은 실행환경과 SSH 포트를 함께 사용합니다. 개인 작업 폴더(/home/<ID>)는 계정별로 격리되어 다른 구성원이 열람할 수 없습니다.",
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
    buttons.forEach((btn) => {
      const on = btn.dataset.setTheme === theme;
      btn.classList.toggle("active", on);
      btn.setAttribute("aria-pressed", String(on));
    });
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
