// ---- WebSocket Live Sync, Drag & Drop Coordinator, Theme & Boot ----

let activeWs = null;
let reconnectTimer = null;

function setSyncLive(isLive) {
    el.syncStatus.classList.toggle("live", isLive);
    el.syncStatus.classList.toggle("offline", !isLive);
    el.syncStatus.title = isLive ? "Live sync connected" : "Live sync offline";
    const label = el.syncStatus.querySelector(".sync-label");
    if (label) label.textContent = isLive ? "Live" : "Offline";
}

function sendWatch(path) {
    if (activeWs && activeWs.readyState === WebSocket.OPEN) {
        try {
            activeWs.send(JSON.stringify({ type: "watch", path: path || "/" }));
        } catch (_) {}
    }
}

function connectWebSocket() {
    if (!("WebSocket" in window)) return;
    const scheme = window.location.protocol === "https:" ? "wss" : "ws";
    const sock = new WebSocket(scheme + "://" + window.location.host + "/_tfb/ws");
    activeWs = sock;
    sock.addEventListener("open", () => {
        setSyncLive(true);
        if (reconnectTimer) {
            clearTimeout(reconnectTimer);
            reconnectTimer = null;
        }
        sendWatch(state.currentPath);
    });
    sock.addEventListener("message", (ev) => {
        let msg = {};
        try { msg = JSON.parse(ev.data || "{}"); } catch (_) { return; }
        if (msg.type === "changed") {
            if (typeof notifyDiffFsChange === "function") {
                notifyDiffFsChange(msg.path || "/");
            }
            if (msg.client_id && msg.client_id === CLIENT_ID) return;
            const cur = state.currentPath || "/";
            if (msg.action === "external_removed") {
                if (msg.path && (cur === msg.path || cur.startsWith(msg.path + "/"))) {
                    recoverDeletedDirectory(cur);
                }
                return;
            }
            if (msg.action === "external") {
                if (!msg.path || msg.path === cur) {
                    loadDirectory(cur, { preserveScroll: true, fromSync: true });
                }
                return;
            }
            const matches = !msg.path
                || msg.path === "/"
                || msg.path === cur
                || cur.startsWith(msg.path + "/");
            if (matches) {
                loadDirectory(cur, { preserveScroll: true, fromSync: true });
            }
        }
    });
    const schedule = () => {
        if (activeWs === sock) activeWs = null;
        setSyncLive(false);
        if (!reconnectTimer) {
            reconnectTimer = setTimeout(() => {
                reconnectTimer = null;
                connectWebSocket();
            }, 1500);
        }
    };
    sock.addEventListener("close", schedule);
    sock.addEventListener("error", schedule);
}

// ---- Global Event Wiring ----

document.addEventListener("pointerdown", (ev) => {
    state.lastPointerType = ev.pointerType || "mouse";
}, true);

el.backBtn.addEventListener("click", () => {
    if (state.parentPath !== null) loadDirectory(state.parentPath, { pushHistory: true });
});
if (el.copyPathBtn) {
    el.copyPathBtn.addEventListener("click", async () => {
        const p = state.currentPath || "/";
        const ok = await copyText(p, "Copied path: " + p);
        if (ok) flashButtonCopied(el.copyPathBtn, { iconHtml: CHECK_ICON_SVG, duration: 1800 });
    });
}
if (el.viewListBtn) el.viewListBtn.addEventListener("click", () => setViewMode("list"));
if (el.viewCardBtn) el.viewCardBtn.addEventListener("click", () => setViewMode("card"));

