// node --test tools/playwright/   — browser resolution for every OS, without needing that OS.
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

import { plan, playwrightChromium } from "./mcp-launch.mjs";

function fakeBrowser(root, ...parts) {
  const dir = join(root, ...parts.slice(0, -1));
  mkdirSync(dir, { recursive: true });
  writeFileSync(join(dir, parts.at(-1)), "");
  return join(root, ...parts);
}

test("Windows: Playwright Chromium in %LOCALAPPDATA%\\ms-playwright, newest revision wins", () => {
  const local = mkdtempSync(join(tmpdir(), "axar-win-"));
  fakeBrowser(local, "ms-playwright", "chromium-1100", "chrome-win", "chrome.exe");
  const newest = fakeBrowser(local, "ms-playwright", "chromium-1243", "chrome-win64", "chrome.exe");
  assert.equal(playwrightChromium({ LOCALAPPDATA: local }, "win32"), newest);
  const p = plan({ LOCALAPPDATA: local }, "win32", undefined);
  assert.equal(p.command, "npx.cmd");
  assert.equal(p.args[p.args.indexOf("--executable-path") + 1], newest);
  assert.equal(p.headless, false);                       // a desktop has a display
  assert.ok(!p.args.includes("--no-sandbox"));
});

test("Ubuntu: ~/.cache/ms-playwright via XDG_CACHE_HOME; headless without a display", () => {
  const cache = mkdtempSync(join(tmpdir(), "axar-linux-"));
  const exe = fakeBrowser(cache, "ms-playwright", "chromium-1243", "chrome-linux64", "chrome");
  const p = plan({ XDG_CACHE_HOME: cache }, "linux", 1000);
  assert.equal(p.browser, exe);
  assert.equal(p.headless, true);
  assert.ok(!p.args.includes("--no-sandbox"));
  assert.equal(plan({ XDG_CACHE_HOME: cache, DISPLAY: ":0" }, "linux", 1000).headless, false);
});

test("cloud container: PLAYWRIGHT_BROWSERS_PATH first, root gets --no-sandbox", () => {
  const shared = mkdtempSync(join(tmpdir(), "axar-cloud-"));
  const exe = fakeBrowser(shared, "chromium-1243", "chrome-linux64", "chrome");
  const p = plan({ PLAYWRIGHT_BROWSERS_PATH: shared }, "linux", 0);
  assert.equal(p.browser, exe);
  assert.ok(p.args.includes("--no-sandbox") && p.args.includes("--headless"));
});

test("explicit override wins, a missing override is an error, forced modes work", () => {
  const d = mkdtempSync(join(tmpdir(), "axar-x-"));
  const exe = fakeBrowser(d, "my-chrome");
  assert.equal(plan({ AXAR_BROWSER_EXECUTABLE: exe }, "linux", 1000).source, "AXAR_BROWSER_EXECUTABLE");
  assert.throws(() => plan({ AXAR_BROWSER_EXECUTABLE: join(d, "nope") }, "linux", 1000));
  assert.equal(plan({ AXAR_BROWSER_EXECUTABLE: exe, AXAR_MCP_HEADLESS: "1" }, "win32").headless, true);
  const o = plan({ AXAR_BROWSER_EXECUTABLE: exe, AXAR_MCP_ALLOWED_ORIGINS: "http://127.0.0.1:8000" }, "linux", 1000);
  assert.equal(o.args[o.args.indexOf("--allowed-origins") + 1], "http://127.0.0.1:8000");
});

test("nothing installed: no executable path, Playwright's own default", () => {
  const p = plan({ XDG_CACHE_HOME: mkdtempSync(join(tmpdir(), "axar-empty-")) }, "linux", 1000);
  if (p.browser === null) assert.ok(!p.args.includes("--executable-path"));   // a system Chrome may exist
});
