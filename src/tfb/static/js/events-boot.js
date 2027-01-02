// ---- Global Event Wiring & Strictly 2-RTT Bootstrap ----

_onWsReconnect = async () => {
    try {
        await loadDirectory(state.currentPath, { preserveScroll: true, fromSync: true });
    } finally {
        state.wsReconciling = false;
        syncStatusBadge();
    }
};
_onWsStatus = () => {
    renderFooter(getVisibleEntries());
};
_onWsChanged = (msg) => {
    notifyDiffFsChange(msg.path || "/");
    if (msg.client_id && msg.client_id === CLIENT_ID) return;
    const cur = state.currentPath || "/";
    const recActive = Boolean(state.recursiveSearch && state.filterText.trim());
    const underCur = Boolean(msg.path && (cur === "/" || msg.path.startsWith(cur + "/")));
    if (msg.action === "external_removed") {
        if (msg.path && (cur === msg.path || cur.startsWith(msg.path + "/"))) {
            recoverDeletedDirectory(cur);
        } else if (recActive && underCur) {
            loadDirectory(cur, { preserveScroll: true, fromSync: true });
        }
        return;
    }
    if (msg.action === "external") {
        if (!msg.path || msg.path === cur || (recActive && underCur)) {
            loadDirectory(cur, { preserveScroll: true, fromSync: true });
        }
        return;
    }
    const matches = !msg.path
        || msg.path === "/"
        || msg.path === cur
        || cur.startsWith(msg.path + "/")
        || (recActive && underCur);
    if (matches) {
        loadDirectory(cur, { preserveScroll: true, fromSync: true });
    }
};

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
        syncResizableColumns();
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
el.refreshBtn.addEventListener("click", () => {
    pulseIconButton(el.refreshBtn, "is-spinning", 460);
    loadDirectory(state.currentPath, { preserveScroll: true });
});
if (el.downloadDirBtn) {
    el.downloadDirBtn.addEventListener("click", () => pulseIconButton(el.downloadDirBtn, "is-pulsing", 320));
}
if (el.syncStatus) {
    el.syncStatus.addEventListener("click", () => {
        if (state.watchFreshness === "uncertain" || !el.syncStatus.classList.contains("live")) {
            loadDirectory(state.currentPath, { preserveScroll: true, fromSync: true });
        }
    });
}
el.helpBtn.addEventListener("click", () => openDialog(el.helpDialog));
el.helpCloseBtn.addEventListener("click", () => el.helpDialog.close());
bindDialogBackdropClick(el.helpDialog, () => el.helpDialog.close());

const PREFS_DATE_LABELS = {
    iso: "YYYY-MM-DD (ISO)",
    dmy: "DD/MM/YYYY",
    mdy: "MM/DD/YYYY",
    locale: "Browser locale",
};
const PREFS_TIME_LABELS = {
    "24h": "24-hour (14:30)",
    "12h": "12-hour (02:30 PM)",
};
const PREFS_SAMPLE_EPOCH = Date.UTC(2026, 11, 31, 14, 30, 45) / 1000;

