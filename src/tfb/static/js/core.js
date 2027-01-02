const CLIENT_ID = Math.random().toString(36).slice(2, 10);
const STORAGE_SORT = "tfb_sort_v2";
const STORAGE_HIDDEN = "tfb_show_hidden_v2";
const STORAGE_COLS = "tfb_col_widths_v2";
const STORAGE_CONFLICT = "tfb_conflict_v2";
const STORAGE_THEME = "tfb_theme_v2";
const STORAGE_VIEW = "tfb_view_v2";
const STORAGE_EXIF_PIN = "tfb_exif_pin_v2";
const STORAGE_PREFS = "tfb_prefs_v1";

const lsGet = (k) => { try { return localStorage.getItem(k); } catch (_) { return null; } };
const lsSet = (k, v) => { try { localStorage.setItem(k, v); } catch (_) {} };
const ALPHA_IMAGE_EXTS = new Set([".png", ".svg", ".webp", ".gif", ".ico", ".avif"]);
const CHECKSUM_ALGOS = [
    ["sha256", "SHA-256"],
    ["sha512", "SHA-512"],
    ["sha384", "SHA-384"],
    ["sha1", "SHA-1"],
    ["md5", "MD5"],
    ["blake2b", "BLAKE2b"],
    ["blake2s", "BLAKE2s"],
];
const CHECKSUM_ALGO_LABELS = Object.fromEntries(CHECKSUM_ALGOS);
function checksumAlgoLabel(algo) {
    const key = String(algo || "sha256").toLowerCase();
    return CHECKSUM_ALGO_LABELS[key] || key.toUpperCase();
}
const VALID_CHECKSUM_ALGOS = new Set(CHECKSUM_ALGOS.map(([k]) => k));
const ARCHIVE_FORMATS = [
    ["zip", "ZIP", "format=zip", false, ".zip", "application/zip"],
    ["tar.gz", "TAR.GZ", "format=tar&compress=1", true, ".tar.gz", "application/gzip"],
    ["tar", "TAR", "format=tar&compress=0", false, ".tar", "application/x-tar"],
];
function archiveFormatInfo(fmt) {
    const key = String(fmt || "zip").toLowerCase();
    const row = ARCHIVE_FORMATS.find((item) => item[0] === key) || ARCHIVE_FORMATS[0];
    return { key: row[0], label: row[1], query: row[2], format: row[0] === "zip" ? "zip" : "tar", compress: row[3], ext: row[4], mime: row[5] };
}
function archiveUrlForPath(encodedHref, fmt = "zip") {
    const clean = encodedHref && encodedHref.startsWith("/") ? encodedHref : "/" + String(encodedHref || "").replace(/^\/+/, "");
    return "/_tfb/archive" + clean + "?" + archiveFormatInfo(fmt).query;
}
const DEFAULT_PREFS = { dateFormat: "iso", timeFormat: "24h", showSeconds: false, defaultChecksumAlgo: "sha256" };
const VALID_DATE_FORMATS = new Set(["iso", "dmy", "mdy", "locale"]);
const VALID_TIME_FORMATS = new Set(["24h", "12h"]);
function normalizePrefs(raw) {
    const src = raw && typeof raw === "object" ? raw : {};
    const algo = typeof src.defaultChecksumAlgo === "string" ? src.defaultChecksumAlgo.toLowerCase() : "";
    return {
        dateFormat: VALID_DATE_FORMATS.has(src.dateFormat) ? src.dateFormat : DEFAULT_PREFS.dateFormat,
        timeFormat: VALID_TIME_FORMATS.has(src.timeFormat) ? src.timeFormat : DEFAULT_PREFS.timeFormat,
        showSeconds: typeof src.showSeconds === "boolean" ? src.showSeconds : DEFAULT_PREFS.showSeconds,
        defaultChecksumAlgo: VALID_CHECKSUM_ALGOS.has(algo) ? algo : DEFAULT_PREFS.defaultChecksumAlgo,
    };
}
function getDefaultChecksumAlgo() {
    return (state.prefs && state.prefs.defaultChecksumAlgo) || "sha256";
}
function loadPrefs() {
    try {
        const raw = lsGet(STORAGE_PREFS);
        if (!raw) return { ...DEFAULT_PREFS };
        return normalizePrefs(JSON.parse(raw));
    } catch (_) {
        return { ...DEFAULT_PREFS };
    }
}
function savePrefs(prefs = state.prefs) {
    state.prefs = normalizePrefs(prefs);
    lsSet(STORAGE_PREFS, JSON.stringify(state.prefs));
}
let _hideTooltip, _onWsChanged, _onWsStatus, _onWsReconnect, _renderView, _renderHeader, _scheduleScroll, _updateScroll, _invalidatePreviewCaches, _closeAllDropdowns, _teardownCardPreviews, _openPreview, _onPrefsChanged, _openGetInfo, _refreshGetInfoTimestamps, _refreshDiffTimestamps, _bindDropdownKeyboard, _resetGetInfoState, _setDropdownOpen;
const CHECK_ICON_SVG = '<svg class="ui-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 8.5l3.2 3.2L13 4.8"/></svg>';
const COPY_ICON_SVG = '<svg class="ui-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="5.5" y="5.5" width="7.5" height="7.5" rx="1.5"/><path d="M10.5 5.5V4A1.5 1.5 0 0 0 9 2.5H4A1.5 1.5 0 0 0 2.5 4v5A1.5 1.5 0 0 0 4 10.5h1.5"/></svg>';
const REFRESH_ICON_SVG = '<svg class="ui-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M13 8a5 5 0 1 1-1.35-3.42"/><path d="M13 2.5v2.75h-2.75"/></svg>';
function isChecksumEligibleEntry(entry) {
    return Boolean(
        entry
        && !entry.is_dir
        && !entry.broken
        && !entry.escaped
        && entry.kind !== "other"
        && entry.size !== null
        && entry.size !== undefined
    );
}

