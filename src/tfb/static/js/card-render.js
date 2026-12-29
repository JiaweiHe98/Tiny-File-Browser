// ---- Card Mode Rendering, Lazy Previews & Unified Entry Interactions ----

let cardPreviewGen = 0;
let cardPreviewObserver = null;
let cardPreviewQueue = [];
let cardPreviewActive = 0;
const cardObjectUrls = [];

function openEntry(entry) {
    if (!entry) return;
    if (entry.broken || entry.escaped) {
        toast(entry.broken ? "Broken symlink: " + entry.symlink_target : "Symlink points outside root", "error");
        return;
    }
    if (entry.is_dir) {
        loadDirectory(entry.path, { pushHistory: true });
        return;
    }
    // Unified UX: opening a file always uses preview/binary card; downloads stay explicit.
    openPreview(entry);
}


function handleEntrySelectClick(ev, entry, idx, visible) {
    if (ev.shiftKey && visible.length) {
        const a = Math.min(visible.length - 1, Math.max(0, state.lastCheckedIndex >= 0 ? state.lastCheckedIndex : idx));
        if (!ev.ctrlKey && !ev.metaKey) clearSelection();
        state.lastCheckedIndex = a;
        for (let i = Math.min(a, idx); i <= Math.max(a, idx); i += 1) selectEntry(visible[i]);
        state.focusedPath = null;
        syncSelectionDom(visible);
        syncFocusDom();
    } else if (ev.ctrlKey || ev.metaKey || state.selected.size > 0) {
        if (state.selected.has(entry.path)) deselectPath(entry.path);
        else selectEntry(entry);
        state.lastCheckedIndex = idx;
        state.focusedPath = null;
        syncSelectionDom(visible);
        syncFocusDom();
    } else {
        setFocusedPath(entry.path, idx);
    }
}

function _bindItemInteractions(node, entry, index, visible, cb) {
    node.dataset.path = entry.path;
    if (entry.is_dir && !entry.broken && !entry.escaped) {
        node.dataset.dropDir = entry.path;
        if (entry.dir_id) node.dataset.dropDirId = entry.dir_id;
    }
    const canDrag = !state.info.read_only && !entry.broken && !entry.escaped;
    if (canDrag) {
        node.draggable = true;
        node.addEventListener("dragstart", (ev) => {
            if (state.selected.has(entry.path)) {
                const dragPaths = Array.from(state.selected);
                const dragItems = dragPaths.map((p) => resolvePinnedEntry(p)).filter(Boolean);
                beginInternalDrag(ev, dragPaths, dragItems);
            } else {
                const pinned = freezePinnedEntry(entry);
                beginInternalDrag(ev, pinned ? [pinned.path] : [entry.path], pinned ? [pinned] : []);
            }
        });
    }

    node.addEventListener("pointerdown", (ev) => {
        state.lastPointerType = ev.pointerType || "mouse";
    });

    node.addEventListener("contextmenu", (ev) => {
        if (ev.shiftKey) return;
        ev.preventDefault();
        ev.stopPropagation();
        hideNameTooltip();
        if (state.selected.size >= 2 && state.selected.has(entry.path)) {
            openBulkContextMenu({ x: ev.clientX, y: ev.clientY }, node);
        } else {
            openRowMenu(entry, { x: ev.clientX, y: ev.clientY }, node);
        }
    });

    cb.addEventListener("click", (ev) => {
        ev.stopPropagation();
        if (ev.shiftKey && state.lastCheckedIndex >= 0 && visible.length) {
            const last = Math.min(visible.length - 1, Math.max(0, state.lastCheckedIndex));
            const start = Math.min(last, index);
            const end = Math.max(last, index);
            for (let i = start; i <= end; i += 1) {
                if (cb.checked) selectEntry(visible[i]);
                else deselectPath(visible[i].path);
            }
        } else {
            if (cb.checked) selectEntry(entry);
            else deselectPath(entry.path);
            state.lastCheckedIndex = index;
        }
        syncSelectionDom(visible);
    });

    node.addEventListener("click", (ev) => {
        if (ev.target.closest(".row-btn, .card-more-btn, input[type='checkbox']")) return;
        if (ev.target.closest("a.name-link")) ev.preventDefault();
        ev.stopPropagation();
        if (isTouchInteraction(ev)) {
            if (state.selected.size > 0) handleEntrySelectClick(ev, entry, index, visible);
            else openEntry(entry);
            return;
        }
        handleEntrySelectClick(ev, entry, index, visible);
    });

    node.addEventListener("dblclick", (ev) => {
        if (ev.target.closest(".row-btn, .card-more-btn, input[type='checkbox']")) return;
        ev.preventDefault();
        ev.stopPropagation();
        if (isTouchInteraction(ev)) return;
        openEntry(entry);
    });
}


