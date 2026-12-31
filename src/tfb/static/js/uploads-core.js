// ---- File Mutations, Single Download & Smart Bulk Archive Download ----

function copyCurlCommand(entry) {
    const url = (window.location.origin + "/_tfb/download" + entry.href).replace(/'/g, "'\\''");
    const safeName = String(entry.name || "download").replace(/'/g, "'\\''");
    const cmd = `(f='./${safeName}'; [ ! -e "$f" ] && [ ! -L "$f" ] || { echo "Refusing to overwrite existing file: $f" >&2; exit 1; }; t="$(mktemp './.tfb-curl-XXXXXX')" || exit 1; curl -fL -o "$t" '${url}' || { rc=$?; rm -f "$t"; exit "$rc"; }; [ ! -e "$f" ] && [ ! -L "$f" ] || { rm -f "$t"; echo "Refusing to overwrite existing file: $f" >&2; exit 1; }; (ln "$t" "$f" 2>/dev/null && rm -f "$t") || { [ ! -e "$f" ] && [ ! -L "$f" ] && mv -n "$t" "$f" 2>/dev/null && [ ! -e "$t" ]; } || { rc=$?; rm -f "$t"; echo "Refusing to overwrite existing file: $f" >&2; exit "\${rc:-1}"; })`;
    copyText(cmd, "Copied curl command");
}

function _revMetadataPrefix(rev) {
    const parts = String(rev || "").split(":");
    if (parts.length < 7 || parts[0] !== "v1") return "";
    return parts.slice(0, 7).join(":");
}

function _isContentRev(rev) {
    const parts = String(rev || "").split(":");
    return parts.length === 8 && parts[0] === "v1" && /^[0-9a-f]{64}$/i.test(parts[7]);
}

async function _verifyCoarseFileContinuity(pinnedItem) {
    if (!pinnedItem || !pinnedItem.path) {
        return { rev: "", digest: "", verifiedCoarse: false, name: "" };
    }
    const name = pinnedItem.name || (String(pinnedItem.path).split("/").pop() || pinnedItem.path);
    return { rev: pinnedItem.rev || "", digest: "", verifiedCoarse: false, name };
}

function _isForceableConflict(err) {
    if (!err || err.status !== 409 || !err.data || err.data.code !== "conflict") return false;
    const msg = String(err.data.error || err.message || "").toLowerCase();
    return msg.includes("changed on disk") || msg.includes("changed during validation");
}

async function _confirmForceAction(verb, danger = false) {
    return openConfirm({
        title: "File Changed on Disk",
        message: `Target changed on disk (for example, an actively written log). Force ${verb.toLowerCase()} anyway?`,
        hint: "Tiny File Browser still verifies the same file inode is targeted and will reject replaced files.",
        confirmText: `Force ${verb}`,
        danger,
    });
}

async function _confirmIgnoreSecondaryData(verb, err) {
    const attrs = Array.isArray(err && err.data && err.data.failed_attrs) ? err.data.failed_attrs : [];
    const attrNote = attrs.length
        ? `Unsupported attributes: ${attrs.slice(0, 4).join(", ")}${attrs.length > 4 ? ` (+${attrs.length - 4} more)` : ""}.`
        : "The destination filesystem does not support preserving extended attributes or resource forks.";
    return openConfirm({
        title: "Extended Attributes Unsupported",
        message: `${verb} could not preserve extended attributes on the destination storage. Continue without them?`,
        hint: `${attrNote} File contents will still be copied and verified.`,
        confirmText: "Continue without attributes",
        danger: false,
    });
}

async function _confirmBreakCrossVolumeHardLinks(err) {
    const groups = Array.isArray(err && err.data && err.data.hard_link_groups) ? err.data.hard_link_groups : [];
    const countNote = groups.length
        ? `Detected ${groups.length} hard-linked file group${groups.length === 1 ? "" : "s"}.`
        : "The folder contains hard-linked files.";
    return openConfirm({
        title: "Hard Links Unsupported on Destination",
        message: "Destination storage does not support hard links. Move these files as independent copies instead?",
        hint: `${countNote} Each linked path will become a separate copy on the destination volume.`,
        confirmText: "Move as independent copies",
        danger: false,
    });
}

function formatCoarseVerificationNotice(verifiedList) {
    if (!Array.isArray(verifiedList) || !verifiedList.length) return "";
    if (verifiedList.length === 1) {
        const v = verifiedList[0];
        return `Coarse-timestamp continuity verified via SHA-256 for "${v.name}": ${v.digest}`;
    }
    const preview = verifiedList.slice(0, 2).map((v) => `"${v.name}" (${v.digest.slice(0, 12)}...)`).join(", ");
    const rest = verifiedList.length - 2;
    const suffix = rest > 0 ? ` +${rest} more` : "";
    return `Coarse-timestamp continuity verified via SHA-256 for ${verifiedList.length} large files: ${preview}${suffix}.`;
}

async function createFolder() {
    if (state.info.read_only) return;
    const name = await openPrompt({
        title: "New Folder",
        label: "Folder name:",
        confirmText: "Create",
    });
    if (!name) return;
    try {
        await apiPost("/_tfb/api/mkdir", { path: state.currentPath, name });
        toast("Created folder " + name, "ok");
        await loadDirectory(state.currentPath, { preserveScroll: true });
    } catch (err) {
        toast(formatApiError(err, "Failed to create folder"), "error");
    }
}

async function renameEntry(entry) {
    const pinned = freezePinnedEntry(entry);
    if (!pinned) return;
    let verified;
    try {
        verified = await _verifyCoarseFileContinuity(pinned);
    } catch (err) {
        toast(formatApiError(err, "Failed to verify file before rename"), "error");
        if (err && err.status === 409) {
            await loadDirectory(state.currentPath, { preserveScroll: true });
        }
        return;
    }
    const newName = await openPrompt({
        title: "Rename",
        label: "New name:",
        value: pinned.name,
        hint: verified.verifiedCoarse ? formatCoarseVerificationNotice([verified]) : "",
        confirmText: "Rename",
    });
    if (!newName || newName === pinned.name) return;
    const reqBody = {
        path: pinned.path,
        new_name: newName,
        expected_rev: verified.rev,
        expected_kind: pinned.kind || "",
    };
    try {
        await apiPost("/_tfb/api/rename", reqBody);
        toast("Renamed to " + newName, "ok");
        await loadDirectory(state.currentPath, { preserveScroll: true });
    } catch (err) {
        if (_isForceableConflict(err)) {
            const forceOk = await _confirmForceAction("Rename", false);
            if (forceOk) {
                try {
                    await apiPost("/_tfb/api/rename", { ...reqBody, force: true });
                    toast("Renamed to " + newName, "ok");
                    await loadDirectory(state.currentPath, { preserveScroll: true });
                    return;
                } catch (forceErr) {
                    toast(formatApiError(forceErr, "Rename failed"), "error");
                    await loadDirectory(state.currentPath, { preserveScroll: true });
                    return;
                }
            }
            await loadDirectory(state.currentPath, { preserveScroll: true });
            return;
        }
        toast(formatApiError(err, "Rename failed"), "error");
        if (err && err.status === 409) {
            await loadDirectory(state.currentPath, { preserveScroll: true });
        }
    }
}

function applyBatchResults(results) {
    const summary = { completed: [], failed: [], partial: [], unattempted: [] };
    if (!Array.isArray(results)) return summary;
    for (const r of results) {
        if (!r || !r.source) continue;
        if (r.status === "completed") {
            deselectPath(r.source);
            summary.completed.push(r);
        } else if (r.status === "partial_source_retained") {
            summary.partial.push(r);
        } else if (r.status === "unattempted") {
            summary.unattempted.push(r);
        } else {
            summary.failed.push(r);
        }
    }
    syncSelectionDom();
    return summary;
}

async function deleteEntries(paths, entryOrLabel) {
    if (!paths || !paths.length) return;
    const resolvedItems = [];
    for (const p of paths) {
        const item = (paths.length === 1 && entryOrLabel && typeof entryOrLabel === "object")
            ? freezePinnedEntry(entryOrLabel)
            : resolvePinnedEntry(p);
        if (!item) {
            toast("Selection is no longer valid; refresh and reselect.", "error");
            return;
        }
        resolvedItems.push(item);
    }
    const expected = {};
    const verifiedCoarse = [];
    try {
        for (const item of resolvedItems) {
            if (item.kind || item.rev) {
                const verified = await _verifyCoarseFileContinuity(item);
                expected[item.path] = { kind: item.kind || "", rev: verified.rev };
                if (verified.verifiedCoarse) verifiedCoarse.push(verified);
            }
        }
    } catch (err) {
        toast(formatApiError(err, "Failed to verify selection before delete"), "error");
        if (err && err.status === 409) {
            await loadDirectory(state.currentPath, { preserveScroll: true });
        }
        return;
    }
    let title;
    let message;
    let hint = "This action cannot be undone.";
    if (resolvedItems.length === 1) {
        const item = resolvedItems[0];
        const name = item.name
            || (typeof entryOrLabel === "string" ? entryOrLabel : "")
            || paths[0].split("/").pop()
            || "item";
        // Symlinks must be checked before is_dir because symlink-to-dir has both kind="symlink" and is_dir=true.
        if (item.kind === "symlink") {
            title = "Delete Symlink";
            message = `Delete symlink "${name}"?`;
            hint = "Only the symlink is removed; its target is untouched.";
        } else if (item.kind === "dir") {
            title = "Delete Folder";
            message = `Delete folder "${name}" and all of its contents permanently?`;
            hint = "Deletes this folder recursively, including all descendants present at execution time (even items added since the list loaded). This action cannot be undone.";
        } else if (item.kind === "file") {
            title = "Delete File";
            message = `Delete "${name}" permanently?`;
        } else {
            title = "Delete Item";
            message = `Delete "${name}" permanently?`;
        }
    } else {
        const selSummary = formatSelectionSummary(resolvedItems);
        const kindPart = selSummary.kindBreakdown ? ` (${selSummary.kindBreakdown})` : "";
        title = `Delete ${resolvedItems.length} Items`;
        message = `Delete ${resolvedItems.length} selected items${kindPart}: ${selSummary.namedPreview} permanently?`;
        if (selSummary.hasDir) {
            hint = "Folders will be deleted recursively, including all descendants present at execution time (even items added since the list loaded). This action cannot be undone.";
        }
    }
    const visibleSet = new Set(getVisibleEntries().map((e) => e.path));
    const hiddenCount = paths.filter((p) => !visibleSet.has(p)).length;
    if (hiddenCount > 0) {
        hint += ` Includes ${hiddenCount} item${hiddenCount === 1 ? "" : "s"} currently hidden by active filters or search.`;
    }
    const coarseNote = formatCoarseVerificationNotice(verifiedCoarse);
    if (coarseNote) {
        hint = hint ? `${hint} ${coarseNote}` : coarseNote;
    }
    const confirmed = await openConfirm({
        title,
        message,
        hint,
        confirmText: "Delete",
        danger: true,
    });
    if (!confirmed) return;
    try {
        const res = await apiPost("/_tfb/api/delete", { paths, expected });
        if (Array.isArray(res.results)) applyBatchResults(res.results);
        else {
            for (const p of paths) deselectPath(p);
            syncSelectionDom();
        }
        toast(`Deleted ${res.deleted} item${res.deleted === 1 ? "" : "s"}`, "ok");
        await loadDirectory(state.currentPath, { preserveScroll: true });
    } catch (err) {
        const resList = err && err.data && err.data.results;
        const summary = Array.isArray(resList) ? applyBatchResults(resList) : null;
        if (_isForceableConflict(err)) {
            const doneSet = new Set((summary ? summary.completed : []).map((r) => r.source));
            const remPaths = paths.filter((p) => !doneSet.has(p));
            if (remPaths.length) {
                const forceOk = await _confirmForceAction("Delete", true);
                if (forceOk) {
                    const remExpected = {};
                    for (const p of remPaths) {
                        if (expected[p]) remExpected[p] = expected[p];
                    }
                    try {
                        const fres = await apiPost("/_tfb/api/delete", { paths: remPaths, expected: remExpected, force: true });
                        if (Array.isArray(fres.results)) applyBatchResults(fres.results);
                        else {
                            for (const p of remPaths) deselectPath(p);
                            syncSelectionDom();
                        }
                        const totalDeleted = (summary ? summary.completed.length : 0) + (fres.deleted || 0);
                        toast(`Deleted ${totalDeleted} item${totalDeleted === 1 ? "" : "s"}`, "ok");
                        await loadDirectory(state.currentPath, { preserveScroll: true });
                        return;
                    } catch (forceErr) {
                        const fList = forceErr && forceErr.data && forceErr.data.results;
                        const fSummary = Array.isArray(fList) ? applyBatchResults(fList) : null;
                        const totalDeleted = (summary ? summary.completed.length : 0) + (fSummary ? fSummary.completed.length : 0);
                        if (totalDeleted > 0) {
                            toast(`${totalDeleted} deleted, ${formatApiError(forceErr, "delete stopped")}`, "error");
                        } else {
                            toast(formatApiError(forceErr, "Delete failed"), "error");
                        }
                        await loadDirectory(state.currentPath, { preserveScroll: true });
                        return;
                    }
                }
            }
        }
        const errMsg = formatApiError(err, "delete stopped");
        if (summary && summary.completed.length) {
            toast(`${summary.completed.length} deleted, ${errMsg}`, "error");
            await loadDirectory(state.currentPath, { preserveScroll: true });
        } else {
            toast(formatApiError(err, "Delete failed"), "error");
            if (err && err.status === 409) {
                await loadDirectory(state.currentPath, { preserveScroll: true });
            }
        }
    }
}

function cancelBulkZip() {
    if (state.bulkZipController) {
        try { state.bulkZipController.abort(); } catch (_) {}
    }
}

async function downloadBulkZip() {
    if (state.bulkZipController) {
        cancelBulkZip();
        return;
    }
    const paths = Array.from(state.selected);
    if (!paths.length) return;
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    state.bulkZipController = ctrl;
    if (el.bulkZipBtn) el.bulkZipBtn.textContent = "Cancel ZIP";
    toast("Preparing ZIP archive (click button to cancel)...");
    try {
        const resp = await fetch("/_tfb/api/archive", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "X-TFB-Action": "1",
                "X-TFB-Client": CLIENT_ID,
            },
            body: JSON.stringify({ paths, format: "zip", compress: false }),
            signal: ctrl ? ctrl.signal : undefined,
        });
        if (!resp.ok) {
            const err = await resp.json().catch(() => ({}));
            throw new Error(err.error || "Archive download failed");
        }
        const disp = resp.headers.get("Content-Disposition") || "";
        const serverName = parseContentDispositionFilename(disp);
        let blob;
        if (resp.body && typeof resp.body.getReader === "function") {
            const reader = resp.body.getReader();
            const parts = [];
            let received = 0;
            while (true) {
                const { done, value } = await reader.read();
                if (done) break;
                if (value) {
                    parts.push(value);
                    received += value.byteLength || value.length || 0;
                    if (el.bulkZipBtn) el.bulkZipBtn.textContent = `Cancel ZIP (${humanSize(received)})`;
                }
            }
            blob = new Blob(parts, { type: "application/zip" });
        } else {
            blob = await resp.blob();
        }
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = serverName || "archive.zip";
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 5000);
    } catch (err) {
        if (err && err.name === "AbortError") {
            toast("ZIP download canceled");
        } else {
            toast((err && err.message) || "Archive download failed", "error");
        }
    } finally {
        state.bulkZipController = null;
        updateBulkBar();
    }
}


function downloadSingleFile(entry) {
    if (!entry || entry.broken || entry.escaped) return;
    const a = document.createElement("a");
    a.href = "/_tfb/download" + entry.href;
    a.download = entry.name || "";
    document.body.appendChild(a);
    a.click();
    a.remove();
}

