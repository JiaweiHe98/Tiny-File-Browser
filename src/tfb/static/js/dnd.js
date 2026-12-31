// ---- Unified Internal & External Drag & Drop Coordinator ----

const TFB_DRAG_MIME = "application/x-tfb-entries";
let dragDepth = 0;
let internalDragPaths = [];
let internalDragItems = new Map();
let internalDragEls = [];
let activeDropTargetEl = null;
let dropAltHeld = false;

const _dragTypes = (ev) => Array.from((ev.dataTransfer && ev.dataTransfer.types) || []);
const _isInternalDrag = (ev) => internalDragPaths.length > 0 || _dragTypes(ev).includes(TFB_DRAG_MIME);
const _isExternalFileDrag = (ev) => !internalDragPaths.length && _dragTypes(ev).includes("Files");

function _syncDragSourceClasses(copyMode) {
    for (const node of internalDragEls) {
        node.classList.toggle("is-drag-source", !copyMode);
        node.classList.toggle("is-drag-copy-source", copyMode);
    }
}

function _setDropPill(text, mode = "") {
    if (!el.dropPill) return;
    if (!text) {
        el.dropPill.hidden = true;
        el.dropPill.textContent = "";
        el.dropPill.classList.remove("is-copy", "is-invalid");
        return;
    }
    el.dropPill.textContent = text;
    el.dropPill.classList.toggle("is-copy", mode === "copy");
    el.dropPill.classList.toggle("is-invalid", mode === "invalid");
    el.dropPill.hidden = false;
}

function _clearDropTarget() {
    if (activeDropTargetEl) {
        activeDropTargetEl.classList.remove("is-drop-target", "is-drop-copy");
        activeDropTargetEl = null;
    }
}

function clearDragState() {
    dragDepth = 0;
    for (const node of internalDragEls) {
        node.classList.remove("is-drag-source", "is-drag-copy-source");
    }
    internalDragEls = [];
    internalDragPaths = [];
    internalDragItems.clear();
    dropAltHeld = false;
    _clearDropTarget();
    el.dropZone.classList.remove("dragging");
    _setDropPill("");
}

function _internalDropIssue(dest, paths, copyMode) {
    if (!dest) return "Drop onto a folder";
    for (const src of paths) {
        if (dest === src || dest.startsWith(src + "/")) {
            return "Cannot drop folder into itself";
        }
    }
    if (!copyMode && paths.length && paths.every((src) => parentDirOf(src) === dest)) {
        return "Already in this folder";
    }
    return "";
}

function _paintDragFeedback(targetEl, isInternal, copyMode) {
    if (isInternal) _syncDragSourceClasses(copyMode);
    if (targetEl !== activeDropTargetEl) {
        _clearDropTarget();
        activeDropTargetEl = targetEl;
    }
    if (activeDropTargetEl) {
        const dest = activeDropTargetEl.dataset.dropDir || "";
        const label = dest === "/" ? "/" : dest.split("/").pop();
        if (isInternal) {
            const issue = _internalDropIssue(dest, internalDragPaths, copyMode);
            activeDropTargetEl.classList.toggle("is-drop-target", !copyMode && !issue);
            activeDropTargetEl.classList.toggle("is-drop-copy", copyMode && !issue);
            if (issue) _setDropPill(issue, "invalid");
            else {
                const count = internalDragPaths.length;
                const verb = copyMode ? "Copy" : "Move";
                _setDropPill(`${verb} ${count} item${count === 1 ? "" : "s"} to ${label}`, copyMode ? "copy" : "");
            }
        } else {
            activeDropTargetEl.classList.add("is-drop-target");
            activeDropTargetEl.classList.remove("is-drop-copy");
            _setDropPill("Upload to " + label);
        }
        return;
    }
    if (isInternal) {
        const count = internalDragPaths.length;
        _setDropPill(`Drag ${count} item${count === 1 ? "" : "s"} onto a folder (Alt to copy)`);
    } else {
        const curLabel = state.currentPath === "/" ? "/" : state.currentPath.split("/").pop();
        _setDropPill("Upload to " + curLabel);
    }
}

