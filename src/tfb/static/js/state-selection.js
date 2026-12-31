// ---- Server Info, Directory Loading, Selection State & View Controls ----

function applyInfo(info) {
    if (!info) return;
    state.info = info;
    if (info.hostname) {
        el.hostBadge.textContent = info.hostname;
        el.hostBadge.hidden = false;
    }
    if (info.read_only) {
        el.readonlyBadge.hidden = false;
        el.writeControls.hidden = true;
        for (const node of document.querySelectorAll(".write-only")) {
            node.hidden = true;
        }
    }
    if (state.breadcrumbs.length && !state.pathEditing) {
        _renderHeader();
    }
}

async function loadInfo() {
    try {
        const info = await apiGet("/_tfb/api/info");
        applyInfo(info);
    } catch (err) {
        toast(err.message, "error");
    }
}

function freezePinnedEntry(entry) {
    if (!entry || !entry.path) return null;
    if (Object.isFrozen(entry) && typeof entry.pinnedAt === "number") return entry;
    const rawPath = String(entry.path);
    const fallbackName = rawPath.split("/").pop() || rawPath;
    return Object.freeze({
        path: rawPath,
        name: entry.name || fallbackName,
        kind: entry.kind || (entry.is_dir ? "dir" : "file"),
        is_dir: Boolean(entry.is_dir),
        size: entry.size ?? null,
        size_human: entry.size_human || "",
        mtime: entry.mtime ?? null,
        mtime_str: entry.mtime_str || "",
        rev: entry.rev || "",
        dir_id: entry.dir_id || "",
        coarse_timestamp: Boolean(entry.coarse_timestamp),
        href: entry.href || "",
        broken: Boolean(entry.broken),
        escaped: Boolean(entry.escaped),
        symlink_target: entry.symlink_target || "",
        preview: entry.preview ?? null,
        mime: entry.mime || "",
        hidden: Boolean(entry.hidden),
        pinnedAt: Date.now(),
    });
}

function selectEntry(entry) {
    const pinned = freezePinnedEntry(entry);
    if (!pinned) return;
    state.selected.add(pinned.path);
    state.selectedMeta.set(pinned.path, pinned);
}

function deselectPath(path) {
    state.selected.delete(path);
    state.selectedMeta.delete(path);
}

function clearSelection() {
    state.selected.clear();
    state.selectedMeta.clear();
    state.lastCheckedIndex = -1;
}

function resolvePinnedEntry(path) {
    return state.selectedMeta.get(path) || null;
}

function resolveEntry(path) {
    if (state.searchEntries) {
        const match = state.searchEntries.find((e) => e.path === path);
        if (match) return match;
    }
    const entry = state.entries.find((e) => e.path === path);
    if (entry) return entry;
    return state.selectedMeta.get(path) || null;
}

function formatNameList(names, maxShow = 3) {
    const list = (names || []).filter(Boolean);
    if (!list.length) return "";
    const shown = list.slice(0, maxShow).map((n) => `"${n}"`).join(", ");
    const rest = list.length - maxShow;
    return rest > 0 ? `${shown} +${rest} more` : shown;
}

function formatSelectionSummary(items) {
    let files = 0;
    let dirs = 0;
    let symlinks = 0;
    let other = 0;
    const names = [];
    for (const it of items || []) {
        if (!it) continue;
        names.push(it.name || (String(it.path || "").split("/").pop() || "item"));
        // Check symlink before is_dir because symlink-to-dir has both kind="symlink" and is_dir=true.
        if (it.kind === "symlink") symlinks += 1;
        else if (it.kind === "dir" || it.is_dir) dirs += 1;
        else if (it.kind === "file") files += 1;
        else other += 1;
    }
    const kindParts = [];
    if (files > 0) kindParts.push(`${files} file${files === 1 ? "" : "s"}`);
    if (dirs > 0) kindParts.push(`${dirs} folder${dirs === 1 ? "" : "s"}`);
    if (symlinks > 0) kindParts.push(`${symlinks} symlink${symlinks === 1 ? "" : "s"}`);
    if (other > 0) kindParts.push(`${other} other`);
    return {
        names,
        namedPreview: formatNameList(names, 3),
        kindBreakdown: kindParts.join(", "),
        hasDir: dirs > 0,
        files,
        dirs,
        symlinks,
    };
}