const state = {
    info: { read_only: false, hostname: "", version: "" },
    currentPath: decodePath(window.location.pathname),
    currentDirId: "",
    parentPath: null,
    parentDirId: "",
    breadcrumbs: [],
    breadcrumbDirIds: {},
    entries: [],
    disk: null,
    sortKey: "name",
    sortAsc: true,
    showHidden: false,
    conflictPolicy: "rename",
    viewMode: "list",
    prefs: { ...DEFAULT_PREFS },
    filterText: "",
    recursiveSearch: false,
    searchEntries: null,
    searchTruncated: false,
    searchTruncationReason: null,
    searchResultLimit: 200,
    searchLoading: false,
    searchStale: false,
    watchFreshness: "live",
    watchBackend: "",
    wsReconciling: false,
    selected: new Set(),
    selectedMeta: new Map(),
    lastCheckedIndex: -1,
    focusedPath: null,
    lastPointerType: "mouse",
    bulkSingleFile: null,
    activeUploads: [],
    uploadCanceled: false,
    uploadInProgress: false,
    uploadCollapsed: false,
    uploadAbortController: null,
    bulkZipController: null,
    pendingUploadBatches: [],
    previewEntry: null,
    previewTab: "preview",
    previewRawText: "",
    previewTail: false,
    previewTruncated: false,
    previewEditable: false,
    previewIsBinary: false,
    previewEditing: false,
    editorPhase: "viewing",
    editorDraftEpoch: 0,
    previewEditBaseline: "",
    previewSessionId: 0,
    previewViewReqId: 0,
    previewRev: "",
    previewEol: "None",
    previewBom: false,
    previewCanLoadFullEdit: false,
    previewEditBlockedReason: "",
    previewHardLinkCount: 1,
    previewSaveInFlight: false,
    previewInFlightText: null,
    previewInFlightPromise: null,
    previewQueuedSave: null,
    previewMode: "text",
    previewWrap: true,
    previewFullscreen: false,
    previewShaAlgo: "sha256",
    previewDownloadFormat: "zip",
    dirDownloadFormat: "zip",
    previewShaPath: "",
    previewShaRev: "",
    previewShaDigest: "",
    checksumCache: new Map(),
    previewExifPath: "",
    previewExifData: null,
    previewExifOpen: false,
    previewExifPinned: false,
    pathEditing: false,
};

