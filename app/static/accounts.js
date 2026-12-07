(() => {
  const t = (s) => (typeof tr === "function" ? tr(String(s)) : String(s));
  const search = document.querySelector("[data-account-search]");
  const filterBtns = [...document.querySelectorAll("[data-account-filter]")];
  const visibleBadge = document.querySelector("[data-rail-visible-count]");
  const cards = [...document.querySelectorAll("[data-account-card]")];
  const railButtons = [...document.querySelectorAll("[data-select-account]")];
  const grid = document.querySelector(".account-card-grid");
  const hostAddr =
    grid?.dataset.accessHost ||
    document.querySelector("[data-access-host]")?.dataset.accessHost ||
    location.hostname;
  let activeFilter = "all";

  function syncRailSelection(activeName) {
    railButtons.forEach((btn) => {
      const selected = btn.dataset.selectAccount === activeName;
      btn.classList.toggle("is-selected", selected);
      btn.setAttribute("aria-pressed", String(selected));
    });
  }

  function focusAccount(name, scroll = true) {
    const targetCard = cards.find((c) => c.dataset.accountName === name);
    if (!targetCard) return;
    cards.forEach((c) => {
      if (c !== targetCard) c.open = false;
    });
    targetCard.open = true;
    syncRailSelection(name);
    if (scroll) {
      targetCard.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }

  railButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const name = btn.dataset.selectAccount;
      focusAccount(name, true);
      if (history.replaceState) {
        history.replaceState(null, "", "#account-" + encodeURIComponent(name));
      }
    });
  });

  cards.forEach((card) => {
    // Sync segmented tabs inside each person card
    const tabBtns = [...card.querySelectorAll("[data-person-tab]")];
    const panes = [...card.querySelectorAll("[data-person-pane]")];
    tabBtns.forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.personTab;
        tabBtns.forEach((b) => {
          const on = b === btn;
          b.classList.toggle("active", on);
          b.setAttribute("aria-selected", String(on));
        });
        panes.forEach((p) => {
          p.hidden = p.dataset.personPane !== key;
        });
      });
    });

    // Sync Terminal / VS Code access guide tabs
    const sshTabs = [...card.querySelectorAll("[data-ssh-guide-tab]")];
    const sshPanes = [...card.querySelectorAll("[data-ssh-guide-pane]")];
    sshTabs.forEach((btn) => {
      btn.addEventListener("click", () => {
        const mode = btn.dataset.sshGuideTab;
        sshTabs.forEach((b) => {
          const on = b === btn;
          b.classList.toggle("active", on);
          b.setAttribute("aria-selected", String(on));
        });
        sshPanes.forEach((p) => {
          p.hidden = p.dataset.sshGuidePane !== mode;
        });
      });
    });

    // Check matching passwords cleanly before modal confirmation
    const pw = card.querySelector('input[name="password"]');
    const pwConfirm = card.querySelector('input[name="password_confirm"]');
    if (pw && pwConfirm) {
      const checkMatch = () => {
        pwConfirm.setCustomValidity(
          pwConfirm.value && pw.value !== pwConfirm.value
            ? t("새 비밀번호와 확인 입력이 일치하지 않습니다.")
            : "",
        );
      };
      pw.addEventListener("input", checkMatch);
      pwConfirm.addEventListener("input", checkMatch);
    }

    card.addEventListener("toggle", () => {
      if (card.open) {
        const name = card.dataset.accountName;
        cards.forEach((c) => {
          if (c !== card) c.open = false;
        });
        syncRailSelection(name);
      }
    });
  });

  const matchesAccount = (el, query) => {
    if (activeFilter === "missing" && el.dataset.missingProfile !== "yes") return false;
    if (activeFilter === "expiring" && el.dataset.hasExpiry !== "yes") return false;
    if (query && !String(el.dataset.search || "").toLocaleLowerCase().includes(query)) return false;
    return true;
  };

  function applyAccountFilter() {
    const query = (search?.value || "").trim().toLocaleLowerCase();
    let visible = 0;
    let firstVisible = null;
    cards.forEach((card) => {
      const show = matchesAccount(card, query);
      card.hidden = !show;
      if (show) {
        visible++;
        if (!firstVisible) firstVisible = card.dataset.accountName;
      }
    });
    railButtons.forEach((btn) => {
      btn.hidden = !matchesAccount(btn, query);
    });
    if (visibleBadge) visibleBadge.textContent = String(visible);
    const empty = document.querySelector("[data-account-empty]");
    if (empty) empty.hidden = visible > 0;
    if (firstVisible && cards.every((c) => !c.open || c.hidden)) {
      focusAccount(firstVisible, false);
    }
  }

  filterBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      activeFilter = btn.dataset.accountFilter || "all";
      filterBtns.forEach((b) => {
        const on = b === btn;
        b.classList.toggle("active", on);
        b.setAttribute("aria-pressed", String(on));
      });
      applyAccountFilter();
    });
  });

  search?.addEventListener("input", applyAccountFilter);

  document.querySelector("[data-open-add-account]")?.addEventListener("click", () => {
    const addBox = document.getElementById("add-account-card");
    if (!addBox) return;
    addBox.open = true;
    addBox.scrollIntoView({ behavior: "smooth", block: "nearest" });
    addBox.querySelector("input[name='new_user']")?.focus();
  });

  document.querySelectorAll("[data-copy-ssh]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const cmd = "ssh -p " + btn.dataset.port + " " + btn.dataset.user + "@" + hostAddr;
      window.orviaCopy?.(cmd, "SSH 접속 명령어를 복사했습니다.");
    });
  });

  document.querySelectorAll("[data-copy-guide]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const cmd = "ssh -p " + btn.dataset.port + " " + btn.dataset.user + "@" + hostAddr;
      const guide = [
        "[" + btn.dataset.lab + "] " + t("GPU 서버 접속 안내"),
        "- " + t("사용자") + ": " + btn.dataset.user,
        "- " + t("접속 명령") + ": " + cmd,
        "- " + t("개인 폴더") + ": /home/" + btn.dataset.user,
        "- " + t("터미널 안내") + ": " + t("PowerShell 또는 터미널에 위 명령어를 붙여넣고 비밀번호를 입력하세요."),
        "- VS Code: " + t("Remote - SSH 확장 설치 후 Connect to Host에 위 주소를 입력하세요."),
      ].join("\n");
      window.orviaCopy?.(guide, "접속 안내 문구를 복사했습니다.");
    });
  });

  if (location.hash && location.hash.startsWith("#account-")) {
    const name = decodeURIComponent(location.hash.slice("#account-".length));
    focusAccount(name, true);
  } else if (cards.length) {
    focusAccount(cards[0].dataset.accountName, false);
  }
})();
