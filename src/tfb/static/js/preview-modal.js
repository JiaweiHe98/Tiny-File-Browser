// ---- Preview Modal, Text/Edit Mode & Dirty Guards ----

let previewShakeTimer = 0;
let previewDirtyFlashTimer = 0;
let previewGuardToastAt = 0;
let previewGuardToastMsg = "";
let previewGuardToastNode = null;

function _clearPreviewShake() {
    if (previewShakeTimer) {
        clearTimeout(previewShakeTimer);
        previewShakeTimer = 0;
    }
    if (previewDirtyFlashTimer) {
        clearTimeout(previewDirtyFlashTimer);
        previewDirtyFlashTimer = 0;
    }
    if (el.previewDialog) el.previewDialog.classList.remove("is-shaking");
    if (el.previewDirtyBadge) el.previewDirtyBadge.classList.remove("is-attention");
    if (previewGuardToastNode && previewGuardToastNode.isConnected) {
        previewGuardToastNode.remove();
    }
    previewGuardToastNode = null;
    previewGuardToastMsg = "";
    previewGuardToastAt = 0;
}

function shakePreviewDialog() {
    if (!el.previewDialog) return;
    if (previewShakeTimer) {
        clearTimeout(previewShakeTimer);
        previewShakeTimer = 0;
    }
    el.previewDialog.classList.remove("is-shaking");
    void el.previewDialog.offsetWidth;
    el.previewDialog.classList.add("is-shaking");
    previewShakeTimer = setTimeout(() => {
        previewShakeTimer = 0;
        if (el.previewDialog) el.previewDialog.classList.remove("is-shaking");
    }, 420);
}

function _showPreviewGuardToast(msg) {
    const now = Date.now();
    if (previewGuardToastNode && previewGuardToastNode.isConnected && previewGuardToastMsg === msg) {
        return;
    }
    if (previewGuardToastMsg === msg && now - previewGuardToastAt < 1500) {
        return;
    }
    if (previewGuardToastNode && previewGuardToastNode.isConnected) {
        previewGuardToastNode.remove();
    }
    syncToastHost();
    const node = document.createElement("div");
    node.className = "toast warn";
    node.textContent = msg;
    el.toastContainer.appendChild(node);
    previewGuardToastNode = node;
    previewGuardToastMsg = msg;
    previewGuardToastAt = now;
    setTimeout(() => {
        if (node.isConnected) node.remove();
        if (previewGuardToastNode === node) {
            previewGuardToastNode = null;
            previewGuardToastMsg = "";
        }
    }, 3400);
}

function _setEditorPhase(phase) {
    const next = (phase === "editing" || phase === "saving" || phase === "conflict" || phase === "reloading")
        ? phase
        : "viewing";
    state.editorPhase = next;
    state.previewEditing = next !== "viewing";
    const ta = document.getElementById("preview-editor-textarea");
    const isReloading = next === "reloading";
    if (ta) {
        ta.readOnly = isReloading;
        ta.setAttribute("aria-busy", isReloading ? "true" : "false");
        ta.classList.toggle("is-reloading", isReloading);
    }
    if (el.previewSaveBtn) {
        el.previewSaveBtn.disabled = isReloading || Boolean(state.previewSaveInFlight);
    }
    if (el.previewCancelEditBtn) {
        el.previewCancelEditBtn.disabled = isReloading;
    }
}

const infoState = {
    path: "",
    entry: null,
    stat: null,
    loading: false,
    error: "",
    reqId: 0,
    dirStats: null,
    dirStatsLoading: false,
    dirStatsError: "",
    dirStatsCanceled: false,
    dirStatsReqId: 0,
    dirStatsController: null,
    algo: "sha256",
    checksumLoading: false,
    checksumError: "",
    checksumReqId: 0,
    checksumDigest: "",
    previewLoaded: false,
    previewNoticeWasVisible: false,
    autoChecksum: false,
};

function _clearInfoChecksumState() {
    infoState.checksumReqId += 1;
    infoState.checksumLoading = false;
    infoState.checksumError = "";
    infoState.checksumDigest = "";
}

function cancelDirStats({ silent = false } = {}) {
    const hadController = Boolean(infoState.dirStatsController);
    infoState.dirStatsReqId += 1;
    if (infoState.dirStatsController) {
        try { infoState.dirStatsController.abort(); } catch (_) {}
        infoState.dirStatsController = null;
    }
    if (infoState.dirStatsLoading) {
        infoState.dirStatsLoading = false;
        infoState.dirStatsCanceled = !silent && hadController;
        if (!silent && state.previewTab === "info" && infoState.stat) {
            renderGetInfoBody();
        }
    }
}

function resetInfoState({ keepPreviewLoaded = false } = {}) {
    cancelDirStats({ silent: true });
    infoState.reqId += 1;
    _clearInfoChecksumState();
    infoState.path = "";
    infoState.entry = null;
    infoState.stat = null;
    infoState.loading = false;
    infoState.error = "";
    infoState.dirStats = null;
    infoState.dirStatsError = "";
    infoState.dirStatsCanceled = false;
    infoState.algo = "sha256";
    if (!keepPreviewLoaded) {
        infoState.previewLoaded = false;
        infoState.previewNoticeWasVisible = false;
    }
    infoState.autoChecksum = false;
    if (el.previewInfoBody) el.previewInfoBody.innerHTML = "";
}

function _syncPreviewTabsUi() {
    const isInfo = state.previewTab === "info";
    if (el.previewDialog) el.previewDialog.classList.toggle("is-info-tab", isInfo);
    if (el.previewTabPreview) {
        el.previewTabPreview.classList.toggle("active", !isInfo);
        el.previewTabPreview.setAttribute("aria-selected", !isInfo ? "true" : "false");
    }
    if (el.previewTabInfo) {
        el.previewTabInfo.classList.toggle("active", isInfo);
        el.previewTabInfo.setAttribute("aria-selected", isInfo ? "true" : "false");
    }
    if (el.previewBody) el.previewBody.hidden = isInfo;
    if (el.previewInfoBody) el.previewInfoBody.hidden = !isInfo;
}

function _mountFilePreviewContent(entry, { startInHex = false, openExif = false } = {}) {
    infoState.previewLoaded = true;
    const isKnownBin = KNOWN_BINARY_EXTS.has(entryExt(entry.name));
    state.previewIsBinary = entry.preview === null && (startInHex || isKnownBin);
    el.previewDownloadLink.href = "/_tfb/download" + entry.href;
    el.previewDownloadLink.textContent = "Download";
    el.previewNotice.hidden = true;
    el.previewHeadBtn.hidden = true;
    el.previewTailBtn.hidden = true;
    el.previewWrapBtn.hidden = true;
    el.previewCopyBtn.hidden = true;
    el.previewEditBtn.hidden = true;
    el.previewSaveBtn.hidden = true;
    el.previewBody.innerHTML = "<p class='muted-meta'>Loading preview...</p>";

    el.previewDialog.classList.toggle(
        "has-exif-open",
        Boolean(entry.preview === "image" && !startInHex && (openExif || state.previewExifPinned))
    );
    if (startInHex) {
        mountHexViewer(entry);
        return;
    }
    const rawUrl = "/_tfb/raw" + entry.href;
    if (entry.preview === "image") {
        mountImagePreview(entry, rawUrl, { openExif });
        return;
    }
    if (entry.preview === "video") {
        el.previewBody.innerHTML = `<div class="preview-media-wrap"><video controls autoplay src="${rawUrl}"></video></div>`;
        return;
    }
    if (entry.preview === "audio") {
        el.previewBody.innerHTML = `<div class="preview-media-wrap"><audio controls autoplay src="${rawUrl}"></audio></div>`;
        return;
    }
    if (entry.preview === "pdf") {
        el.previewBody.innerHTML = `<iframe class="preview-iframe" src="${rawUrl}"></iframe>`;
        return;
    }
    if (entry.preview === null && isKnownBin) {
        renderBinarySummaryCard(entry);
        return;
    }
    return loadTextPreview(entry, false);
}

