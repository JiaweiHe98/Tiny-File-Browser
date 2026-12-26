// ---- Preview Modal, Fullscreen, SHA-256 Bar, Image Viewer Pro & EXIF Drawer ----

const ALPHA_IMAGE_EXTS = new Set([".png", ".svg", ".webp", ".gif", ".ico", ".avif"]);
let previewShaReqId = 0;
let previewExifReqId = 0;
let imgResizeObserver = null;

const imgState = {
    active: false,
    scale: 1,
    fitScale: 1,
    fitMode: true,
    tx: 0,
    ty: 0,
    gridOn: false,
    dragging: false,
    pointerId: null,
    dragStartX: 0,
    dragStartY: 0,
    dragOriginTx: 0,
    dragOriginTy: 0,
    stageEl: null,
    imgEl: null,
    zoomLabelEl: null,
    gridBtnEl: null,
    exifBtnEl: null,
    exifDrawerEl: null,
    exifBodyEl: null,
    exifFooterEl: null,
};

function hidePreviewShaBar() {
    el.previewShaBar.hidden = true;
    el.previewShaValue.textContent = "";
}

function invalidatePreviewCaches() {
    previewShaReqId += 1;
    previewExifReqId += 1;
    state.previewShaPath = "";
    state.previewShaDigest = "";
    state.previewExifPath = "";
    state.previewExifData = null;
    hidePreviewShaBar();
    if (imgState.active && state.previewExifOpen && state.previewEntry) {
        loadExifForCurrentImage(state.previewEntry);
    }
}

function setPreviewFullscreen(enabled) {
    state.previewFullscreen = Boolean(enabled);
    el.previewDialog.classList.toggle("is-fullscreen", state.previewFullscreen);
    if (el.previewFullscreenBtn) {
        el.previewFullscreenBtn.setAttribute("aria-pressed", state.previewFullscreen ? "true" : "false");
        const label = state.previewFullscreen ? "Exit fullscreen" : "Enter fullscreen";
        el.previewFullscreenBtn.setAttribute("aria-label", label);
        el.previewFullscreenBtn.title = state.previewFullscreen ? "Exit fullscreen (f)" : "Fullscreen (f)";
    }
}

async function showChecksum(entry, { fromPreview = false, triggerBtn = null } = {}) {
    if (!entry) return;
    if (fromPreview && state.previewShaPath === entry.path && state.previewShaDigest) {
        el.previewShaValue.textContent = state.previewShaDigest;
        el.previewShaBar.hidden = false;
        const ok = await copyText(state.previewShaDigest, "SHA-256 copied: " + state.previewShaDigest.slice(0, 16) + "...");
        if (ok && triggerBtn) flashButtonCopied(triggerBtn, { label: "\u2713 Copied", duration: 2000 });
        return;
    }

    const reqId = (previewShaReqId += 1);
    const prevLabel = triggerBtn ? triggerBtn.textContent : "";
    if (fromPreview && triggerBtn) {
        resetButtonFeedback(triggerBtn);
        triggerBtn.disabled = true;
        triggerBtn.textContent = "Hashing...";
    } else {
        toast("Computing SHA-256...");
    }

    try {
        const data = await apiGet("/_tfb/api/checksum?path=" + encodeURIComponent(entry.path));
        if (fromPreview && (reqId !== previewShaReqId || !state.previewEntry || state.previewEntry.path !== entry.path)) {
            return;
        }
        if (fromPreview) {
            state.previewShaPath = entry.path;
            state.previewShaDigest = data.digest;
            el.previewShaValue.textContent = data.digest;
            el.previewShaBar.hidden = false;
        }
        if (fromPreview && triggerBtn) {
            triggerBtn.disabled = false;
            triggerBtn.textContent = prevLabel || "SHA-256";
        }
        const ok = await copyText(data.digest, "SHA-256 copied: " + data.digest.slice(0, 16) + "...");
        if (ok && fromPreview && triggerBtn) {
            flashButtonCopied(triggerBtn, { label: "\u2713 Copied", duration: 2000 });
        }
    } catch (err) {
        if (fromPreview && triggerBtn && reqId === previewShaReqId) {
            triggerBtn.disabled = false;
            triggerBtn.textContent = prevLabel || "SHA-256";
        }
        if (!fromPreview || reqId === previewShaReqId) {
            toast(err.message, "error");
        }
    }
}

