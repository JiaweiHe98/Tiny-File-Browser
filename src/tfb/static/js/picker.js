// ---- Google Drive-Style Interactive Move/Copy Picker & Diff File Picker ----

let pickerReqId = 0;
const pickerState = {
    mode: "folder",
    op: "move",
    paths: [],
    items: [],
    excludePath: "",
    onResolve: null,
    resolved: false,
    browsePath: "/",
    browseDirId: "",
    parentPath: null,
    breadcrumbs: [],
    folders: [],
    files: [],
    allChildNames: new Set(),
    selectedPath: null,
    selectedDirId: "",
    selectedName: "",
    selectedKind: "",
    submitting: false,
    autoSelectName: "",
};

function _pickerCommonParent(paths) {
    if (!paths.length) return state.currentPath || "/";
    const splitParents = paths.map((p) => {
        const par = parentDirOf(p);
        return par === "/" ? [] : par.split("/").filter(Boolean);
    });
    const first = splitParents[0];
    let commonLen = first.length;
    for (let i = 1; i < splitParents.length; i += 1) {
        const cur = splitParents[i];
        let j = 0;
        while (j < commonLen && j < cur.length && first[j] === cur[j]) j += 1;
        commonLen = j;
    }
    return commonLen === 0 ? "/" : "/" + first.slice(0, commonLen).join("/");
}

function _pickerIsSameOrDescendant(dest, src) {
    if (dest === src) return true;
    return src === "/" ? true : dest.startsWith(src + "/");
}

function _pickerBaseName(p) {
    const idx = String(p || "").lastIndexOf("/");
    return idx >= 0 ? p.slice(idx + 1) : p;
}

function setPickerStatus(message, kind = "info") {
    if (!el.pickerStatus) return;
    if (!message) {
        el.pickerStatus.innerHTML = "&nbsp;";
        el.pickerStatus.title = "";
        el.pickerStatus.className = "picker-status is-empty";
        return;
    }
    el.pickerStatus.textContent = message;
    el.pickerStatus.title = message;
    el.pickerStatus.className = "picker-status " + kind;
}

function hidePickerMkdir() {
    const wasFocused = document.activeElement === el.pickerMkdirInput;
    if (el.pickerMkdirForm) el.pickerMkdirForm.hidden = true;
    if (el.pickerMkdirInput) el.pickerMkdirInput.value = "";
    if (el.pickerDialog.open && (wasFocused || !el.pickerDialog.contains(document.activeElement)) && el.pickerListWrap) {
        el.pickerListWrap.focus({ preventScroll: true });
    }
}

function enterPickerPathEdit() {
    if (!el.pickerPathForm || !el.pickerPathInput) return;
    el.pickerBreadcrumbs.hidden = true;
    el.pickerPathForm.hidden = false;
    el.pickerAddressBar.classList.add("is-editing");
    el.pickerPathInput.value = pickerState.browsePath || "/";
    el.pickerPathInput.focus();
    el.pickerPathInput.select();
}

function exitPickerPathEdit() {
    if (!el.pickerPathForm) return;
    const wasFocused = document.activeElement === el.pickerPathInput;
    el.pickerPathForm.hidden = true;
    el.pickerBreadcrumbs.hidden = false;
    el.pickerAddressBar.classList.remove("is-editing");
    if (el.pickerDialog.open && (wasFocused || !el.pickerDialog.contains(document.activeElement)) && el.pickerListWrap) {
        el.pickerListWrap.focus({ preventScroll: true });
    }
}

function _pickerTargetDest() {
    return pickerState.selectedPath || pickerState.browsePath || "/";
}

function _pickerTargetDestId() {
    return pickerState.selectedPath ? (pickerState.selectedDirId || "") : (pickerState.browseDirId || "");
}

function _pickerTargetLabel() {
    if (pickerState.selectedPath) return pickerState.selectedName || _pickerBaseName(pickerState.selectedPath);
    if (pickerState.browsePath === "/") return "/";
    return _pickerBaseName(pickerState.browsePath);
}

function _pickerBlockedBySelfNesting(destPath) {
    if (pickerState.mode === "file") return false;
    return pickerState.items.some((item) => item && item.kind === "dir" && _pickerIsSameOrDescendant(destPath, item.path));
}

