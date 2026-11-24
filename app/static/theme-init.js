(() => {
  try {
    const q = new URLSearchParams(location.search).get("theme");
    let theme = q === "dark" || q === "light" ? q : "";
    if (!theme) {
      const saved = localStorage.getItem("orvia-theme");
      if (saved === "dark" || saved === "light") theme = saved;
    }
    document.documentElement.dataset.theme = theme || "light";
  } catch (_) {
    document.documentElement.dataset.theme = "light";
  }
})();
