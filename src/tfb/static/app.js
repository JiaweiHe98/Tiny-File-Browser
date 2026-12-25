(function () {
    "use strict";

    const CLIENT_ID = Math.random().toString(36).slice(2, 10);
    const STORAGE_SORT = "tfb_sort_v2";
    const STORAGE_HIDDEN = "tfb_show_hidden_v2";
    const STORAGE_COLS = "tfb_col_widths_v2";
    const STORAGE_CONFLICT = "tfb_conflict_v2";
    const STORAGE_THEME = "tfb_theme_v2";

    const state = {
        info: { read_only: false, hostname: "", version: "" },
        currentPath: decodePath(window.location.pathname),
        parentPath: null,
        breadcrumbs: [],
        entries: [],
        disk: null,
        sortKey: "name",
        sortAsc: true,
        showHidden: false,
        conflictPolicy: "rename",
        filterText: "",
        recursiveSearch: false,
        searchEntries: null,
        searchTruncated: false,
        selected: new Set(),
        lastCheckedIndex: -1,
        activeUploads: [],
        uploadCanceled: false,
        previewEntry: null,
        previewRawText: "",
        previewTail: false,
        previewEditing: false,
        previewWrap: true,
        pathEditing: false,
    };

    try {
        const savedSort = JSON.parse(localStorage.getItem(STORAGE_SORT) || "null");
        if (savedSort && savedSort.key) {
            state.sortKey = savedSort.key;
            state.sortAsc = Boolean(savedSort.asc);
        }
        state.showHidden = localStorage.getItem(STORAGE_HIDDEN) === "1";
        const savedConflict = localStorage.getItem(STORAGE_CONFLICT);
        if (savedConflict === "rename" || savedConflict === "overwrite" || savedConflict === "skip") {
            state.conflictPolicy = savedConflict;
        }
    } catch (_) {}

    // DOM elements
    const el = {
        dropZone: document.getElementById("drop-zone"),
        hostBadge: document.getElementById("host-badge"),
        readonlyBadge: document.getElementById("readonly-badge"),
        refreshBtn: document.getElementById("refresh-btn"),
        themeBtn: document.getElementById("theme-btn"),
        helpBtn: document.getElementById("help-btn"),
        syncStatus: document.getElementById("sync-status"),
        addressBar: document.getElementById("address-bar"),
        backBtn: document.getElementById("back-btn"),
        pathRegion: document.getElementById("path-region"),
        breadcrumbs: document.getElementById("breadcrumbs"),
        pathEditForm: document.getElementById("path-edit-form"),
        pathEditInput: document.getElementById("path-edit-input"),
        copyPathBtn: document.getElementById("copy-path-btn"),
        downloadDirBtn: document.getElementById("download-dir-btn"),
        writeControls: document.getElementById("write-controls"),
        chooseFiles: document.getElementById("choose-files"),
        uploadMoreBtn: document.getElementById("upload-more-btn"),
        uploadMorePanel: document.getElementById("upload-more-panel"),
        chooseFolder: document.getElementById("choose-folder"),
        conflictDropdown: document.getElementById("conflict-dropdown"),
        conflictTrigger: document.getElementById("conflict-trigger"),
        conflictLabel: document.getElementById("conflict-label"),
        conflictPanel: document.getElementById("conflict-panel"),
        newFolderBtn: document.getElementById("new-folder-btn"),
        fileInput: document.getElementById("file-input"),
        folderInput: document.getElementById("folder-input"),
        filterInput: document.getElementById("filter-input"),
        recursiveToggle: document.getElementById("recursive-toggle"),
        hiddenToggle: document.getElementById("hidden-toggle"),
        bulkBar: document.getElementById("bulk-bar"),
        bulkSummary: document.getElementById("bulk-summary"),
        bulkZipBtn: document.getElementById("bulk-zip-btn"),
        bulkMoveBtn: document.getElementById("bulk-move-btn"),
        bulkCopyBtn: document.getElementById("bulk-copy-btn"),
        bulkDeleteBtn: document.getElementById("bulk-delete-btn"),
        bulkClearBtn: document.getElementById("bulk-clear-btn"),
        uploadStatus: document.getElementById("upload-status"),
        uploadLabel: document.getElementById("upload-label"),
        uploadSpeed: document.getElementById("upload-speed"),
        cancelUploadBtn: document.getElementById("cancel-upload-btn"),
        closeUploadStatus: document.getElementById("close-upload-status"),
        uploadProgress: document.getElementById("upload-progress"),
        uploadResults: document.getElementById("upload-results"),
        tableShell: document.getElementById("table-shell"),
        tableWrap: document.getElementById("table-wrap"),
        fileTable: document.getElementById("file-table"),
        selectAll: document.getElementById("select-all"),
        tbody: document.getElementById("file-tbody"),
        footerStats: document.getElementById("footer-stats"),
        footerDisk: document.getElementById("footer-disk"),
        rowMenu: document.getElementById("row-menu"),
        crumbMenu: document.getElementById("crumb-menu"),
        toastContainer: document.getElementById("toast-container"),
        previewDialog: document.getElementById("preview-dialog"),
        previewTitle: document.getElementById("preview-title"),
        previewMeta: document.getElementById("preview-meta"),
        previewHeadBtn: document.getElementById("preview-head-btn"),
        previewTailBtn: document.getElementById("preview-tail-btn"),
        previewWrapBtn: document.getElementById("preview-wrap-btn"),
        previewCopyBtn: document.getElementById("preview-copy-btn"),
        previewEditBtn: document.getElementById("preview-edit-btn"),
        previewSaveBtn: document.getElementById("preview-save-btn"),
        previewShaBtn: document.getElementById("preview-sha-btn"),
        previewDownloadLink: document.getElementById("preview-download-link"),
        previewCloseBtn: document.getElementById("preview-close-btn"),
        previewNotice: document.getElementById("preview-notice"),
        previewBody: document.getElementById("preview-body"),
        promptDialog: document.getElementById("prompt-dialog"),
        promptForm: document.getElementById("prompt-form"),
        promptTitle: document.getElementById("prompt-title"),
        promptLabel: document.getElementById("prompt-label"),
        promptInput: document.getElementById("prompt-input"),
        promptHint: document.getElementById("prompt-hint"),
        promptCancelBtn: document.getElementById("prompt-cancel-btn"),
        promptCancelX: document.getElementById("prompt-cancel-x"),
        helpDialog: document.getElementById("help-dialog"),
        helpCloseBtn: document.getElementById("help-close-btn"),
    };

    el.hiddenToggle.checked = state.showHidden;

    function decodePath(pathname) {
        try {
            const decoded = decodeURIComponent(pathname || "/");
            return decoded.startsWith("/") ? decoded : "/" + decoded;
        } catch (_) {
            return "/";
        }
    }

    function encodePathSegments(path) {
        if (!path || path === "/") return "/";
        return "/" + path.replace(/^\/+/, "").split("/").map(encodeURIComponent).join("/");
    }

    function humanSize(size) {
        if (size === null || size === undefined) return "";
        const units = ["B", "KB", "MB", "GB", "TB", "PB"];
        let value = Math.max(0, Number(size));
        for (const unit of units) {
            if (value < 1024 || unit === units[units.length - 1]) {
                return unit === "B" ? Math.round(value) + " " + unit : value.toFixed(1) + " " + unit;
            }
            value /= 1024;
        }
        return size + " B";
    }

    function formatEta(seconds) {
        if (!isFinite(seconds) || seconds < 0) return "";
        if (seconds < 60) return Math.ceil(seconds) + "s left";
        const mins = Math.floor(seconds / 60);
        const secs = Math.ceil(seconds % 60);
        return mins + "m " + secs + "s left";
    }

    function toast(message, kind = "") {
        const node = document.createElement("div");
        node.className = "toast" + (kind ? " " + kind : "");
        node.textContent = message;
        el.toastContainer.appendChild(node);
        setTimeout(() => node.remove(), 3400);
    }

    async function apiGet(url) {
        const resp = await fetch(url, { cache: "no-store", headers: { "X-TFB-Client": CLIENT_ID } });
        const data = await resp.json().catch(() => ({ ok: false, error: "HTTP " + resp.status }));
        if (!resp.ok || !data.ok) {
            throw new Error(data.error || ("Request failed (" + resp.status + ")"));
        }
        return data;
    }

    async function apiPost(url, bodyObj) {
        const resp = await fetch(url, {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "X-TFB-Action": "1",
                "X-TFB-Client": CLIENT_ID,
            },
            body: JSON.stringify(bodyObj),
        });
        const data = await resp.json().catch(() => ({ ok: false, error: "HTTP " + resp.status }));
        if (!resp.ok || !data.ok) {
            throw new Error(data.error || ("Request failed (" + resp.status + ")"));
        }
        return data;
    }

    function openPrompt({ title, label, value = "", hint = "", confirmText = "Confirm" }) {
        return new Promise((resolve) => {
            el.promptTitle.textContent = title;
            el.promptLabel.textContent = label;
            el.promptInput.value = value;
            el.promptHint.textContent = hint;
            el.promptHint.hidden = !hint;
            document.getElementById("prompt-submit-btn").textContent = confirmText;

            const cleanup = (result) => {
                el.promptForm.removeEventListener("submit", onSubmit);
                el.promptCancelBtn.removeEventListener("click", onCancel);
                el.promptCancelX.removeEventListener("click", onCancel);
                el.promptDialog.removeEventListener("cancel", onCancel);
                if (el.promptDialog.open) el.promptDialog.close();
                resolve(result);
            };
            const onSubmit = (event) => {
                event.preventDefault();
                cleanup(el.promptInput.value.trim());
            };
            const onCancel = (event) => {
                event.preventDefault();
                cleanup(null);
            };
            el.promptForm.addEventListener("submit", onSubmit);
            el.promptCancelBtn.addEventListener("click", onCancel);
            el.promptCancelX.addEventListener("click", onCancel);
            el.promptDialog.addEventListener("cancel", onCancel);
            el.promptDialog.showModal();
            el.promptInput.focus();
            el.promptInput.select();
        });
    }

    // ---- Server info & directory loading ----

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

    async function loadDirectory(path, { pushHistory = false, preserveScroll = false, includeInfo = false } = {}) {
        const scrollTop = preserveScroll ? el.tableWrap.scrollTop : 0;
        try {
            const qs = "/_tfb/api/list?path=" + encodeURIComponent(path) + (includeInfo ? "&include_info=1" : "");
            const data = await apiGet(qs);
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
                state.selected.clear();
                state.lastCheckedIndex = -1;
            } else {
                const valid = new Set(state.entries.map((e) => e.path));
                for (const p of Array.from(state.selected)) {
                    if (!valid.has(p)) state.selected.delete(p);
                }
            }

            if (pushHistory) {
                window.history.pushState({ path: state.currentPath }, "", encodePathSegments(state.currentPath));
            }
            document.title = (state.currentPath === "/" ? "/" : state.currentPath.split("/").pop()) + " — Tiny File Browser";
            renderHeader();
            renderTable();
            updateBulkBar();
            if (preserveScroll) {
                el.tableWrap.scrollTop = scrollTop;
            } else {
                el.tableWrap.scrollTop = 0;
            }
            scheduleScrollIndicatorUpdate();
            return data;
        } catch (err) {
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
        const wasSame = activeCrumbAnchor === anchor && !el.crumbMenu.hidden;
        if (wasSame) {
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
        let left = rect.left;
        if (left + menuW > window.innerWidth - 8) left = window.innerWidth - menuW - 8;
        left = Math.max(8, left);
        let top = rect.bottom + 5;
        if (top + menuH > window.innerHeight - 8) top = Math.max(8, rect.top - menuH - 5);
        el.crumbMenu.style.left = left + "px";
        el.crumbMenu.style.top = top + "px";
    }

    function buildCrumbNode(crumb, { isRoot, isCurrent }) {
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
            node.href = crumb.href;
            node.addEventListener("click", (ev) => {
                ev.preventDefault();
                ev.stopPropagation();
                closeCrumbMenu();
                loadDirectory(crumb.path, { pushHistory: true });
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

        for (let idx = startIdx; idx < crumbs.length; idx++) {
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
                arrow.textContent = state.sortAsc ? "▲" : "▼";
            } else {
                arrow.textContent = "";
            }
        }
    }

    function renderTable() {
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
            el.selectAll.checked = false;
            renderFooter(visible);
            return;
        }

        const frag = document.createDocumentFragment();
        visible.forEach((entry, index) => {
            const tr = document.createElement("tr");
            if (state.selected.has(entry.path)) tr.classList.add("selected");

            // Checkbox
            const checkTd = document.createElement("td");
            checkTd.className = "check-cell";
            const cb = document.createElement("input");
            cb.type = "checkbox";
            cb.checked = state.selected.has(entry.path);
            cb.setAttribute("aria-label", "Select " + entry.name);
            cb.addEventListener("click", (ev) => {
                if (ev.shiftKey && state.lastCheckedIndex >= 0) {
                    const start = Math.min(state.lastCheckedIndex, index);
                    const end = Math.max(state.lastCheckedIndex, index);
                    for (let i = start; i <= end; i += 1) {
                        if (cb.checked) state.selected.add(visible[i].path);
                        else state.selected.delete(visible[i].path);
                    }
                    renderTable();
                } else {
                    if (cb.checked) state.selected.add(entry.path);
                    else state.selected.delete(entry.path);
                    tr.classList.toggle("selected", cb.checked);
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
                dl.textContent = entry.is_dir ? "ZIP" : "↓";
                actGroup.appendChild(dl);
            }

            const moreBtn = document.createElement("button");
            moreBtn.className = "row-btn";
            moreBtn.type = "button";
            moreBtn.textContent = "···";
            moreBtn.setAttribute("aria-label", "Actions for " + entry.name);
            moreBtn.addEventListener("click", (ev) => {
                ev.stopPropagation();
                openRowMenu(entry, moreBtn);
            });
            actGroup.appendChild(moreBtn);
            actTd.appendChild(actGroup);
            tr.appendChild(actTd);

            frag.appendChild(tr);
        });

        el.tbody.appendChild(frag);
        const allSelected = visible.length > 0 && visible.every((e) => state.selected.has(e.path));
        el.selectAll.checked = allSelected;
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
        const vw = Math.max(0, wrap.offsetWidth - wrap.clientWidth);
        const hh = Math.max(0, wrap.offsetHeight - ch);
        const key = `${theadH}|${vw}|${hh}`;
        if (key !== lastShellMetrics) {
            lastShellMetrics = key;
            shell.style.setProperty("--thead-h", theadH + "px");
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
                el.footerStats.textContent = `Showing ${firstIdx + 1}\u2013${lastIdx + 1} of ${footerBaseText}`;
                return;
            }
        }
        if (footerBaseText) el.footerStats.textContent = footerBaseText;
    }

    function renderFooter(visible) {
        const dirs = visible.filter((e) => e.is_dir).length;
        const files = visible.length - dirs;
        const totalBytes = visible.reduce((sum, e) => sum + (e.size || 0), 0);
        let text = `${visible.length} item${visible.length === 1 ? "" : "s"} (${dirs} folder${dirs === 1 ? "" : "s"}, ${files} file${files === 1 ? "" : "s"}, ${humanSize(totalBytes)})`;
        if (state.searchTruncated) text += " — search truncated";
        footerBaseText = text;
        footerTotalCount = visible.length;
        el.footerStats.textContent = text;
        if (state.disk && state.disk.free_human) {
            el.footerDisk.textContent = `Disk free: ${state.disk.free_human} / ${state.disk.total_human}`;
        }
        scheduleScrollIndicatorUpdate();
    }

    function updateBulkBar() {
        const count = state.selected.size;
        el.bulkBar.hidden = count === 0;
        scheduleScrollIndicatorUpdate();
        if (!count) return;
        const byPath = new Map((state.searchEntries || state.entries).map((e) => [e.path, e]));
        let bytes = 0;
        for (const p of state.selected) {
            const item = byPath.get(p);
            if (item && item.size) bytes += item.size;
        }
        el.bulkSummary.textContent = `${count} selected` + (bytes > 0 ? ` (${humanSize(bytes)})` : "");
    }

    // ---- Floating Row Action Menu ----

    function closeRowMenu() {
        el.rowMenu.hidden = true;
        el.rowMenu.innerHTML = "";
    }

    function openRowMenu(entry, anchor) {
        closeAllDropdowns(el.rowMenu);
        el.rowMenu.innerHTML = "";
        const addButton = (label, onClick, className = "") => {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = "menu-item" + (className ? " " + className : "");
            btn.textContent = label;
            btn.addEventListener("click", () => {
                closeRowMenu();
                onClick();
            });
            el.rowMenu.appendChild(btn);
        };
        const addLink = (label, href) => {
            const a = document.createElement("a");
            a.className = "menu-item";
            a.href = href;
            a.textContent = label;
            a.addEventListener("click", closeRowMenu);
            el.rowMenu.appendChild(a);
        };
        const addSep = () => {
            const sep = document.createElement("div");
            sep.className = "menu-sep";
            el.rowMenu.appendChild(sep);
        };

        if (!entry.broken && !entry.escaped) {
            if (!entry.is_dir) {
                addButton("Preview", () => openPreview(entry));
                addLink("Download", "/_tfb/download" + entry.href);
                addButton("Copy curl command", () => copyCurlCommand(entry));
                addButton("SHA-256 checksum", () => showChecksum(entry));
            } else {
                addLink("Download ZIP", "/_tfb/archive" + entry.href + "?format=zip");
                addLink("Download TAR.GZ", "/_tfb/archive" + entry.href + "?format=tar&compress=1");
            }
        }

        if (!state.info.read_only) {
            if (el.rowMenu.children.length) addSep();
            addButton("Rename", () => renameEntry(entry));
            addButton("Move...", () => moveOrCopyEntries([entry.path], "move"));
            addButton("Copy...", () => moveOrCopyEntries([entry.path], "copy"));
            addSep();
            addButton("Delete", () => deleteEntries([entry.path], entry.name), "danger");
        }

        el.rowMenu.hidden = false;
        const rect = anchor.getBoundingClientRect();
        const menuW = Math.max(156, el.rowMenu.offsetWidth);
        const menuH = el.rowMenu.offsetHeight;
        let left = Math.max(8, Math.min(rect.right - menuW, window.innerWidth - menuW - 8));
        let top = rect.bottom + 4;
        if (top + menuH > window.innerHeight - 8) {
            top = Math.max(8, rect.top - menuH - 4);
        }
        el.rowMenu.style.left = left + "px";
        el.rowMenu.style.top = top + "px";
    }

    async function copyText(text, successMsg) {
        try {
            await navigator.clipboard.writeText(text);
            toast(successMsg, "ok");
        } catch (_) {
            window.prompt("Copy:", text);
        }
    }

    function copyCurlCommand(entry) {
        const url = window.location.origin + "/_tfb/download" + entry.href;
        const safeName = entry.name.replace(/'/g, "'\\''");
        copyText(`curl -fL -C - -o '${safeName}' '${url}'`, "Copied curl command");
    }

    async function showChecksum(entry) {
        toast("Computing SHA-256...");
        try {
            const data = await apiGet("/_tfb/api/checksum?path=" + encodeURIComponent(entry.path));
            await copyText(data.digest, "SHA-256 copied: " + data.digest.slice(0, 16) + "...");
        } catch (err) {
            toast(err.message, "error");
        }
    }

    // ---- File Mutations ----

    async function createFolder() {
        if (state.info.read_only) return;
        const name = await openPrompt({
            title: "New Folder",
            label: "Folder name:",
            confirmText: "Create",
        });
        if (!name) return;
        try {
            await apiPost("/_tfb/api/mkdir", { path: state.currentPath, name });
            toast("Created folder " + name, "ok");
            await loadDirectory(state.currentPath, { preserveScroll: true });
        } catch (err) {
            toast(err.message, "error");
        }
    }

    async function renameEntry(entry) {
        const newName = await openPrompt({
            title: "Rename",
            label: "New name:",
            value: entry.name,
            confirmText: "Rename",
        });
        if (!newName || newName === entry.name) return;
        try {
            await apiPost("/_tfb/api/rename", { path: entry.path, new_name: newName });
            toast("Renamed to " + newName, "ok");
            await loadDirectory(state.currentPath, { preserveScroll: true });
        } catch (err) {
            toast(err.message, "error");
        }
    }

    async function moveOrCopyEntries(paths, op) {
        const verb = op === "move" ? "Move" : "Copy";
        const dest = await openPrompt({
            title: `${verb} ${paths.length} item${paths.length === 1 ? "" : "s"}`,
            label: "Destination folder path (relative to root):",
            value: state.currentPath,
            hint: "Example: / or /subfolder",
            confirmText: verb,
        });
        if (!dest) return;
        try {
            const res = await apiPost("/_tfb/api/" + op, { sources: paths, destination: dest });
            state.selected.clear();
            toast(`${verb}d ${res.count} item${res.count === 1 ? "" : "s"}`, "ok");
            await loadDirectory(state.currentPath, { preserveScroll: true });
        } catch (err) {
            toast(err.message, "error");
        }
    }

    async function deleteEntries(paths, label) {
        const msg = paths.length === 1
            ? `Delete "${label}" permanently?`
            : `Delete ${paths.length} selected items permanently?`;
        if (!window.confirm(msg)) return;
        try {
            const res = await apiPost("/_tfb/api/delete", { paths });
            for (const p of paths) state.selected.delete(p);
            toast(`Deleted ${res.deleted} item${res.deleted === 1 ? "" : "s"}`, "ok");
            await loadDirectory(state.currentPath, { preserveScroll: true });
        } catch (err) {
            toast(err.message, "error");
        }
    }

    async function downloadBulkZip() {
        const paths = Array.from(state.selected);
        if (!paths.length) return;
        toast("Streaming ZIP archive...");
        try {
            const resp = await fetch("/_tfb/api/archive", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-TFB-Action": "1",
                    "X-TFB-Client": CLIENT_ID,
                },
                body: JSON.stringify({ paths, format: "zip", compress: false }),
            });
            if (!resp.ok) {
                const err = await resp.json().catch(() => ({}));
                throw new Error(err.error || "Archive download failed");
            }
            const blob = await resp.blob();
            const url = URL.createObjectURL(blob);
            const a = document.createElement("a");
            a.href = url;
            a.download = paths.length === 1 ? (paths[0].split("/").pop() + ".zip") : "selection.zip";
            document.body.appendChild(a);
            a.click();
            a.remove();
            setTimeout(() => URL.revokeObjectURL(url), 5000);
        } catch (err) {
            toast(err.message, "error");
        }
    }

    // ---- Quick Preview & Inline Text Editor ----

    function closePreview() {
        state.previewEntry = null;
        state.previewEditing = false;
        el.previewBody.innerHTML = "";
        if (el.previewDialog.open) el.previewDialog.close();
    }

    async function openPreview(entry) {
        state.previewEntry = entry;
        state.previewTail = false;
        state.previewEditing = false;

        el.previewTitle.textContent = entry.name;
        el.previewTitle.title = entry.name;
        const metaText = [entry.size_human, entry.mime].filter(Boolean).join(" · ");
        el.previewMeta.textContent = metaText;
        el.previewMeta.title = metaText;
        el.previewDownloadLink.href = "/_tfb/download" + entry.href;
        el.previewNotice.hidden = true;
        el.previewHeadBtn.hidden = true;
        el.previewTailBtn.hidden = true;
        el.previewWrapBtn.hidden = true;
        el.previewCopyBtn.hidden = true;
        el.previewEditBtn.hidden = true;
        el.previewSaveBtn.hidden = true;
        el.previewBody.innerHTML = "<p class='muted-meta'>Loading preview...</p>";

        if (!el.previewDialog.open) el.previewDialog.showModal();

        const rawUrl = "/_tfb/raw" + entry.href;
        if (entry.preview === "image") {
            el.previewBody.innerHTML = `<div class="preview-media-wrap"><img src="${rawUrl}" alt=""></div>`;
            return;
        }
        if (entry.preview === "video") {
            el.previewBody.innerHTML = `<div class="preview-media-wrap"><video controls autoplay src="${rawUrl}"></video></div>`;
            return;
        }
        if (entry.preview === "audio") {
            el.previewBody.innerHTML = `<div class="preview-media-wrap"><audio controls autoplay src="${rawUrl}"></audio></div>`;
            return;
        }
        if (entry.preview === "pdf") {
            el.previewBody.innerHTML = `<iframe class="preview-iframe" src="${rawUrl}"></iframe>`;
            return;
        }

        await loadTextPreview(entry, false);
    }

    async function loadTextPreview(entry, tail) {
        state.previewTail = tail;
        state.previewEditing = false;
        try {
            const data = await apiGet(
                "/_tfb/api/text?path=" + encodeURIComponent(entry.path) + "&tail=" + (tail ? "1" : "0")
            );
            if (data.binary) {
                el.previewNotice.hidden = false;
                el.previewNotice.textContent = "Binary file detected. Use Download instead.";
                el.previewBody.innerHTML = "";
                return;
            }
            state.previewRawText = data.content;
            el.previewWrapBtn.hidden = false;
            el.previewCopyBtn.hidden = false;
            el.previewEditBtn.hidden = !data.editable;
            el.previewSaveBtn.hidden = true;

            if (data.truncated) {
                el.previewHeadBtn.hidden = false;
                el.previewTailBtn.hidden = false;
                el.previewHeadBtn.classList.toggle("active", !tail);
                el.previewTailBtn.classList.toggle("active", tail);
                el.previewNotice.hidden = false;
                el.previewNotice.textContent = tail
                    ? `Showing last ${humanSize(state.info.max_preview_bytes || 524288)} of ${humanSize(data.size)}.`
                    : `Showing first ${humanSize(state.info.max_preview_bytes || 524288)} of ${humanSize(data.size)}.`;
            } else {
                el.previewHeadBtn.hidden = true;
                el.previewTailBtn.hidden = true;
                el.previewNotice.hidden = true;
            }
            renderTextPreviewContent();
        } catch (err) {
            el.previewBody.innerHTML = "";
            el.previewNotice.hidden = false;
            el.previewNotice.textContent = err.message;
        }
    }

    function renderTextPreviewContent() {
        el.previewWrapBtn.textContent = state.previewWrap ? "Wrap: On" : "Wrap: Off";
        el.previewWrapBtn.classList.toggle("active", state.previewWrap);
        el.previewBody.innerHTML = "";
        if (state.previewEditing) {
            const ta = document.createElement("textarea");
            ta.className = "preview-editor";
            ta.id = "preview-editor-textarea";
            ta.value = state.previewRawText;
            el.previewBody.appendChild(ta);
            ta.focus();
            el.previewEditBtn.hidden = true;
            el.previewSaveBtn.hidden = false;
        } else {
            const pre = document.createElement("pre");
            pre.className = "preview-code" + (state.previewWrap ? " wrap" : "");
            pre.textContent = state.previewRawText;
            el.previewBody.appendChild(pre);
            el.previewSaveBtn.hidden = true;
        }
    }

    async function saveTextPreview() {
        const entry = state.previewEntry;
        const ta = document.getElementById("preview-editor-textarea");
        if (!entry || !ta) return;
        try {
            await apiPost("/_tfb/api/save", { path: entry.path, content: ta.value });
            state.previewRawText = ta.value;
            state.previewEditing = false;
            el.previewEditBtn.hidden = false;
            renderTextPreviewContent();
            toast("Saved " + entry.name, "ok");
            await loadDirectory(state.currentPath, { preserveScroll: true });
        } catch (err) {
            toast(err.message, "error");
        }
    }

    // ---- Queued Atomic File & Folder Uploads ----

    function cleanRelativePath(path, fallback) {
        const raw = (path || fallback || "upload").replace(/\\/g, "/");
        const parts = raw.split("/").filter((part) => part && part !== "." && part !== "..");
        return parts.join("/") || fallback || "upload";
    }

    async function createEmptyDirs(emptyDirs) {
        if (!emptyDirs.length) return;
        const form = new FormData();
        form.append("empty_dirs", JSON.stringify(emptyDirs));
        await fetch(
            "/_tfb/api/upload?path=" + encodeURIComponent(state.currentPath),
            { method: "POST", headers: { "X-TFB-Action": "1", "X-TFB-Client": CLIENT_ID }, body: form }
        );
    }

    async function uploadQueue(files, emptyDirs = []) {
        if (state.info.read_only) {
            toast("Server is read-only", "error");
            return;
        }
        if (!files.length && !emptyDirs.length) return;

        state.uploadCanceled = false;
        state.activeUploads = [];
        const conflict = state.conflictPolicy || "rename";
        const targetDir = state.currentPath;
        const startedAt = Date.now();
        const totalBytes = files.reduce((sum, f) => sum + (f.size || 0), 0);
        const loadedByIdx = new Array(files.length).fill(0);

        el.uploadStatus.hidden = false;
        el.cancelUploadBtn.hidden = false;
        el.uploadProgress.value = 0;
        el.uploadResults.innerHTML = "";

        const rowEls = files.map((file) => {
            const rel = cleanRelativePath(file.relativePath || file.webkitRelativePath || file.name, file.name);
            const li = document.createElement("li");
            const left = document.createElement("span");
            left.textContent = rel;
            const right = document.createElement("span");
            right.textContent = "Queued";
            li.appendChild(left);
            li.appendChild(right);
            el.uploadResults.appendChild(li);
            return { rel, right };
        });

        const updateAggregate = () => {
            const loaded = loadedByIdx.reduce((a, b) => a + b, 0);
            const elapsed = Math.max((Date.now() - startedAt) / 1000, 0.001);
            const speed = loaded / elapsed;
            const pct = totalBytes > 0 ? Math.min(100, Math.round((loaded / totalBytes) * 100)) : 100;
            el.uploadProgress.value = pct;
            const eta = speed > 0 && totalBytes > loaded ? formatEta((totalBytes - loaded) / speed) : "";
            el.uploadLabel.textContent = `Uploading ${humanSize(loaded)} / ${humanSize(totalBytes)} (${pct}%)`;
            el.uploadSpeed.textContent = humanSize(speed) + "/s" + (eta ? " · " + eta : "");
        };

        if (emptyDirs.length) {
            try { await createEmptyDirs(emptyDirs); } catch (_) {}
        }

        let nextIndex = 0;
        let savedCount = 0;
        let skippedCount = 0;
        let failedCount = 0;

        const uploadOne = (idx) => new Promise((resolve) => {
            if (state.uploadCanceled) {
                rowEls[idx].right.textContent = "Canceled";
                resolve();
                return;
            }
            const file = files[idx];
            const rel = rowEls[idx].rel;
            rowEls[idx].right.textContent = "Uploading...";
            const xhr = new XMLHttpRequest();
            state.activeUploads.push(xhr);

            xhr.upload.addEventListener("progress", (ev) => {
                loadedByIdx[idx] = ev.loaded;
                updateAggregate();
            });
            xhr.addEventListener("load", () => {
                loadedByIdx[idx] = file.size || 0;
                updateAggregate();
                let data = {};
                try { data = JSON.parse(xhr.responseText || "{}"); } catch (_) {}
                if (xhr.status >= 200 && xhr.status < 300 && data.ok) {
                    if (data.skipped && data.skipped.length) {
                        skippedCount += 1;
                        rowEls[idx].right.textContent = "Skipped";
                        rowEls[idx].right.className = "status-skip";
                    } else {
                        savedCount += 1;
                        rowEls[idx].right.textContent = "Done";
                        rowEls[idx].right.className = "status-ok";
                    }
                } else {
                    failedCount += 1;
                    rowEls[idx].right.textContent = data.error || ("HTTP " + xhr.status);
                    rowEls[idx].right.className = "status-err";
                }
                resolve();
            });
            xhr.addEventListener("abort", () => {
                rowEls[idx].right.textContent = "Canceled";
                rowEls[idx].right.className = "status-skip";
                resolve();
            });
            xhr.addEventListener("error", () => {
                failedCount += 1;
                rowEls[idx].right.textContent = "Network error";
                rowEls[idx].right.className = "status-err";
                resolve();
            });

            const url = `/_tfb/api/upload?path=${encodeURIComponent(targetDir)}&conflict=${encodeURIComponent(conflict)}`;
            xhr.open("POST", url);
            xhr.setRequestHeader("Content-Type", "application/octet-stream");
            xhr.setRequestHeader("X-TFB-Filename", encodeURIComponent(rel));
            xhr.setRequestHeader("X-TFB-Action", "1");
            xhr.setRequestHeader("X-TFB-Client", CLIENT_ID);
            xhr.send(file);
        });

        const concurrency = Math.min(2, files.length);
        const workers = [];
        for (let w = 0; w < concurrency; w += 1) {
            workers.push((async () => {
                while (nextIndex < files.length && !state.uploadCanceled) {
                    const idx = nextIndex;
                    nextIndex += 1;
                    await uploadOne(idx);
                }
            })());
        }
        await Promise.all(workers);

        el.cancelUploadBtn.hidden = true;
        state.activeUploads = [];
        const elapsed = Math.max((Date.now() - startedAt) / 1000, 0.001);
        const avg = humanSize(totalBytes / elapsed) + "/s avg";
        if (state.uploadCanceled) {
            el.uploadLabel.textContent = `Upload canceled (${savedCount} saved)`;
        } else {
            const parts = [`${savedCount} uploaded`];
            if (skippedCount) parts.push(`${skippedCount} skipped`);
            if (failedCount) parts.push(`${failedCount} failed`);
            el.uploadLabel.textContent = parts.join(", ");
            el.uploadProgress.value = 100;
        }
        el.uploadSpeed.textContent = avg;
        await loadDirectory(state.currentPath, { preserveScroll: true });
    }

    function traverseEntry(entry, prefix, emptyDirs) {
        return new Promise((resolve) => {
            if (entry.isFile) {
                entry.file((file) => {
                    file.relativePath = cleanRelativePath(prefix + file.name, file.name);
                    resolve([file]);
                }, () => resolve([]));
                return;
            }
            if (entry.isDirectory) {
                const reader = entry.createReader();
                const all = [];
                let sawAnyChild = false;
                const readBatch = () => {
                    reader.readEntries(async (entries) => {
                        if (!entries.length) {
                            if (!sawAnyChild) {
                                emptyDirs.push(cleanRelativePath(prefix + entry.name, entry.name));
                            }
                            resolve(all);
                            return;
                        }
                        sawAnyChild = true;
                        for (const child of entries) {
                            const files = await traverseEntry(child, prefix + entry.name + "/", emptyDirs);
                            all.push(...files);
                        }
                        readBatch();
                    }, () => resolve(all));
                };
                readBatch();
                return;
            }
            resolve([]);
        });
    }

    async function collectDroppedItems(event) {
        const items = Array.from(event.dataTransfer.items || []);
        const emptyDirs = [];
        if (!items.length) return { files: Array.from(event.dataTransfer.files || []), emptyDirs };
        const files = [];
        for (const item of items) {
            const entry = item.webkitGetAsEntry ? item.webkitGetAsEntry() : null;
            if (entry) {
                files.push(...await traverseEntry(entry, "", emptyDirs));
            } else {
                const file = item.getAsFile && item.getAsFile();
                if (file) files.push(file);
            }
        }
        return { files, emptyDirs };
    }

    // ---- Resizable columns ----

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

    // ---- Scoped WebSocket Live Sync ----

    let reconnectTimer = null;
    function setSyncLive(isLive) {
        el.syncStatus.classList.toggle("live", isLive);
        el.syncStatus.classList.toggle("offline", !isLive);
        el.syncStatus.title = isLive ? "Live sync connected" : "Live sync offline";
        const label = el.syncStatus.querySelector(".sync-label");
        if (label) label.textContent = isLive ? "Live" : "Offline";
    }

    function connectWebSocket() {
        if (!("WebSocket" in window)) return;
        const scheme = window.location.protocol === "https:" ? "wss" : "ws";
        const sock = new WebSocket(scheme + "://" + window.location.host + "/_tfb/ws");
        sock.addEventListener("open", () => {
            setSyncLive(true);
            if (reconnectTimer) {
                clearTimeout(reconnectTimer);
                reconnectTimer = null;
            }
        });
        sock.addEventListener("message", (ev) => {
            let msg = {};
            try { msg = JSON.parse(ev.data || "{}"); } catch (_) { return; }
            if (msg.type === "changed") {
                if (msg.client_id && msg.client_id === CLIENT_ID) return;
                if (!msg.path || msg.path === state.currentPath || state.currentPath.startsWith(msg.path + "/")) {
                    loadDirectory(state.currentPath, { preserveScroll: true });
                }
            }
        });
        const schedule = () => {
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

    // ---- Unified Dropdown Controller ----

    function setDropdownOpen(trigger, panel, isOpen) {
        if (!trigger || !panel) return;
        panel.hidden = !isOpen;
        trigger.setAttribute("aria-expanded", isOpen ? "true" : "false");
    }

    function closeAllDropdowns(exceptPanel = null) {
        if (exceptPanel !== el.rowMenu) closeRowMenu();
        if (exceptPanel !== el.crumbMenu) closeCrumbMenu();
        if (exceptPanel !== el.uploadMorePanel) setDropdownOpen(el.uploadMoreBtn, el.uploadMorePanel, false);
        if (exceptPanel !== el.conflictPanel) setDropdownOpen(el.conflictTrigger, el.conflictPanel, false);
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
            if (ev.key === "ArrowDown" || ev.key === "Enter" || ev.key === " ") {
                if (panel.hidden && (ev.key === "ArrowDown")) {
                    ev.preventDefault();
                    closeAllDropdowns(panel);
                    setDropdownOpen(trigger, panel, true);
                    const first = items()[0];
                    if (first) first.focus();
                }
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

    // ---- Event Wiring ----

    el.backBtn.addEventListener("click", () => {
        if (state.parentPath !== null) loadDirectory(state.parentPath, { pushHistory: true });
    });
    if (el.copyPathBtn) {
        el.copyPathBtn.addEventListener("click", () => {
            const p = state.currentPath || "/";
            copyText(p, "Copied path: " + p);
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
    el.helpBtn.addEventListener("click", () => el.helpDialog.showModal());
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
        for (const xhr of state.activeUploads) {
            try { xhr.abort(); } catch (_) {}
        }
    });
    el.closeUploadStatus.addEventListener("click", () => {
        el.uploadStatus.hidden = true;
        el.uploadResults.innerHTML = "";
        el.uploadProgress.value = 0;
    });

    el.filterInput.addEventListener("input", () => {
        state.filterText = el.filterInput.value;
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
            try { localStorage.setItem(STORAGE_SORT, JSON.stringify({ key: state.sortKey, asc: state.sortAsc })); } catch (_) {}
            renderTable();
        });
    }

    el.selectAll.addEventListener("change", () => {
        const visible = getVisibleEntries();
        if (el.selectAll.checked) {
            for (const e of visible) state.selected.add(e.path);
        } else {
            for (const e of visible) state.selected.delete(e.path);
        }
        renderTable();
        updateBulkBar();
    });

    el.bulkZipBtn.addEventListener("click", downloadBulkZip);
    el.bulkMoveBtn.addEventListener("click", () => moveOrCopyEntries(Array.from(state.selected), "move"));
    el.bulkCopyBtn.addEventListener("click", () => moveOrCopyEntries(Array.from(state.selected), "copy"));
    el.bulkDeleteBtn.addEventListener("click", () => deleteEntries(Array.from(state.selected), "selected items"));
    el.bulkClearBtn.addEventListener("click", () => {
        state.selected.clear();
        renderTable();
        updateBulkBar();
    });

    // Preview controls
    el.previewCloseBtn.addEventListener("click", closePreview);
    el.previewHeadBtn.addEventListener("click", () => state.previewEntry && loadTextPreview(state.previewEntry, false));
    el.previewTailBtn.addEventListener("click", () => state.previewEntry && loadTextPreview(state.previewEntry, true));
    el.previewWrapBtn.addEventListener("click", () => {
        state.previewWrap = !state.previewWrap;
        if (!state.previewEditing) renderTextPreviewContent();
    });
    el.previewCopyBtn.addEventListener("click", () => copyText(state.previewRawText, "Copied preview content"));
    el.previewEditBtn.addEventListener("click", () => {
        state.previewEditing = true;
        renderTextPreviewContent();
    });
    el.previewSaveBtn.addEventListener("click", saveTextPreview);
    el.previewShaBtn.addEventListener("click", () => state.previewEntry && showChecksum(state.previewEntry));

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
                        const renamed = new File([file], `paste-${stamp}.${ext}`, { type: file.type });
                        files.push(renamed);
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

    // Global click & keyboard shortcuts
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
    el.tableWrap.addEventListener("scroll", () => {
        closeAllDropdowns();
        scheduleScrollIndicatorUpdate();
    }, { passive: true });
    window.addEventListener("resize", () => {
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
            if (!el.previewDialog.open && !el.promptDialog.open && !el.helpDialog.open) {
                ev.preventDefault();
                enterPathEditMode();
            }
            return;
        }
        if (ev.key === "Escape") {
            closeAllDropdowns();
            if (!el.previewDialog.open && !el.promptDialog.open && !el.helpDialog.open && state.selected.size) {
                state.selected.clear();
                renderTable();
                updateBulkBar();
            }
            return;
        }
        const tag = document.activeElement && document.activeElement.tagName;
        const inInput = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
        if (inInput || el.previewDialog.open || el.promptDialog.open || el.helpDialog.open) return;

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
            el.helpDialog.showModal();
        }
    });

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

    // Bootstrap
    initTheme();
    initDropdowns();
    initResizableColumns();
    loadDirectory(state.currentPath, { pushHistory: false, includeInfo: true }).then((data) => {
        if (!data || !data.info) {
            loadInfo();
        }
    });
    connectWebSocket();
}());
