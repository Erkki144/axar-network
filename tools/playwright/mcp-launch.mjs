#!/usr/bin/env node
// AXAR Playwright MCP launcher — one entry for Claude Code, Codex, Gemini CLI and people,
// on Windows, Ubuntu, macOS and the Claude cloud container.
//
//   node tools/playwright/mcp-launch.mjs            # stdio MCP server (what .mcp.json runs)
//   node tools/playwright/mcp-launch.mjs --doctor   # print what it would run and why, then exit
//
// No machine-specific path lives in the shared config. The browser is resolved at start:
//   1. AXAR_BROWSER_EXECUTABLE (explicit override, any OS)
//   2. a Playwright-managed Chromium in PLAYWRIGHT_BROWSERS_PATH or the OS default cache
//      (Linux ~/.cache/ms-playwright, Windows %LOCALAPPDATA%\ms-playwright, macOS ~/Library/Caches/ms-playwright)
//   3. an installed Google Chrome / Chromium / Microsoft Edge in the usual places
//   4. otherwise Playwright's own default (then run: npx playwright install chromium)
// Headless when there is no display (Linux without DISPLAY/WAYLAND_DISPLAY) or AXAR_MCP_HEADLESS=1;
// AXAR_MCP_HEADED=1 forces a visible window. --no-sandbox only when running as root (containers).
// Screenshots and traces go to <repo>/.playwright-mcp (git-ignored).

import { spawn } from "node:child_process";
import { existsSync, readdirSync, statSync } from "node:fs";
import { homedir, platform } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

export const MCP_VERSION = process.env.AXAR_PLAYWRIGHT_MCP_VERSION || "0.0.86";
const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");

const isFile = (p) => { try { return statSync(p).isFile(); } catch { return false; } };

function cacheDirs(env, os) {
  const dirs = [];
  if (env.PLAYWRIGHT_BROWSERS_PATH && env.PLAYWRIGHT_BROWSERS_PATH !== "0") dirs.push(env.PLAYWRIGHT_BROWSERS_PATH);
  if (os === "win32") dirs.push(join(env.LOCALAPPDATA || join(homedir(), "AppData", "Local"), "ms-playwright"));
  else if (os === "darwin") dirs.push(join(homedir(), "Library", "Caches", "ms-playwright"));
  else dirs.push(join(env.XDG_CACHE_HOME || join(homedir(), ".cache"), "ms-playwright"));
  return dirs;
}

const INSIDE = {
  linux: [["chrome-linux64", "chrome"], ["chrome-linux", "chrome"]],
  win32: [["chrome-win64", "chrome.exe"], ["chrome-win", "chrome.exe"]],
  darwin: [["chrome-mac-arm64", "Google Chrome for Testing.app", "Contents", "MacOS", "Google Chrome for Testing"],
           ["chrome-mac-x64", "Google Chrome for Testing.app", "Contents", "MacOS", "Google Chrome for Testing"],
           ["chrome-mac", "Chromium.app", "Contents", "MacOS", "Chromium"]],
};

export function playwrightChromium(env = process.env, os = platform()) {
  for (const dir of cacheDirs(env, os)) {
    let names = [];
    try { names = readdirSync(dir); } catch { continue; }
    const revs = names.filter((n) => /^chromium-\d+$/.test(n))
      .sort((a, b) => Number(b.split("-")[1]) - Number(a.split("-")[1]));   // newest first
    for (const rev of revs) {
      for (const parts of INSIDE[os] || INSIDE.linux) {
        const p = join(dir, rev, ...parts);
        if (isFile(p)) return p;
      }
    }
  }
  return null;
}

export function systemBrowser(env = process.env, os = platform()) {
  const c = [];
  if (os === "win32") {
    for (const base of [env.PROGRAMFILES, env["PROGRAMFILES(X86)"], env.LOCALAPPDATA].filter(Boolean)) {
      c.push(join(base, "Google", "Chrome", "Application", "chrome.exe"));
      c.push(join(base, "Microsoft", "Edge", "Application", "msedge.exe"));
    }
  } else if (os === "darwin") {
    c.push("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
           "/Applications/Chromium.app/Contents/MacOS/Chromium",
           "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge");
  } else {
    c.push("/usr/bin/google-chrome", "/usr/bin/google-chrome-stable", "/usr/bin/chromium",
           "/usr/bin/chromium-browser", "/snap/bin/chromium", "/usr/bin/microsoft-edge");
  }
  return c.find(isFile) || null;
}

export function plan(env = process.env, os = platform(), uid = process.getuid?.()) {
  let exe = null, source = "playwright default (run: npx playwright install chromium)";
  if (env.AXAR_BROWSER_EXECUTABLE) {
    if (!isFile(env.AXAR_BROWSER_EXECUTABLE)) throw new Error(`AXAR_BROWSER_EXECUTABLE not found: ${env.AXAR_BROWSER_EXECUTABLE}`);
    exe = env.AXAR_BROWSER_EXECUTABLE; source = "AXAR_BROWSER_EXECUTABLE";
  } else if ((exe = playwrightChromium(env, os))) source = "playwright-managed chromium";
  else if ((exe = systemBrowser(env, os))) source = "installed system browser";

  const noDisplay = os === "linux" && !env.DISPLAY && !env.WAYLAND_DISPLAY;
  const headless = env.AXAR_MCP_HEADED === "1" ? false : env.AXAR_MCP_HEADLESS === "1" || noDisplay;
  const args = ["-y", `@playwright/mcp@${MCP_VERSION}`, "--browser", "chromium",
                "--output-dir", join(ROOT, ".playwright-mcp")];
  if (exe) args.push("--executable-path", exe);
  if (headless) args.push("--headless");
  if (os !== "win32" && uid === 0) args.push("--no-sandbox");   // root in a Linux container
  if (env.AXAR_MCP_ALLOWED_ORIGINS) args.push("--allowed-origins", env.AXAR_MCP_ALLOWED_ORIGINS);
  return { command: os === "win32" ? "npx.cmd" : "npx", args, browser: exe, source, headless, os };
}

const isMain = process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) {
  const extra = process.argv.slice(2);
  let p;
  try { p = plan(); } catch (e) { console.error(`[axar-mcp] ${e.message}`); process.exit(2); }
  if (extra.includes("--doctor")) {
    console.log(JSON.stringify({ ...p, mcp_version: MCP_VERSION, root: ROOT }, null, 2));
    process.exit(0);
  }
  console.error(`[axar-mcp] ${p.os} · ${p.source}${p.browser ? ` · ${p.browser}` : ""} · headless=${p.headless}`);
  // shell:true on Windows only: npx is a .cmd there and cannot be spawned directly.
  // With a shell, Node joins arguments unquoted: quote them, or a path like C:\Users\Mari Maasikas breaks.
  const args = [...p.args, ...extra].map((a) => (p.os === "win32" && /[\s&()^]/.test(a) ? `"${a}"` : a));
  const child = spawn(p.command, args, { stdio: "inherit", cwd: ROOT, shell: p.os === "win32" });
  for (const sig of ["SIGINT", "SIGTERM"]) process.on(sig, () => child.kill(sig));
  child.on("exit", (code, sig) => process.exit(code ?? (sig ? 1 : 0)));
  child.on("error", (e) => { console.error(`[axar-mcp] cannot start npx: ${e.message}`); process.exit(127); });
}
