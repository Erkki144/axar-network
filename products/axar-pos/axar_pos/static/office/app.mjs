// AXAR ONE — office application (#76). Separate from the till: its own URL
// (/office/), its own login (password + TOTP, session kind "admin") and its
// own session token. The server refuses office tokens at the till and till
// tokens here (axar_pos/realms.py), so hiding buttons is never the protection.
//
// Session token: memory only. A reload or closing the tab ends the office
// session; nothing is shared with a till running in another tab.
import { setUpPrint } from './print.mjs';
import { said } from './office-words.mjs';
import { INVENTORY_TABS, createInventory, newKey } from './inventory.mjs';
import { createAddress } from './address.mjs';
import { createMenu } from './menu.mjs';
import { officeGroup } from './office-navigation.mjs';
import { createSearch } from './office-search.mjs';
import { createLive } from './office-live.mjs';
import { createOffice, forgetTab } from './office.mjs';
import { press } from './once.mjs';
import { createOwnPin } from './own-pin.mjs';
import { forgetLists } from './lists.mjs';
import { sayDays, setZone } from '../one/dates.mjs';

const TIMEOUT_MS = 15000;
const LS_TENANT = 'axar.office.tenant';                       // not secret: which company to sign in to
const DEMO_IDENTITY = { 'X-Tenant-ID': 'demo', 'X-Cashier-ID': 'kontor', 'X-Role': 'manager' };

const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
// What was done is said to everyone: read aloud, and shown for a moment at the edge of the window.
let saidTimer = 0;
const announce = (s) => { const box = $('announcer'); box.textContent = s; box.classList.toggle('shown', Boolean(s)); clearTimeout(saidTimer); saidTimer = setTimeout(() => box.classList.remove('shown'), 6000); };
let pressed = -Infinity;
for (const kind of ['click', 'keydown']) document.addEventListener(kind, () => { pressed = performance.now(); }, true);
/** The answer to a press must be seen: when it stands outside the window, the window moves to it, no further than needed. */
const bringInSight = (box) => requestAnimationFrame(() => {
  if (!box.isConnected || performance.now() - pressed > 10_000) return;
  const r = box.getBoundingClientRect(); if (r.height && (r.top < 0 || r.bottom > innerHeight - 72)) box.scrollIntoView({ block: 'center' });
});
// A form that is opened at the lower edge comes up as a whole, with its button, as far as it fits.
document.addEventListener('toggle', (e) => {
  const box = e.target; if (!(box instanceof HTMLDetailsElement) || !box.open || performance.now() - pressed > 1000) return;
  const r = box.getBoundingClientRect(); if (r.bottom > innerHeight && r.height < innerHeight - 90) box.scrollIntoView({ block: 'end' });
}, true);
const stateBox = (cls, text) => { const d = el('div', `pay-state ${cls}`, text); d.setAttribute('role', cls === 'error' ? 'alert' : 'status'); if (cls === 'error') bringInSight(d); return d; };

class ApiError extends Error {
  constructor(status, code, message) { super(message); this.status = status; this.code = code; }
}

sayDays(document.body);

const S = { mode: null, token: null, me: null, area: 'office', live: null, cursor: null };

function authHeaders() {
  if (S.mode === 'demo') return DEMO_IDENTITY;
  return S.token ? { Authorization: `Bearer ${S.token}` } : {};
}

const LOOKS = /\/(preview|match|last-prices)$|^\/api\/v1\/auth\/|^\/api\/v1\/admin\/ai\/(read|receiving\/(prepare|archive|parse-text))$/;      // reads or domain-idempotent source archive; never retain source bytes in the generic form retry map
/** Saves whose answer never came. Pressed again with the same content each goes with its own first key, and the server
 *  does it once (form_once.py, F116), also when something else was saved in between. After ten minutes the same
 *  content is a new piece of work: by then the person has looked, and may well mean a second one. */
const unsure = new Map(); const SAME_PRESS_MS = 10 * 60 * 1000;
function firstKey(what) {
  for (const [k, x] of unsure) if (Date.now() - x.at > SAME_PRESS_MS) unsure.delete(k);
  return unsure.get(what)?.key || newKey();
}