function validatePickerDestination() {
    if (pickerState.mode === "file") {
        if (!pickerState.selectedPath || pickerState.selectedKind !== "file") {
            return { ok: false, kind: "", message: "" };
        }
        if (pickerState.selectedPath === pickerState.excludePath) {
            return { ok: false, kind: "info", message: "Choose a different file to compare" };
        }
        return { ok: true, kind: "", message: "" };
    }
    const dest = _pickerTargetDest();
    const isMove = pickerState.op === "move";
    const verb = isMove ? "Move" : "Copy";

    if (_pickerBlockedBySelfNesting(dest)) {
        return { ok: false, kind: "warn", message: `Cannot ${verb.toLowerCase()} a folder into itself` };
    }
    if (isMove) {
        const names = pickerState.paths.map(_pickerBaseName);
        const seen = new Set();
        for (const n of names) {
            if (seen.has(n)) {
                return { ok: false, kind: "warn", message: "Duplicate item names in selection" };
            }
            seen.add(n);
        }
        const allInDest = pickerState.paths.every((p) => parentDirOf(p) === dest);
        if (allInDest) {
            return { ok: false, kind: "info", message: "Already in this folder" };
        }
        if (dest === pickerState.browsePath) {
            for (const p of pickerState.paths) {
                if (parentDirOf(p) === dest) continue;
                const name = _pickerBaseName(p);
                if (pickerState.allChildNames.has(name)) {
                    return { ok: false, kind: "warn", message: `"${name}" already exists in this folder` };
                }
            }
        }
    }
    return { ok: true, kind: "", message: "" };
}

function renderPickerBreadcrumbs() {
    if (!el.pickerBreadcrumbs) return;
    el.pickerBreadcrumbs.innerHTML = "";
    const crumbs = pickerState.breadcrumbs;
    if (!crumbs.length) return;
    crumbs.forEach((crumb, idx) => {
        if (idx > 0) el.pickerBreadcrumbs.appendChild(createCrumbSep());
        const isCurrent = idx === crumbs.length - 1;
        el.pickerBreadcrumbs.appendChild(
            buildCrumbNode(crumb, {
                isRoot: idx === 0,
                isCurrent,
                onNavigate: (target) => loadPickerDir(target),
            })
        );
    });
}

function updatePickerFooter(preserveStatus = false) {
    if (pickerState.mode === "file") {
        const selected = pickerState.selectedPath && pickerState.selectedKind === "file";
        el.pickerSubmitBtn.textContent = selected ? `Compare with "${pickerState.selectedName}"` : "Select a file";
        el.pickerSubmitBtn.title = selected ? `Compare with ${pickerState.selectedPath}` : "Choose a file to compare";
        el.pickerDest.textContent = selected ? ("Target: " + pickerState.selectedPath) : ("Browsing: " + pickerState.browsePath);
        el.pickerDest.title = selected ? pickerState.selectedPath : pickerState.browsePath;
        const check = validatePickerDestination();
        el.pickerSubmitBtn.disabled = pickerState.submitting || !check.ok;
        if (!preserveStatus) setPickerStatus(check.ok ? "" : check.message, check.kind);
        return;
    }

    const verb = pickerState.op === "move" ? "Move" : "Copy";
    const dest = _pickerTargetDest();
    const label = _pickerTargetLabel();
    const ctaText = pickerState.selectedPath ? `${verb} to "${label}"` : `${verb} here`;
    el.pickerSubmitBtn.textContent = ctaText;
    el.pickerSubmitBtn.title = `${verb} to ${dest}`;
    el.pickerDest.textContent = "Destination: " + dest;
    el.pickerDest.title = dest;

    const check = validatePickerDestination();
    el.pickerSubmitBtn.disabled = pickerState.submitting || !check.ok;
    if (!preserveStatus) {
        if (!check.ok) setPickerStatus(check.message, check.kind);
        else setPickerStatus("");
    }
}

