// ---- Online File Diff Modal (Text Split/Unified, Binary & Image Diff) ----

const DIFF_RENDER_CHUNK = 500;
const DIFF_MAX_SLICE = 200;
const DIFF_ALPHA_EXTS = new Set([".png", ".svg", ".webp", ".gif", ".ico", ".avif"]);
let diffReqId = 0;

const diffState = {
    pathA: "",
    pathB: "",
    layout: "split",
    userPickedLayout: false,
    contextLines: 3,
    wrap: true,
    ignoreWs: false,
    tail: false,
    fullscreen: false,
    data: null,
    flatItems: [],
    renderedCount: 0,
    changedHunks: [],
    activeHunkIdx: -1,
    tableEl: null,
    tbodyEl: null,
    loadMoreEl: null,
};

function setDiffFullscreen(enabled) {
    diffState.fullscreen = Boolean(enabled);
    if (el.diffDialog) el.diffDialog.classList.toggle("is-fullscreen", diffState.fullscreen);
    if (el.diffFullscreenBtn) {
        el.diffFullscreenBtn.setAttribute("aria-pressed", diffState.fullscreen ? "true" : "false");
        const label = diffState.fullscreen ? "Exit fullscreen" : "Enter fullscreen";
        el.diffFullscreenBtn.setAttribute("aria-label", label);
        el.diffFullscreenBtn.title = diffState.fullscreen ? "Exit fullscreen (f)" : "Fullscreen (f)";
    }
}

function _setDiffToggle(btn, active) {
    if (!btn) return;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", active ? "true" : "false");
}

function _mkSideBadge(lbl, isB) {
    return mkEl("span", "diff-side-badge " + (isB ? "is-b" : "is-a"), lbl);
}

function _mkPaneInner(lbl, isB, name, meta = "") {
    const inner = mkEl("div", "diff-pane-inner");
    inner.append(_mkSideBadge(lbl, isB), mkEl("span", "diff-pane-name", name));
    if (meta) inner.append(mkEl("span", "diff-pane-meta", meta));
    return inner;
}

function _syncDiffToolbar() {
    const isText = Boolean(diffState.data && diffState.data.mode === "text");
    const isSplit = diffState.layout === "split";
    if (el.diffToolbar) el.diffToolbar.hidden = !isText;
    _setDiffToggle(el.diffSplitBtn, isSplit);
    _setDiffToggle(el.diffUnifiedBtn, !isSplit);
    if (el.diffContextBtn) {
        const useCtx = diffState.contextLines >= 0;
        _setDiffToggle(el.diffContextBtn, useCtx);
        el.diffContextBtn.textContent = useCtx ? "Context" : "Full";
    }
    const truncated = Boolean(isText && diffState.data && diffState.data.truncated);
    if (el.diffHeadBtn) {
        el.diffHeadBtn.hidden = !truncated;
        el.diffHeadBtn.classList.toggle("active", !diffState.tail);
    }
    if (el.diffTailBtn) {
        el.diffTailBtn.hidden = !truncated;
        el.diffTailBtn.classList.toggle("active", diffState.tail);
    }
    if (el.diffWrapBtn) {
        _setDiffToggle(el.diffWrapBtn, diffState.wrap);
        el.diffWrapBtn.textContent = diffState.wrap ? "Wrap: On" : "Wrap: Off";
    }
    _setDiffToggle(el.diffWsBtn, diffState.ignoreWs);
    if (diffState.tableEl) diffState.tableEl.classList.toggle("is-wrap", diffState.wrap);
}

function _formatSignedBytes(delta) {
    const n = Number(delta || 0);
    if (n === 0) return "0 B delta";
    return (n > 0 ? "+" : "\u2212") + humanSize(Math.abs(n));
}

function _appendDiffPill(parent, text, cls = "") {
    parent.appendChild(mkEl("span", "tag-pill" + (cls ? " " + cls : ""), text));
}