function teardownCardPreviews() {
    cardPreviewGen += 1;
    if (cardPreviewObserver) {
        cardPreviewObserver.disconnect();
        cardPreviewObserver = null;
    }
    cardPreviewQueue = [];
    cardPreviewActive = 0;
    while (cardObjectUrls.length) {
        try { URL.revokeObjectURL(cardObjectUrls.pop()); } catch (_) {}
    }
}


function _cardTypeInfo(entry) {
    const ext = entryExt(entry.name);
    const badge = ext ? ext.slice(1).toUpperCase().slice(0, 6) : "FILE";
    if (entry.preview === "image") {
        return { cls: "is-image", badge, path: "M2 4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V4zm2 7l2.5-3 2 2.2 1.8-2L12 11H4zm1.5-5a1 1 0 1 0 0-2 1 1 0 0 0 0 2z" };
    }
    if (entry.preview === "video") {
        return { cls: "is-video", badge, path: "M2 4a1 1 0 0 1 1-1h7a1 1 0 0 1 1 1v2.2l2.6-1.5A.5.5 0 0 1 14.3 5v6a.5.5 0 0 1-.7.4L11 9.8V12a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V4z" };
    }
    if (entry.preview === "audio") {
        return { cls: "is-audio", badge, path: "M6 12.2A1.8 1.8 0 1 1 6 8.6c.4 0 .7.1 1 .3V3.2l6-1.2v7.2a1.8 1.8 0 1 1-1-1.6V4.1L8 5v5.4a1.8 1.8 0 0 1-2 1.8z" };
    }
    if (entry.preview === "pdf") {
        return { cls: "is-pdf", badge: "PDF", path: "M4 2h5.5L13 5.5V13a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V3a1 1 0 0 1 1-1zm5 1.5V6h2.5L9 3.5z" };
    }
    if (CARD_ARCHIVE_EXTS.has(ext)) {
        return { cls: "is-archive", badge, path: "M2.5 3.5h11v3h-11v-3zm1 3.5h9v6h-9V7zm3 2h3v1.2h-3V9z" };
    }
    return { cls: "", badge, path: "M4 2h5.5L13 5.5V13a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V3a1 1 0 0 1 1-1zm5 1.5V6h2.5L9 3.5z" };
}

function _buildCardIconWell(entry, subLabel = "") {
    const info = _cardTypeInfo(entry);
    const well = document.createElement("div");
    well.className = "card-icon-well";
    const svgNS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(svgNS, "svg");
    svg.setAttribute("viewBox", "0 0 16 16");
    svg.setAttribute("class", "card-type-icon " + info.cls);
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.2");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");
    const p = document.createElementNS(svgNS, "path");
    p.setAttribute("d", info.path);
    svg.appendChild(p);
    well.appendChild(svg);
    const pill = document.createElement("span");
    pill.className = "card-type-badge";
    pill.textContent = subLabel ? `${info.badge} \u00b7 ${subLabel}` : info.badge;
    well.appendChild(pill);
    return well;
}

function _mountCardImage(previewEl, src, entry, gen) {
    if (gen !== cardPreviewGen || !previewEl.isConnected) return Promise.resolve();
    const ext = entryExt(entry.name);
    const isAlpha = CARD_ALPHA_IMAGE_EXTS.has(ext);
    const isOpaque = CARD_OPAQUE_IMAGE_EXTS.has(ext) && !isAlpha;
    return new Promise((resolve) => {
        const img = document.createElement("img");
        img.className = "card-thumb-img " + (isOpaque ? "is-cover" : "is-contain");
        img.alt = "";
        img.draggable = false;
        img.decoding = "async";
        img.onload = () => {
            if (gen !== cardPreviewGen || !previewEl.isConnected) {
                resolve();
                return;
            }
            previewEl.innerHTML = "";
            previewEl.classList.toggle("has-grid", isAlpha);
            previewEl.appendChild(img);
            resolve();
        };
        img.onerror = () => resolve();
        img.src = src;
    });
}

