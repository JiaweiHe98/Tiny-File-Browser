// ---- Server Info, Directory Loading, Breadcrumbs & Table ----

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
        renderHeader();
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

function selectEntry(entry) {
    if (!entry || !entry.path) return;
    state.selected.add(entry.path);
    state.selectedMeta.set(entry.path, entry);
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

function resolveEntry(path) {
    if (state.searchEntries) {
        const match = state.searchEntries.find((e) => e.path === path);
        if (match) return match;
    }
    const entry = state.entries.find((e) => e.path === path);
    if (entry) return entry;
    return state.selectedMeta.get(path) || null;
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
            state.parentPath = data.parent;
            state.breadcrumbs = data.breadcrumbs || [];
            state.entries = data.entries || [];
            state.disk = data.disk || null;
            state.searchEntries = null;
            state.searchTruncated = false;
            clearSelection();
            state.focusedPath = null;
            window.history.replaceState({ path: state.currentPath }, "", encodePathSegments(state.currentPath));
            document.title = (state.currentPath === "/" ? "/" : state.currentPath.split("/").pop()) + " \u2014 Tiny File Browser";
            renderHeader();
            renderTable();
            updateBulkBar();
            el.tableWrap.scrollTop = 0;
            scheduleScrollIndicatorUpdate();
            if (typeof sendWatch === "function") sendWatch(state.currentPath);
            toast("Folder was moved or removed \u2014 opened " + state.currentPath);
            return data;
        } catch (err) {
            if (activeReqId !== listReqId) return null;
            if (err && err.status && err.status !== 404) break;
        }
    }
    return null;
}

async function loadDirectory(path, { pushHistory = false, preserveScroll = false, includeInfo = false, fromSync = false } = {}) {
    const reqId = (listReqId += 1);
    const scrollTop = preserveScroll ? el.tableWrap.scrollTop : 0;
    try {
        const qs = "/_tfb/api/list?path=" + encodeURIComponent(path) + (includeInfo ? "&include_info=1" : "");
        const data = await apiGet(qs);
        if (reqId !== listReqId) return null;
        if (data.info) {
            applyInfo(data.info);
        }
        state.currentPath = data.path;
        state.parentPath = data.parent;
        state.breadcrumbs = data.breadcrumbs || [];
        state.entries = data.entries || [];
        state.disk = data.disk || null;
        state.searchEntries = null;
        state.searchTruncated = false;

        if (!preserveScroll) {
            clearSelection();
            state.focusedPath = null;
        } else {
            const byPath = new Map(state.entries.map((e) => [e.path, e]));
            for (const p of Array.from(state.selected)) {
                const fresh = byPath.get(p);
                if (fresh) state.selectedMeta.set(p, fresh);
                else deselectPath(p);
            }
        }

        if (fromSync && state.previewEntry) {
            const freshPreview = state.entries.find((e) => e.path === state.previewEntry.path);
            if (freshPreview && (freshPreview.size !== state.previewEntry.size || freshPreview.mtime !== state.previewEntry.mtime)) {
                state.previewEntry = freshPreview;
                if (typeof invalidatePreviewCaches === "function") invalidatePreviewCaches();
            }
        }

        if (pushHistory) {
            window.history.pushState({ path: state.currentPath }, "", encodePathSegments(state.currentPath));
        }
        document.title = (state.currentPath === "/" ? "/" : state.currentPath.split("/").pop()) + " \u2014 Tiny File Browser";
        renderHeader();
        renderTable();
        updateBulkBar();
        el.tableWrap.scrollTop = preserveScroll ? scrollTop : 0;
        scheduleScrollIndicatorUpdate();
        if (typeof sendWatch === "function") sendWatch(state.currentPath);
        return data;
    } catch (err) {
        if (reqId !== listReqId) return null;
        if (fromSync && err && (err.status === 404 || /does not exist|not found/i.test(err.message || ""))) {
            return recoverDeletedDirectory(path, reqId);
        }
        toast(err.message, "error");
        return null;
    }
}

let searchTimer = null;
async function runRecursiveSearch() {
    const q = state.filterText.trim();
    if (!state.recursiveSearch || !q) {
        state.searchEntries = null;
        state.searchTruncated = false;
        renderTable();
        return;
    }
    try {
        const data = await apiGet(
            "/_tfb/api/search?path=" + encodeURIComponent(state.currentPath) + "&q=" + encodeURIComponent(q)
        );
        state.searchEntries = data.entries || [];
        state.searchTruncated = Boolean(data.truncated);
        renderTable();
    } catch (err) {
        toast(err.message, "error");
    }
}

function getVisibleEntries() {
    let items = state.searchEntries !== null ? state.searchEntries.slice() : state.entries.slice();
    if (!state.showHidden) {
        items = items.filter((e) => !e.hidden);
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

let activeCrumbAnchor = null;

function createSvgIcon(viewBox, className, pathData, strokeWidth = "1.5") {
    const svgNS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(svgNS, "svg");
    svg.setAttribute("viewBox", viewBox);
    svg.setAttribute("class", className);
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", strokeWidth);
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(svgNS, "path");
    path.setAttribute("d", pathData);
    svg.appendChild(path);
    return svg;
}

function createCrumbSep() {
    return createSvgIcon("0 0 12 12", "crumb-sep", "M4.25 2.5L7.75 6L4.25 9.5");
}

function closeCrumbMenu() {
    if (activeCrumbAnchor) {
        activeCrumbAnchor.setAttribute("aria-expanded", "false");
        activeCrumbAnchor = null;
    }
    if (el.crumbMenu) {
        el.crumbMenu.hidden = true;
        el.crumbMenu.innerHTML = "";
    }
}

function openCrumbMenu(hiddenCrumbs, anchor) {
    if (!el.crumbMenu) return;
    if (activeCrumbAnchor === anchor && !el.crumbMenu.hidden) {
        closeCrumbMenu();
        return;
    }
    closeAllDropdowns(el.crumbMenu);
    el.crumbMenu.innerHTML = "";
    for (const crumb of hiddenCrumbs) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "menu-item";
        btn.setAttribute("role", "menuitem");
        btn.title = crumb.path;
        const span = document.createElement("span");
        span.className = "crumb-label";
        span.textContent = crumb.name;
        btn.appendChild(span);
        btn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            closeCrumbMenu();
            loadDirectory(crumb.path, { pushHistory: true });
        });
        el.crumbMenu.appendChild(btn);
    }
    activeCrumbAnchor = anchor;
    anchor.setAttribute("aria-expanded", "true");
    el.crumbMenu.hidden = false;
    const rect = anchor.getBoundingClientRect();
    const menuW = Math.max(156, el.crumbMenu.offsetWidth);
    const menuH = el.crumbMenu.offsetHeight;
    let left = Math.max(8, Math.min(rect.left, window.innerWidth - menuW - 8));
    let top = rect.bottom + 5;
    if (top + menuH > window.innerHeight - 8) top = Math.max(8, rect.top - menuH - 5);
    el.crumbMenu.style.left = left + "px";
    el.crumbMenu.style.top = top + "px";
}