if (el.pathRegion) {
    el.pathRegion.addEventListener("click", (ev) => {
        if (ev.target === el.pathRegion || ev.target === el.breadcrumbs) {
            enterPathEditMode();
        }
    });
    if (typeof ResizeObserver === "function") {
        new ResizeObserver(() => {
            if (!state.pathEditing && state.breadcrumbs.length) {
                fitBreadcrumbs();
            }
        }).observe(el.pathRegion);
    }
}
if (el.tableWrap && typeof ResizeObserver === "function") {
    new ResizeObserver(() => {
        scheduleScrollIndicatorUpdate();
    }).observe(el.tableWrap);
}
if (el.pathEditForm && el.pathEditInput) {
    el.pathEditForm.addEventListener("submit", (ev) => {
        ev.preventDefault();
        const target = normalizeInputPath(el.pathEditInput.value);
        exitPathEditMode();
        loadDirectory(target, { pushHistory: true });
    });
    el.pathEditInput.addEventListener("keydown", (ev) => {
        if (ev.key === "Escape") {
            ev.preventDefault();
            ev.stopPropagation();
            exitPathEditMode();
        }
    });
    el.pathEditInput.addEventListener("blur", () => exitPathEditMode());
}
el.refreshBtn.addEventListener("click", () => loadDirectory(state.currentPath, { preserveScroll: true }));
el.helpBtn.addEventListener("click", () => openDialog(el.helpDialog));
el.helpCloseBtn.addEventListener("click", () => el.helpDialog.close());

el.chooseFiles.addEventListener("click", () => {
    closeAllDropdowns();
    el.fileInput.click();
});
el.chooseFolder.addEventListener("click", () => {
    closeAllDropdowns();
    el.folderInput.click();
});
el.fileInput.addEventListener("change", () => {
    uploadQueue(Array.from(el.fileInput.files || []));
    el.fileInput.value = "";
});
el.folderInput.addEventListener("change", () => {
    uploadQueue(Array.from(el.folderInput.files || []));
    el.folderInput.value = "";
});
el.newFolderBtn.addEventListener("click", createFolder);

el.cancelUploadBtn.addEventListener("click", () => {
    state.uploadCanceled = true;
    state.pendingUploadBatches.length = 0;
    if (state.uploadAbortController) {
        try { state.uploadAbortController.abort(); } catch (_) {}
    }
    for (const xhr of state.activeUploads) {
        try { xhr.abort(); } catch (_) {}
    }
});
if (el.uploadCollapseBtn) {
    el.uploadCollapseBtn.addEventListener("click", () => {
        setUploadCollapsed(!state.uploadCollapsed);
    });
}
if (el.uploadHeader) {
    el.uploadHeader.addEventListener("click", (ev) => {
        if (ev.target.closest("button")) return;
        setUploadCollapsed(!state.uploadCollapsed);
    });
}
el.closeUploadStatus.addEventListener("click", () => {
    if (state.uploadInProgress) {
        if (!state.uploadCollapsed) {
            setUploadCollapsed(true);
        } else {
            toast("Upload in progress \u2014 click Cancel to stop");
        }
        return;
    }
    el.uploadStatus.hidden = true;
    el.uploadStatus.dataset.state = "idle";
    el.uploadResults.innerHTML = "";
    el.uploadProgress.value = 0;
    el.uploadSpeed.textContent = "";
    setUploadCollapsed(false);
});

el.filterInput.addEventListener("input", () => {
    state.filterText = el.filterInput.value;
    state.lastCheckedIndex = -1;
    if (state.recursiveSearch) {
        clearTimeout(searchTimer);
        searchTimer = setTimeout(runRecursiveSearch, 220);
    } else {
        state.searchEntries = null;
        renderTable();
    }
});
el.recursiveToggle.addEventListener("change", () => {
    state.recursiveSearch = el.recursiveToggle.checked;
    state.lastCheckedIndex = -1;
    clearTimeout(searchTimer);
    if (state.recursiveSearch && state.filterText.trim()) {
        runRecursiveSearch();
    } else {
        state.searchEntries = null;
        state.searchTruncated = false;
        renderTable();
    }
});
el.hiddenToggle.addEventListener("change", () => {
    state.showHidden = el.hiddenToggle.checked;
    state.lastCheckedIndex = -1;
    try { localStorage.setItem(STORAGE_HIDDEN, state.showHidden ? "1" : "0"); } catch (_) {}
    renderTable();
});

