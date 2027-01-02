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
            resetSearchState();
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

function resetSearchState() {
    state.searchEntries = null;
    state.searchTruncated = false;
    state.searchTruncationReason = null;
    state.searchResultLimit = 200;
}

function renderSearchTruncationBanner() {
    if (!el.searchTruncatedBanner || !el.searchTruncatedText) return;
    const active = Boolean(state.searchEntries !== null && state.searchTruncated);
    el.searchTruncatedBanner.hidden = !active;
    if (!active) {
        el.searchTruncatedBanner.dataset.reason = "";
        el.searchTruncatedText.textContent = "";
        if (el.searchRetryBtn) el.searchRetryBtn.hidden = true;
        return;
    }
    const reason = state.searchTruncationReason === "timeout" ? "timeout" : "limit";
    const limit = Number.isFinite(state.searchResultLimit) && state.searchResultLimit > 0
        ? state.searchResultLimit
        : 200;
    el.searchTruncatedBanner.dataset.reason = reason;
    if (reason === "timeout") {
        el.searchTruncatedText.textContent = "Search time limit reached. Some directories were not scanned.";
        if (el.searchRetryBtn) el.searchRetryBtn.hidden = false;
    } else {
        el.searchTruncatedText.textContent = `Showing first ${limit} matches. Additional results may exist. Refine your search.`;
        if (el.searchRetryBtn) el.searchRetryBtn.hidden = true;
    }
}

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
            resetSearchState();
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
        resetSearchState();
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
        state.searchTruncationReason = data.truncation_reason || (state.searchTruncated ? "limit" : null);
        state.searchResultLimit = typeof data.result_limit === "number" && data.result_limit > 0
            ? data.result_limit
            : 200;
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
const CARD_THUMB_MIN_BYTES = 128 * 1024;
const CARD_RAW_MAX_BYTES = 5 * 1024 * 1024;
const CARD_PREVIEW_CONCURRENCY = 4;