function _renderDiffSummaryBar(data) {
    if (!el.diffSummaryBar) return;
    el.diffSummaryBar.innerHTML = "";
    el.diffSummaryBar.hidden = false;

    if (data.mode === "text") {
        const stats = data.stats || { added: 0, removed: 0, changed_hunks: 0 };
        el.diffSummaryBar.appendChild(mkEl("span", "diff-stat-add", "+" + stats.added));
        el.diffSummaryBar.appendChild(mkEl("span", "diff-stat-del", "\u2212" + stats.removed));

        const totalChanges = stats.added + stats.removed;
        const bars = mkEl("span", "diff-stat-bars");
        const addSq = totalChanges > 0 ? Math.round((stats.added / totalChanges) * 5) : 0;
        const delSq = totalChanges > 0 ? Math.min(5 - addSq, Math.round((stats.removed / totalChanges) * 5)) : 0;
        for (let i = 0; i < 5; i += 1) {
            bars.appendChild(mkEl("span", "diff-stat-sq" + (i < addSq ? " is-add" : (i < addSq + delSq ? " is-del" : ""))));
        }
        el.diffSummaryBar.appendChild(bars);

        if (data.identical) {
            _appendDiffPill(el.diffSummaryBar, "\u2713 Identical");
        } else if (data.text_identical) {
            _appendDiffPill(el.diffSummaryBar, "Text identical");
        } else {
            _appendDiffPill(
                el.diffSummaryBar,
                `${stats.changed_hunks} hunk${stats.changed_hunks === 1 ? "" : "s"}`
            );
        }

        if (data.line_endings_differ) {
            _appendDiffPill(el.diffSummaryBar, `${data.a.eol} \u2194 ${data.b.eol}`, "warn");
        }
        if (data.bom_differs) {
            _appendDiffPill(el.diffSummaryBar, "BOM differs", "warn");
        }
        if (data.trailing_nl_differs) {
            _appendDiffPill(el.diffSummaryBar, "Trailing NL differs", "warn");
        }
        if (data.truncated) {
            let label = `Truncated (${diffState.tail ? "tail" : "head"} 1 MB / 15k lines)`;
            if (data.full_identical === true) label += " \u00b7 Full SHA-256 match";
            else if (data.full_identical === false) label += " \u00b7 Full files differ";
            _appendDiffPill(el.diffSummaryBar, label, "warn");
        }
        return;
    }

    if (data.identical === true) _appendDiffPill(el.diffSummaryBar, "\u2713 Identical");
    else if (data.identical === false) _appendDiffPill(el.diffSummaryBar, "Files differ", "warn");
    else _appendDiffPill(el.diffSummaryBar, "SHA-256 skipped (>100 MB)");
}

function _appendMarkedText(parent, text, marks, markClass) {
    const str = String(text || "");
    if (!marks || !marks.length) {
        parent.appendChild(document.createTextNode(str));
        return;
    }
    let cursor = 0;
    for (const span of marks) {
        const start = Math.max(cursor, Math.min(str.length, Number(span[0] || 0)));
        const end = Math.max(start, Math.min(str.length, Number(span[1] || 0)));
        if (start > cursor) parent.appendChild(document.createTextNode(str.slice(cursor, start)));
        if (end > start) parent.appendChild(mkEl("span", markClass, str.slice(start, end)));
        cursor = end;
    }
    if (cursor < str.length) parent.appendChild(document.createTextNode(str.slice(cursor)));
}

function _buildDiffRowEl(row, layout) {
    const t = row.type;
    if (layout === "split") {
        const tr = mkEl("tr");
        const lnA = mkEl("td", "diff-ln");
        const codeA = mkEl("td", "diff-code diff-code-a");
        const lnB = mkEl("td", "diff-ln diff-ln-b");
        const codeB = mkEl("td", "diff-code diff-code-b");

        if (t === "eq") {
            lnA.textContent = row.ln_a !== null ? String(row.ln_a) : "";
            lnB.textContent = row.ln_b !== null ? String(row.ln_b) : "";
            codeA.textContent = row.text_a;
            codeB.textContent = row.text_b;
        } else if (t === "del") {
            lnA.classList.add("diff-del-ln");
            codeA.classList.add("diff-del");
            lnA.textContent = String(row.ln_a);
            codeA.textContent = row.text_a;
            lnB.classList.add("diff-empty");
            codeB.classList.add("diff-empty");
        } else if (t === "ins") {
            lnA.classList.add("diff-empty");
            codeA.classList.add("diff-empty");
            lnB.classList.add("diff-add-ln");
            codeB.classList.add("diff-add");
            lnB.textContent = String(row.ln_b);
            codeB.textContent = row.text_b;
        } else {
            lnA.classList.add("diff-del-ln");
            codeA.classList.add("diff-del");
            lnA.textContent = String(row.ln_a);
            _appendMarkedText(codeA, row.text_a, row.marks_a, "diff-mark-del");
            lnB.classList.add("diff-add-ln");
            codeB.classList.add("diff-add");
            lnB.textContent = String(row.ln_b);
            _appendMarkedText(codeB, row.text_b, row.marks_b, "diff-mark-add");
        }
        tr.append(lnA, codeA, lnB, codeB);
        return [tr];
    }

    // Unified layout
    const mkUnified = (kind, lnAVal, lnBVal, prefix, text, marks, markCls) => {
        const uTr = mkEl("tr");
        const cLnA = mkEl("td", "diff-ln", lnAVal !== null ? String(lnAVal) : "");
        const cLnB = mkEl("td", "diff-ln", lnBVal !== null ? String(lnBVal) : "");
        const cCode = mkEl("td", "diff-code");
        if (kind === "del") {
            cLnA.classList.add("diff-del-ln");
            cLnB.classList.add("diff-del-ln");
            cCode.classList.add("diff-del");
        } else if (kind === "ins") {
            cLnA.classList.add("diff-add-ln");
            cLnB.classList.add("diff-add-ln");
            cCode.classList.add("diff-add");
        }
        cCode.appendChild(mkEl("span", "diff-prefix", prefix));
        _appendMarkedText(cCode, text, marks, markCls);
        uTr.append(cLnA, cLnB, cCode);
        return uTr;
    };

    if (t === "eq") return [mkUnified("eq", row.ln_a, row.ln_b, " ", row.text_a, null, "")];
    if (t === "del") return [mkUnified("del", row.ln_a, null, "\u2212", row.text_a, null, "")];
    if (t === "ins") return [mkUnified("ins", null, row.ln_b, "+", row.text_b, null, "")];
    return [
        mkUnified("del", row.ln_a, null, "\u2212", row.text_a, row.marks_a, "diff-mark-del"),
        mkUnified("ins", null, row.ln_b, "+", row.text_b, row.marks_b, "diff-mark-add"),
    ];
}