function _buildPickerRow(entry, { isFile = false } = {}) {
    const row = document.createElement("div");
    row.className = "picker-row";
    row.setAttribute("role", "option");
    row.dataset.path = entry.path;

    const isSelfOrChild = !isFile && _pickerBlockedBySelfNesting(entry.path);
    const isCurrentBase = isFile && pickerState.mode === "file" && entry.path === pickerState.excludePath;
    const isDisabled = isSelfOrChild || isCurrentBase;
    const isSelected = pickerState.selectedPath === entry.path && !isDisabled;

    row.setAttribute("aria-selected", isSelected ? "true" : "false");
    row.setAttribute("aria-disabled", isDisabled ? "true" : "false");
    if (isDisabled) row.classList.add("is-disabled");
    if (isSelected) row.classList.add("is-selected");

    const icon = document.createElement("span");
    icon.className = "item-icon " + (isFile ? (entry.kind === "symlink" ? "icon-symlink" : "icon-file") : (entry.kind === "symlink" ? "icon-symlink" : "icon-dir"));
    row.appendChild(icon);

    const nameSpan = document.createElement("span");
    nameSpan.className = "picker-row-name";
    nameSpan.textContent = entry.name;
    nameSpan.title = entry.path;
    row.appendChild(nameSpan);

    if (isFile && entry.size_human) {
        const meta = document.createElement("span");
        meta.className = "muted-meta";
        meta.textContent = entry.size_human;
        row.appendChild(meta);
    }
    if (entry.kind === "symlink") {
        const pill = document.createElement("span");
        pill.className = "tag-pill";
        pill.textContent = "link";
        row.appendChild(pill);
    }
    if (isSelfOrChild) {
        const selPill = document.createElement("span");
        selPill.className = "tag-pill warn";
        selPill.textContent = "Selected";
        row.appendChild(selPill);
    }
    if (isCurrentBase) {
        const curPill = document.createElement("span");
        curPill.className = "tag-pill";
        curPill.textContent = "Current";
        row.appendChild(curPill);
    }

    if (!isFile && !isDisabled) {
        const enterBtn = document.createElement("button");
        enterBtn.type = "button";
        enterBtn.className = "picker-enter-btn";
        enterBtn.textContent = "\u203a";
        enterBtn.title = "Open " + entry.name;
        enterBtn.setAttribute("aria-label", "Open folder " + entry.name);
        enterBtn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            loadPickerDir(entry.path);
        });
        row.appendChild(enterBtn);

        row.addEventListener("click", (ev) => {
            ev.stopPropagation();
            if (pickerState.mode === "file") {
                // Single click navigates in file-pick mode if no selection needed; keep dblclick/chevron too.
                loadPickerDir(entry.path);
                return;
            }
            if (pickerState.selectedPath === entry.path) {
                pickerState.selectedPath = null;
                pickerState.selectedDirId = "";
                pickerState.selectedName = "";
                pickerState.selectedKind = "";
            } else {
                pickerState.selectedPath = entry.path;
                pickerState.selectedDirId = entry.dir_id || "";
                pickerState.selectedName = entry.name;
                pickerState.selectedKind = "dir";
            }
            renderPickerList();
        });
        row.addEventListener("dblclick", (ev) => {
            ev.stopPropagation();
            loadPickerDir(entry.path);
        });
    } else if (isFile && !isDisabled) {
        row.addEventListener("click", (ev) => {
            ev.stopPropagation();
            pickerState.selectedPath = entry.path;
            pickerState.selectedDirId = "";
            pickerState.selectedName = entry.name;
            pickerState.selectedKind = "file";
            renderPickerList();
        });
        row.addEventListener("dblclick", (ev) => {
            ev.stopPropagation();
            pickerState.selectedPath = entry.path;
            pickerState.selectedDirId = "";
            pickerState.selectedName = entry.name;
            pickerState.selectedKind = "file";
            submitPicker();
        });
    }
    return row;
}

function renderPickerList() {
    el.pickerList.innerHTML = "";
    const showFiles = pickerState.mode === "file" ? pickerState.files : [];
    if (!pickerState.folders.length && !showFiles.length) {
        const empty = document.createElement("div");
        empty.className = "picker-empty";
        empty.textContent = pickerState.mode === "file" ? "No files or subfolders here" : "No subfolders here";
        el.pickerList.appendChild(empty);
        updatePickerFooter();
        return;
    }

    const frag = document.createDocumentFragment();
    for (const entry of pickerState.folders) {
        frag.appendChild(_buildPickerRow(entry, { isFile: false }));
    }
    for (const entry of showFiles) {
        frag.appendChild(_buildPickerRow(entry, { isFile: true }));
    }
    el.pickerList.appendChild(frag);
    updatePickerFooter();
}

