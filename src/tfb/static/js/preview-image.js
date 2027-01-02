// ---- Preview Shared Chrome, Image Viewer Pro, Smooth Zoom & EXIF Drawer ----

const GALLERY_PRELOAD_MAX_BYTES = 8 * 1024 * 1024;
let previewShaReqId = 0;
let previewExifReqId = 0;
let previewImgReqId = 0;
let previewHexReqId = 0;
let imgResizeObserver = null;
let imgDragCleanup = null;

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
    exifPinBtnEl: null,
    exifDrawerEl: null,
    exifBodyEl: null,
    exifFooterEl: null,
    navPrevEl: null,
    navNextEl: null,
    counterEl: null,
};

function _parseFileRev(rev) {
    const s = String(rev || "");
    if (!s.startsWith("v1:file:")) return { base: s, hash: "" };
    const parts = s.split(":");
    if (parts.length === 7) return { base: s, hash: "" };
    if (parts.length === 8) return { base: parts.slice(0, 7).join(":"), hash: parts[7] || "" };
    if (parts.length === 9 && parts[7] === "h") return { base: parts.slice(0, 7).join(":"), hash: parts[8] || "" };
    return { base: s, hash: "" };
}

function _revContentCompatible(cachedRev, reqRev) {
    const a = _parseFileRev(cachedRev);
    const b = _parseFileRev(reqRev);
    if (!a.hash || !b.hash) return true;
    return a.hash.startsWith(b.hash) || b.hash.startsWith(a.hash);
}

function _checksumCacheKey(path, rev, algo) {
    return `${path}\0${rev || ""}\0${String(algo || "sha256").toLowerCase()}`;
}

function getCachedChecksum(path, rev, algo) {
    if (!path || !state.checksumCache) return null;
    const effAlgo = String(algo || "sha256").toLowerCase();
    const direct = state.checksumCache.get(_checksumCacheKey(path, rev, effAlgo));
    if (direct) return direct;
    const base = _parseFileRev(rev).base;
    if (base && base !== rev) {
        const fallback = state.checksumCache.get(_checksumCacheKey(path, base, effAlgo));
        if (fallback && _revContentCompatible(fallback._cacheRev || fallback.rev, rev)) {
            return fallback;
        }
    }
    return null;
}

function setCachedChecksum(path, rev, algo, data, extraRev = "") {
    if (!path || !data || !data.digest || !state.checksumCache) return;
    const effAlgo = String(algo || data.algorithm || "sha256").toLowerCase();
    const candidates = [rev, data.rev, extraRev].filter(Boolean);
    let bestRev = "";
    for (const r of candidates) {
        if (_parseFileRev(r).hash) {
            bestRev = r;
            break;
        }
    }
    if (!bestRev) bestRev = candidates[0] || "";
    const record = { ...data, _cacheRev: bestRev };
    const seen = new Set();
    for (const r of candidates) {
        for (const kRev of [r, _parseFileRev(r).base]) {
            if (!kRev || seen.has(kRev)) continue;
            seen.add(kRev);
            state.checksumCache.set(_checksumCacheKey(path, kRev, effAlgo), record);
        }
    }
}

function clearCachedChecksums(path = null) {
    if (!state.checksumCache) return;
    if (!path) {
        state.checksumCache.clear();
        return;
    }
    const prefix = `${path}\0`;
    for (const key of Array.from(state.checksumCache.keys())) {
        if (key.startsWith(prefix)) state.checksumCache.delete(key);
    }
}

function _setPreviewShaBusy(isBusy) {
    if (!el.previewShaBtn) return;
    el.previewShaBtn.disabled = false;
    el.previewShaBtn.classList.toggle("is-busy", Boolean(isBusy));
    el.previewShaBtn.setAttribute("aria-busy", isBusy ? "true" : "false");
}

function _syncPreviewShaBarOffset() {
    if (!el.previewDialog) return;
    const open = Boolean(el.previewShaBar && !el.previewShaBar.hidden);
    el.previewDialog.classList.toggle("has-sha-bar", open);
    if (open && el.previewShaBar) {
        const h = Math.ceil(el.previewShaBar.offsetHeight);
        if (h > 0) el.previewDialog.style.setProperty("--sha-bar-h", `${h}px`);
    } else {
        el.previewDialog.style.removeProperty("--sha-bar-h");
    }
}

