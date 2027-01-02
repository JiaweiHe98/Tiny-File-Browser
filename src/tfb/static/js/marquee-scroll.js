// ---- Card Marquee Selection, Scroll Indicators & Resizable Columns ----

function initCardMarquee() {
    if (!el.tableWrap || !el.marqueeBox) return;
    let pointerId = null;
    let active = false;
    let startX = 0;
    let startY = 0;
    let lastClientX = 0;
    let lastClientY = 0;
    let additive = false;
    let preSelected = new Set();
    let preMeta = new Map();
    let rafId = 0;

    const finish = () => {
        if (pointerId === null) return;
        const wasActive = active;
        pointerId = null;
        active = false;
        if (rafId) {
            cancelAnimationFrame(rafId);
            rafId = 0;
        }
        el.marqueeBox.hidden = true;
        document.body.classList.remove("marquee-active");
        if (wasActive) {
            justFinishedMarquee = true;
            setTimeout(() => { justFinishedMarquee = false; }, 0);
        }
    };

    const updateMarquee = () => {
        rafId = 0;
        if (pointerId === null) return;
        const wrap = el.tableWrap;
        const wr = wrap.getBoundingClientRect();
        if (active) {
            if (lastClientY < wr.top + 28) wrap.scrollTop = Math.max(0, wrap.scrollTop - 12);
            else if (lastClientY > wr.bottom - 28) wrap.scrollTop = Math.min(wrap.scrollHeight, wrap.scrollTop + 12);
        }
        const curX = Math.max(0, Math.min(wrap.scrollWidth, lastClientX - wr.left + wrap.scrollLeft));
        const curY = Math.max(0, Math.min(wrap.scrollHeight, lastClientY - wr.top + wrap.scrollTop));
        if (!active) {
            if (Math.hypot(curX - startX, curY - startY) < 5) return;
            active = true;
            document.body.classList.add("marquee-active");
            el.marqueeBox.hidden = false;
        }

        const left = Math.min(startX, curX);
        const top = Math.min(startY, curY);
        const width = Math.abs(curX - startX);
        const height = Math.abs(curY - startY);
        el.marqueeBox.style.left = left + "px";
        el.marqueeBox.style.top = top + "px";
        el.marqueeBox.style.width = width + "px";
        el.marqueeBox.style.height = height + "px";

        const mLeft = left - wrap.scrollLeft + wr.left;
        const mRight = left + width - wrap.scrollLeft + wr.left;
        const mTop = top - wrap.scrollTop + wr.top;
        const mBottom = top + height - wrap.scrollTop + wr.top;

        const visible = getVisibleEntries();
        const byPath = new Map(visible.map((e) => [e.path, e]));
        const nextSel = additive ? new Set(preSelected) : new Set();
        const nextMeta = additive ? new Map(preMeta) : new Map();

        for (const card of el.cardGridView.querySelectorAll(".folder-card, .file-card")) {
            const r = card.getBoundingClientRect();
            const hit = r.right > mLeft && r.left < mRight && r.bottom > mTop && r.top < mBottom;
            const p = card.dataset.path;
            if (!p || !hit) continue;
            if (additive && preSelected.has(p)) {
                nextSel.delete(p);
                nextMeta.delete(p);
            } else {
                const existing = preMeta.get(p);
                const item = existing || freezePinnedEntry(byPath.get(p) || resolveEntry(p));
                if (item) {
                    nextSel.add(p);
                    nextMeta.set(p, item);
                }
            }
        }
        state.selected = nextSel;
        state.selectedMeta = nextMeta;
        syncSelectionDom(visible);

        if (lastClientY < wr.top + 28 || lastClientY > wr.bottom - 28) {
            rafId = requestAnimationFrame(updateMarquee);
        }
    };

    el.tableWrap.addEventListener("pointerdown", (ev) => {
        if (state.viewMode !== "card" || ev.pointerType !== "mouse" || ev.button !== 0) return;
        if (ev.target.closest(".folder-card, .file-card, .card-header-bar, button, a, input, .tfb-dropdown, #marquee-box")) return;
        const wr = el.tableWrap.getBoundingClientRect();
        if (ev.clientX - wr.left >= el.tableWrap.clientWidth || ev.clientY - wr.top >= el.tableWrap.clientHeight) return;

        pointerId = ev.pointerId;
        active = false;
        additive = ev.ctrlKey || ev.metaKey;
        preSelected = new Set(state.selected);
        preMeta = new Map(state.selectedMeta);
        startX = ev.clientX - wr.left + el.tableWrap.scrollLeft;
        startY = ev.clientY - wr.top + el.tableWrap.scrollTop;
        lastClientX = ev.clientX;
        lastClientY = ev.clientY;
    });
    window.addEventListener("pointermove", (ev) => {
        if (pointerId === null || ev.pointerId !== pointerId) return;
        lastClientX = ev.clientX;
        lastClientY = ev.clientY;
        if (!rafId) rafId = requestAnimationFrame(updateMarquee);
    });
    window.addEventListener("pointerup", (ev) => {
        if (ev.pointerId === pointerId) finish();
    });
    window.addEventListener("pointercancel", (ev) => {
        if (ev.pointerId === pointerId) finish();
    });
}