async function _expandDiffGap(gapTr, gap, fromEnd, colSpan) {
    const reqId = diffReqId;
    const countA = gap.a_end - gap.a_start;
    const countB = gap.b_end - gap.b_start;
    const span = Math.max(countA, countB);
    const take = Math.min(span, DIFF_MAX_SLICE);

    let saStart, saEnd, sbStart, sbEnd;
    if (fromEnd) {
        saEnd = gap.a_end;
        saStart = Math.max(gap.a_start, saEnd - take);
        sbEnd = gap.b_end;
        sbStart = Math.max(gap.b_start, sbEnd - take);
    } else {
        saStart = gap.a_start;
        saEnd = Math.min(gap.a_end, saStart + take);
        sbStart = gap.b_start;
        sbEnd = Math.min(gap.b_end, sbStart + take);
    }

    const qs =
        "/_tfb/api/diff?a=" + encodeURIComponent(diffState.pathA) +
        "&b=" + encodeURIComponent(diffState.pathB) +
        `&slice_a=${saStart}:${saEnd}&slice_b=${sbStart}:${sbEnd}` +
        "&tail=" + (diffState.tail ? "1" : "0");
    try {
        const res = await apiGet(qs);
        if (reqId !== diffReqId || !gapTr.isConnected) return;
        const frag = document.createDocumentFragment();
        for (const r of res.rows || []) {
            for (const rowEl of _buildDiffRowEl(r, diffState.layout)) {
                frag.appendChild(rowEl);
            }
        }
        const remain = fromEnd
            ? {
                a_start: gap.a_start,
                a_end: saStart,
                b_start: gap.b_start,
                b_end: sbStart,
            }
            : {
                a_start: saEnd,
                a_end: gap.a_end,
                b_start: sbEnd,
                b_end: gap.b_end,
            };
        remain.count = Math.max(remain.a_end - remain.a_start, remain.b_end - remain.b_start);
        if (remain.count > 0) {
            const nextGap = _buildGapRowEl(remain, colSpan);
            if (fromEnd) {
                gapTr.parentNode.insertBefore(nextGap, gapTr);
                gapTr.parentNode.insertBefore(frag, gapTr);
            } else {
                gapTr.parentNode.insertBefore(frag, gapTr);
                gapTr.parentNode.insertBefore(nextGap, gapTr);
            }
        } else {
            gapTr.parentNode.insertBefore(frag, gapTr);
        }
        gapTr.remove();
    } catch (err) {
        toast(err.message || "Failed to expand context", "error");
    }
}

