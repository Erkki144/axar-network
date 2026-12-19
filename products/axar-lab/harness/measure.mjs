// Measures the Base44 LAB till prototype the same way AXAR ONE was measured:
// trusted taps per scenario (PIN excluded, like the drawer opening on AXAR) and
// the AXAR ergonomics audit (tests_e2e/test_ergonomics.py AUDIT_JS, copied verbatim).
//   npm run build && node measure.mjs <outdir>
import { spawn } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(import.meta.url);
const pw = require('playwright'); // CI: npm i -g playwright + NODE_PATH=$(npm root -g)
const OUT = process.argv[2] || 'measure-out'; mkdirSync(OUT, { recursive: true });
const AUDIT_JS = `(name) => {
  const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && !e.closest('[hidden]'); };
  const desc = (e) => (e.id ? '#' + e.id : '') + (e.className && typeof e.className === 'string' ? '.' + e.className.split(' ').join('.') : '') + ' "' + ((e.textContent || e.value || e.placeholder || e.getAttribute('aria-label') || '').trim().slice(0, 30)) + '"';
  const out = { name, small: [], unlabeled: [], overflow: [], tiny_text: [] };
  for (const e of document.querySelectorAll('button, a[href], input:not([type=hidden]), select, textarea, summary, [role=tab]')) {
    if (!vis(e)) continue;
    const r = e.getBoundingClientRect();
    if (e.type !== 'checkbox' && e.type !== 'radio' && (r.height < 40 || r.width < 40)) out.small.push(desc(e) + \` \${Math.round(r.width)}x\${Math.round(r.height)}\`);
    if (['INPUT','SELECT','TEXTAREA'].includes(e.tagName)) {
      const lab = e.closest('label') || (e.id && document.querySelector(\`label[for="\${e.id}"]\`)) || e.getAttribute('aria-label') || e.getAttribute('aria-labelledby') || e.title;
      if (!lab) out.unlabeled.push(desc(e));
    }
    if (r.right > innerWidth + 1 || r.left < -1) out.overflow.push(desc(e) + \` right=\${Math.round(r.right)}\`);
  }
  if (document.documentElement.scrollWidth > innerWidth + 1) out.overflow.push(\`PAGE scrollWidth=\${document.documentElement.scrollWidth} > \${innerWidth}\`);
  for (const e of document.querySelectorAll('body *')) {
    if (!vis(e) || !e.childNodes.length || ![...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim())) continue;
    const fs = parseFloat(getComputedStyle(e).fontSize); if (fs < 12) out.tiny_text.push(desc(e) + \` \${fs}px\`);
  }
  out.tiny_text = out.tiny_text.slice(0, 8);
  return out;
}`;
const COUNT = "window.__clicks=0; if(!window.__hooked){window.__hooked=1; document.addEventListener('click', e => { if (e.isTrusted) window.__clicks++; }, true);}";

const srv = spawn('npx', ['vite', 'preview', '--host', '127.0.0.1', '--port', '4173', '--strictPort'], { stdio: 'ignore' });
const base = 'http://127.0.0.1:4173/';
let up = false;
for (let i = 0; i < 150 && !up; i++) { try { up = (await fetch(base)).ok; } catch { await new Promise((r) => setTimeout(r, 200)); } }
if (!up) { srv.kill(); throw new Error(`vite preview did not answer on ${base}`); }

const browser = await pw.chromium.launch();
const res = { scenarios: {}, audit: [] };
const fail = [];
async function page(w = 1024, h = 768) {
  const ctx = await browser.newContext({ viewport: { width: w, height: h } });
  const p = await ctx.newPage();
  p.on('pageerror', (e) => fail.push(String(e)));
  await p.goto(base);
  for (const k of ['1', '2', '3', '4']) await p.getByTestId(`pin-${k}`).click();
  await p.getByTestId('bill-title').waitFor();
  await p.evaluate(COUNT);
  return p;
}
const tap = (p, id) => p.getByTestId(id).click();
async function done(p, name) {
  res.scenarios[name] = { taps: await p.evaluate('window.__clicks'), typed_fields: 0 };
  await p.screenshot({ path: `${OUT}/lab-${name}.png` });
}
async function expectText(p, id, re) { const t = await p.getByTestId(id).innerText(); if (!re.test(t)) fail.push(`${id}: ${t} !~ ${re}`); }

// S1 counter sale, card
{ const p = await page();
  await tap(p, 'product-Cappuccino'); await tap(p, 'product-Kaneelisai');
  await expectText(p, 'bill-total', /6,40 €/);
  await tap(p, 'pay-card'); await expectText(p, 'toast', /Makstud/);
  await done(p, 's1_counter_card'); }