try {
    const savedSort = JSON.parse(lsGet(STORAGE_SORT) || "null");
    if (savedSort && savedSort.key) {
        state.sortKey = savedSort.key;
        state.sortAsc = Boolean(savedSort.asc);
    }
    state.showHidden = lsGet(STORAGE_HIDDEN) === "1";
    const savedConflict = lsGet(STORAGE_CONFLICT);
    if (savedConflict === "rename" || savedConflict === "overwrite" || savedConflict === "skip") {
        state.conflictPolicy = savedConflict;
    }
    const savedView = lsGet(STORAGE_VIEW);
    if (savedView === "card" || savedView === "list") {
        state.viewMode = savedView;
    }
    state.previewExifPinned = lsGet(STORAGE_EXIF_PIN) === "1";
    state.prefs = loadPrefs();
    state.previewShaAlgo = getDefaultChecksumAlgo();
} catch (_) {}

// DOM elements (auto-mapped from static HTML [id] attributes to camelCase)
const el = {};
for (const node of document.querySelectorAll("[id]")) {
    el[node.id.replace(/-([a-z])/g, (_, ch) => ch.toUpperCase())] = node;
}
el.tbody = el.fileTbody;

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

function normalizeEditorText(text) {
    return String(text ?? "").replace(/\r\n/g, "\n").replace(/\r/g, "\n");
}

function mkEl(tag, cls = "", text = "") {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== "") node.textContent = text;
    return node;
}

function entryExt(name) {
    const s = String(name || "");
    const dot = s.lastIndexOf(".");
    return dot >= 0 ? s.slice(dot).toLowerCase() : "";
}

