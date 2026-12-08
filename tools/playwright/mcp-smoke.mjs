#!/usr/bin/env node
// Proves that the Playwright MCP server, started exactly as the agents start it
// (tools/playwright/mcp-launch.mjs), really drives a browser on this machine:
// open a page, use a menu, press buttons, fill and submit a form, take a screenshot.
//
//   node tools/playwright/mcp-smoke.mjs        # exit 0 = every step passed
//
// Same command on Windows, Ubuntu, macOS and the Claude cloud container. It serves its own
// fixture page on 127.0.0.1, so no outside network is needed except npm for the MCP package.

import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { readFileSync, statSync, mkdirSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, "..", "..");
const OUT = join(ROOT, ".playwright-mcp");
mkdirSync(OUT, { recursive: true });
const page = readFileSync(join(HERE, "fixture", "demo-app.html"));
const http = createServer((_q, r) => { r.writeHead(200, { "content-type": "text/html; charset=utf-8" }); r.end(page); });
await new Promise((ok) => http.listen(0, "127.0.0.1", ok));
const url = `http://127.0.0.1:${http.address().port}/`;

const child = spawn(process.execPath, [join(HERE, "mcp-launch.mjs")], { stdio: ["pipe", "pipe", "inherit"] });
let buf = "", nextId = 1;
const waiting = new Map();
child.stdout.on("data", (d) => {
  buf += d;
  let i;
  while ((i = buf.indexOf("\n")) >= 0) {
    const line = buf.slice(0, i).trim(); buf = buf.slice(i + 1);
    if (!line) continue;
    const msg = JSON.parse(line);
    if (msg.id && waiting.has(msg.id)) { waiting.get(msg.id)(msg); waiting.delete(msg.id); }
  }
});
function rpc(method, params, ms = 120000) {
  const id = nextId++;
  child.stdin.write(JSON.stringify({ jsonrpc: "2.0", id, method, params }) + "\n");
  return new Promise((ok, no) => {
    const t = setTimeout(() => no(new Error(`${method}: no answer in ${ms} ms`)), ms);
    waiting.set(id, (m) => { clearTimeout(t); m.error ? no(new Error(`${method}: ${JSON.stringify(m.error)}`)) : ok(m.result); });
  });
}
const text = (res) => (res.content || []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
// Newer servers write the page snapshot to a file and link it ("[Snapshot](path)"); older ones inline it.
// Either way the returned text is: the tool's answer + the current accessibility snapshot.
async function tool(name, args) {
  const r = await rpc("tools/call", { name, arguments: args });
  if (r.isError) throw new Error(`${name}: ${text(r)}`);
  let out = text(r);
  const link = out.match(/\[Snapshot\]\(([^)]+\.ya?ml)\)/);
  if (link) out += "\n" + readFileSync(resolve(ROOT, link[1]), "utf8");
  return out;
}
// Accessibility snapshot lines look like:  - button "Seaded" [ref=e7]
function ref(snapshot, role, name) {
  const re = new RegExp(`${role} "${name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}"[^\\n]*\\[ref=(e\\d+)\\]`);
  const m = snapshot.match(re);
  if (!m) throw new Error(`no ${role} "${name}" in snapshot:\n${snapshot}`);
  return m[1];
}

let REF = "ref";
const results = [];
async function step(name, fn) {
  const t0 = Date.now();
  try { const note = await fn(); results.push({ step: name, ok: true, ms: Date.now() - t0, note }); console.log(`PASS ${name}${note ? ` — ${note}` : ""}`); }
  catch (e) { results.push({ step: name, ok: false, ms: Date.now() - t0, error: e.message }); console.log(`FAIL ${name} — ${e.message}`); throw e; }
}

let exit = 0;
try {
  let snap;
  await step("initialize MCP", async () => {
    const r = await rpc("initialize", { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "axar-mcp-smoke", version: "1" } });
    child.stdin.write(JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }) + "\n");
    return `${r.serverInfo?.name} ${r.serverInfo?.version}`;
  });
  await step("list tools", async () => {
    const tools = (await rpc("tools/list", {})).tools;
    const names = tools.map((t) => t.name);
    // The element argument was renamed ref -> target in newer servers; use whichever this one has.
    REF = tools.find((t) => t.name === "browser_click")?.inputSchema?.properties?.target ? "target" : "ref";
    for (const n of ["browser_navigate", "browser_click", "browser_type", "browser_select_option", "browser_take_screenshot", "browser_snapshot"])
      if (!names.includes(n)) throw new Error(`missing tool ${n}`);
    return `${names.length} tools`;
  });
  await step("open web page", async () => {
    snap = await tool("browser_navigate", { url });
    if (!snap.includes("Proovirakendus")) throw new Error(`page title not in snapshot:\n${snap}`);
    return url;
  });
  await step("navigate menu (Tooted)", async () => {
    snap = await tool("browser_click", { element: "Tooted menu button", [REF]: ref(snap, "button", "Tooted") });
    if (!/heading "Tooted"/.test(snap)) throw new Error("products screen did not open");
    return "products table visible";
  });
  await step("press button (Seaded)", async () => {
    snap = await tool("browser_click", { element: "Seaded menu button", [REF]: ref(snap, "button", "Seaded") });
    if (!/heading "Seaded"/.test(snap)) throw new Error("settings screen did not open");
  });
  await step("fill form", async () => {
    await tool("browser_type", { element: "Poe nimi", [REF]: ref(snap, "textbox", "Poe nimi"), text: "AXAR Kohvik" });
    snap = await tool("browser_select_option", { element: "Käibemaks", [REF]: ref(snap, "combobox", "Käibemaks"), values: ["24"] });
    snap = await tool("browser_click", { element: "offline checkbox", [REF]: ref(snap, "checkbox", "Luba võrguühenduseta müük") });
    snap = await tool("browser_click", { element: "Salvesta", [REF]: ref(snap, "button", "Salvesta") });
    const want = "Salvestatud: AXAR Kohvik, käibemaks 24 %, offline jah";
    if (!snap.includes(want)) throw new Error(`expected "${want}"`);
    return want;
  });
  await step("take screenshot", async () => {
    // Relative names resolve against the workspace root (new servers) or the output dir (old ones).
    await tool("browser_take_screenshot", { filename: ".playwright-mcp/axar-mcp-smoke.png", fullPage: true });
    const file = [join(OUT, "axar-mcp-smoke.png"), join(OUT, ".playwright-mcp", "axar-mcp-smoke.png")].find((f) => { try { return statSync(f).isFile(); } catch { return false; } });
    if (!file) throw new Error("screenshot file not written");
    const size = statSync(file).size;
    if (size < 1000) throw new Error(`screenshot too small: ${size} bytes`);
    return `${file} (${size} bytes)`;
  });
  await tool("browser_close", {}).catch(() => {});
} catch { exit = 1; }

console.log(JSON.stringify({ platform: process.platform, node: process.version, passed: results.filter((r) => r.ok).length, failed: results.filter((r) => !r.ok).length }));
child.kill(); http.close();
process.exit(exit);
