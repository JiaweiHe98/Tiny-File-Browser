// ---- Queued Atomic Uploads & Folder Drop Traversal ----

function cleanRelativePath(path, fallback) {
    const raw = path || fallback || "upload";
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

async function createEmptyDirs(emptyDirs, targetDir, signal, targetDirId = "") {
    if (!emptyDirs.length) return;
    const form = new FormData();
    form.append("empty_dirs", JSON.stringify(emptyDirs));
    const reqHeaders = { "X-TFB-Action": "1", "X-TFB-Client": CLIENT_ID };
    if (targetDirId) reqHeaders["X-TFB-Dest-Id"] = targetDirId;
    const resp = await fetch(
        "/_tfb/api/upload?path=" + encodeURIComponent(targetDir),
        {
            method: "POST",
            headers: reqHeaders,
            body: form,
            signal,
        }
    );
    const data = await resp.json().catch(() => ({ ok: false, error: "HTTP " + resp.status }));
    if (!resp.ok || !data.ok) {
        const err = new Error(data.error || ("HTTP " + resp.status));
        err.status = resp.status;
        err.data = data;
        throw err;
    }
    return data;
}


async function uploadQueue(files, emptyDirs = [], targetDir = "", { conflict = "", enumErrors = [], targetDirId = "" } = {}) {
    if (state.info.read_only) {
        toast("Server is read-only", "error");
        return;
    }
    const batchFiles = Array.from(files || []);
    const batchDirs = Array.from(emptyDirs || []);
    const batchErrors = Array.from(enumErrors || []);
    if (!batchFiles.length && !batchDirs.length && !batchErrors.length) return;

    const resolvedTarget = targetDir || state.currentPath;
    const resolvedTargetId = targetDirId
        || (resolvedTarget === state.currentPath
            ? (state.currentDirId || "")
            : (resolvedTarget === state.parentPath && state.parentDirId
                ? state.parentDirId
                : ((state.breadcrumbDirIds && state.breadcrumbDirIds[resolvedTarget])
                    || (resolveEntry(resolvedTarget) && resolveEntry(resolvedTarget).dir_id)
                    || "")));
    const batch = {
        files: batchFiles,
        emptyDirs: batchDirs,
        enumErrors: batchErrors,
        targetDir: resolvedTarget,
        targetDirId: resolvedTargetId,
        conflict: conflict || state.conflictPolicy || "rename",
    };
    if (resolvedTarget !== state.currentPath) {
        const destLabel = resolvedTarget === "/" ? "/" : resolvedTarget.split("/").pop();
        toast(`Uploading to ${destLabel}`);
    }
    if (state.uploadInProgress) {
        state.pendingUploadBatches.push(batch);
        const queuedCount = batchFiles.length + batchDirs.length + batchErrors.length;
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
    let existingDirCount = 0;
    let failedCount = 0;
    let createdDirCount = 0;
    let unknownCount = 0;
    let sessionFiles = 0;
    let completedFiles = 0;
    let sessionTotalBytes = 0;
    const loadedByIdx = [];
    const canceledTargetDirs = new Set();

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
            if (Array.isArray(currentBatch.enumErrors) && currentBatch.enumErrors.length) {
                for (const errObj of currentBatch.enumErrors) {
                    failedCount += 1;
                    const li = document.createElement("li");
                    const left = document.createElement("span");
                    const label = (errObj && errObj.path) || "Unknown item";
                    left.textContent = label;
                    left.title = label;
                    const right = document.createElement("span");
                    right.textContent = (errObj && errObj.error) || "Read failed";
                    right.className = "status-err";
                    li.appendChild(left);
                    li.appendChild(right);
                    el.uploadResults.appendChild(li);
                }
            }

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
                return { file, rel, left, right, idx };
            });

            updateAggregate();

            const applyDirOutcomes = (outcomes, fallbackErr) => {
                if (Array.isArray(outcomes) && outcomes.length) {
                    for (let i = 0; i < dirRows.length; i += 1) {
                        const o = outcomes[i];
                        const right = dirRows[i];
                        if (!o || o.status === "unattempted") {
                            right.textContent = "Unattempted";
                            right.className = "status-skip";
                        } else if (o.status === "created") {
                            createdDirCount += 1;
                            right.textContent = "Folder created";
                            right.className = "status-ok";
                        } else if (o.status === "existing") {
                            existingDirCount += 1;
                            right.textContent = "Already exists";
                            right.className = "status-skip";
                        } else {
                            failedCount += 1;
                            right.textContent = o.error || fallbackErr || "Failed";
                            right.className = "status-err";
                        }
                    }
                    return;
                }
                failedCount += dirRows.length;
                for (const right of dirRows) {
                    right.textContent = fallbackErr || "Failed";
                    right.className = "status-err";
                }
            };

            let batchDestChanged = false;
            if (currentBatch.emptyDirs.length && !state.uploadCanceled) {
                for (const right of dirRows) right.textContent = "Creating...";
                try {
                    const dirRes = await createEmptyDirs(
                        currentBatch.emptyDirs,
                        currentBatch.targetDir,
                        state.uploadAbortController ? state.uploadAbortController.signal : undefined,
                        currentBatch.targetDirId
                    );
                    if (dirRes && Array.isArray(dirRes.dir_results)) {
                        applyDirOutcomes(dirRes.dir_results, "");
                    } else {
                        const n = (dirRes && Array.isArray(dirRes.created_dirs) ? dirRes.created_dirs.length : 0);
                        createdDirCount += n;
                        for (const right of dirRows) {
                            right.textContent = n ? "Folder created" : "Already exists";
                            right.className = n ? "status-ok" : "status-skip";
                        }
                    }
                } catch (err) {
                    if (err && err.name === "AbortError") {
                        unknownCount += dirRows.length;
                        canceledTargetDirs.add(currentBatch.targetDir);
                        for (const right of dirRows) {
                            right.textContent = "Outcome uncertain";
                            right.className = "status-skip";
                        }
                    } else {
                        if (err && err.status === 409 && err.data && err.data.code === "dest_changed") {
                            batchDestChanged = true;
                        }
                        const partial = err && err.data && err.data.dir_results;
                        applyDirOutcomes(partial, (err && err.message) || "Failed");
                    }
                }
            } else if (dirRows.length && state.uploadCanceled) {
                for (const right of dirRows) {
                    right.textContent = "Canceled (not sent)";
                    right.className = "status-skip";
                }
            }

            let nextIndex = 0;
            const uploadOne = (entryObj) => new Promise((resolve) => {
                if (state.uploadCanceled) {
                    entryObj.right.textContent = "Canceled (not sent)";
                    entryObj.right.className = "status-skip";
                    completedFiles += 1;
                    resolve();
                    return;
                }
                if (batchDestChanged) {
                    failedCount += 1;
                    completedFiles += 1;
                    entryObj.right.textContent = "Stopped (destination changed)";
                    entryObj.right.className = "status-err";
                    updateAggregate();
                    resolve();
                    return;
                }
                const { file, rel, left, right, idx } = entryObj;
                let startedSending = false;
                right.textContent = "Uploading...";
                const xhr = new XMLHttpRequest();
                state.activeUploads.push(xhr);

                xhr.upload.addEventListener("loadstart", () => {
                    startedSending = true;
                });
                xhr.upload.addEventListener("progress", (ev) => {
                    startedSending = true;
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
                            const savedPath = Array.isArray(data.saved) ? data.saved[0] : "";
                            const savedName = savedPath ? savedPath.split("/").pop() : "";
                            const origName = rel.split("/").pop();
                            if (savedName && origName && savedName !== origName) {
                                left.title = savedPath;
                                right.textContent = `Saved as ${savedName}`;
                            } else {
                                right.textContent = "Done";
                            }
                            right.className = "status-ok";
                        }
                    } else {
                        if (xhr.status === 409 && data && data.code === "dest_changed") {
                            batchDestChanged = true;
                        }
                        failedCount += 1;
                        right.textContent = data.error || ("HTTP " + xhr.status);
                        right.className = "status-err";
                    }
                    updateAggregate();
                    resolve();
                });
                xhr.addEventListener("abort", () => {
                    completedFiles += 1;
                    if (startedSending) {
                        unknownCount += 1;
                        canceledTargetDirs.add(currentBatch.targetDir);
                        right.textContent = "Outcome uncertain";
                    } else {
                        right.textContent = "Canceled (not sent)";
                    }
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
                if (currentBatch.targetDirId) {
                    xhr.setRequestHeader("X-TFB-Dest-Id", currentBatch.targetDirId);
                }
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
                    fileEntries[i].right.textContent = "Canceled (not sent)";
                    fileEntries[i].right.className = "status-skip";
                    completedFiles += 1;
                }
            }

            const curPrefix = state.currentPath === "/" ? "/" : state.currentPath + "/";
            if (
                batchDestChanged ||
                state.currentPath === currentBatch.targetDir ||
                canceledTargetDirs.has(state.currentPath) ||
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
            if (unknownCount > 0) {
                canceledParts.push(`${unknownCount} outcome uncertain`);
            }
            el.uploadLabel.textContent = `Upload canceled (${canceledParts.join(", ")})`;
        } else if (sessionFiles === 0 && createdDirCount > 0 && failedCount === 0 && existingDirCount === 0) {
            el.uploadLabel.textContent = `${createdDirCount} empty folder${createdDirCount === 1 ? "" : "s"} created`;
            el.uploadProgress.value = 100;
        } else {
            const parts = [];
            if (savedCount > 0 || (createdDirCount === 0 && existingDirCount === 0 && skippedCount === 0 && failedCount === 0)) {
                parts.push(`${savedCount} uploaded`);
            }
            if (createdDirCount > 0) {
                parts.push(`${createdDirCount} empty folder${createdDirCount === 1 ? "" : "s"}`);
            }
            if (existingDirCount > 0) parts.push(`${existingDirCount} existing`);
            if (skippedCount > 0) parts.push(`${skippedCount} skipped`);
            if (failedCount > 0) parts.push(`${failedCount} failed`);
            el.uploadLabel.textContent = parts.join(", ");
            el.uploadProgress.value = 100;
        }
        el.uploadSpeed.textContent = (sessionFiles === 0 && createdDirCount > 0 && failedCount === 0 && existingDirCount === 0) ? "" : avg;
        el.uploadStatus.dataset.state = failedCount > 0
            ? "error"
            : ((state.uploadCanceled || skippedCount > 0 || existingDirCount > 0 || unknownCount > 0) ? "warn" : "done");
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

function traverseEntry(entry, prefix, emptyDirs, errors) {
    return new Promise((resolve) => {
        if (entry.isFile) {
            entry.file((file) => {
                file.relativePath = cleanRelativePath(prefix + file.name, file.name);
                resolve([file]);
            }, (err) => {
                if (errors) errors.push({ path: prefix + entry.name, error: (err && err.message) || "Unreadable file" });
                resolve([]);
            });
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
                        const files = await traverseEntry(child, prefix + entry.name + "/", emptyDirs, errors);
                        all.push(...files);
                    }
                    readBatch();
                }, (err) => {
                    if (errors) errors.push({ path: prefix + entry.name, error: (err && err.message) || "Incomplete folder read" });
                    resolve(all);
                });
            };
            readBatch();
            return;
        }
        resolve([]);
    });
}

function snapshotDroppedItems(event) {
    const dt = event && event.dataTransfer;
    const items = Array.from((dt && dt.items) || []);
    if (!items.length) {
        return { fallbackFiles: Array.from((dt && dt.files) || []), entries: [], files: [] };
    }
    const entries = [];
    const files = [];
    for (const item of items) {
        const entry = item.webkitGetAsEntry ? item.webkitGetAsEntry() : null;
        if (entry) {
            entries.push(entry);
        } else {
            const file = item.getAsFile && item.getAsFile();
            if (file) files.push(file);
        }
    }
    return { fallbackFiles: [], entries, files };
}

async function collectDroppedEntries(snapshot) {
    const emptyDirs = [];
    const errors = [];
    if (snapshot.fallbackFiles && snapshot.fallbackFiles.length) {
        return { files: snapshot.fallbackFiles, emptyDirs, errors };
    }
    const files = Array.from(snapshot.files || []);
    for (const entry of (snapshot.entries || [])) {
        files.push(...await traverseEntry(entry, "", emptyDirs, errors));
    }
    return { files, emptyDirs, errors };
}

async function collectDroppedItems(event) {
    return collectDroppedEntries(snapshotDroppedItems(event));
}
