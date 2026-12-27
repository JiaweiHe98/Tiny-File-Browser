// ---- Preview Modal, Text/Edit Mode & Dirty Guards ----

function _resetPreviewChrome() {
    hideNameTooltip();
    teardownImageViewer();
    teardownHexViewer();
    setPreviewFullscreen(false);
    previewShaReqId += 1;
    previewExifReqId += 1;
    previewImgReqId += 1;
    state.previewTail = false;
    state.previewTruncated = false;
    state.previewEditable = false;
    state.previewIsBinary = false;
    state.previewEditing = false;
    state.previewEditBaseline = "";
    state.previewMode = "text";
    state.previewShaPath = "";
    state.previewShaDigest = "";
    state.previewExifPath = "";
    state.previewExifData = null;
    state.previewExifOpen = false;
    el.previewDialog.classList.remove("has-exif-open");
    if (el.previewDirtyBadge) el.previewDirtyBadge.hidden = true;
    if (el.previewCancelEditBtn) el.previewCancelEditBtn.hidden = true;
    if (el.previewHexBtn) el.previewHexBtn.hidden = true;
    hidePreviewShaBar();
    resetButtonFeedback(el.previewShaBtn);
    resetButtonFeedback(el.previewCopyBtn);
    resetButtonFeedback(el.previewShaCopyBtn);
}

function cleanupPreviewState() {
    state.previewEntry = null;
    _resetPreviewChrome();
    el.previewBody.innerHTML = "";
}

function closePreview() {
    if (el.previewDialog.open) {
        el.previewDialog.close();
    } else {
        cleanupPreviewState();
    }
}

el.previewDialog.addEventListener("close", cleanupPreviewState);


const KNOWN_BINARY_EXTS = new Set(".bin .exe .dll .so .dylib .wasm .zip .tar .gz .tgz .bz2 .xz .zst .7z .rar .iso .img .dmg .deb .rpm .apk .whl .jar .pyc .o .a .sqlite .db .parquet .pt .pth .onnx .gguf .safetensors .ttf .otf .woff .woff2 .der .p12 .pfx .doc .docx .xls .xlsx .ppt .pptx".split(" "));