function beginInternalDrag(ev, paths, items = []) {
    if (state.info.read_only || !paths || !paths.length) return;
    internalDragPaths = paths.slice();
    internalDragItems.clear();
    if (Array.isArray(items)) {
        for (const it of items) {
            const frozen = freezePinnedEntry(it);
            if (frozen) internalDragItems.set(frozen.path, frozen);
        }
    }
    dropAltHeld = Boolean(ev.altKey);
    const pathSet = new Set(internalDragPaths);
    internalDragEls = Array.from(
        document.querySelectorAll("#file-tbody tr[data-path], #card-grid-view [data-path]")
    ).filter((n) => pathSet.has(n.dataset.path));
    _syncDragSourceClasses(dropAltHeld);
    if (ev.dataTransfer) {
        try {
            ev.dataTransfer.setData(TFB_DRAG_MIME, JSON.stringify(internalDragPaths));
            ev.dataTransfer.setData("text/plain", internalDragPaths.join("\n"));
            ev.dataTransfer.effectAllowed = "copyMove";
            if (typeof ev.dataTransfer.setDragImage === "function") {
                const ghost = document.createElement("div");
                ghost.className = "drag-ghost";
                ghost.textContent = internalDragPaths.length === 1
                    ? (internalDragPaths[0].split("/").pop() || internalDragPaths[0])
                    : `${internalDragPaths.length} items`;
                document.body.appendChild(ghost);
                ev.dataTransfer.setDragImage(ghost, 14, 14);
                requestAnimationFrame(() => ghost.remove());
            }
        } catch (_) {}
    }
}

document.addEventListener("dragenter", (ev) => {
    if (state.info.read_only) return;
    const isInternal = _isInternalDrag(ev);
    const isExt = !isInternal && _isExternalFileDrag(ev);
    if (!isInternal && !isExt) return;
    ev.preventDefault();
    dragDepth += 1;
    dropAltHeld = Boolean(ev.altKey);
    if (isExt) el.dropZone.classList.add("dragging");
    const targetEl = ev.target && ev.target.closest ? ev.target.closest("[data-drop-dir]") : null;
    _paintDragFeedback(targetEl, isInternal, dropAltHeld);
});

document.addEventListener("dragover", (ev) => {
    if (state.info.read_only) return;
    const isInternal = _isInternalDrag(ev);
    const isExt = !isInternal && _isExternalFileDrag(ev);
    if (!isInternal && !isExt) return;
    ev.preventDefault();
    dropAltHeld = Boolean(ev.altKey);
    const targetEl = ev.target && ev.target.closest ? ev.target.closest("[data-drop-dir]") : null;
    if (ev.dataTransfer) {
        if (isInternal) {
            const dest = targetEl ? targetEl.dataset.dropDir : "";
            const issue = _internalDropIssue(dest, internalDragPaths, dropAltHeld);
            ev.dataTransfer.dropEffect = !dest || issue ? "none" : (dropAltHeld ? "copy" : "move");
        } else {
            ev.dataTransfer.dropEffect = "copy";
        }
    }
    if (isExt) el.dropZone.classList.add("dragging");
    _paintDragFeedback(targetEl, isInternal, dropAltHeld);
});

document.addEventListener("dragleave", (ev) => {
    if (state.info.read_only) return;
    if (!_isInternalDrag(ev) && !_isExternalFileDrag(ev)) return;
    ev.preventDefault();
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0 || !ev.relatedTarget) {
        if (!internalDragPaths.length) clearDragState();
        else _clearDropTarget();
    }
});

