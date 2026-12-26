// ---- Toggleable Row Action Menu, Smart Right-Click Context Menu & Dropdowns ----

let activeRowMenuAnchor = null;
let activeRowMenuTr = null;

function positionMenuAt(menu, target) {
    const menuW = Math.max(156, menu.offsetWidth);
    const menuH = menu.offsetHeight;
    let left;
    let top;
    if (target instanceof Element) {
        const rect = target.getBoundingClientRect();
        left = Math.max(8, Math.min(rect.right - menuW, window.innerWidth - menuW - 8));
        top = rect.bottom + 4;
        if (top + menuH > window.innerHeight - 8) {
            top = Math.max(8, rect.top - menuH - 4);
        }
    } else {
        left = Math.max(8, Math.min(target.x, window.innerWidth - menuW - 8));
        top = target.y;
        if (top + menuH > window.innerHeight - 8) {
            top = Math.max(8, target.y - menuH);
        }
    }
    menu.style.left = left + "px";
    menu.style.top = top + "px";
}

function closeRowMenu() {
    if (activeRowMenuAnchor) {
        activeRowMenuAnchor.setAttribute("aria-expanded", "false");
        activeRowMenuAnchor = null;
    }
    if (activeRowMenuTr) {
        activeRowMenuTr.classList.remove("menu-open");
        activeRowMenuTr = null;
    }
    el.rowMenu.hidden = true;
    el.rowMenu.innerHTML = "";
}

function _appendMenuButton(label, onClick, className = "") {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "menu-item" + (className ? " " + className : "");
    btn.setAttribute("role", "menuitem");
    btn.textContent = label;
    btn.addEventListener("click", () => {
        closeRowMenu();
        onClick();
    });
    el.rowMenu.appendChild(btn);
}

function _appendMenuLink(label, href) {
    const a = document.createElement("a");
    a.className = "menu-item";
    a.setAttribute("role", "menuitem");
    a.href = href;
    a.textContent = label;
    a.addEventListener("click", closeRowMenu);
    el.rowMenu.appendChild(a);
}

function _appendMenuSep() {
    const sep = document.createElement("div");
    sep.className = "menu-sep";
    el.rowMenu.appendChild(sep);
}

function openRowMenu(entry, anchorOrPoint, tr = null) {
    if (anchorOrPoint instanceof Element && activeRowMenuAnchor === anchorOrPoint && !el.rowMenu.hidden) {
        closeRowMenu();
        return;
    }
    hideNameTooltip();
    closeAllDropdowns(el.rowMenu);
    if (activeRowMenuAnchor) activeRowMenuAnchor.setAttribute("aria-expanded", "false");
    if (activeRowMenuTr) activeRowMenuTr.classList.remove("menu-open");
    activeRowMenuAnchor = anchorOrPoint instanceof Element ? anchorOrPoint : null;
    activeRowMenuTr = tr || (anchorOrPoint instanceof Element ? anchorOrPoint.closest("tr") : null);
    el.rowMenu.innerHTML = "";

    if (!entry.broken && !entry.escaped) {
        if (!entry.is_dir) {
            _appendMenuButton("Preview", () => openPreview(entry));
            _appendMenuLink("Download", "/_tfb/download" + entry.href);
            _appendMenuButton("Copy curl command", () => copyCurlCommand(entry));
            _appendMenuButton("SHA-256 checksum", () => showChecksum(entry));
        } else {
            _appendMenuLink("Download ZIP", "/_tfb/archive" + entry.href + "?format=zip");
            _appendMenuLink("Download TAR.GZ", "/_tfb/archive" + entry.href + "?format=tar&compress=1");
        }
    }

    if (!state.info.read_only) {
        if (el.rowMenu.children.length) _appendMenuSep();
        _appendMenuButton("Rename", () => renameEntry(entry));
        _appendMenuButton("Move...", () => moveOrCopyEntries([entry.path], "move"));
        _appendMenuButton("Copy...", () => moveOrCopyEntries([entry.path], "copy"));
        _appendMenuSep();
        _appendMenuButton("Delete", () => deleteEntries([entry.path], entry), "danger");
    }

    if (activeRowMenuAnchor) activeRowMenuAnchor.setAttribute("aria-expanded", "true");
    if (activeRowMenuTr) activeRowMenuTr.classList.add("menu-open");
    el.rowMenu.hidden = false;
    positionMenuAt(el.rowMenu, anchorOrPoint);
}