const FILE_SPECIAL_NAMES = {
    dockerfile: "code",
    containerfile: "code",
    makefile: "code",
    gnumakefile: "code",
    justfile: "code",
    "cmakelists.txt": "code",
    jenkinsfile: "code",
    vagrantfile: "code",
    procfile: "code",
    rakefile: "code",
    gemfile: "code",
    taskfile: "code",
    brewfile: "code",
    caddyfile: "code",
    readme: "doc",
    license: "doc",
    licence: "doc",
    changelog: "doc",
    authors: "doc",
    notice: "doc",
    copying: "doc",
    contributing: "doc",
    ".gitignore": "config",
    ".gitattributes": "config",
    ".gitmodules": "config",
    ".gitconfig": "config",
    ".dockerignore": "config",
    ".editorconfig": "config",
    ".npmrc": "config",
    ".yarnrc": "config",
    ".nvmrc": "config",
    ".eslintrc": "config",
    ".eslintignore": "config",
    ".prettierrc": "config",
    ".prettierignore": "config",
    ".babelrc": "config",
    ".bashrc": "config",
    ".zshrc": "config",
    ".profile": "config",
    ".bash_profile": "config",
    ".zprofile": "config",
    ".htaccess": "config",
    ".htpasswd": "config",
    ".env": "config",
    ".clang-format": "config",
    ".flake8": "config",
    ".pylintrc": "config",
    ".mailmap": "config",
    ".vimrc": "config",
    ".browserslistrc": "config",
    ".stylelintrc": "config",
};
const FILE_SPECIAL_BADGES = {
    dockerfile: "DOCKER",
    containerfile: "DOCKER",
    ".dockerignore": "DOCKER",
    makefile: "MAKE",
    gnumakefile: "MAKE",
    justfile: "JUST",
    "cmakelists.txt": "CMAKE",
    jenkinsfile: "JENKINS",
    vagrantfile: "VAGRANT",
    procfile: "PROC",
    rakefile: "RAKE",
    gemfile: "GEM",
    taskfile: "TASK",
    brewfile: "BREW",
    caddyfile: "CADDY",
    readme: "README",
    license: "LICENSE",
    licence: "LICENSE",
    changelog: "LOG",
    authors: "AUTHORS",
    notice: "NOTICE",
    copying: "COPY",
    contributing: "DOC",
    ".gitignore": "GIT",
    ".gitattributes": "GIT",
    ".gitmodules": "GIT",
    ".gitconfig": "GIT",
    ".editorconfig": "CONFIG",
    ".env": "ENV",
};
const FILE_COMPOUND_EXTS = [
    [".tar.gz", "archive", "TAR.GZ"],
    [".tar.bz2", "archive", "TAR.BZ2"],
    [".tar.xz", "archive", "TAR.XZ"],
    [".tar.zst", "archive", "TAR.ZST"],
    [".tar.lz", "archive", "TAR.LZ"],
    [".tar.lz4", "archive", "TAR.LZ4"],
    [".d.ts", "code", "D.TS"],
    [".d.mts", "code", "D.MTS"],
    [".d.cts", "code", "D.CTS"],
    [".min.js", "code", "MIN.JS"],
    [".min.css", "code", "MIN.CSS"],
    [".spec.ts", "code", "SPEC.TS"],
    [".test.ts", "code", "TEST.TS"],
    [".spec.js", "code", "SPEC.JS"],
    [".test.js", "code", "TEST.JS"],
    [".spec.tsx", "code", "TSX"],
    [".test.tsx", "code", "TSX"],
    [".spec.jsx", "code", "JSX"],
    [".test.jsx", "code", "JSX"],
];
const FILE_EXT_TYPES = {
    ".pdf": "pdf",
    ".doc": "doc", ".docx": "doc", ".odt": "doc", ".rtf": "doc", ".pages": "doc", ".epub": "doc", ".txt": "doc",
    ".md": "doc", ".markdown": "doc", ".rst": "doc", ".adoc": "doc", ".org": "doc",
    ".tex": "doc", ".bib": "doc", ".log": "doc", ".srt": "doc", ".vtt": "doc",
    ".xls": "sheet", ".xlsx": "sheet", ".ods": "sheet", ".numbers": "sheet", ".csv": "sheet", ".tsv": "sheet",
    ".ppt": "slide", ".pptx": "slide", ".odp": "slide", ".keynote": "slide",
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image", ".webp": "image",
    ".svg": "image", ".bmp": "image", ".ico": "image", ".avif": "image", ".jxl": "image", ".tif": "image",
    ".tiff": "image", ".heic": "image", ".heif": "image", ".raw": "image", ".dng": "image", ".arw": "image", ".cr2": "image",
    ".nef": "image", ".psd": "image", ".ai": "image", ".eps": "image",
    ".mp4": "video", ".mkv": "video", ".mov": "video", ".avi": "video", ".webm": "video",
    ".flv": "video", ".wmv": "video", ".m4v": "video", ".mpg": "video", ".mpeg": "video", ".m2ts": "video",
    ".3gp": "video", ".ogv": "video",
    ".mp3": "audio", ".wav": "audio", ".flac": "audio", ".ogg": "audio", ".oga": "audio",
    ".opus": "audio", ".m4a": "audio", ".aac": "audio", ".wma": "audio", ".aiff": "audio",
    ".aif": "audio", ".mid": "audio", ".midi": "audio", ".m3u": "audio", ".m3u8": "audio",
    ".zip": "archive", ".rar": "archive", ".7z": "archive", ".tar": "archive", ".gz": "archive",
    ".tgz": "archive", ".bz2": "archive", ".tbz2": "archive", ".xz": "archive", ".txz": "archive",
    ".zst": "archive", ".tzst": "archive", ".lz": "archive", ".lz4": "archive", ".cab": "archive", ".arj": "archive",
    ".py": "code", ".pyi": "code", ".pyw": "code", ".js": "code", ".mjs": "code", ".cjs": "code", ".cts": "code",
    ".jsx": "code", ".tsx": "code", ".html": "code", ".htm": "code", ".css": "code",
    ".scss": "code", ".sass": "code", ".less": "code", ".vue": "code", ".svelte": "code",
    ".astro": "code", ".sh": "code", ".bash": "code", ".zsh": "code", ".fish": "code",
    ".ps1": "code", ".bat": "code", ".cmd": "code", ".c": "code", ".h": "code", ".cc": "code",
    ".cpp": "code", ".cxx": "code", ".hpp": "code", ".hh": "code", ".rs": "code", ".go": "code",
    ".java": "code", ".kt": "code", ".kts": "code", ".swift": "code", ".rb": "code",
    ".php": "code", ".pl": "code", ".pm": "code", ".lua": "code", ".r": "code",
    ".graphql": "code", ".gql": "code", ".proto": "code", ".cs": "code", ".fs": "code",
    ".vb": "code", ".scala": "code", ".groovy": "code", ".gradle": "code", ".dart": "code",
    ".zig": "code", ".nim": "code", ".ex": "code", ".exs": "code", ".erl": "code",
    ".hrl": "code", ".clj": "code", ".cljs": "code", ".hs": "code", ".ml": "code",
    ".mli": "code", ".cmake": "code", ".mk": "code", ".diff": "code", ".patch": "code",
    ".jl": "code", ".m": "code", ".mm": "code", ".asm": "code", ".s": "code",
    ".sol": "code", ".dockerfile": "code", ".ipynb": "code",
    ".json": "config", ".jsonl": "config", ".jsonc": "config", ".yaml": "config", ".yml": "config",
    ".toml": "config", ".ini": "config", ".cfg": "config", ".conf": "config", ".xml": "config",
    ".env": "config", ".properties": "config", ".tf": "config", ".tfvars": "config", ".hcl": "config",
    ".nix": "config", ".service": "config", ".timer": "config", ".socket": "config", ".target": "config",
    ".mount": "config", ".rules": "config", ".nginx": "config", ".pem": "config", ".crt": "config",
    ".cer": "config", ".csr": "config", ".key": "config", ".pub": "config", ".asc": "config",
    ".ovpn": "config", ".lock": "config", ".mod": "config", ".sum": "config",
    ".editorconfig": "config", ".gitignore": "config", ".gitattributes": "config",
    ".dockerignore": "config", ".npmrc": "config", ".yarnrc": "config", ".nvmrc": "config",
    ".htaccess": "config", ".htpasswd": "config",
    ".sql": "db", ".sqlite": "db", ".sqlite3": "db", ".db": "db", ".db3": "db",
    ".mdb": "db", ".accdb": "db", ".duckdb": "db", ".rdb": "db", ".bson": "db", ".parquet": "db",
    ".ttf": "font", ".otf": "font", ".woff": "font", ".woff2": "font",
    ".bin": "binary", ".exe": "binary", ".dll": "binary", ".so": "binary", ".dylib": "binary",
    ".wasm": "binary", ".iso": "binary", ".img": "binary", ".dmg": "binary", ".deb": "binary",
    ".rpm": "binary", ".apk": "binary", ".msi": "binary", ".pkg": "binary", ".appimage": "binary",
    ".whl": "binary", ".jar": "binary", ".war": "binary", ".ear": "binary", ".pyc": "binary",
    ".pyo": "binary", ".class": "binary", ".o": "binary", ".a": "binary", ".lib": "binary",
    ".pt": "binary", ".pth": "binary", ".onnx": "binary", ".gguf": "binary", ".safetensors": "binary",
    ".der": "binary", ".p12": "binary", ".pfx": "binary",
};
const FILE_TYPE_ICONS = {
    dir: { d: "M1.75 4.25A1.25 1.25 0 0 1 3 3h3l1.35 1.5H13a1.25 1.25 0 0 1 1.25 1.25v6A1.25 1.25 0 0 1 13 13H3a1.25 1.25 0 0 1-1.25-1.25v-7.5Z", fill: "currentColor", fillOpacity: "0.18" },
    symlink: { d: "M6.6 9.4l2.8-2.8M5.8 11.2l-1.1 1.1a2.1 2.1 0 0 1-3-3l1.9-1.9a2.1 2.1 0 0 1 3 0M10.2 4.8l1.1-1.1a2.1 2.1 0 1 1 3 3l-1.9 1.9a2.1 2.1 0 0 1-3 0" },
    pdf: { d: "M3.5 2.5A1 1 0 0 1 4.5 1.5h5L13 5v8.5a1 1 0 0 1-1 1h-7.5a1 1 0 0 1-1-1v-11ZM9.5 1.5V5H13M3.5 8.25h9.5M3.5 11.5h9.5M5.5 9.88h5" },
    doc: { d: "M3.5 2.5A1 1 0 0 1 4.5 1.5h5L13 5v8.5a1 1 0 0 1-1 1h-7.5a1 1 0 0 1-1-1v-11ZM9.5 1.5V5H13M5.75 7.5h4.5M5.75 9.75h4.5M5.75 12h3" },
    sheet: { d: "M2.5 3.5a1 1 0 0 1 1-1h9a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1h-9a1 1 0 0 1-1-1v-9ZM2.5 6.5h11M2.5 10h11M6.5 2.5v11" },
    slide: { d: "M2.5 3.5a1 1 0 0 1 1-1h9a1 1 0 0 1 1 1v6.5a1 1 0 0 1-1 1h-9a1 1 0 0 1-1-1v-6.5ZM8 11v2.5M5.25 13.5h5.5M5.5 8l2-2 1.5 1.25 1.75-2" },
    image: { d: "M2.5 3.5a1 1 0 0 1 1-1h9a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1h-9a1 1 0 0 1-1-1v-9ZM4 11.5l2.5-2.75 2 2 1.75-2.25 2.25 3M5.75 6a.75.75 0 1 0 1.5 0 .75.75 0 1 0-1.5 0" },
    video: { d: "M2 4a1 1 0 0 1 1-1h6.75a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V4ZM10.75 6.4l3.25-2v7.2l-3.25-2" },
    audio: { d: "M6.5 11.75V4l6.5-1.5v7.75M6.5 11.75a1.75 1.75 0 1 1-3.5 0 1.75 1.75 0 0 1 3.5 0ZM13 10.25a1.75 1.75 0 1 1-3.5 0 1.75 1.75 0 0 1 3.5 0Z" },
    archive: { d: "M2.25 3.25h11.5v2.75H2.25V3.25ZM3.25 6v6.5a1 1 0 0 0 1 1h7.5a1 1 0 0 0 1-1V6M6.5 9h3" },
    code: { d: "M5.5 4.5L2 8l3.5 3.5M10.5 4.5L14 8l-3.5 3.5M9 3L7 13" },
    config: { d: "M2.25 4h3.5M8.25 4h5.5M7 5.25a1.25 1.25 0 1 0 0-2.5 1.25 1.25 0 0 0 0 2.5ZM2.25 8h7M11.75 8h2M10.5 9.25a1.25 1.25 0 1 0 0-2.5 1.25 1.25 0 0 0 0 2.5ZM2.25 12h2M6.75 12h7M5.5 13.25a1.25 1.25 0 1 0 0-2.5 1.25 1.25 0 0 0 0 2.5Z" },
    db: { d: "M12.5 4.25c0 1.1-2 2-4.5 2s-4.5-.9-4.5-2 2-2 4.5-2 4.5.9 4.5 2ZM3.5 4.25v7.5c0 1.1 2 2 4.5 2s4.5-.9 4.5-2v-7.5M3.5 8c0 1.1 2 2 4.5 2s4.5-.9 4.5-2" },
    font: { d: "M3.25 13.25L8 2.5l4.75 10.75M4.85 9.75h6.3M2 13.25h2.75M11.25 13.25H14" },
    binary: { d: "M4.75 4.75h6.5v6.5h-6.5v-6.5ZM6.5 2v2.75M9.5 2v2.75M6.5 11.25V14M9.5 11.25V14M2 6.5h2.75M2 9.5h2.75M11.25 6.5H14M11.25 9.5H14" },
    file: { d: "M3.5 2.5A1 1 0 0 1 4.5 1.5h5L13 5v8.5a1 1 0 0 1-1 1h-7.5a1 1 0 0 1-1-1v-11ZM9.5 1.5V5H13" },
};
const _hasOwn = Object.prototype.hasOwnProperty;
for (const _map of [FILE_SPECIAL_NAMES, FILE_SPECIAL_BADGES, FILE_EXT_TYPES, FILE_TYPE_ICONS]) {
    Object.setPrototypeOf(_map, null);
}

