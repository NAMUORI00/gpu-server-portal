/* The accounts of a lab: finding one, opening its window, and what its forms check before they are sent. */
(() => {
  const t = (s) => (typeof tr === "function" ? tr(s) : s);

  /* A form that only keeps values (data-changed) can be saved once one of them differs. */
  document.querySelectorAll("form[data-changed]").forEach((form) => {
    const button = form.querySelector("button:not([type])");
    if (!button || button.disabled) return;
    const check = () => {
      button.disabled = ![...form.elements].some((field) => field.name && field.type !== "hidden" && field.value !== field.defaultValue);
    };
    form.addEventListener("input", check);
    // A browser that comes back to the page may have put the typed values in again.
    window.addEventListener("pageshow", check);
    form.closest("dialog:not(.drawer)")?.addEventListener("close", () => {
      form.reset();
      check();
    });
    form.querySelector("[autofocus]")?.addEventListener("focus", (event) => event.target.select());
    check();
  });

  /* A new password is typed twice. What was typed does not outlive its window. */
  document.querySelectorAll('input[name="password_confirm"]').forEach((again) => {
    const first = again.form.elements.password,
      check = () => again.setCustomValidity(again.value && again.value !== first.value ? t("새 비밀번호와 확인 입력이 일치하지 않습니다.") : "");
    first.addEventListener("input", check);
    again.addEventListener("input", check);
  });
  document.querySelectorAll("dialog").forEach((dialog) =>
    dialog.addEventListener("close", () => dialog.querySelectorAll('input[type="password"]').forEach((field) => (field.value = ""))),
  );

  /* The list shows what is typed and chosen above it. */
  const search = document.querySelector("[data-account-search]"),
    filter = document.querySelector("[data-account-filter]"),
    rows = [...document.querySelectorAll("[data-account-row]")];
  function find() {
    const words = search.value.trim().toLocaleLowerCase();
    let found = 0;
    for (const row of rows) {
      const { kinds, search: text } = row.dataset;
      row.hidden = !kinds.split(" ").includes(filter.value) || !text.toLocaleLowerCase().includes(words);
      if (!row.hidden) found++;
    }
    document.querySelector("[data-account-count]").textContent = t(found === 1 ? "#one-account" : "#many-accounts").replace("{n}", found);
    document.querySelector("[data-account-empty]").hidden = found > 0 || !rows.length;
  }
  if (search) {
    const look = () => (window.orviaTrReady || Promise.resolve()).then(find);
    search.addEventListener("input", look);
    filter.addEventListener("change", look);
    window.addEventListener("pageshow", look);
  }

  /* An end date that is past or comes within two weeks gets a mark. */
  const today = new Date().setHours(0, 0, 0, 0);
  document.querySelectorAll("time[data-expires]").forEach((time) => {
    if (new Date(time.dateTime + "T00:00") - today <= 14 * 86400000) time.className = "state is-warn";
  });

  /* The address names the account whose window is open: other pages lead to it, and going back closes it. */
  const windows = [...document.querySelectorAll("dialog.drawer")];
  let cameFromList = false,
    last = null;
  // A change of the address takes the keyboard away from the list. After the window it goes back to the account there.
  const back = () => last && !last.open && document.querySelector('a[href="#' + CSS.escape(last.id) + '"]')?.focus();
  // An ID can have letters of any language, which the address has as numbers.
  const asked = () => {
    try {
      return decodeURIComponent(location.hash.slice(1));
    } catch (_) {
      return "";
    }
  };
  function open() {
    const id = asked();
    for (const dialog of windows) {
      if (dialog.id === id && !dialog.open) {
        last = dialog;
        dialog.showModal();
        dialog.dispatchEvent(new Event("opened"));
      } else if (dialog.id !== id && dialog.open) dialog.close();
    }
  }
  windows.forEach((dialog) =>
    dialog.addEventListener("close", () => {
      if (dialog.id === asked()) {
        if (cameFromList) return history.back();
        history.replaceState(null, "", location.pathname + location.search);
      }
      back();
    }),
  );
  window.addEventListener("hashchange", () => {
    cameFromList = true;
    open();
    back();
  });
  open();

  /* What somebody who has just got an account needs, ready to be sent. */
  document.querySelectorAll("[data-copy-guide]").forEach((button) =>
    button.addEventListener("click", () => {
      const { lab, user, home, command } = button.dataset;
      window.orviaCopy(
        [
          "[" + lab + "] " + t("GPU 서버 접속 안내"),
          "- " + t("계정") + ": " + user,
          "- " + t("접속 명령") + ": " + command,
          "- " + t("개인 폴더") + ": " + home,
          "- " + t("터미널 안내") + ": " + t("PowerShell 또는 터미널에 위 명령어를 붙여넣고 비밀번호를 입력하세요."),
          "- VS Code: " + t("Remote - SSH 확장 설치 후 Connect to Host에 위 주소를 입력하세요."),
        ].join("\n"),
        "접속 안내를 복사했습니다.",
      );
    }),
  );

  /* An account that is being added or deleted: once the list of work says it is over, the page shows the accounts as they are then. */
  const work = rows.length && document.getElementById("backup-jobs"),
    going = () => work.querySelectorAll(".state:not(.is-done, .is-bad)").length;
  if (work && going()) {
    const before = going();
    new MutationObserver(() => {
      if (going() < before && !document.querySelector("dialog[open]")) location.reload();
    }).observe(work, { childList: true });
  }
})();