for (const th of el.fileTable.querySelectorAll("th.sortable")) {
    const btn = th.querySelector(".sort-btn");
    if (!btn) continue;
    btn.addEventListener("click", () => {
        const key = th.dataset.sort;
        if (state.sortKey === key) state.sortAsc = !state.sortAsc;
        else { state.sortKey = key; state.sortAsc = true; }
        state.lastCheckedIndex = -1;
        try { localStorage.setItem(STORAGE_SORT, JSON.stringify({ key: state.sortKey, asc: state.sortAsc })); } catch (_) {}
        renderTable();
    });
}

function _applySelectAllChecked(checked) {
    const visible = getVisibleEntries();
    if (checked) {
        for (const e of visible) selectEntry(e);
    } else {
        for (const e of visible) deselectPath(e.path);
    }
    syncSelectionDom(visible);
}

el.selectAll.addEventListener("change", () => _applySelectAllChecked(el.selectAll.checked));
if (el.cardSelectAll) {
    el.cardSelectAll.addEventListener("change", () => _applySelectAllChecked(el.cardSelectAll.checked));
}

el.bulkZipBtn.addEventListener("click", () => {
    if (state.bulkSingleFile) {
        downloadSingleFile(state.bulkSingleFile);
    } else {
        downloadBulkZip();
    }
});
if (el.bulkDiffBtn) {
    el.bulkDiffBtn.addEventListener("click", () => {
        const files = Array.from(state.selected)
            .map((p) => resolveEntry(p))
            .filter((e) => isRegularAccessibleFile(e));
        if (files.length === 2 && typeof openDiff === "function") {
            openDiff(files[0].path, files[1].path);
        }
    });
}
el.bulkMoveBtn.addEventListener("click", () => moveOrCopyEntries(Array.from(state.selected), "move"));
el.bulkCopyBtn.addEventListener("click", () => moveOrCopyEntries(Array.from(state.selected), "copy"));
el.bulkDeleteBtn.addEventListener("click", () => deleteEntries(Array.from(state.selected)));
el.bulkClearBtn.addEventListener("click", () => {
    clearSelection();
    syncSelectionDom();
});

// Blank-canvas right-click opens canvas menu; blank-click clear lives at document level.
if (el.tableWrap) {
    el.tableWrap.addEventListener("contextmenu", (ev) => {
        if (ev.shiftKey) return;
        if (ev.target.closest("tr[data-path], .folder-card, .file-card, .card-header-bar, thead, button, a, input, .tfb-dropdown")) return;
        ev.preventDefault();
        ev.stopPropagation();
        openCanvasContextMenu({ x: ev.clientX, y: ev.clientY });
    });
}
let _menuClosedOnOutside = false;
document.addEventListener("click", (ev) => {
    const dismissedMenu = _menuClosedOnOutside;
    _menuClosedOnOutside = false;
    if (dismissedMenu || hasOpenModal()) return;
    if (!ev.target || !ev.target.closest) return;
    if (typeof didJustFinishMarquee === "function" && didJustFinishMarquee()) return;
    if (ev.target.closest("tr[data-path], .folder-card, .file-card, #bulk-bar, #row-menu, #crumb-menu, .tfb-dropdown, #floating-dock, dialog, button, a, input, label, .column-resizer, .address-bar, .view-toggle, .sort-control-group")) return;
    if (state.selected.size) {
        clearSelection();
        syncSelectionDom();
    }
    if (typeof clearFocus === "function") clearFocus();
});

// ---- Unified Internal & External Drag & Drop Coordinator ----

const TFB_DRAG_MIME = "application/x-tfb-entries";
let dragDepth = 0;
let internalDragPaths = [];
let internalDragEls = [];
let activeDropTargetEl = null;
let dropAltHeld = false;

