import assert from "node:assert/strict";
import { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";

const require = createRequire(import.meta.url);
const { createMainWindowOptions, resolveUiTarget } = require("../main.js");

test("resolveUiTarget prefers devUrl, then built dist, then fallback index, then gateway", () => {
  assert.deepEqual(
    resolveUiTarget({ devUrl: "http://127.0.0.1:5173", existsSync: () => true }),
    { type: "url", target: "http://127.0.0.1:5173" },
  );

  const dist = path.join("clients", "web", "dist", "index.html");
  const fallback = path.join("clients", "web", "index.html");

  assert.deepEqual(
    resolveUiTarget({
      devUrl: "",
      webDistPath: dist,
      webIndexPath: fallback,
      existsSync: (p) => p === dist,
    }),
    { type: "file", target: dist },
  );

  assert.deepEqual(
    resolveUiTarget({
      devUrl: "",
      webDistPath: dist,
      webIndexPath: fallback,
      existsSync: (p) => p === fallback,
    }),
    { type: "file", target: fallback },
  );

  assert.deepEqual(
    resolveUiTarget({
      devUrl: "",
      gatewayUrl: "http://127.0.0.1:8000",
      existsSync: () => false,
    }),
    { type: "url", target: "http://127.0.0.1:8000" },
  );
});

test("createMainWindowOptions enforces secure Electron webPreferences", () => {
  const opts = createMainWindowOptions({ preloadPath: "/tmp/preload.js" });
  assert.equal(opts.webPreferences.contextIsolation, true);
  assert.equal(opts.webPreferences.nodeIntegration, false);
  assert.equal(opts.webPreferences.sandbox, true);
  assert.equal(opts.webPreferences.preload, "/tmp/preload.js");
});
