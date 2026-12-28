// ---- List Table Header & Row Rendering ----

function renderHeader() {
    el.backBtn.disabled = state.parentPath === null;
    if (state.parentPath !== null) {
        el.backBtn.dataset.dropDir = state.parentPath;
        if (state.parentDirId) el.backBtn.dataset.dropDirId = state.parentDirId;
        else delete el.backBtn.dataset.dropDirId;
    } else {
        delete el.backBtn.dataset.dropDir;
        delete el.backBtn.dataset.dropDirId;
    }
    el.downloadDirBtn.href = "/_tfb/archive" + encodePathSegments(state.currentPath) + "?format=zip";
    if (el.copyPathBtn) {
        el.copyPathBtn.title = "Copy path: " + (state.currentPath || "/");
    }
    closeCrumbMenu();
    if (!state.pathEditing) {
        fitBreadcrumbs();
    }
}


function renderTable() {
    hideNameTooltip();
    _syncViewChrome();
    renderSortIndicators();
    const visible = getVisibleEntries();
    if (state.focusedPath && !visible.some((e) => e.path === state.focusedPath)) {
        state.focusedPath = null;
    }

    if (state.viewMode === "card") {
        renderCards(visible);
        return;
    }

    teardownCardPreviews();
    el.tbody.innerHTML = "";

    if (!visible.length) {
        const tr = document.createElement("tr");
        const td = document.createElement("td");
        td.colSpan = 5;
        td.className = "empty";
        td.textContent = state.filterText
            ? "No matching files or folders."
            : "This folder is empty.";
        tr.appendChild(td);
        el.tbody.appendChild(tr);
        syncSelectAllState([]);
        renderFooter(visible);
        return;
    }

    const frag = document.createDocumentFragment();
    visible.forEach((entry, index) => {
        const tr = document.createElement("tr");
        if (state.selected.has(entry.path)) tr.classList.add("selected");
        if (state.focusedPath === entry.path) tr.classList.add("focused");

        // Checkbox
        const checkTd = document.createElement("td");
        checkTd.className = "check-cell";
        const cb = document.createElement("input");
        cb.type = "checkbox";
        cb.checked = state.selected.has(entry.path);
        cb.setAttribute("aria-label", "Select " + entry.name);
        checkTd.appendChild(cb);
        tr.appendChild(checkTd);

        // Name cell
        const nameTd = document.createElement("td");
        const nameWrap = document.createElement("div");
        nameWrap.className = "name-cell";

        const a = document.createElement("a");
        a.className = "name-link";
        if (entry.broken) a.classList.add("broken");
        if (entry.escaped) a.classList.add("escaped");
        a.href = entry.is_dir ? entry.href : ("/_tfb/download" + entry.href);
        a.draggable = false;
        a.title = entry.symlink_target ? (entry.name + " -> " + entry.symlink_target) : entry.name;

        const icon = document.createElement("span");
        icon.className = "item-icon " + (entry.is_dir ? "icon-dir" : (entry.kind === "symlink" ? "icon-symlink" : "icon-file"));
        a.appendChild(icon);

        const nameSpan = document.createElement("span");
        nameSpan.className = "entry-text";
        nameSpan.textContent = entry.name;
        a.appendChild(nameSpan);

        attachNameTooltip(a, {
            isTruncated: () => nameSpan.scrollWidth > nameSpan.clientWidth + 1,
            getText: () => entry.name,
            symlinkTarget: entry.symlink_target || "",
            symlinkClass: entry.broken ? "broken" : (entry.escaped ? "escaped" : ""),
        });

        nameWrap.appendChild(a);
        if (state.searchEntries !== null) {
            const sub = document.createElement("span");
            sub.className = "search-subpath";
            const parentDir = entry.path.slice(0, Math.max(1, entry.path.lastIndexOf("/")));
            sub.textContent = parentDir;
            nameWrap.appendChild(sub);
        }
        if (entry.kind === "symlink") {
            const pill = document.createElement("span");
            pill.className = "tag-pill" + (entry.broken ? " danger" : (entry.escaped ? " warn" : ""));
            pill.textContent = entry.broken ? "broken link" : (entry.escaped ? "outside root" : "link");
            nameWrap.appendChild(pill);
        }
        nameTd.appendChild(nameWrap);
        tr.appendChild(nameTd);

        // Size
        const sizeTd = document.createElement("td");
        sizeTd.textContent = entry.size_human || "";
        tr.appendChild(sizeTd);

        // Modified
        const modTd = document.createElement("td");
        modTd.textContent = entry.mtime_str || "";
        tr.appendChild(modTd);

        // Actions
        const actTd = document.createElement("td");
        actTd.className = "actions-cell";
        const actGroup = document.createElement("div");
        actGroup.className = "row-actions";

        if (!entry.broken && !entry.escaped) {
            const dl = document.createElement("a");
            dl.className = "row-btn";
            dl.href = entry.is_dir
                ? ("/_tfb/archive" + entry.href + "?format=zip")
                : ("/_tfb/download" + entry.href);
            dl.title = entry.is_dir ? "Download folder as ZIP" : "Download file";
            dl.textContent = entry.is_dir ? "ZIP" : "\u2193";
            actGroup.appendChild(dl);
        }

        const moreBtn = document.createElement("button");
        moreBtn.className = "row-btn";
        moreBtn.type = "button";
        moreBtn.textContent = "\u00b7\u00b7\u00b7";
        moreBtn.setAttribute("aria-label", "Actions for " + entry.name);
        moreBtn.setAttribute("aria-haspopup", "menu");
        moreBtn.setAttribute("aria-expanded", "false");
        moreBtn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            openRowMenu(entry, moreBtn, tr);
        });
        actGroup.appendChild(moreBtn);
        actTd.appendChild(actGroup);
        tr.appendChild(actTd);

        _bindItemInteractions(tr, entry, index, visible, cb);
        frag.appendChild(tr);
    });

    el.tbody.appendChild(frag);
    syncSelectAllState(visible);
    renderFooter(visible);
}


_renderView = renderTable;
_renderHeader = renderHeader;
