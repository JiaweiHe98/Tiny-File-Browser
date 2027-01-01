// ---- WebSocket Live Sync, Drag & Drop Coordinator, Theme & Boot ----

let activeWs = null;
let reconnectTimer = null;
let wsConnectedOnce = false;
let wsIsLive = false;

function syncStatusBadge() {
    const label = el.syncStatus.querySelector(".sync-label");
    if (!wsIsLive) {
        el.syncStatus.classList.remove("live", "uncertain");
        el.syncStatus.classList.add("offline");
        el.syncStatus.title = "Live sync offline (click to refresh)";
        if (label) label.textContent = "Offline";
        return;
    }
    if (state.wsReconciling) {
        el.syncStatus.classList.remove("offline", "live");
        el.syncStatus.classList.add("uncertain");
        el.syncStatus.title = "Reconciling folder after reconnect...";
        if (label) label.textContent = "Syncing...";
        return;
    }
    if (state.watchFreshness === "uncertain") {
        el.syncStatus.classList.remove("offline", "live");
        el.syncStatus.classList.add("uncertain");
        el.syncStatus.title = "Auto-refresh paused for large folder (>2,000 items) \u2014 click to refresh";
        if (label) label.textContent = "Manual";
        return;
    }
    el.syncStatus.classList.remove("offline", "uncertain");
    el.syncStatus.classList.add("live");
    el.syncStatus.title = "Live sync connected";
    if (label) label.textContent = "Live";
}

function setSyncLive(isLive) {
    wsIsLive = Boolean(isLive);
    syncStatusBadge();
}

function sendWatch(path) {
    if (activeWs && activeWs.readyState === WebSocket.OPEN) {
        try {
            activeWs.send(JSON.stringify({ type: "watch", path: path || "/", report_status: true }));
        } catch (_) {}
    }
}

function connectWebSocket() {
    if (!("WebSocket" in window)) return;
    const scheme = window.location.protocol === "https:" ? "wss" : "ws";
    const sock = new WebSocket(scheme + "://" + window.location.host + "/_tfb/ws");
    activeWs = sock;
    sock.addEventListener("open", () => {
        if (reconnectTimer) {
            clearTimeout(reconnectTimer);
            reconnectTimer = null;
        }
        if (wsConnectedOnce) {
            state.wsReconciling = true;
            setSyncLive(true);
            sendWatch(state.currentPath);
            _onWsReconnect?.();
        } else {
            wsConnectedOnce = true;
            setSyncLive(true);
            sendWatch(state.currentPath);
        }
    });
    sock.addEventListener("message", (ev) => {
        let msg = {};
        try { msg = JSON.parse(ev.data || "{}"); } catch (_) { return; }
        if (msg.type === "hello") {
            state.watchBackend = msg.watch_backend || "";
        } else if (msg.type === "watch_status") {
            if (!msg.path || msg.path === state.currentPath) {
                state.watchFreshness = msg.freshness === "uncertain" ? "uncertain" : "live";
                syncStatusBadge();
                _onWsStatus?.(msg);
            }
        } else if (msg.type === "changed") {
            _onWsChanged?.(msg);
        }
    });
    const schedule = () => {
        if (sock._closedHandled) return;
        sock._closedHandled = true;
        if (activeWs === sock) activeWs = null;
        state.wsReconciling = false;
        setSyncLive(false);
        if (!reconnectTimer) {
            reconnectTimer = setTimeout(() => {
                reconnectTimer = null;
                connectWebSocket();
            }, 1500);
        }
    };
    sock.addEventListener("close", schedule);
    sock.addEventListener("error", schedule);
}

