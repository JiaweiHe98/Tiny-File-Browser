// ---- Preview Modal, Text/Edit Mode & Dirty Guards ----

let previewShakeTimer = 0;
let previewDirtyFlashTimer = 0;
let previewGuardToastAt = 0;
let previewGuardToastMsg = "";
let previewGuardToastNode = null;

function _clearPreviewShake() {
    if (previewShakeTimer) {
        clearTimeout(previewShakeTimer);
        previewShakeTimer = 0;
    }
    if (previewDirtyFlashTimer) {
        clearTimeout(previewDirtyFlashTimer);
        previewDirtyFlashTimer = 0;
    }
    if (el.previewDialog) el.previewDialog.classList.remove("is-shaking");
    if (el.previewDirtyBadge) el.previewDirtyBadge.classList.remove("is-attention");
    if (previewGuardToastNode && previewGuardToastNode.isConnected) {
        previewGuardToastNode.remove();
    }
    previewGuardToastNode = null;
    previewGuardToastMsg = "";
    previewGuardToastAt = 0;
}

function shakePreviewDialog() {
    if (!el.previewDialog) return;
    if (previewShakeTimer) {
        clearTimeout(previewShakeTimer);
        previewShakeTimer = 0;
    }
    el.previewDialog.classList.remove("is-shaking");
    void el.previewDialog.offsetWidth;
    el.previewDialog.classList.add("is-shaking");
    previewShakeTimer = setTimeout(() => {
        previewShakeTimer = 0;
        if (el.previewDialog) el.previewDialog.classList.remove("is-shaking");
    }, 420);
}

function _showPreviewGuardToast(msg) {
    const now = Date.now();
    if (previewGuardToastNode && previewGuardToastNode.isConnected && previewGuardToastMsg === msg) {
        return;
    }
    if (previewGuardToastMsg === msg && now - previewGuardToastAt < 1500) {
        return;
    }
    if (previewGuardToastNode && previewGuardToastNode.isConnected) {
        previewGuardToastNode.remove();
    }
    syncToastHost();
    const node = document.createElement("div");
    node.className = "toast warn";
    node.textContent = msg;
    el.toastContainer.appendChild(node);
    previewGuardToastNode = node;
    previewGuardToastMsg = msg;
    previewGuardToastAt = now;
    setTimeout(() => {
        if (node.isConnected) node.remove();
        if (previewGuardToastNode === node) {
            previewGuardToastNode = null;
            previewGuardToastMsg = "";
        }
    }, 3400);
}

function _setEditorPhase(phase) {
    const next = (phase === "editing" || phase === "saving" || phase === "conflict" || phase === "reloading")
        ? phase
        : "viewing";
    state.editorPhase = next;
    state.previewEditing = next !== "viewing";
    const ta = document.getElementById("preview-editor-textarea");
    const isReloading = next === "reloading";
    if (ta) {
        ta.readOnly = isReloading;
        ta.setAttribute("aria-busy", isReloading ? "true" : "false");
        ta.classList.toggle("is-reloading", isReloading);
    }
    if (el.previewSaveBtn) {
        el.previewSaveBtn.disabled = isReloading || Boolean(state.previewSaveInFlight);
    }
    if (el.previewCancelEditBtn) {
        el.previewCancelEditBtn.disabled = isReloading;
    }
}