function _syncPreviewShaBtnUi() {
    const open = Boolean(el.previewShaBar && !el.previewShaBar.hidden);
    _syncPreviewShaBarOffset();
    if (!el.previewShaBtn) return;
    el.previewShaBtn.classList.toggle("active", open);
    el.previewShaBtn.setAttribute("aria-pressed", open ? "true" : "false");
    const tip = open ? "Hide checksum" : "Show checksum";
    el.previewShaBtn.title = tip;
    el.previewShaBtn.setAttribute("aria-label", tip);
}

function _syncPreviewDownloadLink(entry) {
    if (!el.previewDownloadLink) return;
    if (!entry || entry.broken || entry.escaped) {
        if (el.previewDownloadDropdown) el.previewDownloadDropdown.hidden = true;
        return;
    }
    if (el.previewDownloadDropdown) el.previewDownloadDropdown.hidden = false;
    if (entry.is_dir) {
        const info = archiveFormatInfo(state.previewDownloadFormat);
        if (el.previewDownloadDropdown) {
            el.previewDownloadDropdown.classList.add("has-format-menu");
            el.previewDownloadDropdown.dataset.value = info.key;
        }
        if (el.previewDownloadMoreBtn) {
            el.previewDownloadMoreBtn.hidden = false;
            el.previewDownloadMoreBtn.title = `Archive format: ${info.label}`;
            el.previewDownloadMoreBtn.setAttribute("aria-label", `Choose archive format (${info.label})`);
        }
        if (el.previewDownloadPanel) {
            for (const opt of el.previewDownloadPanel.querySelectorAll("[role='option']")) {
                const active = opt.dataset.value === info.key;
                opt.classList.toggle("is-selected", active);
                opt.setAttribute("aria-selected", active ? "true" : "false");
            }
        }
        el.previewDownloadLink.href = archiveUrlForPath(entry.href, info.key);
        const tip = `Download folder as ${info.label}`;
        el.previewDownloadLink.title = tip;
        el.previewDownloadLink.setAttribute("aria-label", tip);
    } else {
        if (el.previewDownloadDropdown) {
            el.previewDownloadDropdown.classList.remove("has-format-menu");
        }
        if (el.previewDownloadMoreBtn) {
            el.previewDownloadMoreBtn.hidden = true;
            el.previewDownloadMoreBtn.setAttribute("aria-expanded", "false");
        }
        if (el.previewDownloadPanel) el.previewDownloadPanel.hidden = true;
        el.previewDownloadLink.href = "/_tfb/download" + entry.href;
        el.previewDownloadLink.title = "Download";
        el.previewDownloadLink.setAttribute("aria-label", "Download");
    }
}

function _syncPreviewDeleteBtn(entry) {
    if (!el.previewDeleteBtn) return;
    const show = Boolean(
        entry
        && !state.info.read_only
        && entry.path
        && entry.path !== "/"
        && !isEditorActive()
    );
    el.previewDeleteBtn.hidden = !show;
    if (show) {
        const label = entry.kind === "symlink"
            ? "Delete symlink"
            : (entry.is_dir ? "Delete folder" : "Delete file");
        el.previewDeleteBtn.title = label;
        el.previewDeleteBtn.setAttribute("aria-label", label);
    }
}

function _lookupPreviewCachedChecksum(entry, algo) {
    if (!entry) return null;
    const effAlgo = String(algo || getDefaultChecksumAlgo()).toLowerCase();
    const expectedRev = state.previewRev || entry.rev || "";
    let cached = getCachedChecksum(entry.path, expectedRev, effAlgo);
    if (!cached && entry.rev && entry.rev !== expectedRev && _revContentCompatible(entry.rev, expectedRev)) {
        cached = getCachedChecksum(entry.path, entry.rev, effAlgo);
    }
    return cached;
}