// S2 table, sent to kitchen, two guests pay separately by card
{ const p = await page();
  await tap(p, 'view-tables'); await tap(p, 'table-Laud 1');
  await tap(p, 'product-Cappuccino'); await tap(p, 'product-Cappuccino'); await tap(p, 'product-Kaneelisai');
  await tap(p, 'send'); await tap(p, 'split');
  await tap(p, 'assign-Cappuccino'); await tap(p, 'guest-card');
  await tap(p, 'guest-2'); await tap(p, 'assign-Cappuccino'); await tap(p, 'assign-Kaneelisai'); await tap(p, 'guest-card');
  await expectText(p, 'toast', /Külaline 2 makstud/);
  if (await p.getByRole('dialog').count()) fail.push('split dialog still open after the bill was settled');
  await expectText(p, 'bill-total', /0,00 €/);
  await done(p, 's2_table_two_guests'); }

// S3 note to kitchen on a table, then the kitchen marks the course ready
{ const p = await page();
  await tap(p, 'view-tables'); await tap(p, 'table-Laud 1');
  await p.getByRole('button', { name: 'Hommikusöök' }).click();
  await tap(p, 'product-Kaerahelbepuder');
  await p.getByRole('button', { name: 'Märkus: Kaerahelbepuder' }).click();
  await p.getByRole('button', { name: 'laktoosivaba' }).click();
  await tap(p, 'send');
  await done(p, 's3_note_to_kitchen');
  await tap(p, 'view-kitchen');
  const t = await p.getByTestId('ticket-1').innerText();
  if (!/laktoosivaba/.test(t)) fail.push('note not on the kitchen ticket');
  await tap(p, 'ready-1-1');
  if (await p.getByTestId('ticket-1').count()) fail.push('ticket still open after its only course was ready');
  await p.screenshot({ path: `${OUT}/lab-kitchen.png` }); }

// Ergonomics audit on every screen, phone and tablet
for (const [w, h, tag] of [[390, 844, 'phone'], [1024, 768, 'tablet']]) {
  const p = await page(w, h);
  res.audit.push(await p.evaluate(`(${AUDIT_JS})("${tag}-till-empty")`));
  await tap(p, 'product-Cappuccino'); await tap(p, 'product-Kaneelisai');
  res.audit.push(await p.evaluate(`(${AUDIT_JS})("${tag}-till-bill")`));
  await p.screenshot({ path: `${OUT}/lab-${tag}-till.png` });
  await tap(p, 'pay-cash'); res.audit.push(await p.evaluate(`(${AUDIT_JS})("${tag}-cash")`)); await p.getByRole('button', { name: 'Sulge' }).click();
  await tap(p, 'split'); res.audit.push(await p.evaluate(`(${AUDIT_JS})("${tag}-split")`)); await p.screenshot({ path: `${OUT}/lab-${tag}-split.png` }); await p.getByRole('button', { name: 'Sulge' }).click();
  await p.getByRole('button', { name: 'Märkus: Cappuccino' }).click(); res.audit.push(await p.evaluate(`(${AUDIT_JS})("${tag}-note")`)); await p.getByRole('button', { name: 'Sulge' }).click();
  await tap(p, 'view-tables'); res.audit.push(await p.evaluate(`(${AUDIT_JS})("${tag}-tables")`));
  await tap(p, 'view-kitchen'); res.audit.push(await p.evaluate(`(${AUDIT_JS})("${tag}-kitchen")`));
}
await browser.close(); srv.kill();
const issues = res.audit.reduce((n, a) => n + a.small.length + a.unlabeled.length + a.overflow.length + a.tiny_text.length, 0);
// Regression budget = the taps measured on 2026-12-19 (AXAR ONE main was 4 / 18 / 7).
const BUDGET = { s1_counter_card: 3, s2_table_two_guests: 13, s3_note_to_kitchen: 7 };
for (const [k, max] of Object.entries(BUDGET)) if (!(res.scenarios[k]?.taps <= max)) fail.push(`${k}: ${res.scenarios[k]?.taps} taps > budget ${max}`);
if (issues) fail.push(`ergonomics audit: ${issues} issue(s)`);
res.failures = fail;
writeFileSync(`${OUT}/lab.json`, JSON.stringify(res, null, 1));
console.log(JSON.stringify(res.scenarios), `audit issues: ${issues}`, `failures: ${fail.length}`, fail);
process.exit(fail.length ? 1 : 0);
