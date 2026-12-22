const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("pixelDesktop", {
  platform: process.platform,
  getGatewayUrl: () => ipcRenderer.invoke("pixel:get-gateway-url"),
  getLocalToken: () => ipcRenderer.invoke("pixel:get-local-token"),
  notifyApproval: (req) => ipcRenderer.invoke("pixel:notify-approval", req),
  onPttToggle: (cb) => {
    const handler = () => cb();
    ipcRenderer.on("pixel:ptt-toggle", handler);
    return () => ipcRenderer.removeListener("pixel:ptt-toggle", handler);
  },
  onApprovalDecision: (cb) => {
    const handler = (_ev, payload) => cb(payload);
    ipcRenderer.on("pixel:approval-decision", handler);
    return () => ipcRenderer.removeListener("pixel:approval-decision", handler);
  },
});
