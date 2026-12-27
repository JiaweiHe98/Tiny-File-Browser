// ---- Theme Toggle ----

const themeMedia = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)");

function applyTheme(theme) {
    const dark = theme === "dark";
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    if (el.themeBtn) {
        const label = dark ? "Switch to light theme" : "Switch to dark theme";
        el.themeBtn.title = label;
        el.themeBtn.setAttribute("aria-label", label);
    }
}

function initTheme() {
    const saved = lsGet(STORAGE_THEME);
    const initial = saved === "dark" || saved === "light"
        ? saved
        : (themeMedia && themeMedia.matches ? "dark" : "light");
    applyTheme(initial);
    if (el.themeBtn) {
        el.themeBtn.addEventListener("click", () => {
            const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
            applyTheme(next);
            lsSet(STORAGE_THEME, next);
        });
    }
    if (themeMedia && themeMedia.addEventListener) {
        themeMedia.addEventListener("change", (ev) => {
            const cur = lsGet(STORAGE_THEME);
            if (cur !== "dark" && cur !== "light") applyTheme(ev.matches ? "dark" : "light");
        });
    }
}