function teardownImageViewer() {
    if (imgResizeObserver) {
        imgResizeObserver.disconnect();
        imgResizeObserver = null;
    }
    imgState.active = false;
    imgState.dragging = false;
    imgState.pointerId = null;
    imgState.stageEl = null;
    imgState.imgEl = null;
    imgState.zoomLabelEl = null;
    imgState.gridBtnEl = null;
    imgState.exifBtnEl = null;
    imgState.exifDrawerEl = null;
    imgState.exifBodyEl = null;
    imgState.exifFooterEl = null;
    el.previewBody.classList.remove("is-image-mode");
}

function cleanupPreviewState() {
    hideNameTooltip();
    teardownImageViewer();
    setPreviewFullscreen(false);
    previewShaReqId += 1;
    previewExifReqId += 1;
    state.previewEntry = null;
    state.previewEditing = false;
    state.previewShaPath = "";
    state.previewShaDigest = "";
    state.previewExifPath = "";
    state.previewExifData = null;
    state.previewExifOpen = false;
    hidePreviewShaBar();
    resetButtonFeedback(el.previewShaBtn);
    resetButtonFeedback(el.previewCopyBtn);
    resetButtonFeedback(el.previewShaCopyBtn);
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

function _applyImageTransform(animate = false) {
    if (!imgState.imgEl) return;
    imgState.imgEl.classList.toggle("is-animating", Boolean(animate));
    imgState.imgEl.style.transform = `translate3d(${imgState.tx}px, ${imgState.ty}px, 0) scale(${imgState.scale})`;
    if (imgState.zoomLabelEl) {
        imgState.zoomLabelEl.textContent = Math.round(imgState.scale * 100) + "%";
    }
}

function _computeFitScale() {
    if (!imgState.stageEl || !imgState.imgEl) return 1;
    const sw = Math.max(1, imgState.stageEl.clientWidth - 16);
    const sh = Math.max(1, imgState.stageEl.clientHeight - 16);
    const nw = imgState.imgEl.naturalWidth || 1;
    const nh = imgState.imgEl.naturalHeight || 1;
    return Math.max(0.1, Math.min(sw / nw, sh / nh, 1));
}

function setImageFit(animate = true) {
    if (!imgState.active) return;
    imgState.fitScale = _computeFitScale();
    imgState.scale = imgState.fitScale;
    imgState.tx = 0;
    imgState.ty = 0;
    imgState.fitMode = true;
    _applyImageTransform(animate);
}

function setImageZoomAt(nextScale, clientX = null, clientY = null, animate = false) {
    if (!imgState.active || !imgState.stageEl) return;
    const clamped = Math.max(0.1, Math.min(8.0, nextScale));
    if (clientX !== null && clientY !== null) {
        const rect = imgState.stageEl.getBoundingClientRect();
        const cx = clientX - (rect.left + rect.width / 2);
        const cy = clientY - (rect.top + rect.height / 2);
        const ratio = clamped / imgState.scale;
        imgState.tx = cx - (cx - imgState.tx) * ratio;
        imgState.ty = cy - (cy - imgState.ty) * ratio;
    }
    imgState.scale = clamped;
    imgState.fitMode = false;
    _applyImageTransform(animate);
}

function toggleImageGrid() {
    if (!imgState.active || !imgState.imgEl) return;
    imgState.gridOn = !imgState.gridOn;
    imgState.imgEl.classList.toggle("has-grid", imgState.gridOn);
    if (imgState.gridBtnEl) {
        imgState.gridBtnEl.classList.toggle("active", imgState.gridOn);
        imgState.gridBtnEl.setAttribute("aria-pressed", imgState.gridOn ? "true" : "false");
    }
}

function _formatExifCopyAll(data) {
    const lines = [];
    for (const group of data.groups || []) {
        lines.push(`[${group.title}]`);
        for (const [k, v] of group.items || []) {
            lines.push(`${k}: ${v}`);
        }
    }
    return lines.join("\n");
}

function renderExifDrawer(data, errorMsg = "") {
    if (!imgState.exifBodyEl || !imgState.exifFooterEl) return;
    imgState.exifBodyEl.innerHTML = "";
    imgState.exifFooterEl.innerHTML = "";

    if (errorMsg) {
        const p = document.createElement("p");
        p.className = "muted-meta";
        p.textContent = errorMsg;
        imgState.exifBodyEl.appendChild(p);
        return;
    }
    if (!data) {
        const p = document.createElement("p");
        p.className = "muted-meta";
        p.textContent = "Loading metadata...";
        imgState.exifBodyEl.appendChild(p);
        return;
    }

    const groups = data.groups || [];
    for (const group of groups) {
        const sec = document.createElement("div");
        const title = document.createElement("h4");
        title.className = "exif-group-title";
        title.textContent = group.title;
        sec.appendChild(title);
        const dl = document.createElement("dl");
        dl.className = "exif-dl";
        for (const [k, v] of group.items || []) {
            const dt = document.createElement("dt");
            dt.textContent = k;
            const dd = document.createElement("dd");
            dd.textContent = v;
            dl.appendChild(dt);
            dl.appendChild(dd);
        }
        sec.appendChild(dl);
        imgState.exifBodyEl.appendChild(sec);
    }

    if (!data.has_exif) {
        const p = document.createElement("p");
        p.className = "muted-meta";
        p.textContent = "No EXIF metadata found";
        imgState.exifBodyEl.appendChild(p);
    }

    if (data.gps && data.gps.text) {
        const gpsBtn = document.createElement("button");
        gpsBtn.type = "button";
        gpsBtn.className = "button compact-btn";
        gpsBtn.textContent = "Copy GPS";
        gpsBtn.addEventListener("click", async () => {
            const ok = await copyText(data.gps.text, "GPS coordinates copied");
            if (ok) flashButtonCopied(gpsBtn);
        });
        imgState.exifFooterEl.appendChild(gpsBtn);
    }

    if (groups.length) {
        const allBtn = document.createElement("button");
        allBtn.type = "button";
        allBtn.className = "button compact-btn";
        allBtn.textContent = "Copy all";
        allBtn.addEventListener("click", async () => {
            const ok = await copyText(_formatExifCopyAll(data), "EXIF metadata copied");
            if (ok) flashButtonCopied(allBtn);
        });
        imgState.exifFooterEl.appendChild(allBtn);
    }
}

async function loadExifForCurrentImage(entry) {
    if (!entry || !imgState.active) return;
    if (state.previewExifPath === entry.path && state.previewExifData) {
        renderExifDrawer(state.previewExifData);
        return;
    }
    const reqId = (previewExifReqId += 1);
    renderExifDrawer(null);
    try {
        const data = await apiGet("/_tfb/api/exif?path=" + encodeURIComponent(entry.path));
        if (reqId !== previewExifReqId || !imgState.active || !state.previewEntry || state.previewEntry.path !== entry.path) {
            return;
        }
        state.previewExifPath = entry.path;
        state.previewExifData = data;
        renderExifDrawer(data);
    } catch (err) {
        if (reqId !== previewExifReqId || !imgState.active) return;
        renderExifDrawer(null, err.message || "Failed to read metadata");
    }
}

function toggleExifDrawer() {
    if (!imgState.active || !imgState.exifDrawerEl || !state.previewEntry) return;
    state.previewExifOpen = !state.previewExifOpen;
    imgState.exifDrawerEl.hidden = !state.previewExifOpen;
    if (imgState.exifBtnEl) {
        imgState.exifBtnEl.classList.toggle("active", state.previewExifOpen);
        imgState.exifBtnEl.setAttribute("aria-pressed", state.previewExifOpen ? "true" : "false");
    }
    if (state.previewExifOpen) {
        loadExifForCurrentImage(state.previewEntry);
    }
    if (imgState.fitMode) {
        requestAnimationFrame(() => setImageFit(true));
    }
}

function mountImagePreview(entry, rawUrl) {
    teardownImageViewer();
    imgState.active = true;
    state.previewExifOpen = false;
    el.previewBody.classList.add("is-image-mode");
    el.previewBody.innerHTML = "";

    const dotIdx = entry.name.lastIndexOf(".");
    const ext = dotIdx >= 0 ? entry.name.slice(dotIdx).toLowerCase() : "";
    imgState.gridOn = ALPHA_IMAGE_EXTS.has(ext);

    const workspace = document.createElement("div");
    workspace.className = "preview-image-workspace";

    const stage = document.createElement("div");
    stage.className = "preview-image-stage";

    const img = document.createElement("img");
    img.id = "preview-image";
    img.src = rawUrl;
    img.alt = "";
    img.draggable = false;
    if (imgState.gridOn) img.classList.add("has-grid");
    stage.appendChild(img);

    const toolbar = document.createElement("div");
    toolbar.className = "preview-img-toolbar";
    toolbar.setAttribute("role", "toolbar");
    toolbar.setAttribute("aria-label", "Image controls");

    const mkBtn = (id, label, title, onClick, extraCls = "") => {
        const b = document.createElement("button");
        b.type = "button";
        b.id = id;
        b.className = "img-tb-btn" + (extraCls ? " " + extraCls : "");
        b.textContent = label;
        b.title = title;
        b.addEventListener("click", (ev) => { ev.stopPropagation(); onClick(); });
        toolbar.appendChild(b);
        return b;
    };
    const mkSep = () => {
        const s = document.createElement("span");
        s.className = "img-tb-sep";
        s.setAttribute("aria-hidden", "true");
        toolbar.appendChild(s);
    };

    mkBtn("preview-img-zoom-out", "\u2212", "Zoom out (-)", () => setImageZoomAt(imgState.scale / 1.25, null, null, true));
    const zoomLabel = mkBtn("preview-img-zoom-val", "100%", "Click to fit (0)", () => setImageFit(true), "img-tb-zoom");
    mkBtn("preview-img-zoom-in", "+", "Zoom in (+)", () => setImageZoomAt(imgState.scale * 1.25, null, null, true));
    mkSep();
    mkBtn("preview-img-fit-btn", "Fit", "Fit to view (0)", () => setImageFit(true));
    mkBtn("preview-img-actual-btn", "1:1", "Actual size (1)", () => setImageZoomAt(1.0, null, null, true));
    mkSep();
    const gridBtn = mkBtn("preview-img-grid-btn", "Grid", "Toggle transparency grid (g)", toggleImageGrid);
    gridBtn.setAttribute("aria-pressed", imgState.gridOn ? "true" : "false");
    if (imgState.gridOn) gridBtn.classList.add("active");
    mkSep();
    const exifBtn = mkBtn("preview-exif-btn", "EXIF", "Toggle metadata drawer (i)", toggleExifDrawer);
    exifBtn.setAttribute("aria-pressed", "false");

    for (const evName of ["pointerdown", "dblclick", "wheel"]) {
        toolbar.addEventListener(evName, (ev) => ev.stopPropagation());
    }
    stage.appendChild(toolbar);

    const drawer = document.createElement("aside");
    drawer.id = "preview-exif-drawer";
    drawer.className = "preview-exif-drawer";
    drawer.hidden = true;
    const exifHdr = document.createElement("div");
    exifHdr.className = "exif-header";
    const exifTitle = document.createElement("span");
    exifTitle.textContent = "Image Metadata";
    const exifClose = document.createElement("button");
    exifClose.type = "button";
    exifClose.className = "icon-button";
    exifClose.setAttribute("aria-label", "Close metadata drawer");
    exifClose.innerHTML = "&times;";
    exifClose.addEventListener("click", toggleExifDrawer);
    exifHdr.appendChild(exifTitle);
    exifHdr.appendChild(exifClose);
    const exifBody = document.createElement("div");
    exifBody.className = "exif-body";
    const exifFooter = document.createElement("div");
    exifFooter.className = "exif-footer";
    drawer.appendChild(exifHdr);
    drawer.appendChild(exifBody);
    drawer.appendChild(exifFooter);

    workspace.appendChild(stage);
    workspace.appendChild(drawer);
    el.previewBody.appendChild(workspace);

    imgState.stageEl = stage;
    imgState.imgEl = img;
    imgState.zoomLabelEl = zoomLabel;
    imgState.gridBtnEl = gridBtn;
    imgState.exifBtnEl = exifBtn;
    imgState.exifDrawerEl = drawer;
    imgState.exifBodyEl = exifBody;
    imgState.exifFooterEl = exifFooter;

    img.addEventListener("load", () => {
        if (!imgState.active || imgState.imgEl !== img) return;
        setImageFit(false);
    });
    if (img.complete && img.naturalWidth > 0) {
        setImageFit(false);
    }

    stage.addEventListener("wheel", (ev) => {
        ev.preventDefault();
        const factor = ev.deltaY < 0 ? 1.15 : 1 / 1.15;
        setImageZoomAt(imgState.scale * factor, ev.clientX, ev.clientY, false);
    }, { passive: false });

    stage.addEventListener("pointerdown", (ev) => {
        if (ev.button !== 0) return;
        imgState.dragging = true;
        imgState.pointerId = ev.pointerId;
        imgState.dragStartX = ev.clientX;
        imgState.dragStartY = ev.clientY;
        imgState.dragOriginTx = imgState.tx;
        imgState.dragOriginTy = imgState.ty;
        stage.classList.add("is-dragging");
        try { stage.setPointerCapture(ev.pointerId); } catch (_) {}
    });
    stage.addEventListener("pointermove", (ev) => {
        if (!imgState.dragging || ev.pointerId !== imgState.pointerId) return;
        imgState.tx = imgState.dragOriginTx + (ev.clientX - imgState.dragStartX);
        imgState.ty = imgState.dragOriginTy + (ev.clientY - imgState.dragStartY);
        imgState.fitMode = false;
        _applyImageTransform(false);
    });
    const endDrag = (ev) => {
        if (!imgState.dragging || (ev && ev.pointerId !== imgState.pointerId)) return;
        imgState.dragging = false;
        stage.classList.remove("is-dragging");
        if (ev) {
            try { stage.releasePointerCapture(ev.pointerId); } catch (_) {}
        }
        imgState.pointerId = null;
    };
    stage.addEventListener("pointerup", endDrag);
    stage.addEventListener("pointercancel", endDrag);

    stage.addEventListener("dblclick", (ev) => {
        if (imgState.fitMode || Math.abs(imgState.scale - imgState.fitScale) < 0.02) {
            const targetScale = imgState.fitScale >= 0.99 ? 2.0 : 1.0;
            setImageZoomAt(targetScale, ev.clientX, ev.clientY, true);
        } else {
            setImageFit(true);
        }
    });

    if (typeof ResizeObserver === "function") {
        imgResizeObserver = new ResizeObserver(() => {
            if (imgState.active && imgState.fitMode) {
                setImageFit(false);
            }
        });
        imgResizeObserver.observe(stage);
    }
}

async function openPreview(entry) {
    hideNameTooltip();
    teardownImageViewer();
    setPreviewFullscreen(false);
    previewShaReqId += 1;
    previewExifReqId += 1;
    state.previewEntry = entry;
    state.previewTail = false;
    state.previewEditing = false;
    state.previewShaPath = "";
    state.previewShaDigest = "";
    state.previewExifPath = "";
    state.previewExifData = null;
    state.previewExifOpen = false;
    hidePreviewShaBar();
    resetButtonFeedback(el.previewShaBtn);
    resetButtonFeedback(el.previewCopyBtn);
    resetButtonFeedback(el.previewShaCopyBtn);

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

    if (!el.previewDialog.open) openDialog(el.previewDialog);

    const rawUrl = "/_tfb/raw" + entry.href;
    if (entry.preview === "image") {
        mountImagePreview(entry, rawUrl);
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
        if (!state.previewEntry || state.previewEntry.path !== entry.path) return;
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
        previewShaReqId += 1;
        state.previewShaPath = "";
        state.previewShaDigest = "";
        hidePreviewShaBar();
        resetButtonFeedback(el.previewShaBtn);
        el.previewEditBtn.hidden = false;
        renderTextPreviewContent();
        toast("Saved " + entry.name, "ok");
        await loadDirectory(state.currentPath, { preserveScroll: true });
    } catch (err) {
        toast(err.message, "error");
    }
}

// Preview dialog events & 2-stage Escape
el.previewCloseBtn.addEventListener("click", closePreview);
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
el.previewSaveBtn.addEventListener("click", saveTextPreview);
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
    }
});

el.previewDialog.addEventListener("keydown", (ev) => {
    if (getTopOpenDialog() !== el.previewDialog) return;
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
    if (ev.key === "+" || ev.key === "=") {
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