document.addEventListener("drop", async (ev) => {
    if (state.info.read_only) return;
    const isInternal = _isInternalDrag(ev);
    const isExt = !isInternal && _isExternalFileDrag(ev);
    if (!isInternal && !isExt) return;
    ev.preventDefault();

    const targetEl = ev.target && ev.target.closest ? ev.target.closest("[data-drop-dir]") : null;
    const dest = targetEl ? targetEl.dataset.dropDir : "";
    const copyMode = Boolean(ev.altKey || dropAltHeld);
    let paths = internalDragPaths.slice();
    const dragItemMap = new Map(internalDragItems);
    if (isInternal && !paths.length && ev.dataTransfer) {
        try { paths = JSON.parse(ev.dataTransfer.getData(TFB_DRAG_MIME) || "[]"); } catch (_) { paths = []; }
    }
    const dropTarget = dest || state.currentPath;
    const dropDestId = targetEl
        ? (targetEl.dataset.dropDirId || (dest === state.currentPath ? (state.currentDirId || "") : ((resolveEntry(dest) && resolveEntry(dest).dir_id) || "")))
        : (state.currentDirId || "");
    const dropConflict = state.conflictPolicy || "rename";
    const dropSnapshot = isExt ? snapshotDroppedItems(ev) : null;
    clearDragState();

    if (isInternal) {
        if (!dest || !paths.length) return;
        const issue = _internalDropIssue(dest, paths, copyMode);
        if (issue) {
            toast(issue, "error");
            return;
        }
        const pinnedItems = [];
        for (const p of paths) {
            const pinned = dragItemMap.get(p) || resolvePinnedEntry(p);
            if (!pinned) {
                toast("Selection is no longer valid; refresh and drag again.", "error");
                return;
            }
            pinnedItems.push(pinned);
        }
        try {
            const op = copyMode ? "copy" : "move";
            const body = { sources: paths, destination: dest };
            if (dropDestId) body.expected_dest_id = dropDestId;
            const expected = {};
            const verifiedCoarse = [];
            for (const item of pinnedItems) {
                if (item.kind || item.rev) {
                    const verified = await _verifyCoarseFileContinuity(item);
                    expected[item.path] = { kind: item.kind || "", rev: verified.rev };
                    if (verified.verifiedCoarse) verifiedCoarse.push(verified);
                }
            }
            if (Object.keys(expected).length) body.expected = expected;
            if (verifiedCoarse.length > 0) {
                const verb = copyMode ? "Copy" : "Move";
                const selSummary = formatSelectionSummary(pinnedItems);
                const itemDesc = pinnedItems.length === 1
                    ? `"${pinnedItems[0].name || paths[0].split("/").pop()}"`
                    : `${pinnedItems.length} items${selSummary.kindBreakdown ? " (" + selSummary.kindBreakdown + ")" : ""}: ${selSummary.namedPreview}`;
                const confirmed = await openConfirm({
                    title: `Confirm ${verb}`,
                    message: `${verb} ${itemDesc} to "${dest}"?`,
                    hint: formatCoarseVerificationNotice(verifiedCoarse),
                    confirmText: verb,
                    danger: false,
                });
                if (!confirmed) return;
            }
            const res = await apiPost("/_tfb/api/" + op, body);
            if (Array.isArray(res.results)) {
                applyBatchResults(res.results);
            } else if (paths.some((p) => state.selected.has(p))) {
                for (const p of paths) deselectPath(p);
                syncSelectionDom();
            }
            const past = copyMode ? "Copied" : "Moved";
            toast(`${past} ${res.count} item${res.count === 1 ? "" : "s"} to ${dest}`, "ok");
            await loadDirectory(state.currentPath, { preserveScroll: true });
        } catch (err) {
            const resList = err && err.data && err.data.results;
            const summary = Array.isArray(resList) ? applyBatchResults(resList) : null;
            if (!copyMode && _isForceableConflict(err)) {
                const doneSet = new Set((summary ? summary.completed : []).map((r) => r.source));
                const remPaths = paths.filter((p) => !doneSet.has(p));
                const remItems = pinnedItems.filter((it) => it && !doneSet.has(it.path));
                if (remPaths.length) {
                    const forceOk = await _confirmForceAction("Move", false);
                    if (forceOk) {
                        const fBody = { sources: remPaths, destination: dest, force: true };
                        if (dropDestId) fBody.expected_dest_id = dropDestId;
                        const fExpected = {};
                        for (const item of remItems) {
                            if (item.kind || item.rev) {
                                fExpected[item.path] = { kind: item.kind || "", rev: item.rev || "" };
                            }
                        }
                        if (Object.keys(fExpected).length) fBody.expected = fExpected;
                        try {
                            const fres = await apiPost("/_tfb/api/move", fBody);
                            if (Array.isArray(fres.results)) applyBatchResults(fres.results);
                            else if (remPaths.some((p) => state.selected.has(p))) {
                                for (const p of remPaths) deselectPath(p);
                                syncSelectionDom();
                            }
                            const totalMoved = (summary ? summary.completed.length : 0) + (fres.count || 0);
                            toast(`Moved ${totalMoved} item${totalMoved === 1 ? "" : "s"} to ${dest}`, "ok");
                            await loadDirectory(state.currentPath, { preserveScroll: true });
                            return;
                        } catch (forceErr) {
                            const fList = forceErr && forceErr.data && forceErr.data.results;
                            const fSummary = Array.isArray(fList) ? applyBatchResults(fList) : null;
                            const totalDone = (summary ? summary.completed.length : 0) + (fSummary ? fSummary.completed.length : 0);
                            const totalPartial = (summary ? summary.partial.length : 0) + (fSummary ? fSummary.partial.length : 0);
                            if (totalDone || totalPartial) {
                                toast(`${totalDone} done: ${formatApiError(forceErr, "Operation stopped")}`, "error");
                            } else {
                                toast(formatApiError(forceErr, "Move failed"), "error");
                            }
                            await loadDirectory(state.currentPath, { preserveScroll: true });
                            return;
                        }
                    }
                }
            }
            const errMsg = formatApiError(err, "Operation failed");
            if (summary && (summary.completed.length || summary.partial.length)) {
                toast(`${summary.completed.length} done: ${formatApiError(err, "Operation stopped")}`, "error");
                await loadDirectory(state.currentPath, { preserveScroll: true });
            } else {
                toast(errMsg, "error");
                if (err && err.status === 409) {
                    await loadDirectory(state.currentPath, { preserveScroll: true });
                }
            }
        }
        return;
    }

    const { files, emptyDirs, errors } = await collectDroppedEntries(dropSnapshot);
    uploadQueue(files, emptyDirs, dropTarget, { conflict: dropConflict, enumErrors: errors, targetDirId: dropDestId });
});