const _dragTypes = (ev) => Array.from((ev.dataTransfer && ev.dataTransfer.types) || []);
const _isInternalDrag = (ev) => internalDragPaths.length > 0 || _dragTypes(ev).includes(TFB_DRAG_MIME);
const _isExternalFileDrag = (ev) => !internalDragPaths.length && _dragTypes(ev).includes("Files");

function _syncDragSourceClasses(copyMode) {
    for (const node of internalDragEls) {
        node.classList.toggle("is-drag-source", !copyMode);
        node.classList.toggle("is-drag-copy-source", copyMode);
    }
}

function _setDropPill(text, mode = "") {
    if (!el.dropPill) return;
    if (!text) {
        el.dropPill.hidden = true;
        el.dropPill.textContent = "";
        el.dropPill.classList.remove("is-copy", "is-invalid");
        return;
    }
    el.dropPill.textContent = text;
    el.dropPill.classList.toggle("is-copy", mode === "copy");
    el.dropPill.classList.toggle("is-invalid", mode === "invalid");
    el.dropPill.hidden = false;
}

function _clearDropTarget() {
    if (activeDropTargetEl) {
        activeDropTargetEl.classList.remove("is-drop-target", "is-drop-copy");
        activeDropTargetEl = null;
    }
}

function clearDragState() {
    dragDepth = 0;
    for (const node of internalDragEls) {
        node.classList.remove("is-drag-source", "is-drag-copy-source");
    }
    internalDragEls = [];
    internalDragPaths = [];
    dropAltHeld = false;
    _clearDropTarget();
    el.dropZone.classList.remove("dragging");
    _setDropPill("");
}

function _internalDropIssue(dest, paths, copyMode) {
    if (!dest) return "Drop onto a folder";
    for (const src of paths) {
        if (dest === src || dest.startsWith(src + "/")) {
            return "Cannot drop folder into itself";
        }
    }
    if (!copyMode && paths.length && paths.every((src) => parentDirOf(src) === dest)) {
        return "Already in this folder";
    }
    return "";
}

function _paintDragFeedback(targetEl, isInternal, copyMode) {
    if (isInternal) _syncDragSourceClasses(copyMode);
    if (targetEl !== activeDropTargetEl) {
        _clearDropTarget();
        activeDropTargetEl = targetEl;
    }
    if (activeDropTargetEl) {
        const dest = activeDropTargetEl.dataset.dropDir || "";
        const label = dest === "/" ? "/" : dest.split("/").pop();
        if (isInternal) {
            const issue = _internalDropIssue(dest, internalDragPaths, copyMode);
            activeDropTargetEl.classList.toggle("is-drop-target", !copyMode && !issue);
            activeDropTargetEl.classList.toggle("is-drop-copy", copyMode && !issue);
            if (issue) _setDropPill(issue, "invalid");
            else {
                const count = internalDragPaths.length;
                const verb = copyMode ? "Copy" : "Move";
                _setDropPill(`${verb} ${count} item${count === 1 ? "" : "s"} to ${label}`, copyMode ? "copy" : "");
            }
        } else {
            activeDropTargetEl.classList.add("is-drop-target");
            activeDropTargetEl.classList.remove("is-drop-copy");
            _setDropPill("Upload to " + label);
        }
        return;
    }
    if (isInternal) {
        const count = internalDragPaths.length;
        _setDropPill(`Drag ${count} item${count === 1 ? "" : "s"} onto a folder (Alt to copy)`);
    } else {
        const curLabel = state.currentPath === "/" ? "/" : state.currentPath.split("/").pop();
        _setDropPill("Upload to " + curLabel);
    }
}

