// ---- Google Drive-Style Interactive Move / Copy Folder Picker ----

let pickerReqId = 0;
const pickerState = {
    op: "move",
    paths: [],
    items: [],
    browsePath: "/",
    parentPath: null,
    breadcrumbs: [],
    folders: [],
    allChildNames: new Set(),
    selectedPath: null,
    selectedName: "",
    submitting: false,
    autoSelectName: "",
};

function _pickerParentOf(p) {
    const idx = String(p || "/").lastIndexOf("/");
    return idx <= 0 ? "/" : p.slice(0, idx);
}

function _pickerCommonParent(paths) {
    if (!paths.length) return state.currentPath || "/";
    const splitParents = paths.map((p) => {
        const par = _pickerParentOf(p);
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
        el.pickerStatus.hidden = true;
        el.pickerStatus.textContent = "";
        el.pickerStatus.className = "picker-status";
        return;
    }
    el.pickerStatus.hidden = false;
    el.pickerStatus.textContent = message;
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

function _pickerTargetLabel() {
    if (pickerState.selectedPath) return pickerState.selectedName || _pickerBaseName(pickerState.selectedPath);
    if (pickerState.browsePath === "/") return "/";
    return _pickerBaseName(pickerState.browsePath);
}

function _pickerBlockedBySelfNesting(destPath) {
    return pickerState.items.some((item) => item && item.kind === "dir" && _pickerIsSameOrDescendant(destPath, item.path));
}

function validatePickerDestination() {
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
        const allInDest = pickerState.paths.every((p) => _pickerParentOf(p) === dest);
        if (allInDest) {
            return { ok: false, kind: "info", message: "Already in this folder" };
        }
        if (dest === pickerState.browsePath) {
            for (const p of pickerState.paths) {
                if (_pickerParentOf(p) === dest) continue;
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

function renderPickerList() {
    el.pickerList.innerHTML = "";
    if (!pickerState.folders.length) {
        const empty = document.createElement("div");
        empty.className = "picker-empty";
        empty.textContent = "No subfolders here";
        el.pickerList.appendChild(empty);
        updatePickerFooter();
        return;
    }

    const frag = document.createDocumentFragment();
    for (const entry of pickerState.folders) {
        const row = document.createElement("div");
        row.className = "picker-row";
        row.setAttribute("role", "option");
        row.dataset.path = entry.path;

        const isSelfOrChild = _pickerBlockedBySelfNesting(entry.path);
        const isSelected = pickerState.selectedPath === entry.path && !isSelfOrChild;
        row.setAttribute("aria-selected", isSelected ? "true" : "false");
        row.setAttribute("aria-disabled", isSelfOrChild ? "true" : "false");
        if (isSelfOrChild) row.classList.add("is-disabled");
        if (isSelected) row.classList.add("is-selected");

        const icon = document.createElement("span");
        icon.className = "item-icon " + (entry.kind === "symlink" ? "icon-symlink" : "icon-dir");
        row.appendChild(icon);

        const nameSpan = document.createElement("span");
        nameSpan.className = "picker-row-name";
        nameSpan.textContent = entry.name;
        nameSpan.title = entry.path;
        row.appendChild(nameSpan);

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

        if (!isSelfOrChild) {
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
                if (pickerState.selectedPath === entry.path) {
                    pickerState.selectedPath = null;
                    pickerState.selectedName = "";
                } else {
                    pickerState.selectedPath = entry.path;
                    pickerState.selectedName = entry.name;
                }
                renderPickerList();
            });
            row.addEventListener("dblclick", (ev) => {
                ev.stopPropagation();
                loadPickerDir(entry.path);
            });
        }
        frag.appendChild(row);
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
        pickerState.parentPath = data.parent;
        pickerState.breadcrumbs = data.breadcrumbs || [];
        const entries = data.entries || [];
        pickerState.allChildNames = new Set(entries.map((e) => e.name));
        pickerState.folders = entries.filter(
            (e) => e.is_dir && !e.broken && !e.escaped && (state.showHidden || !e.hidden)
        );
        pickerState.selectedPath = null;
        pickerState.selectedName = "";
        if (autoSelectName) {
            const match = pickerState.folders.find((f) => f.name === autoSelectName);
            if (match && !_pickerBlockedBySelfNesting(match.path)) {
                pickerState.selectedPath = match.path;
                pickerState.selectedName = match.name;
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

async function submitPicker() {
    if (pickerState.submitting) return;
    const check = validatePickerDestination();
    if (!check.ok) {
        setPickerStatus(check.message, check.kind);
        return;
    }
    const op = pickerState.op;
    const dest = _pickerTargetDest();
    pickerState.submitting = true;
    el.pickerSubmitBtn.disabled = true;
    try {
        const res = await apiPost("/_tfb/api/" + op, {
            sources: pickerState.paths,
            destination: dest,
        });
        pickerState.submitting = false;
        el.pickerDialog.close();
        clearSelection();
        const past = op === "move" ? "Moved" : "Copied";
        toast(`${past} ${res.count} item${res.count === 1 ? "" : "s"} to ${dest}`, "ok");
        await loadDirectory(state.currentPath, { preserveScroll: true });
    } catch (err) {
        pickerState.submitting = false;
        setPickerStatus(err.message || "Operation failed", "error");
        updatePickerFooter(true);
    }
}

async function moveOrCopyEntries(paths, op) {
    if (!paths || !paths.length || state.info.read_only) return;
    if (el.pickerDialog.open) return;
    const verb = op === "move" ? "Move" : "Copy";
    pickerState.op = op;
    pickerState.paths = paths.slice();
    pickerState.items = paths.map((p) => resolveEntry(p) || { path: p, name: _pickerBaseName(p), kind: "file" });
    pickerState.selectedPath = null;
    pickerState.selectedName = "";
    pickerState.submitting = false;

    el.pickerTitle.textContent = `${verb} ${paths.length} item${paths.length === 1 ? "" : "s"}`;
    const namesPreview = paths.length === 1 ? _pickerBaseName(paths[0]) : `${paths.length} selected items`;
    el.pickerSubtitle.textContent = namesPreview;
    el.pickerSubtitle.title = namesPreview;
    hidePickerMkdir();
    exitPickerPathEdit();
    el.pickerSubmitBtn.disabled = true;
    el.pickerSubmitBtn.textContent = `${verb} here`;
    el.pickerDest.textContent = "Loading...";
    setPickerStatus("");
    openDialog(el.pickerDialog);

    const startDir = _pickerCommonParent(paths);
    await loadPickerDir(startDir);
}

// Picker control wiring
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
    const name = el.pickerMkdirInput.value.trim();
    if (!name) return;
    try {
        await apiPost("/_tfb/api/mkdir", { path: pickerState.browsePath, name });
        hidePickerMkdir();
        await loadPickerDir(pickerState.browsePath, { autoSelectName: name });
        toast("Created folder " + name, "ok");
    } catch (err) {
        setPickerStatus(err.message || "Cannot create folder", "error");
        el.pickerMkdirInput.focus();
    }
});
el.pickerListWrap.addEventListener("click", (ev) => {
    if (ev.target === el.pickerListWrap || ev.target === el.pickerList) {
        if (pickerState.selectedPath) {
            pickerState.selectedPath = null;
            pickerState.selectedName = "";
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
    const enabled = pickerState.folders.filter((f) => !_pickerBlockedBySelfNesting(f.path));
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
        if (!enabled.length) return;
        ev.preventDefault();
        const curIdx = enabled.findIndex((f) => f.path === pickerState.selectedPath);
        const nextIdx = ev.key === "ArrowDown"
            ? (curIdx < 0 ? 0 : (curIdx + 1) % enabled.length)
            : (curIdx <= 0 ? enabled.length - 1 : curIdx - 1);
        pickerState.selectedPath = enabled[nextIdx].path;
        pickerState.selectedName = enabled[nextIdx].name;
        renderPickerList();
        const selRow = el.pickerList.querySelector(".picker-row.is-selected");
        if (selRow && selRow.scrollIntoView) selRow.scrollIntoView({ block: "nearest" });
    } else if (ev.key === "ArrowRight" && pickerState.selectedPath) {
        ev.preventDefault();
        loadPickerDir(pickerState.selectedPath);
    }
});
