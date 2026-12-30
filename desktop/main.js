const fs = require("node:fs");
const path = require("node:path");
const { SidecarManager } = require("./sidecar");

const DEFAULT_GATEWAY_URL = "http://127.0.0.1:8000";
const DEFAULT_PTT_HOTKEY = "CommandOrControl+Shift+Space";

function resolveUiTarget({
  devUrl = process.env.PIXEL_UI_URL,
  gatewayUrl = process.env.PIXEL_GATEWAY_URL || DEFAULT_GATEWAY_URL,
  webDistPath = path.resolve(__dirname, "..", "clients", "web", "dist", "app.html"),
  webDistIndexPath = path.resolve(__dirname, "..", "clients", "web", "dist", "index.html"),
  webIndexPath = path.resolve(__dirname, "..", "clients", "web", "index.html"),
  existsSync = fs.existsSync,
} = {}) {
  if (devUrl) {
    return { type: "url", target: devUrl };
  }
  if (existsSync(webDistPath)) {
    return { type: "file", target: webDistPath };
  }
  if (existsSync(webDistIndexPath)) {
    return { type: "file", target: webDistIndexPath };
  }
  if (existsSync(webIndexPath)) {
    return { type: "file", target: webIndexPath };
  }
  return { type: "url", target: gatewayUrl };
}