function beginInternalDrag(ev, paths) {
    if (state.info.read_only || !paths || !paths.length) return;
    internalDragPaths = paths.slice();
    dropAltHeld = Boolean(ev.altKey);
    const pathSet = new Set(internalDragPaths);
    internalDragEls = Array.from(
        document.querySelectorAll("#file-tbody tr[data-path], #card-grid-view [data-path]")
    ).filter((n) => pathSet.has(n.dataset.path));
    _syncDragSourceClasses(dropAltHeld);
    if (ev.dataTransfer) {
        try {
            ev.dataTransfer.setData(TFB_DRAG_MIME, JSON.stringify(internalDragPaths));
            ev.dataTransfer.setData("text/plain", internalDragPaths.join("\n"));
            ev.dataTransfer.effectAllowed = "copyMove";
            if (typeof ev.dataTransfer.setDragImage === "function") {
                const ghost = document.createElement("div");
                ghost.className = "drag-ghost";
                ghost.textContent = internalDragPaths.length === 1
                    ? (internalDragPaths[0].split("/").pop() || internalDragPaths[0])
                    : `${internalDragPaths.length} items`;
                document.body.appendChild(ghost);
                ev.dataTransfer.setDragImage(ghost, 14, 14);
                requestAnimationFrame(() => ghost.remove());
            }
        } catch (_) {}
    }
}

document.addEventListener("dragenter", (ev) => {
    if (state.info.read_only) return;
    const isInternal = _isInternalDrag(ev);
    const isExt = !isInternal && _isExternalFileDrag(ev);
    if (!isInternal && !isExt) return;
    ev.preventDefault();
    dragDepth += 1;
    dropAltHeld = Boolean(ev.altKey);
    if (isExt) el.dropZone.classList.add("dragging");
    const targetEl = ev.target && ev.target.closest ? ev.target.closest("[data-drop-dir]") : null;
    _paintDragFeedback(targetEl, isInternal, dropAltHeld);
});

document.addEventListener("dragover", (ev) => {
    if (state.info.read_only) return;
    const isInternal = _isInternalDrag(ev);
    const isExt = !isInternal && _isExternalFileDrag(ev);
    if (!isInternal && !isExt) return;
    ev.preventDefault();
    dropAltHeld = Boolean(ev.altKey);
    const targetEl = ev.target && ev.target.closest ? ev.target.closest("[data-drop-dir]") : null;
    if (ev.dataTransfer) {
        if (isInternal) {
            const dest = targetEl ? targetEl.dataset.dropDir : "";
            const issue = _internalDropIssue(dest, internalDragPaths, dropAltHeld);
            ev.dataTransfer.dropEffect = !dest || issue ? "none" : (dropAltHeld ? "copy" : "move");
        } else {
            ev.dataTransfer.dropEffect = "copy";
        }
    }
    if (isExt) el.dropZone.classList.add("dragging");
    _paintDragFeedback(targetEl, isInternal, dropAltHeld);
});

document.addEventListener("dragleave", (ev) => {
    if (state.info.read_only) return;
    if (!_isInternalDrag(ev) && !_isExternalFileDrag(ev)) return;
    ev.preventDefault();
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0 || !ev.relatedTarget) {
        if (!internalDragPaths.length) clearDragState();
        else _clearDropTarget();
    }
});

document.addEventListener("drop", async (ev) => {
    if (state.info.read_only) return;
    const isInternal = _isInternalDrag(ev);
    const isExt = !isInternal && _isExternalFileDrag(ev);
    if (!isInternal && !isExt) return;
    ev.preventDefault();

    const targetEl = ev.target && ev.target.closest ? ev.target.closest("[data-drop-dir]") : null;
    const dest = targetEl ? targetEl.dataset.dropDir : "";
    const copyMode = Boolean(ev.altKey || dropAltHeld);
    let paths = internalDragPaths.slice();
    if (isInternal && !paths.length && ev.dataTransfer) {
        try { paths = JSON.parse(ev.dataTransfer.getData(TFB_DRAG_MIME) || "[]"); } catch (_) { paths = []; }
    }
    clearDragState();

    if (isInternal) {
        if (!dest || !paths.length) return;
        const issue = _internalDropIssue(dest, paths, copyMode);
        if (issue) {
            toast(issue, "error");
            return;
        }
        try {
            const op = copyMode ? "copy" : "move";
            const res = await apiPost("/_tfb/api/" + op, { sources: paths, destination: dest });
            if (paths.some((p) => state.selected.has(p))) {
                for (const p of paths) deselectPath(p);
                syncSelectionDom();
            }
            const past = copyMode ? "Copied" : "Moved";
            toast(`${past} ${res.count} item${res.count === 1 ? "" : "s"} to ${dest}`, "ok");
            await loadDirectory(state.currentPath, { preserveScroll: true });
        } catch (err) {
            toast(err.message || "Operation failed", "error");
        }
        return;
    }

    const { files, emptyDirs } = await collectDroppedItems(ev);
    uploadQueue(files, emptyDirs, dest || state.currentPath);
});