function buildCrumbNode(crumb, { isRoot, isCurrent, onNavigate = null }) {
    const displayName = isRoot
        ? ((state.info && state.info.root_name && state.info.root_name !== "/") ? state.info.root_name : "/")
        : crumb.name;
    const node = document.createElement(isCurrent ? "span" : "a");
    node.className = isCurrent ? "crumb-current" : "crumb-item";
    if (isRoot) node.classList.add("crumb-root");
    node.title = isRoot ? (displayName === "/" ? "Root (/)" : `${displayName} (/)`) : crumb.path;
    if (isCurrent) {
        node.setAttribute("aria-current", "page");
    } else {
        node.href = crumb.href || encodePathSegments(crumb.path);
        if (!onNavigate) node.dataset.dropDir = crumb.path;
        node.addEventListener("click", (ev) => {
            ev.preventDefault();
            ev.stopPropagation();
            closeCrumbMenu();
            if (onNavigate) onNavigate(crumb.path);
            else loadDirectory(crumb.path, { pushHistory: true });
        });
    }
    if (isRoot) {
        node.appendChild(
            createSvgIcon(
                "0 0 16 16",
                "crumb-root-icon",
                "M2.25 7.25L8 2.5l5.75 4.75M4 6.5v6.25a.75.75 0 0 0 .75.75h6.5a.75.75 0 0 0 .75-.75V6.5",
            )
        );
    }
    const label = document.createElement("span");
    label.className = "crumb-label";
    label.textContent = displayName;
    node.appendChild(label);
    return node;
}

function renderBreadcrumbs(collapsedCount) {
    const crumbs = state.breadcrumbs;
    el.breadcrumbs.innerHTML = "";
    if (!crumbs.length) return;

    el.breadcrumbs.appendChild(
        buildCrumbNode(crumbs[0], { isRoot: true, isCurrent: crumbs.length === 1 })
    );
    if (crumbs.length === 1) return;

    let startIdx = 1;
    if (collapsedCount > 0) {
        const hidden = crumbs.slice(1, 1 + collapsedCount);
        el.breadcrumbs.appendChild(createCrumbSep());
        const moreBtn = document.createElement("button");
        moreBtn.type = "button";
        moreBtn.className = "crumb-ellipsis";
        moreBtn.textContent = "\u00b7\u00b7\u00b7";
        moreBtn.setAttribute("aria-haspopup", "menu");
        moreBtn.setAttribute("aria-expanded", "false");
        moreBtn.setAttribute("aria-label", "Show hidden parent folders");
        moreBtn.title = `Show ${hidden.length} hidden parent folder${hidden.length === 1 ? "" : "s"}`;
        moreBtn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            openCrumbMenu(hidden, moreBtn);
        });
        el.breadcrumbs.appendChild(moreBtn);
        startIdx = 1 + collapsedCount;
    }

    for (let idx = startIdx; idx < crumbs.length; idx += 1) {
        el.breadcrumbs.appendChild(createCrumbSep());
        el.breadcrumbs.appendChild(
            buildCrumbNode(crumbs[idx], { isRoot: false, isCurrent: idx === crumbs.length - 1 })
        );
    }
}

function fitBreadcrumbs() {
    const crumbs = state.breadcrumbs;
    el.breadcrumbs.classList.remove("is-tight");
    if (!crumbs.length) {
        el.breadcrumbs.innerHTML = "";
        return;
    }
    const maxCollapse = Math.max(0, crumbs.length - 2);
    let collapsed = 0;
    renderBreadcrumbs(0);
    while (el.breadcrumbs.scrollWidth > el.breadcrumbs.clientWidth + 1 && collapsed < maxCollapse) {
        collapsed += 1;
        renderBreadcrumbs(collapsed);
    }
    if (el.breadcrumbs.scrollWidth > el.breadcrumbs.clientWidth + 1) {
        el.breadcrumbs.classList.add("is-tight");
    }
}

function normalizeInputPath(raw) {
    let p = String(raw || "").trim().replace(/\\/g, "/");
    if (!p) return "/";
    if (!p.startsWith("/")) p = "/" + p;
    p = p.replace(/\/+/g, "/");
    if (p.length > 1 && p.endsWith("/")) p = p.slice(0, -1);
    return p;
}

function enterPathEditMode() {
    if (state.pathEditing || !el.pathEditForm || !el.pathEditInput) return;
    closeAllDropdowns();
    state.pathEditing = true;
    if (el.addressBar) el.addressBar.classList.add("is-editing");
    el.breadcrumbs.hidden = true;
    el.pathEditForm.hidden = false;
    el.pathEditInput.value = state.currentPath || "/";
    el.pathEditInput.focus();
    el.pathEditInput.select();
}

function exitPathEditMode() {
    if (!state.pathEditing) return;
    state.pathEditing = false;
    if (el.addressBar) el.addressBar.classList.remove("is-editing");
    if (el.pathEditForm) el.pathEditForm.hidden = true;
    el.breadcrumbs.hidden = false;
    fitBreadcrumbs();
}

