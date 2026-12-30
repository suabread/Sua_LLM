"use strict";

// Apply the selected palette before the first paint. Only this preference is
// stored in the browser, never chat text or drafts.
(() => {
  const system = matchMedia("(prefers-color-scheme: dark)");
  const key = "sua.theme";
  let preference = "auto";
  try { preference = localStorage.getItem(key) || "auto"; } catch {}
  function paint() {
    const theme = ["light", "dark"].includes(preference) ? preference : system.matches ? "dark" : "light";
    document.documentElement.dataset.theme = theme;
    const button = document.getElementById("theme");
    if (!button) return;
    button.querySelector("use").setAttribute("href", theme === "dark" ? "#moon" : "#sun");
    for (const item of document.querySelectorAll("[data-theme-choice]")) {
      item.setAttribute("aria-pressed", String(item.dataset.themeChoice === preference));
    }
  }
  paint();
  system.addEventListener("change", paint);
  window.addEventListener("storage", event => {
    if (event.key === key || event.key === null) {
      preference = event.newValue || "auto";
      paint();
    }
  });
  document.addEventListener("DOMContentLoaded", () => {
    paint();
    for (const item of document.querySelectorAll("[data-theme-choice]")) {
      item.onclick = () => {
        preference = item.dataset.themeChoice;
        try { localStorage.setItem(key, preference); } catch {}
        paint();
        document.getElementById("theme-options").hidePopover();
      };
    }
  });
})();