function _resetPreviewChrome() {
    hideNameTooltip();
    teardownImageViewer();
    teardownHexViewer();
    setPreviewFullscreen(false);
    _clearPreviewShake();
    previewShaReqId += 1;
    previewExifReqId += 1;
    previewImgReqId += 1;
    state.previewSessionId += 1;
    state.previewViewReqId += 1;
    state.editorDraftEpoch += 1;
    state.previewTail = false;
    state.previewTruncated = false;
    state.previewEditable = false;
    state.previewIsBinary = false;
    state.previewEditBaseline = "";
    state.previewRev = "";
    state.previewEol = "None";
    state.previewBom = false;
    state.previewCanLoadFullEdit = false;
    state.previewEditBlockedReason = "";
    state.previewHardLinkCount = 1;
    state.previewSaveInFlight = false;
    state.previewInFlightText = null;
    state.previewInFlightPromise = null;
    state.previewQueuedSave = null;
    _setEditorPhase("viewing");
    state.previewMode = "text";
    state.previewShaPath = "";
    state.previewShaRev = "";
    state.previewShaDigest = "";
    state.previewExifPath = "";
    state.previewExifData = null;
    state.previewExifOpen = false;
    el.previewDialog.classList.remove("has-exif-open");
    el.previewEditBtn.disabled = false;
    el.previewEditBtn.textContent = "Edit";
    el.previewSaveBtn.disabled = false;
    if (el.previewDirtyBadge) el.previewDirtyBadge.hidden = true;
    if (el.previewCancelEditBtn) {
        el.previewCancelEditBtn.hidden = true;
        el.previewCancelEditBtn.disabled = false;
    }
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

function _encodedEditByteLength(text, eol, bom) {
    let out = String(text ?? "");
    if (eol === "CRLF") out = out.replace(/\r\n/g, "\n").replace(/\r/g, "\n").replace(/\n/g, "\r\n");
    else if (eol === "CR") out = out.replace(/\r\n/g, "\n").replace(/\n/g, "\r");
    const len = typeof TextEncoder === "function" ? new TextEncoder().encode(out).length : new Blob([out]).size;
    return len + (bom ? 3 : 0);
}

function _applyPreviewTextNotice(data, tail) {
    if (data.truncated) {
        el.previewHeadBtn.hidden = false;
        el.previewTailBtn.hidden = false;
        el.previewHeadBtn.classList.toggle("active", !tail);
        el.previewTailBtn.classList.toggle("active", tail);
        const capLabel = humanSize(state.info.max_preview_bytes || 524288);
        const sizeLabel = humanSize(data.size);
        let msg = tail
            ? `Showing last ${capLabel} of ${sizeLabel}.`
            : `Showing first ${capLabel} of ${sizeLabel}.`;
        if (data.can_load_full_edit) msg += " Click Edit to load the full file.";
        else if (data.edit_blocked_reason === "symlink") msg += " Read-only symlink.";
        else if (data.edit_blocked_reason === "too_large") msg += " Exceeds edit limit (read-only).";
        el.previewNotice.hidden = false;
        el.previewNotice.textContent = msg;
        return;
    }
    el.previewHeadBtn.hidden = true;
    el.previewTailBtn.hidden = true;
    if (data.edit_blocked_reason === "symlink") {
        el.previewNotice.hidden = false;
        el.previewNotice.textContent = `Read-only symlink \u2192 ${data.symlink_target || "target"} (open target directly to edit).`;
    } else if (data.lossy || data.edit_blocked_reason === "lossy_utf8") {
        el.previewNotice.hidden = false;
        el.previewNotice.textContent = "Non-UTF-8 file \u2014 read-only preview.";
    } else if (data.edit_blocked_reason === "mixed_eol") {
        el.previewNotice.hidden = false;
        el.previewNotice.textContent = "Mixed line endings \u2014 read-only preview.";
    } else {
        el.previewNotice.hidden = true;
    }
}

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

async function loadTextPreview(entry, tail, { preserveEditorOnError = false } = {}) {
    teardownHexViewer();
    const sessionId = state.previewSessionId;
    const viewReqId = (state.previewViewReqId += 1);
    const keepEditor = Boolean(preserveEditorOnError && isEditorActive());
    let reloadStartEpoch = state.editorDraftEpoch;
    let reloadStartText = "";
    if (!keepEditor) {
        state.previewMode = "text";
        state.previewTail = tail;
        state.editorDraftEpoch += 1;
        _setEditorPhase("viewing");
        state.previewEditBaseline = "";
        syncPreviewDirtyBadge();
    } else {
        const curTa = document.getElementById("preview-editor-textarea");
        reloadStartText = curTa ? curTa.value : "";
        reloadStartEpoch = state.editorDraftEpoch;
        _setEditorPhase("reloading");
        el.previewNotice.hidden = false;
        el.previewNotice.textContent = "Reloading latest version from disk...";
    }
    try {
        const data = await apiGet(
            "/_tfb/api/text?path=" + encodeURIComponent(entry.path) + "&tail=" + (tail ? "1" : "0")
        );
        if (sessionId !== state.previewSessionId || viewReqId !== state.previewViewReqId) return false;
        if (!state.previewEntry || state.previewEntry.path !== entry.path) return false;
        if (keepEditor) {
            const liveTa = document.getElementById("preview-editor-textarea");
            const draftChanged = state.editorDraftEpoch !== reloadStartEpoch
                || Boolean(liveTa && liveTa.value !== reloadStartText);
            if (draftChanged) {
                _setEditorPhase("conflict");
                const applyLatest = await openConfirm({
                    title: "Draft changed during reload",
                    message: `New edits were made to "${entry.name}" while reloading. Apply the latest disk version and discard those edits?`,
                    confirmText: "Reload latest",
                    cancelText: "Keep editing",
                    danger: true,
                });
                if (sessionId !== state.previewSessionId || viewReqId !== state.previewViewReqId) return false;
                if (!applyLatest) {
                    _setEditorPhase("editing");
                    el.previewNotice.hidden = false;
                    el.previewNotice.textContent = "Reload canceled \u2014 your draft is preserved.";
                    return false;
                }
            }
            state.previewMode = "text";
            state.previewTail = tail;
            state.editorDraftEpoch += 1;
            _setEditorPhase("viewing");
            state.previewEditBaseline = "";
            syncPreviewDirtyBadge();
        }
        if (data.binary) {
            state.previewIsBinary = true;
            renderBinarySummaryCard(entry, "Binary content detected");
            return true;
        }
        state.previewIsBinary = false;
        state.previewRev = data.rev || entry.rev || "";
        state.previewEol = data.eol || "None";
        state.previewBom = Boolean(data.bom);
        state.previewTruncated = Boolean(data.truncated);
        state.previewEditable = Boolean(data.editable);
        state.previewCanLoadFullEdit = Boolean(data.can_load_full_edit);
        state.previewEditBlockedReason = data.edit_blocked_reason || "";
        state.previewHardLinkCount = data.hard_link_count || 1;
        state.previewRawText = (data.editable && !data.lossy) ? normalizeEditorText(data.content) : data.content;
        el.previewWrapBtn.hidden = false;
        el.previewCopyBtn.hidden = false;
        el.previewEditBtn.disabled = false;
        el.previewEditBtn.textContent = "Edit";
        el.previewEditBtn.hidden = !(state.previewEditable || state.previewCanLoadFullEdit);
        if (el.previewCancelEditBtn) el.previewCancelEditBtn.hidden = true;
        el.previewSaveBtn.hidden = true;
        if (el.previewHexBtn) {
            el.previewHexBtn.hidden = false;
            _syncHexBtn();
        }
        _applyPreviewTextNotice(data, tail);
        renderTextPreviewContent();
        return true;
    } catch (err) {
        if (sessionId !== state.previewSessionId || viewReqId !== state.previewViewReqId) return false;
        if (keepEditor) {
            _setEditorPhase(state.previewSaveInFlight ? "saving" : "editing");
            el.previewNotice.hidden = false;
            el.previewNotice.textContent = formatApiError(err, "Reload failed") + " \u2014 your unsaved changes are still here.";
            toast(formatApiError(err, "Failed to reload latest version"), "error");
            return false;
        }
        el.previewBody.innerHTML = "";
        el.previewNotice.hidden = false;
        el.previewNotice.textContent = formatApiError(err, "Failed to load preview");
        return false;
    }
}

async function enterEditMode() {
    const entry = state.previewEntry;
    if (!entry || isEditorActive()) return;
    if (state.previewCanLoadFullEdit) {
        const sessionId = state.previewSessionId;
        const viewReqId = (state.previewViewReqId += 1);
        el.previewEditBtn.disabled = true;
        el.previewEditBtn.textContent = "Loading...";
        try {
            const data = await apiGet("/_tfb/api/text?path=" + encodeURIComponent(entry.path) + "&mode=edit");
            if (sessionId !== state.previewSessionId || viewReqId !== state.previewViewReqId) return;
            state.previewRev = data.rev || "";
            state.previewEol = data.eol || "None";
            state.previewBom = Boolean(data.bom);
            state.previewTruncated = false;
            state.previewEditable = true;
            state.previewCanLoadFullEdit = false;
            state.previewEditBlockedReason = "";
            state.previewHardLinkCount = data.hard_link_count || 1;
            state.previewRawText = normalizeEditorText(data.content);
            el.previewNotice.hidden = true;
            el.previewEditBtn.disabled = false;
            el.previewEditBtn.textContent = "Edit";
            state.editorDraftEpoch += 1;
            _setEditorPhase("editing");
            renderTextPreviewContent();
        } catch (err) {
            if (sessionId !== state.previewSessionId || viewReqId !== state.previewViewReqId) return;
            el.previewEditBtn.disabled = false;
            el.previewEditBtn.textContent = "Edit";
            el.previewNotice.hidden = false;
            el.previewNotice.textContent = formatApiError(err, "Failed to load full file for edit");
            toast(formatApiError(err, "Failed to load full file for edit"), "error");
        }
        return;
    }
    if (!state.previewEditable || state.previewTruncated) return;
    state.previewViewReqId += 1;
    state.editorDraftEpoch += 1;
    _setEditorPhase("editing");
    renderTextPreviewContent();
}

function renderTextPreviewContent() {
    el.previewWrapBtn.textContent = state.previewWrap ? "Wrap: On" : "Wrap: Off";
    el.previewWrapBtn.classList.toggle("active", state.previewWrap);
    el.previewBody.innerHTML = "";
    if (isEditorActive()) {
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
        ta.addEventListener("input", () => {
            if (state.editorPhase === "reloading") return;
            state.editorDraftEpoch += 1;
            syncPreviewDirtyBadge();
        });
        el.previewBody.appendChild(ta);
        _setEditorPhase(state.editorPhase);
        syncPreviewDirtyBadge();
        ta.focus();
    } else {
        state.previewEditBaseline = "";
        syncPreviewDirtyBadge();
        el.previewWrapBtn.hidden = false;
        el.previewCopyBtn.hidden = false;
        if (el.previewCancelEditBtn) el.previewCancelEditBtn.hidden = true;
        el.previewSaveBtn.hidden = true;
        el.previewEditBtn.hidden = !(state.previewEditable || state.previewCanLoadFullEdit);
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

async function _saveDraftAsCopy(entry, text, eol, bom) {
    let out = String(text ?? "");
    if (eol === "CRLF") out = out.replace(/\r\n/g, "\n").replace(/\r/g, "\n").replace(/\n/g, "\r\n");
    else if (eol === "CR") out = out.replace(/\r\n/g, "\n").replace(/\n/g, "\r");
    const parts = bom ? [new Uint8Array([0xEF, 0xBB, 0xBF]), out] : [out];
    const dot = entry.name.lastIndexOf(".");
    const copyName = dot > 0
        ? entry.name.slice(0, dot) + " (conflict copy)" + entry.name.slice(dot)
        : entry.name + " (conflict copy)";
    const targetParent = parentDirOf(entry.path);
    const url = "/_tfb/api/upload?path=" + encodeURIComponent(targetParent) + "&conflict=rename";
    const reqHeaders = {
        "Content-Type": "application/octet-stream",
        "X-TFB-Filename": encodeURIComponent(copyName),
        "X-TFB-Action": "1",
        "X-TFB-Client": CLIENT_ID,
    };
    let destId = "";
    if (targetParent === state.currentPath && state.currentDirId) {
        destId = state.currentDirId;
    } else if (targetParent === state.parentPath && state.parentDirId) {
        destId = state.parentDirId;
    } else if (state.breadcrumbDirIds && state.breadcrumbDirIds[targetParent]) {
        destId = state.breadcrumbDirIds[targetParent];
    } else {
        const parentEntry = resolveEntry(targetParent);
        if (parentEntry && parentEntry.dir_id) {
            destId = parentEntry.dir_id;
        } else {
            const listData = await apiGet("/_tfb/api/list?path=" + encodeURIComponent(targetParent));
            destId = (listData && listData.dir_id) || "";
        }
    }
    if (destId) {
        reqHeaders["X-TFB-Dest-Id"] = destId;
    }
    const resp = await fetch(url, {
        method: "POST",
        headers: reqHeaders,
        body: new Blob(parts, { type: "application/octet-stream" }),
    });
    const data = await resp.json().catch(() => ({ ok: false, error: "HTTP " + resp.status }));
    if (!resp.ok || !data.ok) {
        const err = new Error(data.error || ("HTTP " + resp.status));
        err.status = resp.status;
        err.data = data;
        throw err;
    }
    return (data.saved && data.saved[0]) || copyName;
}

async function saveTextPreview({ exitAfterSave = true, breakHardLinks = false, ignoreSecondaryData = false, snapshotText = null, expectedSessionId = null } = {}) {
    const entry = state.previewEntry;
    const ta = document.getElementById("preview-editor-textarea");
    if (!entry || !ta || !isEditorActive()) return false;
    if (state.editorPhase === "reloading") return false;
    if (expectedSessionId !== null && expectedSessionId !== state.previewSessionId) return false;
    if (state.previewTruncated) {
        toast("Cannot save a truncated preview", "error");
        return false;
    }

    const submittedText = snapshotText !== null ? snapshotText : ta.value;
    const maxBytes = state.info.max_edit_bytes || 2097152;
    const eol = state.previewEol;
    const bom = state.previewBom;
    if (_encodedEditByteLength(submittedText, eol, bom) > maxBytes) {
        toast(`Content exceeds inline edit limit (${humanSize(maxBytes)}) \u2014 draft preserved`, "error");
        return false;
    }

    if (state.previewSaveInFlight) {
        if (submittedText === state.previewInFlightText) {
            state.previewQueuedSave = null;
            return state.previewInFlightPromise || false;
        }
        if (
            state.previewQueuedSave &&
            state.previewQueuedSave.snapshotText === submittedText &&
            state.previewQueuedSave.breakHardLinks === Boolean(breakHardLinks) &&
            state.previewQueuedSave.ignoreSecondaryData === Boolean(ignoreSecondaryData)
        ) {
            return state.previewInFlightPromise || false;
        }
        state.previewQueuedSave = {
            snapshotText: submittedText,
            exitAfterSave: Boolean(exitAfterSave),
            breakHardLinks: Boolean(breakHardLinks),
            ignoreSecondaryData: Boolean(ignoreSecondaryData),
            expectedSessionId: state.previewSessionId,
        };
        return state.previewInFlightPromise || false;
    }

    const sessionId = state.previewSessionId;
    const expectedRev = state.previewRev;
    state.previewSaveInFlight = true;
    state.previewInFlightText = submittedText;
    _setEditorPhase("saving");

    const run = (async () => {
        try {
            const res = await apiPost("/_tfb/api/save", {
                path: entry.path,
                content: submittedText,
                expected_rev: expectedRev,
                eol,
                bom,
                break_hard_links: breakHardLinks,
                ignore_secondary_data: ignoreSecondaryData,
            });
            if (sessionId !== state.previewSessionId) return true;
            state.previewRawText = submittedText;
            state.previewEditBaseline = submittedText;
            if (res.rev) state.previewRev = res.rev;
            if (state.previewEntry && state.previewEntry.path === entry.path) {
                state.previewEntry = { ...state.previewEntry, rev: state.previewRev, size: res.size };
            }
            previewShaReqId += 1;
            state.previewShaPath = "";
            state.previewShaRev = "";
            state.previewShaDigest = "";
            hidePreviewShaBar();
            resetButtonFeedback(el.previewShaBtn);

            const liveTa = document.getElementById("preview-editor-textarea");
            const typedMore = Boolean(liveTa && liveTa.value !== submittedText);
            const queued = state.previewQueuedSave;
            state.previewSaveInFlight = false;
            state.previewInFlightText = null;
            state.previewInFlightPromise = null;
            state.previewQueuedSave = null;

            if (queued && queued.expectedSessionId === sessionId) {
                return saveTextPreview(queued);
            }
            if (typedMore) {
                _setEditorPhase("editing");
                syncPreviewDirtyBadge();
                toast("Saved \u2014 you have newer unsaved edits", "ok");
                loadDirectory(state.currentPath, { preserveScroll: true });
                return false;
            }
            if (exitAfterSave) {
                state.editorDraftEpoch += 1;
                _setEditorPhase("viewing");
                renderTextPreviewContent();
            } else {
                _setEditorPhase("editing");
                syncPreviewDirtyBadge();
            }
            toast("Saved " + entry.name, "ok");
            await loadDirectory(state.currentPath, { preserveScroll: true });
            return true;
        } catch (err) {
            if (sessionId !== state.previewSessionId) return false;
            state.previewSaveInFlight = false;
            state.previewInFlightText = null;
            state.previewInFlightPromise = null;
            state.previewQueuedSave = null;

            const code = err && err.data && err.data.code;
            if (err && err.status === 409 && code === "hard_link_split") {
                _setEditorPhase("conflict");
                const count = (err.data && err.data.hard_link_count) || 2;
                const ok = await openConfirm({
                    title: "Hard-linked file",
                    message: `"${entry.name}" has ${count} hard links. Saving will unlink it so other hard links keep the old content.`,
                    confirmText: "Break link & save",
                    danger: true,
                });
                if (sessionId !== state.previewSessionId) return false;
                if (ok) {
                    return saveTextPreview({ exitAfterSave, breakHardLinks: true, ignoreSecondaryData, snapshotText: submittedText, expectedSessionId: sessionId });
                }
                _setEditorPhase("editing");
                return false;
            }
            if (err && err.status === 409 && code === "secondary_data_unsupported" && !ignoreSecondaryData) {
                _setEditorPhase("conflict");
                const ok = await _confirmIgnoreSecondaryData("Save", err);
                if (sessionId !== state.previewSessionId) return false;
                if (ok) {
                    return saveTextPreview({ exitAfterSave, breakHardLinks, ignoreSecondaryData: true, snapshotText: submittedText, expectedSessionId: sessionId });
                }
                _setEditorPhase("editing");
                return false;
            }
            if ((err && err.status === 409 && (code === "conflict" || code === "file_changed")) || (err && err.status === 404)) {
                _setEditorPhase("conflict");
                const choice = await openConfirmChoice({
                    title: err.status === 404 ? "File no longer exists on disk" : "File changed on disk",
                    message: err.status === 404
                        ? `"${entry.name}" was moved or deleted outside this editor. Your draft is preserved.`
                        : `"${entry.name}" was modified outside this editor. Your draft is preserved.`,
                    confirmText: "Save as copy",
                    altText: "Reload latest",
                    cancelText: "Keep editing",
                });
                if (sessionId !== state.previewSessionId) return false;
                if (choice === "confirm") {
                    _setEditorPhase("editing");
                    try {
                        const liveTa = document.getElementById("preview-editor-textarea");
                        const draftText = liveTa ? liveTa.value : submittedText;
                        const savedPath = await _saveDraftAsCopy(entry, draftText, eol, bom);
                        toast("Saved draft copy: " + savedPath, "ok");
                        await loadDirectory(state.currentPath, { preserveScroll: true });
                    } catch (copyErr) {
                        toast(formatApiError(copyErr, "Failed to save copy"), "error");
                    }
                    return false;
                }
                if (choice === "alt") {
                    await loadTextPreview(entry, false, { preserveEditorOnError: true });
                    return false;
                }
                _setEditorPhase("editing");
                return false;
            }
            _setEditorPhase("editing");
            toast(formatApiError(err, "Save failed"), "error");
            return false;
        }
    })();

    state.previewInFlightPromise = run;
    return run;
}

async function requestExitPreview(action) {
    if (state.editorPhase === "reloading") {
        if (action !== "close") return;
        const reqSessionId = state.previewSessionId;
        const discardReload = await openConfirm({
            title: "Reload in progress",
            message: "Latest version is still reloading from disk. Close preview and discard?",
            confirmText: "Close & discard",
            cancelText: "Wait",
            danger: true,
        });
        if (reqSessionId !== state.previewSessionId || !discardReload) return;
        state.previewSessionId += 1;
        state.previewViewReqId += 1;
        state.editorDraftEpoch += 1;
        _setEditorPhase("viewing");
        closePreview();
        return;
    }
    if (isPreviewDirty() || state.previewSaveInFlight) {
        const reqSessionId = state.previewSessionId;
        const name = state.previewEntry ? state.previewEntry.name : "file";
        const inFlightNote = state.previewSaveInFlight ? " A save is still in progress." : "";
        const choice = await openConfirmChoice({
            title: state.previewSaveInFlight ? "Save in progress" : "Unsaved changes",
            message: state.previewSaveInFlight && !isPreviewDirty()
                ? `Saving "${name}" is still in progress. Close anyway?`
                : `Save changes to "${name}" before leaving edit mode?${inFlightNote}`,
            confirmText: action === "close" ? "Save & close" : "Save & exit",
            altText: "Discard",
            cancelText: "Keep editing",
            altDanger: true,
        });
        if (reqSessionId !== state.previewSessionId) return;
        if (choice === "cancel") return;
        if (choice === "confirm") {
            const saved = await saveTextPreview();
            if (!saved) return;
        } else {
            state.previewSessionId += 1;
            state.previewViewReqId += 1;
            state.editorDraftEpoch += 1;
            state.previewSaveInFlight = false;
            state.previewInFlightText = null;
            state.previewInFlightPromise = null;
            state.previewQueuedSave = null;
            _setEditorPhase("viewing");
            state.previewEditBaseline = "";
            syncPreviewDirtyBadge();
        }
    }
    if (action === "close") {
        closePreview();
    } else if (action === "exit-edit") {
        state.editorDraftEpoch += 1;
        _setEditorPhase("viewing");
        state.previewEditBaseline = "";
        renderTextPreviewContent();
    } else if (action === "switch-hex" && state.previewEntry) {
        state.previewViewReqId += 1;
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
    if (!isEditorActive()) renderTextPreviewContent();
});
el.previewCopyBtn.addEventListener("click", async () => {
    const ok = await copyText(state.previewRawText, "Copied preview content");
    if (ok) flashButtonCopied(el.previewCopyBtn);
});
el.previewEditBtn.addEventListener("click", () => { enterEditMode(); });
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
    if (isPreviewDirty() || state.previewSaveInFlight || state.editorPhase === "reloading") {
        ev.preventDefault();
        requestExitPreview("close");
    }
});

el.previewDialog.addEventListener("animationend", (ev) => {
    if (ev.target !== el.previewDialog || ev.animationName !== "modalShake") return;
    if (previewShakeTimer) {
        clearTimeout(previewShakeTimer);
        previewShakeTimer = 0;
    }
    el.previewDialog.classList.remove("is-shaking");
});

bindDialogBackdropClick(el.previewDialog, () => {
    if (state.previewFullscreen) return;
    const isReloading = state.editorPhase === "reloading";
    const isSaving = Boolean(state.previewSaveInFlight);
    const isDirty = isPreviewDirty();
    if (!isDirty && !isSaving && !isReloading) {
        closePreview();
        return;
    }
    shakePreviewDialog();
    const msg = isReloading
        ? "Reload in progress \u2014 wait or click Close"
        : (isSaving
            ? "Save in progress \u2014 please wait"
            : "Unsaved changes \u2014 save or discard before closing");
    _showPreviewGuardToast(msg);
    if (isDirty && el.previewDirtyBadge) {
        if (previewDirtyFlashTimer) {
            clearTimeout(previewDirtyFlashTimer);
            previewDirtyFlashTimer = 0;
        }
        el.previewDirtyBadge.classList.remove("is-attention");
        void el.previewDirtyBadge.offsetWidth;
        el.previewDirtyBadge.classList.add("is-attention");
        previewDirtyFlashTimer = setTimeout(() => {
            previewDirtyFlashTimer = 0;
            if (el.previewDirtyBadge) el.previewDirtyBadge.classList.remove("is-attention");
        }, 700);
    }
    const ta = document.getElementById("preview-editor-textarea");
    if (ta && isEditorActive()) {
        ta.focus({ preventScroll: true });
    }
});

el.previewDialog.addEventListener("keydown", (ev) => {
    if (getTopOpenDialog() !== el.previewDialog) return;
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "s" && isEditorActive()) {
        ev.preventDefault();
        if (state.editorPhase === "reloading" || state.editorPhase === "conflict") return;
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