const _touchMedia = window.matchMedia && window.matchMedia("(hover: none) and (pointer: coarse)");
const CARD_OPAQUE_IMAGE_EXTS = new Set([".jpg", ".jpeg", ".bmp", ".avif", ".tif", ".tiff"]);
const CARD_ALPHA_IMAGE_EXTS = new Set([".png", ".svg", ".webp", ".gif", ".ico"]);
const CARD_JPEG_EXTS = new Set([".jpg", ".jpeg"]);
const CARD_ARCHIVE_EXTS = new Set([".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar"]);
const CARD_THUMB_MIN_BYTES = 128 * 1024;
const CARD_RAW_MAX_BYTES = 5 * 1024 * 1024;
const CARD_PREVIEW_CONCURRENCY = 4;

let cardPreviewGen = 0;
let cardPreviewObserver = null;
let cardPreviewQueue = [];
let cardPreviewActive = 0;
const cardObjectUrls = [];
let justFinishedMarquee = false;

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

function openEntry(entry) {
    if (!entry) return;
    if (entry.broken || entry.escaped) {
        toast(entry.broken ? "Broken symlink: " + entry.symlink_target : "Symlink points outside root", "error");
        return;
    }
    if (entry.is_dir) {
        loadDirectory(entry.path, { pushHistory: true });
        return;
    }
    // Unified UX: opening a file always uses preview/binary card; downloads stay explicit.
    openPreview(entry);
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
function handleEntrySelectClick(ev, entry, idx, visible) {
    if (ev.shiftKey && visible.length) {
        const a = Math.min(visible.length - 1, Math.max(0, state.lastCheckedIndex >= 0 ? state.lastCheckedIndex : idx));
        if (!ev.ctrlKey && !ev.metaKey) clearSelection();
        state.lastCheckedIndex = a;
        for (let i = Math.min(a, idx); i <= Math.max(a, idx); i += 1) selectEntry(visible[i]);
        state.focusedPath = null;
        syncSelectionDom(visible);
        syncFocusDom();
    } else if (ev.ctrlKey || ev.metaKey || state.selected.size > 0) {
        if (state.selected.has(entry.path)) deselectPath(entry.path);
        else selectEntry(entry);
        state.lastCheckedIndex = idx;
        state.focusedPath = null;
        syncSelectionDom(visible);
        syncFocusDom();
    } else {
        setFocusedPath(entry.path, idx);
    }
}

function _bindItemInteractions(node, entry, index, visible, cb) {
    node.dataset.path = entry.path;
    if (entry.is_dir && !entry.broken && !entry.escaped) {
        node.dataset.dropDir = entry.path;
    }
    const canDrag = !state.info.read_only && !entry.broken && !entry.escaped;
    if (canDrag) {
        node.draggable = true;
        node.addEventListener("dragstart", (ev) => {
            const dragPaths = state.selected.has(entry.path) ? Array.from(state.selected) : [entry.path];
            if (typeof beginInternalDrag === "function") {
                beginInternalDrag(ev, dragPaths);
            }
        });
    }

    node.addEventListener("pointerdown", (ev) => {
        state.lastPointerType = ev.pointerType || "mouse";
    });

    node.addEventListener("contextmenu", (ev) => {
        if (ev.shiftKey) return;
        ev.preventDefault();
        ev.stopPropagation();
        hideNameTooltip();
        if (state.selected.size >= 2 && state.selected.has(entry.path)) {
            openBulkContextMenu({ x: ev.clientX, y: ev.clientY }, node);
        } else {
            openRowMenu(entry, { x: ev.clientX, y: ev.clientY }, node);
        }
    });

    cb.addEventListener("click", (ev) => {
        ev.stopPropagation();
        if (ev.shiftKey && state.lastCheckedIndex >= 0 && visible.length) {
            const last = Math.min(visible.length - 1, Math.max(0, state.lastCheckedIndex));
            const start = Math.min(last, index);
            const end = Math.max(last, index);
            for (let i = start; i <= end; i += 1) {
                if (cb.checked) selectEntry(visible[i]);
                else deselectPath(visible[i].path);
            }
        } else {
            if (cb.checked) selectEntry(entry);
            else deselectPath(entry.path);
            state.lastCheckedIndex = index;
        }
        syncSelectionDom(visible);
    });

    node.addEventListener("click", (ev) => {
        if (ev.target.closest(".row-btn, .card-more-btn, input[type='checkbox']")) return;
        if (ev.target.closest("a.name-link")) ev.preventDefault();
        ev.stopPropagation();
        if (isTouchInteraction(ev)) {
            if (state.selected.size > 0) handleEntrySelectClick(ev, entry, index, visible);
            else openEntry(entry);
            return;
        }
        handleEntrySelectClick(ev, entry, index, visible);
    });

    node.addEventListener("dblclick", (ev) => {
        if (ev.target.closest(".row-btn, .card-more-btn, input[type='checkbox']")) return;
        ev.preventDefault();
        ev.stopPropagation();
        if (isTouchInteraction(ev)) return;
        openEntry(entry);
    });
}

function renderHeader() {
    el.backBtn.disabled = state.parentPath === null;
    if (state.parentPath !== null) el.backBtn.dataset.dropDir = state.parentPath;
    else delete el.backBtn.dataset.dropDir;
    el.downloadDirBtn.href = "/_tfb/archive" + encodePathSegments(state.currentPath) + "?format=zip";
    if (el.copyPathBtn) {
        el.copyPathBtn.title = "Copy path: " + (state.currentPath || "/");
    }
    closeCrumbMenu();
    if (!state.pathEditing) {
        fitBreadcrumbs();
    }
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

function teardownCardPreviews() {
    cardPreviewGen += 1;
    if (cardPreviewObserver) {
        cardPreviewObserver.disconnect();
        cardPreviewObserver = null;
    }
    cardPreviewQueue = [];
    cardPreviewActive = 0;
    while (cardObjectUrls.length) {
        try { URL.revokeObjectURL(cardObjectUrls.pop()); } catch (_) {}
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
    try { localStorage.setItem(STORAGE_VIEW, next); } catch (_) {}
    if (next !== "card") teardownCardPreviews();
    _syncViewChrome();
    el.tableWrap.scrollTop = 0;
    renderTable();
    scheduleScrollIndicatorUpdate();
}

function _cardTypeInfo(entry) {
    const ext = entryExt(entry.name);
    const badge = ext ? ext.slice(1).toUpperCase().slice(0, 6) : "FILE";
    if (entry.preview === "image") {
        return { cls: "is-image", badge, path: "M2 4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V4zm2 7l2.5-3 2 2.2 1.8-2L12 11H4zm1.5-5a1 1 0 1 0 0-2 1 1 0 0 0 0 2z" };
    }
    if (entry.preview === "video") {
        return { cls: "is-video", badge, path: "M2 4a1 1 0 0 1 1-1h7a1 1 0 0 1 1 1v2.2l2.6-1.5A.5.5 0 0 1 14.3 5v6a.5.5 0 0 1-.7.4L11 9.8V12a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V4z" };
    }
    if (entry.preview === "audio") {
        return { cls: "is-audio", badge, path: "M6 12.2A1.8 1.8 0 1 1 6 8.6c.4 0 .7.1 1 .3V3.2l6-1.2v7.2a1.8 1.8 0 1 1-1-1.6V4.1L8 5v5.4a1.8 1.8 0 0 1-2 1.8z" };
    }
    if (entry.preview === "pdf") {
        return { cls: "is-pdf", badge: "PDF", path: "M4 2h5.5L13 5.5V13a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V3a1 1 0 0 1 1-1zm5 1.5V6h2.5L9 3.5z" };
    }
    if (CARD_ARCHIVE_EXTS.has(ext)) {
        return { cls: "is-archive", badge, path: "M2.5 3.5h11v3h-11v-3zm1 3.5h9v6h-9V7zm3 2h3v1.2h-3V9z" };
    }
    return { cls: "", badge, path: "M4 2h5.5L13 5.5V13a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V3a1 1 0 0 1 1-1zm5 1.5V6h2.5L9 3.5z" };
}

function _buildCardIconWell(entry, subLabel = "") {
    const info = _cardTypeInfo(entry);
    const well = document.createElement("div");
    well.className = "card-icon-well";
    const svgNS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(svgNS, "svg");
    svg.setAttribute("viewBox", "0 0 16 16");
    svg.setAttribute("class", "card-type-icon " + info.cls);
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.2");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");
    const p = document.createElementNS(svgNS, "path");
    p.setAttribute("d", info.path);
    svg.appendChild(p);
    well.appendChild(svg);
    const pill = document.createElement("span");
    pill.className = "card-type-badge";
    pill.textContent = subLabel ? `${info.badge} \u00b7 ${subLabel}` : info.badge;
    well.appendChild(pill);
    return well;
}

function _mountCardImage(previewEl, src, entry, gen) {
    if (gen !== cardPreviewGen || !previewEl.isConnected) return Promise.resolve();
    const ext = entryExt(entry.name);
    const isAlpha = CARD_ALPHA_IMAGE_EXTS.has(ext);
    const isOpaque = CARD_OPAQUE_IMAGE_EXTS.has(ext) && !isAlpha;
    return new Promise((resolve) => {
        const img = document.createElement("img");
        img.className = "card-thumb-img " + (isOpaque ? "is-cover" : "is-contain");
        img.alt = "";
        img.draggable = false;
        img.decoding = "async";
        img.onload = () => {
            if (gen !== cardPreviewGen || !previewEl.isConnected) {
                resolve();
                return;
            }
            previewEl.innerHTML = "";
            previewEl.classList.toggle("has-grid", isAlpha);
            previewEl.appendChild(img);
            resolve();
        };
        img.onerror = () => resolve();
        img.src = src;
    });
}

async function _loadCardPreviewTask(task) {
    const { entry, previewEl, gen } = task;
    if (gen !== cardPreviewGen || !previewEl.isConnected) return;
    const ext = entryExt(entry.name);
    if (entry.preview === "image") {
        const size = typeof entry.size === "number" ? entry.size : 0;
        if (CARD_JPEG_EXTS.has(ext) && size > CARD_THUMB_MIN_BYTES) {
            try {
                const resp = await fetch("/_tfb/api/thumb?path=" + encodeURIComponent(entry.path), {
                    headers: { "X-TFB-Client": CLIENT_ID },
                });
                if (gen !== cardPreviewGen) return;
                if (resp.status === 200) {
                    const blob = await resp.blob();
                    if (gen !== cardPreviewGen) return;
                    const objUrl = URL.createObjectURL(blob);
                    cardObjectUrls.push(objUrl);
                    await _mountCardImage(previewEl, objUrl, entry, gen);
                    return;
                }
            } catch (_) {}
            if (gen !== cardPreviewGen) return;
            if (size <= CARD_RAW_MAX_BYTES) {
                await _mountCardImage(previewEl, "/_tfb/raw" + entry.href, entry, gen);
            }
            return;
        }
        if (size <= CARD_RAW_MAX_BYTES) {
            await _mountCardImage(previewEl, "/_tfb/raw" + entry.href, entry, gen);
        }
        return;
    }

    if (entry.preview === "text") {
        try {
            const data = await apiGet("/_tfb/api/text?path=" + encodeURIComponent(entry.path) + "&snippet=1");
            if (gen !== cardPreviewGen || !previewEl.isConnected || data.binary) return;
            const pre = document.createElement("pre");
            pre.className = "card-snippet-pre";
            pre.textContent = data.content || "";
            previewEl.innerHTML = "";
            previewEl.appendChild(pre);
        } catch (_) {}
    }
}

function _pumpCardPreviewQueue() {
    while (cardPreviewActive < CARD_PREVIEW_CONCURRENCY && cardPreviewQueue.length) {
        const task = cardPreviewQueue.shift();
        if (task.gen !== cardPreviewGen || !task.previewEl.isConnected) continue;
        cardPreviewActive += 1;
        _loadCardPreviewTask(task).finally(() => {
            cardPreviewActive = Math.max(0, cardPreviewActive - 1);
            if (task.gen === cardPreviewGen) _pumpCardPreviewQueue();
        });
    }
}

function _observeCardPreview(entry, previewEl, gen) {
    const ext = entryExt(entry.name);
    const size = typeof entry.size === "number" ? entry.size : 0;
    const isJpegLarge = entry.preview === "image" && CARD_JPEG_EXTS.has(ext) && size > CARD_THUMB_MIN_BYTES;
    const needsFetch = !entry.broken && !entry.escaped && (
        entry.preview === "text" ||
        (entry.preview === "image" && (isJpegLarge || size <= CARD_RAW_MAX_BYTES))
    );
    if (!needsFetch) return;

    const enqueue = () => {
        if (gen !== cardPreviewGen || !previewEl.isConnected) return;
        cardPreviewQueue.push({ entry, previewEl, gen });
        _pumpCardPreviewQueue();
    };
    if (!cardPreviewObserver) {
        enqueue();
        return;
    }
    previewEl._tfbEnqueue = enqueue;
    cardPreviewObserver.observe(previewEl);
}

function renderCards(visible) {
    teardownCardPreviews();
    const gen = cardPreviewGen;
    el.cardGridView.innerHTML = "";
    if (!visible.length) {
        const empty = document.createElement("div");
        empty.className = "card-empty";
        empty.textContent = state.filterText ? "No matching files or folders." : "This folder is empty.";
        el.cardGridView.appendChild(empty);
        syncSelectAllState([]);
        renderFooter(visible);
        return;
    }

    if (typeof IntersectionObserver === "function") {
        cardPreviewObserver = new IntersectionObserver((entries) => {
            for (const io of entries) {
                if (!io.isIntersecting) continue;
                const node = io.target;
                cardPreviewObserver.unobserve(node);
                if (typeof node._tfbEnqueue === "function") {
                    const fn = node._tfbEnqueue;
                    node._tfbEnqueue = null;
                    fn();
                }
            }
        }, { root: el.tableWrap, rootMargin: "150px 0px" });
    }

    const indexMap = new Map();
    visible.forEach((entry, idx) => indexMap.set(entry.path, idx));
    const folders = visible.filter((e) => e.is_dir);
    const files = visible.filter((e) => !e.is_dir);

    const buildMoreBtn = (entry, card) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "row-btn card-more-btn";
        btn.textContent = "\u00b7\u00b7\u00b7";
        btn.setAttribute("aria-label", "Actions for " + entry.name);
        btn.setAttribute("aria-haspopup", "menu");
        btn.setAttribute("aria-expanded", "false");
        btn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            openRowMenu(entry, btn, card);
        });
        return btn;
    };

    const buildTitle = (entry) => {
        const titleBtn = document.createElement("a");
        titleBtn.className = "card-title-btn name-link";
        if (entry.broken) titleBtn.classList.add("broken");
        if (entry.escaped) titleBtn.classList.add("escaped");
        titleBtn.href = entry.is_dir ? entry.href : ("/_tfb/download" + entry.href);
        titleBtn.draggable = false;
        titleBtn.title = entry.symlink_target ? (entry.name + " -> " + entry.symlink_target) : entry.name;

        const icon = document.createElement("span");
        icon.className = "item-icon " + (entry.is_dir ? "icon-dir" : (entry.kind === "symlink" ? "icon-symlink" : "icon-file"));
        titleBtn.appendChild(icon);

        const nameSpan = document.createElement("span");
        nameSpan.className = "card-name";
        nameSpan.textContent = entry.name;
        titleBtn.appendChild(nameSpan);

        attachNameTooltip(titleBtn, {
            isTruncated: () => nameSpan.scrollWidth > nameSpan.clientWidth + 1,
            getText: () => entry.name,
            symlinkTarget: entry.symlink_target || "",
            symlinkClass: entry.broken ? "broken" : (entry.escaped ? "escaped" : ""),
        });
        return titleBtn;
    };

    if (folders.length) {
        const sec = document.createElement("section");
        const heading = document.createElement("h2");
        heading.className = "card-section-title";
        heading.textContent = "Folders";
        sec.appendChild(heading);
        const grid = document.createElement("div");
        grid.className = "folder-grid";

        for (const entry of folders) {
            const idx = indexMap.get(entry.path);
            const card = document.createElement("div");
            card.className = "folder-card";
            if (state.selected.has(entry.path)) card.classList.add("selected");
            if (state.focusedPath === entry.path) card.classList.add("focused");

            const cb = document.createElement("input");
            cb.type = "checkbox";
            cb.className = "card-check";
            cb.checked = state.selected.has(entry.path);
            cb.setAttribute("aria-label", "Select " + entry.name);

            card.appendChild(cb);
            card.appendChild(buildTitle(entry));
            card.appendChild(buildMoreBtn(entry, card));
            _bindItemInteractions(card, entry, idx, visible, cb);
            grid.appendChild(card);
        }
        sec.appendChild(grid);
        el.cardGridView.appendChild(sec);
    }

    if (files.length) {
        const sec = document.createElement("section");
        const heading = document.createElement("h2");
        heading.className = "card-section-title";
        heading.textContent = "Files";
        sec.appendChild(heading);
        const grid = document.createElement("div");
        grid.className = "file-grid";

        for (const entry of files) {
            const idx = indexMap.get(entry.path);
            const card = document.createElement("div");
            card.className = "file-card";
            if (state.selected.has(entry.path)) card.classList.add("selected");
            if (state.focusedPath === entry.path) card.classList.add("focused");

            const head = document.createElement("div");
            head.className = "card-head";
            const cb = document.createElement("input");
            cb.type = "checkbox";
            cb.className = "card-check";
            cb.checked = state.selected.has(entry.path);
            cb.setAttribute("aria-label", "Select " + entry.name);
            head.appendChild(cb);
            head.appendChild(buildTitle(entry));
            head.appendChild(buildMoreBtn(entry, card));
            card.appendChild(head);

            const preview = document.createElement("div");
            preview.className = "card-preview";
            const ext = entryExt(entry.name);
            const isLargeImg = entry.preview === "image" && !CARD_JPEG_EXTS.has(ext) && typeof entry.size === "number" && entry.size > CARD_RAW_MAX_BYTES;
            preview.appendChild(_buildCardIconWell(entry, isLargeImg ? (entry.size_human || "") : ""));
            card.appendChild(preview);
            _observeCardPreview(entry, preview, gen);

            const foot = document.createElement("div");
            foot.className = "card-foot";
            const left = document.createElement("span");
            left.textContent = entry.size_human || "";
            const right = document.createElement("span");
            if (state.searchEntries !== null) {
                right.textContent = entry.path.slice(0, Math.max(1, entry.path.lastIndexOf("/")));
            } else {
                right.textContent = entry.mtime_str || "";
            }
            foot.appendChild(left);
            foot.appendChild(right);
            card.appendChild(foot);

            _bindItemInteractions(card, entry, idx, visible, cb);
            grid.appendChild(card);
        }
        sec.appendChild(grid);
        el.cardGridView.appendChild(sec);
    }

    syncSelectAllState(visible);
    renderFooter(visible);
}

