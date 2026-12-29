// ---- Breadcrumbs & Inline Path Jump ----

let activeCrumbAnchor = null;

function createSvgIcon(viewBox, className, pathData, strokeWidth = "1.5") {
    const svgNS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(svgNS, "svg");
    svg.setAttribute("viewBox", viewBox);
    svg.setAttribute("class", className);
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", strokeWidth);
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(svgNS, "path");
    path.setAttribute("d", pathData);
    svg.appendChild(path);
    return svg;
}

function createCrumbSep() {
    return createSvgIcon("0 0 12 12", "crumb-sep", "M4.25 2.5L7.75 6L4.25 9.5");
}

function closeCrumbMenu() {
    if (activeCrumbAnchor) {
        activeCrumbAnchor.setAttribute("aria-expanded", "false");
        activeCrumbAnchor = null;
    }
    if (el.crumbMenu) {
        el.crumbMenu.hidden = true;
        el.crumbMenu.innerHTML = "";
    }
}

function openCrumbMenu(hiddenCrumbs, anchor) {
    if (!el.crumbMenu) return;
    if (activeCrumbAnchor === anchor && !el.crumbMenu.hidden) {
        closeCrumbMenu();
        return;
    }
    _closeAllDropdowns?.(el.crumbMenu);
    el.crumbMenu.innerHTML = "";
    for (const crumb of hiddenCrumbs) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "menu-item";
        btn.setAttribute("role", "menuitem");
        btn.title = crumb.path;
        const span = document.createElement("span");
        span.className = "crumb-label";
        span.textContent = crumb.name;
        btn.appendChild(span);
        btn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            closeCrumbMenu();
            loadDirectory(crumb.path, { pushHistory: true });
        });
        el.crumbMenu.appendChild(btn);
    }
    activeCrumbAnchor = anchor;
    anchor.setAttribute("aria-expanded", "true");
    el.crumbMenu.hidden = false;
    const rect = anchor.getBoundingClientRect();
    const menuW = Math.max(156, el.crumbMenu.offsetWidth);
    const menuH = el.crumbMenu.offsetHeight;
    let left = Math.max(8, Math.min(rect.left, window.innerWidth - menuW - 8));
    let top = rect.bottom + 5;
    if (top + menuH > window.innerHeight - 8) top = Math.max(8, rect.top - menuH - 5);
    el.crumbMenu.style.left = left + "px";
    el.crumbMenu.style.top = top + "px";
}

function buildCrumbNode(crumb, { isRoot, isCurrent, onNavigate = null }) {
    const displayName = isRoot
        ? ((state.info && state.info.root_name && state.info.root_name !== "/") ? state.info.root_name : "/")
        : crumb.name;
    const node = document.createElement(isCurrent ? "span" : "a");
    node.className = isCurrent ? "crumb-current" : "crumb-item";
    if (isRoot) node.classList.add("crumb-root");
    node.title = isRoot ? (displayName === "/" ? "Root (/)" : `${displayName} (/)`) : crumb.path;
    if (isCurrent) {
        node.setAttribute("aria-current", "page");
    } else {
        node.href = crumb.href || encodePathSegments(crumb.path);
        if (!onNavigate) {
            node.dataset.dropDir = crumb.path;
            const did = (state.breadcrumbDirIds && state.breadcrumbDirIds[crumb.path]) || "";
            if (did) node.dataset.dropDirId = did;
        }
        node.addEventListener("click", (ev) => {
            ev.preventDefault();
            ev.stopPropagation();
            closeCrumbMenu();
            if (onNavigate) onNavigate(crumb.path);
            else loadDirectory(crumb.path, { pushHistory: true });
        });
    }
    if (isRoot) {
        node.appendChild(
            createSvgIcon(
                "0 0 16 16",
                "crumb-root-icon",
                "M2.25 7.25L8 2.5l5.75 4.75M4 6.5v6.25a.75.75 0 0 0 .75.75h6.5a.75.75 0 0 0 .75-.75V6.5",
            )
        );
    }
    const label = document.createElement("span");
    label.className = "crumb-label";
    label.textContent = displayName;
    node.appendChild(label);
    return node;
}

function renderBreadcrumbs(collapsedCount) {
    const crumbs = state.breadcrumbs;
    el.breadcrumbs.innerHTML = "";
    if (!crumbs.length) return;

    el.breadcrumbs.appendChild(
        buildCrumbNode(crumbs[0], { isRoot: true, isCurrent: crumbs.length === 1 })
    );
    if (crumbs.length === 1) return;

    let startIdx = 1;
    if (collapsedCount > 0) {
        const hidden = crumbs.slice(1, 1 + collapsedCount);
        el.breadcrumbs.appendChild(createCrumbSep());
        const moreBtn = document.createElement("button");
        moreBtn.type = "button";
        moreBtn.className = "crumb-ellipsis";
        moreBtn.textContent = "\u00b7\u00b7\u00b7";
        moreBtn.setAttribute("aria-haspopup", "menu");
        moreBtn.setAttribute("aria-expanded", "false");
        moreBtn.setAttribute("aria-label", "Show hidden parent folders");
        moreBtn.title = `Show ${hidden.length} hidden parent folder${hidden.length === 1 ? "" : "s"}`;
        moreBtn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            openCrumbMenu(hidden, moreBtn);
        });
        el.breadcrumbs.appendChild(moreBtn);
        startIdx = 1 + collapsedCount;
    }

    for (let idx = startIdx; idx < crumbs.length; idx += 1) {
        el.breadcrumbs.appendChild(createCrumbSep());
        el.breadcrumbs.appendChild(
            buildCrumbNode(crumbs[idx], { isRoot: false, isCurrent: idx === crumbs.length - 1 })
        );
    }
}

function fitBreadcrumbs() {
    const crumbs = state.breadcrumbs;
    el.breadcrumbs.classList.remove("is-tight");
    if (!crumbs.length) {
        el.breadcrumbs.innerHTML = "";
        return;
    }
    const maxCollapse = Math.max(0, crumbs.length - 2);
    let collapsed = 0;
    renderBreadcrumbs(0);
    while (el.breadcrumbs.scrollWidth > el.breadcrumbs.clientWidth + 1 && collapsed < maxCollapse) {
        collapsed += 1;
        renderBreadcrumbs(collapsed);
    }
    if (el.breadcrumbs.scrollWidth > el.breadcrumbs.clientWidth + 1) {
        el.breadcrumbs.classList.add("is-tight");
    }
}

function normalizeInputPath(raw) {
    let p = String(raw || "").trim().replace(/\\/g, "/");
    if (!p) return "/";
    if (!p.startsWith("/")) p = "/" + p;
    p = p.replace(/\/+/g, "/");
    if (p.length > 1 && p.endsWith("/")) p = p.slice(0, -1);
    return p;
}

function enterPathEditMode() {
    if (state.pathEditing || !el.pathEditForm || !el.pathEditInput) return;
    _closeAllDropdowns?.();
    state.pathEditing = true;
    if (el.addressBar) el.addressBar.classList.add("is-editing");
    el.breadcrumbs.hidden = true;
    el.pathEditForm.hidden = false;
    el.pathEditInput.value = state.currentPath || "/";
    el.pathEditInput.focus();
    el.pathEditInput.select();
}

function exitPathEditMode() {
    if (!state.pathEditing) return;
    state.pathEditing = false;
    if (el.addressBar) el.addressBar.classList.remove("is-editing");
    if (el.pathEditForm) el.pathEditForm.hidden = true;
    el.breadcrumbs.hidden = false;
    fitBreadcrumbs();
}