function syncPrefsModalControls() {
    const prefs = state.prefs || DEFAULT_PREFS;
    if (el.prefsDateDropdown) el.prefsDateDropdown.dataset.value = prefs.dateFormat;
    if (el.prefsDateLabel) el.prefsDateLabel.textContent = PREFS_DATE_LABELS[prefs.dateFormat] || PREFS_DATE_LABELS.iso;
    if (el.prefsDatePanel) {
        for (const opt of el.prefsDatePanel.querySelectorAll("[role='option']")) {
            const active = opt.dataset.value === prefs.dateFormat;
            opt.classList.toggle("is-selected", active);
            opt.setAttribute("aria-selected", active ? "true" : "false");
        }
    }
    if (el.prefsTimeDropdown) el.prefsTimeDropdown.dataset.value = prefs.timeFormat;
    if (el.prefsTimeLabel) el.prefsTimeLabel.textContent = PREFS_TIME_LABELS[prefs.timeFormat] || PREFS_TIME_LABELS["24h"];
    if (el.prefsTimePanel) {
        for (const opt of el.prefsTimePanel.querySelectorAll("[role='option']")) {
            const active = opt.dataset.value === prefs.timeFormat;
            opt.classList.toggle("is-selected", active);
            opt.setAttribute("aria-selected", active ? "true" : "false");
        }
    }
    if (el.prefsSecondsToggle) el.prefsSecondsToggle.checked = Boolean(prefs.showSeconds);
    if (el.prefsDatetimePreview) {
        el.prefsDatetimePreview.textContent = formatTimestamp(PREFS_SAMPLE_EPOCH, { fallback: "" });
    }
    const defAlgo = getDefaultChecksumAlgo();
    if (el.prefsChecksumDropdown) el.prefsChecksumDropdown.dataset.value = defAlgo;
    if (el.prefsChecksumLabel) el.prefsChecksumLabel.textContent = checksumAlgoLabel(defAlgo);
    if (el.prefsChecksumPanel) {
        for (const opt of el.prefsChecksumPanel.querySelectorAll("[role='option']")) {
            const active = opt.dataset.value === defAlgo;
            opt.classList.toggle("is-selected", active);
            opt.setAttribute("aria-selected", active ? "true" : "false");
        }
    }
}

function applyPrefsChange() {
    savePrefs(state.prefs);
    syncPrefsModalControls();
    if (!el.previewDialog || !el.previewDialog.open || !el.previewShaBar || el.previewShaBar.hidden) {
        syncPreviewShaAlgoUi(getDefaultChecksumAlgo());
    }
    _renderView?.();
    _refreshDiffTimestamps?.();
    _refreshGetInfoTimestamps?.();
}
_onPrefsChanged = applyPrefsChange;

if (el.prefsBtn && el.prefsDialog) {
    el.prefsBtn.addEventListener("click", () => {
        syncPrefsModalControls();
        openDialog(el.prefsDialog);
    });
    if (el.prefsCloseBtn) el.prefsCloseBtn.addEventListener("click", () => el.prefsDialog.close());
    if (el.prefsDoneBtn) el.prefsDoneBtn.addEventListener("click", () => el.prefsDialog.close());
    if (el.prefsResetBtn) {
        el.prefsResetBtn.addEventListener("click", () => {
            state.prefs = { ...DEFAULT_PREFS };
            applyPrefsChange();
        });
    }
    if (el.prefsSecondsToggle) {
        el.prefsSecondsToggle.addEventListener("change", () => {
            state.prefs = { ...state.prefs, showSeconds: Boolean(el.prefsSecondsToggle.checked) };
            applyPrefsChange();
        });
    }
    el.prefsDialog.addEventListener("cancel", (ev) => {
        if (getTopOpenDialog() === el.prefsDialog && closeAllDropdowns()) {
            ev.preventDefault();
        }
    });
    bindDialogBackdropClick(el.prefsDialog, () => el.prefsDialog.close());
}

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
    clearTimeout(searchTimer);
    cancelPendingSearch();
    if (state.recursiveSearch) {
        if (!state.filterText.trim()) runRecursiveSearch();
        else searchTimer = setTimeout(() => runRecursiveSearch(), 220);
    } else {
        resetSearchState();
        renderTable();
        updateBulkBar();
    }
});
el.recursiveToggle.addEventListener("change", () => {
    state.recursiveSearch = el.recursiveToggle.checked;
    state.lastCheckedIndex = -1;
    clearTimeout(searchTimer);
    cancelPendingSearch();
    if (state.recursiveSearch && state.filterText.trim()) {
        runRecursiveSearch();
    } else {
        resetSearchState();
        renderTable();
        updateBulkBar();
    }
});
if (el.searchRetryBtn) {
    el.searchRetryBtn.addEventListener("click", () => {
        if (state.recursiveSearch && state.filterText.trim()) {
            runRecursiveSearch({ fromRefresh: true });
        }
    });
}
el.hiddenToggle.addEventListener("change", () => {
    state.showHidden = el.hiddenToggle.checked;
    state.lastCheckedIndex = -1;
    lsSet(STORAGE_HIDDEN, state.showHidden ? "1" : "0");
    if (state.recursiveSearch && state.filterText.trim()) {
        runRecursiveSearch();
    } else {
        renderTable();
        updateBulkBar();
    }
});

