const CLIENT_ID = Math.random().toString(36).slice(2, 10);
const STORAGE_SORT = "tfb_sort_v2";
const STORAGE_HIDDEN = "tfb_show_hidden_v2";
const STORAGE_COLS = "tfb_col_widths_v2";
const STORAGE_CONFLICT = "tfb_conflict_v2";
const STORAGE_THEME = "tfb_theme_v2";

const CHECK_ICON_SVG = '<svg class="ui-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 8.5l3.2 3.2L13 4.8"/></svg>';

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
    selectedMeta: new Map(),
    lastCheckedIndex: -1,
    activeUploads: [],
    uploadCanceled: false,
    uploadInProgress: false,
    uploadCollapsed: false,
    uploadAbortController: null,
    pendingUploadBatches: [],
    previewEntry: null,
    previewRawText: "",
    previewTail: false,
    previewEditing: false,
    previewWrap: true,
    previewFullscreen: false,
    previewShaPath: "",
    previewShaDigest: "",
    previewExifPath: "",
    previewExifData: null,
    previewExifOpen: false,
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
    floatingDock: document.getElementById("floating-dock"),
    uploadStatus: document.getElementById("upload-status"),
    uploadHeader: document.getElementById("upload-header"),
    uploadLabel: document.getElementById("upload-label"),
    uploadSpeed: document.getElementById("upload-speed"),
    cancelUploadBtn: document.getElementById("cancel-upload-btn"),
    uploadCollapseBtn: document.getElementById("upload-collapse-btn"),
    closeUploadStatus: document.getElementById("close-upload-status"),
    uploadProgress: document.getElementById("upload-progress"),
    uploadBody: document.getElementById("upload-body"),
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
    nameTooltip: document.getElementById("name-tooltip"),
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
    previewFullscreenBtn: document.getElementById("preview-fullscreen-btn"),
    previewCloseBtn: document.getElementById("preview-close-btn"),
    previewNotice: document.getElementById("preview-notice"),
    previewShaBar: document.getElementById("preview-sha-bar"),
    previewShaValue: document.getElementById("preview-sha-value"),
    previewShaCopyBtn: document.getElementById("preview-sha-copy-btn"),
    previewShaCloseBtn: document.getElementById("preview-sha-close-btn"),
    previewBody: document.getElementById("preview-body"),
    promptDialog: document.getElementById("prompt-dialog"),
    promptForm: document.getElementById("prompt-form"),
    promptTitle: document.getElementById("prompt-title"),
    promptLabel: document.getElementById("prompt-label"),
    promptInput: document.getElementById("prompt-input"),
    promptHint: document.getElementById("prompt-hint"),
    promptCancelBtn: document.getElementById("prompt-cancel-btn"),
    promptCancelX: document.getElementById("prompt-cancel-x"),
    promptSubmitBtn: document.getElementById("prompt-submit-btn"),
    confirmDialog: document.getElementById("confirm-dialog"),
    confirmTitle: document.getElementById("confirm-title"),
    confirmMessage: document.getElementById("confirm-message"),
    confirmHint: document.getElementById("confirm-hint"),
    confirmCancelBtn: document.getElementById("confirm-cancel-btn"),
    confirmCancelX: document.getElementById("confirm-cancel-x"),
    confirmSubmitBtn: document.getElementById("confirm-submit-btn"),
    pickerDialog: document.getElementById("picker-dialog"),
    pickerTitle: document.getElementById("picker-title"),
    pickerSubtitle: document.getElementById("picker-subtitle"),
    pickerCancelX: document.getElementById("picker-cancel-x"),
    pickerAddressBar: document.getElementById("picker-address-bar"),
    pickerUpBtn: document.getElementById("picker-up-btn"),
    pickerPathRegion: document.getElementById("picker-path-region"),
    pickerBreadcrumbs: document.getElementById("picker-breadcrumbs"),
    pickerPathForm: document.getElementById("picker-path-form"),
    pickerPathInput: document.getElementById("picker-path-input"),
    pickerPathEditBtn: document.getElementById("picker-path-edit-btn"),
    pickerMkdirBtn: document.getElementById("picker-mkdir-btn"),
    pickerMkdirForm: document.getElementById("picker-mkdir-form"),
    pickerMkdirInput: document.getElementById("picker-mkdir-input"),
    pickerMkdirCancel: document.getElementById("picker-mkdir-cancel"),
    pickerListWrap: document.getElementById("picker-list-wrap"),
    pickerList: document.getElementById("picker-list"),
    pickerStatus: document.getElementById("picker-status"),
    pickerDest: document.getElementById("picker-dest"),
    pickerCancelBtn: document.getElementById("picker-cancel-btn"),
    pickerSubmitBtn: document.getElementById("picker-submit-btn"),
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
    if (typeof hideNameTooltip === "function") hideNameTooltip();
    const idx = openModalStack.indexOf(dialog);
    if (idx >= 0) openModalStack.splice(idx, 1);
    openModalStack.push(dialog);
    if (!dialog.open) dialog.showModal();
    syncToastHost();
}