function renderTable() {
    hideNameTooltip();
    _syncViewChrome();
    renderSortIndicators();
    const visible = getVisibleEntries();
    if (state.focusedPath && !visible.some((e) => e.path === state.focusedPath)) {
        state.focusedPath = null;
    }

    if (state.viewMode === "card") {
        renderCards(visible);
        return;
    }

    teardownCardPreviews();
    el.tbody.innerHTML = "";

    if (!visible.length) {
        const tr = document.createElement("tr");
        const td = document.createElement("td");
        td.colSpan = 5;
        td.className = "empty";
        td.textContent = state.filterText
            ? "No matching files or folders."
            : "This folder is empty.";
        tr.appendChild(td);
        el.tbody.appendChild(tr);
        syncSelectAllState([]);
        renderFooter(visible);
        return;
    }

    const frag = document.createDocumentFragment();
    visible.forEach((entry, index) => {
        const tr = document.createElement("tr");
        if (state.selected.has(entry.path)) tr.classList.add("selected");
        if (state.focusedPath === entry.path) tr.classList.add("focused");

        // Checkbox
        const checkTd = document.createElement("td");
        checkTd.className = "check-cell";
        const cb = document.createElement("input");
        cb.type = "checkbox";
        cb.checked = state.selected.has(entry.path);
        cb.setAttribute("aria-label", "Select " + entry.name);
        checkTd.appendChild(cb);
        tr.appendChild(checkTd);

        // Name cell
        const nameTd = document.createElement("td");
        const nameWrap = document.createElement("div");
        nameWrap.className = "name-cell";

        const a = document.createElement("a");
        a.className = "name-link";
        if (entry.broken) a.classList.add("broken");
        if (entry.escaped) a.classList.add("escaped");
        a.href = entry.is_dir ? entry.href : ("/_tfb/download" + entry.href);
        a.draggable = false;
        a.title = entry.symlink_target ? (entry.name + " -> " + entry.symlink_target) : entry.name;

        const icon = document.createElement("span");
        icon.className = "item-icon " + (entry.is_dir ? "icon-dir" : (entry.kind === "symlink" ? "icon-symlink" : "icon-file"));
        a.appendChild(icon);

        const nameSpan = document.createElement("span");
        nameSpan.className = "entry-text";
        nameSpan.textContent = entry.name;
        a.appendChild(nameSpan);

        attachNameTooltip(a, {
            isTruncated: () => nameSpan.scrollWidth > nameSpan.clientWidth + 1,
            getText: () => entry.name,
            symlinkTarget: entry.symlink_target || "",
            symlinkClass: entry.broken ? "broken" : (entry.escaped ? "escaped" : ""),
        });

        nameWrap.appendChild(a);
        if (state.searchEntries !== null) {
            const sub = document.createElement("span");
            sub.className = "search-subpath";
            const parentDir = entry.path.slice(0, Math.max(1, entry.path.lastIndexOf("/")));
            sub.textContent = parentDir;
            nameWrap.appendChild(sub);
        }
        if (entry.kind === "symlink") {
            const pill = document.createElement("span");
            pill.className = "tag-pill" + (entry.broken ? " danger" : (entry.escaped ? " warn" : ""));
            pill.textContent = entry.broken ? "broken link" : (entry.escaped ? "outside root" : "link");
            nameWrap.appendChild(pill);
        }
        nameTd.appendChild(nameWrap);
        tr.appendChild(nameTd);

        // Size
        const sizeTd = document.createElement("td");
        sizeTd.textContent = entry.size_human || "";
        tr.appendChild(sizeTd);

        // Modified
        const modTd = document.createElement("td");
        modTd.textContent = entry.mtime_str || "";
        tr.appendChild(modTd);

        // Actions
        const actTd = document.createElement("td");
        actTd.className = "actions-cell";
        const actGroup = document.createElement("div");
        actGroup.className = "row-actions";

        if (!entry.broken && !entry.escaped) {
            const dl = document.createElement("a");
            dl.className = "row-btn";
            dl.href = entry.is_dir
                ? ("/_tfb/archive" + entry.href + "?format=zip")
                : ("/_tfb/download" + entry.href);
            dl.title = entry.is_dir ? "Download folder as ZIP" : "Download file";
            dl.textContent = entry.is_dir ? "ZIP" : "\u2193";
            actGroup.appendChild(dl);
        }

        const moreBtn = document.createElement("button");
        moreBtn.className = "row-btn";
        moreBtn.type = "button";
        moreBtn.textContent = "\u00b7\u00b7\u00b7";
        moreBtn.setAttribute("aria-label", "Actions for " + entry.name);
        moreBtn.setAttribute("aria-haspopup", "menu");
        moreBtn.setAttribute("aria-expanded", "false");
        moreBtn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            openRowMenu(entry, moreBtn, tr);
        });
        actGroup.appendChild(moreBtn);
        actTd.appendChild(actGroup);
        tr.appendChild(actTd);

        _bindItemInteractions(tr, entry, index, visible, cb);
        frag.appendChild(tr);
    });

    el.tbody.appendChild(frag);
    syncSelectAllState(visible);
    renderFooter(visible);
}