let scrollIndicatorRaf = 0;
let lastShellMetrics = "";

function scheduleScrollIndicatorUpdate() {
    if (!scrollIndicatorRaf) {
        scrollIndicatorRaf = requestAnimationFrame(() => {
            scrollIndicatorRaf = 0;
            updateTableScrollIndicators();
        });
    }
}

function updateTableScrollIndicators() {
    if (scrollIndicatorRaf) {
        cancelAnimationFrame(scrollIndicatorRaf);
        scrollIndicatorRaf = 0;
    }
    const shell = el.tableShell;
    const wrap = el.tableWrap;
    if (!shell || !wrap) {
        if (footerBaseText && el.footerStats) {
            el.footerStats.textContent = footerBaseText;
            el.footerStats.title = footerBaseText;
        }
        return;
    }
    const rawSt = wrap.scrollTop;
    const ch = wrap.clientHeight;
    const sh = wrap.scrollHeight;
    const maxScroll = Math.max(0, sh - ch);
    const st = Math.max(0, Math.min(maxScroll, rawSt));
    const overscroll = rawSt - st;
    const isScrollable = sh > ch + 2;
    const isCard = state.viewMode === "card";
    const theadH = isCard
        ? (el.cardHeaderBar ? Math.round(el.cardHeaderBar.getBoundingClientRect().height) : 39)
        : (el.fileTable.tHead ? Math.round(el.fileTable.tHead.getBoundingClientRect().height) : 0);
    const checkCell = isCard ? null : el.fileTable.querySelector("th.check-cell");
    const checkW = checkCell ? Math.round(checkCell.getBoundingClientRect().width) : 38;
    const vw = Math.max(0, wrap.offsetWidth - wrap.clientWidth);
    const hh = Math.max(0, wrap.offsetHeight - ch);
    const key = `${theadH}|${checkW}|${vw}|${hh}`;
    if (key !== lastShellMetrics) {
        lastShellMetrics = key;
        shell.style.setProperty("--thead-h", theadH + "px");
        shell.style.setProperty("--check-w", checkW + "px");
        shell.style.setProperty("--vscroll-w", vw + "px");
        shell.style.setProperty("--hscroll-h", hh + "px");
    }
    const canUp = st > 2;
    const canDown = st + ch < sh - 2;
    shell.classList.toggle("can-scroll-up", canUp);
    shell.classList.toggle("can-scroll-down", canDown);

    if (isCard && isScrollable && footerTotalCount > 0 && el.cardGridView) {
        const cards = el.cardGridView.querySelectorAll(".folder-card, .file-card");
        if (cards.length === footerTotalCount) {
            const wr = wrap.getBoundingClientRect();
            const topEdge = wr.top + theadH;
            const botEdge = wr.bottom;
            let firstIdx = -1;
            let lastIdx = -1;
            for (let i = 0; i < cards.length; i += 1) {
                const r = cards[i].getBoundingClientRect();
                const midY = r.top + r.height / 2 + overscroll;
                if (midY >= topEdge && firstIdx === -1) firstIdx = i;
                if (midY <= botEdge) lastIdx = i;
            }
            if (firstIdx < 0) firstIdx = cards.length - 1;
            if (lastIdx < firstIdx) lastIdx = firstIdx;
            const rangeText = `Showing ${firstIdx + 1}\u2013${lastIdx + 1} of ${footerBaseText}`;
            el.footerStats.textContent = rangeText;
            el.footerStats.title = rangeText;
            return;
        }
    }
    const rows = isCard ? [] : el.tbody.rows;
    if (!isCard && isScrollable && footerTotalCount > 0 && rows.length === footerTotalCount) {
        const n = rows.length;
        const mid = (i) => rows[i].offsetTop + rows[i].offsetHeight / 2;
        const search = (lo, target, wantFirst) => {
            let hi = n - 1, ans = wantFirst ? hi : lo;
            while (lo <= hi) {
                const m = (lo + hi) >> 1;
                if (wantFirst ? mid(m) >= target : mid(m) <= target) {
                    ans = m;
                    if (wantFirst) hi = m - 1; else lo = m + 1;
                } else {
                    if (wantFirst) lo = m + 1; else hi = m - 1;
                }
            }
            return ans;
        };
        const firstIdx = search(0, st + theadH, true);
        const lastIdx = Math.max(firstIdx, search(firstIdx, st + ch, false));
        const rangeText = `Showing ${firstIdx + 1}\u2013${lastIdx + 1} of ${footerBaseText}`;
        el.footerStats.textContent = rangeText;
        el.footerStats.title = rangeText;
        return;
    }
    if (footerBaseText) {
        el.footerStats.textContent = footerBaseText;
        el.footerStats.title = footerBaseText;
    }
}


let _applyResizableColumns = null;

function syncResizableColumns() {
    if (_applyResizableColumns) _applyResizableColumns();
}