async function api(path, { method = 'GET', body, headers = {}, binary = false } = {}) {
  const saves = method !== 'GET' && !LOOKS.test(path) && !path.startsWith('/api/v1/admin/safe/');
  const what = saves && `${S.person} ${method} ${path} ${JSON.stringify(body)}`;
  const key = saves && firstKey(what);
  const lost = (text) => {
    if (saves && !unsure.has(what)) unsure.set(what, { key, at: Date.now() });
    return new ApiError(0, 'network', saves ? `${text} Vajuta uuesti: topelt midagi ei salvestata.` : text);
  };
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), body?.content_b64 ? 60_000 : TIMEOUT_MS);      // a picture over a phone's connection
  let res;
  try {
    res = await fetch(path, { method, cache: 'no-store', signal: ctl.signal,
      headers: { ...authHeaders(), ...(saves ? { 'X-Form-Key': key } : {}), ...(body ? { 'Content-Type': 'application/json' } : {}), ...headers },
      body: body ? JSON.stringify(body) : undefined });
  } catch (e) {
    throw lost(e?.name === 'AbortError' ? 'Server ei vastanud õigeaegselt.' : 'Võrguühendus puudub.');
  } finally { clearTimeout(timer); }
  const isJson = (res.headers.get('content-type') || '').includes('json');
  let data;
  try { data = res.ok && binary ? await res.blob() : isJson ? await res.json() : await res.text(); }
  catch { if (res.ok) throw lost('Serveri vastus katkes.'); data = null; }
  if (saves && res.ok) live.saved();
  if (saves && res.status < 500) unsure.delete(what);
  else if (saves && !unsure.has(what)) unsure.set(what, { key, at: Date.now() });      // 502, 504: nobody knows whether it was saved
  if (!res.ok) {
    const msg = (data && (data.message || (typeof data.detail === 'string' ? data.detail : null))) || `Viga ${res.status}`;
    if (res.status === 401 && S.mode === 'server' && !path.startsWith('/api/v1/auth/')) { signedOut('Sessioon lõppes. Logi uuesti sisse.'); }
    // may answer any save in any view (form_once.py), so it is said here
    throw new ApiError(res.status, data?.error, /^this was already saved/.test(msg) ? 'See on juba salvestatud. Ava vaade uuesti, siis näed seda.' : msg);
  }
  return { data, status: res.status, headers: res.headers };
}

// --------------------------------------------------------------- screens

/** A view that loaded slowly may answer when the person is already elsewhere: only the area on screen says where they are. */
function saidAt(area, tab, id, label, instead) {
  if (area !== S.area) return;
  address.at(area, tab, id, label, instead); menu.at(area === 'inventory' ? `inventory:${tab}` : tab, label);
}
const inventoryUi = createInventory({ api, el, stateBox, announce, ApiError, wholeCompany: () => S.me?.whole_company !== false,
  canRebalance: () => S.me?.demo === true || S.me?.roles?.includes('owner'),
  openRebalance: () => toOffice('intelligence',{aiTool:'order_advice'}),
  openProduct: (id) => toOffice('catalog', { product: id }), openCard: (id) => toInventory('stock', { card: id }),
  at: (tab, id, label) => saidAt('inventory', tab, id, label) });
const newOffice = () => createOffice({ api, stockPanel: (...a) => inventoryUi.offerPanel(...a), el, stateBox, announce, ApiError,
  openStock: (look) => { toInventory('stock', look); },
  openPurchases: () => toInventory('invoices'),
  recipePanel: (...a) => inventoryUi.recipePanel(...a),
  at: (tab, id, label, instead) => saidAt('office', tab, id, label, instead),
  rendered: () => live.clear(),
  authMode: () => 'office-app',                                 // login is this app's job
  tenantId: () => S.me?.tenant_id, me: () => S.me });
let officeUi = newOffice();
const live = createLive({ button: $('office-news'), root: $('office-root'), ui: () => officeUi, onScreen: () => S.me && S.area === 'office' });
/** Nothing of one person is left for the next: no unsaved work, no PIN, key or code that was shown once (F97). */
function forgetPerson() { forgetLists(); inventoryUi.forget(); officeUi = newOffice(); }