function _buildGapRowEl(gap, colSpan) {
    const tr = mkEl("tr", "diff-gap-row");
    const td = mkEl("td");
    td.colSpan = colSpan;
    td.append(mkEl("span", "", `\u22ee ${gap.count} unchanged line${gap.count === 1 ? "" : "s"} `));
    const addBtn = (lbl, fromEnd) => {
        const b = mkEl("button", "diff-gap-btn", lbl);
        b.type = "button";
        b.onclick = () => _expandDiffGap(tr, gap, fromEnd, colSpan);
        td.append(b);
    };
    if (gap.count <= DIFF_MAX_SLICE) addBtn(`Expand ${gap.count}`, false);
    else {
        addBtn(`Expand first ${DIFF_MAX_SLICE}`, false);
        addBtn(`Expand last ${DIFF_MAX_SLICE}`, true);
    }
    tr.append(td);
    return tr;
}

function _updateHunkPosLabel() {
    if (!el.diffHunkPos) return;
    const total = diffState.changedHunks.length;
    const cur = total > 0 && diffState.activeHunkIdx >= 0 ? diffState.activeHunkIdx + 1 : 0;
    el.diffHunkPos.textContent = `${cur}/${total}`;
}

function _jumpToHunk(delta) {
    const total = diffState.changedHunks.length;
    if (!total) return;
    diffState.activeHunkIdx = diffState.activeHunkIdx < 0
        ? (delta >= 0 ? 0 : total - 1)
        : (diffState.activeHunkIdx + delta + total) % total;
    const target = diffState.changedHunks[diffState.activeHunkIdx];
    if (target) {
        if (!target.el || !target.el.isConnected) {
            _renderNextDiffRows(diffState.flatItems.length - diffState.renderedCount);
        }
        if (target.el && target.el.scrollIntoView) target.el.scrollIntoView({ block: "center" });
    }
    _updateHunkPosLabel();
}

function _renderDiffMinimap() {
    if (!el.diffMinimap) return;
    el.diffMinimap.innerHTML = "";
    const items = diffState.flatItems;
    const hasChanges = items.length && diffState.data && diffState.data.mode === "text" && items.some((it) => it.kind === "row" && it.row.type !== "eq");
    el.diffMinimap.hidden = !hasChanges;
    if (!hasChanges) return;
    const total = items.length;
    const frag = document.createDocumentFragment();
    for (let i = 0; i < total; i += 1) {
        const it = items[i];
        if (it.kind !== "row" || it.row.type === "eq") continue;
        const tick = mkEl("div", "diff-mm-tick " + (it.row.type === "ins" ? "is-add" : (it.row.type === "del" ? "is-del" : "is-rep")));
        tick.style.top = ((i / total) * 100).toFixed(2) + "%";
        tick.style.height = Math.max(0.4, 100 / total).toFixed(2) + "%";
        frag.append(tick);
    }
    el.diffMinimap.append(frag);
}

function _renderNextDiffRows(limit) {
    if (!diffState.tbodyEl) return;
    const colSpan = diffState.layout === "split" ? 4 : 3;
    const end = Math.min(diffState.flatItems.length, diffState.renderedCount + Math.max(0, limit));
    const frag = document.createDocumentFragment();
    for (let i = diffState.renderedCount; i < end; i += 1) {
        const item = diffState.flatItems[i];
        if (item.kind === "gap") {
            frag.append(_buildGapRowEl(item.gap, colSpan));
        } else if (item.kind === "hunk") {
            const tr = mkEl("tr", "diff-hunk-row");
            if (item.hasChanges) tr.dataset.changedHunk = "1";
            const td = mkEl("td", "", item.header);
            td.colSpan = colSpan;
            tr.append(td);
            item.hunkRef.el = tr;
            frag.append(tr);
        } else if (item.kind === "row") {
            frag.append(..._buildDiffRowEl(item.row, diffState.layout));
        }
    }
    diffState.tbodyEl.append(frag);
    diffState.renderedCount = end;
    if (diffState.loadMoreEl) {
        const left = diffState.flatItems.length - diffState.renderedCount;
        diffState.loadMoreEl.hidden = left <= 0;
        const info = diffState.loadMoreEl.querySelector(".diff-left-label");
        if (info) info.textContent = `${left} more row${left === 1 ? "" : "s"}`;
    }
}