async function loadPickerDir(path, { autoSelectName = "" } = {}) {
    const reqId = (pickerReqId += 1);
    pickerState.autoSelectName = autoSelectName;
    try {
        const data = await apiGet("/_tfb/api/list?path=" + encodeURIComponent(path));
        if (reqId !== pickerReqId) return false;
        pickerState.browsePath = data.path;
        pickerState.browseDirId = data.dir_id || "";
        pickerState.parentPath = data.parent;
        pickerState.breadcrumbs = data.breadcrumbs || [];
        const entries = data.entries || [];
        pickerState.allChildNames = new Set(entries.map((e) => e.name));
        pickerState.folders = entries.filter(
            (e) => e.is_dir && !e.broken && !e.escaped && (state.showHidden || !e.hidden)
        );
        pickerState.files = entries.filter(
            (e) => !e.is_dir && !e.broken && !e.escaped && (state.showHidden || !e.hidden)
        );
        pickerState.selectedPath = null;
        pickerState.selectedDirId = "";
        pickerState.selectedName = "";
        pickerState.selectedKind = "";
        if (autoSelectName) {
            const match = pickerState.folders.find((f) => f.name === autoSelectName);
            if (match && !_pickerBlockedBySelfNesting(match.path)) {
                pickerState.selectedPath = match.path;
                pickerState.selectedDirId = match.dir_id || "";
                pickerState.selectedName = match.name;
                pickerState.selectedKind = "dir";
            }
        }
        el.pickerUpBtn.disabled = pickerState.parentPath === null;
        renderPickerBreadcrumbs();
        renderPickerList();
        const selRow = el.pickerList.querySelector(".picker-row.is-selected");
        if (selRow && selRow.scrollIntoView) selRow.scrollIntoView({ block: "nearest" });
        if (el.pickerDialog.open && !el.pickerDialog.contains(document.activeElement) && el.pickerListWrap) {
            el.pickerListWrap.focus({ preventScroll: true });
        }
        return true;
    } catch (err) {
        if (reqId !== pickerReqId) return false;
        setPickerStatus(err.message || "Cannot open folder", "error");
        return false;
    }
}

function _finishPickerFileResolve(value) {
    if (pickerState.onResolve && !pickerState.resolved) {
        pickerState.resolved = true;
        const cb = pickerState.onResolve;
        pickerState.onResolve = null;
        cb(value);
    }
}

