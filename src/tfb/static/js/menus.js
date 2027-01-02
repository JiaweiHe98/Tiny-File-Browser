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
        const item = resolvePinnedEntry(p) || resolveEntry(p);
        if (item && !item.is_dir && !item.broken && !item.escaped) files.push(item);
    }
    return files;
}

function openRowMenu(entry, anchorOrPoint, itemEl = null) {
    if (anchorOrPoint instanceof Element && activeRowMenuAnchor === anchorOrPoint && !el.rowMenu.hidden) {
        closeRowMenu();
        return;
    }
    const pinned = freezePinnedEntry(entry);
    if (!pinned) return;
    hideNameTooltip();
    closeAllDropdowns(el.rowMenu);
    if (activeRowMenuAnchor) activeRowMenuAnchor.setAttribute("aria-expanded", "false");
    if (activeRowMenuTr) activeRowMenuTr.classList.remove("menu-open");
    activeRowMenuAnchor = anchorOrPoint instanceof Element ? anchorOrPoint : null;
    activeRowMenuTr = itemEl || (anchorOrPoint instanceof Element ? anchorOrPoint.closest("tr, .folder-card, .file-card") : null);
    el.rowMenu.innerHTML = "";

    const accessible = !pinned.broken && !pinned.escaped;
    if (!state.info.read_only || accessible) {
        const isSel = state.selected.has(pinned.path);
        _appendMenuButton(isSel ? "Deselect" : "Select", () => {
            const visible = getVisibleEntries();
            if (isSel) deselectPath(pinned.path);
            else selectEntry(pinned);
            state.lastCheckedIndex = visible.findIndex((e) => e.path === pinned.path);
            syncSelectionDom(visible);
        });
        if (accessible || !state.info.read_only) _appendMenuSep();
    }

    if (accessible) {
        if (!pinned.is_dir) {
            _appendMenuButton("Preview", () => openPreview(entry));
            _appendMenuButton("Get Info", () => openGetInfo(pinned));
            _appendMenuLink("Download", "/_tfb/download" + pinned.href);
            _appendMenuButton("Copy curl command", () => copyCurlCommand(pinned));
            _appendMenuButton("Checksum", () => openGetInfo(pinned, { autoChecksum: true }));
            _appendMenuButton("Compare with...", async () => {
                const target = await pickFileForDiff(entry);
                if (target) openDiff(pinned.path, target);
            });
        } else {
            _appendMenuButton("Get Info", () => openGetInfo(pinned));
            _appendMenuLink("Download ZIP", "/_tfb/archive" + pinned.href + "?format=zip");
            _appendMenuLink("Download TAR.GZ", "/_tfb/archive" + pinned.href + "?format=tar&compress=1");
        }
    }

    if (!state.info.read_only) {
        if (accessible) _appendMenuSep();
        _appendMenuButton("Rename", () => renameEntry(pinned));
        _appendMenuButton("Move to...", () => moveOrCopyEntries([pinned.path], "move", [pinned]));
        _appendMenuButton("Copy to...", () => moveOrCopyEntries([pinned.path], "copy", [pinned]));
        _appendMenuSep();
        _appendMenuButton("Delete", () => deleteEntries([pinned.path], pinned), "danger");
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
    if (state.selected.size === 2 && regFiles.length === 2) {
        _appendMenuButton("Compare files (Diff)", () => openDiff(regFiles[0].path, regFiles[1].path));
    }

    if (!state.info.read_only) {
        _appendMenuSep();
        _appendMenuButton("Move to...", () => moveOrCopyEntries(Array.from(state.selected), "move"));
        _appendMenuButton("Copy to...", () => moveOrCopyEntries(Array.from(state.selected), "copy"));
        _appendMenuSep();
        _appendMenuButton("Delete", () => deleteEntries(Array.from(state.selected)), "danger");
    }

    _appendMenuSep();
    _appendMenuButton("Clear selection", () => {
        clearSelection();
        syncSelectionDom();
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
        syncSelectionDom(visible);
    });
    _appendMenuButton(
        state.viewMode === "card" ? "Switch to List view" : "Switch to Card view",
        () => {
            setViewMode(state.viewMode === "card" ? "list" : "card");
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
    if (exceptPanel !== el.prefsDatePanel && el.prefsDatePanel && !el.prefsDatePanel.hidden) {
        setDropdownOpen(el.prefsDateTrigger, el.prefsDatePanel, false);
        closed = true;
    }
    if (exceptPanel !== el.prefsTimePanel && el.prefsTimePanel && !el.prefsTimePanel.hidden) {
        setDropdownOpen(el.prefsTimeTrigger, el.prefsTimePanel, false);
        closed = true;
    }
    if (exceptPanel !== el.previewShaAlgoPanel && el.previewShaAlgoPanel && !el.previewShaAlgoPanel.hidden) {
        setDropdownOpen(el.previewShaAlgoTrigger, el.previewShaAlgoPanel, false);
        closed = true;
    }
    const infoAlgoPanel = document.getElementById("info-checksum-algo-panel");
    const infoAlgoTrigger = document.getElementById("info-checksum-algo-trigger");
    if (exceptPanel !== infoAlgoPanel && infoAlgoPanel && !infoAlgoPanel.hidden) {
        setDropdownOpen(infoAlgoTrigger, infoAlgoPanel, false);
        closed = true;
    }
    return closed;
}

function setConflictPolicy(value) {
    const labels = { rename: "Rename", overwrite: "Overwrite", skip: "Skip" };
    const titles = {
        rename: "Upload conflict policy: Rename keeps existing files and saves uploads with a numbered suffix",
        overwrite: "Upload conflict policy: Overwrite replaces existing files",
        skip: "Upload conflict policy: Skip leaves existing files untouched",
    };
    if (!labels[value]) return;
    state.conflictPolicy = value;
    if (el.conflictDropdown) {
        el.conflictDropdown.dataset.value = value;
        el.conflictDropdown.classList.toggle("is-overwrite", value === "overwrite");
    }
    if (el.conflictTrigger) {
        el.conflictTrigger.title = titles[value] || "Upload conflict policy";
    }
    if (el.conflictLabel) el.conflictLabel.textContent = labels[value];
    if (el.conflictPanel) {
        for (const opt of el.conflictPanel.querySelectorAll("[role='option']")) {
            const selected = opt.dataset.value === value;
            opt.classList.toggle("is-selected", selected);
            opt.setAttribute("aria-selected", selected ? "true" : "false");
        }
    }
    lsSet(STORAGE_CONFLICT, value);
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
        } else if (ev.key === "Escape" && !panel.hidden) {
            ev.preventDefault();
            ev.stopPropagation();
            closeAllDropdowns();
            trigger.focus();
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
            ev.stopPropagation();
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
                    lsSet(STORAGE_SORT, JSON.stringify({ key: state.sortKey, asc: state.sortAsc }));
                    _renderView();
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
            lsSet(STORAGE_SORT, JSON.stringify({ key: state.sortKey, asc: state.sortAsc }));
            _renderView();
        });
    }

    if (el.prefsDateTrigger && el.prefsDatePanel) {
        el.prefsDateTrigger.addEventListener("click", (ev) => {
            ev.stopPropagation();
            const willOpen = el.prefsDatePanel.hidden;
            closeAllDropdowns(willOpen ? el.prefsDatePanel : null);
            setDropdownOpen(el.prefsDateTrigger, el.prefsDatePanel, willOpen);
        });
        el.prefsDatePanel.addEventListener("click", (ev) => {
            const option = ev.target.closest("[role='option']");
            if (!option) return;
            state.prefs = { ...state.prefs, dateFormat: option.dataset.value };
            closeAllDropdowns();
            _onPrefsChanged?.();
            el.prefsDateTrigger.focus();
        });
        bindDropdownKeyboard(el.prefsDateTrigger, el.prefsDatePanel);
    }

    if (el.prefsTimeTrigger && el.prefsTimePanel) {
        el.prefsTimeTrigger.addEventListener("click", (ev) => {
            ev.stopPropagation();
            const willOpen = el.prefsTimePanel.hidden;
            closeAllDropdowns(willOpen ? el.prefsTimePanel : null);
            setDropdownOpen(el.prefsTimeTrigger, el.prefsTimePanel, willOpen);
        });
        el.prefsTimePanel.addEventListener("click", (ev) => {
            const option = ev.target.closest("[role='option']");
            if (!option) return;
            state.prefs = { ...state.prefs, timeFormat: option.dataset.value };
            closeAllDropdowns();
            _onPrefsChanged?.();
            el.prefsTimeTrigger.focus();
        });
        bindDropdownKeyboard(el.prefsTimeTrigger, el.prefsTimePanel);
    }

    if (el.previewShaAlgoTrigger && el.previewShaAlgoPanel) {
        el.previewShaAlgoTrigger.addEventListener("click", (ev) => {
            ev.stopPropagation();
            const willOpen = el.previewShaAlgoPanel.hidden;
            closeAllDropdowns(willOpen ? el.previewShaAlgoPanel : null);
            setDropdownOpen(el.previewShaAlgoTrigger, el.previewShaAlgoPanel, willOpen);
        });
        el.previewShaAlgoPanel.addEventListener("click", (ev) => {
            const option = ev.target.closest("[role='option']");
            if (!option) return;
            const nextAlgo = option.dataset.value;
            closeAllDropdowns();
            if (state.previewEntry) {
                showChecksum(state.previewEntry, { fromPreview: true, algo: nextAlgo, autoCopy: false });
            } else {
                syncPreviewShaAlgoUi(nextAlgo);
            }
            el.previewShaAlgoTrigger.focus();
        });
        bindDropdownKeyboard(el.previewShaAlgoTrigger, el.previewShaAlgoPanel);
    }
}

_closeAllDropdowns = closeAllDropdowns;
_bindDropdownKeyboard = bindDropdownKeyboard;
