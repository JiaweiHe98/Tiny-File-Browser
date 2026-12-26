// ---- WebSocket Live Sync, Watch Subscription, Theme & Boot ----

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

el.selectAll.addEventListener("change", () => {
    const visible = getVisibleEntries();
    if (el.selectAll.checked) {
        for (const e of visible) selectEntry(e);
    } else {
        for (const e of visible) deselectPath(e.path);
    }
    renderTable();
    updateBulkBar();
});

el.bulkZipBtn.addEventListener("click", downloadBulkZip);
el.bulkMoveBtn.addEventListener("click", () => moveOrCopyEntries(Array.from(state.selected), "move"));
el.bulkCopyBtn.addEventListener("click", () => moveOrCopyEntries(Array.from(state.selected), "copy"));
el.bulkDeleteBtn.addEventListener("click", () => deleteEntries(Array.from(state.selected)));
el.bulkClearBtn.addEventListener("click", () => {
    clearSelection();
    renderTable();
    updateBulkBar();
});

// Drag & drop upload
let dragDepth = 0;
const hasFiles = (ev) => Array.from((ev.dataTransfer && ev.dataTransfer.types) || []).includes("Files");
document.addEventListener("dragenter", (ev) => {
    if (state.info.read_only || !hasFiles(ev)) return;
    ev.preventDefault();
    dragDepth += 1;
    el.dropZone.classList.add("dragging");
});
document.addEventListener("dragover", (ev) => {
    if (state.info.read_only || !hasFiles(ev)) return;
    ev.preventDefault();
});
document.addEventListener("dragleave", (ev) => {
    if (state.info.read_only || !hasFiles(ev)) return;
    ev.preventDefault();
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) el.dropZone.classList.remove("dragging");
});
document.addEventListener("drop", async (ev) => {
    if (state.info.read_only || !hasFiles(ev)) return;
    ev.preventDefault();
    dragDepth = 0;
    el.dropZone.classList.remove("dragging");
    const { files, emptyDirs } = await collectDroppedItems(ev);
    uploadQueue(files, emptyDirs);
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
document.addEventListener("click", (ev) => {
    if (
        !ev.target.closest(".tfb-dropdown") &&
        !ev.target.closest("#row-menu") &&
        !ev.target.closest(".crumb-ellipsis") &&
        !ev.target.closest("#crumb-menu")
    ) {
        closeAllDropdowns();
    }
});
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
        if (!closedMenu && !hasOpenModal() && state.selected.size) {
            clearSelection();
            renderTable();
            updateBulkBar();
        }
        return;
    }
    const tag = document.activeElement && document.activeElement.tagName;
    const inInput = tag === "INPUT" || tag === "TEXTAREA";
    if (inInput || hasOpenModal()) return;

    if (ev.key === "/") {
        ev.preventDefault();
        el.filterInput.focus();
    } else if (ev.key === "Backspace" && state.parentPath !== null) {
        ev.preventDefault();
        loadDirectory(state.parentPath, { pushHistory: true });
    } else if (ev.key === "r" && !ev.ctrlKey && !ev.metaKey) {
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
loadDirectory(state.currentPath, { pushHistory: false, includeInfo: true }).then((data) => {
    if (!data || !data.info) {
        loadInfo();
    }
});
connectWebSocket();