function _renderPreviewShaBarState(entry, algo = state.previewShaAlgo) {
    const key = String(algo || getDefaultChecksumAlgo()).toLowerCase();
    const label = checksumAlgoLabel(key);
    syncPreviewShaAlgoUi(key);
    const cached = _lookupPreviewCachedChecksum(entry, key);
    if (cached && cached.digest) {
        state.previewShaPath = entry.path;
        state.previewShaRev = cached.rev || state.previewRev || entry.rev || "";
        state.previewShaDigest = cached.digest;
        if (el.previewShaValue) {
            el.previewShaValue.textContent = cached.digest;
            el.previewShaValue.classList.remove("is-placeholder");
        }
        if (el.previewShaCopyBtn) {
            el.previewShaCopyBtn.disabled = false;
            el.previewShaCopyBtn.title = `Copy ${label}`;
            el.previewShaCopyBtn.setAttribute("aria-label", `Copy ${label}`);
        }
    } else {
        state.previewShaPath = entry ? entry.path : "";
        state.previewShaRev = "";
        state.previewShaDigest = "";
        if (el.previewShaValue) {
            el.previewShaValue.textContent = `Click Copy to compute ${label}`;
            el.previewShaValue.classList.add("is-placeholder");
        }
        if (el.previewShaCopyBtn) {
            el.previewShaCopyBtn.disabled = false;
            el.previewShaCopyBtn.title = `Compute and copy ${label}`;
            el.previewShaCopyBtn.setAttribute("aria-label", `Compute and copy ${label}`);
        }
    }
}

function _syncPreviewShaAvailability(entry) {
    const eligible = isChecksumEligibleEntry(entry);
    if (el.previewShaBtn) el.previewShaBtn.hidden = !eligible;
    if (!eligible) hidePreviewShaBar();
    else _syncPreviewShaBtnUi();
}

function syncPreviewShaAlgoUi(algo = state.previewShaAlgo) {
    const key = String(algo || getDefaultChecksumAlgo()).toLowerCase();
    state.previewShaAlgo = key;
    if (el.previewShaAlgoDropdown) el.previewShaAlgoDropdown.dataset.value = key;
    if (el.previewShaAlgoLabel) el.previewShaAlgoLabel.textContent = checksumAlgoLabel(key);
    if (el.previewShaAlgoPanel) {
        for (const opt of el.previewShaAlgoPanel.querySelectorAll("[role='option']")) {
            const active = opt.dataset.value === key;
            opt.classList.toggle("is-selected", active);
            opt.setAttribute("aria-selected", active ? "true" : "false");
        }
    }
}

function openPreviewShaBar(entry) {
    if (!entry || !isChecksumEligibleEntry(entry) || !el.previewShaBar) return;
    _setPreviewShaBusy(false);
    resetButtonFeedback(el.previewShaCopyBtn);
    _renderPreviewShaBarState(entry, state.previewShaAlgo || getDefaultChecksumAlgo());
    el.previewShaBar.hidden = false;
    _syncPreviewShaBtnUi();
}

function selectPreviewShaAlgo(nextAlgo) {
    previewShaReqId += 1;
    _setPreviewShaBusy(false);
    resetButtonFeedback(el.previewShaCopyBtn);
    if (state.previewEntry && isChecksumEligibleEntry(state.previewEntry)) {
        _renderPreviewShaBarState(state.previewEntry, nextAlgo);
    } else {
        syncPreviewShaAlgoUi(nextAlgo);
    }
    _syncPreviewShaBarOffset();
}

function hidePreviewShaBar() {
    previewShaReqId += 1;
    _setPreviewShaBusy(false);
    if (el.previewShaBar) el.previewShaBar.hidden = true;
    if (el.previewShaValue) {
        el.previewShaValue.textContent = "";
        el.previewShaValue.classList.remove("is-placeholder");
    }
    state.previewShaDigest = "";
    if (el.previewShaCopyBtn) {
        el.previewShaCopyBtn.disabled = false;
        el.previewShaCopyBtn.title = "Copy checksum";
        el.previewShaCopyBtn.setAttribute("aria-label", "Copy checksum");
        resetButtonFeedback(el.previewShaCopyBtn);
    }
    _syncPreviewShaBtnUi();
}

function isPreviewDirty() {
    if (!isEditorActive()) return false;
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
    _closeAllDropdowns?.();
    clearCachedChecksums();
    const defAlgo = getDefaultChecksumAlgo();
    state.previewShaAlgo = defAlgo;
    state.previewShaPath = "";
    state.previewShaRev = "";
    state.previewShaDigest = "";
    state.previewExifPath = "";
    state.previewExifData = null;
    syncPreviewShaAlgoUi(defAlgo);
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
    _syncPreviewShaBarOffset();
}

