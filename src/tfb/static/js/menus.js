// ---- Toggleable Row Action Menu, Smart Right-Click Context Menu & Dropdowns ----

let activeRowMenuAnchor = null;
let activeRowMenuTr = null;
let activeRowMenuTarget = null;
let activeRowSubmenuTrigger = null;
let rowSubmenuInlineEl = null;
let rowSubmenuCloseTimer = 0;
let rowSubmenuOpenedByHoverAt = 0;

function _clearRowSubmenuTimer() {
    if (rowSubmenuCloseTimer) {
        clearTimeout(rowSubmenuCloseTimer);
        rowSubmenuCloseTimer = 0;
    }
}

function _scheduleCloseRowSubmenu(delay = 200) {
    _clearRowSubmenuTimer();
    rowSubmenuCloseTimer = setTimeout(() => {
        rowSubmenuCloseTimer = 0;
        closeRowSubmenu();
    }, delay);
}

function closeRowSubmenu({ restoreFocus = false } = {}) {
    _clearRowSubmenuTimer();
    rowSubmenuOpenedByHoverAt = 0;
    const flyoutOpen = Boolean(el.rowSubmenu && !el.rowSubmenu.hidden);
    const inlineOpen = Boolean(rowSubmenuInlineEl && !rowSubmenuInlineEl.hidden);
    const wasOpen = flyoutOpen || inlineOpen;
    const prevTrigger = activeRowSubmenuTrigger;
    if (el.rowSubmenu) {
        el.rowSubmenu.hidden = true;
        el.rowSubmenu.innerHTML = "";
        el.rowSubmenu.style.left = "";
        el.rowSubmenu.style.top = "";
    }
    if (rowSubmenuInlineEl) {
        rowSubmenuInlineEl.hidden = true;
        rowSubmenuInlineEl = null;
    }
    if (activeRowSubmenuTrigger) {
        activeRowSubmenuTrigger.classList.remove("is-submenu-open", "is-inline-expanded");
        activeRowSubmenuTrigger.setAttribute("aria-expanded", "false");
        activeRowSubmenuTrigger = null;
    }
    if (wasOpen && inlineOpen && activeRowMenuTarget && el.rowMenu && !el.rowMenu.hidden) {
        positionMenuAt(el.rowMenu, activeRowMenuTarget);
    }
    if (restoreFocus && prevTrigger && prevTrigger.isConnected) {
        prevTrigger.focus();
    }
    return wasOpen;
}

function _positionRowSubmenu(trigger) {
    if (!el.rowSubmenu || !el.rowMenu || !trigger) return;
    const menuRect = el.rowMenu.getBoundingClientRect();
    const trigRect = trigger.getBoundingClientRect();
    const subW = Math.max(156, el.rowSubmenu.offsetWidth);
    const subH = Math.min(el.rowSubmenu.offsetHeight, window.innerHeight - 16);
    let left = menuRect.right + 2;
    if (left + subW > window.innerWidth - 8) {
        left = menuRect.left - subW - 2;
    }
    left = Math.max(8, Math.min(left, window.innerWidth - subW - 8));
    let top = trigRect.top - 4;
    if (top + subH > window.innerHeight - 8) {
        top = window.innerHeight - subH - 8;
    }
    top = Math.max(8, top);
    el.rowSubmenu.style.left = left + "px";
    el.rowSubmenu.style.top = top + "px";
}

function _openRowChecksumFlyout(trigger, pinned, { focusFirst = false } = {}) {
    if (!el.rowSubmenu || !trigger || !pinned) return;
    _clearRowSubmenuTimer();
    if (rowSubmenuInlineEl) {
        rowSubmenuInlineEl.hidden = true;
        rowSubmenuInlineEl = null;
    }
    if (activeRowSubmenuTrigger && activeRowSubmenuTrigger !== trigger) {
        activeRowSubmenuTrigger.classList.remove("is-submenu-open", "is-inline-expanded");
        activeRowSubmenuTrigger.setAttribute("aria-expanded", "false");
    }
    el.rowSubmenu.innerHTML = "";
    for (const [algoKey, algoLbl] of CHECKSUM_ALGOS) {
        const opt = document.createElement("button");
        opt.type = "button";
        opt.className = "menu-item";
        opt.setAttribute("role", "menuitem");
        opt.dataset.algo = algoKey;
        opt.textContent = algoLbl;
        opt.addEventListener("click", (ev) => {
            ev.stopPropagation();
            closeRowMenu();
            showChecksum(pinned, { fromPreview: false, algo: algoKey, autoCopy: true });
        });
        el.rowSubmenu.appendChild(opt);
    }
    activeRowSubmenuTrigger = trigger;
    trigger.classList.add("is-submenu-open");
    trigger.classList.remove("is-inline-expanded");
    trigger.setAttribute("aria-expanded", "true");
    el.rowSubmenu.hidden = false;
    _positionRowSubmenu(trigger);
    if (focusFirst) {
        const first = el.rowSubmenu.querySelector(".menu-item");
        if (first) first.focus();
    }
}

