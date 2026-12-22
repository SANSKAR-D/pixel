const crypto = require("node:crypto");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

function resolveSidecarCommand(repoRoot) {
  const winPy = path.join(repoRoot, ".venv", "Scripts", "python.exe");
  if (fs.existsSync(winPy)) {
    return { command: winPy, args: ["-m", "pixel.gateway.app"] };
  }
  const unixPy = path.join(repoRoot, ".venv", "bin", "python");
  if (fs.existsSync(unixPy)) {
    return { command: unixPy, args: ["-m", "pixel.gateway.app"] };
  }
  return {
    command: "uv",
    args: ["run", "--offline", "--no-sync", "python", "-m", "pixel.gateway.app"],
  };
}

class SidecarManager {
  constructor({
    repoRoot = path.resolve(__dirname, ".."),
    port = 8000,
    host = "127.0.0.1",
    command = null,
    args = null,
    spawnFn = spawn,
    maxRestarts = 10,
    restartDelayMs = 500,
    onStateChange = () => {},
  } = {}) {
    const resolved = resolveSidecarCommand(repoRoot);
    this.repoRoot = repoRoot;
    this.port = port;
    this.host = host;
    this.command = command || resolved.command;
    this.args = args || resolved.args;
    this.spawnFn = spawnFn;
    this.maxRestarts = maxRestarts;
    this.restartDelayMs = restartDelayMs;
    this.onStateChange = onStateChange;

    this.token = crypto.randomBytes(24).toString("hex");
    this.child = null;
    this.restarts = 0;
    this._stopping = false;
    this._restartTimer = null;
  }

  get gatewayUrl() {
    return `http://${this.host}:${this.port}`;
  }

  start() {
    if (this.child || this._stopping) {
      return;
    }
    const env = {
      ...process.env,
      PYTHONUNBUFFERED: "1",
      PIXEL_LOCAL_TOKEN: this.token,
      PIXEL_GATEWAY_PORT: String(this.port),
    };
    this.child = this.spawnFn(this.command, this.args, {
      cwd: this.repoRoot,
      env,
      stdio: ["ignore", "pipe", "pipe"],
    });
    if (this.child.stdout) {
      this.child.stdout.on("data", (d) => process.stdout.write(`[sidecar] ${d}`));
    }
    if (this.child.stderr) {
      this.child.stderr.on("data", (d) => process.stderr.write(`[sidecar] ${d}`));
    }
    this.onStateChange("running");

    this.child.on("exit", () => {
      this.child = null;
      if (this._stopping) {
        this.onStateChange("stopped");
        return;
      }
      if (this.restarts < this.maxRestarts) {
        this.restarts += 1;
        this.onStateChange("restarting");
        this._restartTimer = setTimeout(() => {
          this._restartTimer = null;
          this.start();
        }, this.restartDelayMs);
      } else {
        this.onStateChange("failed");
      }
    });
  }

  restart() {
    this.restarts = 0;
    if (this.child) {
      this.child.kill("SIGTERM");
    } else {
      this.start();
    }
  }

  stop() {
    this._stopping = true;
    if (this._restartTimer) {
      clearTimeout(this._restartTimer);
      this._restartTimer = null;
    }
    if (this.child) {
      try {
        this.child.kill("SIGTERM");
      } catch {
        // Ignore already-exited child.
      }
      this.child = null;
    }
    this.onStateChange("stopped");
  }
}

module.exports = { SidecarManager };