async function showChecksum(entry, { fromPreview = false, algo = null, autoCopy = true, flashBtn = null } = {}) {
    if (!entry) return;
    const defAlgo = getDefaultChecksumAlgo();
    const effAlgo = String(algo || (fromPreview ? state.previewShaAlgo : defAlgo) || defAlgo).toLowerCase();
    const label = checksumAlgoLabel(effAlgo);
    const reqId = fromPreview ? (previewShaReqId += 1) : 0;
    const expectedRev = (fromPreview && state.previewRev) || entry.rev || "";
    const cached = fromPreview
        ? _lookupPreviewCachedChecksum(entry, effAlgo)
        : getCachedChecksum(entry.path, expectedRev, effAlgo);
    if (cached && cached.digest) {
        if (fromPreview) {
            _setPreviewShaBusy(false);
            syncPreviewShaAlgoUi(effAlgo);
            state.previewShaPath = entry.path;
            state.previewShaRev = cached.rev || expectedRev;
            state.previewShaDigest = cached.digest;
            if (el.previewShaValue) {
                el.previewShaValue.textContent = cached.digest;
                el.previewShaValue.classList.remove("is-placeholder");
            }
            if (el.previewShaBar) el.previewShaBar.hidden = false;
            if (el.previewShaCopyBtn) {
                el.previewShaCopyBtn.disabled = false;
                el.previewShaCopyBtn.title = `Copy ${label}`;
                el.previewShaCopyBtn.setAttribute("aria-label", `Copy ${label}`);
            }
            _syncPreviewShaBtnUi();
        }
        if (autoCopy) {
            const ok = await copyText(cached.digest, `${label} copied: ${cached.digest.slice(0, 16)}...`);
            if (ok && flashBtn) flashButtonCopied(flashBtn, { iconHtml: CHECK_ICON_SVG, duration: 1600 });
        }
        return;
    }

    if (fromPreview) {
        syncPreviewShaAlgoUi(effAlgo);
        state.previewShaDigest = "";
        if (el.previewShaValue) {
            el.previewShaValue.textContent = "Computing...";
            el.previewShaValue.classList.add("is-placeholder");
        }
        if (el.previewShaBar) el.previewShaBar.hidden = false;
        if (el.previewShaCopyBtn) el.previewShaCopyBtn.disabled = true;
        _setPreviewShaBusy(true);
        _syncPreviewShaBtnUi();
    } else {
        toast(`Computing ${label}...`);
    }

    try {
        const qs = "/_tfb/api/checksum?path=" + encodeURIComponent(entry.path)
            + (effAlgo === "sha256" ? "" : ("&algo=" + encodeURIComponent(effAlgo)));
        const data = await apiGet(qs);
        setCachedChecksum(entry.path, expectedRev, effAlgo, data, entry.rev || "");
        if (fromPreview && (reqId !== previewShaReqId || !state.previewEntry || state.previewEntry.path !== entry.path || el.previewShaBar.hidden)) {
            return;
        }
        if (fromPreview) {
            _setPreviewShaBusy(false);
            syncPreviewShaAlgoUi(effAlgo);
            state.previewShaPath = entry.path;
            state.previewShaRev = data.rev || expectedRev;
            state.previewShaDigest = data.digest;
            if (el.previewShaValue) {
                el.previewShaValue.textContent = data.digest;
                el.previewShaValue.classList.remove("is-placeholder");
            }
            if (el.previewShaBar) el.previewShaBar.hidden = false;
            if (el.previewShaCopyBtn) {
                el.previewShaCopyBtn.disabled = false;
                el.previewShaCopyBtn.title = `Copy ${label}`;
                el.previewShaCopyBtn.setAttribute("aria-label", `Copy ${label}`);
            }
            _syncPreviewShaBtnUi();
        }
        if (autoCopy) {
            const ok = await copyText(data.digest, `${label} copied: ${data.digest.slice(0, 16)}...`);
            if (ok && flashBtn) flashButtonCopied(flashBtn, { iconHtml: CHECK_ICON_SVG, duration: 1600 });
        }
    } catch (err) {
        if (fromPreview) {
            if (reqId !== previewShaReqId) return;
            _setPreviewShaBusy(false);
            if (!state.previewShaDigest) {
                _renderPreviewShaBarState(entry, effAlgo);
            } else if (el.previewShaCopyBtn) {
                el.previewShaCopyBtn.disabled = false;
            }
            _syncPreviewShaBarOffset();
            toast(formatApiError(err, `Failed to compute ${label}`), "error");
        } else {
            toast(formatApiError(err, `Failed to compute ${label}`), "error");
        }
    }
}