function _bindSubmenuListKeyboard(container) {
    container.addEventListener("keydown", (ev) => {
        const list = Array.from(container.querySelectorAll(".menu-item:not([hidden])"));
        if (!list.length) return;
        const idx = list.indexOf(document.activeElement);
        if (ev.key === "ArrowDown") {
            ev.preventDefault();
            ev.stopPropagation();
            list[(idx + 1 + list.length) % list.length].focus();
        } else if (ev.key === "ArrowUp") {
            ev.preventDefault();
            ev.stopPropagation();
            list[(idx - 1 + list.length) % list.length].focus();
        } else if (ev.key === "ArrowLeft" || ev.key === "Escape") {
            ev.preventDefault();
            ev.stopPropagation();
            closeRowSubmenu({ restoreFocus: true });
        }
    });
}

if (el.rowSubmenu) {
    el.rowSubmenu.addEventListener("pointerenter", () => _clearRowSubmenuTimer());
    el.rowSubmenu.addEventListener("pointerleave", (ev) => {
        if (ev.pointerType !== "touch" && window.innerWidth > 480) {
            _scheduleCloseRowSubmenu(200);
        }
    });
    _bindSubmenuListKeyboard(el.rowSubmenu);
}

function positionMenuAt(menu, target) {
    const menuW = Math.max(156, menu.offsetWidth);
    const menuH = Math.min(menu.offsetHeight, window.innerHeight - 16);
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
    top = Math.max(8, Math.min(top, window.innerHeight - menuH - 8));
    menu.style.left = left + "px";
    menu.style.top = top + "px";
}

function closeRowMenu() {
    closeRowSubmenu();
    if (activeRowMenuAnchor) {
        activeRowMenuAnchor.setAttribute("aria-expanded", "false");
        activeRowMenuAnchor = null;
    }
    if (activeRowMenuTr) {
        activeRowMenuTr.classList.remove("menu-open");
        activeRowMenuTr = null;
    }
    activeRowMenuTarget = null;
    el.rowMenu.hidden = true;
    el.rowMenu.innerHTML = "";
}

function _appendMenuButton(label, onClick, className = "") {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "menu-item" + (className ? " " + className : "");
    btn.setAttribute("role", "menuitem");
    btn.textContent = label;
    btn.addEventListener("pointerenter", (ev) => {
        if (ev.pointerType !== "touch" && window.innerWidth > 480 && activeRowSubmenuTrigger) {
            _scheduleCloseRowSubmenu(160);
        }
    });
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
    a.addEventListener("pointerenter", (ev) => {
        if (ev.pointerType !== "touch" && window.innerWidth > 480 && activeRowSubmenuTrigger) {
            _scheduleCloseRowSubmenu(160);
        }
    });
    a.addEventListener("click", closeRowMenu);
    el.rowMenu.appendChild(a);
}

