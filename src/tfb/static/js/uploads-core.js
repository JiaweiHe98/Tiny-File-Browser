// ---- File Mutations, Single Download & Smart Bulk Archive Download ----

function copyCurlCommand(entry) {
    const url = (window.location.origin + "/_tfb/download" + entry.href).replace(/'/g, "'\\''");
    const safeName = String(entry.name || "download").replace(/'/g, "'\\''");
    const cmd = `(f='./${safeName}'; [ ! -e "$f" ] && [ ! -L "$f" ] || { echo "Refusing to overwrite existing file: $f" >&2; exit 1; }; t="$(mktemp './.tfb-curl-XXXXXX')" || exit 1; curl -fL -o "$t" '${url}' || { rc=$?; rm -f "$t"; exit "$rc"; }; [ ! -e "$f" ] && [ ! -L "$f" ] || { rm -f "$t"; echo "Refusing to overwrite existing file: $f" >&2; exit 1; }; (ln "$t" "$f" 2>/dev/null && rm -f "$t") || { [ ! -e "$f" ] && [ ! -L "$f" ] && mv "$t" "$f"; } || { rc=$?; rm -f "$t"; exit "$rc"; })`;
    copyText(cmd, "Copied curl command");
}

async function _resolveCoarseFileRev(item) {
    if (!item || !item.path) return "";
    if (item.coarse_timestamp && item.kind === "file" && typeof item.size === "number" && item.size > 2097152) {
        const chk = await apiGet("/_tfb/api/checksum?path=" + encodeURIComponent(item.path));
        return chk.rev || item.rev || "";
    }
    return item.rev || "";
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
        toast(err.message, "error");
    }
}

async function renameEntry(entry) {
    let expectedRev = entry.rev || "";
    try {
        expectedRev = await _resolveCoarseFileRev(entry);
    } catch (err) {
        toast(err.message || "Failed to verify file before rename", "error");
        return;
    }
    const newName = await openPrompt({
        title: "Rename",
        label: "New name:",
        value: entry.name,
        confirmText: "Rename",
    });
    if (!newName || newName === entry.name) return;
    try {
        await apiPost("/_tfb/api/rename", {
            path: entry.path,
            new_name: newName,
            expected_rev: expectedRev,
            expected_kind: entry.kind || "",
        });
        toast("Renamed to " + newName, "ok");
        await loadDirectory(state.currentPath, { preserveScroll: true });
    } catch (err) {
        toast(err.message, "error");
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
    if (!paths.length) return;
    const expected = {};
    try {
        for (const p of paths) {
            const item = (paths.length === 1 && entryOrLabel && typeof entryOrLabel === "object")
                ? entryOrLabel
                : resolveEntry(p);
            if (item && (item.kind || item.rev)) {
                const resolvedRev = await _resolveCoarseFileRev(item);
                expected[p] = { kind: item.kind || "", rev: resolvedRev };
            }
        }
    } catch (err) {
        toast(err.message || "Failed to verify selection before delete", "error");
        return;
    }
    let title;
    let message;
    let hint = "This action cannot be undone.";
    if (paths.length === 1) {
        const item = (entryOrLabel && typeof entryOrLabel === "object")
            ? entryOrLabel
            : resolveEntry(paths[0]);
        const name = (item && item.name)
            || (typeof entryOrLabel === "string" ? entryOrLabel : "")
            || paths[0].split("/").pop()
            || "item";
        // Symlinks must be checked before is_dir because symlink-to-dir has both kind="symlink" and is_dir=true.
        if (item && item.kind === "symlink") {
            title = "Delete Symlink";
            message = `Delete symlink "${name}"?`;
            hint = "Only the symlink is removed; its target is untouched.";
        } else if (item && item.kind === "dir") {
            title = "Delete Folder";
            message = `Delete folder "${name}" and all of its contents permanently?`;
            hint = "Deletes this folder recursively, including all descendants present at execution time (even items added since the list loaded). This action cannot be undone.";
        } else if (item && item.kind === "file") {
            title = "Delete File";
            message = `Delete "${name}" permanently?`;
        } else {
            title = "Delete Item";
            message = `Delete "${name}" permanently?`;
        }
    } else {
        const hasDir = paths.some((p) => {
            const item = resolveEntry(p);
            return Boolean(item && item.kind === "dir");
        });
        title = `Delete ${paths.length} Items`;
        message = `Delete ${paths.length} selected items permanently?`;
        if (hasDir) {
            hint = "Folders will be deleted recursively, including all descendants present at execution time (even items added since the list loaded). This action cannot be undone.";
        }
    }
    const visibleSet = new Set(getVisibleEntries().map((e) => e.path));
    const hiddenCount = paths.filter((p) => !visibleSet.has(p)).length;
    if (hiddenCount > 0) {
        hint += ` Includes ${hiddenCount} item${hiddenCount === 1 ? "" : "s"} currently hidden by active filters or search.`;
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
        if (summary && summary.completed.length) {
            toast(`${summary.completed.length} deleted, ${err.message || "delete stopped"}`, "error");
            await loadDirectory(state.currentPath, { preserveScroll: true });
        } else {
            toast(err.message, "error");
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