function openBulkContextMenu(point, tr = null) {
    hideNameTooltip();
    closeAllDropdowns(el.rowMenu);
    if (activeRowMenuAnchor) activeRowMenuAnchor.setAttribute("aria-expanded", "false");
    if (activeRowMenuTr) activeRowMenuTr.classList.remove("menu-open");
    activeRowMenuAnchor = null;
    activeRowMenuTr = tr;
    el.rowMenu.innerHTML = "";

    const header = document.createElement("div");
    header.className = "menu-header";
    header.textContent = `${state.selected.size} selected`;
    el.rowMenu.appendChild(header);
    _appendMenuButton("Download ZIP", () => downloadBulkZip());

    if (!state.info.read_only) {
        _appendMenuSep();
        _appendMenuButton("Move...", () => moveOrCopyEntries(Array.from(state.selected), "move"));
        _appendMenuButton("Copy...", () => moveOrCopyEntries(Array.from(state.selected), "copy"));
        _appendMenuSep();
        _appendMenuButton("Delete", () => deleteEntries(Array.from(state.selected)), "danger");
    }

    _appendMenuSep();
    _appendMenuButton("Clear selection", () => {
        clearSelection();
        renderTable();
        updateBulkBar();
    });

    if (activeRowMenuTr) activeRowMenuTr.classList.add("menu-open");
    el.rowMenu.hidden = false;
    positionMenuAt(el.rowMenu, point);
}

// ---- Unified Dropdown Controller ----

function setDropdownOpen(trigger, panel, isOpen) {
    if (!trigger || !panel) return;
    panel.hidden = !isOpen;
    trigger.setAttribute("aria-expanded", isOpen ? "true" : "false");
}

function closeAllDropdowns(exceptPanel = null) {
    let closed = false;
    if (exceptPanel !== el.rowMenu && el.rowMenu && !el.rowMenu.hidden) {
        closeRowMenu();
        closed = true;
    }
    if (exceptPanel !== el.crumbMenu && el.crumbMenu && !el.crumbMenu.hidden) {
        closeCrumbMenu();
        closed = true;
    }
    if (exceptPanel !== el.uploadMorePanel && el.uploadMorePanel && !el.uploadMorePanel.hidden) {
        setDropdownOpen(el.uploadMoreBtn, el.uploadMorePanel, false);
        closed = true;
    }
    if (exceptPanel !== el.conflictPanel && el.conflictPanel && !el.conflictPanel.hidden) {
        setDropdownOpen(el.conflictTrigger, el.conflictPanel, false);
        closed = true;
    }
    return closed;
}

function setConflictPolicy(value) {
    const labels = { rename: "Rename", overwrite: "Overwrite", skip: "Skip" };
    if (!labels[value]) return;
    state.conflictPolicy = value;
    if (el.conflictDropdown) el.conflictDropdown.dataset.value = value;
    if (el.conflictLabel) el.conflictLabel.textContent = labels[value];
    if (el.conflictPanel) {
        for (const opt of el.conflictPanel.querySelectorAll("[role='option']")) {
            const selected = opt.dataset.value === value;
            opt.classList.toggle("is-selected", selected);
            opt.setAttribute("aria-selected", selected ? "true" : "false");
        }
    }
    try { localStorage.setItem(STORAGE_CONFLICT, value); } catch (_) {}
}

function bindDropdownKeyboard(trigger, panel) {
    const items = () => Array.from(panel.querySelectorAll(".menu-item:not([hidden])"));
    trigger.addEventListener("keydown", (ev) => {
        if (ev.key === "ArrowDown" && panel.hidden) {
            ev.preventDefault();
            closeAllDropdowns(panel);
            setDropdownOpen(trigger, panel, true);
            const first = items()[0];
            if (first) first.focus();
        }
    });
    panel.addEventListener("keydown", (ev) => {
        const list = items();
        if (!list.length) return;
        const idx = list.indexOf(document.activeElement);
        if (ev.key === "ArrowDown") {
            ev.preventDefault();
            list[(idx + 1 + list.length) % list.length].focus();
        } else if (ev.key === "ArrowUp") {
            ev.preventDefault();
            list[(idx - 1 + list.length) % list.length].focus();
        } else if (ev.key === "Escape") {
            ev.preventDefault();
            closeAllDropdowns();
            trigger.focus();
        }
    });
}

function initDropdowns() {
    setConflictPolicy(state.conflictPolicy);

    if (el.uploadMoreBtn && el.uploadMorePanel) {
        el.uploadMoreBtn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            const willOpen = el.uploadMorePanel.hidden;
            closeAllDropdowns(willOpen ? el.uploadMorePanel : null);
            setDropdownOpen(el.uploadMoreBtn, el.uploadMorePanel, willOpen);
        });
        bindDropdownKeyboard(el.uploadMoreBtn, el.uploadMorePanel);
    }

    if (el.conflictTrigger && el.conflictPanel) {
        el.conflictTrigger.addEventListener("click", (ev) => {
            ev.stopPropagation();
            const willOpen = el.conflictPanel.hidden;
            closeAllDropdowns(willOpen ? el.conflictPanel : null);
            setDropdownOpen(el.conflictTrigger, el.conflictPanel, willOpen);
        });
        el.conflictPanel.addEventListener("click", (ev) => {
            const option = ev.target.closest("[role='option']");
            if (!option) return;
            setConflictPolicy(option.dataset.value);
            closeAllDropdowns();
            el.conflictTrigger.focus();
        });
        bindDropdownKeyboard(el.conflictTrigger, el.conflictPanel);
    }
}