document.addEventListener("dragend", clearDragState);
window.addEventListener("blur", clearDragState);
document.addEventListener("keydown", (ev) => {
    if (ev.key === "Alt" && internalDragPaths.length) {
        dropAltHeld = true;
        _paintDragFeedback(activeDropTargetEl, true, true);
    }
});
document.addEventListener("keyup", (ev) => {
    if (ev.key === "Alt" && internalDragPaths.length) {
        dropAltHeld = false;
        _paintDragFeedback(activeDropTargetEl, true, false);
    }
});

// Clipboard paste upload (Ctrl+V)
document.addEventListener("paste", (ev) => {
    if (state.info.read_only) return;
    const activeTag = document.activeElement && document.activeElement.tagName;
    if (activeTag === "INPUT" || activeTag === "TEXTAREA") return;
    const items = Array.from((ev.clipboardData && ev.clipboardData.items) || []);
    const files = [];
    for (const item of items) {
        if (item.kind === "file") {
            const file = item.getAsFile();
            if (file) {
                if (!file.name || file.name === "image.png") {
                    const stamp = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
                    const ext = (file.type && file.type.split("/")[1]) || "bin";
                    files.push(new File([file], `paste-${stamp}.${ext}`, { type: file.type }));
                } else {
                    files.push(file);
                }
            }
        }
    }
    if (files.length) {
        ev.preventDefault();
        uploadQueue(files);
    }
});

// Global click, scroll, contextmenu & keyboard shortcuts
function _dismissMenusOnOutsideEvent(ev) {
    if (ev.type === "pointerdown") _menuClosedOnOutside = false;
    if (!ev.target || !ev.target.closest) return;
    if (
        !ev.target.closest(".tfb-dropdown") &&
        !ev.target.closest("#row-menu") &&
        !ev.target.closest('.row-btn[aria-haspopup="menu"]') &&
        !ev.target.closest(".crumb-ellipsis") &&
        !ev.target.closest("#crumb-menu")
    ) {
        if (closeAllDropdowns()) _menuClosedOnOutside = true;
    }
}
document.addEventListener("pointerdown", _dismissMenusOnOutsideEvent, true);
document.addEventListener("click", _dismissMenusOnOutsideEvent, true);
document.addEventListener("contextmenu", () => {
    hideNameTooltip();
    if (!el.rowMenu.hidden) closeRowMenu();
});
document.addEventListener("mousedown", () => hideNameTooltip());
el.tableWrap.addEventListener("scroll", () => {
    hideNameTooltip();
    closeAllDropdowns();
    scheduleScrollIndicatorUpdate();
}, { passive: true });
window.addEventListener("resize", () => {
    hideNameTooltip();
    closeAllDropdowns();
    if (!state.pathEditing && state.breadcrumbs.length) {
        fitBreadcrumbs();
    }
    scheduleScrollIndicatorUpdate();
});
window.addEventListener("popstate", () => {
    loadDirectory(decodePath(window.location.pathname), { pushHistory: false });
});
window.addEventListener("beforeunload", (ev) => {
    if (typeof isPreviewDirty === "function" && isPreviewDirty()) {
        ev.preventDefault();
        ev.returnValue = "";
    }
});

