const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("overlayWin", {
  setOpen: (open) => ipcRenderer.send("overlay:open", Boolean(open)),
});
