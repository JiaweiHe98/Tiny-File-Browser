// ---- File Mutations, Single Download & Smart Bulk Archive Download ----

function copyCurlCommand(entry) {
    const url = window.location.origin + "/_tfb/download" + entry.href;
    const safeName = entry.name.replace(/'/g, "'\\''");
    copyText(`curl -fL -C - -o '${safeName}' '${url}'`, "Copied curl command");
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
            expected_rev: entry.rev || "",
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

async function deleteEntries(paths, entryOrLabel) {
    if (!paths.length) return;
    const expected = {};
    for (const p of paths) {
        const item = (paths.length === 1 && entryOrLabel && typeof entryOrLabel === "object")
            ? entryOrLabel
            : resolveEntry(p);
        if (item && (item.kind || item.rev)) {
            expected[p] = { kind: item.kind || "", rev: item.rev || "" };
        }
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
            hint = "Folders will be deleted recursively. This action cannot be undone.";
        }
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
        for (const p of paths) deselectPath(p);
        toast(`Deleted ${res.deleted} item${res.deleted === 1 ? "" : "s"}`, "ok");
        await loadDirectory(state.currentPath, { preserveScroll: true });
    } catch (err) {
        toast(err.message, "error");
        if (err && err.status === 409) {
            await loadDirectory(state.currentPath, { preserveScroll: true });
        }
    }
}

async function downloadBulkZip() {
    const paths = Array.from(state.selected);
    if (!paths.length) return;
    toast("Streaming ZIP archive...");
    try {
        const resp = await fetch("/_tfb/api/archive", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "X-TFB-Action": "1",
                "X-TFB-Client": CLIENT_ID,
            },
            body: JSON.stringify({ paths, format: "zip", compress: false }),
        });
        if (!resp.ok) {
            const err = await resp.json().catch(() => ({}));
            throw new Error(err.error || "Archive download failed");
        }
        const disp = resp.headers.get("Content-Disposition") || "";
        const serverName = parseContentDispositionFilename(disp);
        const blob = await resp.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = serverName || "archive.zip";
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 5000);
    } catch (err) {
        toast(err.message, "error");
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

