// ---- Preview Modal, Fullscreen, SHA-256 Bar, Image Gallery, Hex Mode & Dirty Edit Guard ----

const ALPHA_IMAGE_EXTS = new Set([".png", ".svg", ".webp", ".gif", ".ico", ".avif"]);
const HEX_PAGE_SIZE = 16384;
const GALLERY_PRELOAD_MAX_BYTES = 8 * 1024 * 1024;
let previewShaReqId = 0;
let previewExifReqId = 0;
let previewImgReqId = 0;
let previewHexReqId = 0;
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
    pointerType: "mouse",
    dragStartX: 0,
    dragStartY: 0,
    dragOriginTx: 0,
    dragOriginTy: 0,
    gestureBaseScale: 1,
    stageEl: null,
    imgEl: null,
    zoomLabelEl: null,
    gridBtnEl: null,
    exifBtnEl: null,
    exifDrawerEl: null,
    exifBodyEl: null,
    exifFooterEl: null,
    navPrevEl: null,
    navNextEl: null,
    counterEl: null,
};

const hexState = {
    active: false,
    offset: 0,
    total: 0,
    bytes: null,
    selAnchor: -1,
    selStart: -1,
    selEnd: -1,
    viewWrapEl: null,
    rangeInfoEl: null,
    copyBtnEl: null,
    prevBtnEl: null,
    firstBtnEl: null,
    nextBtnEl: null,
    lastBtnEl: null,
};

function hidePreviewShaBar() {
    el.previewShaBar.hidden = true;
    el.previewShaValue.textContent = "";
}

function isPreviewDirty() {
    if (!state.previewEditing) return false;
    const ta = document.getElementById("preview-editor-textarea");
    return Boolean(ta && ta.value !== state.previewEditBaseline);
}