function initCardMarquee() {
    if (!el.tableWrap || !el.marqueeBox) return;
    let pointerId = null;
    let active = false;
    let startX = 0;
    let startY = 0;
    let lastClientX = 0;
    let lastClientY = 0;
    let additive = false;
    let preSelected = new Set();
    let preMeta = new Map();
    let rafId = 0;

    const finish = () => {
        if (pointerId === null) return;
        const wasActive = active;
        pointerId = null;
        active = false;
        if (rafId) {
            cancelAnimationFrame(rafId);
            rafId = 0;
        }
        el.marqueeBox.hidden = true;
        document.body.classList.remove("marquee-active");
        if (wasActive) {
            justFinishedMarquee = true;
            setTimeout(() => { justFinishedMarquee = false; }, 0);
        }
    };

    const updateMarquee = () => {
        rafId = 0;
        if (pointerId === null) return;
        const wrap = el.tableWrap;
        const wr = wrap.getBoundingClientRect();
        if (active) {
            if (lastClientY < wr.top + 28) wrap.scrollTop = Math.max(0, wrap.scrollTop - 12);
            else if (lastClientY > wr.bottom - 28) wrap.scrollTop = Math.min(wrap.scrollHeight, wrap.scrollTop + 12);
        }
        const curX = Math.max(0, Math.min(wrap.scrollWidth, lastClientX - wr.left + wrap.scrollLeft));
        const curY = Math.max(0, Math.min(wrap.scrollHeight, lastClientY - wr.top + wrap.scrollTop));
        if (!active) {
            if (Math.hypot(curX - startX, curY - startY) < 5) return;
            active = true;
            document.body.classList.add("marquee-active");
            el.marqueeBox.hidden = false;
        }

        const left = Math.min(startX, curX);
        const top = Math.min(startY, curY);
        const width = Math.abs(curX - startX);
        const height = Math.abs(curY - startY);
        el.marqueeBox.style.left = left + "px";
        el.marqueeBox.style.top = top + "px";
        el.marqueeBox.style.width = width + "px";
        el.marqueeBox.style.height = height + "px";

        const mLeft = left - wrap.scrollLeft + wr.left;
        const mRight = left + width - wrap.scrollLeft + wr.left;
        const mTop = top - wrap.scrollTop + wr.top;
        const mBottom = top + height - wrap.scrollTop + wr.top;

        const visible = getVisibleEntries();
        const byPath = new Map(visible.map((e) => [e.path, e]));
        const nextSel = additive ? new Set(preSelected) : new Set();
        const nextMeta = additive ? new Map(preMeta) : new Map();

        for (const card of el.cardGridView.querySelectorAll(".folder-card, .file-card")) {
            const r = card.getBoundingClientRect();
            const hit = r.right > mLeft && r.left < mRight && r.bottom > mTop && r.top < mBottom;
            const p = card.dataset.path;
            if (!p || !hit) continue;
            if (additive && preSelected.has(p)) {
                nextSel.delete(p);
                nextMeta.delete(p);
            } else {
                const item = byPath.get(p) || resolveEntry(p);
                if (item) {
                    nextSel.add(p);
                    nextMeta.set(p, item);
                }
            }
        }
        state.selected = nextSel;
        state.selectedMeta = nextMeta;
        syncSelectionDom(visible);

        if (lastClientY < wr.top + 28 || lastClientY > wr.bottom - 28) {
            rafId = requestAnimationFrame(updateMarquee);
        }
    };

    el.tableWrap.addEventListener("pointerdown", (ev) => {
        if (state.viewMode !== "card" || ev.pointerType !== "mouse" || ev.button !== 0) return;
        if (ev.target.closest(".folder-card, .file-card, .card-header-bar, button, a, input, .tfb-dropdown, #marquee-box")) return;
        const wr = el.tableWrap.getBoundingClientRect();
        if (ev.clientX - wr.left >= el.tableWrap.clientWidth || ev.clientY - wr.top >= el.tableWrap.clientHeight) return;

        pointerId = ev.pointerId;
        active = false;
        additive = ev.ctrlKey || ev.metaKey;
        preSelected = new Set(state.selected);
        preMeta = new Map(state.selectedMeta);
        startX = ev.clientX - wr.left + el.tableWrap.scrollLeft;
        startY = ev.clientY - wr.top + el.tableWrap.scrollTop;
        lastClientX = ev.clientX;
        lastClientY = ev.clientY;
    });
    window.addEventListener("pointermove", (ev) => {
        if (pointerId === null || ev.pointerId !== pointerId) return;
        lastClientX = ev.clientX;
        lastClientY = ev.clientY;
        if (!rafId) rafId = requestAnimationFrame(updateMarquee);
    });
    window.addEventListener("pointerup", (ev) => {
        if (ev.pointerId === pointerId) finish();
    });
    window.addEventListener("pointercancel", (ev) => {
        if (ev.pointerId === pointerId) finish();
    });
}