async function submitPicker() {
    if (pickerState.submitting) return;
    const check = validatePickerDestination();
    if (!check.ok) {
        if (check.message) setPickerStatus(check.message, check.kind);
        return;
    }
    if (pickerState.mode === "file") {
        const chosen = pickerState.selectedPath;
        _finishPickerFileResolve(chosen);
        el.pickerDialog.close();
        return;
    }
    const op = pickerState.op;
    const dest = _pickerTargetDest();
    const destId = _pickerTargetDestId();
    pickerState.submitting = true;
    el.pickerSubmitBtn.disabled = true;
    try {
        const body = { sources: pickerState.paths, destination: dest };
        if (destId) body.expected_dest_id = destId;
        const expected = {};
        for (const item of pickerState.items) {
            if (item && item.path && (item.kind || item.rev)) {
                expected[item.path] = { kind: item.kind || "", rev: item.rev || "" };
            }
        }
        if (Object.keys(expected).length) body.expected = expected;
        const res = await apiPost("/_tfb/api/" + op, body);
        pickerState.submitting = false;
        el.pickerDialog.close();
        if (Array.isArray(res.results)) applyBatchResults(res.results);
        else clearSelection();
        const past = op === "move" ? "Moved" : "Copied";
        let note = `${past} ${res.count} item${res.count === 1 ? "" : "s"} to ${dest}`;
        if (Array.isArray(res.results) && res.results.length === 1 && res.results[0].destination) {
            const actualName = _pickerBaseName(res.results[0].destination);
            const origName = _pickerBaseName(res.results[0].source);
            if (actualName && origName && actualName !== origName) {
                note = `${note} as "${actualName}"`;
            }
        }
        toast(note, "ok");
        await loadDirectory(state.currentPath, { preserveScroll: true });
    } catch (err) {
        pickerState.submitting = false;
        const resList = err && err.data && err.data.results;
        const summary = Array.isArray(resList) ? applyBatchResults(resList) : null;
        if (op === "move" && _isForceableConflict(err)) {
            const doneSet = new Set((summary ? summary.completed : []).map((r) => r.source));
            const remPaths = pickerState.paths.filter((p) => !doneSet.has(p));
            const remItems = pickerState.items.filter((it) => it && !doneSet.has(it.path));
            if (remPaths.length) {
                const forceOk = await _confirmForceAction("Move", false);
                if (forceOk) {
                    const fBody = { sources: remPaths, destination: dest, force: true };
                    if (destId) fBody.expected_dest_id = destId;
                    const fExpected = {};
                    for (const item of remItems) {
                        if (item && item.path && (item.kind || item.rev)) {
                            fExpected[item.path] = { kind: item.kind || "", rev: item.rev || "" };
                        }
                    }
                    if (Object.keys(fExpected).length) fBody.expected = fExpected;
                    try {
                        const fres = await apiPost("/_tfb/api/move", fBody);
                        el.pickerDialog.close();
                        if (Array.isArray(fres.results)) applyBatchResults(fres.results);
                        else clearSelection();
                        const totalMoved = (summary ? summary.completed.length : 0) + (fres.count || 0);
                        toast(`Moved ${totalMoved} item${totalMoved === 1 ? "" : "s"} to ${dest}`, "ok");
                        await loadDirectory(state.currentPath, { preserveScroll: true });
                        return;
                    } catch (forceErr) {
                        const fList = forceErr && forceErr.data && forceErr.data.results;
                        const fSummary = Array.isArray(fList) ? applyBatchResults(fList) : null;
                        const allDone = new Set([
                            ...(summary ? summary.completed : []).map((r) => r.source),
                            ...(fSummary ? fSummary.completed : []).map((r) => r.source),
                        ]);
                        const totalDone = allDone.size;
                        const totalPartial = (summary ? summary.partial.length : 0) + (fSummary ? fSummary.partial.length : 0);
                        if (totalDone || totalPartial) {
                            pickerState.paths = pickerState.paths.filter((p) => !allDone.has(p));
                            pickerState.items = pickerState.items.filter((it) => it && !allDone.has(it.path));
                            const statusMsg = `${totalDone} done${totalPartial ? ", " + totalPartial + " partial (source kept)" : ""}: ${formatApiError(forceErr, "Operation stopped")}`;
                            setPickerStatus(statusMsg, "error");
                        } else {
                            setPickerStatus(formatApiError(forceErr, "Move failed"), "error");
                        }
                        updatePickerFooter(true);
                        await loadDirectory(state.currentPath, { preserveScroll: true });
                        return;
                    }
                }
            }
        }
        const errMsg = formatApiError(err, "Operation failed");
        if (summary && (summary.completed.length || summary.partial.length)) {
            const doneSet = new Set(summary.completed.map((r) => r.source));
            pickerState.paths = pickerState.paths.filter((p) => !doneSet.has(p));
            pickerState.items = pickerState.items.filter((it) => it && !doneSet.has(it.path));
            const statusMsg = `${summary.completed.length} done${summary.partial.length ? ", " + summary.partial.length + " partial (source kept)" : ""}: ${formatApiError(err, "Operation stopped")}`;
            setPickerStatus(statusMsg, "error");
            updatePickerFooter(true);
            await loadDirectory(state.currentPath, { preserveScroll: true });
        } else {
            setPickerStatus(errMsg, "error");
            updatePickerFooter(true);
            if (err && err.status === 409) {
                await loadDirectory(state.currentPath, { preserveScroll: true });
            }
        }
    }
}

