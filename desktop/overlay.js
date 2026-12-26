const path = require("node:path");
const http = require("node:http");
const { app, BrowserWindow, ipcMain, screen } = require("electron");
const { SidecarManager } = require("./sidecar");

const OVERLAY_PORT = Number(process.env.PIXEL_OVERLAY_PORT || "8010");
const OVERLAY_URL = `http://127.0.0.1:${OVERLAY_PORT}`;

function waitForOverlay(url, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolve, reject) => {
    function ping() {
      http
        .get(url, (res) => {
          res.resume();
          resolve();
        })
        .on("error", () => {
          if (Date.now() > deadline) return reject(new Error("Overlay timed out"));
          setTimeout(ping, 250);
        });
    }
    ping();
  });
}

app.whenReady().then(async () => {
  const repoRoot = path.resolve(__dirname, "..");
  const sidecar = new SidecarManager({
    repoRoot,
    args: ["-m", "pixel.voice.overlay"],
    gatewayUrl: OVERLAY_URL,
  });
  sidecar.start();

  const { workArea } = screen.getPrimaryDisplay();
  const w = 340;
  const x = Math.round(workArea.x + (workArea.width - w) / 2);
  const y = workArea.y;
  const win = new BrowserWindow({
    width: w,
    height: 40,
    minWidth: 280,
    minHeight: 38,
    useContentSize: true,
    x,
    y,
    frame: false,
    transparent: true,
    alwaysOnTop: true,
    resizable: false,
    skipTaskbar: false,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      preload: path.join(__dirname, "overlay_preload.js"),
    },
  });

  ipcMain.on("overlay:open", (_ev, open) => {
    win.setBounds({ x, y, width: w, height: open ? 260 : 40 });
  });

  await waitForOverlay(OVERLAY_URL).catch(() => {});
  await win.loadURL(OVERLAY_URL);
  win.on("closed", () => sidecar.stop());
  app.on("before-quit", () => sidecar.stop());
});
