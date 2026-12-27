const HEX_PAGE_SIZE = 16384;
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


// ---- Strictly Opt-in Binary Summary Card & 16KB Range Hex Viewer ----

function _syncHexBtn() {
    if (!el.previewHexBtn) return;
    el.previewHexBtn.classList.toggle("active", hexState.active);
    el.previewHexBtn.setAttribute("aria-pressed", hexState.active ? "true" : "false");
    const isImg = state.previewEntry && state.previewEntry.preview === "image";
    el.previewHexBtn.textContent = hexState.active ? (isImg ? "Image" : (state.previewIsBinary ? "Summary" : "Text")) : "Hex";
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
    _openPreview(entry, { startInHex: true });
}

