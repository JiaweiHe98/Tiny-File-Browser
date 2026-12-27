// ---- WebSocket Live Sync, Drag & Drop Coordinator, Theme & Boot ----

let activeWs = null;
let reconnectTimer = null;

function setSyncLive(isLive) {
    el.syncStatus.classList.toggle("live", isLive);
    el.syncStatus.classList.toggle("offline", !isLive);
    el.syncStatus.title = isLive ? "Live sync connected" : "Live sync offline";
    const label = el.syncStatus.querySelector(".sync-label");
    if (label) label.textContent = isLive ? "Live" : "Offline";
}

function sendWatch(path) {
    if (activeWs && activeWs.readyState === WebSocket.OPEN) {
        try {
            activeWs.send(JSON.stringify({ type: "watch", path: path || "/" }));
        } catch (_) {}
    }
}

function connectWebSocket() {
    if (!("WebSocket" in window)) return;
    const scheme = window.location.protocol === "https:" ? "wss" : "ws";
    const sock = new WebSocket(scheme + "://" + window.location.host + "/_tfb/ws");
    activeWs = sock;
    sock.addEventListener("open", () => {
        setSyncLive(true);
        if (reconnectTimer) {
            clearTimeout(reconnectTimer);
            reconnectTimer = null;
        }
        sendWatch(state.currentPath);
    });
    sock.addEventListener("message", (ev) => {
        let msg = {};
        try { msg = JSON.parse(ev.data || "{}"); } catch (_) { return; }
        if (msg.type === "changed") _onWsChanged?.(msg);
    });
    const schedule = () => {
        if (activeWs === sock) activeWs = null;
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