function switchPreviewTab(tab) {
    const entry = state.previewEntry;
    if (!entry) return;
    if (entry.is_dir && tab === "preview") return;
    const next = tab === "info" ? "info" : "preview";
    _closeAllDropdowns?.();
    if (next === "info") {
        if (state.previewTab !== "info") {
            infoState.previewNoticeWasVisible = Boolean(el.previewNotice && !el.previewNotice.hidden);
        }
        hidePreviewShaBar();
        if (el.previewNotice) el.previewNotice.hidden = true;
        if (el.previewDialog) el.previewDialog.classList.remove("has-exif-open");
    } else {
        if (state.previewTab === "info" && infoState.previewNoticeWasVisible && el.previewNotice) {
            el.previewNotice.hidden = false;
        }
        infoState.previewNoticeWasVisible = false;
        if (infoState.previewLoaded && entry.preview === "image" && !hexState.active && state.previewExifOpen) {
            if (el.previewDialog) el.previewDialog.classList.add("has-exif-open");
        }
    }
    state.previewTab = next;
    _syncPreviewTabsUi();
    if (next === "info") {
        if (infoState.path !== entry.path || (!infoState.stat && !infoState.loading)) {
            loadGetInfoStat(entry);
        } else {
            renderGetInfoBody();
        }
    } else if (!infoState.previewLoaded && !entry.is_dir) {
        _mountFilePreviewContent(entry);
    }
}

function _infoFormatCopyRow(dl, label, value, { copyValue = null, copyLabel = label } = {}) {
    if (value === null || value === undefined || value === "") return;
    const row = mkEl("div", "info-row");
    row.appendChild(mkEl("dt", "", label));
    row.appendChild(mkEl("dd", "", String(value)));
    if (copyValue !== false) {
        const valToCopy = copyValue === null ? String(value) : String(copyValue);
        const btn = mkEl("button", "button compact-btn info-copy-btn", "Copy");
        btn.type = "button";
        btn.setAttribute("aria-label", `Copy ${copyLabel}`);
        btn.addEventListener("click", async () => {
            const ok = await copyText(valToCopy, `${copyLabel} copied`);
            if (ok) flashButtonCopied(btn, { label: "\u2713 Copied", duration: 1500 });
        });
        row.appendChild(btn);
    }
    dl.appendChild(row);
}

async function calculateInfoChecksum(algo = infoState.algo, { autoCopy = false } = {}) {
    const stat = infoState.stat;
    if (!stat || stat.is_dir || stat.broken || stat.escaped || stat.kind === "other" || stat.size === null || stat.size === undefined) return;
    const effAlgo = String(algo || "sha256").toLowerCase();
    const label = checksumAlgoLabel(effAlgo);
    infoState.algo = effAlgo;
    const rev = stat.rev || (state.previewEntry && state.previewEntry.rev) || "";
    const cached = getCachedChecksum(stat.path, rev, effAlgo);
    if (cached && cached.digest) {
        infoState.checksumLoading = false;
        infoState.checksumError = "";
        infoState.checksumDigest = cached.digest;
        if (state.previewTab === "info") renderGetInfoBody();
        if (autoCopy) {
            await copyText(cached.digest, `${label} copied: ${cached.digest.slice(0, 16)}...`);
        }
        return;
    }

    const reqId = (infoState.checksumReqId += 1);
    infoState.checksumLoading = true;
    infoState.checksumError = "";
    infoState.checksumDigest = "";
    if (state.previewTab === "info") renderGetInfoBody();
    try {
        const qs = "/_tfb/api/checksum?path=" + encodeURIComponent(stat.path)
            + (effAlgo === "sha256" ? "" : ("&algo=" + encodeURIComponent(effAlgo)));
        const data = await apiGet(qs);
        setCachedChecksum(stat.path, rev, effAlgo, data);
        if (reqId !== infoState.checksumReqId || !infoState.stat || infoState.stat.path !== stat.path) return;
        infoState.checksumLoading = false;
        infoState.checksumDigest = data.digest || "";
        if (state.previewTab === "info") renderGetInfoBody();
        if (autoCopy && data.digest) {
            await copyText(data.digest, `${label} copied: ${data.digest.slice(0, 16)}...`);
        }
    } catch (err) {
        if (reqId !== infoState.checksumReqId || !infoState.stat || infoState.stat.path !== stat.path) return;
        infoState.checksumLoading = false;
        infoState.checksumError = formatApiError(err, `Failed to compute ${label}`);
        if (state.previewTab === "info") renderGetInfoBody();
    }
}

async function calculateDirStats() {
    const stat = infoState.stat;
    if (!stat || !stat.is_dir || stat.broken || stat.escaped) return;
    cancelDirStats({ silent: true });
    const reqId = (infoState.dirStatsReqId += 1);
    const controller = typeof AbortController === "function" ? new AbortController() : null;
    infoState.dirStatsController = controller;
    infoState.dirStatsLoading = true;
    infoState.dirStatsError = "";
    infoState.dirStatsCanceled = false;
    if (state.previewTab === "info") renderGetInfoBody();
    try {
        const data = await apiGet(
            "/_tfb/api/directory-summary?path=" + encodeURIComponent(stat.path),
            controller ? { signal: controller.signal } : {}
        );
        if (reqId !== infoState.dirStatsReqId || !infoState.stat || infoState.stat.path !== stat.path) return;
        infoState.dirStatsController = null;
        infoState.dirStatsLoading = false;
        infoState.dirStats = data;
        if (state.previewTab === "info") renderGetInfoBody();
    } catch (err) {
        if (reqId !== infoState.dirStatsReqId) return;
        infoState.dirStatsController = null;
        infoState.dirStatsLoading = false;
        if (err && err.name === "AbortError") {
            infoState.dirStatsCanceled = true;
        } else {
            infoState.dirStatsError = formatApiError(err, "Failed to calculate folder statistics");
        }
        if (state.previewTab === "info") renderGetInfoBody();
    }
}