function _renderTextDiff(data) {
    el.diffBody.innerHTML = "";
    diffState.flatItems = [];
    diffState.renderedCount = 0;
    diffState.changedHunks = [];
    diffState.activeHunkIdx = -1;
    const hunks = data.hunks || [];
    if (!hunks.length) {
        el.diffBody.append(mkEl("div", "card-empty", data.identical ? "Files are identical." : "No text differences found in the compared window."));
        diffState.tableEl = diffState.tbodyEl = diffState.loadMoreEl = null;
        if (el.diffMinimap) el.diffMinimap.hidden = true;
        _updateHunkPosLabel();
        _syncDiffToolbar();
        return;
    }
    for (const h of hunks) {
        if (h.gap_before) diffState.flatItems.push({ kind: "gap", gap: h.gap_before });
        const hunkRef = { el: null };
        if (h.has_changes) diffState.changedHunks.push(hunkRef);
        diffState.flatItems.push({ kind: "hunk", header: h.header, hasChanges: h.has_changes, hunkRef });
        for (const r of h.rows || []) diffState.flatItems.push({ kind: "row", row: r });
    }
    if (data.gap_after) diffState.flatItems.push({ kind: "gap", gap: data.gap_after });

    const table = mkEl("table", "diff-table" + (diffState.wrap ? " is-wrap" : ""));
    // Guard single-side selection in Split view so copying left/right doesn't interleave columns.
    table.addEventListener("pointerdown", (ev) => {
        if (diffState.layout !== "split") {
            table.classList.remove("select-side-a", "select-side-b");
            return;
        }
        const a = ev.target.closest(".diff-code-a"), b = ev.target.closest(".diff-code-b");
        if (a || b) {
            table.classList.toggle("select-side-a", Boolean(a));
            table.classList.toggle("select-side-b", !a);
        }
    });

    const cg = mkEl("colgroup");
    for (const c of diffState.layout === "split" ? ["diff-col-ln", "diff-col-code", "diff-col-ln", "diff-col-code"] : ["diff-col-ln", "diff-col-ln", "diff-col-code"]) cg.append(mkEl("col", c));
    const thead = mkEl("thead");
    const hdrTr = mkEl("tr");
    if (diffState.layout === "split") {
        const sameDir = parentDirOf(data.a.path) === parentDirOf(data.b.path);
        const metaFor = (m) => [sameDir ? "" : parentDirOf(m.path), `${m.lines}L`].filter(Boolean).join(" \u00b7 ");
        for (const [lbl, isB, m, cls] of [["A", false, data.a, "diff-pane-a"], ["B", true, data.b, "diff-pane-b"]]) {
            const th = mkEl("th", "diff-pane-head " + cls);
            th.colSpan = 2;
            th.title = m.path;
            th.append(_mkPaneInner(lbl, isB, m.name, metaFor(m)));
            hdrTr.append(th);
        }
    } else {
        const thLnA = mkEl("th", "diff-ln diff-ln-head"), thLnB = mkEl("th", "diff-ln diff-ln-head"), thBoth = mkEl("th", "diff-pane-head");
        thLnA.append(_mkSideBadge("A", false));
        thLnB.append(_mkSideBadge("B", true));
        const inner = mkEl("div", "diff-pane-inner");
        inner.append(_mkSideBadge("A", false), mkEl("span", "diff-pane-name", data.a.name), mkEl("span", "muted-meta", "\u2192"), _mkSideBadge("B", true), mkEl("span", "diff-pane-name", data.b.name));
        thBoth.title = `${data.a.path} \u2192 ${data.b.path}`;
        thBoth.append(inner);
        hdrTr.append(thLnA, thLnB, thBoth);
    }
    thead.append(hdrTr);
    const tbody = mkEl("tbody");
    table.append(cg, thead, tbody);
    const loadMore = mkEl("div", "diff-load-more");
    loadMore.hidden = true;
    const mkMore = (lbl, fn) => { const b = mkEl("button", "button compact-btn", lbl); b.type = "button"; b.onclick = fn; return b; };
    loadMore.append(mkEl("span", "muted-meta diff-left-label"), mkMore(`Load next ${DIFF_RENDER_CHUNK}`, () => _renderNextDiffRows(DIFF_RENDER_CHUNK)), mkMore("Show all", () => _renderNextDiffRows(diffState.flatItems.length - diffState.renderedCount)));
    el.diffBody.append(table, loadMore);

    Object.assign(diffState, { tableEl: table, tbodyEl: tbody, loadMoreEl: loadMore });
    _renderNextDiffRows(DIFF_RENDER_CHUNK);
    _renderDiffMinimap();
    _updateHunkPosLabel();
    _syncDiffToolbar();
}

