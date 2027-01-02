// ---- Singleton Hover Popover for Truncated Names, Symlinks & Preview Titles ----

let tipTimer = null;
let tipTarget = null;

function restoreSavedTitle(node) {
    if (!node) return;
    const saved = node.getAttribute("data-saved-title");
    if (saved !== null) {
        if (node.getAttribute("title") === null) {
            node.setAttribute("title", saved);
        }
        node.removeAttribute("data-saved-title");
    }
}

function hideNameTooltip() {
    if (tipTimer) {
        clearTimeout(tipTimer);
        tipTimer = null;
    }
    if (tipTarget) {
        restoreSavedTitle(tipTarget);
        tipTarget = null;
    }
    if (!el.nameTooltip) return;
    el.nameTooltip.hidden = true;
    el.nameTooltip.innerHTML = "";
    el.nameTooltip.classList.remove("in-modal", "is-action-tip");
    if (el.nameTooltip.parentElement !== document.body) {
        document.body.appendChild(el.nameTooltip);
    }
}

function showNameTooltip(target, opts) {
    if (!el.nameTooltip || !target || !target.isConnected) return;
    const isActionTip = Boolean(opts && opts.isActionTip);
    const hasLink = Boolean(!isActionTip && opts && opts.symlinkTarget);
    const truncated = Boolean(!isActionTip && opts && opts.isTruncated && opts.isTruncated());
    const text = (opts && opts.getText && opts.getText()) || "";
    if (isActionTip) {
        if (!text) return;
    } else if (!truncated && !hasLink) {
        return;
    }

    if (tipTarget && tipTarget !== target) {
        restoreSavedTitle(tipTarget);
    }
    tipTarget = target;

    const currentTitle = target.getAttribute("title");
    if (currentTitle !== null && target.getAttribute("data-saved-title") === null) {
        target.setAttribute("data-saved-title", currentTitle);
        target.removeAttribute("title");
    }

    el.nameTooltip.innerHTML = "";
    el.nameTooltip.classList.toggle("is-action-tip", isActionTip);
    const main = document.createElement("div");
    main.className = "name-tooltip-main";
    main.textContent = text;
    el.nameTooltip.appendChild(main);

    if (hasLink) {
        const linkLine = document.createElement("div");
        linkLine.className = "name-tooltip-link" + (opts.symlinkClass ? " " + opts.symlinkClass : "");
        linkLine.textContent = "\u2192 " + opts.symlinkTarget;
        el.nameTooltip.appendChild(linkLine);
    }

    const topDlg = getTopOpenDialog();
    const insideModal = Boolean(topDlg && topDlg.contains(target));
    if (insideModal) {
        if (el.nameTooltip.parentElement !== topDlg) topDlg.appendChild(el.nameTooltip);
        el.nameTooltip.classList.add("in-modal");
    } else {
        if (el.nameTooltip.parentElement !== document.body) document.body.appendChild(el.nameTooltip);
        el.nameTooltip.classList.remove("in-modal");
    }

    el.nameTooltip.style.left = "-9999px";
    el.nameTooltip.style.top = "-9999px";
    el.nameTooltip.hidden = false;

    const rect = target.getBoundingClientRect();
    const tipW = el.nameTooltip.offsetWidth;
    const tipH = el.nameTooltip.offsetHeight;
    let left = isActionTip
        ? Math.max(8, Math.min(rect.left + rect.width / 2 - tipW / 2, window.innerWidth - tipW - 8))
        : Math.max(8, Math.min(rect.left, window.innerWidth - tipW - 8));
    let top = rect.bottom + 6;
    if (top + tipH > window.innerHeight - 8) {
        top = Math.max(8, rect.top - tipH - 6);
    }
    el.nameTooltip.style.left = left + "px";
    el.nameTooltip.style.top = top + "px";
}

function attachNameTooltip(target, opts) {
    if (!target) return;
    target.addEventListener("mouseenter", () => {
        if (tipTimer) clearTimeout(tipTimer);
        if (!opts.symlinkTarget && !(opts.isTruncated && opts.isTruncated())) return;
        tipTimer = setTimeout(() => {
            tipTimer = null;
            showNameTooltip(target, opts);
        }, 220);
    });
    target.addEventListener("mouseleave", hideNameTooltip);
    target.addEventListener("mousedown", hideNameTooltip);
    target.addEventListener("focus", () => {
        let focusVisible = false;
        try { focusVisible = target.matches(":focus-visible"); } catch (_) {}
        if (!focusVisible) return;
        if (tipTimer) { clearTimeout(tipTimer); tipTimer = null; }
        showNameTooltip(target, opts);
    });
    target.addEventListener("blur", hideNameTooltip);
}

const ACTION_TIP_SELECTOR = ".icon-button, .address-btn, .view-toggle-btn, .split-more-trigger, .upload-more-trigger";
function _getActionTipText(btn) {
    return btn.getAttribute("data-saved-title") || btn.getAttribute("title") || btn.getAttribute("aria-label") || "";
}
document.addEventListener("pointerover", (ev) => {
    if (ev.pointerType === "touch") return;
    const btn = ev.target && ev.target.closest ? ev.target.closest(ACTION_TIP_SELECTOR) : null;
    if (!btn || btn.disabled || (ev.relatedTarget && btn.contains(ev.relatedTarget))) return;
    if (tipTimer) clearTimeout(tipTimer);
    tipTimer = setTimeout(() => {
        tipTimer = null;
        if (btn.isConnected && !btn.disabled) {
            showNameTooltip(btn, { isActionTip: true, getText: () => _getActionTipText(btn) });
        }
    }, 150);
});
document.addEventListener("pointerout", (ev) => {
    const btn = ev.target && ev.target.closest ? ev.target.closest(ACTION_TIP_SELECTOR) : null;
    if (!btn || (ev.relatedTarget && btn.contains(ev.relatedTarget))) return;
    hideNameTooltip();
});
document.addEventListener("focusin", (ev) => {
    const btn = ev.target && ev.target.closest ? ev.target.closest(ACTION_TIP_SELECTOR) : null;
    if (!btn || btn.disabled) return;
    let focusVisible = false;
    try { focusVisible = btn.matches(":focus-visible"); } catch (_) {}
    if (!focusVisible) return;
    if (tipTimer) { clearTimeout(tipTimer); tipTimer = null; }
    showNameTooltip(btn, { isActionTip: true, getText: () => _getActionTipText(btn) });
});
document.addEventListener("focusout", (ev) => {
    const btn = ev.target && ev.target.closest ? ev.target.closest(ACTION_TIP_SELECTOR) : null;
    if (!btn || (ev.relatedTarget && btn.contains(ev.relatedTarget))) return;
    hideNameTooltip();
});
document.addEventListener("click", () => hideNameTooltip(), true);

if (el.previewTitle) {
    attachNameTooltip(el.previewTitle, {
        isTruncated: () => el.previewTitle.scrollWidth > el.previewTitle.clientWidth + 1,
        getText: () => el.previewTitle.textContent || "",
    });
}

_hideTooltip = hideNameTooltip;