function renderGetInfoBody() {
    if (!el.previewInfoBody) return;
    el.previewInfoBody.innerHTML = "";
    if (infoState.loading) {
        el.previewInfoBody.appendChild(mkEl("p", "muted-meta", "Loading file information..."));
        return;
    }
    if (infoState.error) {
        const errBox = mkEl("div", "info-section");
        errBox.appendChild(mkEl("p", "muted-meta", infoState.error));
        const retryBtn = mkEl("button", "button compact-btn", "Retry");
        retryBtn.type = "button";
        retryBtn.id = "info-refresh-btn";
        retryBtn.addEventListener("click", () => state.previewEntry && loadGetInfoStat(state.previewEntry, { forceRefresh: true }));
        errBox.appendChild(retryBtn);
        el.previewInfoBody.appendChild(errBox);
        return;
    }
    const stat = infoState.stat;
    if (!stat) return;

    const head = mkEl("div", "info-header-bar");
    const headMain = mkEl("div", "info-header-main");
    headMain.appendChild(createEntryIcon(stat));
    headMain.appendChild(mkEl("span", "info-header-name", stat.name || "/"));
    const kindLabel = stat.kind === "dir"
        ? "Folder"
        : (stat.kind === "symlink" ? (stat.broken ? "Broken symlink" : (stat.escaped ? "Symlink (outside root)" : "Symlink")) : (stat.kind === "file" ? "File" : "Special"));
    headMain.appendChild(mkEl("span", "tag-pill" + (stat.broken ? " danger" : (stat.escaped ? " warn" : "")), kindLabel));
    head.appendChild(headMain);

    const refreshBtn = mkEl("button", "button compact-btn", "Refresh");
    refreshBtn.type = "button";
    refreshBtn.id = "info-refresh-btn";
    refreshBtn.addEventListener("click", () => loadGetInfoStat(state.previewEntry || stat, { forceRefresh: true }));
    head.appendChild(refreshBtn);
    el.previewInfoBody.appendChild(head);

    // Core metadata
    const metaSec = mkEl("section", "info-section");
    metaSec.appendChild(mkEl("h3", "info-section-title", "General"));
    const dl = mkEl("dl", "info-dl");
    _infoFormatCopyRow(dl, "Name", stat.name || "/");
    _infoFormatCopyRow(dl, "Path", stat.path || "/");
    _infoFormatCopyRow(dl, "Kind", kindLabel);
    if (!stat.is_dir && stat.extension) _infoFormatCopyRow(dl, "Extension", stat.extension);
    if (!stat.is_dir && stat.mime) _infoFormatCopyRow(dl, "MIME Type", stat.mime);
    if (stat.image_dimensions && stat.image_dimensions.width && stat.image_dimensions.height) {
        _infoFormatCopyRow(dl, "Dimensions", `${stat.image_dimensions.width} \u00d7 ${stat.image_dimensions.height} px`);
    }
    if (stat.size !== null && stat.size !== undefined) {
        const sizeText = `${stat.size_human || humanSize(stat.size)} (${Number(stat.size).toLocaleString()} bytes)`;
        _infoFormatCopyRow(dl, "Size", sizeText, { copyValue: String(stat.size) });
    }
    if (stat.kind === "symlink") {
        if (stat.symlink_target) {
            _infoFormatCopyRow(dl, "Symlink Target", stat.symlink_target);
        } else if (stat.escaped) {
            _infoFormatCopyRow(dl, "Symlink Target", "Outside browse root (hidden)", { copyValue: false });
        } else if (stat.broken) {
            _infoFormatCopyRow(dl, "Symlink Target", "Target not found (broken)", { copyValue: false });
        }
    }
    if (stat.mode_str || stat.mode_octal) {
        const modeText = [stat.mode_str, stat.mode_octal ? `(${stat.mode_octal})` : ""].filter(Boolean).join(" ");
        _infoFormatCopyRow(dl, "Permissions", modeText, { copyValue: stat.mode_octal || modeText });
    }
    if (stat.owner || stat.group) {
        const og = [stat.owner || "—", stat.group || "—"].join(" : ");
        _infoFormatCopyRow(dl, "Owner / Group", og);
    }
    if (stat.nlink !== null && stat.nlink !== undefined) {
        _infoFormatCopyRow(dl, "Hard Links", String(stat.nlink));
    }
    el.previewInfoBody.appendChild(metaSec);
    metaSec.appendChild(dl);

    // Timestamps (always second precision + timezone)
    const tsSec = mkEl("section", "info-section");
    tsSec.appendChild(mkEl("h3", "info-section-title", "Timestamps"));
    const tsDl = mkEl("dl", "info-dl");
    const fmtTs = (v) => formatTimestamp(v, { forceSeconds: true, includeTimezone: true, fallback: "" });
    _infoFormatCopyRow(tsDl, "Modified", fmtTs(stat.mtime));
    if (stat.birthtime !== null && stat.birthtime !== undefined) {
        _infoFormatCopyRow(tsDl, "Created", fmtTs(stat.birthtime));
    }
    _infoFormatCopyRow(tsDl, "Changed", fmtTs(stat.ctime));
    _infoFormatCopyRow(tsDl, "Accessed", fmtTs(stat.atime));
    tsSec.appendChild(tsDl);
    el.previewInfoBody.appendChild(tsSec);

    // On-demand Checksum for accessible regular files
    if (!stat.is_dir && !stat.broken && !stat.escaped && stat.kind !== "other" && stat.size !== null && stat.size !== undefined) {
        const chkSec = mkEl("section", "info-section");
        chkSec.appendChild(mkEl("h3", "info-section-title", "Checksum"));
        const chkDl = mkEl("dl", "info-dl");
        const ctrlRow = mkEl("div", "info-row info-checksum-controls-row");
        ctrlRow.appendChild(mkEl("dt", "", "Algorithm"));
        const controls = mkEl("dd", "info-checksum-controls-cell");

        const dd = mkEl("div", "tfb-dropdown");
        dd.id = "info-checksum-algo-dropdown";
        dd.dataset.value = infoState.algo;
        const trig = mkEl("button", "dropdown-trigger compact-btn");
        trig.id = "info-checksum-algo-trigger";
        trig.type = "button";
        trig.setAttribute("aria-haspopup", "listbox");
        trig.setAttribute("aria-expanded", "false");
        trig.title = "Select checksum algorithm";
        const valSpan = mkEl("span", "dropdown-value", checksumAlgoLabel(infoState.algo));
        valSpan.id = "info-checksum-algo-label";
        trig.appendChild(valSpan);
        trig.insertAdjacentHTML(
            "beforeend",
            '<svg class="dropdown-chevron" viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 4.25L6 7.75L9.5 4.25" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        );
        const panel = mkEl("div", "dropdown-panel");
        panel.id = "info-checksum-algo-panel";
        panel.setAttribute("role", "listbox");
        panel.setAttribute("aria-label", "Checksum algorithm");
        panel.hidden = true;
        for (const [algoKey, algoLbl] of CHECKSUM_ALGOS) {
            const opt = mkEl("button", "menu-item" + (algoKey === infoState.algo ? " is-selected" : ""));
            opt.type = "button";
            opt.setAttribute("role", "option");
            opt.dataset.value = algoKey;
            opt.setAttribute("aria-selected", algoKey === infoState.algo ? "true" : "false");
            opt.appendChild(mkEl("span", "", algoLbl));
            const chk = mkEl("span", "menu-check", "\u2713");
            chk.setAttribute("aria-hidden", "true");
            opt.appendChild(chk);
            panel.appendChild(opt);
        }
        trig.addEventListener("click", (ev) => {
            ev.stopPropagation();
            const willOpen = panel.hidden;
            _closeAllDropdowns?.(willOpen ? panel : null);
            _setDropdownOpen?.(trig, panel, willOpen);
        });
        panel.addEventListener("click", (ev) => {
            const opt = ev.target.closest("[role='option']");
            if (!opt) return;
            const nextAlgo = opt.dataset.value;
            infoState.algo = nextAlgo;
            _setDropdownOpen?.(trig, panel, false);
            const rev = stat.rev || "";
            const hit = getCachedChecksum(stat.path, rev, nextAlgo);
            infoState.checksumError = "";
            infoState.checksumDigest = hit ? hit.digest : "";
            renderGetInfoBody();
        });
        _bindDropdownKeyboard?.(trig, panel);
        dd.append(trig, panel);
        controls.appendChild(dd);

        const calcBtn = mkEl("button", "button compact-btn primary", infoState.checksumLoading ? "Hashing..." : (infoState.checksumDigest ? "Recalculate" : "Calculate"));
        calcBtn.type = "button";
        calcBtn.id = "info-checksum-calc-btn";
        calcBtn.disabled = infoState.checksumLoading;
        calcBtn.addEventListener("click", () => calculateInfoChecksum(infoState.algo, { autoCopy: false }));
        controls.appendChild(calcBtn);
        ctrlRow.appendChild(controls);
        chkDl.appendChild(ctrlRow);

        const rev = stat.rev || "";
        const cached = infoState.checksumDigest ? { digest: infoState.checksumDigest } : getCachedChecksum(stat.path, rev, infoState.algo);
        const digestText = (cached && cached.digest) || "";
        if (!infoState.checksumError && digestText) {
            const resRow = mkEl("div", "info-row");
            resRow.id = "info-checksum-result";
            resRow.appendChild(mkEl("dt", "", checksumAlgoLabel(infoState.algo)));
            const valDd = mkEl("dd", "");
            const code = mkEl("code", "info-checksum-digest", digestText);
            code.id = "info-checksum-value";
            valDd.appendChild(code);
            resRow.appendChild(valDd);
            const cpBtn = mkEl("button", "button compact-btn info-copy-btn", "Copy");
            cpBtn.type = "button";
            cpBtn.id = "info-checksum-copy-btn";
            cpBtn.setAttribute("aria-label", `Copy ${checksumAlgoLabel(infoState.algo)}`);
            cpBtn.addEventListener("click", async () => {
                const ok = await copyText(digestText, `${checksumAlgoLabel(infoState.algo)} copied`);
                if (ok) flashButtonCopied(cpBtn, { label: "\u2713 Copied", duration: 1500 });
            });
            resRow.appendChild(cpBtn);
            chkDl.appendChild(resRow);
        }
        chkSec.appendChild(chkDl);
        if (infoState.checksumError) {
            chkSec.appendChild(mkEl("div", "info-partial-note", infoState.checksumError));
        }
        el.previewInfoBody.appendChild(chkSec);
    }

    // On-demand cancellable Folder Statistics for directories
    if (stat.is_dir && !stat.broken && !stat.escaped) {
        const dsSec = mkEl("section", "info-section");
        dsSec.appendChild(mkEl("h3", "info-section-title", "Folder Statistics"));
        const controls = mkEl("div", "info-dirstats-controls");
        const calcBtn = mkEl(
            "button",
            "button compact-btn primary",
            infoState.dirStatsLoading ? "Calculating..." : (infoState.dirStats ? "Recalculate" : "Calculate folder size")
        );
        calcBtn.type = "button";
        calcBtn.id = "info-dirstats-calc-btn";
        calcBtn.disabled = infoState.dirStatsLoading;
        calcBtn.addEventListener("click", () => calculateDirStats());
        controls.appendChild(calcBtn);

        const cancelBtn = mkEl("button", "button compact-btn", "Cancel");
        cancelBtn.type = "button";
        cancelBtn.id = "info-dirstats-cancel-btn";
        cancelBtn.hidden = !infoState.dirStatsLoading;
        cancelBtn.addEventListener("click", () => cancelDirStats());
        controls.appendChild(cancelBtn);
        dsSec.appendChild(controls);

        if (infoState.dirStatsCanceled) {
            dsSec.appendChild(mkEl("p", "muted-meta", "Calculation canceled."));
        } else if (infoState.dirStatsError) {
            dsSec.appendChild(mkEl("div", "info-partial-note", infoState.dirStatsError));
        }

        if (infoState.dirStats) {
            const ds = infoState.dirStats;
            const grid = mkEl("div", "info-dirstats-grid");
            grid.id = "info-dirstats-result";
            const mkStatCard = (label, value, copyVal = null) => {
                const card = mkEl("div", "info-stat-card");
                card.appendChild(mkEl("span", "info-stat-label", label));
                const vRow = mkEl("div", "info-stat-val-row");
                vRow.appendChild(mkEl("span", "info-stat-val", value));
                if (copyVal !== null) {
                    const cBtn = mkEl("button", "button compact-btn info-copy-btn", "Copy");
                    cBtn.type = "button";
                    cBtn.addEventListener("click", async () => {
                        const ok = await copyText(String(copyVal), `${label} copied`);
                        if (ok) flashButtonCopied(cBtn, { label: "\u2713 Copied", duration: 1500 });
                    });
                    vRow.appendChild(cBtn);
                }
                card.appendChild(vRow);
                return card;
            };
            grid.appendChild(mkStatCard("Total Size", ds.total_human || humanSize(ds.total_bytes || 0), String(ds.total_bytes || 0)));
            grid.appendChild(mkStatCard("Files", Number(ds.file_count || 0).toLocaleString()));
            grid.appendChild(mkStatCard("Folders", Number(ds.dir_count || 0).toLocaleString()));
            grid.appendChild(mkStatCard("Symlinks", Number(ds.symlink_count || 0).toLocaleString()));
            dsSec.appendChild(grid);
            if (ds.partial) {
                const reasonText = ds.reason === "timeout"
                    ? "time limit reached"
                    : (ds.reason === "max_entries" ? "entry limit reached" : (ds.reason || "limit reached"));
                dsSec.appendChild(mkEl("div", "info-partial-note", `Partial result (${reasonText}). Totals may be incomplete.`));
            }
        }
        el.previewInfoBody.appendChild(dsSec);
    }
}

async function loadGetInfoStat(entry, { forceRefresh = false } = {}) {
    if (!entry) return;
    const reqId = (infoState.reqId += 1);
    const prevRev = infoState.stat ? infoState.stat.rev : "";
    infoState.path = entry.path;
    infoState.entry = entry;
    infoState.loading = true;
    infoState.error = "";
    if (forceRefresh) {
        clearCachedChecksums(entry.path);
        _clearInfoChecksumState();
        infoState.dirStats = null;
        infoState.dirStatsError = "";
        infoState.dirStatsCanceled = false;
    }
    if (state.previewTab === "info") renderGetInfoBody();
    try {
        const data = await apiGet("/_tfb/api/entry-info?path=" + encodeURIComponent(entry.path));
        if (reqId !== infoState.reqId || !state.previewEntry || state.previewEntry.path !== entry.path) return;
        infoState.loading = false;
        infoState.stat = data;
        if (prevRev && data.rev && prevRev !== data.rev) {
            clearCachedChecksums(entry.path);
            _clearInfoChecksumState();
        }
        el.previewTitle.textContent = data.name || entry.name || "/";
        el.previewTitle.title = data.name || entry.name || "/";
        const metaText = data.is_dir
            ? ["Folder", data.path || entry.path].filter(Boolean).join(" \u00b7 ")
            : [data.size_human || "", data.mime || ""].filter(Boolean).join(" \u00b7 ");
        el.previewMeta.textContent = metaText;
        el.previewMeta.title = metaText;
        if (state.previewTab === "info") renderGetInfoBody();
        if (infoState.autoChecksum && !data.is_dir && !data.broken && !data.escaped && data.kind !== "other" && data.size !== null && data.size !== undefined) {
            infoState.autoChecksum = false;
            calculateInfoChecksum(infoState.algo, { autoCopy: false });
        }
    } catch (err) {
        if (reqId !== infoState.reqId || !state.previewEntry || state.previewEntry.path !== entry.path) return;
        infoState.loading = false;
        infoState.error = formatApiError(err, "Failed to load file information");
        if (state.previewTab === "info") renderGetInfoBody();
    }
}

function refreshGetInfoTimestamps() {
    if (el.previewDialog && el.previewDialog.open && state.previewTab === "info" && infoState.stat) {
        renderGetInfoBody();
    }
}

function _resetPreviewChrome() {
    hideNameTooltip();
    teardownImageViewer();
    teardownHexViewer();
    resetInfoState();
    setPreviewFullscreen(false);
    _clearPreviewShake();
    previewShaReqId += 1;
    previewExifReqId += 1;
    previewImgReqId += 1;
    state.previewSessionId += 1;
    state.previewViewReqId += 1;
    state.editorDraftEpoch += 1;
    state.previewTab = "preview";
    state.previewTail = false;
    state.previewTruncated = false;
    state.previewEditable = false;
    state.previewIsBinary = false;
    state.previewEditBaseline = "";
    state.previewRev = "";
    state.previewEol = "None";
    state.previewBom = false;
    state.previewCanLoadFullEdit = false;
    state.previewEditBlockedReason = "";
    state.previewHardLinkCount = 1;
    state.previewSaveInFlight = false;
    state.previewInFlightText = null;
    state.previewInFlightPromise = null;
    state.previewQueuedSave = null;
    _setEditorPhase("viewing");
    state.previewMode = "text";
    state.previewShaAlgo = "sha256";
    state.previewShaPath = "";
    state.previewShaRev = "";
    state.previewShaDigest = "";
    syncPreviewShaAlgoUi("sha256");
    state.previewExifPath = "";
    state.previewExifData = null;
    state.previewExifOpen = false;
    el.previewDialog.classList.remove("has-exif-open");
    el.previewDialog.classList.remove("is-info-tab");
    el.previewEditBtn.disabled = false;
    el.previewEditBtn.textContent = "Edit";
    el.previewSaveBtn.disabled = false;
    if (el.previewTabs) el.previewTabs.hidden = true;
    if (el.previewTabPreview) el.previewTabPreview.hidden = false;
    if (el.previewDirtyBadge) el.previewDirtyBadge.hidden = true;
    if (el.previewCancelEditBtn) {
        el.previewCancelEditBtn.hidden = true;
        el.previewCancelEditBtn.disabled = false;
    }
    if (el.previewHexBtn) el.previewHexBtn.hidden = true;
    hidePreviewShaBar();
    _closeAllDropdowns?.();
    _syncPreviewTabsUi();
    resetButtonFeedback(el.previewShaBtn);
    if (el.previewShaBtn) {
        el.previewShaBtn.disabled = false;
        el.previewShaBtn.textContent = "Checksum";
    }
    resetButtonFeedback(el.previewCopyBtn);
    resetButtonFeedback(el.previewShaCopyBtn);
}

function cleanupPreviewState() {
    state.previewEntry = null;
    _resetPreviewChrome();
    el.previewBody.innerHTML = "";
}

function closePreview() {
    if (el.previewDialog.open) {
        el.previewDialog.close();
    } else {
        cleanupPreviewState();
    }
}

el.previewDialog.addEventListener("close", cleanupPreviewState);


const KNOWN_BINARY_EXTS = new Set(".bin .exe .dll .so .dylib .wasm .zip .tar .gz .tgz .bz2 .xz .zst .7z .rar .iso .img .dmg .deb .rpm .apk .whl .jar .pyc .o .a .sqlite .db .parquet .pt .pth .onnx .gguf .safetensors .ttf .otf .woff .woff2 .der .p12 .pfx .doc .docx .xls .xlsx .ppt .pptx".split(" "));

function _encodedEditByteLength(text, eol, bom) {
    let out = String(text ?? "");
    if (eol === "CRLF") out = out.replace(/\r\n/g, "\n").replace(/\r/g, "\n").replace(/\n/g, "\r\n");
    else if (eol === "CR") out = out.replace(/\r\n/g, "\n").replace(/\n/g, "\r");
    const len = typeof TextEncoder === "function" ? new TextEncoder().encode(out).length : new Blob([out]).size;
    return len + (bom ? 3 : 0);
}

function _applyPreviewTextNotice(data, tail) {
    if (data.truncated) {
        el.previewHeadBtn.hidden = false;
        el.previewTailBtn.hidden = false;
        el.previewHeadBtn.classList.toggle("active", !tail);
        el.previewTailBtn.classList.toggle("active", tail);
        const capLabel = humanSize(state.info.max_preview_bytes || 524288);
        const sizeLabel = humanSize(data.size);
        let msg = tail
            ? `Showing last ${capLabel} of ${sizeLabel}.`
            : `Showing first ${capLabel} of ${sizeLabel}.`;
        if (data.can_load_full_edit) msg += " Click Edit to load the full file.";
        else if (data.edit_blocked_reason === "symlink") msg += " Read-only symlink.";
        else if (data.edit_blocked_reason === "too_large") msg += " Exceeds edit limit (read-only).";
        el.previewNotice.hidden = false;
        el.previewNotice.textContent = msg;
        return;
    }
    el.previewHeadBtn.hidden = true;
    el.previewTailBtn.hidden = true;
    if (data.edit_blocked_reason === "symlink") {
        el.previewNotice.hidden = false;
        el.previewNotice.textContent = `Read-only symlink \u2192 ${data.symlink_target || "target"} (open target directly to edit).`;
    } else if (data.lossy || data.edit_blocked_reason === "lossy_utf8") {
        el.previewNotice.hidden = false;
        el.previewNotice.textContent = "Non-UTF-8 file \u2014 read-only preview.";
    } else if (data.edit_blocked_reason === "mixed_eol") {
        el.previewNotice.hidden = false;
        el.previewNotice.textContent = "Mixed line endings \u2014 read-only preview.";
    } else {
        el.previewNotice.hidden = true;
    }
}

async function openPreview(entry, { startInHex = false, openExif = false } = {}) {
    state.previewEntry = entry;
    _resetPreviewChrome();

    el.previewTitle.textContent = entry.name;
    el.previewTitle.title = entry.name;
    const metaText = [entry.size_human, entry.mime].filter(Boolean).join(" \u00b7 ");
    el.previewMeta.textContent = metaText;
    el.previewMeta.title = metaText;
    if (el.previewTabs) el.previewTabs.hidden = false;
    if (el.previewTabPreview) el.previewTabPreview.hidden = false;
    state.previewTab = "preview";
    _syncPreviewTabsUi();
    el.previewDialog.classList.toggle(
        "has-exif-open",
        Boolean(entry.preview === "image" && !startInHex && (openExif || state.previewExifPinned))
    );
    if (!el.previewDialog.open) openDialog(el.previewDialog);
    await _mountFilePreviewContent(entry, { startInHex, openExif });
}

function openGetInfo(entry, { autoChecksum = false } = {}) {
    if (!entry) return;
    state.previewEntry = entry;
    _resetPreviewChrome();
    infoState.previewLoaded = false;
    infoState.autoChecksum = Boolean(autoChecksum && !entry.is_dir);

    el.previewTitle.textContent = entry.name || "/";
    el.previewTitle.title = entry.name || "/";
    const metaText = entry.is_dir
        ? ["Folder", entry.path || "/"].filter(Boolean).join(" \u00b7 ")
        : [entry.size_human, entry.mime].filter(Boolean).join(" \u00b7 ");
    el.previewMeta.textContent = metaText;
    el.previewMeta.title = metaText;
    el.previewDownloadLink.href = entry.is_dir
        ? ("/_tfb/archive" + entry.href + "?format=zip")
        : ("/_tfb/download" + entry.href);
    el.previewDownloadLink.textContent = entry.is_dir ? "Download ZIP" : "Download";
    if (el.previewTabs) el.previewTabs.hidden = false;
    if (el.previewTabPreview) el.previewTabPreview.hidden = Boolean(entry.is_dir);
    state.previewTab = "info";
    _syncPreviewTabsUi();
    if (!el.previewDialog.open) openDialog(el.previewDialog);
    loadGetInfoStat(entry);
}

async function loadTextPreview(entry, tail, { preserveEditorOnError = false } = {}) {
    teardownHexViewer();
    const sessionId = state.previewSessionId;
    const viewReqId = (state.previewViewReqId += 1);
    const keepEditor = Boolean(preserveEditorOnError && isEditorActive());
    let reloadStartEpoch = state.editorDraftEpoch;
    let reloadStartText = "";
    if (!keepEditor) {
        state.previewMode = "text";
        state.previewTail = tail;
        state.editorDraftEpoch += 1;
        _setEditorPhase("viewing");
        state.previewEditBaseline = "";
        syncPreviewDirtyBadge();
    } else {
        const curTa = document.getElementById("preview-editor-textarea");
        reloadStartText = curTa ? curTa.value : "";
        reloadStartEpoch = state.editorDraftEpoch;
        _setEditorPhase("reloading");
        el.previewNotice.hidden = false;
        el.previewNotice.textContent = "Reloading latest version from disk...";
    }
    try {
        const data = await apiGet(
            "/_tfb/api/text?path=" + encodeURIComponent(entry.path) + "&tail=" + (tail ? "1" : "0")
        );
        if (sessionId !== state.previewSessionId || viewReqId !== state.previewViewReqId) return false;
        if (!state.previewEntry || state.previewEntry.path !== entry.path) return false;
        if (keepEditor) {
            const liveTa = document.getElementById("preview-editor-textarea");
            const draftChanged = state.editorDraftEpoch !== reloadStartEpoch
                || Boolean(liveTa && liveTa.value !== reloadStartText);
            if (draftChanged) {
                _setEditorPhase("conflict");
                const applyLatest = await openConfirm({
                    title: "Draft changed during reload",
                    message: `New edits were made to "${entry.name}" while reloading. Apply the latest disk version and discard those edits?`,
                    confirmText: "Reload latest",
                    cancelText: "Keep editing",
                    danger: true,
                });
                if (sessionId !== state.previewSessionId || viewReqId !== state.previewViewReqId) return false;
                if (!applyLatest) {
                    _setEditorPhase("editing");
                    el.previewNotice.hidden = false;
                    el.previewNotice.textContent = "Reload canceled \u2014 your draft is preserved.";
                    return false;
                }
            }
            state.previewMode = "text";
            state.previewTail = tail;
            state.editorDraftEpoch += 1;
            _setEditorPhase("viewing");
            state.previewEditBaseline = "";
            syncPreviewDirtyBadge();
        }
        if (data.binary) {
            state.previewIsBinary = true;
            renderBinarySummaryCard(entry, "Binary content detected");
            return true;
        }
        state.previewIsBinary = false;
        state.previewRev = data.rev || entry.rev || "";
        state.previewEol = data.eol || "None";
        state.previewBom = Boolean(data.bom);
        state.previewTruncated = Boolean(data.truncated);
        state.previewEditable = Boolean(data.editable);
        state.previewCanLoadFullEdit = Boolean(data.can_load_full_edit);
        state.previewEditBlockedReason = data.edit_blocked_reason || "";
        state.previewHardLinkCount = data.hard_link_count || 1;
        state.previewRawText = (data.editable && !data.lossy) ? normalizeEditorText(data.content) : data.content;
        el.previewWrapBtn.hidden = false;
        el.previewCopyBtn.hidden = false;
        el.previewEditBtn.disabled = false;
        el.previewEditBtn.textContent = "Edit";
        el.previewEditBtn.hidden = !(state.previewEditable || state.previewCanLoadFullEdit);
        if (el.previewCancelEditBtn) el.previewCancelEditBtn.hidden = true;
        el.previewSaveBtn.hidden = true;
        if (el.previewHexBtn) {
            el.previewHexBtn.hidden = false;
            _syncHexBtn();
        }
        _applyPreviewTextNotice(data, tail);
        renderTextPreviewContent();
        return true;
    } catch (err) {
        if (sessionId !== state.previewSessionId || viewReqId !== state.previewViewReqId) return false;
        if (keepEditor) {
            _setEditorPhase(state.previewSaveInFlight ? "saving" : "editing");
            el.previewNotice.hidden = false;
            el.previewNotice.textContent = formatApiError(err, "Reload failed") + " \u2014 your unsaved changes are still here.";
            toast(formatApiError(err, "Failed to reload latest version"), "error");
            return false;
        }
        el.previewBody.innerHTML = "";
        el.previewNotice.hidden = false;
        el.previewNotice.textContent = formatApiError(err, "Failed to load preview");
        return false;
    }
}

async function enterEditMode() {
    const entry = state.previewEntry;
    if (!entry || isEditorActive()) return;
    if (state.previewCanLoadFullEdit) {
        const sessionId = state.previewSessionId;
        const viewReqId = (state.previewViewReqId += 1);
        el.previewEditBtn.disabled = true;
        el.previewEditBtn.textContent = "Loading...";
        try {
            const data = await apiGet("/_tfb/api/text?path=" + encodeURIComponent(entry.path) + "&mode=edit");
            if (sessionId !== state.previewSessionId || viewReqId !== state.previewViewReqId) return;
            state.previewRev = data.rev || "";
            state.previewEol = data.eol || "None";
            state.previewBom = Boolean(data.bom);
            state.previewTruncated = false;
            state.previewEditable = true;
            state.previewCanLoadFullEdit = false;
            state.previewEditBlockedReason = "";
            state.previewHardLinkCount = data.hard_link_count || 1;
            state.previewRawText = normalizeEditorText(data.content);
            el.previewNotice.hidden = true;
            el.previewEditBtn.disabled = false;
            el.previewEditBtn.textContent = "Edit";
            state.editorDraftEpoch += 1;
            _setEditorPhase("editing");
            renderTextPreviewContent();
        } catch (err) {
            if (sessionId !== state.previewSessionId || viewReqId !== state.previewViewReqId) return;
            el.previewEditBtn.disabled = false;
            el.previewEditBtn.textContent = "Edit";
            el.previewNotice.hidden = false;
            el.previewNotice.textContent = formatApiError(err, "Failed to load full file for edit");
            toast(formatApiError(err, "Failed to load full file for edit"), "error");
        }
        return;
    }
    if (!state.previewEditable || state.previewTruncated) return;
    state.previewViewReqId += 1;
    state.editorDraftEpoch += 1;
    _setEditorPhase("editing");
    renderTextPreviewContent();
}

function renderTextPreviewContent() {
    el.previewWrapBtn.textContent = state.previewWrap ? "Wrap: On" : "Wrap: Off";
    el.previewWrapBtn.classList.toggle("active", state.previewWrap);
    el.previewBody.innerHTML = "";
    if (isEditorActive()) {
        state.previewEditBaseline = state.previewRawText;
        el.previewHeadBtn.hidden = true;
        el.previewTailBtn.hidden = true;
        el.previewWrapBtn.hidden = true;
        el.previewCopyBtn.hidden = true;
        el.previewEditBtn.hidden = true;
        if (el.previewCancelEditBtn) el.previewCancelEditBtn.hidden = false;
        el.previewSaveBtn.hidden = false;

        const ta = document.createElement("textarea");
        ta.className = "preview-editor";
        ta.id = "preview-editor-textarea";
        ta.value = state.previewRawText;
        ta.addEventListener("input", () => {
            if (state.editorPhase === "reloading") return;
            state.editorDraftEpoch += 1;
            syncPreviewDirtyBadge();
        });
        el.previewBody.appendChild(ta);
        _setEditorPhase(state.editorPhase);
        syncPreviewDirtyBadge();
        ta.focus();
    } else {
        state.previewEditBaseline = "";
        syncPreviewDirtyBadge();
        el.previewWrapBtn.hidden = false;
        el.previewCopyBtn.hidden = false;
        if (el.previewCancelEditBtn) el.previewCancelEditBtn.hidden = true;
        el.previewSaveBtn.hidden = true;
        el.previewEditBtn.hidden = !(state.previewEditable || state.previewCanLoadFullEdit);
        if (state.previewTruncated) {
            el.previewHeadBtn.hidden = false;
            el.previewTailBtn.hidden = false;
        }
        const pre = document.createElement("pre");
        pre.className = "preview-code" + (state.previewWrap ? " wrap" : "");
        pre.textContent = state.previewRawText;
        el.previewBody.appendChild(pre);
    }
}

async function _saveDraftAsCopy(entry, text, eol, bom) {
    let out = String(text ?? "");
    if (eol === "CRLF") out = out.replace(/\r\n/g, "\n").replace(/\r/g, "\n").replace(/\n/g, "\r\n");
    else if (eol === "CR") out = out.replace(/\r\n/g, "\n").replace(/\n/g, "\r");
    const parts = bom ? [new Uint8Array([0xEF, 0xBB, 0xBF]), out] : [out];
    const dot = entry.name.lastIndexOf(".");
    const copyName = dot > 0
        ? entry.name.slice(0, dot) + " (conflict copy)" + entry.name.slice(dot)
        : entry.name + " (conflict copy)";
    const targetParent = parentDirOf(entry.path);
    const url = "/_tfb/api/upload?path=" + encodeURIComponent(targetParent) + "&conflict=rename";
    const reqHeaders = {
        "Content-Type": "application/octet-stream",
        "X-TFB-Filename": encodeURIComponent(copyName),
        "X-TFB-Action": "1",
        "X-TFB-Client": CLIENT_ID,
    };
    let destId = "";
    if (targetParent === state.currentPath && state.currentDirId) {
        destId = state.currentDirId;
    } else if (targetParent === state.parentPath && state.parentDirId) {
        destId = state.parentDirId;
    } else if (state.breadcrumbDirIds && state.breadcrumbDirIds[targetParent]) {
        destId = state.breadcrumbDirIds[targetParent];
    } else {
        const parentEntry = resolveEntry(targetParent);
        if (parentEntry && parentEntry.dir_id) {
            destId = parentEntry.dir_id;
        } else {
            const listData = await apiGet("/_tfb/api/list?path=" + encodeURIComponent(targetParent));
            destId = (listData && listData.dir_id) || "";
        }
    }
    if (destId) {
        reqHeaders["X-TFB-Dest-Id"] = destId;
    }
    const resp = await fetch(url, {
        method: "POST",
        headers: reqHeaders,
        body: new Blob(parts, { type: "application/octet-stream" }),
    });
    const data = await resp.json().catch(() => ({ ok: false, error: "HTTP " + resp.status }));
    if (!resp.ok || !data.ok) {
        const err = new Error(data.error || ("HTTP " + resp.status));
        err.status = resp.status;
        err.data = data;
        throw err;
    }
    return (data.saved && data.saved[0]) || copyName;
}

async function saveTextPreview({ exitAfterSave = true, breakHardLinks = false, ignoreSecondaryData = false, snapshotText = null, expectedSessionId = null } = {}) {
    const entry = state.previewEntry;
    const ta = document.getElementById("preview-editor-textarea");
    if (!entry || !ta || !isEditorActive()) return false;
    if (state.editorPhase === "reloading") return false;
    if (expectedSessionId !== null && expectedSessionId !== state.previewSessionId) return false;
    if (state.previewTruncated) {
        toast("Cannot save a truncated preview", "error");
        return false;
    }

    const submittedText = snapshotText !== null ? snapshotText : ta.value;
    const maxBytes = state.info.max_edit_bytes || 2097152;
    const eol = state.previewEol;
    const bom = state.previewBom;
    if (_encodedEditByteLength(submittedText, eol, bom) > maxBytes) {
        toast(`Content exceeds inline edit limit (${humanSize(maxBytes)}) \u2014 draft preserved`, "error");
        return false;
    }

    if (state.previewSaveInFlight) {
        if (submittedText === state.previewInFlightText) {
            state.previewQueuedSave = null;
            return state.previewInFlightPromise || false;
        }
        if (
            state.previewQueuedSave &&
            state.previewQueuedSave.snapshotText === submittedText &&
            state.previewQueuedSave.breakHardLinks === Boolean(breakHardLinks) &&
            state.previewQueuedSave.ignoreSecondaryData === Boolean(ignoreSecondaryData)
        ) {
            return state.previewInFlightPromise || false;
        }
        state.previewQueuedSave = {
            snapshotText: submittedText,
            exitAfterSave: Boolean(exitAfterSave),
            breakHardLinks: Boolean(breakHardLinks),
            ignoreSecondaryData: Boolean(ignoreSecondaryData),
            expectedSessionId: state.previewSessionId,
        };
        return state.previewInFlightPromise || false;
    }

    const sessionId = state.previewSessionId;
    const expectedRev = state.previewRev;
    state.previewSaveInFlight = true;
    state.previewInFlightText = submittedText;
    _setEditorPhase("saving");

    const run = (async () => {
        try {
            const res = await apiPost("/_tfb/api/save", {
                path: entry.path,
                content: submittedText,
                expected_rev: expectedRev,
                eol,
                bom,
                break_hard_links: breakHardLinks,
                ignore_secondary_data: ignoreSecondaryData,
            });
            if (sessionId !== state.previewSessionId) return true;
            state.previewRawText = submittedText;
            state.previewEditBaseline = submittedText;
            if (res.rev) state.previewRev = res.rev;
            if (state.previewEntry && state.previewEntry.path === entry.path) {
                const nextSizeHuman = typeof res.size === "number" ? humanSize(res.size) : state.previewEntry.size_human;
                state.previewEntry = { ...state.previewEntry, rev: state.previewRev, size: res.size, size_human: nextSizeHuman };
                const metaText = [nextSizeHuman, state.previewEntry.mime].filter(Boolean).join(" \u00b7 ");
                el.previewMeta.textContent = metaText;
                el.previewMeta.title = metaText;
            }
            previewShaReqId += 1;
            clearCachedChecksums(entry.path);
            state.previewShaAlgo = "sha256";
            state.previewShaPath = "";
            state.previewShaRev = "";
            state.previewShaDigest = "";
            syncPreviewShaAlgoUi("sha256");
            _closeAllDropdowns?.();
            hidePreviewShaBar();
            resetButtonFeedback(el.previewShaBtn);
            resetInfoState({ keepPreviewLoaded: true });

            const liveTa = document.getElementById("preview-editor-textarea");
            const typedMore = Boolean(liveTa && liveTa.value !== submittedText);
            const queued = state.previewQueuedSave;
            state.previewSaveInFlight = false;
            state.previewInFlightText = null;
            state.previewInFlightPromise = null;
            state.previewQueuedSave = null;

            if (queued && queued.expectedSessionId === sessionId) {
                return saveTextPreview(queued);
            }
            if (typedMore) {
                _setEditorPhase("editing");
                syncPreviewDirtyBadge();
                toast("Saved \u2014 you have newer unsaved edits", "ok");
                loadDirectory(state.currentPath, { preserveScroll: true });
                return false;
            }
            if (exitAfterSave) {
                state.editorDraftEpoch += 1;
                _setEditorPhase("viewing");
                renderTextPreviewContent();
            } else {
                _setEditorPhase("editing");
                syncPreviewDirtyBadge();
            }
            toast("Saved " + entry.name, "ok");
            await loadDirectory(state.currentPath, { preserveScroll: true });
            return true;
        } catch (err) {
            if (sessionId !== state.previewSessionId) return false;
            state.previewSaveInFlight = false;
            state.previewInFlightText = null;
            state.previewInFlightPromise = null;
            state.previewQueuedSave = null;

            const code = err && err.data && err.data.code;
            if (err && err.status === 409 && code === "hard_link_split") {
                _setEditorPhase("conflict");
                const count = (err.data && err.data.hard_link_count) || 2;
                const ok = await openConfirm({
                    title: "Hard-linked file",
                    message: `"${entry.name}" has ${count} hard links. Saving will unlink it so other hard links keep the old content.`,
                    confirmText: "Break link & save",
                    danger: true,
                });
                if (sessionId !== state.previewSessionId) return false;
                if (ok) {
                    return saveTextPreview({ exitAfterSave, breakHardLinks: true, ignoreSecondaryData, snapshotText: submittedText, expectedSessionId: sessionId });
                }
                _setEditorPhase("editing");
                return false;
            }
            if (err && err.status === 409 && code === "secondary_data_unsupported" && !ignoreSecondaryData) {
                _setEditorPhase("conflict");
                const ok = await _confirmIgnoreSecondaryData("Save", err);
                if (sessionId !== state.previewSessionId) return false;
                if (ok) {
                    return saveTextPreview({ exitAfterSave, breakHardLinks, ignoreSecondaryData: true, snapshotText: submittedText, expectedSessionId: sessionId });
                }
                _setEditorPhase("editing");
                return false;
            }
            if ((err && err.status === 409 && (code === "conflict" || code === "file_changed")) || (err && err.status === 404)) {
                _setEditorPhase("conflict");
                const choice = await openConfirmChoice({
                    title: err.status === 404 ? "File no longer exists on disk" : "File changed on disk",
                    message: err.status === 404
                        ? `"${entry.name}" was moved or deleted outside this editor. Your draft is preserved.`
                        : `"${entry.name}" was modified outside this editor. Your draft is preserved.`,
                    confirmText: "Save as copy",
                    altText: "Reload latest",
                    cancelText: "Keep editing",
                });
                if (sessionId !== state.previewSessionId) return false;
                if (choice === "confirm") {
                    _setEditorPhase("editing");
                    try {
                        const liveTa = document.getElementById("preview-editor-textarea");
                        const draftText = liveTa ? liveTa.value : submittedText;
                        const savedPath = await _saveDraftAsCopy(entry, draftText, eol, bom);
                        toast("Saved draft copy: " + savedPath, "ok");
                        await loadDirectory(state.currentPath, { preserveScroll: true });
                    } catch (copyErr) {
                        toast(formatApiError(copyErr, "Failed to save copy"), "error");
                    }
                    return false;
                }
                if (choice === "alt") {
                    await loadTextPreview(entry, false, { preserveEditorOnError: true });
                    return false;
                }
                _setEditorPhase("editing");
                return false;
            }
            _setEditorPhase("editing");
            toast(formatApiError(err, "Save failed"), "error");
            return false;
        }
    })();

    state.previewInFlightPromise = run;
    return run;
}

async function requestExitPreview(action) {
    if (state.editorPhase === "reloading") {
        if (action !== "close") return;
        const reqSessionId = state.previewSessionId;
        const discardReload = await openConfirm({
            title: "Reload in progress",
            message: "Latest version is still reloading from disk. Close preview and discard?",
            confirmText: "Close & discard",
            cancelText: "Wait",
            danger: true,
        });
        if (reqSessionId !== state.previewSessionId || !discardReload) return;
        state.previewSessionId += 1;
        state.previewViewReqId += 1;
        state.editorDraftEpoch += 1;
        _setEditorPhase("viewing");
        closePreview();
        return;
    }
    if (isPreviewDirty() || state.previewSaveInFlight) {
        const reqSessionId = state.previewSessionId;
        const name = state.previewEntry ? state.previewEntry.name : "file";
        const inFlightNote = state.previewSaveInFlight ? " A save is still in progress." : "";
        const choice = await openConfirmChoice({
            title: state.previewSaveInFlight ? "Save in progress" : "Unsaved changes",
            message: state.previewSaveInFlight && !isPreviewDirty()
                ? `Saving "${name}" is still in progress. Close anyway?`
                : `Save changes to "${name}" before leaving edit mode?${inFlightNote}`,
            confirmText: action === "close" ? "Save & close" : "Save & exit",
            altText: "Discard",
            cancelText: "Keep editing",
            altDanger: true,
        });
        if (reqSessionId !== state.previewSessionId) return;
        if (choice === "cancel") return;
        if (choice === "confirm") {
            const saved = await saveTextPreview();
            if (!saved) return;
        } else {
            state.previewSessionId += 1;
            state.previewViewReqId += 1;
            state.editorDraftEpoch += 1;
            state.previewSaveInFlight = false;
            state.previewInFlightText = null;
            state.previewInFlightPromise = null;
            state.previewQueuedSave = null;
            _setEditorPhase("viewing");
            state.previewEditBaseline = "";
            syncPreviewDirtyBadge();
        }
    }
    if (action === "close") {
        closePreview();
    } else if (action === "exit-edit") {
        state.editorDraftEpoch += 1;
        _setEditorPhase("viewing");
        state.previewEditBaseline = "";
        renderTextPreviewContent();
    } else if (action === "switch-hex" && state.previewEntry) {
        state.previewViewReqId += 1;
        mountHexViewer(state.previewEntry);
    }
}

// Preview dialog events & 2-stage Escape
el.previewCloseBtn.addEventListener("click", () => requestExitPreview("close"));
el.previewFullscreenBtn.addEventListener("click", () => setPreviewFullscreen(!state.previewFullscreen));
el.previewHeadBtn.addEventListener("click", () => state.previewEntry && loadTextPreview(state.previewEntry, false));
el.previewTailBtn.addEventListener("click", () => state.previewEntry && loadTextPreview(state.previewEntry, true));
el.previewWrapBtn.addEventListener("click", () => {
    state.previewWrap = !state.previewWrap;
    if (!isEditorActive()) renderTextPreviewContent();
});
el.previewCopyBtn.addEventListener("click", async () => {
    const ok = await copyText(state.previewRawText, "Copied preview content");
    if (ok) flashButtonCopied(el.previewCopyBtn);
});
el.previewEditBtn.addEventListener("click", () => { enterEditMode(); });
if (el.previewCancelEditBtn) {
    el.previewCancelEditBtn.addEventListener("click", () => requestExitPreview("exit-edit"));
}
el.previewSaveBtn.addEventListener("click", () => { saveTextPreview(); });
if (el.previewHexBtn) {
    el.previewHexBtn.addEventListener("click", () => {
        if (!state.previewEntry) return;
        if (hexState.active) {
            if (state.previewEntry.preview === "image") {
                teardownHexViewer();
                mountImagePreview(state.previewEntry, "/_tfb/raw" + state.previewEntry.href);
                el.previewHexBtn.hidden = false;
                _syncHexBtn();
            } else if (state.previewIsBinary) renderBinarySummaryCard(state.previewEntry);
            else loadTextPreview(state.previewEntry, state.previewTail);
        } else {
            requestExitPreview("switch-hex");
        }
    });
}
el.previewShaBtn.addEventListener("click", () => {
    _closeAllDropdowns?.();
    if (state.previewEntry) showChecksum(state.previewEntry, { fromPreview: true, triggerBtn: el.previewShaBtn });
});
el.previewShaCopyBtn.addEventListener("click", async () => {
    if (!state.previewShaDigest) return;
    const ok = await copyText(state.previewShaDigest, `${checksumAlgoLabel(state.previewShaAlgo)} copied`);
    if (ok) flashButtonCopied(el.previewShaCopyBtn);
});
el.previewShaCloseBtn.addEventListener("click", hidePreviewShaBar);
if (el.previewTabPreview) {
    el.previewTabPreview.addEventListener("click", () => switchPreviewTab("preview"));
}
if (el.previewTabInfo) {
    el.previewTabInfo.addEventListener("click", () => switchPreviewTab("info"));
}

el.previewDialog.addEventListener("cancel", (ev) => {
    if (getTopOpenDialog() !== el.previewDialog) return;
    if (_closeAllDropdowns?.()) {
        ev.preventDefault();
        return;
    }
    if (state.previewFullscreen) {
        ev.preventDefault();
        setPreviewFullscreen(false);
        return;
    }
    if (isPreviewDirty() || state.previewSaveInFlight || state.editorPhase === "reloading") {
        ev.preventDefault();
        requestExitPreview("close");
    }
});

el.previewDialog.addEventListener("animationend", (ev) => {
    if (ev.target !== el.previewDialog || ev.animationName !== "modalShake") return;
    if (previewShakeTimer) {
        clearTimeout(previewShakeTimer);
        previewShakeTimer = 0;
    }
    el.previewDialog.classList.remove("is-shaking");
});

bindDialogBackdropClick(el.previewDialog, () => {
    if (state.previewFullscreen) return;
    const isReloading = state.editorPhase === "reloading";
    const isSaving = Boolean(state.previewSaveInFlight);
    const isDirty = isPreviewDirty();
    if (!isDirty && !isSaving && !isReloading) {
        closePreview();
        return;
    }
    shakePreviewDialog();
    const msg = isReloading
        ? "Reload in progress \u2014 wait or click Close"
        : (isSaving
            ? "Save in progress \u2014 please wait"
            : "Unsaved changes \u2014 save or discard before closing");
    _showPreviewGuardToast(msg);
    if (isDirty && el.previewDirtyBadge) {
        if (previewDirtyFlashTimer) {
            clearTimeout(previewDirtyFlashTimer);
            previewDirtyFlashTimer = 0;
        }
        el.previewDirtyBadge.classList.remove("is-attention");
        void el.previewDirtyBadge.offsetWidth;
        el.previewDirtyBadge.classList.add("is-attention");
        previewDirtyFlashTimer = setTimeout(() => {
            previewDirtyFlashTimer = 0;
            if (el.previewDirtyBadge) el.previewDirtyBadge.classList.remove("is-attention");
        }, 700);
    }
    const ta = document.getElementById("preview-editor-textarea");
    if (ta && isEditorActive()) {
        ta.focus({ preventScroll: true });
    }
});

el.previewDialog.addEventListener("keydown", (ev) => {
    if (getTopOpenDialog() !== el.previewDialog) return;
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "s" && isEditorActive()) {
        ev.preventDefault();
        if (state.editorPhase === "reloading" || state.editorPhase === "conflict") return;
        saveTextPreview();
        return;
    }
    if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
    const tag = document.activeElement && document.activeElement.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA") return;
    const key = ev.key.toLowerCase();
    if (key === "f") {
        ev.preventDefault();
        setPreviewFullscreen(!state.previewFullscreen);
        return;
    }
    if (!imgState.active || state.previewTab === "info") return;
    if (ev.key === "ArrowLeft") {
        ev.preventDefault();
        stepGallery(-1);
    } else if (ev.key === "ArrowRight") {
        ev.preventDefault();
        stepGallery(1);
    } else if (ev.key === "+" || ev.key === "=") {
        ev.preventDefault();
        setImageZoomAt(imgState.scale * 1.25, null, null, true);
    } else if (ev.key === "-") {
        ev.preventDefault();
        setImageZoomAt(imgState.scale / 1.25, null, null, true);
    } else if (ev.key === "0") {
        ev.preventDefault();
        setImageFit(true);
    } else if (ev.key === "1") {
        ev.preventDefault();
        setImageZoomAt(1.0, null, null, true);
    } else if (key === "g") {
        ev.preventDefault();
        toggleImageGrid();
    } else if (key === "i") {
        ev.preventDefault();
        toggleExifDrawer();
    }
});

_openPreview = openPreview;
_openGetInfo = openGetInfo;
_refreshGetInfoTimestamps = refreshGetInfoTimestamps;
_resetGetInfoState = () => resetInfoState({ keepPreviewLoaded: true });