function _revInodeKey(rev) {
    const parts = String(rev || "").split(":");
    if (parts.length < 4 || parts[0] !== "v1") return "";
    if (parts[1] !== "file" && parts[1] !== "dir" && parts[1] !== "symlink") return "";
    return `${parts[1]}:${parts[2]}:${parts[3]}`;
}

function reconcileSelection(freshMap, { fallbackMap = null, notify = true } = {}) {
    const invalidated = [];
    for (const p of Array.from(state.selected)) {
        const pinned = state.selectedMeta.get(p);
        const fresh = (freshMap && freshMap.get(p)) || (fallbackMap && fallbackMap.get(p)) || null;
        const exactMatch = Boolean(
            pinned &&
            fresh &&
            fresh.kind === pinned.kind &&
            fresh.rev === pinned.rev
        );
        const sameInode = Boolean(
            !exactMatch &&
            pinned &&
            fresh &&
            fresh.kind === pinned.kind &&
            _revInodeKey(pinned.rev) &&
            _revInodeKey(fresh.rev) === _revInodeKey(pinned.rev)
        );
        if (sameInode) {
            const refreshed = freezePinnedEntry(fresh);
            if (refreshed) state.selectedMeta.set(p, refreshed);
        } else if (!exactMatch) {
            const label = (pinned && pinned.name) || (fresh && fresh.name) || (p.split("/").pop() || p);
            deselectPath(p);
            invalidated.push(label);
        }
    }
    if (invalidated.length && notify) {
        const preview = formatNameList(invalidated, 3);
        const noun = invalidated.length === 1 ? "item" : "items";
        toast(`Deselected ${invalidated.length} changed or removed ${noun}: ${preview}`, "warn");
    }
    return invalidated;
}

function invalidateSelectedPaths(paths, reason = "changed", { notify = true } = {}) {
    const removed = [];
    const seen = new Set();
    for (const raw of paths || []) {
        if (!raw) continue;
        const p = String(raw).startsWith("/") ? String(raw) : ("/" + String(raw));
        if (seen.has(p) || !state.selected.has(p)) continue;
        seen.add(p);
        const pinned = state.selectedMeta.get(p);
        deselectPath(p);
        removed.push((pinned && pinned.name) || (p.split("/").pop() || p));
    }
    if (removed.length) {
        syncSelectionDom();
        if (notify) {
            const preview = formatNameList(removed, 3);
            const noun = removed.length === 1 ? "item" : "items";
            toast(`Selection cleared for ${removed.length} ${reason} ${noun}: ${preview}`, "warn");
        }
    }
    return removed;
}

function syncSelectAllState(visible) {
    const items = visible || getVisibleEntries();
    let selectedVisible = 0;
    for (const e of items) {
        if (state.selected.has(e.path)) selectedVisible += 1;
    }
    const allChecked = items.length > 0 && selectedVisible === items.length;
    const indet = selectedVisible > 0 && selectedVisible < items.length;
    el.selectAll.checked = allChecked;
    el.selectAll.indeterminate = indet;
    if (el.cardSelectAll) {
        el.cardSelectAll.checked = allChecked;
        el.cardSelectAll.indeterminate = indet;
    }
}

let listReqId = 0;