function resolveFileType(entry) {
    if (!entry) return "file";
    if (entry.is_dir || entry.kind === "dir") return "dir";
    if (entry.kind === "symlink") return "symlink";
    const lower = String(entry.name || "").toLowerCase();
    if (_hasOwn.call(FILE_SPECIAL_NAMES, lower)) return FILE_SPECIAL_NAMES[lower];
    if (lower.startsWith(".env.")) return "config";
    if (lower.startsWith("dockerfile.") || lower.startsWith("containerfile.")) return "code";
    for (const [suffix, type] of FILE_COMPOUND_EXTS) {
        if (lower.endsWith(suffix)) return type;
    }
    const ext = entryExt(lower);
    if (ext === ".ts" || ext === ".mts") {
        return entry.preview === "video" ? "video" : "code";
    }
    if (ext && _hasOwn.call(FILE_EXT_TYPES, ext)) return FILE_EXT_TYPES[ext];
    const p = entry.preview;
    if (p === "pdf" || p === "image" || p === "video" || p === "audio") return p;
    const mime = String(entry.mime || "").toLowerCase();
    if (mime === "application/pdf") return "pdf";
    if (mime.startsWith("image/")) return "image";
    if (mime.startsWith("video/")) return "video";
    if (mime.startsWith("audio/")) return "audio";
    return "file";
}