let footerBaseText = "";
let footerTotalCount = 0;
let scrollIndicatorRaf = 0;
let lastShellMetrics = "";

function scheduleScrollIndicatorUpdate() {
    if (!scrollIndicatorRaf) {
        scrollIndicatorRaf = requestAnimationFrame(() => {
            scrollIndicatorRaf = 0;
            updateTableScrollIndicators();
        });
    }
}

function updateTableScrollIndicators() {
    const shell = el.tableShell;
    const wrap = el.tableWrap;
    if (!shell || !wrap) return;
    const st = wrap.scrollTop;
    const ch = wrap.clientHeight;
    const sh = wrap.scrollHeight;
    const isCard = state.viewMode === "card";
    const theadH = isCard
        ? (el.cardHeaderBar ? Math.round(el.cardHeaderBar.getBoundingClientRect().height) : 39)
        : (el.fileTable.tHead ? Math.round(el.fileTable.tHead.getBoundingClientRect().height) : 0);
    const checkCell = isCard ? null : el.fileTable.querySelector("th.check-cell");
    const checkW = checkCell ? Math.round(checkCell.getBoundingClientRect().width) : 38;
    const vw = Math.max(0, wrap.offsetWidth - wrap.clientWidth);
    const hh = Math.max(0, wrap.offsetHeight - ch);
    const key = `${theadH}|${checkW}|${vw}|${hh}`;
    if (key !== lastShellMetrics) {
        lastShellMetrics = key;
        shell.style.setProperty("--thead-h", theadH + "px");
        shell.style.setProperty("--check-w", checkW + "px");
        shell.style.setProperty("--vscroll-w", vw + "px");
        shell.style.setProperty("--hscroll-h", hh + "px");
    }
    const canUp = st > 2;
    const canDown = st + ch < sh - 2;
    shell.classList.toggle("can-scroll-up", canUp);
    shell.classList.toggle("can-scroll-down", canDown);

    if (isCard && (canUp || canDown) && footerTotalCount > 0 && el.cardGridView) {
        const cards = el.cardGridView.querySelectorAll(".folder-card, .file-card");
        if (cards.length === footerTotalCount) {
            const wr = wrap.getBoundingClientRect();
            const topEdge = wr.top + theadH;
            const botEdge = wr.bottom;
            let firstIdx = -1;
            let lastIdx = -1;
            for (let i = 0; i < cards.length; i += 1) {
                const r = cards[i].getBoundingClientRect();
                const midY = r.top + r.height / 2;
                if (midY >= topEdge && firstIdx === -1) firstIdx = i;
                if (midY <= botEdge) lastIdx = i;
            }
            if (firstIdx < 0) firstIdx = 0;
            if (lastIdx < firstIdx) lastIdx = firstIdx;
            if (firstIdx > 0 || lastIdx < cards.length - 1) {
                const rangeText = `Showing ${firstIdx + 1}\u2013${lastIdx + 1} of ${footerBaseText}`;
                el.footerStats.textContent = rangeText;
                el.footerStats.title = rangeText;
                return;
            }
        }
    }
    const rows = isCard ? [] : el.tbody.rows;
    if (!isCard && (canUp || canDown) && footerTotalCount > 0 && rows.length === footerTotalCount) {
        const n = rows.length;
        const mid = (i) => rows[i].offsetTop + rows[i].offsetHeight / 2;
        const search = (lo, target, wantFirst) => {
            let hi = n - 1, ans = wantFirst ? hi : lo;
            while (lo <= hi) {
                const m = (lo + hi) >> 1;
                if (wantFirst ? mid(m) >= target : mid(m) <= target) {
                    ans = m;
                    if (wantFirst) hi = m - 1; else lo = m + 1;
                } else {
                    if (wantFirst) lo = m + 1; else hi = m - 1;
                }
            }
            return ans;
        };
        const firstIdx = search(0, st + theadH, true);
        const lastIdx = Math.max(firstIdx, search(firstIdx, st + ch, false));
        if (firstIdx > 0 || lastIdx < n - 1) {
            const rangeText = `Showing ${firstIdx + 1}\u2013${lastIdx + 1} of ${footerBaseText}`;
            el.footerStats.textContent = rangeText;
            el.footerStats.title = rangeText;
            return;
        }
    }
    if (footerBaseText) {
        el.footerStats.textContent = footerBaseText;
        el.footerStats.title = footerBaseText;
    }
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
    footerBaseText = text;
    footerTotalCount = visible.length;
    el.footerStats.textContent = text;
    el.footerStats.title = text;
    if (state.disk && state.disk.free_human) {
        const diskText = `Disk free: ${state.disk.free_human} / ${state.disk.total_human}`;
        el.footerDisk.textContent = diskText;
        el.footerDisk.title = diskText;
    }
    scheduleScrollIndicatorUpdate();
}