async function moveOrCopyEntries(paths, op, pinnedOverride = null) {
    if (!paths || !paths.length || state.info.read_only) return;
    if (el.pickerDialog.open) return;
    const overrideMap = new Map();
    if (Array.isArray(pinnedOverride)) {
        for (const it of pinnedOverride) {
            const frozen = freezePinnedEntry(it);
            if (frozen) overrideMap.set(frozen.path, frozen);
        }
    }
    const rawItems = [];
    for (const p of paths) {
        const pinned = overrideMap.get(p) || resolvePinnedEntry(p);
        if (!pinned) {
            toast("Selection is no longer valid; refresh and reselect.", "error");
            return;
        }
        rawItems.push(pinned);
    }
    const pinnedItems = [];
    const verifiedCoarse = [];
    try {
        for (const it of rawItems) {
            const verified = await _verifyCoarseFileContinuity(it);
            if (verified.verifiedCoarse) verifiedCoarse.push(verified);
            pinnedItems.push(verified.rev && verified.rev !== it.rev ? Object.freeze({ ...it, rev: verified.rev }) : it);
        }
    } catch (err) {
        toast(formatApiError(err, "Failed to verify selection"), "error");
        if (err && err.status === 409) {
            await loadDirectory(state.currentPath, { preserveScroll: true });
        }
        return;
    }
    const verb = op === "move" ? "Move" : "Copy";
    pickerState.mode = "folder";
    pickerState.op = op;
    pickerState.paths = paths.slice();
    pickerState.items = pinnedItems;
    pickerState.excludePath = "";
    pickerState.onResolve = null;
    pickerState.resolved = false;
    pickerState.selectedPath = null;
    pickerState.selectedDirId = "";
    pickerState.selectedName = "";
    pickerState.selectedKind = "";
    pickerState.submitting = false;

    el.pickerTitle.textContent = `${verb} ${paths.length} item${paths.length === 1 ? "" : "s"}`;
    const visibleSet = new Set(getVisibleEntries().map((e) => e.path));
    const hiddenCount = paths.filter((p) => !visibleSet.has(p)).length;
    let namesPreview;
    if (pinnedItems.length === 1) {
        namesPreview = pinnedItems[0].name || _pickerBaseName(paths[0]);
    } else {
        const selSummary = formatSelectionSummary(pinnedItems);
        const kindPart = selSummary.kindBreakdown ? ` (${selSummary.kindBreakdown})` : "";
        namesPreview = `${pinnedItems.length} selected items${kindPart}: ${selSummary.namedPreview}`;
    }
    if (hiddenCount > 0) namesPreview += ` (${hiddenCount} hidden by filter)`;
    el.pickerSubtitle.textContent = namesPreview;
    el.pickerSubtitle.title = namesPreview;
    const coarseNote = formatCoarseVerificationNotice(verifiedCoarse);
    if (el.pickerNotice) {
        el.pickerNotice.textContent = coarseNote;
        el.pickerNotice.hidden = !coarseNote;
    }
    el.pickerMkdirBtn.hidden = false;
    hidePickerMkdir();
    exitPickerPathEdit();
    el.pickerSubmitBtn.disabled = true;
    el.pickerSubmitBtn.textContent = `${verb} here`;
    el.pickerDest.textContent = "Loading...";
    el.pickerList.innerHTML = "";
    setPickerStatus("");
    openDialog(el.pickerDialog);

    const startDir = _pickerCommonParent(paths);
    await loadPickerDir(startDir);
}

function pickFileForDiff(baseEntry) {
    if (!baseEntry || el.pickerDialog.open) return Promise.resolve(null);
    return new Promise((resolve) => {
        pickerState.mode = "file";
        pickerState.op = "diff";
        pickerState.paths = [];
        pickerState.items = [];
        pickerState.excludePath = baseEntry.path;
        pickerState.onResolve = resolve;
        pickerState.resolved = false;
        pickerState.selectedPath = null;
        pickerState.selectedName = "";
        pickerState.selectedKind = "";
        pickerState.submitting = false;

        el.pickerTitle.textContent = "Compare with...";
        el.pickerSubtitle.textContent = baseEntry.name;
        el.pickerSubtitle.title = baseEntry.path;
        if (el.pickerNotice) {
            el.pickerNotice.textContent = "";
            el.pickerNotice.hidden = true;
        }
        el.pickerMkdirBtn.hidden = true;
        hidePickerMkdir();
        exitPickerPathEdit();
        el.pickerSubmitBtn.disabled = true;
        el.pickerSubmitBtn.textContent = "Select a file";
        el.pickerDest.textContent = "Loading...";
        el.pickerList.innerHTML = "";
        setPickerStatus("");
        openDialog(el.pickerDialog);

        loadPickerDir(parentDirOf(baseEntry.path));
    });
}

