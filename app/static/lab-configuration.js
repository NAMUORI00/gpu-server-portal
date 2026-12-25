/* Before and after of the GPU or disk change being made on the page. Nothing is sent from here. */
(() => {
  const root = document.querySelector(".lab-configuration");
  if (!root) return;
  const t = (s) => (typeof tr === "function" ? tr(s) : s),
    byNumber = (a, b) => Number(a) - Number(b),
    before = JSON.parse(root.dataset.gpus).map(String).sort(byNumber),
    size = Number(root.dataset.storage),
    gpus = [...document.querySelectorAll('input[name="gpu_selection"]')],
    storage = document.querySelector('input[name="size_gb"]'),
    slider = document.querySelector('[data-pair="storage-value"]'),
    steps = [...document.querySelectorAll("[data-storage-delta]")],
    form = (gpus[0] || storage)?.form;
  if (!form) return;

  function render() {
    const changes = [];
    let valid;
    if (gpus.length) {
      const after = gpus.filter((i) => i.checked).map((i) => i.value).sort(byNumber);
      valid = after.length > 0;
      root.querySelector("[data-proposed-gpus]").textContent = valid ? "GPU " + after.join(", ") : t("하나 이상 골라야 합니다");
      const added = after.filter((x) => !before.includes(x)),
        removed = before.filter((x) => !after.includes(x));
      if (added.length) changes.push(t("더함") + ": GPU " + added.join(", "));
      if (removed.length) changes.push(t("뺌") + ": GPU " + removed.join(", "));
    } else {
      const amount = Number(storage.value);
      valid = storage.value !== "" && storage.validity.valid;
      root.querySelector("[data-proposed-storage]").textContent = valid ? amount.toLocaleString("en-US") + " GB" : t("입력값 확인 필요");
      if (valid && amount !== size) changes.push((amount > size ? "+" : "") + Math.round(amount - size).toLocaleString("en-US") + " GB");
      steps.forEach((b) => b.setAttribute("aria-pressed", String(Number(b.dataset.baseGb || size) + Number(b.dataset.storageDelta) === amount)));
    }
    root.querySelector("[data-change-items]").textContent = changes.join(" / ");
    root.querySelector("[data-change-status]").textContent = t(
      !valid ? "입력값 확인 필요" : !changes.length ? "바뀌는 것이 없습니다." : gpus.length ? "컨테이너를 새로 만들어 접속과 작업이 끊깁니다." : "다시 시작하지 않고 늘립니다.",
    );
  }

  steps.forEach((button) =>
    button.addEventListener("click", () => {
      const wanted = Number(button.dataset.baseGb || size) + Number(button.dataset.storageDelta);
      storage.value = String(Math.min(Number(storage.max || wanted), wanted));
      if (slider) slider.value = storage.value;
      storage.dispatchEvent(new Event("input", { bubbles: true }));
    }),
  );
  form.addEventListener("input", render);
  form.addEventListener("change", render);
  root.querySelector("[data-reset-comparison]").onclick = () => {
    form.reset();
    render();
  };
  (window.orviaTrReady || Promise.resolve()).finally(render);
  render();
})();