async function recoverDeletedDirectory(missingPath, reqId = null) {
    const activeReqId = reqId === null ? (listReqId += 1) : reqId;
    const parts = String(missingPath || "/").split("/").filter(Boolean);
    while (parts.length > 0) {
        parts.pop();
        const candidate = parts.length ? "/" + parts.join("/") : "/";
        try {
            const data = await apiGet("/_tfb/api/list?path=" + encodeURIComponent(candidate));
            if (activeReqId !== listReqId) return null;
            state.currentPath = data.path;
            state.currentDirId = data.dir_id || "";
            state.parentPath = data.parent;
            state.parentDirId = data.parent_dir_id || "";
            state.breadcrumbs = data.breadcrumbs || [];
            state.breadcrumbDirIds = data.breadcrumb_dir_ids || {};
            state.entries = data.entries || [];
            state.disk = data.disk || null;
            state.searchEntries = null;
            state.searchTruncated = false;
            clearSelection();
            state.focusedPath = null;
            window.history.replaceState({ path: state.currentPath }, "", encodePathSegments(state.currentPath));
            document.title = (state.currentPath === "/" ? "/" : state.currentPath.split("/").pop()) + " \u2014 Tiny File Browser";
            _renderHeader();
            _renderView();
            updateBulkBar();
            el.tableWrap.scrollTop = 0;
            if (_updateScroll) _updateScroll();
            else _scheduleScroll?.();
            sendWatch(state.currentPath);
            toast("Folder was moved or removed \u2014 opened " + state.currentPath);
            return data;
        } catch (err) {
            if (activeReqId !== listReqId) return null;
            if (err && err.status && err.status !== 404) break;
        }
    }
    return null;
}

let searchTimer = null;
let searchReqId = 0;
let searchAbortController = null;

function cancelPendingSearch() {
    searchReqId += 1;
    if (searchAbortController) {
        try { searchAbortController.abort(); } catch (_) {}
        searchAbortController = null;
    }
    state.searchLoading = false;
    state.searchStale = false;
    if (el.tableShell) el.tableShell.classList.remove("is-search-stale");
}

async function loadDirectory(path, { pushHistory = false, preserveScroll = false, includeInfo = false, fromSync = false } = {}) {
    const reqId = (listReqId += 1);
    const scrollTop = preserveScroll ? el.tableWrap.scrollTop : 0;
    const keepRecursive = Boolean(preserveScroll && state.recursiveSearch && state.filterText.trim());
    if (!keepRecursive) {
        cancelPendingSearch();
    } else {
        state.searchStale = true;
        if (el.tableShell) el.tableShell.classList.add("is-search-stale");
    }
    try {
        const qs = "/_tfb/api/list?path=" + encodeURIComponent(path) + (includeInfo ? "&include_info=1" : "");
        const data = await apiGet(qs);
        if (reqId !== listReqId) return null;
        if (data.info) {
            applyInfo(data.info);
        }
        state.currentPath = data.path;
        state.currentDirId = data.dir_id || "";
        state.parentPath = data.parent;
        state.parentDirId = data.parent_dir_id || "";
        state.breadcrumbs = data.breadcrumbs || [];
        state.breadcrumbDirIds = data.breadcrumb_dir_ids || {};
        state.entries = data.entries || [];
        state.disk = data.disk || null;
        if (data.watch_backend) state.watchBackend = data.watch_backend;
        if (data.watch_freshness) {
            state.watchFreshness = data.watch_freshness === "uncertain" ? "uncertain" : "live";
            syncStatusBadge();
        }
        if (!keepRecursive) {
            state.searchEntries = null;
            state.searchTruncated = false;
        }

        if (!preserveScroll) {
            clearSelection();
            state.focusedPath = null;
        } else if (!keepRecursive) {
            const byPath = new Map(state.entries.map((e) => [e.path, e]));
            reconcileSelection(byPath);
        }

        if (fromSync && state.previewEntry) {
            const freshPreview = state.entries.find((e) => e.path === state.previewEntry.path);
            if (freshPreview && (freshPreview.rev !== state.previewEntry.rev || freshPreview.size !== state.previewEntry.size || freshPreview.mtime !== state.previewEntry.mtime)) {
                if (isEditorActive()) {
                    if (state.editorPhase !== "reloading") {
                        el.previewNotice.hidden = false;
                        el.previewNotice.textContent = "File was modified externally.";
                    }
                } else {
                    state.previewEntry = freshPreview;
                    _invalidatePreviewCaches?.();
                }
            }
        }

        if (pushHistory) {
            window.history.pushState({ path: state.currentPath }, "", encodePathSegments(state.currentPath));
        }
        document.title = (state.currentPath === "/" ? "/" : state.currentPath.split("/").pop()) + " \u2014 Tiny File Browser";
        _renderHeader();
        _renderView();
        updateBulkBar();
        el.tableWrap.scrollTop = preserveScroll ? scrollTop : 0;
        if (_updateScroll) _updateScroll();
        else _scheduleScroll?.();
        sendWatch(state.currentPath);
        if (keepRecursive) {
            await runRecursiveSearch({ fromRefresh: true });
        } else if (!preserveScroll && state.recursiveSearch && state.filterText.trim()) {
            await runRecursiveSearch({ fromRefresh: false });
        }
        return data;
    } catch (err) {
        if (reqId !== listReqId) return null;
        if (keepRecursive) {
            state.searchStale = false;
            if (el.tableShell) el.tableShell.classList.remove("is-search-stale");
        }
        if (fromSync && err && (err.status === 404 || /does not exist|not found/i.test(err.message || ""))) {
            return recoverDeletedDirectory(path, reqId);
        }
        toast(err.message, "error");
        return null;
    }
}