for (const th of el.fileTable.querySelectorAll("th.sortable")) {
    const btn = th.querySelector(".sort-btn");
    if (!btn) continue;
    btn.addEventListener("click", () => {
        const key = th.dataset.sort;
        if (state.sortKey === key) state.sortAsc = !state.sortAsc;
        else { state.sortKey = key; state.sortAsc = true; }
        state.lastCheckedIndex = -1;
        lsSet(STORAGE_SORT, JSON.stringify({ key: state.sortKey, asc: state.sortAsc }));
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
    if (state.bulkZipController) {
        cancelBulkZip();
    } else if (state.bulkSingleFile) {
        downloadSingleFile(state.bulkSingleFile);
    } else {
        downloadBulkZip();
    }
});
if (el.bulkDiffBtn) {
    el.bulkDiffBtn.addEventListener("click", () => {
        const files = Array.from(state.selected)
            .map((p) => resolvePinnedEntry(p) || resolveEntry(p))
            .filter((e) => isRegularAccessibleFile(e));
        if (files.length === 2) {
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
    if (!ev.target || !ev.target.closest || !ev.target.isConnected) return;
    if (didJustFinishMarquee()) return;
    if (ev.target.closest("tr[data-path], .folder-card, .file-card, #bulk-bar, #row-menu, #row-submenu, #crumb-menu, .tfb-dropdown, #floating-dock, dialog, button, a, input, label, .column-resizer, .address-bar, .view-toggle, .sort-control-group")) return;
    if (state.selected.size) {
        clearSelection();
        syncSelectionDom();
    }
    clearFocus();
});


// Global click, scroll, contextmenu & keyboard shortcuts
function _dismissMenusOnOutsideEvent(ev) {
    if (ev.type === "pointerdown") _menuClosedOnOutside = false;
    if (!ev.target || !ev.target.closest) return;
    if (
        !ev.target.closest(".tfb-dropdown") &&
        !ev.target.closest("#row-menu") &&
        !ev.target.closest("#row-submenu") &&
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
if (el.previewInfoBody) {
    el.previewInfoBody.addEventListener("scroll", handlePreviewInfoBodyScroll, { passive: true });
}
window.addEventListener("resize", () => {
    hideNameTooltip();
    closeAllDropdowns();
    if (!state.pathEditing && state.breadcrumbs.length) {
        fitBreadcrumbs();
    }
    _syncPreviewShaBarOffset();
    syncResizableColumns();
    scheduleScrollIndicatorUpdate();
});
window.addEventListener("popstate", () => {
    loadDirectory(decodePath(window.location.pathname), { pushHistory: false });
});
window.addEventListener("beforeunload", (ev) => {
    if (isPreviewDirty() || hasActiveUploads()) {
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
        if (closeRowSubmenu({ restoreFocus: true })) {
            ev.preventDefault();
            return;
        }
        if (closeAllDropdowns()) {
            ev.preventDefault();
            return;
        }
        if (!hasOpenModal()) {
            if (state.selected.size) {
                clearSelection();
                syncSelectionDom();
            } else {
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


// ---- Bootstrap (Strictly 2 RTTs) ----
initTheme();
initDropdowns();
syncPrefsModalControls();
initResizableColumns();
initCardMarquee();
_syncViewChrome();
loadDirectory(state.currentPath, { pushHistory: false, includeInfo: true }).then((data) => {
    if (!data || !data.info) {
        loadInfo();
    }
});
connectWebSocket();