async function _loadCardPreviewTask(task) {
    const { entry, previewEl, gen } = task;
    if (gen !== cardPreviewGen || !previewEl.isConnected) return;
    const ext = entryExt(entry.name);
    if (entry.preview === "image") {
        const size = typeof entry.size === "number" ? entry.size : 0;
        if (CARD_JPEG_EXTS.has(ext) && size > CARD_THUMB_MIN_BYTES) {
            try {
                const resp = await fetch("/_tfb/api/thumb?path=" + encodeURIComponent(entry.path), {
                    headers: { "X-TFB-Client": CLIENT_ID },
                });
                if (gen !== cardPreviewGen) return;
                if (resp.status === 200) {
                    const blob = await resp.blob();
                    if (gen !== cardPreviewGen) return;
                    const objUrl = URL.createObjectURL(blob);
                    cardObjectUrls.push(objUrl);
                    await _mountCardImage(previewEl, objUrl, entry, gen);
                    return;
                }
            } catch (_) {}
            if (gen !== cardPreviewGen) return;
            if (size <= CARD_RAW_MAX_BYTES) {
                await _mountCardImage(previewEl, "/_tfb/raw" + entry.href, entry, gen);
            }
            return;
        }
        if (size <= CARD_RAW_MAX_BYTES) {
            await _mountCardImage(previewEl, "/_tfb/raw" + entry.href, entry, gen);
        }
        return;
    }

    if (entry.preview === "text") {
        try {
            const data = await apiGet("/_tfb/api/text?path=" + encodeURIComponent(entry.path) + "&snippet=1");
            if (gen !== cardPreviewGen || !previewEl.isConnected || data.binary) return;
            const pre = document.createElement("pre");
            pre.className = "card-snippet-pre";
            pre.textContent = data.content || "";
            previewEl.innerHTML = "";
            previewEl.appendChild(pre);
        } catch (_) {}
    }
}

function _pumpCardPreviewQueue() {
    while (cardPreviewActive < CARD_PREVIEW_CONCURRENCY && cardPreviewQueue.length) {
        const task = cardPreviewQueue.shift();
        if (task.gen !== cardPreviewGen || !task.previewEl.isConnected) continue;
        cardPreviewActive += 1;
        _loadCardPreviewTask(task).finally(() => {
            cardPreviewActive = Math.max(0, cardPreviewActive - 1);
            if (task.gen === cardPreviewGen) _pumpCardPreviewQueue();
        });
    }
}

function _observeCardPreview(entry, previewEl, gen) {
    const ext = entryExt(entry.name);
    const size = typeof entry.size === "number" ? entry.size : 0;
    const isJpegLarge = entry.preview === "image" && CARD_JPEG_EXTS.has(ext) && size > CARD_THUMB_MIN_BYTES;
    const needsFetch = !entry.broken && !entry.escaped && (
        entry.preview === "text" ||
        (entry.preview === "image" && (isJpegLarge || size <= CARD_RAW_MAX_BYTES))
    );
    if (!needsFetch) return;

    const enqueue = () => {
        if (gen !== cardPreviewGen || !previewEl.isConnected) return;
        cardPreviewQueue.push({ entry, previewEl, gen });
        _pumpCardPreviewQueue();
    };
    if (!cardPreviewObserver) {
        enqueue();
        return;
    }
    previewEl._tfbEnqueue = enqueue;
    cardPreviewObserver.observe(previewEl);
}