function _renderNonTextDiff(data) {
    el.diffBody.innerHTML = "";
    diffState.tableEl = diffState.tbodyEl = diffState.loadMoreEl = null;
    diffState.flatItems = [];
    diffState.changedHunks = [];
    if (el.diffMinimap) el.diffMinimap.hidden = true;

    const isImage = data.mode === "image";
    const { a, b } = data;
    const wrap = mkEl("div", "diff-non-text");
    const fmtMime = (m) => [m.format, m.mime].filter(Boolean).join(" \u00b7 ") || "\u2014";
    const fmtSize = (m) => `${m.size_human || "0 B"} (${Number(m.size || 0).toLocaleString()} B)`;
    const fmtDim = (m) => (m.width && m.height ? `${m.width} \u00d7 ${m.height} px` : "Unknown");
    const rows = [
        ["Filename", a.name, b.name, a.name !== b.name],
        ["Path", a.path, b.path, a.path !== b.path],
        ["Size", fmtSize(a), fmtSize(b), a.size !== b.size],
        ["Format / MIME", fmtMime(a), fmtMime(b), (a.format || "") !== (b.format || "") || (a.mime || "") !== (b.mime || "")],
    ];
    if (isImage) rows.push(["Dimensions", fmtDim(a), fmtDim(b), (a.width || 0) !== (b.width || 0) || (a.height || 0) !== (b.height || 0)]);
    rows.push(
        ["Modified", a.mtime_str || "\u2014", b.mtime_str || "\u2014", false],
        ["SHA-256", a.sha256, b.sha256, Boolean(a.sha256 && b.sha256 && a.sha256 !== b.sha256), "h"],
        ["Actions", a, b, false, "a"],
    );

    const table = mkEl("table", "diff-meta-table");
    const cg = mkEl("colgroup");
    cg.append(mkEl("col", "diff-meta-col-prop"), mkEl("col"), mkEl("col"));
    const thead = mkEl("thead");
    const htr = mkEl("tr");
    htr.append(mkEl("th", "diff-meta-prop", "Property"));
    for (const [lbl, isB, m] of [["A", false, a], ["B", true, b]]) {
        const th = mkEl("th", "diff-meta-head");
        th.title = m.path;
        th.append(_mkPaneInner(lbl, isB, m.name));
        htr.append(th);
    }
    thead.append(htr);

    const tbody = mkEl("tbody");
    if (isImage) {
        const ptr = mkEl("tr", "diff-meta-preview-row");
        ptr.append(mkEl("td", "diff-meta-prop", "Preview"));
        for (const m of [a, b]) {
            const td = mkEl("td", "diff-img-cell");
            const box = mkEl("div", "diff-img-box" + (DIFF_ALPHA_EXTS.has(entryExt(m.name)) ? " has-grid" : ""));
            const img = mkEl("img");
            img.src = "/_tfb/raw" + m.href;
            img.alt = m.name;
            img.draggable = false;
            box.append(img);
            td.append(box);
            ptr.append(td);
        }
        tbody.append(ptr);
    }

    for (const [prop, va, vb, diff, kind] of rows) {
        const tr = mkEl("tr", diff ? "is-diff-mismatch" : "");
        const ptd = mkEl("td", "diff-meta-prop", prop);
        if (diff) ptd.append(mkEl("span", "diff-mismatch-badge", "Differs"));
        tr.append(ptd);
        for (const v of [va, vb]) {
            const td = mkEl("td", kind === "a" ? "" : "diff-meta-val");
            if (kind === "h") {
                const hw = mkEl("div", "diff-meta-hash");
                hw.append(mkEl("code", "", v || "Skipped (>100 MB)"));
                if (v) {
                    const cp = mkEl("button", "button compact-btn", "Copy");
                    cp.type = "button";
                    cp.onclick = async () => { if (await copyText(v, "SHA-256 copied")) flashButtonCopied(cp); };
                    hw.append(cp);
                }
                td.append(hw);
            } else if (kind === "a") {
                const grp = mkEl("div", "diff-tb-group");
                const dl = mkEl("a", "button compact-btn", "Download");
                dl.href = "/_tfb/download" + v.href;
                grp.append(dl);
                if (isImage) {
                    const ex = mkEl("button", "button compact-btn", "View EXIF");
                    ex.type = "button";
                    ex.onclick = () => { if (typeof openPreview === "function") openPreview(v, { openExif: true }); };
                    grp.append(ex);
                }
                const hx = mkEl("button", "button compact-btn", "Open in Hex Viewer");
                hx.type = "button";
                hx.onclick = () => { if (typeof openHexForEntry === "function") openHexForEntry(v); };
                grp.append(hx);
                td.append(grp);
            } else {
                td.textContent = v;
            }
            tr.append(td);
        }
        tbody.append(tr);
    }
    table.append(cg, thead, tbody);
    wrap.append(table);
    el.diffBody.append(wrap);
    _syncDiffToolbar();
}