function updateBulkBar() {
    const count = state.selected.size;
    el.bulkBar.hidden = count === 0;
    el.tableShell.classList.toggle("has-selection", count > 0);
    if (!count) {
        state.bulkSingleFile = null;
        if (el.bulkDiffBtn) el.bulkDiffBtn.hidden = true;
        scheduleScrollIndicatorUpdate();
        return;
    }
    let dirCount = 0;
    let fileCount = 0;
    let fileBytes = 0;
    let unknownCount = 0;
    const regFiles = [];
    for (const p of state.selected) {
        const item = resolveEntry(p);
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
    el.bulkSummary.textContent = summary;
    el.bulkSummary.title = title;
    updateTableScrollIndicators();
}

function initResizableColumns() {
    const cols = Array.from(el.fileTable.querySelectorAll("col"));
    const headers = Array.from(el.fileTable.querySelectorAll("th"));
    const mins = headers.map((h) => Number(h.dataset.minWidth || 38));

    try {
        const saved = JSON.parse(localStorage.getItem(STORAGE_COLS) || "null");
        if (Array.isArray(saved) && saved.length === cols.length) {
            saved.forEach((w, i) => {
                if (typeof w === "number" && w >= mins[i]) cols[i].style.width = w + "px";
            });
        }
    } catch (_) {}

    for (const handle of el.fileTable.querySelectorAll(".column-resizer")) {
        handle.addEventListener("mousedown", (event) => {
            event.preventDefault();
            event.stopPropagation();
            const rects = headers.map((h) => h.getBoundingClientRect().width);
            cols.forEach((c, i) => { c.style.width = Math.max(mins[i], Math.round(rects[i])) + "px"; });

            const idx = headers.indexOf(handle.closest("th"));
            const nextIdx = idx + 1;
            if (idx < 0 || nextIdx >= cols.length) return;
            const startX = event.clientX;
            const startW = parseFloat(cols[idx].style.width);
            const nextStartW = parseFloat(cols[nextIdx].style.width);
            document.body.classList.add("resizing-columns");

            const onMove = (ev) => {
                const delta = ev.clientX - startX;
                const maxW = startW + nextStartW - mins[nextIdx];
                const nextW = Math.min(maxW, Math.max(mins[idx], startW + delta));
                cols[idx].style.width = nextW + "px";
                cols[nextIdx].style.width = (startW + nextStartW - nextW) + "px";
            };
            const onUp = () => {
                document.body.classList.remove("resizing-columns");
                window.removeEventListener("mousemove", onMove);
                window.removeEventListener("mouseup", onUp);
                try {
                    localStorage.setItem(STORAGE_COLS, JSON.stringify(cols.map((c) => Math.round(parseFloat(c.style.width) || 0))));
                } catch (_) {}
            };
            window.addEventListener("mousemove", onMove);
            window.addEventListener("mouseup", onUp);
        });
    }
}
