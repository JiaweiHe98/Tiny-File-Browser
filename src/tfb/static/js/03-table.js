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
    el.selectAll.checked = items.length > 0 && selectedVisible === items.length;
    el.selectAll.indeterminate = selectedVisible > 0 && selectedVisible < items.length;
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

function renderHeader() {
    el.backBtn.disabled = state.parentPath === null;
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
}

function renderTable() {
    hideNameTooltip();
    renderSortIndicators();
    const visible = getVisibleEntries();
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

        // Right-click context menu on data rows (Shift+Right-Click keeps native browser menu).
        tr.addEventListener("contextmenu", (ev) => {
            if (ev.shiftKey) return;
            ev.preventDefault();
            ev.stopPropagation();
            hideNameTooltip();
            if (state.selected.size >= 2 && state.selected.has(entry.path)) {
                openBulkContextMenu({ x: ev.clientX, y: ev.clientY }, tr);
            } else {
                openRowMenu(entry, { x: ev.clientX, y: ev.clientY }, tr);
            }
        });

        // Checkbox
        const checkTd = document.createElement("td");
        checkTd.className = "check-cell";
        const cb = document.createElement("input");
        cb.type = "checkbox";
        cb.checked = state.selected.has(entry.path);
        cb.setAttribute("aria-label", "Select " + entry.name);
        cb.addEventListener("click", (ev) => {
            if (ev.shiftKey && state.lastCheckedIndex >= 0 && visible.length) {
                const last = Math.min(visible.length - 1, Math.max(0, state.lastCheckedIndex));
                const start = Math.min(last, index);
                const end = Math.max(last, index);
                for (let i = start; i <= end; i += 1) {
                    if (cb.checked) selectEntry(visible[i]);
                    else deselectPath(visible[i].path);
                }
                renderTable();
            } else {
                if (cb.checked) selectEntry(entry);
                else deselectPath(entry.path);
                tr.classList.toggle("selected", cb.checked);
                syncSelectAllState(visible);
            }
            state.lastCheckedIndex = index;
            updateBulkBar();
        });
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

        a.addEventListener("click", (ev) => {
            if (entry.broken || entry.escaped) {
                ev.preventDefault();
                toast(entry.broken ? "Broken symlink: " + entry.symlink_target : "Symlink points outside root", "error");
                return;
            }
            if (entry.is_dir) {
                ev.preventDefault();
                loadDirectory(entry.path, { pushHistory: true });
                return;
            }
            if (entry.preview) {
                ev.preventDefault();
                openPreview(entry);
            }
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

        frag.appendChild(tr);
    });

    el.tbody.appendChild(frag);
    syncSelectAllState(visible);
    renderFooter(visible);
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
    const theadH = el.fileTable.tHead ? Math.round(el.fileTable.tHead.getBoundingClientRect().height) : 0;
    const checkCell = el.fileTable.querySelector("th.check-cell");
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

    const rows = el.tbody.rows;
    if ((canUp || canDown) && footerTotalCount > 0 && rows.length === footerTotalCount) {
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
        scheduleScrollIndicatorUpdate();
        return;
    }
    let dirCount = 0;
    let fileCount = 0;
    let fileBytes = 0;
    let unknownCount = 0;
    for (const p of state.selected) {
        const item = resolveEntry(p);
        if (item && item.is_dir) dirCount += 1;
        else if (item && typeof item.size === "number" && Number.isFinite(item.size)) {
            fileCount += 1;
            fileBytes += item.size;
        } else {
            unknownCount += 1;
        }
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
