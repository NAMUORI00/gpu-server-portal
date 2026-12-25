(() => {
  const t = (s) => (typeof tr === "function" ? tr(String(s)) : String(s));
  const search = document.querySelector("[data-account-search]");
  const filters = [...document.querySelectorAll("[data-account-filter]")];
  const people = [...document.querySelectorAll("[data-account-card]")];
  const host = document.querySelector("[data-access-host]")?.dataset.accessHost || location.hostname;
  let filter = "all";

  // Buttons that show one of several panes: aria-selected on the button, hidden on the panes.
  function tabs(scope, name, pane) {
    const buttons = [...scope.querySelectorAll("[data-" + name + "]")];
    buttons.forEach((button) =>
      button.addEventListener("click", () => {
        buttons.forEach((b) => {
          b.classList.toggle("active", b === button);
          b.setAttribute("aria-selected", String(b === button));
        });
        scope.querySelectorAll("[data-" + pane + "]").forEach((p) => {
          p.hidden = p.getAttribute("data-" + pane) !== button.getAttribute("data-" + name);
        });
      }),
    );
  }

  people.forEach((person) => {
    tabs(person, "person-tab", "person-pane");
    tabs(person, "ssh-guide-tab", "ssh-guide-pane");
    const pw = person.querySelector('input[name="password"]');
    const again = person.querySelector('input[name="password_confirm"]');
    const check = () =>
      again.setCustomValidity(again.value && pw.value !== again.value ? t("새 비밀번호와 확인 입력이 일치하지 않습니다.") : "");
    pw?.addEventListener("input", check);
    again?.addEventListener("input", check);
    person.addEventListener("toggle", () => {
      if (person.open) people.forEach((other) => other !== person && (other.open = false));
    });
  });

  function applyFilter() {
    const query = (search?.value || "").trim().toLocaleLowerCase();
    let visible = 0;
    people.forEach((person) => {
      const d = person.dataset;
      person.hidden =
        (filter === "missing" && d.missingProfile !== "yes") ||
        (filter === "expiring" && d.hasExpiry !== "yes") ||
        Boolean(query && !String(d.search || "").toLocaleLowerCase().includes(query));
      if (!person.hidden) visible++;
    });
    const count = document.querySelector("[data-account-count]");
    if (count) count.textContent = String(visible);
    const empty = document.querySelector("[data-account-empty]");
    if (empty) empty.hidden = visible > 0 || !people.length;
  }
  filters.forEach((button) =>
    button.addEventListener("click", () => {
      filter = button.dataset.accountFilter;
      filters.forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
      applyFilter();
    }),
  );
  search?.addEventListener("input", applyFilter);

  const command = (d) => "ssh -p " + d.port + " " + d.user + "@" + host;
  document.querySelectorAll("[data-copy-ssh]").forEach((button) =>
    button.addEventListener("click", () => window.orviaCopy(command(button.dataset), "SSH 접속 명령어를 복사했습니다.")),
  );
  document.querySelectorAll("[data-copy-guide]").forEach((button) =>
    button.addEventListener("click", () => {
      const d = button.dataset;
      const guide = [
        "[" + d.lab + "] " + t("GPU 서버 접속 안내"),
        "- " + t("사용자") + ": " + d.user,
        "- " + t("접속 명령") + ": " + command(d),
        "- " + t("개인 폴더") + ": /home/" + d.user,
        "- " + t("터미널 안내") + ": " + t("PowerShell 또는 터미널에 위 명령어를 붙여넣고 비밀번호를 입력하세요."),
        "- VS Code: " + t("Remote - SSH 확장 설치 후 Connect to Host에 위 주소를 입력하세요."),
      ].join("\n");
      window.orviaCopy(guide, "접속 안내 문구를 복사했습니다.");
    }),
  );

  if (location.hash.startsWith("#account-")) {
    const person = document.getElementById(decodeURIComponent(location.hash.slice(1)));
    if (person) {
      person.open = true;
      person.scrollIntoView({ block: "start" });
    }
  }
})();