async function runRecursiveSearch({ fromRefresh = false } = {}) {
    const q = state.filterText.trim();
    const dir = state.currentPath;
    const showHidden = state.showHidden;
    const dirGen = listReqId;
    const reqId = (searchReqId += 1);
    if (searchAbortController) {
        try { searchAbortController.abort(); } catch (_) {}
        searchAbortController = null;
    }
    if (!state.recursiveSearch || !q) {
        state.searchEntries = null;
        state.searchTruncated = false;
        state.searchLoading = false;
        state.searchStale = false;
        if (el.tableShell) el.tableShell.classList.remove("is-search-stale");
        _renderView();
        syncSelectionDom();
        return null;
    }
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    searchAbortController = ctrl;
    state.searchLoading = true;
    if (state.searchEntries !== null) {
        state.searchStale = true;
        if (el.tableShell) el.tableShell.classList.add("is-search-stale");
        renderFooter(getVisibleEntries());
    }
    try {
        const data = await apiGet(
            "/_tfb/api/search?path=" + encodeURIComponent(dir) +
            "&q=" + encodeURIComponent(q) +
            "&include_hidden=" + (showHidden ? "1" : "0"),
            { signal: ctrl ? ctrl.signal : undefined }
        );
        if (
            reqId !== searchReqId ||
            !state.recursiveSearch ||
            state.filterText.trim() !== q ||
            state.currentPath !== dir ||
            state.showHidden !== showHidden ||
            listReqId !== dirGen
        ) {
            return null;
        }
        searchAbortController = null;
        state.searchEntries = data.entries || [];
        state.searchTruncated = Boolean(data.truncated);
        state.searchLoading = false;
        state.searchStale = false;
        if (el.tableShell) el.tableShell.classList.remove("is-search-stale");

        const freshByPath = new Map(state.searchEntries.map((e) => [e.path, e]));
        const dirByPath = new Map(state.entries.map((e) => [e.path, e]));
        reconcileSelection(freshByPath, { fallbackMap: dirByPath });
        _renderView();
        syncSelectionDom();
        return data;
    } catch (err) {
        if (err && err.name === "AbortError") return null;
        if (
            reqId !== searchReqId ||
            !state.recursiveSearch ||
            state.filterText.trim() !== q ||
            state.currentPath !== dir ||
            state.showHidden !== showHidden ||
            listReqId !== dirGen
        ) {
            return null;
        }
        searchAbortController = null;
        state.searchLoading = false;
        state.searchStale = false;
        if (el.tableShell) el.tableShell.classList.remove("is-search-stale");
        renderFooter(getVisibleEntries());
        toast(err.message, "error");
        return null;
    }
}

