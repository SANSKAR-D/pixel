import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { createRequire } from "node:module";
import test from "node:test";

const require = createRequire(import.meta.url);
const { SidecarManager } = require("../sidecar.js");
const { showApprovalNotification } = require("../main.js");

test("SidecarManager injects per-launch token, restarts up to 10/10 times, and stops cleanly", async () => {
  const spawned = [];
  const states = [];

  function fakeSpawn(cmd, args, opts) {
    const child = new EventEmitter();
    child.killed = false;
    child.kill = () => {
      child.killed = true;
      child.emit("exit", 0);
    };
    spawned.push({ cmd, args, opts, child });
    return child;
  }

  const mgr = new SidecarManager({
    spawnFn: fakeSpawn,
    maxRestarts: 10,
    restartDelayMs: 5,
    onStateChange: (s) => states.push(s),
  });

  assert.ok(mgr.token.length >= 32);
  mgr.start();
  assert.equal(spawned.length, 1);
  assert.equal(spawned[0].opts.env.PIXEL_LOCAL_TOKEN, mgr.token);

  // Simulate 10 unexpected crashes -> restarts 10/10 times.
  for (let i = 0; i < 10; i += 1) {
    spawned[spawned.length - 1].child.emit("exit", 1);
    await new Promise((r) => setTimeout(r, 15));
  }
  assert.equal(spawned.length, 11);
  assert.equal(mgr.restarts, 10);

  mgr.stop();
  assert.equal(states[states.length - 1], "stopped");
});

test("showApprovalNotification emits approve/deny decisions", () => {
  const decisions = [];

  class FakeNotification extends EventEmitter {
    static isSupported() {
      return true;
    }
    constructor(opts) {
      super();
      this.opts = opts;
      this.shown = false;
    }
    show() {
      this.shown = true;
    }
  }

  const note = showApprovalNotification(
    FakeNotification,
    { request_id: "apr-9", tool_name: "shell_exec", args: { command: "ls" }, tier: "T2" },
    (d) => decisions.push(d),
  );
  assert.equal(note.shown, true);
  note.emit("action", {}, 0);
  note.emit("action", {}, 1);
  assert.deepEqual(decisions, [
    { request_id: "apr-9", decision: "approve" },
    { request_id: "apr-9", decision: "deny" },
  ]);
});
