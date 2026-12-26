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
    btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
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

function _getSelectedRegularFiles() {
    const files = [];
    for (const p of state.selected) {
        const item = resolveEntry(p);
        if (item && !item.is_dir && !item.broken && !item.escaped) files.push(item);
    }
    return files;
}

function openRowMenu(entry, anchorOrPoint, itemEl = null) {
    if (anchorOrPoint instanceof Element && activeRowMenuAnchor === anchorOrPoint && !el.rowMenu.hidden) {
        closeRowMenu();
        return;
    }
    hideNameTooltip();
    closeAllDropdowns(el.rowMenu);
    if (activeRowMenuAnchor) activeRowMenuAnchor.setAttribute("aria-expanded", "false");
    if (activeRowMenuTr) activeRowMenuTr.classList.remove("menu-open");
    activeRowMenuAnchor = anchorOrPoint instanceof Element ? anchorOrPoint : null;
    activeRowMenuTr = itemEl || (anchorOrPoint instanceof Element ? anchorOrPoint.closest("tr, .folder-card, .file-card") : null);
    el.rowMenu.innerHTML = "";

    const accessible = !entry.broken && !entry.escaped;
    if (!state.info.read_only || accessible) {
        const isSel = state.selected.has(entry.path);
        _appendMenuButton(isSel ? "Deselect" : "Select", () => {
            const visible = getVisibleEntries();
            if (isSel) deselectPath(entry.path);
            else selectEntry(entry);
            state.lastCheckedIndex = visible.findIndex((e) => e.path === entry.path);
            if (typeof syncSelectionDom === "function") syncSelectionDom(visible);
        });
        if (accessible || !state.info.read_only) _appendMenuSep();
    }

    if (accessible) {
        if (!entry.is_dir) {
            _appendMenuButton("Preview", () => openPreview(entry));
            _appendMenuLink("Download", "/_tfb/download" + entry.href);
            _appendMenuButton("Copy curl command", () => copyCurlCommand(entry));
            _appendMenuButton("SHA-256 checksum", () => showChecksum(entry));
            _appendMenuButton("Compare with...", async () => {
                if (typeof pickFileForDiff !== "function" || typeof openDiff !== "function") return;
                const target = await pickFileForDiff(entry);
                if (target) openDiff(entry.path, target);
            });
        } else {
            _appendMenuLink("Download ZIP", "/_tfb/archive" + entry.href + "?format=zip");
            _appendMenuLink("Download TAR.GZ", "/_tfb/archive" + entry.href + "?format=tar&compress=1");
        }
    }

    if (!state.info.read_only) {
        if (accessible) _appendMenuSep();
        _appendMenuButton("Rename", () => renameEntry(entry));
        _appendMenuButton("Move...", () => moveOrCopyEntries([entry.path], "move"));
        _appendMenuButton("Copy...", () => moveOrCopyEntries([entry.path], "copy"));
        _appendMenuSep();
        _appendMenuButton("Delete", () => deleteEntries([entry.path], entry), "danger");
    }

    if (!el.rowMenu.children.length) {
        closeRowMenu();
        return;
    }

    if (activeRowMenuAnchor) activeRowMenuAnchor.setAttribute("aria-expanded", "true");
    if (activeRowMenuTr) activeRowMenuTr.classList.add("menu-open");
    el.rowMenu.hidden = false;
    positionMenuAt(el.rowMenu, anchorOrPoint);
}

function openBulkContextMenu(point, itemEl = null) {
    hideNameTooltip();
    closeAllDropdowns(el.rowMenu);
    if (activeRowMenuAnchor) activeRowMenuAnchor.setAttribute("aria-expanded", "false");
    if (activeRowMenuTr) activeRowMenuTr.classList.remove("menu-open");
    activeRowMenuAnchor = null;
    activeRowMenuTr = itemEl;
    el.rowMenu.innerHTML = "";

    const header = document.createElement("div");
    header.className = "menu-header";
    header.textContent = `${state.selected.size} selected`;
    el.rowMenu.appendChild(header);
    _appendMenuButton("Download ZIP", () => downloadBulkZip());

    const regFiles = _getSelectedRegularFiles();
    if (state.selected.size === 2 && regFiles.length === 2 && typeof openDiff === "function") {
        _appendMenuButton("Compare files (Diff)", () => openDiff(regFiles[0].path, regFiles[1].path));
    }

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
        if (typeof syncSelectionDom === "function") syncSelectionDom();
        else {
            renderTable();
            updateBulkBar();
        }
    });

    if (activeRowMenuTr) activeRowMenuTr.classList.add("menu-open");
    el.rowMenu.hidden = false;
    positionMenuAt(el.rowMenu, point);
}

function openCanvasContextMenu(point) {
    hideNameTooltip();
    closeAllDropdowns(el.rowMenu);
    if (activeRowMenuAnchor) activeRowMenuAnchor.setAttribute("aria-expanded", "false");
    if (activeRowMenuTr) activeRowMenuTr.classList.remove("menu-open");
    activeRowMenuAnchor = null;
    activeRowMenuTr = null;
    el.rowMenu.innerHTML = "";

    if (!state.info.read_only) {
        _appendMenuButton("New folder", () => createFolder());
        _appendMenuButton("Upload files", () => el.fileInput.click());
        _appendMenuButton("Upload folder", () => el.folderInput.click());
        _appendMenuSep();
    }

    _appendMenuButton("Refresh", () => loadDirectory(state.currentPath, { preserveScroll: true }));
    _appendMenuButton("Select all", () => {
        const visible = getVisibleEntries();
        for (const e of visible) selectEntry(e);
        if (typeof syncSelectionDom === "function") syncSelectionDom(visible);
        else {
            renderTable();
            updateBulkBar();
        }
    });
    _appendMenuButton(
        state.viewMode === "card" ? "Switch to List view" : "Switch to Card view",
        () => {
            if (typeof setViewMode === "function") {
                setViewMode(state.viewMode === "card" ? "list" : "card");
            }
        }
    );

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
    if (exceptPanel !== el.sortPanel && el.sortPanel && !el.sortPanel.hidden) {
        setDropdownOpen(el.sortTrigger, el.sortPanel, false);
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

    if (el.sortTrigger && el.sortPanel) {
        el.sortTrigger.addEventListener("click", (ev) => {
            ev.stopPropagation();
            const willOpen = el.sortPanel.hidden;
            closeAllDropdowns(willOpen ? el.sortPanel : null);
            setDropdownOpen(el.sortTrigger, el.sortPanel, willOpen);
        });
        el.sortPanel.addEventListener("click", (ev) => {
            const option = ev.target.closest("[role='option']");
            if (!option) return;
            const key = option.dataset.value;
            if (key === "name" || key === "size" || key === "mtime") {
                if (state.sortKey !== key) {
                    state.sortKey = key;
                    state.sortAsc = true;
                    state.lastCheckedIndex = -1;
                    try { localStorage.setItem(STORAGE_SORT, JSON.stringify({ key: state.sortKey, asc: state.sortAsc })); } catch (_) {}
                    renderTable();
                }
            }
            closeAllDropdowns();
            el.sortTrigger.focus();
        });
        bindDropdownKeyboard(el.sortTrigger, el.sortPanel);
    }

    if (el.sortDirBtn) {
        el.sortDirBtn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            state.sortAsc = !state.sortAsc;
            state.lastCheckedIndex = -1;
            try { localStorage.setItem(STORAGE_SORT, JSON.stringify({ key: state.sortKey, asc: state.sortAsc })); } catch (_) {}
            renderTable();
        });
    }
}