function getVisibleEntries() {
    let items = state.searchEntries !== null ? state.searchEntries.slice() : state.entries.slice();
    if (!state.showHidden) {
        const basePrefix = state.currentPath === "/" ? "/" : state.currentPath + "/";
        items = items.filter((e) => {
            if (e.hidden) return false;
            const p = String(e.path || "");
            const rel = p.startsWith(basePrefix) ? p.slice(basePrefix.length) : p.replace(/^\/+/, "");
            return !rel.split("/").some((seg) => seg.startsWith("."));
        });
    }
    const needle = state.filterText.trim().toLowerCase();
    if (needle && state.searchEntries === null) {
        items = items.filter((e) => e.name.toLowerCase().includes(needle));
    }
    const dirFactor = state.sortAsc ? 1 : -1;
    items.sort((a, b) => {
        if (a.is_dir !== b.is_dir) return a.is_dir ? -1 : 1;
        if (state.sortKey === "size") {
            const sa = a.size === null ? -1 : a.size;
            const sb = b.size === null ? -1 : b.size;
            if (sa !== sb) return (sa - sb) * dirFactor;
        } else if (state.sortKey === "mtime") {
            if (a.mtime !== b.mtime) return (a.mtime - b.mtime) * dirFactor;
        }
        return a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: "base" }) * dirFactor;
    });
    return items;
}


const _touchMedia = window.matchMedia && window.matchMedia("(hover: none) and (pointer: coarse)");
const CARD_OPAQUE_IMAGE_EXTS = new Set([".jpg", ".jpeg", ".bmp", ".avif", ".tif", ".tiff"]);
const CARD_ALPHA_IMAGE_EXTS = new Set([".png", ".svg", ".webp", ".gif", ".ico"]);
const CARD_JPEG_EXTS = new Set([".jpg", ".jpeg"]);
const CARD_ARCHIVE_EXTS = new Set([".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar"]);
const CARD_THUMB_MIN_BYTES = 128 * 1024;
const CARD_RAW_MAX_BYTES = 5 * 1024 * 1024;
const CARD_PREVIEW_CONCURRENCY = 4;

let justFinishedMarquee = false;
let footerBaseText = "";
let footerTotalCount = 0;

function isRegularAccessibleFile(entry) {
    return Boolean(entry && !entry.is_dir && !entry.broken && !entry.escaped);
}

function isTouchInteraction(ev = null) {
    if (ev && ev.pointerType === "touch") return true;
    return state.lastPointerType === "touch" || Boolean(_touchMedia && _touchMedia.matches);
}

function didJustFinishMarquee() {
    return justFinishedMarquee;
}


function syncSelectionDom(visible = null) {
    const items = visible || getVisibleEntries();
    for (const tr of el.tbody.querySelectorAll("tr[data-path]")) {
        const checked = state.selected.has(tr.dataset.path);
        tr.classList.toggle("selected", checked);
        const cb = tr.querySelector("input[type='checkbox']");
        if (cb) cb.checked = checked;
    }
    if (el.cardGridView) {
        for (const card of el.cardGridView.querySelectorAll("[data-path]")) {
            const checked = state.selected.has(card.dataset.path);
            card.classList.toggle("selected", checked);
            const cb = card.querySelector(".card-check");
            if (cb) cb.checked = checked;
        }
    }
    if (state.selected.size > 0 && state.focusedPath) {
        state.focusedPath = null;
        syncFocusDom();
    }
    syncSelectAllState(items);
    updateBulkBar();
}

function syncFocusDom() {
    for (const n of document.querySelectorAll("#file-tbody tr[data-path], #card-grid-view [data-path]")) {
        n.classList.toggle("focused", Boolean(state.focusedPath && n.dataset.path === state.focusedPath));
    }
}
function setFocusedPath(p, i = -1) {
    state.focusedPath = p || null;
    if (i >= 0) state.lastCheckedIndex = i;
    syncFocusDom();
}
function clearFocus() {
    if (state.focusedPath) setFocusedPath(null);
}