async function openPreview(entry, { startInHex = false, openExif = false } = {}) {
    state.previewEntry = entry;
    _resetPreviewChrome();
    const isKnownBin = KNOWN_BINARY_EXTS.has(entryExt(entry.name));
    state.previewIsBinary = entry.preview === null && (startInHex || isKnownBin);

    el.previewTitle.textContent = entry.name;
    el.previewTitle.title = entry.name;
    const metaText = [entry.size_human, entry.mime].filter(Boolean).join(" \u00b7 ");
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

    el.previewDialog.classList.toggle("has-exif-open", Boolean(entry.preview === "image" && !startInHex && (openExif || state.previewExifPinned)));
    if (!el.previewDialog.open) openDialog(el.previewDialog);

    if (startInHex) {
        mountHexViewer(entry);
        return;
    }

    const rawUrl = "/_tfb/raw" + entry.href;
    if (entry.preview === "image") {
        mountImagePreview(entry, rawUrl, { openExif });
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
    if (entry.preview === null && isKnownBin) {
        renderBinarySummaryCard(entry);
        return;
    }

    await loadTextPreview(entry, false);
}

async function loadTextPreview(entry, tail) {
    teardownHexViewer();
    state.previewMode = "text";
    state.previewTail = tail;
    state.previewEditing = false;
    state.previewEditBaseline = "";
    syncPreviewDirtyBadge();
    try {
        const data = await apiGet(
            "/_tfb/api/text?path=" + encodeURIComponent(entry.path) + "&tail=" + (tail ? "1" : "0")
        );
        if (!state.previewEntry || state.previewEntry.path !== entry.path) return;
        if (data.binary) {
            state.previewIsBinary = true;
            renderBinarySummaryCard(entry, "Binary content detected");
            return;
        }
        state.previewIsBinary = false;
        state.previewRawText = data.content;
        state.previewTruncated = Boolean(data.truncated);
        state.previewEditable = Boolean(data.editable);
        el.previewWrapBtn.hidden = false;
        el.previewCopyBtn.hidden = false;
        el.previewEditBtn.hidden = !data.editable;
        if (el.previewCancelEditBtn) el.previewCancelEditBtn.hidden = true;
        el.previewSaveBtn.hidden = true;
        if (el.previewHexBtn) {
            el.previewHexBtn.hidden = false;
            _syncHexBtn();
        }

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
        state.previewEditBaseline = state.previewRawText;
        el.previewHeadBtn.hidden = true;
        el.previewTailBtn.hidden = true;
        el.previewWrapBtn.hidden = true;
        el.previewCopyBtn.hidden = true;
        el.previewEditBtn.hidden = true;
        if (el.previewCancelEditBtn) el.previewCancelEditBtn.hidden = false;
        el.previewSaveBtn.hidden = false;

        const ta = document.createElement("textarea");
        ta.className = "preview-editor";
        ta.id = "preview-editor-textarea";
        ta.value = state.previewRawText;
        ta.addEventListener("input", syncPreviewDirtyBadge);
        el.previewBody.appendChild(ta);
        syncPreviewDirtyBadge();
        ta.focus();
    } else {
        state.previewEditBaseline = "";
        syncPreviewDirtyBadge();
        el.previewWrapBtn.hidden = false;
        el.previewCopyBtn.hidden = false;
        if (el.previewCancelEditBtn) el.previewCancelEditBtn.hidden = true;
        el.previewSaveBtn.hidden = true;
        el.previewEditBtn.hidden = !state.previewEditable;
        if (state.previewTruncated) {
            el.previewHeadBtn.hidden = false;
            el.previewTailBtn.hidden = false;
        }
        const pre = document.createElement("pre");
        pre.className = "preview-code" + (state.previewWrap ? " wrap" : "");
        pre.textContent = state.previewRawText;
        el.previewBody.appendChild(pre);
    }
}

async function saveTextPreview() {
    const entry = state.previewEntry;
    const ta = document.getElementById("preview-editor-textarea");
    if (!entry || !ta) return false;
    el.previewSaveBtn.disabled = true;
    try {
        await apiPost("/_tfb/api/save", { path: entry.path, content: ta.value });
        state.previewRawText = ta.value;
        state.previewEditBaseline = ta.value;
        state.previewEditing = false;
        previewShaReqId += 1;
        state.previewShaPath = "";
        state.previewShaDigest = "";
        hidePreviewShaBar();
        resetButtonFeedback(el.previewShaBtn);
        renderTextPreviewContent();
        toast("Saved " + entry.name, "ok");
        await loadDirectory(state.currentPath, { preserveScroll: true });
        return true;
    } catch (err) {
        toast(err.message, "error");
        return false;
    } finally {
        el.previewSaveBtn.disabled = false;
    }
}

async function requestExitPreview(action) {
    if (isPreviewDirty()) {
        const name = state.previewEntry ? state.previewEntry.name : "file";
        const choice = await openConfirmChoice({
            title: "Unsaved changes",
            message: `Save changes to "${name}" before leaving edit mode?`,
            confirmText: action === "close" ? "Save & close" : "Save & exit",
            altText: "Discard",
            cancelText: "Keep editing",
            altDanger: true,
        });
        if (choice === "cancel") return;
        if (choice === "confirm") {
            const saved = await saveTextPreview();
            if (!saved) return;
        } else {
            state.previewEditing = false;
            state.previewEditBaseline = "";
            syncPreviewDirtyBadge();
        }
    }
    if (action === "close") {
        closePreview();
    } else if (action === "exit-edit") {
        state.previewEditing = false;
        state.previewEditBaseline = "";
        renderTextPreviewContent();
    } else if (action === "switch-hex" && state.previewEntry) {
        mountHexViewer(state.previewEntry);
    }
}

// Preview dialog events & 2-stage Escape
el.previewCloseBtn.addEventListener("click", () => requestExitPreview("close"));
el.previewFullscreenBtn.addEventListener("click", () => setPreviewFullscreen(!state.previewFullscreen));
el.previewHeadBtn.addEventListener("click", () => state.previewEntry && loadTextPreview(state.previewEntry, false));
el.previewTailBtn.addEventListener("click", () => state.previewEntry && loadTextPreview(state.previewEntry, true));
el.previewWrapBtn.addEventListener("click", () => {
    state.previewWrap = !state.previewWrap;
    if (!state.previewEditing) renderTextPreviewContent();
});
el.previewCopyBtn.addEventListener("click", async () => {
    const ok = await copyText(state.previewRawText, "Copied preview content");
    if (ok) flashButtonCopied(el.previewCopyBtn);
});
el.previewEditBtn.addEventListener("click", () => {
    state.previewEditing = true;
    renderTextPreviewContent();
});
if (el.previewCancelEditBtn) {
    el.previewCancelEditBtn.addEventListener("click", () => requestExitPreview("exit-edit"));
}
el.previewSaveBtn.addEventListener("click", () => { saveTextPreview(); });
if (el.previewHexBtn) {
    el.previewHexBtn.addEventListener("click", () => {
        if (!state.previewEntry) return;
        if (hexState.active) {
            if (state.previewEntry.preview === "image") {
                teardownHexViewer();
                mountImagePreview(state.previewEntry, "/_tfb/raw" + state.previewEntry.href);
                el.previewHexBtn.hidden = false;
                _syncHexBtn();
            } else if (state.previewIsBinary) renderBinarySummaryCard(state.previewEntry);
            else loadTextPreview(state.previewEntry, state.previewTail);
        } else {
            requestExitPreview("switch-hex");
        }
    });
}
el.previewShaBtn.addEventListener("click", () => {
    if (state.previewEntry) showChecksum(state.previewEntry, { fromPreview: true, triggerBtn: el.previewShaBtn });
});
el.previewShaCopyBtn.addEventListener("click", async () => {
    if (!state.previewShaDigest) return;
    const ok = await copyText(state.previewShaDigest, "SHA-256 copied");
    if (ok) flashButtonCopied(el.previewShaCopyBtn);
});
el.previewShaCloseBtn.addEventListener("click", hidePreviewShaBar);

el.previewDialog.addEventListener("cancel", (ev) => {
    if (getTopOpenDialog() !== el.previewDialog) return;
    if (state.previewFullscreen) {
        ev.preventDefault();
        setPreviewFullscreen(false);
        return;
    }
    if (isPreviewDirty()) {
        ev.preventDefault();
        requestExitPreview("close");
    }
});

el.previewDialog.addEventListener("keydown", (ev) => {
    if (getTopOpenDialog() !== el.previewDialog) return;
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "s" && state.previewEditing) {
        ev.preventDefault();
        saveTextPreview();
        return;
    }
    if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
    const tag = document.activeElement && document.activeElement.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA") return;
    const key = ev.key.toLowerCase();
    if (key === "f") {
        ev.preventDefault();
        setPreviewFullscreen(!state.previewFullscreen);
        return;
    }
    if (!imgState.active) return;
    if (ev.key === "ArrowLeft") {
        ev.preventDefault();
        stepGallery(-1);
    } else if (ev.key === "ArrowRight") {
        ev.preventDefault();
        stepGallery(1);
    } else if (ev.key === "+" || ev.key === "=") {
        ev.preventDefault();
        setImageZoomAt(imgState.scale * 1.25, null, null, true);
    } else if (ev.key === "-") {
        ev.preventDefault();
        setImageZoomAt(imgState.scale / 1.25, null, null, true);
    } else if (ev.key === "0") {
        ev.preventDefault();
        setImageFit(true);
    } else if (ev.key === "1") {
        ev.preventDefault();
        setImageZoomAt(1.0, null, null, true);
    } else if (key === "g") {
        ev.preventDefault();
        toggleImageGrid();
    } else if (key === "i") {
        ev.preventDefault();
        toggleExifDrawer();
    }
});

_openPreview = openPreview;