/** Back, Forward, a reload or a saved link: the view and the record its address names. */
const address = createAddress({ ready: () => Boolean(S.me), open: ({ area, tab, id }) => {
  if (area === 'inventory') toInventory(INVENTORY_TABS.some(([k]) => k === tab) ? tab : 'stock', { exact: true, ...(typeof id === 'number' ? { card: id } : id ? { order: id } : {}) });
  else toOffice(tab, tab === 'catalog' ? { product: typeof id === 'number' ? id : null } : tab === 'catering' ? { event: id } : {});
} });
const toOffice = (tab, at) => { officeUi.choose(tab, at); showArea('office'); };
const toInventory = (tab, look) => { inventoryUi.show(tab, look); showArea('inventory'); };
const searchUi = createSearch({ box: $('office-search-box'), input: $('office-search'), panel: $('office-search-hits'), api, el,
  errText: (e) => said(e) || e.message,
  views: () => [...officeUi.views().map((v) => ({ ...v, go: () => toOffice(v.tab || v.key, v.at) })),
    ...INVENTORY_TABS.map(([k, label]) => ({ key: `inventory:${k}`, label, group: officeGroup(`inventory:${k}`), go: () => toInventory(k) }))],
  open: {
    product: (p) => toOffice('catalog', { product: p.id }),
    item: (i) => toInventory('items', { sel: i.active ? 'all' : 'off', q: i.sku }),
    person: (x) => toOffice('staff', { row: ['staff', x.id] }),
    place: (x) => toOffice('places', { row: ['location', x.code] }),
    register: (x) => toOffice('places', { row: ['register', x.code] }),
    receipt: (q) => toOffice('invoices', { receipt: q }),
  } });

const menu = createMenu({ box: $('office-menu'), opener: $('office-menu-open'), el,
  has: (key) => key.startsWith('inventory:') || officeUi.can(key),
  unfinished: (key) => (key.startsWith('inventory:') ? inventoryUi.unfinished(key.slice(10)) : officeUi.unfinished(key)),
  go: (key) => (key.startsWith('inventory:') ? toInventory(key.slice(10)) : toOffice(key, { list: true })) });

setUpPrint({ button: $('office-print'), root: $('office-root'), me: () => S.me });

const showWho = createOwnPin({ call: api, el, stateBox, errText: (e) => said(e) || e.message });

function renderLogin(message) {
  document.getElementById('own-pin')?.close();
  $('office-search-box').hidden = true; searchUi.clear();
  menu.show(false); $('office-print').hidden = true; $('office-logout').hidden = true; $('office-who').hidden = true;
  const root = $('office-root');
  const form = el('form', 'office-login'); form.id = 'office-login-form';
  form.append(el('h1', null, 'Kontori sisselogimine'),
    el('p', 'muted', 'Kontor on kassast eraldi. Kassa PIN siin ei kehti: vaja on kontori kasutajat, parooli ja ühekordset koodi.'));
  const field = (label, input) => { const w = el('label', 'inv-field'); w.append(el('span', null, label), input); return w; };
  const tenant = el('input'); tenant.id = 'login-tenant'; tenant.autocomplete = 'organization';
  try { tenant.value = localStorage.getItem(LS_TENANT) || ''; } catch { /* ignore */ }
  tenant.value = new URLSearchParams(location.search).get('tenant') || tenant.value;  // from the setup screen
  const login = el('input'); login.id = 'login-user'; login.autocomplete = 'username';
  const pw = el('input'); pw.id = 'login-password'; pw.type = 'password'; pw.autocomplete = 'current-password';
  const totp = el('input'); totp.id = 'login-totp'; totp.inputMode = 'numeric'; totp.maxLength = 6; totp.autocomplete = 'one-time-code';
  const msg = el('div', 'dialog-error'); msg.setAttribute('role', 'alert'); if (message) msg.textContent = message;
  const go = el('button', 'primary-btn', 'Logi sisse'); go.type = 'submit'; go.id = 'login-submit';
  form.append(field('Ettevõte', tenant), field('Kasutajanimi', login), field('Parool', pw), field('Kood (TOTP)', totp), go, msg);
  press(form, 'submit', async (ev) => {
    ev.preventDefault(); msg.textContent = '';
    try {
      const { data } = await api('/api/v1/auth/login', { method: 'POST', body: {
        tenant_id: tenant.value.trim(), login: login.value.trim(), password: pw.value, totp: totp.value.trim() } });
      try { localStorage.setItem(LS_TENANT, tenant.value.trim()); } catch { /* ignore */ }
      S.token = data.token; pw.value = ''; totp.value = '';
      await signedIn();
    } catch (e) { msg.textContent = said(e) || e.message; pw.value = ''; totp.value = ''; }
  });
  root.replaceChildren(form);
  login.focus();
}