function teardownImageViewer() {
    if (imgResizeObserver) {
        imgResizeObserver.disconnect();
        imgResizeObserver = null;
    }
    if (imgDragCleanup) {
        imgDragCleanup();
        imgDragCleanup = null;
    }
    imgState.active = false;
    imgState.dragging = false;
    imgState.pointerId = null;
    imgState.stageEl = null;
    imgState.imgEl = null;
    imgState.zoomLabelEl = null;
    imgState.gridBtnEl = null;
    imgState.exifBtnEl = null;
    imgState.exifPinBtnEl = null;
    imgState.exifDrawerEl = null;
    imgState.exifBodyEl = null;
    imgState.exifFooterEl = null;
    imgState.navPrevEl = null;
    imgState.navNextEl = null;
    imgState.counterEl = null;
    el.previewBody.classList.remove("is-image-mode");
    el.previewDialog.classList.remove("has-exif-open");
}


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
    if (imgState.stageEl.clientWidth <= 0 || imgState.stageEl.clientHeight <= 0) {
        return imgState.fitScale || 1;
    }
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
    const defAlgo = getDefaultChecksumAlgo();
    state.previewShaAlgo = defAlgo;
    state.previewShaPath = "";
    state.previewShaRev = "";
    state.previewShaDigest = "";
    state.previewExifPath = "";
    state.previewExifData = null;
    syncPreviewShaAlgoUi(defAlgo);
    _closeAllDropdowns?.();
    hidePreviewShaBar();
    _syncPreviewShaAvailability(entry);
    _syncPreviewDownloadLink(entry);
    _syncPreviewDeleteBtn(entry);
    _resetGetInfoState?.();

    el.previewTitle.textContent = entry.name;
    el.previewTitle.title = entry.name;
    const metaText = [entry.size_human, entry.mime].filter(Boolean).join(" \u00b7 ");
    el.previewMeta.textContent = metaText;
    el.previewMeta.title = metaText;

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
    if (errorMsg || !data) {
        imgState.exifBodyEl.append(mkEl("p", "muted-meta", errorMsg || "Loading metadata..."));
        return;
    }
    const groups = data.groups || [];
    for (const group of groups) {
        const sec = mkEl("div");
        const dl = mkEl("dl", "exif-dl");
        for (const [k, v] of group.items || []) dl.append(mkEl("dt", "", k), mkEl("dd", "", v));
        sec.append(mkEl("h4", "exif-group-title", group.title), dl);
        imgState.exifBodyEl.append(sec);
    }
    if (!data.has_exif) imgState.exifBodyEl.append(mkEl("p", "muted-meta", "No EXIF metadata found"));
    const addCopy = (label, text, msg) => {
        const b = mkEl("button", "button compact-btn", label);
        b.type = "button";
        b.onclick = async () => { if (await copyText(text, msg)) flashButtonCopied(b); };
        imgState.exifFooterEl.append(b);
    };
    if (data.gps && data.gps.text) addCopy("Copy GPS", data.gps.text, "GPS coordinates copied");
    if (groups.length) addCopy("Copy all", _formatExifCopyAll(data), "EXIF metadata copied");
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

function _syncExifDrawerUi() {
    const open = Boolean(imgState.active && state.previewExifOpen);
    if (imgState.exifDrawerEl) imgState.exifDrawerEl.hidden = !open;
    if (imgState.exifBtnEl) {
        imgState.exifBtnEl.classList.toggle("active", open);
        imgState.exifBtnEl.setAttribute("aria-pressed", open ? "true" : "false");
    }
    el.previewDialog.classList.toggle("has-exif-open", open);
}

function _syncExifPinBtn() {
    const b = imgState.exifPinBtnEl;
    if (!b) return;
    const pinned = Boolean(state.previewExifPinned);
    b.classList.toggle("active", pinned);
    b.setAttribute("aria-pressed", pinned ? "true" : "false");
    b.title = pinned ? "Unpin EXIF drawer" : "Keep EXIF drawer open for image previews";
    const lbl = b.querySelector("span");
    if (lbl) lbl.textContent = pinned ? "Pinned" : "Pin";
}

function toggleExifPin() {
    state.previewExifPinned = !state.previewExifPinned;
    lsSet(STORAGE_EXIF_PIN, state.previewExifPinned ? "1" : "0");
    _syncExifPinBtn();
}