function parentDirOf(p) {
    const clean = String(p || "/").replace(/\/+$/, "") || "/";
    const idx = clean.lastIndexOf("/");
    return idx <= 0 ? "/" : clean.slice(0, idx);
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

function _pad2(n) {
    return String(n).padStart(2, "0");
}

function _formatLocalTimezone(dt) {
    const offMin = -dt.getTimezoneOffset();
    const sign = offMin >= 0 ? "+" : "-";
    const absMin = Math.abs(offMin);
    const offStr = `UTC${sign}${_pad2(Math.floor(absMin / 60))}:${_pad2(absMin % 60)}`;
    try {
        const parts = new Intl.DateTimeFormat(undefined, { timeZoneName: "short" }).formatToParts(dt);
        const tzPart = parts.find((p) => p.type === "timeZoneName");
        const tzName = tzPart ? tzPart.value.trim() : "";
        if (tzName && tzName !== offStr && !tzName.startsWith("GMT") && !tzName.startsWith("UTC")) {
            return `${tzName} (${offStr})`;
        }
    } catch (_) {}
    return offStr;
}

function formatTimestamp(epochSec, { forceSeconds = false, includeTimezone = false, fallback = "" } = {}) {
    if (epochSec === null || epochSec === undefined || epochSec === "") return fallback;
    const num = Number(epochSec);
    if (!Number.isFinite(num)) return fallback;
    const dt = new Date(num * 1000);
    if (!Number.isFinite(dt.getTime())) return fallback;

    const prefs = state.prefs || DEFAULT_PREFS;
    const showSec = Boolean(forceSeconds || prefs.showSeconds);
    const dateFmt = prefs.dateFormat || "iso";
    const timeFmt = prefs.timeFormat || "24h";

    let dateStr;
    if (dateFmt === "locale") {
        try {
            dateStr = new Intl.DateTimeFormat(undefined, { year: "numeric", month: "2-digit", day: "2-digit" }).format(dt);
        } catch (_) {
            dateStr = `${dt.getFullYear()}-${_pad2(dt.getMonth() + 1)}-${_pad2(dt.getDate())}`;
        }
    } else if (dateFmt === "dmy") {
        dateStr = `${_pad2(dt.getDate())}/${_pad2(dt.getMonth() + 1)}/${dt.getFullYear()}`;
    } else if (dateFmt === "mdy") {
        dateStr = `${_pad2(dt.getMonth() + 1)}/${_pad2(dt.getDate())}/${dt.getFullYear()}`;
    } else {
        dateStr = `${dt.getFullYear()}-${_pad2(dt.getMonth() + 1)}-${_pad2(dt.getDate())}`;
    }

    const hrs24 = dt.getHours();
    const mins = _pad2(dt.getMinutes());
    const secs = _pad2(dt.getSeconds());
    let timeStr;
    if (timeFmt === "12h") {
        const suffix = hrs24 >= 12 ? "PM" : "AM";
        const hrs12 = hrs24 % 12 || 12;
        timeStr = `${_pad2(hrs12)}:${mins}${showSec ? ":" + secs : ""} ${suffix}`;
    } else {
        timeStr = `${_pad2(hrs24)}:${mins}${showSec ? ":" + secs : ""}`;
    }
    return includeTimezone ? `${dateStr} ${timeStr} ${_formatLocalTimezone(dt)}` : `${dateStr} ${timeStr}`;
}

function parseContentDispositionFilename(header) {
    if (!header) return "";
    const starMatch = header.match(/filename\*\s*=\s*(?:UTF-8''|utf-8'')([^;\s]+)/i);
    if (starMatch && starMatch[1]) {
        try {
            return decodeURIComponent(starMatch[1].replace(/^["']|["']$/g, ""));
        } catch (_) {}
    }
    const quotedMatch = header.match(/filename\s*=\s*"([^"]+)"/i);
    if (quotedMatch && quotedMatch[1]) return quotedMatch[1];
    const bareMatch = header.match(/filename\s*=\s*([^;\s]+)/i);
    return bareMatch && bareMatch[1] ? bareMatch[1] : "";
}

// ---- Top-Layer Modal Stack & Toast Host Sync ----

const MODAL_DIALOGS = [
    el.confirmDialog,
    el.promptDialog,
    el.pickerDialog,
    el.helpDialog,
    el.prefsDialog,
    el.diffDialog,
    el.previewDialog,
];
const openModalStack = [];

function getTopOpenDialog() {
    for (let i = openModalStack.length - 1; i >= 0; i -= 1) {
        if (openModalStack[i] && openModalStack[i].open) {
            return openModalStack[i];
        }
    }
    return MODAL_DIALOGS.find((d) => d && d.open) || null;
}

function hasOpenModal() {
    return Boolean(getTopOpenDialog());
}

function syncToastHost() {
    if (!el.toastContainer) return;
    const top = getTopOpenDialog();
    if (top) {
        if (el.toastContainer.parentElement !== top) {
            top.appendChild(el.toastContainer);
        }
        el.toastContainer.classList.add("in-modal");
    } else if (el.floatingDock) {
        el.toastContainer.classList.remove("in-modal");
        if (el.toastContainer.parentElement !== el.floatingDock || el.floatingDock.firstChild !== el.toastContainer) {
            el.floatingDock.insertBefore(el.toastContainer, el.floatingDock.firstChild);
        }
    }
}

function openDialog(dialog) {
    if (!dialog) return;
    _hideTooltip?.();
    const idx = openModalStack.indexOf(dialog);
    if (idx >= 0) openModalStack.splice(idx, 1);
    openModalStack.push(dialog);
    if (!dialog.open) dialog.showModal();
    if (dialog.hasAttribute("tabindex")) {
        dialog.focus({ preventScroll: true });
    }
    syncToastHost();
}

for (const dlg of MODAL_DIALOGS) {
    if (!dlg) continue;
    dlg.addEventListener("close", () => {
        const idx = openModalStack.indexOf(dlg);
        if (idx >= 0) openModalStack.splice(idx, 1);
        if (el.nameTooltip && el.nameTooltip.parentElement === dlg) _hideTooltip?.();
        syncToastHost();
    });
}

function bindDialogBackdropClick(dialog, onBackdropClick) {
    if (!dialog || typeof onBackdropClick !== "function") return;
    let armed = false;
    const isOutsideRect = (ev) => {
        const rect = dialog.getBoundingClientRect();
        if (rect.width <= 0 || rect.height <= 0) return false;
        return ev.clientX < rect.left
            || ev.clientX > rect.right
            || ev.clientY < rect.top
            || ev.clientY > rect.bottom;
    };
    dialog.addEventListener("pointerdown", (ev) => {
        armed = false;
        if (!dialog.open || getTopOpenDialog() !== dialog) return;
        if (ev.target !== dialog) return;
        if (ev.button !== 0 && ev.pointerType !== "touch") return;
        if (isOutsideRect(ev)) armed = true;
    });
    dialog.addEventListener("pointercancel", () => { armed = false; });
    dialog.addEventListener("close", () => { armed = false; });
    dialog.addEventListener("click", (ev) => {
        const wasArmed = armed;
        armed = false;
        if (!wasArmed || !dialog.open || getTopOpenDialog() !== dialog) return;
        if (ev.target !== dialog || !isOutsideRect(ev)) return;
        onBackdropClick(ev);
    });
}

function toast(message, kind = "") {
    syncToastHost();
    const node = document.createElement("div");
    node.className = "toast" + (kind ? " " + kind : "");
    node.textContent = message;
    el.toastContainer.appendChild(node);
    setTimeout(() => node.remove(), 3400);
}

// ---- API Helpers ----

async function apiGet(url, opts = {}) {
    const resp = await fetch(url, { cache: "no-store", headers: { "X-TFB-Client": CLIENT_ID }, signal: opts.signal });
    const data = await resp.json().catch(() => ({ ok: false, error: "HTTP " + resp.status }));
    if (!resp.ok || !data.ok) {
        const err = new Error(data.error || ("Request failed (" + resp.status + ")"));
        err.status = resp.status;
        err.data = data;
        throw err;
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
        const err = new Error(data.error || ("Request failed (" + resp.status + ")"));
        err.status = resp.status;
        err.data = data;
        throw err;
    }
    return data;
}

function isEditorActive() {
    return state.editorPhase !== "viewing";
}

function _formatShortList(items, maxShow) {
    const clean = (items || []).map((x) => String(x || "")).filter(Boolean);
    if (!clean.length) return "";
    const head = clean.slice(0, maxShow).join(", ");
    const rest = clean.length - maxShow;
    return rest > 0 ? `${head} +${rest} more` : head;
}

function formatApiError(err, fallback = "Request failed") {
    const hasStatus = Boolean(err && typeof err.status === "number" && err.status > 0);
    const rawMsg = (err && typeof err.message === "string" && err.message) || "";
    if (
        err
        && !hasStatus
        && err.name !== "AbortError"
        && (err instanceof TypeError || /failed to fetch|networkerror|load failed/i.test(rawMsg))
    ) {
        return "Network request failed \u2014 check server connection or browser content blockers.";
    }
    const data = err && err.data && typeof err.data === "object" ? err.data : null;
    const code = data && typeof data.code === "string" ? data.code : "";
    let base = (err && err.message) || (data && data.error) || fallback;
    if (!data || !code) return base;

    if (code === "active_operation_in_parent") {
        return base || "Another file operation is active in this folder; retry after it finishes.";
    }
    if (code === "secondary_data_unsupported") {
        const failedPaths = Array.isArray(data.failed_paths) ? data.failed_paths : [];
        const failedAttrs = Array.isArray(data.failed_attrs) ? data.failed_attrs : [];
        const parts = [];
        if (failedPaths.length) {
            const pText = _formatShortList(failedPaths, 3);
            if (pText && !base.includes(failedPaths[0])) parts.push("paths: " + pText);
        }
        if (failedAttrs.length) {
            const aText = _formatShortList(failedAttrs, 4);
            if (aText && !base.includes(failedAttrs[0])) parts.push("attributes: " + aText);
        }
        return parts.length ? `${base} (${parts.join("; ")})` : base;
    }
    if (code === "hard_link_cross_volume_unsupported") {
        const groups = Array.isArray(data.groups)
            ? data.groups
            : (Array.isArray(data.hard_link_groups) ? data.hard_link_groups : []);
        const extras = [];
        if (groups.length) {
            const rendered = groups.slice(0, 2).map((g) => {
                if (Array.isArray(g)) return "[" + _formatShortList(g, 3) + "]";
                return String(g || "");
            }).filter(Boolean);
            const suffix = groups.length > 2 ? ` +${groups.length - 2} more groups` : "";
            if (rendered.length) extras.push("linked groups: " + rendered.join(", ") + suffix);
        }
        if (data.hint && !base.includes(data.hint)) {
            extras.push(data.hint);
        } else if (!/copy/i.test(base)) {
            extras.push("Use Copy to create independent files.");
        }
        return extras.length ? `${base} (${extras.join("; ")})` : base;
    }
    if (code === "partial_source_retained") {
        const retained = Array.isArray(data.retained_sources) && data.retained_sources.length
            ? data.retained_sources
            : (Array.isArray(data.results)
                ? data.results.filter((r) => r && r.status === "partial_source_retained" && r.source).map((r) => r.source)
                : []);
        const extras = [];
        if (retained.length) {
            const rText = _formatShortList(retained, 3);
            if (rText && !base.includes(retained[0])) extras.push("retained: " + rText);
        }
        if (data.hint && !base.includes(data.hint)) {
            extras.push(data.hint);
        } else if (!/reconcile|compare/i.test(base)) {
            extras.push("Compare source and destination before retrying.");
        }
        return extras.length ? `${base} (${extras.join("; ")})` : base;
    }
    return base;
}

// ---- Themed Dialog Helpers ----

function openPrompt({ title, label, value = "", hint = "", confirmText = "Confirm", readOnly = false }) {
    if (el.promptDialog.open) return Promise.resolve(null);
    return new Promise((resolve) => {
        let result = null;
        el.promptTitle.textContent = title;
        el.promptLabel.textContent = label;
        el.promptInput.value = value;
        el.promptInput.readOnly = Boolean(readOnly);
        el.promptInput.required = !readOnly;
        el.promptCancelBtn.hidden = Boolean(readOnly);
        el.promptHint.textContent = hint;
        el.promptHint.hidden = !hint;
        el.promptSubmitBtn.textContent = confirmText;

        const onSubmit = (event) => {
            event.preventDefault();
            result = el.promptInput.value;
            el.promptDialog.close();
        };
        const onCancel = (event) => {
            event.preventDefault();
            result = null;
            el.promptDialog.close();
        };
        const onClose = () => {
            el.promptForm.removeEventListener("submit", onSubmit);
            el.promptCancelBtn.removeEventListener("click", onCancel);
            el.promptCancelX.removeEventListener("click", onCancel);
            el.promptDialog.removeEventListener("close", onClose);
            el.promptInput.readOnly = false;
            el.promptInput.required = true;
            el.promptCancelBtn.hidden = false;
            resolve(result);
        };
        el.promptForm.addEventListener("submit", onSubmit);
        el.promptCancelBtn.addEventListener("click", onCancel);
        el.promptCancelX.addEventListener("click", onCancel);
        el.promptDialog.addEventListener("close", onClose);
        openDialog(el.promptDialog);
        el.promptInput.focus();
        el.promptInput.select();
    });
}

function openConfirmChoice({
    title,
    message,
    hint = "",
    confirmText = "Confirm",
    altText = "",
    cancelText = "Cancel",
    danger = false,
    altDanger = false,
}) {
    if (el.confirmDialog.open) return Promise.resolve("cancel");
    return new Promise((resolve) => {
        let result = "cancel";
        el.confirmTitle.textContent = title;
        el.confirmMessage.textContent = message;
        el.confirmHint.textContent = hint;
        el.confirmHint.hidden = !hint;
        el.confirmCancelBtn.textContent = cancelText;
        el.confirmSubmitBtn.textContent = confirmText;
        el.confirmSubmitBtn.classList.toggle("danger-primary", Boolean(danger));
        el.confirmSubmitBtn.classList.toggle("primary", !danger);

        const hasAlt = Boolean(altText);
        if (el.confirmAltBtn) {
            el.confirmAltBtn.hidden = !hasAlt;
            if (hasAlt) {
                el.confirmAltBtn.textContent = altText;
                el.confirmAltBtn.classList.toggle("danger", Boolean(altDanger));
            } else {
                el.confirmAltBtn.textContent = "";
                el.confirmAltBtn.classList.remove("danger");
            }
        }

        const onSubmit = () => {
            result = "confirm";
            el.confirmDialog.close();
        };
        const onAlt = () => {
            result = "alt";
            el.confirmDialog.close();
        };
        const onCancel = () => {
            result = "cancel";
            el.confirmDialog.close();
        };
        const onClose = () => {
            el.confirmSubmitBtn.removeEventListener("click", onSubmit);
            if (el.confirmAltBtn) el.confirmAltBtn.removeEventListener("click", onAlt);
            el.confirmCancelBtn.removeEventListener("click", onCancel);
            el.confirmCancelX.removeEventListener("click", onCancel);
            el.confirmDialog.removeEventListener("close", onClose);
            el.confirmCancelBtn.textContent = "Cancel";
            if (el.confirmAltBtn) {
                el.confirmAltBtn.hidden = true;
                el.confirmAltBtn.textContent = "";
                el.confirmAltBtn.classList.remove("danger");
            }
            resolve(result);
        };
        el.confirmSubmitBtn.addEventListener("click", onSubmit);
        if (el.confirmAltBtn) el.confirmAltBtn.addEventListener("click", onAlt);
        el.confirmCancelBtn.addEventListener("click", onCancel);
        el.confirmCancelX.addEventListener("click", onCancel);
        el.confirmDialog.addEventListener("close", onClose);
        openDialog(el.confirmDialog);
        if (danger) el.confirmCancelBtn.focus();
        else el.confirmSubmitBtn.focus();
    });
}

function openConfirm(opts) {
    return openConfirmChoice(opts).then((choice) => choice === "confirm");
}

// ---- Clipboard & In-Button Copy Feedback ----

const btnFeedbackMap = new WeakMap();

function resetButtonFeedback(btn) {
    if (!btn) return;
    const saved = btnFeedbackMap.get(btn);
    if (!saved) return;
    clearTimeout(saved.timer);
    btn.innerHTML = saved.html;
    btn.disabled = saved.disabled;
    btn.style.minWidth = saved.minWidth;
    btn.classList.remove("is-copied");
    btnFeedbackMap.delete(btn);
}

function flashButtonCopied(btn, { label = "\u2713 Copied", iconHtml = "", duration = 1800 } = {}) {
    if (!btn) return;
    const existing = btnFeedbackMap.get(btn);
    const baseHtml = existing ? existing.html : btn.innerHTML;
    const baseDisabled = existing ? existing.disabled : btn.disabled;
    const baseMinW = existing ? existing.minWidth : btn.style.minWidth;
    const measuredW = existing ? existing.measuredW : Math.ceil(btn.getBoundingClientRect().width);
    if (existing) clearTimeout(existing.timer);
    if (measuredW > 0) btn.style.minWidth = measuredW + "px";
    if (iconHtml) btn.innerHTML = iconHtml;
    else btn.textContent = label;
    btn.disabled = baseDisabled;
    btn.classList.add("is-copied");
    const timer = setTimeout(() => {
        btn.innerHTML = baseHtml;
        btn.disabled = baseDisabled;
        btn.style.minWidth = baseMinW;
        btn.classList.remove("is-copied");
        btnFeedbackMap.delete(btn);
    }, duration);
    btnFeedbackMap.set(btn, { html: baseHtml, disabled: baseDisabled, minWidth: baseMinW, measuredW, timer });
}

const btnPulseMap = new WeakMap();

function pulseIconButton(btn, cls = "is-pulsing", duration = 420) {
    if (!btn) return;
    const prev = btnPulseMap.get(btn);
    if (prev) {
        clearTimeout(prev.timer);
        btn.classList.remove(prev.cls);
    }
    void btn.offsetWidth;
    btn.classList.add(cls);
    const timer = setTimeout(() => {
        btn.classList.remove(cls);
        btnPulseMap.delete(btn);
    }, duration);
    btnPulseMap.set(btn, { cls, timer });
}

async function copyText(text, successMsg) {
    try {
        if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
            await navigator.clipboard.writeText(text);
            toast(successMsg, "ok");
            return true;
        }
    } catch (_) {}

    // Tier 1 fallback: mount inside topmost open dialog without off-screen scroll jump.
    const host = getTopOpenDialog() || document.body;
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.cssText = "position:fixed;left:0;top:0;width:1px;height:1px;opacity:0;pointer-events:none;";
    host.appendChild(ta);
    let copied = false;
    try {
        ta.focus({ preventScroll: true });
        ta.select();
        ta.setSelectionRange(0, ta.value.length);
        copied = document.activeElement === ta && document.execCommand("copy");
    } catch (_) {
        copied = false;
    } finally {
        ta.remove();
    }
    if (copied) {
        toast(successMsg, "ok");
        return true;
    }

    // Tier 2 fallback: themed read-only copy modal instead of native window.prompt().
    await openPrompt({
        title: "Copy Text",
        label: "Press Ctrl+C (or Cmd+C) to copy:",
        value: text,
        confirmText: "Close",
        readOnly: true,
    });
    return false;
}