function renderCards(visible) {
    teardownCardPreviews();
    const gen = cardPreviewGen;
    el.cardGridView.innerHTML = "";
    if (!visible.length) {
        const empty = document.createElement("div");
        empty.className = "card-empty";
        empty.textContent = state.filterText ? "No matching files or folders." : "This folder is empty.";
        el.cardGridView.appendChild(empty);
        syncSelectAllState([]);
        renderFooter(visible);
        return;
    }

    if (typeof IntersectionObserver === "function") {
        cardPreviewObserver = new IntersectionObserver((entries) => {
            for (const io of entries) {
                if (!io.isIntersecting) continue;
                const node = io.target;
                cardPreviewObserver.unobserve(node);
                if (typeof node._tfbEnqueue === "function") {
                    const fn = node._tfbEnqueue;
                    node._tfbEnqueue = null;
                    fn();
                }
            }
        }, { root: el.tableWrap, rootMargin: "150px 0px" });
    }

    const indexMap = new Map();
    visible.forEach((entry, idx) => indexMap.set(entry.path, idx));
    const folders = visible.filter((e) => e.is_dir);
    const files = visible.filter((e) => !e.is_dir);

    const buildMoreBtn = (entry, card) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "row-btn card-more-btn";
        btn.textContent = "\u00b7\u00b7\u00b7";
        btn.setAttribute("aria-label", "Actions for " + entry.name);
        btn.setAttribute("aria-haspopup", "menu");
        btn.setAttribute("aria-expanded", "false");
        btn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            openRowMenu(entry, btn, card);
        });
        return btn;
    };

    const buildTitle = (entry) => {
        const titleBtn = document.createElement("a");
        titleBtn.className = "card-title-btn name-link";
        if (entry.broken) titleBtn.classList.add("broken");
        if (entry.escaped) titleBtn.classList.add("escaped");
        titleBtn.href = entry.is_dir ? entry.href : ("/_tfb/download" + entry.href);
        titleBtn.draggable = false;
        titleBtn.title = entry.symlink_target ? (entry.name + " -> " + entry.symlink_target) : entry.name;

        const icon = document.createElement("span");
        icon.className = "item-icon " + (entry.is_dir ? "icon-dir" : (entry.kind === "symlink" ? "icon-symlink" : "icon-file"));
        titleBtn.appendChild(icon);

        const nameSpan = document.createElement("span");
        nameSpan.className = "card-name";
        nameSpan.textContent = entry.name;
        titleBtn.appendChild(nameSpan);

        attachNameTooltip(titleBtn, {
            isTruncated: () => nameSpan.scrollWidth > nameSpan.clientWidth + 1,
            getText: () => entry.name,
            symlinkTarget: entry.symlink_target || "",
            symlinkClass: entry.broken ? "broken" : (entry.escaped ? "escaped" : ""),
        });
        return titleBtn;
    };

    if (folders.length) {
        const sec = document.createElement("section");
        const heading = document.createElement("h2");
        heading.className = "card-section-title";
        heading.textContent = "Folders";
        sec.appendChild(heading);
        const grid = document.createElement("div");
        grid.className = "folder-grid";

        for (const entry of folders) {
            const idx = indexMap.get(entry.path);
            const card = document.createElement("div");
            card.className = "folder-card";
            if (state.selected.has(entry.path)) card.classList.add("selected");
            if (state.focusedPath === entry.path) card.classList.add("focused");

            const cb = document.createElement("input");
            cb.type = "checkbox";
            cb.className = "card-check";
            cb.checked = state.selected.has(entry.path);
            cb.setAttribute("aria-label", "Select " + entry.name);

            card.appendChild(cb);
            card.appendChild(buildTitle(entry));
            card.appendChild(buildMoreBtn(entry, card));
            _bindItemInteractions(card, entry, idx, visible, cb);
            grid.appendChild(card);
        }
        sec.appendChild(grid);
        el.cardGridView.appendChild(sec);
    }

    if (files.length) {
        const sec = document.createElement("section");
        const heading = document.createElement("h2");
        heading.className = "card-section-title";
        heading.textContent = "Files";
        sec.appendChild(heading);
        const grid = document.createElement("div");
        grid.className = "file-grid";

        for (const entry of files) {
            const idx = indexMap.get(entry.path);
            const card = document.createElement("div");
            card.className = "file-card";
            if (state.selected.has(entry.path)) card.classList.add("selected");
            if (state.focusedPath === entry.path) card.classList.add("focused");

            const head = document.createElement("div");
            head.className = "card-head";
            const cb = document.createElement("input");
            cb.type = "checkbox";
            cb.className = "card-check";
            cb.checked = state.selected.has(entry.path);
            cb.setAttribute("aria-label", "Select " + entry.name);
            head.appendChild(cb);
            head.appendChild(buildTitle(entry));
            head.appendChild(buildMoreBtn(entry, card));
            card.appendChild(head);

            const preview = document.createElement("div");
            preview.className = "card-preview";
            const ext = entryExt(entry.name);
            const isLargeImg = entry.preview === "image" && !CARD_JPEG_EXTS.has(ext) && typeof entry.size === "number" && entry.size > CARD_RAW_MAX_BYTES;
            preview.appendChild(_buildCardIconWell(entry, isLargeImg ? (entry.size_human || "") : ""));
            card.appendChild(preview);
            _observeCardPreview(entry, preview, gen);

            const foot = document.createElement("div");
            foot.className = "card-foot";
            const left = document.createElement("span");
            left.textContent = entry.size_human || "";
            const right = document.createElement("span");
            if (state.searchEntries !== null) {
                right.textContent = entry.path.slice(0, Math.max(1, entry.path.lastIndexOf("/")));
            } else {
                right.textContent = entry.mtime_str || "";
            }
            foot.appendChild(left);
            foot.appendChild(right);
            card.appendChild(foot);

            _bindItemInteractions(card, entry, idx, visible, cb);
            grid.appendChild(card);
        }
        sec.appendChild(grid);
        el.cardGridView.appendChild(sec);
    }

    syncSelectAllState(visible);
    renderFooter(visible);
}


_teardownCardPreviews = teardownCardPreviews;