function toggleExifDrawer() {
    if (!imgState.active || !imgState.exifDrawerEl || !state.previewEntry) return;
    state.previewExifOpen = !state.previewExifOpen;
    _syncExifDrawerUi();
    if (state.previewExifOpen) loadExifForCurrentImage(state.previewEntry);
    if (imgState.fitMode) requestAnimationFrame(() => setImageFit(false));
}

function mountImagePreview(entry, rawUrl, { openExif = false } = {}) {
    teardownImageViewer();
    imgState.active = true;
    state.previewExifOpen = false;
    el.previewBody.classList.add("is-image-mode");
    el.previewBody.innerHTML = "";
    imgState.gridOn = ALPHA_IMAGE_EXTS.has(entryExt(entry.name));

    const workspace = mkEl("div", "preview-image-workspace");
    const stage = mkEl("div", "preview-image-stage");
    const img = mkEl("img", imgState.gridOn ? "has-grid" : "");
    img.id = "preview-image";
    img.src = rawUrl;
    img.alt = "";
    img.draggable = false;
    stage.append(img);

    const mkNav = (id, cls, ch, lbl, title, d) => {
        const b = mkEl("button", "preview-img-nav " + cls, ch);
        b.type = "button";
        b.id = id;
        b.setAttribute("aria-label", lbl);
        b.title = title;
        b.onclick = (ev) => { ev.stopPropagation(); stepGallery(d); };
        for (const evName of ["pointerdown", "dblclick"]) b.addEventListener(evName, (ev) => ev.stopPropagation());
        return b;
    };
    const navPrev = mkNav("preview-img-prev", "is-prev", "\u2039", "Previous image", "Previous image (\u2190)", -1);
    const navNext = mkNav("preview-img-next", "is-next", "\u203a", "Next image", "Next image (\u2192)", 1);
    stage.append(navPrev, navNext);

    const toolbar = mkEl("div", "preview-img-toolbar");
    toolbar.setAttribute("role", "toolbar");
    toolbar.setAttribute("aria-label", "Image controls");
    const mkBtn = (id, label, title, onClick, extraCls = "") => {
        const b = mkEl("button", "img-tb-btn" + (extraCls ? " " + extraCls : ""), label);
        b.type = "button";
        b.id = id;
        b.title = title;
        b.onclick = (ev) => { ev.stopPropagation(); onClick(); };
        toolbar.append(b);
        return b;
    };
    const mkSep = () => {
        const s = mkEl("span", "img-tb-sep");
        s.setAttribute("aria-hidden", "true");
        toolbar.append(s);
    };

    mkBtn("preview-img-zoom-out", "\u2212", "Zoom out (-)", () => setImageZoomAt(imgState.scale / 1.25, null, null, true));
    const zoomLabel = mkBtn("preview-img-zoom-val", "100%", "Click to fit (0)", () => setImageFit(true), "img-tb-zoom");
    mkBtn("preview-img-zoom-in", "+", "Zoom in (+)", () => setImageZoomAt(imgState.scale * 1.25, null, null, true));
    mkSep();
    mkBtn("preview-img-fit-btn", "Fit", "Fit to view (0)", () => setImageFit(true));
    mkBtn("preview-img-actual-btn", "1:1", "Actual size (1)", () => setImageZoomAt(1.0, null, null, true));
    mkSep();
    const gridBtn = mkBtn("preview-img-grid-btn", "Grid", "Toggle transparency grid (g)", toggleImageGrid, imgState.gridOn ? "active" : "");
    gridBtn.setAttribute("aria-pressed", imgState.gridOn ? "true" : "false");
    mkSep();
    const exifBtn = mkBtn("preview-exif-btn", "EXIF", "Toggle metadata drawer (i)", toggleExifDrawer);
    exifBtn.setAttribute("aria-pressed", "false");
    const counterEl = mkEl("span", "img-tb-counter");
    counterEl.id = "preview-img-counter";
    counterEl.hidden = true;
    toolbar.append(counterEl);
    for (const evName of ["pointerdown", "dblclick", "wheel"]) toolbar.addEventListener(evName, (ev) => ev.stopPropagation());
    stage.append(toolbar);

    const drawer = mkEl("aside", "preview-exif-drawer");
    drawer.id = "preview-exif-drawer";
    drawer.hidden = true;
    const exifHdr = mkEl("div", "exif-header");
    const exifActions = mkEl("div", "exif-header-actions");
    const exifPin = mkEl("button", "button compact-btn exif-pin-btn");
    exifPin.type = "button";
    exifPin.id = "preview-exif-pin-btn";
    exifPin.append(createSvgIcon("0 0 16 16", "ui-icon", "M5.5 2.5h5l-.6 4 2 2v1.2H4.1V8.5l2-2-.6-4ZM8 9.7v4"), mkEl("span", "", "Pin"));
    exifPin.onclick = toggleExifPin;
    const exifClose = mkEl("button", "icon-button", "\u00d7");
    exifClose.type = "button";
    exifClose.setAttribute("aria-label", "Close metadata drawer");
    exifClose.onclick = toggleExifDrawer;
    exifActions.append(exifPin, exifClose);
    exifHdr.append(mkEl("span", "", "Image Metadata"), exifActions);
    const exifBody = mkEl("div", "exif-body");
    const exifFooter = mkEl("div", "exif-footer");
    drawer.append(exifHdr, exifBody, exifFooter);

    workspace.append(stage, drawer);
    el.previewBody.append(workspace);

    Object.assign(imgState, { stageEl: stage, imgEl: img, zoomLabelEl: zoomLabel, gridBtnEl: gridBtn, exifBtnEl: exifBtn, exifPinBtnEl: exifPin, exifDrawerEl: drawer, exifBodyEl: exifBody, exifFooterEl: exifFooter, navPrevEl: navPrev, navNextEl: navNext, counterEl });

    _syncExifPinBtn();
    _updateGalleryChrome(entry);
    if (openExif || state.previewExifPinned) {
        state.previewExifOpen = true;
        _syncExifDrawerUi();
        loadExifForCurrentImage(entry);
    }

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

    const cancelDrag = () => {
        if (!imgState.dragging) return;
        const pid = imgState.pointerId;
        imgState.dragging = false;
        imgState.pointerId = null;
        stage.classList.remove("is-dragging");
        if (pid !== null) {
            try { stage.releasePointerCapture(pid); } catch (_) {}
        }
    };
    const endDrag = (ev) => {
        if (!imgState.dragging || (ev && ev.pointerId !== imgState.pointerId)) return;
        const dx = ev ? ev.clientX - imgState.dragStartX : 0;
        const dy = ev ? ev.clientY - imgState.dragStartY : 0;
        const wasTouchSwipe = imgState.pointerType === "touch" && imgState.fitMode && Math.abs(dx) >= 60 && Math.abs(dx) > Math.abs(dy) * 1.4;
        cancelDrag();
        if (wasTouchSwipe) stepGallery(dx < 0 ? 1 : -1);
    };
    const onWinPointerUp = (ev) => {
        if (imgState.dragging && (ev.pointerId === undefined || ev.pointerId === imgState.pointerId)) {
            cancelDrag();
        }
    };
    const onWinBlur = () => cancelDrag();
    window.addEventListener("pointerup", onWinPointerUp);
    window.addEventListener("blur", onWinBlur);
    imgDragCleanup = () => {
        cancelDrag();
        window.removeEventListener("pointerup", onWinPointerUp);
        window.removeEventListener("blur", onWinBlur);
    };

    stage.addEventListener("pointerdown", (ev) => {
        if (ev.button !== 0) return;
        if (imgState.dragging) cancelDrag();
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
        if (imgState.pointerType === "mouse" && (ev.buttons & 1) === 0) {
            cancelDrag();
            return;
        }
        const dx = ev.clientX - imgState.dragStartX;
        const dy = ev.clientY - imgState.dragStartY;
        if (imgState.pointerType === "touch" && imgState.fitMode && Math.abs(dx) > Math.abs(dy)) return;
        imgState.tx = imgState.dragOriginTx + dx;
        imgState.ty = imgState.dragOriginTy + dy;
        imgState.fitMode = false;
        _applyImageTransform(false);
    });
    stage.addEventListener("pointerup", endDrag);
    stage.addEventListener("pointercancel", (ev) => {
        if (!ev || ev.pointerId === undefined || ev.pointerId === imgState.pointerId) cancelDrag();
    });
    stage.addEventListener("lostpointercapture", (ev) => {
        if (!ev || ev.pointerId === undefined || ev.pointerId === imgState.pointerId) cancelDrag();
    });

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
            if (imgState.active && imgState.fitMode && stage.clientWidth > 0 && stage.clientHeight > 0) {
                setImageFit(false);
            }
        });
        imgResizeObserver.observe(stage);
    }
}


_invalidatePreviewCaches = invalidatePreviewCaches;