function renderSortIndicators() {
    for (const th of el.fileTable.querySelectorAll("th.sortable")) {
        const arrow = th.querySelector(".sort-arrow");
        if (!arrow) continue;
        if (th.dataset.sort === state.sortKey) {
            arrow.textContent = state.sortAsc ? "\u25b2" : "\u25bc";
        } else {
            arrow.textContent = "";
        }
    }
    const labels = { name: "Name", size: "Size", mtime: "Modified" };
    if (el.sortDropdown) el.sortDropdown.dataset.value = state.sortKey;
    if (el.sortLabel) el.sortLabel.textContent = labels[state.sortKey] || "Name";
    if (el.sortPanel) {
        for (const opt of el.sortPanel.querySelectorAll("[role='option']")) {
            const active = opt.dataset.value === state.sortKey;
            opt.classList.toggle("is-selected", active);
            opt.setAttribute("aria-selected", active ? "true" : "false");
        }
    }
    if (el.sortDirBtn) {
        const arrow = state.sortAsc ? "\u2191" : "\u2193";
        const dirText = state.sortAsc ? "Asc" : "Desc";
        el.sortDirBtn.innerHTML = `<span class="sort-dir-arrow" aria-hidden="true">${arrow}</span><span class="sort-dir-label"> ${dirText}</span>`;
        el.sortDirBtn.setAttribute("aria-label", state.sortAsc ? "Sort ascending" : "Sort descending");
        el.sortDirBtn.title = state.sortAsc ? "Sort ascending (click for descending)" : "Sort descending (click for ascending)";
    }
}


function _syncViewChrome() {
    const isCard = state.viewMode === "card";
    if (el.fileTable) el.fileTable.hidden = isCard;
    if (el.cardHeaderBar) el.cardHeaderBar.hidden = !isCard;
    if (el.cardGridView) el.cardGridView.hidden = !isCard;
    if (el.tableShell) el.tableShell.classList.toggle("is-card-view", isCard);
    if (el.viewListBtn) {
        el.viewListBtn.classList.toggle("active", !isCard);
        el.viewListBtn.setAttribute("aria-pressed", isCard ? "false" : "true");
    }
    if (el.viewCardBtn) {
        el.viewCardBtn.classList.toggle("active", isCard);
        el.viewCardBtn.setAttribute("aria-pressed", isCard ? "true" : "false");
    }
}

function setViewMode(mode) {
    const next = mode === "card" ? "card" : "list";
    if (state.viewMode === next) return;
    state.viewMode = next;
    lsSet(STORAGE_VIEW, next);
    if (next !== "card") _teardownCardPreviews?.();
    _syncViewChrome();
    el.tableWrap.scrollTop = 0;
    _renderView();
    _scheduleScroll?.();
}


function renderFooter(visible) {
    let dirs = 0;
    let sizedFiles = 0;
    let totalBytes = 0;
    let otherItems = 0;
    for (const e of visible) {
        if (e.is_dir) dirs += 1;
        else if (typeof e.size === "number" && Number.isFinite(e.size)) {
            sizedFiles += 1;
            totalBytes += e.size;
        } else {
            otherItems += 1;
        }
    }
    const parts = [];
    if (dirs > 0) parts.push(`${dirs} folder${dirs === 1 ? "" : "s"}`);
    if (sizedFiles > 0) parts.push(`${sizedFiles} file${sizedFiles === 1 ? "" : "s"}: ${humanSize(totalBytes)}`);
    if (otherItems > 0) parts.push(`${otherItems} other`);
    let text = parts.length
        ? `${visible.length} item${visible.length === 1 ? "" : "s"} (${parts.join(", ")})`
        : "0 items";
    if (state.searchTruncated) text += " \u2014 search truncated";
    if (state.searchStale) text += " \u2014 refreshing...";
    if (state.watchFreshness === "uncertain") text += " \u2014 manual refresh (>2,000 items)";
    footerBaseText = text;
    footerTotalCount = visible.length;
    if (state.disk && state.disk.free_human) {
        const diskText = `Disk free: ${state.disk.free_human} / ${state.disk.total_human}`;
        el.footerDisk.textContent = diskText;
        el.footerDisk.title = diskText;
    }
    if (_updateScroll) {
        _updateScroll();
    } else {
        el.footerStats.textContent = text;
        el.footerStats.title = text;
    }
}