function getFileTypeBadge(entry, type = resolveFileType(entry)) {
    if (type === "symlink") return "LINK";
    if (type === "dir") return "DIR";
    const lower = String((entry && entry.name) || "").toLowerCase();
    if (_hasOwn.call(FILE_SPECIAL_BADGES, lower)) return FILE_SPECIAL_BADGES[lower];
    if (lower.startsWith(".env.")) return "ENV";
    if (lower.startsWith("dockerfile.") || lower.startsWith("containerfile.")) return "DOCKER";
    for (const [suffix, , badge] of FILE_COMPOUND_EXTS) {
        if (lower.endsWith(suffix)) return badge;
    }
    const ext = entryExt(lower);
    if (ext.length > 1) return ext.slice(1).toUpperCase().slice(0, 8);
    return "FILE";
}

function createFileTypeSvg(type, svgClass = "entry-icon-svg", strokeWidth = "1.35") {
    const spec = _hasOwn.call(FILE_TYPE_ICONS, type) ? FILE_TYPE_ICONS[type] : FILE_TYPE_ICONS.file;
    const svgNS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(svgNS, "svg");
    svg.setAttribute("viewBox", "0 0 16 16");
    svg.setAttribute("class", svgClass);
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", strokeWidth);
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(svgNS, "path");
    path.setAttribute("d", spec.d);
    if (spec.fill) path.setAttribute("fill", spec.fill);
    if (spec.fillOpacity) path.setAttribute("fill-opacity", spec.fillOpacity);
    svg.appendChild(path);
    return svg;
}

function createEntryIcon(entry) {
    const type = resolveFileType(entry);
    const span = document.createElement("span");
    const kindCls = type === "dir"
        ? "icon-dir"
        : (type === "symlink" ? "icon-symlink" : ("icon-file is-" + type));
    span.className = "item-icon " + kindCls;
    span.dataset.fileType = type;
    span.setAttribute("aria-hidden", "true");
    span.appendChild(createFileTypeSvg(type));
    return span;
}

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
    renderSearchTruncationBanner();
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
    let text;
    if (state.searchEntries !== null && state.searchTruncated) {
        const countLabel = `${visible.length}+ match${visible.length === 1 ? "" : "es"}`;
        text = parts.length
            ? `${countLabel} (partial: ${parts.join(", ")}) \u2014 search truncated`
            : `${countLabel} (partial) \u2014 search truncated`;
    } else {
        text = parts.length
            ? `${visible.length} item${visible.length === 1 ? "" : "s"} (${parts.join(", ")})`
            : "0 items";
    }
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