function _buildUnifiedPatch(data) {
    const lines = [
        `--- a${data.a.path}`,
        `+++ b${data.b.path}`,
    ];
    for (const h of data.hunks || []) {
        lines.push(h.header);
        for (const r of h.rows || []) {
            if (r.type === "eq") lines.push(" " + r.text_a);
            else if (r.type === "del") lines.push("-" + r.text_a);
            else if (r.type === "ins") lines.push("+" + r.text_b);
            else {
                lines.push("-" + r.text_a);
                lines.push("+" + r.text_b);
            }
        }
    }
    return lines.join("\n") + "\n";
}

async function loadDiff() {
    if (!diffState.pathA || !diffState.pathB) return;
    const reqId = (diffReqId += 1);
    if (el.diffStaleBanner) el.diffStaleBanner.hidden = true;
    el.diffBody.innerHTML = "<p class='muted-meta' style='padding:16px'>Computing diff...</p>";
    const qs =
        "/_tfb/api/diff?a=" + encodeURIComponent(diffState.pathA) +
        "&b=" + encodeURIComponent(diffState.pathB) +
        "&context=" + encodeURIComponent(String(diffState.contextLines)) +
        "&ignore_ws=" + (diffState.ignoreWs ? "1" : "0") +
        "&tail=" + (diffState.tail ? "1" : "0");
    try {
        const data = await apiGet(qs);
        if (reqId !== diffReqId) return;
        diffState.data = data;
        el.diffTitle.textContent = `${data.a.name} \u2194 ${data.b.name}`;
        const pathPair = `${data.a.path} vs ${data.b.path}`;
        el.diffSubtitle.textContent = data.mode === "text"
            ? `${pathPair} \u00b7 ${data.a.size_human} (${data.a.lines}L) \u2192 ${data.b.size_human} (${data.b.lines}L)`
            : `${data.mode === "image" ? "Image" : "Binary"} comparison \u00b7 ${data.a.size_human} \u2192 ${data.b.size_human} (${_formatSignedBytes(data.size_delta)})`;
        el.diffSubtitle.title = pathPair;
        _renderDiffSummaryBar(data);
        if (data.mode === "text") _renderTextDiff(data);
        else _renderNonTextDiff(data);
    } catch (err) {
        if (reqId !== diffReqId) return;
        diffState.data = null;
        _syncDiffToolbar();
        if (el.diffSummaryBar) el.diffSummaryBar.hidden = true;
        if (el.diffMinimap) el.diffMinimap.hidden = true;
        const errP = mkEl("p", "muted-meta", err.message || "Diff failed");
        errP.style.padding = "16px";
        el.diffBody.replaceChildren(errP);
    }
}

function openDiff(pathA, pathB) {
    if (!pathA || !pathB || !el.diffDialog) return;
    diffState.pathA = pathA;
    diffState.pathB = pathB;
    diffState.tail = false;
    diffState.data = null;
    if (!diffState.userPickedLayout) {
        diffState.layout = window.innerWidth <= 680 ? "unified" : "split";
    }
    setDiffFullscreen(false);
    resetButtonFeedback(el.diffCopyPatchBtn);
    el.diffTitle.textContent = "Diff";
    el.diffSubtitle.textContent = `${pathA} vs ${pathB}`;
    if (el.diffSummaryBar) el.diffSummaryBar.hidden = true;
    if (el.diffStaleBanner) el.diffStaleBanner.hidden = true;
    _syncDiffToolbar();
    if (!el.diffDialog.open) openDialog(el.diffDialog);
    loadDiff();
}

function notifyDiffFsChange(changedPath) {
    if (!el.diffDialog || !el.diffDialog.open || !el.diffStaleBanner) return;
    const p = changedPath || "/";
    const dirs = [parentDirOf(diffState.pathA), parentDirOf(diffState.pathB)];
    const hit =
        p === "/" ||
        p === diffState.pathA ||
        p === diffState.pathB ||
        dirs.includes(p) ||
        diffState.pathA.startsWith(p + "/") ||
        diffState.pathB.startsWith(p + "/");
    if (hit) el.diffStaleBanner.hidden = false;
}

