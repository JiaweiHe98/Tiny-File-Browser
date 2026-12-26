// ---- File Mutations, Smart Bulk ZIP Download & Queued Atomic Uploads ----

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
        await apiPost("/_tfb/api/rename", { path: entry.path, new_name: newName });
        toast("Renamed to " + newName, "ok");
        await loadDirectory(state.currentPath, { preserveScroll: true });
    } catch (err) {
        toast(err.message, "error");
    }
}

async function deleteEntries(paths, entryOrLabel) {
    if (!paths.length) return;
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
        const res = await apiPost("/_tfb/api/delete", { paths });
        for (const p of paths) deselectPath(p);
        toast(`Deleted ${res.deleted} item${res.deleted === 1 ? "" : "s"}`, "ok");
        await loadDirectory(state.currentPath, { preserveScroll: true });
    } catch (err) {
        toast(err.message, "error");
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

function cleanRelativePath(path, fallback) {
    const raw = (path || fallback || "upload").replace(/\\/g, "/");
    const parts = raw.split("/").filter((part) => part && part !== "." && part !== "..");
    return parts.join("/") || fallback || "upload";
}

function setUploadCollapsed(collapsed) {
    state.uploadCollapsed = Boolean(collapsed);
    el.uploadStatus.classList.toggle("is-collapsed", state.uploadCollapsed);
    if (el.uploadCollapseBtn) {
        el.uploadCollapseBtn.setAttribute("aria-expanded", state.uploadCollapsed ? "false" : "true");
        el.uploadCollapseBtn.title = state.uploadCollapsed ? "Expand" : "Collapse";
        el.uploadCollapseBtn.setAttribute(
            "aria-label",
            state.uploadCollapsed ? "Expand upload panel" : "Collapse upload panel"
        );
    }
}

async function createEmptyDirs(emptyDirs, targetDir, signal) {
    if (!emptyDirs.length) return;
    const form = new FormData();
    form.append("empty_dirs", JSON.stringify(emptyDirs));
    const resp = await fetch(
        "/_tfb/api/upload?path=" + encodeURIComponent(targetDir),
        {
            method: "POST",
            headers: { "X-TFB-Action": "1", "X-TFB-Client": CLIENT_ID },
            body: form,
            signal,
        }
    );
    const data = await resp.json().catch(() => ({ ok: false, error: "HTTP " + resp.status }));
    if (!resp.ok || !data.ok) {
        throw new Error(data.error || ("HTTP " + resp.status));
    }
    return data;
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

async function uploadQueue(files, emptyDirs = [], targetDir = "") {
    if (state.info.read_only) {
        toast("Server is read-only", "error");
        return;
    }
    const batchFiles = Array.from(files || []);
    const batchDirs = Array.from(emptyDirs || []);
    if (!batchFiles.length && !batchDirs.length) return;

    const resolvedTarget = targetDir || state.currentPath;
    const batch = {
        files: batchFiles,
        emptyDirs: batchDirs,
        targetDir: resolvedTarget,
        conflict: state.conflictPolicy || "rename",
    };
    if (resolvedTarget !== state.currentPath) {
        const destLabel = resolvedTarget === "/" ? "/" : resolvedTarget.split("/").pop();
        toast(`Uploading to ${destLabel}`);
    }
    if (state.uploadInProgress) {
        state.pendingUploadBatches.push(batch);
        const queuedCount = batchFiles.length + batchDirs.length;
        toast(`Queued ${queuedCount} item${queuedCount === 1 ? "" : "s"} after current upload`);
        return;
    }

    state.uploadInProgress = true;
    state.uploadCanceled = false;
    state.activeUploads = [];
    state.uploadAbortController = typeof AbortController === "function" ? new AbortController() : null;
    state.pendingUploadBatches.push(batch);

    const startedAt = Date.now();
    let savedCount = 0;
    let skippedCount = 0;
    let failedCount = 0;
    let createdDirCount = 0;
    let sessionFiles = 0;
    let completedFiles = 0;
    let sessionTotalBytes = 0;
    const loadedByIdx = [];

    setUploadCollapsed(false);
    el.uploadStatus.hidden = false;
    el.uploadStatus.dataset.state = "uploading";
    el.cancelUploadBtn.hidden = false;
    el.closeUploadStatus.title = "Minimize while uploading";
    el.closeUploadStatus.setAttribute("aria-label", "Minimize upload panel");
    el.uploadProgress.value = 0;
    el.uploadLabel.textContent = "Preparing upload";
    el.uploadSpeed.textContent = "";
    el.uploadResults.innerHTML = "";

    const updateAggregate = () => {
        const loaded = loadedByIdx.reduce((a, b) => a + b, 0);
        const elapsed = Math.max((Date.now() - startedAt) / 1000, 0.001);
        if (sessionTotalBytes > 0) {
            const speed = loaded / elapsed;
            const pct = Math.min(100, Math.round((loaded / sessionTotalBytes) * 100));
            el.uploadProgress.value = pct;
            const eta = speed > 0 && sessionTotalBytes > loaded ? formatEta((sessionTotalBytes - loaded) / speed) : "";
            el.uploadLabel.textContent = `Uploading ${humanSize(loaded)} / ${humanSize(sessionTotalBytes)} (${pct}%)`;
            el.uploadSpeed.textContent = humanSize(speed) + "/s" + (eta ? " \u00b7 " + eta : "");
        } else if (sessionFiles > 0) {
            const pct = Math.min(100, Math.round((completedFiles / sessionFiles) * 100));
            el.uploadProgress.value = pct;
            el.uploadLabel.textContent = `Uploading ${completedFiles} / ${sessionFiles} file${sessionFiles === 1 ? "" : "s"} (${pct}%)`;
            el.uploadSpeed.textContent = "";
        } else {
            el.uploadLabel.textContent = "Creating folders...";
            el.uploadSpeed.textContent = "";
        }
    };

    try {
        while (!state.uploadCanceled && state.pendingUploadBatches.length) {
            const currentBatch = state.pendingUploadBatches.shift();
            const dirRows = currentBatch.emptyDirs.map((dirName) => {
                const li = document.createElement("li");
                const left = document.createElement("span");
                left.textContent = dirName;
                left.title = dirName;
                const right = document.createElement("span");
                right.textContent = "Queued";
                li.appendChild(left);
                li.appendChild(right);
                el.uploadResults.appendChild(li);
                return right;
            });

            const fileEntries = currentBatch.files.map((file) => {
                const rel = cleanRelativePath(file.relativePath || file.webkitRelativePath || file.name, file.name);
                const li = document.createElement("li");
                const left = document.createElement("span");
                left.textContent = rel;
                left.title = rel;
                const right = document.createElement("span");
                right.textContent = "Queued";
                li.appendChild(left);
                li.appendChild(right);
                el.uploadResults.appendChild(li);
                const idx = loadedByIdx.length;
                loadedByIdx.push(0);
                sessionTotalBytes += file.size || 0;
                sessionFiles += 1;
                return { file, rel, right, idx };
            });

            updateAggregate();

            if (currentBatch.emptyDirs.length && !state.uploadCanceled) {
                for (const right of dirRows) right.textContent = "Creating...";
                try {
                    await createEmptyDirs(
                        currentBatch.emptyDirs,
                        currentBatch.targetDir,
                        state.uploadAbortController ? state.uploadAbortController.signal : undefined
                    );
                    createdDirCount += currentBatch.emptyDirs.length;
                    for (const right of dirRows) {
                        right.textContent = "Folder created";
                        right.className = "status-ok";
                    }
                } catch (err) {
                    if (err && err.name === "AbortError") {
                        for (const right of dirRows) {
                            right.textContent = "Canceled";
                            right.className = "status-skip";
                        }
                    } else {
                        failedCount += currentBatch.emptyDirs.length;
                        const msg = (err && err.message) || "Failed";
                        for (const right of dirRows) {
                            right.textContent = msg;
                            right.className = "status-err";
                        }
                    }
                }
            } else if (dirRows.length && state.uploadCanceled) {
                for (const right of dirRows) {
                    right.textContent = "Canceled";
                    right.className = "status-skip";
                }
            }

            let nextIndex = 0;
            const uploadOne = (entryObj) => new Promise((resolve) => {
                if (state.uploadCanceled) {
                    entryObj.right.textContent = "Canceled";
                    entryObj.right.className = "status-skip";
                    completedFiles += 1;
                    resolve();
                    return;
                }
                const { file, rel, right, idx } = entryObj;
                right.textContent = "Uploading...";
                const xhr = new XMLHttpRequest();
                state.activeUploads.push(xhr);

                xhr.upload.addEventListener("progress", (ev) => {
                    loadedByIdx[idx] = ev.loaded;
                    updateAggregate();
                });
                xhr.addEventListener("load", () => {
                    loadedByIdx[idx] = file.size || 0;
                    completedFiles += 1;
                    let data = {};
                    try { data = JSON.parse(xhr.responseText || "{}"); } catch (_) {}
                    if (xhr.status >= 200 && xhr.status < 300 && data.ok) {
                        if (data.skipped && data.skipped.length) {
                            skippedCount += 1;
                            right.textContent = "Skipped";
                            right.className = "status-skip";
                        } else {
                            savedCount += 1;
                            right.textContent = "Done";
                            right.className = "status-ok";
                        }
                    } else {
                        failedCount += 1;
                        right.textContent = data.error || ("HTTP " + xhr.status);
                        right.className = "status-err";
                    }
                    updateAggregate();
                    resolve();
                });
                xhr.addEventListener("abort", () => {
                    completedFiles += 1;
                    right.textContent = "Canceled";
                    right.className = "status-skip";
                    updateAggregate();
                    resolve();
                });
                xhr.addEventListener("error", () => {
                    completedFiles += 1;
                    failedCount += 1;
                    right.textContent = "Network error";
                    right.className = "status-err";
                    updateAggregate();
                    resolve();
                });

                const url = `/_tfb/api/upload?path=${encodeURIComponent(currentBatch.targetDir)}&conflict=${encodeURIComponent(currentBatch.conflict)}`;
                xhr.open("POST", url);
                xhr.setRequestHeader("Content-Type", "application/octet-stream");
                xhr.setRequestHeader("X-TFB-Filename", encodeURIComponent(rel));
                xhr.setRequestHeader("X-TFB-Action", "1");
                xhr.setRequestHeader("X-TFB-Client", CLIENT_ID);
                xhr.send(file);
            });

            if (fileEntries.length) {
                const concurrency = Math.min(2, fileEntries.length);
                const workers = [];
                for (let w = 0; w < concurrency; w += 1) {
                    workers.push((async () => {
                        while (nextIndex < fileEntries.length && !state.uploadCanceled) {
                            const entryObj = fileEntries[nextIndex];
                            nextIndex += 1;
                            await uploadOne(entryObj);
                        }
                    })());
                }
                await Promise.all(workers);
                for (let i = nextIndex; i < fileEntries.length; i += 1) {
                    fileEntries[i].right.textContent = "Canceled";
                    fileEntries[i].right.className = "status-skip";
                    completedFiles += 1;
                }
            }

            const curPrefix = state.currentPath === "/" ? "/" : state.currentPath + "/";
            if (
                state.currentPath === currentBatch.targetDir ||
                (state.recursiveSearch && currentBatch.targetDir.startsWith(curPrefix))
            ) {
                await loadDirectory(state.currentPath, { preserveScroll: true });
            }
        }

        const elapsed = Math.max((Date.now() - startedAt) / 1000, 0.001);
        const avg = sessionTotalBytes > 0 ? humanSize(sessionTotalBytes / elapsed) + "/s avg" : "";
        if (state.uploadCanceled) {
            const canceledParts = [`${savedCount} saved`];
            if (createdDirCount > 0) {
                canceledParts.push(`${createdDirCount} empty folder${createdDirCount === 1 ? "" : "s"}`);
            }
            el.uploadLabel.textContent = `Upload canceled (${canceledParts.join(", ")})`;
        } else if (sessionFiles === 0 && createdDirCount > 0 && failedCount === 0) {
            el.uploadLabel.textContent = `${createdDirCount} empty folder${createdDirCount === 1 ? "" : "s"} created`;
            el.uploadProgress.value = 100;
        } else {
            const parts = [];
            if (savedCount > 0 || (createdDirCount === 0 && skippedCount === 0 && failedCount === 0)) {
                parts.push(`${savedCount} uploaded`);
            }
            if (createdDirCount > 0) {
                parts.push(`${createdDirCount} empty folder${createdDirCount === 1 ? "" : "s"}`);
            }
            if (skippedCount > 0) parts.push(`${skippedCount} skipped`);
            if (failedCount > 0) parts.push(`${failedCount} failed`);
            el.uploadLabel.textContent = parts.join(", ");
            el.uploadProgress.value = 100;
        }
        el.uploadSpeed.textContent = (sessionFiles === 0 && createdDirCount > 0 && failedCount === 0) ? "" : avg;
        el.uploadStatus.dataset.state = failedCount > 0
            ? "error"
            : ((state.uploadCanceled || skippedCount > 0) ? "warn" : "done");
    } catch (err) {
        el.uploadLabel.textContent = (err && err.message) || "Upload failed";
        el.uploadSpeed.textContent = "";
        el.uploadStatus.dataset.state = "error";
    } finally {
        state.uploadInProgress = false;
        state.activeUploads = [];
        state.uploadAbortController = null;
        el.cancelUploadBtn.hidden = true;
        el.closeUploadStatus.title = "Close";
        el.closeUploadStatus.setAttribute("aria-label", "Close upload status");
    }
}

function traverseEntry(entry, prefix, emptyDirs) {
    return new Promise((resolve) => {
        if (entry.isFile) {
            entry.file((file) => {
                file.relativePath = cleanRelativePath(prefix + file.name, file.name);
                resolve([file]);
            }, () => resolve([]));
            return;
        }
        if (entry.isDirectory) {
            const reader = entry.createReader();
            const all = [];
            let sawAnyChild = false;
            const readBatch = () => {
                reader.readEntries(async (entries) => {
                    if (!entries.length) {
                        if (!sawAnyChild) {
                            emptyDirs.push(cleanRelativePath(prefix + entry.name, entry.name));
                        }
                        resolve(all);
                        return;
                    }
                    sawAnyChild = true;
                    for (const child of entries) {
                        const files = await traverseEntry(child, prefix + entry.name + "/", emptyDirs);
                        all.push(...files);
                    }
                    readBatch();
                }, () => resolve(all));
            };
            readBatch();
            return;
        }
        resolve([]);
    });
}

async function collectDroppedItems(event) {
    const items = Array.from(event.dataTransfer.items || []);
    const emptyDirs = [];
    if (!items.length) return { files: Array.from(event.dataTransfer.files || []), emptyDirs };
    const files = [];
    for (const item of items) {
        const entry = item.webkitGetAsEntry ? item.webkitGetAsEntry() : null;
        if (entry) {
            files.push(...await traverseEntry(entry, "", emptyDirs));
        } else {
            const file = item.getAsFile && item.getAsFile();
            if (file) files.push(file);
        }
    }
    return { files, emptyDirs };
}