for (const dlg of MODAL_DIALOGS) {
    if (!dlg) continue;
    dlg.addEventListener("close", () => {
        const idx = openModalStack.indexOf(dlg);
        if (idx >= 0) openModalStack.splice(idx, 1);
        if (typeof hideNameTooltip === "function" && el.nameTooltip && el.nameTooltip.parentElement === dlg) {
            hideNameTooltip();
        }
        syncToastHost();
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

async function apiGet(url) {
    const resp = await fetch(url, { cache: "no-store", headers: { "X-TFB-Client": CLIENT_ID } });
    const data = await resp.json().catch(() => ({ ok: false, error: "HTTP " + resp.status }));
    if (!resp.ok || !data.ok) {
        const err = new Error(data.error || ("Request failed (" + resp.status + ")"));
        err.status = resp.status;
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
        throw err;
    }
    return data;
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
            result = readOnly ? el.promptInput.value : el.promptInput.value.trim();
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

function openConfirm({ title, message, hint = "", confirmText = "Confirm", danger = false }) {
    if (el.confirmDialog.open) return Promise.resolve(false);
    return new Promise((resolve) => {
        let result = false;
        el.confirmTitle.textContent = title;
        el.confirmMessage.textContent = message;
        el.confirmHint.textContent = hint;
        el.confirmHint.hidden = !hint;
        el.confirmSubmitBtn.textContent = confirmText;
        el.confirmSubmitBtn.classList.toggle("danger-primary", Boolean(danger));
        el.confirmSubmitBtn.classList.toggle("primary", !danger);

        const onSubmit = () => {
            result = true;
            el.confirmDialog.close();
        };
        const onCancel = () => {
            result = false;
            el.confirmDialog.close();
        };
        const onClose = () => {
            el.confirmSubmitBtn.removeEventListener("click", onSubmit);
            el.confirmCancelBtn.removeEventListener("click", onCancel);
            el.confirmCancelX.removeEventListener("click", onCancel);
            el.confirmDialog.removeEventListener("close", onClose);
            resolve(result);
        };
        el.confirmSubmitBtn.addEventListener("click", onSubmit);
        el.confirmCancelBtn.addEventListener("click", onCancel);
        el.confirmCancelX.addEventListener("click", onCancel);
        el.confirmDialog.addEventListener("close", onClose);
        openDialog(el.confirmDialog);
        if (danger) el.confirmCancelBtn.focus();
        else el.confirmSubmitBtn.focus();
    });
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
    btn.classList.remove("is-copied");
    btnFeedbackMap.delete(btn);
}

function flashButtonCopied(btn, { label = "\u2713 Copied", iconHtml = "", duration = 1800 } = {}) {
    if (!btn) return;
    const existing = btnFeedbackMap.get(btn);
    const baseHtml = existing ? existing.html : btn.innerHTML;
    const baseDisabled = existing ? existing.disabled : btn.disabled;
    if (existing) clearTimeout(existing.timer);
    if (iconHtml) btn.innerHTML = iconHtml;
    else btn.textContent = label;
    btn.disabled = baseDisabled;
    btn.classList.add("is-copied");
    const timer = setTimeout(() => {
        btn.innerHTML = baseHtml;
        btn.disabled = baseDisabled;
        btn.classList.remove("is-copied");
        btnFeedbackMap.delete(btn);
    }, duration);
    btnFeedbackMap.set(btn, { html: baseHtml, disabled: baseDisabled, timer });
}

async function copyText(text, successMsg) {
    try {
        if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
            await navigator.clipboard.writeText(text);
            toast(successMsg, "ok");
            return true;
        }
    } catch (_) {}

    // Tier 1 fallback: mount inside topmost open dialog so inert document.body does not block focus.
    const host = getTopOpenDialog() || document.body;
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.cssText = "position:fixed;left:-9999px;top:0;opacity:0;";
    host.appendChild(ta);
    let copied = false;
    try {
        ta.focus();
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