function syncPreviewDirtyBadge() {
    if (el.previewDirtyBadge) {
        el.previewDirtyBadge.hidden = !isPreviewDirty();
    }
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

function _syncHexBtn() {
    if (!el.previewHexBtn) return;
    el.previewHexBtn.classList.toggle("active", hexState.active);
    el.previewHexBtn.setAttribute("aria-pressed", hexState.active ? "true" : "false");
    const isImg = state.previewEntry && state.previewEntry.preview === "image";
    el.previewHexBtn.textContent = hexState.active ? (isImg ? "Image" : (state.previewIsBinary ? "Summary" : "Text")) : "Hex";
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
    imgState.navPrevEl = null;
    imgState.navNextEl = null;
    imgState.counterEl = null;
    el.previewBody.classList.remove("is-image-mode");
}

function teardownHexViewer() {
    previewHexReqId += 1;
    hexState.active = false;
    hexState.bytes = null;
    hexState.selAnchor = -1;
    hexState.selStart = -1;
    hexState.selEnd = -1;
    hexState.viewWrapEl = null;
    hexState.rangeInfoEl = null;
    hexState.copyBtnEl = null;
    hexState.prevBtnEl = null;
    hexState.firstBtnEl = null;
    hexState.nextBtnEl = null;
    hexState.lastBtnEl = null;
}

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

// ---- Image Viewer Pro, Smooth Trackpad Zoom & Circular Gallery ----

function _normalizeWheelDeltaY(ev) {
    if (ev.deltaMode === 1) return ev.deltaY * 16;
    if (ev.deltaMode === 2) return ev.deltaY * (window.innerHeight || 800);
    return ev.deltaY;
}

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

function getGalleryImages() {
    return getVisibleEntries().filter((e) => e.preview === "image" && !e.broken && !e.escaped);
}

function _preloadGalleryNeighbors(gallery, idx) {
    if (gallery.length <= 1) return;
    const neighbors = [
        gallery[(idx - 1 + gallery.length) % gallery.length],
        gallery[(idx + 1) % gallery.length],
    ];
    for (const item of neighbors) {
        if (!item || (state.previewEntry && item.path === state.previewEntry.path)) continue;
        if (typeof item.size === "number" && item.size > GALLERY_PRELOAD_MAX_BYTES) continue;
        const pre = new Image();
        pre.src = "/_tfb/raw" + item.href;
    }
}

function _updateGalleryChrome(entry) {
    const gallery = getGalleryImages();
    const idx = gallery.findIndex((e) => e.path === entry.path);
    const showNav = gallery.length > 1 && idx >= 0;
    if (imgState.navPrevEl) imgState.navPrevEl.hidden = !showNav;
    if (imgState.navNextEl) imgState.navNextEl.hidden = !showNav;
    if (imgState.counterEl) {
        imgState.counterEl.hidden = !showNav;
        imgState.counterEl.textContent = showNav ? `${idx + 1} / ${gallery.length}` : "";
    }
    if (showNav) _preloadGalleryNeighbors(gallery, idx);
}

function switchImageInGallery(entry) {
    if (!entry || !imgState.active || !imgState.imgEl) return;
    const reqId = (previewImgReqId += 1);
    previewShaReqId += 1;
    previewExifReqId += 1;
    state.previewEntry = entry;
    state.previewShaPath = "";
    state.previewShaDigest = "";
    state.previewExifPath = "";
    state.previewExifData = null;
    hidePreviewShaBar();
    resetButtonFeedback(el.previewShaBtn);

    el.previewTitle.textContent = entry.name;
    el.previewTitle.title = entry.name;
    const metaText = [entry.size_human, entry.mime].filter(Boolean).join(" \u00b7 ");
    el.previewMeta.textContent = metaText;
    el.previewMeta.title = metaText;
    el.previewDownloadLink.href = "/_tfb/download" + entry.href;

    imgState.gridOn = ALPHA_IMAGE_EXTS.has(entryExt(entry.name));
    imgState.imgEl.classList.toggle("has-grid", imgState.gridOn);
    if (imgState.gridBtnEl) {
        imgState.gridBtnEl.classList.toggle("active", imgState.gridOn);
        imgState.gridBtnEl.setAttribute("aria-pressed", imgState.gridOn ? "true" : "false");
    }

    _updateGalleryChrome(entry);

    const nextSrc = "/_tfb/raw" + entry.href;
    const probe = new Image();
    probe.onload = () => {
        if (reqId !== previewImgReqId || !imgState.active || !imgState.imgEl) return;
        imgState.imgEl.src = nextSrc;
        setImageFit(false);
    };
    probe.onerror = () => {
        if (reqId !== previewImgReqId || !imgState.active) return;
        toast("Failed to load " + entry.name, "error");
    };
    probe.src = nextSrc;

    if (state.previewExifOpen) {
        loadExifForCurrentImage(entry);
    }
}

function stepGallery(delta) {
    if (!imgState.active || !state.previewEntry) return;
    const gallery = getGalleryImages();
    if (gallery.length <= 1) return;
    const curIdx = gallery.findIndex((e) => e.path === state.previewEntry.path);
    const baseIdx = curIdx >= 0 ? curIdx : 0;
    const nextIdx = (baseIdx + delta + gallery.length) % gallery.length;
    switchImageInGallery(gallery[nextIdx]);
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

    imgState.gridOn = ALPHA_IMAGE_EXTS.has(entryExt(entry.name));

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

    const navPrev = document.createElement("button");
    navPrev.type = "button";
    navPrev.id = "preview-img-prev";
    navPrev.className = "preview-img-nav is-prev";
    navPrev.textContent = "\u2039";
    navPrev.setAttribute("aria-label", "Previous image");
    navPrev.title = "Previous image (\u2190)";
    navPrev.addEventListener("click", (ev) => { ev.stopPropagation(); stepGallery(-1); });
    const navNext = document.createElement("button");
    navNext.type = "button";
    navNext.id = "preview-img-next";
    navNext.className = "preview-img-nav is-next";
    navNext.textContent = "\u203a";
    navNext.setAttribute("aria-label", "Next image");
    navNext.title = "Next image (\u2192)";
    navNext.addEventListener("click", (ev) => { ev.stopPropagation(); stepGallery(1); });
    for (const btn of [navPrev, navNext]) {
        for (const evName of ["pointerdown", "dblclick"]) btn.addEventListener(evName, (ev) => ev.stopPropagation());
        stage.appendChild(btn);
    }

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
    const counterEl = document.createElement("span");
    counterEl.id = "preview-img-counter";
    counterEl.className = "img-tb-counter";
    counterEl.hidden = true;
    toolbar.appendChild(counterEl);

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
    imgState.navPrevEl = navPrev;
    imgState.navNextEl = navNext;
    imgState.counterEl = counterEl;

    _updateGalleryChrome(entry);

    img.addEventListener("load", () => {
        if (!imgState.active || imgState.imgEl !== img) return;
        setImageFit(false);
    });
    if (img.complete && img.naturalWidth > 0) {
        setImageFit(false);
    }

    stage.addEventListener("wheel", (ev) => {
        ev.preventDefault();
        const dy = _normalizeWheelDeltaY(ev);
        const factor = ev.ctrlKey
            ? Math.exp(-Math.max(-60, Math.min(60, dy)) * 0.0085)
            : Math.exp(-Math.max(-120, Math.min(120, dy)) * 0.0016);
        setImageZoomAt(imgState.scale * factor, ev.clientX, ev.clientY, false);
    }, { passive: false });

    // Safari WebKit pinch gesture events (non-passive to prevent page zoom).
    stage.addEventListener("gesturestart", (ev) => {
        ev.preventDefault();
        imgState.gestureBaseScale = imgState.scale;
    }, { passive: false });
    stage.addEventListener("gesturechange", (ev) => {
        ev.preventDefault();
        if (typeof ev.scale === "number" && ev.scale > 0) {
            setImageZoomAt(imgState.gestureBaseScale * ev.scale, ev.clientX, ev.clientY, false);
        }
    }, { passive: false });

    stage.addEventListener("pointerdown", (ev) => {
        if (ev.button !== 0) return;
        imgState.dragging = true;
        imgState.pointerId = ev.pointerId;
        imgState.pointerType = ev.pointerType || "mouse";
        imgState.dragStartX = ev.clientX;
        imgState.dragStartY = ev.clientY;
        imgState.dragOriginTx = imgState.tx;
        imgState.dragOriginTy = imgState.ty;
        stage.classList.add("is-dragging");
        try { stage.setPointerCapture(ev.pointerId); } catch (_) {}
    });
    stage.addEventListener("pointermove", (ev) => {
        if (!imgState.dragging || ev.pointerId !== imgState.pointerId) return;
        const dx = ev.clientX - imgState.dragStartX;
        const dy = ev.clientY - imgState.dragStartY;
        if (imgState.pointerType === "touch" && imgState.fitMode && Math.abs(dx) > Math.abs(dy)) return;
        imgState.tx = imgState.dragOriginTx + dx;
        imgState.ty = imgState.dragOriginTy + dy;
        imgState.fitMode = false;
        _applyImageTransform(false);
    });
    const endDrag = (ev) => {
        if (!imgState.dragging || (ev && ev.pointerId !== imgState.pointerId)) return;
        const dx = ev ? ev.clientX - imgState.dragStartX : 0;
        const dy = ev ? ev.clientY - imgState.dragStartY : 0;
        const wasTouchSwipe = imgState.pointerType === "touch" && imgState.fitMode && Math.abs(dx) >= 60 && Math.abs(dx) > Math.abs(dy) * 1.4;
        imgState.dragging = false;
        stage.classList.remove("is-dragging");
        if (ev) {
            try { stage.releasePointerCapture(ev.pointerId); } catch (_) {}
        }
        imgState.pointerId = null;
        if (wasTouchSwipe) stepGallery(dx < 0 ? 1 : -1);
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

// ---- Strictly Opt-in Binary Summary Card & 16KB Range Hex Viewer ----

function _hex8(num) {
    return (num >>> 0).toString(16).toUpperCase().padStart(8, "0");
}

function _hex2(num) {
    return (num & 0xff).toString(16).toUpperCase().padStart(2, "0");
}

function renderBinarySummaryCard(entry, reason = "") {
    teardownImageViewer();
    teardownHexViewer();
    state.previewMode = "summary";
    el.previewNotice.hidden = true;
    el.previewHeadBtn.hidden = true;
    el.previewTailBtn.hidden = true;
    el.previewWrapBtn.hidden = true;
    el.previewCopyBtn.hidden = true;
    el.previewEditBtn.hidden = true;
    el.previewCancelEditBtn.hidden = true;
    el.previewSaveBtn.hidden = true;
    if (el.previewHexBtn) {
        el.previewHexBtn.hidden = false;
        _syncHexBtn();
    }

    el.previewBody.innerHTML = "";
    const card = mkEl("div", "preview-binary-card");
    card.id = "preview-binary-card";
    card.appendChild(mkEl("div", "preview-binary-title", entry.name));
    card.appendChild(mkEl("p", "muted-meta", [
        reason || "Binary file \u2014 preview disabled until requested",
        entry.size_human || "",
        entry.mime || "",
    ].filter(Boolean).join(" \u00b7 ")));

    const actions = mkEl("div", "preview-binary-actions");
    const dl = mkEl("a", "button primary", "Download");
    dl.href = "/_tfb/download" + entry.href;
    const hexBtn = mkEl("button", "button", "Open Hex Viewer");
    hexBtn.type = "button";
    hexBtn.id = "preview-open-hex-btn";
    hexBtn.addEventListener("click", () => mountHexViewer(entry));
    actions.appendChild(dl);
    actions.appendChild(hexBtn);
    card.appendChild(actions);
    el.previewBody.appendChild(card);
}

function _applyHexSelectionClasses() {
    if (!hexState.viewWrapEl) return;
    const hasSel = hexState.selStart >= 0 && hexState.selEnd >= hexState.selStart;
    for (const node of hexState.viewWrapEl.querySelectorAll("[data-off]")) {
        const off = Number(node.dataset.off);
        node.classList.toggle("is-sel", hasSel && off >= hexState.selStart && off <= hexState.selEnd);
    }
}

function _setHexHover(offStr, on) {
    if (!hexState.viewWrapEl || !offStr) return;
    for (const node of hexState.viewWrapEl.querySelectorAll(`[data-off="${offStr}"]`)) {
        node.classList.toggle("is-hover", on);
    }
}

function _renderHexBytes(offset, bytes, total) {
    hexState.offset = offset;
    hexState.total = total;
    hexState.bytes = bytes;
    hexState.selAnchor = -1;
    hexState.selStart = -1;
    hexState.selEnd = -1;

    if (hexState.rangeInfoEl) {
        if (total === 0) {
            hexState.rangeInfoEl.textContent = "Empty file (0 B)";
        } else {
            const endOff = Math.max(offset, offset + bytes.length - 1);
            hexState.rangeInfoEl.textContent = `0x${_hex8(offset)}\u20130x${_hex8(endOff)} / ${humanSize(total)}`;
        }
    }
    const atStart = offset <= 0;
    const atEnd = offset + HEX_PAGE_SIZE >= total;
    if (hexState.firstBtnEl) hexState.firstBtnEl.disabled = atStart;
    if (hexState.prevBtnEl) hexState.prevBtnEl.disabled = atStart;
    if (hexState.nextBtnEl) hexState.nextBtnEl.disabled = atEnd;
    if (hexState.lastBtnEl) hexState.lastBtnEl.disabled = atEnd;

    if (!hexState.viewWrapEl) return;
    hexState.viewWrapEl.innerHTML = "";
    if (!bytes.length) {
        const empty = document.createElement("p");
        empty.className = "muted-meta";
        empty.textContent = total === 0 ? "Empty file (0 bytes)." : "No bytes at this offset.";
        hexState.viewWrapEl.appendChild(empty);
        return;
    }

    const frag = document.createDocumentFragment();
    for (let i = 0; i < bytes.length; i += 16) {
        const row = document.createElement("div");
        row.className = "hex-row";
        const offSpan = document.createElement("span");
        offSpan.className = "hex-off";
        offSpan.textContent = _hex8(offset + i);
        row.appendChild(offSpan);

        const bytesSpan = document.createElement("span");
        bytesSpan.className = "hex-bytes";
        const asciiSpan = document.createElement("span");
        asciiSpan.className = "hex-ascii";

        const end = Math.min(16, bytes.length - i);
        for (let j = 0; j < end; j += 1) {
            const absOff = offset + i + j;
            const b = bytes[i + j];
            const hx = document.createElement("span");
            hx.className = "hx" + (b === 0 ? " is-zero" : "") + (j === 7 ? " hx-gap" : "");
            hx.dataset.off = String(absOff);
            hx.textContent = _hex2(b);
            bytesSpan.appendChild(hx);

            const ha = document.createElement("span");
            ha.className = "ha" + (b === 0 ? " is-zero" : "");
            ha.dataset.off = String(absOff);
            ha.textContent = (b >= 0x20 && b <= 0x7e) ? String.fromCharCode(b) : ".";
            asciiSpan.appendChild(ha);
        }
        row.appendChild(bytesSpan);
        row.appendChild(asciiSpan);
        frag.appendChild(row);
    }
    hexState.viewWrapEl.appendChild(frag);
    hexState.viewWrapEl.scrollTop = 0;
}

async function loadHexPage(entry, rawOffset) {
    const reqId = (previewHexReqId += 1);
    const totalHint = typeof entry.size === "number" ? Math.max(0, entry.size) : 0;
    let offset = Math.max(0, Math.floor(rawOffset || 0));
    if (totalHint === 0) {
        _renderHexBytes(0, new Uint8Array(0), 0);
        return;
    }
    if (offset >= totalHint) {
        offset = Math.max(0, Math.floor((totalHint - 1) / HEX_PAGE_SIZE) * HEX_PAGE_SIZE);
    }
    const end = Math.min(totalHint - 1, offset + HEX_PAGE_SIZE - 1);
    if (hexState.rangeInfoEl) hexState.rangeInfoEl.textContent = "Loading...";

    try {
        const resp = await fetch("/_tfb/raw" + entry.href, {
            cache: "no-store",
            headers: {
                "Range": `bytes=${offset}-${end}`,
                "X-TFB-Client": CLIENT_ID,
            },
        });
        if (reqId !== previewHexReqId || !hexState.active) return;
        if (resp.status === 416) {
            const cr = resp.headers.get("Content-Range") || "";
            const m = cr.match(/\/(\d+)/);
            const total = m ? Number(m[1]) : 0;
            if (total === 0) {
                _renderHexBytes(0, new Uint8Array(0), 0);
                return;
            }
            const safeOff = Math.max(0, Math.floor((total - 1) / HEX_PAGE_SIZE) * HEX_PAGE_SIZE);
            if (safeOff !== offset) {
                entry.size = total;
                loadHexPage(entry, safeOff);
                return;
            }
            _renderHexBytes(0, new Uint8Array(0), total);
            return;
        }
        if (!resp.ok && resp.status !== 206) {
            throw new Error("HTTP " + resp.status);
        }
        const buf = new Uint8Array(await resp.arrayBuffer());
        if (reqId !== previewHexReqId || !hexState.active) return;
        const cr = resp.headers.get("Content-Range") || "";
        const m = cr.match(/\/(\d+)/);
        const total = m ? Number(m[1]) : Math.max(totalHint, offset + buf.length);
        _renderHexBytes(offset, buf, total);
    } catch (err) {
        if (reqId !== previewHexReqId || !hexState.active) return;
        if (hexState.rangeInfoEl) hexState.rangeInfoEl.textContent = "Read failed";
        toast(err.message || "Failed to read byte range", "error");
    }
}

function mountHexViewer(entry) {
    teardownImageViewer();
    teardownHexViewer();
    hexState.active = true;
    state.previewMode = "hex";
    state.previewEditing = false;
    state.previewEditBaseline = "";
    syncPreviewDirtyBadge();

    el.previewNotice.hidden = true;
    el.previewHeadBtn.hidden = true;
    el.previewTailBtn.hidden = true;
    el.previewWrapBtn.hidden = true;
    el.previewCopyBtn.hidden = true;
    el.previewEditBtn.hidden = true;
    el.previewCancelEditBtn.hidden = true;
    el.previewSaveBtn.hidden = true;
    if (el.previewHexBtn) {
        el.previewHexBtn.hidden = false;
        _syncHexBtn();
    }

    el.previewBody.innerHTML = "";
    const wrap = document.createElement("div");
    wrap.className = "preview-hex-wrap";

    const tb = document.createElement("div");
    tb.className = "hex-toolbar";
    const mkBtn = (label, title, onClick) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "button compact-btn";
        b.textContent = label;
        b.title = title;
        b.addEventListener("click", onClick);
        tb.appendChild(b);
        return b;
    };

    const firstBtn = mkBtn("First", "Jump to start", () => loadHexPage(entry, 0));
    const prevBtn = mkBtn("Prev", "Previous 16 KB", () => loadHexPage(entry, Math.max(0, hexState.offset - HEX_PAGE_SIZE)));
    const rangeInfo = document.createElement("span");
    rangeInfo.className = "hex-range-info";
    tb.appendChild(rangeInfo);
    const nextBtn = mkBtn("Next", "Next 16 KB", () => loadHexPage(entry, hexState.offset + HEX_PAGE_SIZE));
    const lastBtn = mkBtn("Last", "Jump to last page", () => {
        const total = hexState.total || entry.size || 0;
        const lastOff = total > 0 ? Math.floor((total - 1) / HEX_PAGE_SIZE) * HEX_PAGE_SIZE : 0;
        loadHexPage(entry, lastOff);
    });

    const gotoForm = document.createElement("form");
    gotoForm.className = "hex-goto-form";
    const gotoInput = document.createElement("input");
    gotoInput.type = "text";
    gotoInput.className = "text-input hex-goto-input";
    gotoInput.placeholder = "0x offset";
    gotoInput.setAttribute("aria-label", "Go to byte offset");
    const gotoBtn = document.createElement("button");
    gotoBtn.type = "submit";
    gotoBtn.className = "button compact-btn";
    gotoBtn.textContent = "Go";
    gotoForm.appendChild(gotoInput);
    gotoForm.appendChild(gotoBtn);
    gotoForm.addEventListener("submit", (ev) => {
        ev.preventDefault();
        const raw = gotoInput.value.trim();
        if (!raw) return;
        const parsed = /^0x/i.test(raw) ? parseInt(raw, 16) : parseInt(raw, 10);
        if (!Number.isFinite(parsed) || parsed < 0) {
            toast("Invalid byte offset", "error");
            return;
        }
        loadHexPage(entry, parsed);
    });
    tb.appendChild(gotoForm);

    const copyHexBtn = mkBtn("Copy Hex", "Copy selected bytes (or current page)", async () => {
        if (!hexState.bytes || !hexState.bytes.length) return;
        let startIdx = 0;
        let endIdx = hexState.bytes.length - 1;
        if (hexState.selStart >= 0 && hexState.selEnd >= hexState.selStart) {
            startIdx = Math.max(0, hexState.selStart - hexState.offset);
            endIdx = Math.min(hexState.bytes.length - 1, hexState.selEnd - hexState.offset);
        }
        const parts = [];
        for (let i = startIdx; i <= endIdx; i += 1) parts.push(_hex2(hexState.bytes[i]));
        const ok = await copyText(parts.join(" "), `Copied ${parts.length} byte${parts.length === 1 ? "" : "s"}`);
        if (ok) flashButtonCopied(copyHexBtn);
    });

    const viewWrap = document.createElement("div");
    viewWrap.className = "hex-view-wrap";
    let hoverOff = "";
    viewWrap.addEventListener("mouseover", (ev) => {
        const span = ev.target.closest("[data-off]");
        const nextOff = span ? span.dataset.off : "";
        if (nextOff === hoverOff) return;
        if (hoverOff) _setHexHover(hoverOff, false);
        hoverOff = nextOff;
        if (hoverOff) _setHexHover(hoverOff, true);
    });
    viewWrap.addEventListener("mouseleave", () => {
        if (hoverOff) _setHexHover(hoverOff, false);
        hoverOff = "";
    });
    viewWrap.addEventListener("click", (ev) => {
        const span = ev.target.closest("[data-off]");
        if (!span) return;
        const off = Number(span.dataset.off);
        if (ev.shiftKey && hexState.selAnchor >= 0) {
            hexState.selStart = Math.min(hexState.selAnchor, off);
            hexState.selEnd = Math.max(hexState.selAnchor, off);
        } else {
            hexState.selAnchor = off;
            hexState.selStart = off;
            hexState.selEnd = off;
        }
        _applyHexSelectionClasses();
    });

    wrap.appendChild(tb);
    wrap.appendChild(viewWrap);
    el.previewBody.appendChild(wrap);

    hexState.viewWrapEl = viewWrap;
    hexState.rangeInfoEl = rangeInfo;
    hexState.copyBtnEl = copyHexBtn;
    hexState.firstBtnEl = firstBtn;
    hexState.prevBtnEl = prevBtn;
    hexState.nextBtnEl = nextBtn;
    hexState.lastBtnEl = lastBtn;

    loadHexPage(entry, 0);
}

function openHexForEntry(entry) {
    if (!entry) return;
    openPreview(entry, { startInHex: true });
}

const KNOWN_BINARY_EXTS = new Set(".bin .exe .dll .so .dylib .wasm .zip .tar .gz .tgz .bz2 .xz .zst .7z .rar .iso .img .dmg .deb .rpm .apk .whl .jar .pyc .o .a .sqlite .db .parquet .pt .pth .onnx .gguf .safetensors .ttf .otf .woff .woff2 .der .p12 .pfx .doc .docx .xls .xlsx .ppt .pptx".split(" "));

async function openPreview(entry, { startInHex = false } = {}) {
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

    if (!el.previewDialog.open) openDialog(el.previewDialog);

    if (startInHex) {
        mountHexViewer(entry);
        return;
    }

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