// Diff dialog event wiring
if (el.diffDialog) {
    el.diffDialog.addEventListener("close", () => {
        diffReqId += 1;
        setDiffFullscreen(false);
        diffState.userPickedLayout = false;
        diffState.data = null;
        if (el.diffStaleBanner) el.diffStaleBanner.hidden = true;
        resetButtonFeedback(el.diffCopyPatchBtn);
        el.diffBody.innerHTML = "";
    });
    el.diffDialog.addEventListener("cancel", (ev) => {
        if (getTopOpenDialog() !== el.diffDialog) return;
        if (diffState.fullscreen) {
            ev.preventDefault();
            setDiffFullscreen(false);
        }
    });
    document.addEventListener("keydown", (ev) => {
        if (!el.diffDialog.open || getTopOpenDialog() !== el.diffDialog) return;
        if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
        const tag = document.activeElement && document.activeElement.tagName;
        if (tag === "INPUT" || tag === "TEXTAREA") return;
        if (ev.key.toLowerCase() === "f") {
            ev.preventDefault();
            setDiffFullscreen(!diffState.fullscreen);
        } else if (ev.key === "[") {
            ev.preventDefault();
            _jumpToHunk(-1);
        } else if (ev.key === "]") {
            ev.preventDefault();
            _jumpToHunk(1);
        }
    });
}
if (el.diffCloseBtn) el.diffCloseBtn.addEventListener("click", () => el.diffDialog.close());
if (el.diffFullscreenBtn) el.diffFullscreenBtn.addEventListener("click", () => setDiffFullscreen(!diffState.fullscreen));
if (el.diffSplitBtn) {
    el.diffSplitBtn.addEventListener("click", () => {
        diffState.userPickedLayout = true;
        diffState.layout = "split";
        if (diffState.data && diffState.data.mode === "text") _renderTextDiff(diffState.data);
    });
}
if (el.diffUnifiedBtn) {
    el.diffUnifiedBtn.addEventListener("click", () => {
        diffState.userPickedLayout = true;
        diffState.layout = "unified";
        if (diffState.data && diffState.data.mode === "text") _renderTextDiff(diffState.data);
    });
}
if (el.diffContextBtn) {
    el.diffContextBtn.addEventListener("click", () => {
        diffState.contextLines = diffState.contextLines >= 0 ? -1 : 3;
        loadDiff();
    });
}
if (el.diffHeadBtn) {
    el.diffHeadBtn.addEventListener("click", () => {
        diffState.tail = false;
        loadDiff();
    });
}
if (el.diffTailBtn) {
    el.diffTailBtn.addEventListener("click", () => {
        diffState.tail = true;
        loadDiff();
    });
}
if (el.diffWrapBtn) {
    el.diffWrapBtn.addEventListener("click", () => {
        diffState.wrap = !diffState.wrap;
        _syncDiffToolbar();
    });
}
if (el.diffWsBtn) {
    el.diffWsBtn.addEventListener("click", () => {
        diffState.ignoreWs = !diffState.ignoreWs;
        loadDiff();
    });
}
if (el.diffSwapBtn) {
    el.diffSwapBtn.addEventListener("click", () => {
        const tmp = diffState.pathA;
        diffState.pathA = diffState.pathB;
        diffState.pathB = tmp;
        loadDiff();
    });
}
if (el.diffPrevBtn) el.diffPrevBtn.addEventListener("click", () => _jumpToHunk(-1));
if (el.diffNextBtn) el.diffNextBtn.addEventListener("click", () => _jumpToHunk(1));
if (el.diffReloadBtn) el.diffReloadBtn.addEventListener("click", loadDiff);
if (el.diffStaleReloadBtn) el.diffStaleReloadBtn.addEventListener("click", loadDiff);
if (el.diffCopyPatchBtn) {
    el.diffCopyPatchBtn.addEventListener("click", async () => {
        if (!diffState.data || diffState.data.mode !== "text") return;
        const ok = await copyText(_buildUnifiedPatch(diffState.data), "Copied unified patch");
        if (ok) flashButtonCopied(el.diffCopyPatchBtn);
    });
}
if (el.diffDlPatchBtn) {
    el.diffDlPatchBtn.addEventListener("click", () => {
        if (!diffState.data || diffState.data.mode !== "text") return;
        const blob = new Blob([_buildUnifiedPatch(diffState.data)], { type: "text/x-diff;charset=utf-8" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `${diffState.data.a.name}-vs-${diffState.data.b.name}.patch`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 3000);
    });
}
if (el.diffMinimap) {
    el.diffMinimap.addEventListener("click", (ev) => {
        const rect = el.diffMinimap.getBoundingClientRect();
        if (rect.height <= 0) return;
        const ratio = Math.max(0, Math.min(1, (ev.clientY - rect.top) / rect.height));
        el.diffBody.scrollTop = ratio * Math.max(0, el.diffBody.scrollHeight - el.diffBody.clientHeight);
    });
}
