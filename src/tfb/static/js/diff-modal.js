// ---- Online File Diff Modal State, Loading & Events ----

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


async function loadDiff() {
    if (!diffState.pathA || !diffState.pathB) return;
    const reqId = (diffReqId += 1);
    diffState.loading = true;
    diffState.stale = false;
    if (el.diffStaleBanner) el.diffStaleBanner.hidden = true;
    _syncDiffToolbar();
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
        diffState.loading = false;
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
        diffState.loading = false;
        diffState.data = null;
        _resetDiffRenderState();
        _updateHunkPosLabel();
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
    diffState.loading = false;
    diffState.stale = false;
    diffState.data = null;
    _resetDiffRenderState();
    _updateHunkPosLabel();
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
    if (hit) {
        diffState.stale = true;
        el.diffStaleBanner.hidden = false;
        _syncDiffToolbar();
    }
}

// Diff dialog event wiring
if (el.diffDialog) {
    el.diffDialog.addEventListener("close", () => {
        diffReqId += 1;
        setDiffFullscreen(false);
        diffState.userPickedLayout = false;
        diffState.loading = false;
        diffState.stale = false;
        diffState.data = null;
        _resetDiffRenderState();
        _updateHunkPosLabel();
        _syncDiffToolbar();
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
    bindDialogBackdropClick(el.diffDialog, () => {
        if (diffState.fullscreen) return;
        el.diffDialog.close();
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
        const reason = _getPatchUiBlockReason(diffState.data);
        if (reason) {
            toast(reason, "error");
            return;
        }
        const ok = await copyText(_buildUnifiedPatch(diffState.data), "Copied unified patch");
        if (ok) flashButtonCopied(el.diffCopyPatchBtn);
    });
}
if (el.diffDlPatchBtn) {
    el.diffDlPatchBtn.addEventListener("click", () => {
        const reason = _getPatchUiBlockReason(diffState.data);
        if (reason) {
            toast(reason, "error");
            return;
        }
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
