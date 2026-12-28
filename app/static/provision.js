/* Adding a lab: the forms of both ways, the three steps of a new lab, and the work on it. */
(() => {
  const byId = (id) => document.getElementById(id);

  /* What is wrong stands under its field, in the words of its rule, not in a bubble of the browser.
     check() marks the fields of a part of a form and puts the keyboard into the first wrong one. */
  const mark = (input) => {
    const wrong = !input.checkValidity();
    if (wrong) input.setAttribute("aria-invalid", "true");
    else input.removeAttribute("aria-invalid");
    return wrong;
  };
  const check = (part) => {
    const wrong = [...part.querySelectorAll("input, select")].filter(mark);
    for (const input of wrong) input.closest("details")?.setAttribute("open", "");
    wrong[0]?.focus();
    return !wrong.length;
  };
  const again = (event) => event.target.matches("[aria-invalid]") && mark(event.target);
  document.addEventListener("input", again);
  document.addEventListener("change", again);

  // Pressing Enter in a field presses the button of the form as well, so its click is the one place to look at.
  document.querySelectorAll("form[data-checked]").forEach((form) => {
    form.noValidate = true;
    form.querySelector("button:not([type=button])").addEventListener("click", (event) => check(form) || event.preventDefault());
  });

  // The window of a container whose form was refused opens again, with what was typed.
  document.querySelector("dialog[data-again]")?.showModal();

  // The folder of a waiting plan, with the whole path under it.
  document.querySelectorAll("[data-storage-root]").forEach((input) =>
    input.addEventListener("input", () => {
      if (input.checkValidity()) input.form.querySelector("[data-storage-preview]").textContent = input.dataset.storageRoot.replace(/\/$/, "") + "/" + input.value;
    }),
  );

  // One filled button at a time: that of the waiting plan, or that of the form for another lab.
  const another = byId("another-lab"),
    filled = document.querySelector("#provision-plans .primary");
  another?.addEventListener("toggle", () => filled?.classList.toggle("primary", !another.open));

  /* ---------- the three steps ---------- */
  const form = byId("create-lab-form");
  if (form) {
    const field = form.elements,
      steps = [...form.querySelectorAll("[data-wizard-step]")],
      labels = [...form.querySelectorAll("[data-step-label]")],
      last = steps.length - 1,
      back = byId("wizard-back"),
      next = byId("wizard-next"),
      submit = byId("wizard-submit"),
      tag = byId("provision-tag"),
      note = byId("provision-catalog-status"),
      source = byId("new-source"),
      bases = JSON.parse(tag.dataset.bases);
    let step = 0;
    form.noValidate = true;
    field.id.value = "lab-" + Array.from(crypto.getRandomValues(new Uint8Array(4)), (n) => n.toString(16).padStart(2, "0")).join("");

    const go = (to, scroll = true) => {
      step = to;
      steps.forEach((part, i) => (part.hidden = i !== step));
      labels.forEach((label, i) => {
        label.classList.toggle("is-done", i < step);
        if (i === step) label.setAttribute("aria-current", "step");
        else label.removeAttribute("aria-current");
      });
      back.hidden = !step;
      next.hidden = step === last;
      submit.hidden = step !== last;
      if (scroll && form.getBoundingClientRect().top < 0) form.scrollIntoView({ block: "start" });
      const first = steps[step].querySelector("input");
      ((first.type === "radio" && steps[step].querySelector(":checked")) || first).focus({ preventScroll: true });
    };
    const forward = () => check(steps[step]) && step < last && go(step + 1);
    next.addEventListener("click", forward);
    back.addEventListener("click", () => go(step - 1));
    submit.addEventListener("click", (event) => {
      if (step === last && check(steps[step])) return;
      event.preventDefault();
      if (step < last) forward();
    });

    /* What was chosen so far. The version of an image is one word. */
    const word = (text) => {
      const span = document.createElement("span");
      span.className = "nowrap";
      span.textContent = text;
      return span;
    };
    const summary = () => {
      const title = field.title.value.trim(),
        own = source?.value && source.selectedOptions[0].dataset;
      const values = {
        title: [title && OrviaParts.labName(title)],
        image: own ? [own.image, OrviaParts.labName(own.lab)] : [field.image_provider.value === "cuda" ? "NVIDIA CUDA" : "NVIDIA PyTorch", tag.value && word(tag.value)],
        gpu: [form.querySelector("[name=gpu_index]:checked")?.value],
        storage: [field.storage_gb.value && OrviaUnits.disk(field.storage_gb.value)],
        user: [field.new_user.value],
      };
      for (const [name, lines] of Object.entries(values)) {
        const told = lines.filter(Boolean);
        byId("blueprint-" + name).replaceChildren(
          ...(told.length ? told : [tr("미입력")]).map((part) => {
            const line = document.createElement("span");
            if (!told.length) line.className = "note";
            line.append(part);
            return line;
          }),
        );
      }
    };
    form.addEventListener("input", summary);
    form.addEventListener("change", summary);

    /* The versions of the chosen image: those other labs use at once, then the list of NVIDIA. */
    const lists = new Map();
    let wanted = bases[0]?.tag || "",
      asked = 0;
    const option = (value, text = value) => new Option(text, value);
    const group = (name, tags) => {
      const node = document.createElement("optgroup");
      node.label = tr(name);
      node.append(...tags.map((t) => option(t)));
      return node;
    };
    const say = (text, retry = false) => {
      note.textContent = tr(text);
      if (!retry) return;
      const button = document.createElement("button");
      button.type = "button";
      button.className = "link-button";
      button.textContent = tr("다시 시도");
      // The button is gone while the list is on its way. Whoever waits goes on from the list, or from the next button.
      button.addEventListener("click", async () => {
        await versions();
        if (document.activeElement === document.body) (note.querySelector("button") || tag).focus();
      });
      note.append(" ", button);
    };
    const offer = (provider, tags) => {
      const used = bases.filter((base) => base.provider === provider).map((base) => base.tag),
        others = tags.filter((t) => !used.includes(t) && (provider !== "cuda" || t.toLowerCase().includes("ubuntu")));
      tag.replaceChildren(...(used.length && others.length ? [group("다른 연구실에서 사용 중", used), group("NVIDIA 공식 버전", others)] : [...used, ...others].map((t) => option(t))));
      if (used.concat(others).includes(wanted)) tag.value = wanted;
      if (tag.hasAttribute("aria-invalid")) mark(tag);
      summary();
      return used.length + others.length;
    };
    async function versions() {
      const provider = field.image_provider.value,
        turn = ++asked;
      say("");
      if (!offer(provider, lists.get(provider) || [])) tag.replaceChildren(option("", tr("목록을 불러오는 중")));
      if (lists.has(provider)) return;
      let answer = {};
      try {
        const response = await fetch("/api/images/" + provider);
        if (response.ok) answer = await response.json();
      } catch (_) {
        /* The words below say it. */
      }
      if (turn !== asked) return;
      const tags = (answer.tags || []).map((item) => item.tag);
      if (tags.length && !answer.stale) lists.set(provider, tags);
      const found = offer(provider, tags);
      if (!tags.length) say("NVIDIA의 버전 목록을 불러오지 못했습니다.", true);
      else if (answer.stale) say("최신 목록을 불러오지 못해 이전 목록을 표시합니다.");
      if (!found) tag.replaceChildren(option("", tr("선택할 수 있는 버전이 없습니다.")));
    }
    form.querySelectorAll("[name=image_provider]").forEach((radio) => radio.addEventListener("change", versions));
    tag.addEventListener("change", () => (wanted = tag.value));

    // The image of a registered container takes the place of the two above.
    const image = () => {
      const own = Boolean(source?.value);
      field.image_mode.value = own ? "registered" : "official";
      for (const input of [...form.querySelectorAll("[name=image_provider]"), tag]) input.disabled = own;
      if (own) {
        asked++;
        mark(tag);
        say("고급 설정에서 고른 이미지를 사용합니다.");
      } else versions();
    };
    source?.addEventListener("change", image);

    /* The server can still refuse: a name that is taken, a full disk. Then what was typed comes back, but never the password. */
    const KEPT = "add-lab-form",
      kinds = ["title", "image_provider", "source_container", "id", "storage_name", "gpu_index", "storage_gb", "new_user", "display_name", "student_id"];
    form.addEventListener("submit", (event) => {
      if (event.defaultPrevented) return;
      try {
        sessionStorage.setItem(KEPT, JSON.stringify({ tag: tag.value, ...Object.fromEntries(kinds.map((name) => [name, field[name]?.value || ""])) }));
      } catch (_) {
        /* Without it the form is empty again. */
      }
    });
    let kept = null;
    try {
      kept = document.querySelector("main > .notice.is-bad") && JSON.parse(sessionStorage.getItem(KEPT));
      sessionStorage.removeItem(KEPT);
    } catch (_) {
      /* Nothing was kept. */
    }

    window.orviaTrReady.finally(() => {
      if (kept) {
        for (const name of kinds) if (field[name] && kept[name]) field[name].value = kept[name];
        byId("storage-range").value = field.storage_gb.value;
        wanted = kept.tag;
        if (another) another.open = true;
        go(last, false);
        field.password.focus({ preventScroll: true });
      }
      image();
    });
  }

  /* ---------- the work on a new lab ---------- */
  const list = byId("provision-jobs");
  if (!list) return;
  const names = JSON.parse(list.dataset.names),
    plans = [...document.querySelectorAll("[data-plan]")],
    running = (job) => ["queued", "running"].includes(job.state);
  const line = (job) => {
    const item = document.createElement("li"),
      words = document.createElement("span"),
      name = window.OrviaParts.labName(names[job.lab] || job.lab);
    words.dataset.message = "";
    if (job.state === "interrupted") words.textContent = tr("연구실을 만드는 작업이 중간에 멈췄습니다. 서버에 남은 컨테이너나 디스크가 있는지 확인한 뒤 다시 시도하세요.");
    else if (["running", "failed"].includes(job.state)) words.textContent = tr(job.message);
    let title = name;
    if (job.state === "complete") {
      title = document.createElement("a");
      title.href = "/labs/" + encodeURIComponent(job.lab);
      title.append(name);
    }
    item.append(title, words, window.OrviaParts.jobState(job.state));
    return item;
  };
  // Only while something is being made. A plan leaves the list of the waiting ones with its lab and comes back when the work fails.
  let last = "";
  const follow = async () => {
    const response = !document.hidden && (await fetch("/api/provision").catch(() => null));
    if (response?.ok) {
      const { jobs, plans: left } = await response.json(),
        open = new Set(left.map((plan) => plan.id)),
        busy = new Set(jobs.filter(running).map((job) => job.lab));
      for (const plan of plans) plan.hidden = !open.has(plan.dataset.plan) || busy.has(plan.dataset.plan);
      byId("provision-plans").hidden = plans.every((plan) => plan.hidden);
      const shown = jobs.filter((job) => running(job) || open.has(job.lab) || Number(job.id.split("-").pop()) > Number(list.dataset.since)),
        text = JSON.stringify(shown);
      if (text !== last) list.replaceChildren(...shown.map(line));
      last = text;
      byId("provision-progress").hidden = !shown.length;
      if (!busy.size) return;
    }
    setTimeout(follow, 5000);
  };
  if ("busy" in list.dataset) setTimeout(follow, 5000);
})();