function _appendChecksumSubmenu(pinned) {
    const trig = document.createElement("button");
    trig.type = "button";
    trig.id = "row-checksum-trigger";
    trig.className = "menu-item menu-submenu-trigger";
    trig.setAttribute("role", "menuitem");
    trig.setAttribute("aria-haspopup", "menu");
    trig.setAttribute("aria-expanded", "false");
    const lbl = document.createElement("span");
    lbl.textContent = "Checksum";
    trig.appendChild(lbl);
    trig.insertAdjacentHTML(
        "beforeend",
        '<svg class="menu-submenu-chevron" viewBox="0 0 12 12" aria-hidden="true"><path d="M4.25 2.5L7.75 6L4.25 9.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>'
    );

    const inlineBox = document.createElement("div");
    inlineBox.id = "row-checksum-inline";
    inlineBox.className = "menu-inline-submenu";
    inlineBox.setAttribute("role", "menu");
    inlineBox.setAttribute("aria-label", "Checksum algorithms");
    inlineBox.hidden = true;
    for (const [algoKey, algoLbl] of CHECKSUM_ALGOS) {
        const opt = document.createElement("button");
        opt.type = "button";
        opt.className = "menu-item";
        opt.setAttribute("role", "menuitem");
        opt.dataset.algo = algoKey;
        opt.textContent = algoLbl;
        opt.addEventListener("click", (ev) => {
            ev.stopPropagation();
            closeRowMenu();
            showChecksum(pinned, { fromPreview: false, algo: algoKey, autoCopy: true });
        });
        inlineBox.appendChild(opt);
    }
    _bindSubmenuListKeyboard(inlineBox);

    const toggleInline = ({ focusFirst = false } = {}) => {
        const willOpen = inlineBox.hidden;
        closeRowSubmenu();
        if (willOpen) {
            inlineBox.hidden = false;
            rowSubmenuInlineEl = inlineBox;
            activeRowSubmenuTrigger = trig;
            trig.classList.add("is-submenu-open", "is-inline-expanded");
            trig.setAttribute("aria-expanded", "true");
            if (activeRowMenuTarget) positionMenuAt(el.rowMenu, activeRowMenuTarget);
            if (focusFirst) {
                const first = inlineBox.querySelector(".menu-item");
                if (first) first.focus();
            }
        }
    };

    trig.addEventListener("pointerenter", (ev) => {
        if (ev.pointerType !== "touch" && window.innerWidth > 480) {
            const wasOpen = activeRowSubmenuTrigger === trig && el.rowSubmenu && !el.rowSubmenu.hidden;
            _openRowChecksumFlyout(trig, pinned, { focusFirst: false });
            if (!wasOpen) rowSubmenuOpenedByHoverAt = Date.now();
        }
    });
    trig.addEventListener("pointerleave", (ev) => {
        if (ev.pointerType !== "touch" && window.innerWidth > 480) {
            _scheduleCloseRowSubmenu(200);
        }
    });
    trig.addEventListener("click", (ev) => {
        ev.stopPropagation();
        if (window.innerWidth <= 480) {
            toggleInline({ focusFirst: false });
        } else if (activeRowSubmenuTrigger === trig && el.rowSubmenu && !el.rowSubmenu.hidden) {
            if (rowSubmenuOpenedByHoverAt && Date.now() - rowSubmenuOpenedByHoverAt < 500) {
                rowSubmenuOpenedByHoverAt = 0;
            } else {
                closeRowSubmenu();
            }
        } else {
            rowSubmenuOpenedByHoverAt = 0;
            _openRowChecksumFlyout(trig, pinned, { focusFirst: false });
        }
    });
    trig.addEventListener("keydown", (ev) => {
        if (ev.key === "ArrowRight" || ev.key === "Enter" || ev.key === " ") {
            ev.preventDefault();
            ev.stopPropagation();
            if (window.innerWidth <= 480) {
                if (inlineBox.hidden) toggleInline({ focusFirst: true });
                else {
                    const first = inlineBox.querySelector(".menu-item");
                    if (first) first.focus();
                }
            } else {
                _openRowChecksumFlyout(trig, pinned, { focusFirst: true });
            }
        } else if (ev.key === "ArrowLeft" || ev.key === "Escape") {
            if (activeRowSubmenuTrigger === trig) {
                ev.preventDefault();
                ev.stopPropagation();
                closeRowSubmenu({ restoreFocus: true });
            }
        }
    });

    el.rowMenu.appendChild(trig);
    el.rowMenu.appendChild(inlineBox);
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
    closeRowSubmenu();
    if (activeRowMenuAnchor) activeRowMenuAnchor.setAttribute("aria-expanded", "false");
    if (activeRowMenuTr) activeRowMenuTr.classList.remove("menu-open");
    activeRowMenuAnchor = anchorOrPoint instanceof Element ? anchorOrPoint : null;
    activeRowMenuTr = itemEl || (anchorOrPoint instanceof Element ? anchorOrPoint.closest("tr, .folder-card, .file-card") : null);
    activeRowMenuTarget = anchorOrPoint;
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
            if (pinned.kind !== "other" && pinned.size !== null && pinned.size !== undefined) {
                _appendChecksumSubmenu(pinned);
            }
            _appendMenuLink("Download", "/_tfb/download" + pinned.href);
            _appendMenuButton("Copy curl command", () => copyCurlCommand(pinned));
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
    closeRowSubmenu();
    if (activeRowMenuAnchor) activeRowMenuAnchor.setAttribute("aria-expanded", "false");
    if (activeRowMenuTr) activeRowMenuTr.classList.remove("menu-open");
    activeRowMenuAnchor = null;
    activeRowMenuTr = itemEl;
    activeRowMenuTarget = point;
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
    closeRowSubmenu();
    if (activeRowMenuAnchor) activeRowMenuAnchor.setAttribute("aria-expanded", "false");
    if (activeRowMenuTr) activeRowMenuTr.classList.remove("menu-open");
    activeRowMenuAnchor = null;
    activeRowMenuTr = null;
    activeRowMenuTarget = point;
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

// ---- Unified Dropdown Controller & Auto-Direction Positioning ----

function _resetDropdownPanelPosition(panel) {
    if (!panel) return;
    panel.classList.remove("is-dropup", "is-align-right", "is-align-left");
    panel.style.maxHeight = "";
    panel.style.overflowY = "";
}

function positionDropdownPanel(trigger, panel) {
    if (!trigger || !panel) return;
    _resetDropdownPanelPosition(panel);

    let top = 8;
    let left = 8;
    let right = window.innerWidth - 8;
    let bottom = window.innerHeight - 8;
    const clipValues = new Set(["hidden", "clip", "auto", "scroll"]);
    let cur = panel.parentElement;
    while (cur && cur !== document.body && cur !== document.documentElement) {
        const cs = getComputedStyle(cur);
        if (clipValues.has(cs.overflowX) || clipValues.has(cs.overflowY)) {
            const cr = cur.getBoundingClientRect();
            left = Math.max(left, cr.left + 8);
            right = Math.min(right, cr.right - 8);
            top = Math.max(top, cr.top + 8);
            bottom = Math.min(bottom, cr.bottom - 8);
        }
        if (cur.tagName === "DIALOG") break;
        cur = cur.parentElement;
    }

    const parent = panel.parentElement;
    const anchorRect = (parent && parent.classList.contains("tfb-dropdown")
        ? parent
        : trigger
    ).getBoundingClientRect();

    const naturalHeight = Math.max(panel.scrollHeight, panel.offsetHeight);
    const spaceBelow = bottom - anchorRect.bottom - 5;
    const spaceAbove = anchorRect.top - top - 5;
    const flipUp = spaceBelow < naturalHeight && spaceAbove > spaceBelow;
    if (flipUp) panel.classList.add("is-dropup");
    const chosenSpace = flipUp ? spaceAbove : spaceBelow;
    if (naturalHeight > chosenSpace) {
        panel.style.maxHeight = Math.max(100, Math.floor(chosenSpace)) + "px";
        panel.style.overflowY = "auto";
    }

    const panelRect = panel.getBoundingClientRect();
    if (panelRect.right > right) {
        const rightOverflow = panelRect.right - right;
        const altLeftOverflow = left - (anchorRect.right - panelRect.width);
        if (altLeftOverflow <= rightOverflow) panel.classList.add("is-align-right");
        else panel.classList.add("is-align-left");
    } else if (panelRect.left < left) {
        const leftOverflow = left - panelRect.left;
        const altRightOverflow = (anchorRect.left + panelRect.width) - right;
        if (altRightOverflow <= leftOverflow) panel.classList.add("is-align-left");
        else panel.classList.add("is-align-right");
    }
}

function setDropdownOpen(trigger, panel, isOpen) {
    if (!trigger || !panel) return;
    if (!isOpen) {
        _resetDropdownPanelPosition(panel);
        panel.hidden = true;
        trigger.setAttribute("aria-expanded", "false");
        return;
    }
    panel.hidden = false;
    trigger.setAttribute("aria-expanded", "true");
    positionDropdownPanel(trigger, panel);
}

function closeAllDropdowns(exceptPanel = null) {
    let closed = false;
    if (exceptPanel !== el.rowMenu && el.rowMenu && !el.rowMenu.hidden) {
        closeRowMenu();
        closed = true;
    } else if (exceptPanel !== el.rowSubmenu && closeRowSubmenu()) {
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
    if (exceptPanel !== el.previewShaMenu && el.previewShaMenu && !el.previewShaMenu.hidden) {
        setDropdownOpen(el.previewShaMoreBtn, el.previewShaMenu, false);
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

    if (el.previewShaMoreBtn && el.previewShaMenu) {
        el.previewShaMoreBtn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            const willOpen = el.previewShaMenu.hidden;
            closeAllDropdowns(willOpen ? el.previewShaMenu : null);
            setDropdownOpen(el.previewShaMoreBtn, el.previewShaMenu, willOpen);
        });
        el.previewShaMenu.addEventListener("click", (ev) => {
            const option = ev.target.closest("[role='option']");
            if (!option) return;
            const nextAlgo = option.dataset.value;
            closeAllDropdowns();
            if (state.previewEntry) {
                showChecksum(state.previewEntry, {
                    fromPreview: true,
                    triggerBtn: el.previewShaBtn,
                    algo: nextAlgo,
                    autoCopy: true,
                });
            } else {
                syncPreviewShaAlgoUi(nextAlgo);
            }
            el.previewShaMoreBtn.focus();
        });
        bindDropdownKeyboard(el.previewShaMoreBtn, el.previewShaMenu);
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
_setDropdownOpen = setDropdownOpen;