function createMainWindowOptions({
  preloadPath = path.join(__dirname, "preload.js"),
  iconPath = path.join(__dirname, "icon.png"),
} = {}) {
  const opts = {
    width: 1100,
    height: 760,
    minWidth: 420,
    minHeight: 560,
    title: "Pixel",
    backgroundColor: "#111113",
    autoHideMenuBar: true,
    titleBarStyle: "hidden",
    titleBarOverlay: {
      color: "#111113",
      symbolColor: "#ececef",
      height: 34,
    },
    webPreferences: {
      preload: preloadPath,
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  };
  if (fs.existsSync(iconPath)) {
    opts.icon = iconPath;
  }
  return opts;
}

function formatApprovalBody(toolName, args = {}) {
  if (toolName === "browser_click") return `Click "${args.element || "page element"}"`;
  if (toolName === "browser_type") return `Type into "${args.element || "input field"}"`;
  if (toolName === "browser_fill_form") {
    const n = Array.isArray(args.fields) ? args.fields.length : "";
    return `Fill ${n} form field${n === 1 ? "" : "s"}`.trim();
  }
  if (toolName === "browser_press_key") return `Press key "${args.key || "key"}"`;
  if (toolName === "browser_select_option") return `Select option in "${args.element || "dropdown"}"`;
  if (toolName === "shell_exec") return `Run command: ${args.command || ""}`;
  if (toolName === "fs_delete") return `Delete file: ${args.path || ""}`;
  return `${toolName}: ${JSON.stringify(args)}`;
}

function showApprovalNotification(NotificationCtor, req, onDecision) {
  if (!NotificationCtor || !NotificationCtor.isSupported()) {
    return null;
  }
  const note = new NotificationCtor({
    title: `Pixel Approval (${req.tier || "T2"})`,
    body: formatApprovalBody(req.tool_name, req.args || {}).slice(0, 160),
    actions: [
      { type: "button", text: "Approve" },
      { type: "button", text: "Deny" },
    ],
  });
  note.on("action", (_ev, idx) => {
    onDecision({ request_id: req.request_id, decision: idx === 0 ? "approve" : "deny" });
  });
  note.on("click", () => {
    onDecision({ request_id: req.request_id, focus: true });
  });
  note.show();
  return note;
}

function startApp() {
  const {
    app,
    BrowserWindow,
    Menu,
    Notification,
    Tray,
    globalShortcut,
    ipcMain,
    nativeImage,
  } = require("electron");

  const sidecar = new SidecarManager({
    port: Number(process.env.PIXEL_GATEWAY_PORT || "8000"),
  });
  try {
    const os = require("node:os");
    const fs = require("node:fs");
    const tokenDir = path.join(os.homedir(), ".pixel");
    fs.mkdirSync(tokenDir, { recursive: true });
    fs.writeFileSync(path.join(tokenDir, "local_token"), sidecar.token, { mode: 0o600 });
  } catch {}
  const gatewayUrl = process.env.PIXEL_GATEWAY_URL || sidecar.gatewayUrl;
  const pttHotkey = process.env.PIXEL_PTT_HOTKEY || DEFAULT_PTT_HOTKEY;

  let mainWindow = null;
  let tray = null;

  function showMainWindow() {
    if (!mainWindow) {
      createWindow();
      return;
    }
    if (mainWindow.isMinimized()) {
      mainWindow.restore();
    }
    mainWindow.show();
    mainWindow.focus();
  }

  function createWindow() {
    Menu.setApplicationMenu(null);
    mainWindow = new BrowserWindow(createMainWindowOptions());
    mainWindow.setMenuBarVisibility(false);
    const ui = resolveUiTarget({ gatewayUrl });
    if (ui.type === "url") {
      mainWindow.loadURL(ui.target);
    } else {
      mainWindow.loadFile(ui.target);
    }
    mainWindow.on("closed", () => {
      mainWindow = null;
    });
  }

  function setupTray() {
    const iconPath = path.join(__dirname, "icon.png");
    const trayIcon = fs.existsSync(iconPath)
      ? nativeImage.createFromPath(iconPath).resize({ width: 16, height: 16 })
      : nativeImage.createEmpty();
    tray = new Tray(trayIcon);
    tray.setToolTip("Pixel Assistant");
    const loginItem = app.getLoginItemSettings ? app.getLoginItemSettings() : { openAtLogin: false };
    const menu = Menu.buildFromTemplate([
      { label: "Show Pixel", click: () => showMainWindow() },
      {
        label: "Push-to-Talk",
        click: () => {
          showMainWindow();
          if (mainWindow) {
            mainWindow.webContents.send("pixel:ptt-toggle");
          }
        },
      },
      {
        label: "Launch at Login",
        type: "checkbox",
        checked: Boolean(loginItem.openAtLogin),
        click: (item) => {
          if (app.setLoginItemSettings) {
            app.setLoginItemSettings({ openAtLogin: item.checked });
          }
        },
      },
      { label: "Restart Core", click: () => sidecar.restart() },
      { type: "separator" },
      {
        label: "Quit",
        click: () => {
          sidecar.stop();
          app.quit();
        },
      },
    ]);
    tray.setContextMenu(menu);
    tray.on("double-click", () => showMainWindow());
  }

  app.whenReady().then(() => {
    if (process.env.PIXEL_SKIP_SIDECAR !== "1") {
      sidecar.start();
    }

    ipcMain.handle("pixel:get-gateway-url", () => gatewayUrl);
    ipcMain.handle("pixel:get-local-token", () => sidecar.token);
    ipcMain.handle("pixel:notify-approval", (_ev, req) => {
      showApprovalNotification(Notification, req, (payload) => {
        if (payload.focus) {
          showMainWindow();
          return;
        }
        if (mainWindow) {
          mainWindow.webContents.send("pixel:approval-decision", payload);
        }
      });
      return true;
    });

    createWindow();
    setupTray();

    globalShortcut.register(pttHotkey, () => {
      showMainWindow();
      if (mainWindow) {
        mainWindow.webContents.send("pixel:ptt-toggle");
      }
    });

    app.on("activate", () => {
      if (BrowserWindow.getAllWindows().length === 0) {
        createWindow();
      }
    });
  });

  app.on("will-quit", () => {
    globalShortcut.unregisterAll();
    sidecar.stop();
  });

  app.on("window-all-closed", () => {
    if (process.platform !== "darwin") {
      app.quit();
    }
  });
}

if (typeof process.versions.electron === "string") {
  startApp();
}

module.exports = {
  DEFAULT_GATEWAY_URL,
  DEFAULT_PTT_HOTKEY,
  createMainWindowOptions,
  resolveUiTarget,
  showApprovalNotification,
};