async function signedIn() {
  const { data } = await api('/api/v1/auth/me');
  if (S.mode === 'server' && data.kind !== 'admin') { await logout('See ei ole kontori sessioon.'); return; }
  S.me = data;
  // Signed out by time: the same person finds the unsaved work again. Anybody else finds nothing of it.
  const person = `${data.tenant_id}/${data.staff_id}`;
  if (S.person !== person) { if (S.person) { address.clear(); forgetTab(); } forgetPerson(); S.cursor = null; }        // another company counts its changes from another number
  S.person = person;
  $('office-search-box').hidden = false; menu.show(true); $('office-print').hidden = false; $('office-logout').hidden = false;
  $('office-who').hidden = false; showWho($('office-who'), data, S.mode === 'server');
  $('announcer').textContent = 'Kontori sisselogimine õnnestus';                 // read aloud; who can see sees the office
  if (!address.go()) showArea(S.area);
  startLive();
}

function showArea(area) {
  S.area = area; live.clear();
  const root = $('office-root'); root.replaceChildren();
  if (area === 'inventory') inventoryUi.render(root); else officeUi.render(root);
}

function signedOut(message) {
  stopLive(); S.token = null; S.me = null;
  if (S.mode === 'server') renderLogin(message);
}

async function logout(message) {
  const token = S.token;
  if (token) await api('/api/v1/auth/logout', { method: 'POST' }).catch(() => {});
  S.person = null; forgetTab(); forgetPerson(); address.clear();
  signedOut(message || 'Oled välja logitud.');
}

// ----------------------------------------------------------- live updates
// The office listens only to invalidations (ids, never data) and re-reads the
// stock view through the permission-checked API.

function stopLive() { live.stop(); if (S.live) S.live.abort(); S.live = null; }

async function startLive() {
  stopLive();
  const ctl = new AbortController(); S.live = ctl;
  try {
    const q = S.cursor != null ? `?after=${S.cursor}` : '';
    const res = await fetch(`/api/v1/events/stream${q}`, { headers: authHeaders(), signal: ctl.signal, cache: 'no-store' });
    if (!res.ok || !res.body) throw new Error(String(res.status));
    const reader = res.body.getReader(); const dec = new TextDecoder(); let buf = '';
    for (;;) {
      const { value, done } = await reader.read(); if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf('\n\n')) >= 0) {
        const frame = buf.slice(0, i); buf = buf.slice(i + 2);
        let type = '', id = null, mine = false;
        for (const line of frame.split('\n')) {
          if (line.startsWith('event:')) type = line.slice(6).trim();
          else if (line.startsWith('id:')) id = line.slice(3).trim();
          else if (id && line.startsWith('data:')) { try { mine = JSON.parse(line.slice(5)).mine === true; } catch { /* then it is news */ } }
          else if (type === 'hello' && line.startsWith('data:')) { try { S.cursor ??= JSON.parse(line.slice(5)).seq; } catch { /* ignore */ } }
        }
        if (id) S.cursor = Number(id);
        if (type) live.heard(type, mine);
        // hello = the channel is open now: re-read what is on screen, as the till does. What was booked after
        // the screen was read but before this came to neither of them (F91).
        if ((type === 'hello' || type.startsWith('stock.')) && S.area === 'inventory') inventoryUi.refresh();
      }
    }
  } catch { if (ctl.signal.aborted) return; }
  if (S.live === ctl) setTimeout(() => { if (S.live === ctl) startLive(); }, 2000);
}

// ------------------------------------------------------------------ start

$('office-logout').addEventListener('click', () => logout());

(async function start() {
  try { const { data } = await api('/api/v1/auth/config'); setZone(data.timezone); S.mode = data.mode; }
  catch (e) { $('office-root').replaceChildren(stateBox('error', `Serveriga ei saanud ühendust: ${e.message}`)); return; }
  if (S.mode === 'demo') { await signedIn(); return; }
  renderLogin();
})();