function updateBulkBar() {
    const count = state.selected.size;
    el.bulkBar.hidden = count === 0;
    el.tableShell.classList.toggle("has-selection", count > 0);
    if (!count) {
        state.bulkSingleFile = null;
        if (el.bulkDiffBtn) el.bulkDiffBtn.hidden = true;
        if (el.bulkHiddenBadge) el.bulkHiddenBadge.hidden = true;
        _scheduleScroll?.();
        return;
    }
    let dirCount = 0;
    let fileCount = 0;
    let fileBytes = 0;
    let unknownCount = 0;
    const regFiles = [];
    const visibleSet = new Set(getVisibleEntries().map((e) => e.path));
    let hiddenSel = 0;
    for (const p of state.selected) {
        if (!visibleSet.has(p)) hiddenSel += 1;
        const item = resolvePinnedEntry(p) || resolveEntry(p);
        if (isRegularAccessibleFile(item)) regFiles.push(item);
        if (item && item.is_dir) dirCount += 1;
        else if (item && typeof item.size === "number" && Number.isFinite(item.size)) {
            fileCount += 1;
            fileBytes += item.size;
        } else {
            unknownCount += 1;
        }
    }
    if (count === 1 && regFiles.length === 1) {
        state.bulkSingleFile = regFiles[0];
        el.bulkZipBtn.textContent = "Download";
        el.bulkZipBtn.title = "Download " + regFiles[0].name;
    } else {
        state.bulkSingleFile = null;
        el.bulkZipBtn.innerHTML = '<span><span class="bulk-zip-prefix">Download </span>ZIP</span>';
        el.bulkZipBtn.title = "Download selected as ZIP";
    }
    if (el.bulkDiffBtn) {
        el.bulkDiffBtn.hidden = !(count === 2 && regFiles.length === 2);
    }

    let summary;
    let title;
    if (dirCount === 0 && unknownCount === 0) {
        summary = `${count} selected (${humanSize(fileBytes)})`;
        title = summary;
    } else {
        const parts = [];
        if (dirCount > 0) parts.push(`${dirCount} folder${dirCount === 1 ? "" : "s"}`);
        if (fileCount > 0) parts.push(`${fileCount} file${fileCount === 1 ? "" : "s"}`);
        if (unknownCount > 0) parts.push(`${unknownCount} other`);
        summary = `${count} selected (${parts.join(", ")})`;
        let note = unknownCount > 0
            ? "some selected item sizes are not calculated"
            : "folder sizes are not calculated";
        if (fileCount > 0) {
            note += `; ${fileCount} file${fileCount === 1 ? "" : "s"}: ${humanSize(fileBytes)}`;
        }
        title = `${summary} \u2014 ${note}`;
    }
    if (hiddenSel > 0) {
        title += ` \u00b7 ${hiddenSel} hidden by filter`;
    }
    el.bulkSummary.textContent = summary;
    el.bulkSummary.title = title;
    if (el.bulkHiddenBadge) {
        if (hiddenSel > 0) {
            el.bulkHiddenBadge.hidden = false;
            el.bulkHiddenBadge.textContent = `${hiddenSel} hidden by filter`;
            el.bulkHiddenBadge.title = `${hiddenSel} selected item${hiddenSel === 1 ? "" : "s"} hidden by current filter or dotfiles setting`;
        } else {
            el.bulkHiddenBadge.hidden = true;
            el.bulkHiddenBadge.textContent = "";
            el.bulkHiddenBadge.title = "";
        }
    }
    _updateScroll?.();
}