document.addEventListener("dragend", clearDragState);
window.addEventListener("blur", clearDragState);
document.addEventListener("keydown", (ev) => {
    if (ev.key === "Alt" && internalDragPaths.length) {
        dropAltHeld = true;
        _paintDragFeedback(activeDropTargetEl, true, true);
    }
});
document.addEventListener("keyup", (ev) => {
    if (ev.key === "Alt" && internalDragPaths.length) {
        dropAltHeld = false;
        _paintDragFeedback(activeDropTargetEl, true, false);
    }
});

// Clipboard paste upload (Ctrl+V)
document.addEventListener("paste", (ev) => {
    if (state.info.read_only) return;
    const activeTag = document.activeElement && document.activeElement.tagName;
    if (activeTag === "INPUT" || activeTag === "TEXTAREA") return;
    const items = Array.from((ev.clipboardData && ev.clipboardData.items) || []);
    const files = [];
    for (const item of items) {
        if (item.kind === "file") {
            const file = item.getAsFile();
            if (file) {
                if (!file.name || file.name === "image.png") {
                    const stamp = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
                    const ext = (file.type && file.type.split("/")[1]) || "bin";
                    files.push(new File([file], `paste-${stamp}.${ext}`, { type: file.type }));
                } else {
                    files.push(file);
                }
            }
        }
    }
    if (files.length) {
        ev.preventDefault();
        uploadQueue(files);
    }
});