// Picker control wiring
el.pickerDialog.addEventListener("close", () => _finishPickerFileResolve(null));
el.pickerCancelX.addEventListener("click", () => el.pickerDialog.close());
el.pickerCancelBtn.addEventListener("click", () => el.pickerDialog.close());
el.pickerSubmitBtn.addEventListener("click", submitPicker);
el.pickerUpBtn.addEventListener("click", () => {
    if (pickerState.parentPath !== null) loadPickerDir(pickerState.parentPath);
});
el.pickerPathEditBtn.addEventListener("click", () => {
    if (!el.pickerPathForm.hidden) exitPickerPathEdit();
    else enterPickerPathEdit();
});
el.pickerPathRegion.addEventListener("click", (ev) => {
    if (ev.target === el.pickerPathRegion || ev.target === el.pickerBreadcrumbs) {
        enterPickerPathEdit();
    }
});
el.pickerPathForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const target = normalizeInputPath(el.pickerPathInput.value);
    const ok = await loadPickerDir(target);
    if (ok) exitPickerPathEdit();
    else el.pickerPathInput.focus();
});
el.pickerPathInput.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") {
        ev.preventDefault();
        ev.stopPropagation();
        exitPickerPathEdit();
    }
});
el.pickerMkdirBtn.addEventListener("click", () => {
    if (!el.pickerMkdirForm.hidden) {
        hidePickerMkdir();
        return;
    }
    el.pickerMkdirForm.hidden = false;
    el.pickerMkdirInput.value = "";
    el.pickerMkdirInput.focus();
});
el.pickerMkdirCancel.addEventListener("click", () => hidePickerMkdir());
el.pickerMkdirForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const name = el.pickerMkdirInput.value;
    if (!name) return;
    try {
        await apiPost("/_tfb/api/mkdir", { path: pickerState.browsePath, name });
        hidePickerMkdir();
        await loadPickerDir(pickerState.browsePath, { autoSelectName: name });
        toast("Created folder " + name, "ok");
    } catch (err) {
        setPickerStatus(formatApiError(err, "Cannot create folder"), "error");
        el.pickerMkdirInput.focus();
    }
});
el.pickerListWrap.addEventListener("click", (ev) => {
    if (ev.target === el.pickerListWrap || ev.target === el.pickerList) {
        if (pickerState.selectedPath) {
            pickerState.selectedPath = null;
            pickerState.selectedDirId = "";
            pickerState.selectedName = "";
            pickerState.selectedKind = "";
            renderPickerList();
        }
    }
});

// Layered Escape inside #picker-dialog
el.pickerDialog.addEventListener("cancel", (ev) => {
    if (getTopOpenDialog() !== el.pickerDialog) return;
    if (!el.pickerMkdirForm.hidden) {
        ev.preventDefault();
        hidePickerMkdir();
    } else if (!el.pickerPathForm.hidden) {
        ev.preventDefault();
        exitPickerPathEdit();
    }
});

// Dialog-scoped keyboard navigation inside #picker-dialog
el.pickerDialog.addEventListener("keydown", (ev) => {
    if (getTopOpenDialog() !== el.pickerDialog) return;
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "l") {
        ev.preventDefault();
        ev.stopPropagation();
        enterPickerPathEdit();
        return;
    }
    const tag = document.activeElement && document.activeElement.tagName;
    const inInput = tag === "INPUT" || tag === "TEXTAREA";
    if (inInput) return;

    if (ev.key === "Backspace" && pickerState.parentPath !== null) {
        ev.preventDefault();
        loadPickerDir(pickerState.parentPath);
        return;
    }
    const enabled = pickerState.mode === "file"
        ? pickerState.files.filter((f) => f.path !== pickerState.excludePath)
        : pickerState.folders.filter((f) => !_pickerBlockedBySelfNesting(f.path));
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
        if (!enabled.length) return;
        ev.preventDefault();
        const curIdx = enabled.findIndex((f) => f.path === pickerState.selectedPath);
        const nextIdx = ev.key === "ArrowDown"
            ? (curIdx < 0 ? 0 : (curIdx + 1) % enabled.length)
            : (curIdx <= 0 ? enabled.length - 1 : curIdx - 1);
        pickerState.selectedPath = enabled[nextIdx].path;
        pickerState.selectedDirId = pickerState.mode === "file" ? "" : (enabled[nextIdx].dir_id || "");
        pickerState.selectedName = enabled[nextIdx].name;
        pickerState.selectedKind = pickerState.mode === "file" ? "file" : "dir";
        renderPickerList();
        const selRow = el.pickerList.querySelector(".picker-row.is-selected");
        if (selRow && selRow.scrollIntoView) selRow.scrollIntoView({ block: "nearest" });
    } else if (ev.key === "ArrowRight" && pickerState.mode === "folder" && pickerState.selectedPath) {
        ev.preventDefault();
        loadPickerDir(pickerState.selectedPath);
    }
});