function initResizableColumns() {
    const cols = Array.from(el.fileTable.querySelectorAll("col"));
    const headers = Array.from(el.fileTable.querySelectorAll("th"));
    const mins = headers.map((h) => Number(h.dataset.minWidth || 38));
    let desiredS2 = null;
    let desiredS3 = null;

    const lockFixedCols = () => {
        if (cols[0]) cols[0].style.width = "38px";
        if (cols[1]) cols[1].style.width = "auto";
        if (cols[4]) cols[4].style.width = "112px";
    };

    const applyColumnWidths = () => {
        if (document.body.classList.contains("resizing-columns")) return;
        if (desiredS2 === null && desiredS3 === null) return;
        lockFixedCols();
        const tableW = Math.max(680, el.tableWrap ? el.tableWrap.clientWidth : 0);
        const maxSizeMod = Math.max(mins[2] + mins[3], tableW - 38 - 112 - mins[1]);
        let s2 = desiredS2;
        let s3 = desiredS3;
        if (s2 !== null && s3 !== null && s2 + s3 > maxSizeMod) {
            const avail = Math.max(0, maxSizeMod - mins[2] - mins[3]);
            const ex2 = Math.max(0, s2 - mins[2]);
            const ex3 = Math.max(0, s3 - mins[3]);
            const exSum = ex2 + ex3;
            if (exSum > 0) {
                const add2 = Math.min(avail, Math.round(ex2 * (avail / exSum)));
                s2 = mins[2] + add2;
                s3 = mins[3] + (avail - add2);
            } else {
                s2 = mins[2];
                s3 = mins[3];
            }
        } else if (s2 !== null && s3 === null) {
            const est3 = Math.max(mins[3], Math.ceil(tableW * 0.22));
            s2 = Math.max(mins[2], Math.min(s2, maxSizeMod - est3));
        } else if (s3 !== null && s2 === null) {
            const est2 = Math.max(mins[2], Math.ceil(tableW * 0.14));
            s3 = Math.max(mins[3], Math.min(s3, maxSizeMod - est2));
        }
        if (s2 !== null && cols[2]) cols[2].style.width = s2 + "px";
        if (s3 !== null && cols[3]) cols[3].style.width = s3 + "px";
    };

    lockFixedCols();
    try {
        const saved = JSON.parse(lsGet(STORAGE_COLS) || "null");
        if (Array.isArray(saved) && saved.length === cols.length) {
            const has2 = typeof saved[2] === "number" && Number.isFinite(saved[2]) && saved[2] >= mins[2];
            const has3 = typeof saved[3] === "number" && Number.isFinite(saved[3]) && saved[3] >= mins[3];
            desiredS2 = has2 ? Math.round(saved[2]) : null;
            desiredS3 = has3 ? Math.round(saved[3]) : null;
        }
    } catch (_) {}
    _applyResizableColumns = applyColumnWidths;
    applyColumnWidths();

    for (const handle of el.fileTable.querySelectorAll(".column-resizer")) {
        handle.addEventListener("mousedown", (event) => {
            event.preventDefault();
            event.stopPropagation();
            const rects = headers.map((h) => h.getBoundingClientRect().width);
            lockFixedCols();
            if (cols[2]) cols[2].style.width = Math.max(mins[2], Math.round(rects[2])) + "px";
            if (cols[3]) cols[3].style.width = Math.max(mins[3], Math.round(rects[3])) + "px";

            const idx = headers.indexOf(handle.closest("th"));
            const nextIdx = idx + 1;
            if (idx < 1 || nextIdx >= cols.length - 1) return;
            const startX = event.clientX;
            const startW = idx === 1
                ? Math.max(mins[1], Math.round(rects[1]))
                : parseFloat(cols[idx].style.width);
            const nextStartW = parseFloat(cols[nextIdx].style.width);
            document.body.classList.add("resizing-columns");

            const onMove = (ev) => {
                const delta = ev.clientX - startX;
                const maxW = startW + nextStartW - mins[nextIdx];
                const nextW = Math.min(maxW, Math.max(mins[idx], startW + delta));
                if (idx === 1) {
                    cols[1].style.width = "auto";
                    cols[2].style.width = Math.round(startW + nextStartW - nextW) + "px";
                } else {
                    cols[idx].style.width = Math.round(nextW) + "px";
                    cols[nextIdx].style.width = Math.round(startW + nextStartW - nextW) + "px";
                }
            };
            const onUp = () => {
                document.body.classList.remove("resizing-columns");
                window.removeEventListener("mousemove", onMove);
                window.removeEventListener("mouseup", onUp);
                const w2 = Math.round(parseFloat(cols[2].style.width) || 0);
                const w3 = Math.round(parseFloat(cols[3].style.width) || 0);
                desiredS2 = w2 >= mins[2] ? w2 : null;
                desiredS3 = w3 >= mins[3] ? w3 : null;
                try {
                    lsSet(STORAGE_COLS, JSON.stringify([38, null, desiredS2, desiredS3, 112]));
                } catch (_) {}
                applyColumnWidths();
                scheduleScrollIndicatorUpdate();
            };
            window.addEventListener("mousemove", onMove);
            window.addEventListener("mouseup", onUp);
        });
    }
}

_scheduleScroll = scheduleScrollIndicatorUpdate;
_updateScroll = updateTableScrollIndicators;