document.addEventListener("keydown", (ev) => {
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "l") {
        if (!hasOpenModal()) {
            ev.preventDefault();
            enterPathEditMode();
        }
        return;
    }
    if (ev.key === "Escape") {
        const closedMenu = closeAllDropdowns();
        if (!closedMenu && !hasOpenModal()) {
            if (state.selected.size) {
                clearSelection();
                syncSelectionDom();
            } else if (typeof clearFocus === "function") {
                clearFocus();
            }
        }
        return;
    }
    const activeEl = document.activeElement;
    const tag = activeEl && activeEl.tagName;
    const inInput = tag === "INPUT" || tag === "TEXTAREA";
    if (inInput || hasOpenModal()) return;

    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "a") {
        ev.preventDefault();
        const visible = getVisibleEntries();
        for (const e of visible) selectEntry(e);
        syncSelectionDom(visible);
        return;
    }
    if (ev.ctrlKey || ev.metaKey || ev.altKey) return;

    if (ev.key === "/") {
        ev.preventDefault();
        el.filterInput.focus();
    } else if (ev.key.toLowerCase() === "v") {
        ev.preventDefault();
        setViewMode(state.viewMode === "card" ? "list" : "card");
    } else if (ev.key === "Enter") {
        const isNameLink = Boolean(activeEl && activeEl.classList && activeEl.classList.contains("name-link"));
        if (tag === "BUTTON" || (tag === "A" && !isNameLink)) return;
        let targetEntry = null;
        if (state.selected.size === 1) {
            targetEntry = resolveEntry(Array.from(state.selected)[0]);
        } else if (state.selected.size === 0 && state.focusedPath) {
            targetEntry = resolveEntry(state.focusedPath);
        }
        if (!targetEntry && isNameLink) {
            const holder = activeEl.closest("[data-path]");
            if (holder) targetEntry = resolveEntry(holder.dataset.path);
        }
        if (targetEntry) {
            ev.preventDefault();
            openEntry(targetEntry);
        }
    } else if (ev.key === "Backspace" && state.parentPath !== null) {
        ev.preventDefault();
        loadDirectory(state.parentPath, { pushHistory: true });
    } else if (ev.key === "r") {
        ev.preventDefault();
        loadDirectory(state.currentPath, { preserveScroll: true });
    } else if (ev.key === "u" && !state.info.read_only) {
        ev.preventDefault();
        el.fileInput.click();
    } else if (ev.key === "n" && !state.info.read_only) {
        ev.preventDefault();
        createFolder();
    } else if (ev.key === "?") {
        ev.preventDefault();
        openDialog(el.helpDialog);
    }
});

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
    let saved = null;
    try { saved = localStorage.getItem(STORAGE_THEME); } catch (_) {}
    const initial = saved === "dark" || saved === "light"
        ? saved
        : (themeMedia && themeMedia.matches ? "dark" : "light");
    applyTheme(initial);
    if (el.themeBtn) {
        el.themeBtn.addEventListener("click", () => {
            const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
            applyTheme(next);
            try { localStorage.setItem(STORAGE_THEME, next); } catch (_) {}
        });
    }
    if (themeMedia && themeMedia.addEventListener) {
        themeMedia.addEventListener("change", (ev) => {
            let cur = null;
            try { cur = localStorage.getItem(STORAGE_THEME); } catch (_) {}
            if (cur !== "dark" && cur !== "light") applyTheme(ev.matches ? "dark" : "light");
        });
    }
}

// ---- Bootstrap (Strictly 2 RTTs) ----
initTheme();
initDropdowns();
initResizableColumns();
initCardMarquee();
_syncViewChrome();
loadDirectory(state.currentPath, { pushHistory: false, includeInfo: true }).then((data) => {
    if (!data || !data.info) {
        loadInfo();
    }
});
connectWebSocket();
