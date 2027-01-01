// AXAR ONE cashier UI connected to the AXAR POS API (issue #11).
//
// Rules this file follows (see products/axar-pos/docs/SLICE_3_UI_INTEGRATION.md):
// - The server owns prices, VAT, rounding, cash due, change and receipts. The
//   browser only formats numbers it received and parses what the cashier typed.
// - A sale or refund is shown as done ONLY after the server confirmed it.
// - Every payment attempt has one Idempotency-Key. A retry after a network
//   failure re-sends the SAME key and body, so it can never double-charge.
// - Table bills and kitchen tickets live on the SERVER (slice 4): every device
//   of the tenant sees the same bill. Each edit is a compare-and-swap on the
//   order version, so a stale device gets 409 and reloads instead of
//   overwriting; paying a bill closes it in the same server transaction.
import { TONES, groupTones } from '../ui-shared/menu-tones.mjs';
import { clockPanel, clockUnsure } from './people-clock.mjs';
import { clock, day, setZone, today, when } from './dates.mjs';
import { createDishView } from './dish-view.mjs';
import { centsToInput, formatEuro, parseEuroInput } from './format.mjs';
import { checkoutAmounts } from './checkout-display.mjs';
import { choices, fits, nextNo, partsOf, plainCombo, rowsOf } from './combos.mjs';
import { printReport, reportView, xMeta } from './closing-report.mjs';
import { guideSetting, initGuide } from './guide.mjs';
import { MOST_PARKED, park, readParked, take } from './parked.mjs';
import { pressOver, whenReleased } from './press.mjs';
import { listenForScans } from './scan.mjs';
import { createTilePictures } from './tile-pictures.mjs';
import { numberKeys, usesScreenKeys } from './keypad.mjs';

// Identity. In "server" mode (RFC-0002) every request carries the device
// token (this enrolled till) and the staff session token from the PIN login.
// In "demo" mode the server trusts these headers WITHOUT authentication.
const IDENTITY = { 'X-Tenant-ID': 'demo', 'X-Cashier-ID': 'kassa1' };
const DEMO_MANAGER = { 'X-Role': 'manager' };
const LS_DEVICE = 'axar.one.device.v1';   // device token: survives reloads and logouts
const SS_SESSION = 'axar.one.session.v1'; // staff session: this tab only, ends with the tab
const AUTH = { mode: 'demo', device: null, session: null, me: null, deviceInfo: null };
const readStore = (store, key) => { try { return store.getItem(key); } catch { return null; } };
const writeStore = (store, key, v) => { try { if (v == null) store.removeItem(key); else store.setItem(key, v); } catch { /* ignore */ } };
function authHeaders() {
  if (AUTH.mode === 'demo') return IDENTITY;
  const h = {};
  if (AUTH.device) h['X-Device-Token'] = AUTH.device;
  if (AUTH.session) h.Authorization = `Bearer ${AUTH.session}`;
  return h;
}
const TIMEOUT_MS = 8000;
const LS_REGISTER = 'axar.one.register';
// Crash-safe journal of the ONE in-flight money operation (sale or refund).
// Written BEFORE the POST, cleared only after a definitive server answer.
const LS_PENDING = 'axar.one.pending.v1';
// Button audit 13.12: the counter basket survives a reload (an accidental refresh or a tablet that
// reloads the page). This tab only, like the staff session; never money - a payment is its own
// journal (LS_PENDING), and a paid basket is cleared in the same step as before.
const SS_BASKET = 'axar.one.basket.v1';
const BASKET_MAX_AGE_MS = 12 * 3600 * 1000;
// The screen this tab was on (mode, open table) - a reload puts the same person back where they were.
const SS_VIEW = 'axar.one.view.v1';
const VIEW_MODES = ['express', 'tables', 'kitchen', 'pickup', 'manager'];
const PENDING_PATHS = [/^\/api\/v1\/sales\/cash$/, /^\/api\/v1\/sales\/[0-9a-f-]{36}\/refunds$/,
  /^\/api\/v1\/orders\/[0-9a-f-]{36}\/pay-cash$/, /^\/api\/v1\/orders\/[0-9a-f-]{36}\/payments$/,
  /^\/api\/v1\/drawer\/\d+\/movements$/];
const ICONS = { Kohv: ['☕', 'sand'], Toit: ['🥐', 'rose'], Joogid: ['💧', 'sky'], Muud: ['📦', 'lilac'] };

// ------------------------------------------------------------------ HTTP layer

class ApiError extends Error {
  constructor(status, code, message) { super(message); this.status = status; this.code = code; }
}
class NetworkError extends Error {}

async function api(path, { method = 'GET', body, headers = {}, noLock = false, binary = false } = {}) {
  const asker = AUTH.session;                       // whose request this is: the person may change before the answer
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), binary ? 30_000 : TIMEOUT_MS);
  let res;
  try {
    res = await fetch(path, {
      method,
      headers: { ...authHeaders(), ...(body ? { 'Content-Type': 'application/json' } : {}), ...headers },
      body: body ? JSON.stringify(body) : undefined,
      signal: ctl.signal,
      cache: 'no-store',
    });
  } catch (e) {
    setOnline(false);
    throw new NetworkError(e?.name === 'AbortError' ? 'Server ei vastanud õigeaegselt.' : 'Võrguühendus puudub.');
  } finally {
    clearTimeout(timer);
  }
  setOnline(true);
  const isJson = (res.headers.get('content-type') || '').includes('json');
  const data = isJson ? await res.json().catch(() => null) : binary && res.ok ? await res.blob() : await res.text();
  if (!res.ok) {
    let msg = (data && (data.message || (typeof data.detail === 'string' ? data.detail : null))) || `Viga ${res.status}`;
    if (data?.error === 'combo_changed') msg = 'Komplekt on vahepeal muutunud. Vali see uuesti.';
    if (data && OFFLINE_MSG[data.error]) { msg = OFFLINE_MSG[data.error]; refreshOfflineBanner(); }
    // Session expired / locked / revoked: lock the till. Pending money state
    // (journal) stays and is resumed with the SAME key after the next login.
    if (res.status === 401 && AUTH.mode === 'server' && !noLock && asker === AUTH.session && !path.startsWith('/api/v1/auth/')) sessionLost();
    throw new ApiError(res.status, data?.error, msg);
  }
  return { data, status: res.status };
}

/** Failures where the server may or may not have recorded the request. */
/**
 * Only answers that PROVE the operation was not recorded are definitive. The
 * server looks up the Idempotency-Key before any business check, so these
 * business rejections on a retry mean "no record with this key". Everything
 * else (network, 5xx, 401/403/429, 409 key-reused/conflict, unknown) is
 * uncertain: the journal stays and only a same-key retry is allowed.
 */
// order_changed: the server looks the key up before the order CAS, so a
// same-key retry of a RECORDED payment replays the sale instead.
// approval_invalid: the server checks the key (replay) BEFORE the approval, so
// it proves "no record with this key". A plain 403 (role) does NOT: the role
// is checked first and the original may have been sent by another session.
// offline_limit_exceeded / clock_moved_back / till_revoked (423): the till's offline guard runs
// AFTER the key lookup, so a same-key retry of a recorded sale would replay it;
// a 423 therefore proves "nothing recorded with this key".
// authority_denied (403) / authority_missing (423), #81 O2b: same guard, same place.
// invoice_already_paid (409, #48): the refund looks its key up first; the invoice check comes after.
// approval_required (403, #48 refund limit): same — the key is looked up first and the limit is
// checked inside the refund's transaction, which is rolled back.
// refund_at_its_till (409): same, the key is looked up first.
// bill_changed / bill_closed / card_terminal_missing (409, F82, F83): same, the key is looked up first, and once
// a payment is written the answer is that payment. Without them the till stayed locked for good.
// combo_changed (409): same, the key is looked up first; the combo is worked out before anything is written.
// price_changed (409): same, the key is looked up first; the sums are compared before anything is written.
// A new server code: tests/test_money_answers.py makes you decide here or there.
const DEFINITIVE_CODES = new Set(['no_open_drawer', 'insufficient_tender', 'insufficient_drawer_cash',
  'over_refund', 'invalid_refund', 'not_found', 'order_changed', 'approval_invalid',
  'offline_limit_exceeded', 'clock_moved_back', 'authority_denied', 'authority_missing', 'sold_out', 'invoice_already_paid', 'approval_required', 'refund_at_its_till', 'till_revoked',
  'bill_changed', 'bill_closed', 'card_terminal_missing', 'combo_changed', 'price_changed']);
const isDefinitive = (e) => e instanceof ApiError && (e.status === 422 || (DEFINITIVE_CODES.has(e.code) && [403, 404, 409, 422, 423].includes(e.status)));
const isUncertain = (e) => !isDefinitive(e);

// ----------------------------------------------------------------------- state

const S = {
  products: [], registers: [], registerId: null, drawer: null,
  mode: 'express', category: 'Kõik',
  menu: null, menuKnown: false, menuProblem: '', menuRegister: null, menuSession: null, catalogLoad: 0,
  tables: [], tablesError: '', tableId: null, order: null, // server-side table bills
  voiding: null, // open void dialog; an unknown outcome keeps its key until answered
  discounting: null, // open line-discount dialog
  moving: null, // open move / merge table dialog
  orderBusy: false, orderQueue: Promise.resolve(), orderGen: 0, orderMsg: { text: '', cls: '' },
  bill: null, // table bill payment dialog (C3)
  expressOrderId: null,       // the register's hidden express bill while it is being paid (S1)
  tickets: [], kitchens: [], kdsKitchen: null, ticketsError: '', kdsActionError: '', kitchenPending: null, pollTimer: null, pollBusy: false, lastPoll: 0,
  off: null,                  // the counter sale's discount: { pct, id, name | reason, text, approved, sig, orderId, version }
  discounts: [],              // the company's named discounts this till may give
  gone: '',                   // a combo that left the basket by itself: said until the basket is touched
  combos: [],                 // what is sold here today for one price: { id, name, price_cents, offered, parts: [{ name, products }] }
  written: null,              // the server's hidden bill as this counter last wrote it: { sig, orderId, version, ids }
  offLost: false,             // a manager had approved one and the basket changed after it
  away: false,                // the counter's next customer takes it along (owner 29.12)
  walkin: {},                 // registerId -> basket lines (see ``basketLines``); this tab's copy in SS_BASKET
  left: {},                   // {product id: how many more the goods here are enough for}, only where it is few
  soldOutMarks: 0,            // marks made on this till since it was opened (loadProducts)
  markSoldOut: false,         // "Märgi otsas" mode: a tap marks / unmarks a product sold out
  quote: null, quoteSig: '', quoteError: '', quoteSeq: 0, quoteTimer: null,
  payment: null,              // pending/last payment attempt
  refund: null,               // pending refund attempt
  cashMove: null,             // pending physical cash movement (#68)
  recovery: null,             // blocking recovery of a persisted pending op
  storageOk: true,            // false => money operations are blocked
  locksOk: true,              // false => no cross-tab lock => money operations blocked
  online: true,
};
const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const announce = (s) => { $('announcer').textContent = s; };
const product = (id) => S.products.find((p) => p.id === id);
const register = () => S.registers.find((r) => r.id === S.registerId);
const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : `k-${Date.now()}-${Math.random().toString(16).slice(2)}`);

function cartKey() { return S.mode === 'tables' ? `order:${S.order?.id || 'none'}` : `walkin:${S.registerId}`; }
/**
 * The basket or bill as lines: { line_id, product_id, quantity, unit_price_cents, note, course, … }.
 * A product may be on several lines ("üks sibulata, teine tavaline"); ``line_id`` says which one is meant.
 * Tables: a read-only copy of the SERVER order; edits go through editLines(). On the counter the ids are
 * this device's own (negative) and are never sent.
 */
function basketLines() {
  if (S.mode === 'tables') return (S.order?.lines || []).map((ln) => ({ ...ln }));
  return (S.walkin[S.registerId] ||= []);
}
let lineIds = 0;
/** What the cashier sees: the lines of one product stand together, in the order they were added. */
function cartLines() {
  return basketLines()
    .map((line) => ({ product: product(line.product_id), quantity: line.quantity, line }))
    .filter((x) => x.product && x.quantity > 0)
    .sort((a, b) => (a.line.combo?.no || 0) - (b.line.combo?.no || 0) || a.product.id - b.product.id);
}
const findLine = (id) => basketLines().find((ln) => ln.line_id === id) || null;
/** Units of the line the kitchen already has. */
const sentOf = (ln) => ln?.sent_quantity || 0;
/** A line's name where two lines of one product must be told apart. */
const lineName = (p, ln) => [p.name, ...extraRows(ln).map(extraText)].join(' + ') + (ln?.note ? ` (${ln.note})` : '');

/** A row that moves or is paid as one: a line, or a combo with all its parts. */
const rowName = (row) => (row.combo ? `Komplekt ${row.combo.name}: ` : '') + row.lines.map((ln) => { const p = product(ln.product_id); return p ? lineName(p, ln) : `#${ln.product_id}`; }).join(' + ');
const unitsOf = (lines) => rowsOf(lines).reduce((n, row) => n + row.quantity, 0);

/** Paid extras of one unit of a line: ids on the counter, { product_id, name, held_price_cents } on a server bill. The same one twice = two. */
const extraIds = (ln) => (ln?.extras || []).map((x) => x.product_id ?? x).sort((a, b) => a - b);
/** The same, one row per extra: { id, n, name, price }. */
function extraRows(ln) {
  const rows = new Map();
  for (const x of ln?.extras || []) {
    const id = x.product_id ?? x;
    const row = rows.get(id) || { id, n: 0, name: x.name || product(id)?.name || `#${id}`, price: x.held_price_cents ?? product(id)?.price_cents };
    row.n += 1; rows.set(id, row);
  }
  return [...rows.values()].sort((a, b) => a.id - b.id);
}
const extraText = (x) => (x.n > 1 ? `${x.n} × ${x.name}` : x.name);

/** The course the office gave the product's group; the counter has no courses. */
const courseFor = (pid) => (S.mode === 'tables' && product(pid)?.prep_station && product(pid).course) || null;
/** The line a tap on the menu adds to: the plain one. A line with a note or extras grows only by its own "+". */
function plainLine(lines, pid) {
  const plain = lines.filter((ln) => ln.product_id === pid && !ln.note && !ln.extras?.length && !ln.combo);
  return plain.find((ln) => (ln.course ?? null) === courseFor(pid)) || plain.find((ln) => !ln.course) || plain[0] || null;
}
/** What one unit costs on a server bill: ordered at another price it is another line. */
const costOf = (ln) => JSON.stringify([ln.held_price_cents ?? null, ...(ln.extras || []).filter((x) => x.product_id).map((x) => [x.product_id, x.held_price_cents])]);
/** Another line that says exactly the same, so the two are one line (the server refuses such pairs). */
const twinOf = (lines, ln, { note = ln.note, course = ln.course, extras = ln.extras } = {}) => lines.find((x) => x !== ln && (!ln.line_id || x.line_id !== ln.line_id)
  && !x.combo && !ln.combo && x.product_id === ln.product_id && (x.note || null) === (note || null) && (x.course || null) === (course || null)
  && String(extraIds(x)) === String(extraIds({ extras })) && costOf(x) === costOf(ln)
  && (x.unit_price_cents ?? null) === (ln.unit_price_cents ?? null)) || null;

/**
 * Give ``units`` of a line another note, course or extras. Units the kitchen has stay as they are. The rest of the
 * line keeps what it had, and units that now match another line join it. A discount is counted per line, so
 * units never move to or from a discounted line: that would change the sum without anybody deciding it.
 */
function changeUnits(lines, id, units, want) {
  const ln = lines.find((x) => x.line_id === id);
  const free = ln ? ln.quantity - sentOf(ln) : 0;
  if (free < 1) return { error: 'Rida on vahepeal muutunud. Vaata arve üle.' };
  if (ln.combo && units < ln.quantity) return splitCombo(lines, ln, units, want);
  const n = Math.min(units, free);
  const twin = twinOf(lines, ln, want);
  if (n === ln.quantity && !twin) { Object.assign(ln, want); return {}; }
  if (ln.discount_pct || twin?.discount_pct || ln.off || twin?.off) return { error: 'Soodustusega rida ei jagata ega liideta. Eemalda enne soodustus.' };
  if (twin && twin.quantity + n > 999) return { error: 'Ühel real saab olla kuni 999 tükki.' };
  if (twin) twin.quantity += n;
  else lines.push({ product_id: ln.product_id, quantity: n, unit_price_cents: ln.unit_price_cents, note: ln.note, course: ln.course, extras: ln.extras, ...want });
  ln.quantity -= n;
  if (!ln.quantity) lines.splice(lines.indexOf(ln), 1);
  return {};
}

/** ``units`` whole combos get a number of their own, and one part of them another note, course or extras. */
function splitCombo(lines, ln, units, want) {
  const all = partsOf(lines, ln.combo.no), n = Math.min(units, ln.quantity - Math.max(...all.map(sentOf)));
  if (n < 1) return { error: 'Köök on osa sellest komplektist juba saanud. Lisa uus komplekt ja muuda seda.' };
  const no = nextNo(lines);
  for (const x of all) {
    lines.push({ product_id: x.product_id, quantity: n, note: x.note, course: x.course, extras: x.extras, combo: { ...x.combo, no }, ...(x === ln ? want : {}) });
    x.quantity -= n;
  }
  return {};
}

/** Its parts stay as ordinary lines at their own price. On a bill the server keeps each apart; in the basket it joins its like. */
function endCombo(lines, no) {
  for (const x of partsOf(lines, no)) {
    x.combo = null;
    const twin = S.mode === 'express' ? twinOf(lines, x) : null;
    if (twin && twin.quantity + x.quantity <= 999) { twin.quantity += x.quantity; lines.splice(lines.indexOf(x), 1); }
  }
}

/** The next course waiting on this bill and how many items it holds. */
function nextHeldCourse(lines) {
  // Held: a later course the waiter has not called yet ("Saada käik N").
  const held = lines.filter((x) => x.product.prep_station && x.line.held && x.quantity > sentOf(x.line));
  if (!held.length) return null;
  const course = Math.min(...held.map((x) => x.line.course));
  const n = held.filter((x) => x.line.course === course).reduce((m, x) => m + x.quantity - sentOf(x.line), 0);
  return { course, n, last: Math.max(...held.map((x) => x.line.course)) };
}
const MAX_EXTRAS = 10;   // on one item, as on the server
/** One press: what the office set turns to "at once" first, otherwise at once → 2 → 3 → at once. */
const COURSES = [null, 2, 3];
function nextCourse(pid, now) {
  const own = courseFor(pid); const round = own ? [own, ...COURSES.filter((c) => c !== own)] : COURSES;
  return round[(round.indexOf(now ?? null) + 1) % round.length];
}
/** One line as every request names it. */
const lineBody = (ln) => ({
  product_id: ln.product_id, quantity: ln.quantity,
  ...(ln.unit_price_cents != null ? { unit_price_cents: ln.unit_price_cents } : {}),
  ...(ln.note ? { note: ln.note } : {}),
  ...(ln.extras?.length ? { extras: extraIds(ln) } : {}),
  ...(ln.combo ? { combo: { id: ln.combo.id, no: ln.combo.no } } : {}),
});
// Quote lines carry the bill line's discount (owner 07.12) so the till shows the server's discounted price, and which
// line of the bill they are: a product may stand on it at two prices, from before and after a time price.
const requestLines = (lines) => lines.map(({ line: ln }) => (
  S.mode === 'tables' ? { ...lineBody(ln), ...(ln.line_id > 0 ? { line_id: ln.line_id } : {}), ...(ln.discount_pct ? { discount_pct: ln.discount_pct, discount_reason: ln.discount_reason } : {}) }
    : S.mode === 'express' && ln.off ? { ...lineBody(ln), own: ownBody(ln.off) } : lineBody(ln)));
/** A discount as the server is asked for it: by its name in the office, or a percentage with a reason. */
const askBody = (o) => (o.id ? { pct: o.pct, discount_id: o.id } : { pct: o.pct, reason_code: o.reason, ...(o.reason === 'OTHER' ? { reason_text: o.text.trim() } : {}) });
/** A counter line's own discount (``line.off``), in place of the sale's; 0 % = this line goes without. */
const ownBody = (o) => (o.pct ? askBody(o) : { pct: null });
/** The counter's own discount: the server says what each product takes of it. */
const counterOff = () => (S.mode === 'express' && S.off ? { discount: askBody(S.off) } : {});
/** What the counter's hidden bill was written from: the goods and whether they are taken along. */
const counterSig = () => JSON.stringify([S.registerId, S.away, (S.walkin[S.registerId] || []).map((ln) => JSON.stringify(lineBody(ln))).sort()]);
/** The same with every discount in it: what has to be on the hidden bill before anybody pays it. */
const saleSig = () => JSON.stringify([counterSig(), counterOff(), (S.walkin[S.registerId] || []).map((ln) => [ln.line_id, ln.off ? ownBody(ln.off) : null])]);
const ownOffs = () => (S.walkin[S.registerId] || []).filter((ln) => ln.off);
const anyOff = () => S.mode === 'express' && Boolean(S.off || ownOffs().length);
const cartSig = (lines) => JSON.stringify([S.registerId, S.mode === 'tables' ? [S.order?.id, S.order?.version] : counterOff(), requestLines(lines)]);
const paymentLocked = () => Boolean(
  (S.payment && ['sending', 'unconfirmed'].includes(S.payment.state))
  || (S.refund && ['sending', 'unconfirmed'].includes(S.refund.state))
  || S.recovery,
);

// ------------------------------------------------------- pending-op journal

function storageWorks() {
  try {
    localStorage.setItem('axar.one.probe', '1');
    localStorage.removeItem('axar.one.probe');
    return true;
  } catch { return false; }
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const isInt = (v, min, max) => Number.isSafeInteger(v) && v >= min && v <= max;
const isText = (v, min, max) => typeof v === 'string' && v.trim().length >= min && [...v].length <= max;
const WASTE_REASON_MAX = 200;   // the server's limit for one line; the refund's own reason may be longer
const onlyKeys = (o, keys) => o && typeof o === 'object' && !Array.isArray(o) && Object.keys(o).every((k) => keys.includes(k));

/** Full schema + op/path consistency check of a journal record. */
function validRecord(rec) {
  if (!onlyKeys(rec, ['v', 'op', 'key', 'path', 'body', 'headers', 'cartKey', 'saleId', 'registerId', 'createdAt'])) return false;
  if (rec.v !== 1 || typeof rec.key !== 'string' || rec.key.length < 8 || rec.key.length > 128) return false;
  if (typeof rec.createdAt !== 'string' || Number.isNaN(Date.parse(rec.createdAt))) return false;
  const b = rec.body;
  if (!b || !isInt(rec.registerId, 1, Number.MAX_SAFE_INTEGER)) return false;
  if (rec.op !== 'cashmove' && (!isInt(b.register_id, 1, Number.MAX_SAFE_INTEGER) || rec.registerId !== b.register_id)) return false;
  const okLines = () => Array.isArray(b.lines) && b.lines.length > 0 && b.lines.length <= 200;
  if (rec.op === 'sale') {
    if (!isInt(b.tendered_cents, 0, 100_000_000) || !onlyKeys(rec.headers || {}, [])) return false;
    if (rec.path === '/api/v1/sales/cash') {
      // 'table:r:i' = device-local demo bill of PR #12; accepted so an old
      // pending record can still be resolved after an upgrade.
      return onlyKeys(b, ['register_id', 'lines', 'tendered_cents', 'away', 'expected_total_cents']) && okLines()
        && (b.expected_total_cents === undefined || isInt(b.expected_total_cents, 0, 100_000_000))
        && (b.away === undefined || b.away === true)
        && b.lines.every((l) => onlyKeys(l, ['product_id', 'quantity', 'unit_price_cents', 'note', 'extras', 'combo']) && isInt(l.product_id, 1, Number.MAX_SAFE_INTEGER) && isInt(l.quantity, 1, 999)
          && (l.unit_price_cents === undefined || isInt(l.unit_price_cents, 1, 10_000_000))
          && (l.note === undefined || isText(l.note, 1, 140))
          && (l.combo === undefined || (onlyKeys(l.combo, ['id', 'no']) && isInt(l.combo.id, 1, Number.MAX_SAFE_INTEGER) && isInt(l.combo.no, 1, 1_000_000)))
          && (l.extras === undefined || (Array.isArray(l.extras) && l.extras.length <= MAX_EXTRAS && l.extras.every((x) => isInt(x, 1, Number.MAX_SAFE_INTEGER)))))
        && typeof rec.cartKey === 'string' && /^(walkin:\d+|table:\d+:\d+)$/.test(rec.cartKey);
    }
    const m = /^\/api\/v1\/orders\/([0-9a-f-]{36})\/pay-cash$/.exec(rec.path);
    return Boolean(m) && UUID_RE.test(m[1]) && onlyKeys(b, ['version', 'register_id', 'tendered_cents'])
      && isInt(b.version, 1, 1_000_000_000) && rec.cartKey === `order:${m[1]}`;
  }
  if (rec.op === 'billpay') {
    // One tender against a table bill (C3). Same strict shape as the server.
    const m = /^\/api\/v1\/orders\/([0-9a-f-]{36})\/payments$/.exec(rec.path);
    return Boolean(m) && UUID_RE.test(m[1]) && rec.cartKey === `order:${m[1]}` && onlyKeys(rec.headers || {}, [])
      && onlyKeys(b, ['method', 'register_id', 'expected_total_cents', 'amount_cents', 'tendered_cents', 'simulate', 'customer_name'])
      && ['cash', 'card', 'transfer'].includes(b.method) && isInt(b.expected_total_cents, 0, 100_000_000)
      && isInt(b.amount_cents, 1, 100_000_000) && (b.tendered_cents === undefined || isInt(b.tendered_cents, 0, 100_000_000))
      && (b.simulate === undefined || ['approved', 'declined', 'timeout', 'offline'].includes(b.simulate))
      && (b.customer_name === undefined || (typeof b.customer_name === 'string' && b.customer_name.length <= 200));
  }
  if (rec.op === 'cashmove') {
    const m = /^\/api\/v1\/drawer\/(\d+)\/movements$/.exec(rec.path);
    return Boolean(m) && isInt(Number(m[1]), 1, Number.MAX_SAFE_INTEGER)
      && onlyKeys(b, ['direction', 'amount_cents', 'reason_code', 'reason_text'])
      && ['in', 'out'].includes(b.direction)
      && isInt(b.amount_cents, 1, 100_000_000)
      && ['SAFE_DROP','FLOAT_TOPUP','CASH_CORRECTION','BANK_DEPOSIT','OTHER'].includes(b.reason_code)
      && typeof b.reason_text === 'string' && b.reason_text.trim().length >= 5 && b.reason_text.length <= 300
      && onlyKeys(rec.headers || {}, ['X-Approval-Id'])
      && (rec.headers?.['X-Approval-Id'] === undefined || UUID_RE.test(rec.headers['X-Approval-Id']));
  }
  if (rec.op === 'refund') {
    if (!okLines()) return false;
    return typeof rec.saleId === 'string' && UUID_RE.test(rec.saleId)
      && rec.path === `/api/v1/sales/${rec.saleId}/refunds` && onlyKeys(b, ['register_id', 'lines', 'reason'])
      && typeof b.reason === 'string' && b.reason.length >= 3 && b.reason.length <= 500
      && b.lines.every((l) => onlyKeys(l, ['line_no', 'quantity', 'disposition', 'waste_reason']) && isInt(l.line_no, 1, 10_000) && isInt(l.quantity, 1, 999)
        && (l.disposition === undefined || ['restock', 'waste'].includes(l.disposition))
        && (l.waste_reason === undefined || (l.disposition === 'waste' && isText(l.waste_reason, 1, WASTE_REASON_MAX))))
      && onlyKeys(rec.headers || {}, ['X-Role', 'X-Approval-Id'])
      && (rec.headers?.['X-Role'] === undefined || rec.headers['X-Role'] === 'manager')
      && (rec.headers?.['X-Approval-Id'] === undefined || UUID_RE.test(rec.headers['X-Approval-Id']));
  }
  return false;
}

/** {state:'none'} | {state:'ok', rec} | {state:'corrupt'} | {state:'unreadable'} */
function readPending() {
  let raw;
  // A failing read is NOT "no record": fail closed.
  try { raw = localStorage.getItem(LS_PENDING); } catch { return { state: 'unreadable' }; }
  if (raw == null) return { state: 'none' };
  try {
    const rec = JSON.parse(raw);
    return validRecord(rec) && PENDING_PATHS.some((re) => re.test(rec.path)) ? { state: 'ok', rec } : { state: 'corrupt' };
  } catch { return { state: 'corrupt' }; }
}

/** Throws if the record cannot be stored: the caller must then NOT send. */
function writePending(rec) {
  const raw = JSON.stringify({ v: 1, ...rec });
  localStorage.setItem(LS_PENDING, raw);
  if (localStorage.getItem(LS_PENDING) !== raw) throw new Error('verify failed');
}

function clearPending(key) {
  try {
    const cur = readPending();
    // Only remove our own record (another tab may have written a newer one).
    if (key == null || (cur.state === 'ok' && cur.rec.key === key) || cur.state === 'corrupt') localStorage.removeItem(LS_PENDING);
  } catch { /* nothing stored */ }
}

/** On a narrow till the dot says it; trouble is always said in words. */
const netWords = (live) => { const w = el('span', 'net-words', 'Ühendatud'); if (live) w.append(el('span', 'net-live', ' · reaalajas')); return w; };
const sayOnline = (pill, live) => pill.replaceChildren('● ', netWords(live));

function setOnline(on) {
  S.online = on;
  const pill = $('net-status');
  // Keep the realtime marker: any successful API call also lands here, and must
  // not hide that the live stream is connected (state lives on the pill itself).
  const live = on && pill.dataset.live === '1';
  if (on) sayOnline(pill, live); else pill.textContent = '● Ühendus puudub';
  pill.classList.toggle('offline', !on);
  pill.classList.toggle('online', on);
  if (!on) showLeft({});      // a number nobody keeps true any more is not shown
}

// --------------------------------------------------- how many more ("Jääb 4")
// The server counts: what the place's stock holds, less every open bill and this basket. Shown only where it is
// few. Advice: nothing is refused here ("Märgi otsas" does that), and without an answer nothing is claimed.
const LEFT_WAIT_MS = 250;
const LEFT = { timer: null, seq: 0, sig: '' };

const leftText = (p) => {
  const n = p.sold_out ? undefined : S.left[p.id];
  return n === undefined ? '' : n > 0 ? `Jääb ${n}` : 'Laos 0';
};

function showLeft(left) {
  if (JSON.stringify(left) === JSON.stringify(S.left)) return;
  S.left = left;
  S.products.forEach((p) => paintProduct(p));
}

const saleOnItsWay = () => paymentLocked() || S.bill?.state === 'sending'
  || (S.bill?.state === 'unconfirmed' && S.bill.orderId === S.expressOrderId);

/** Asked again when the basket, the bill or the till changes, and (``again``) when the stock or another bill does.
 * Not while a payment is on its way: the server may have taken the sale already, and the basket still here would be
 * taken off a second time („Jääb 2“ for 4). The number that stood stays until the payment is over. */
function askLeft({ again = false } = {}) {
  if (!['express', 'tables'].includes(S.mode) || !S.registerId) return;
  const basket = S.mode === 'express' ? basketLines().flatMap((ln) => [ln.product_id, ...extraIds(ln)].map((id) => `${id}:${ln.quantity}`)).join(',') : '';
  const sig = JSON.stringify([S.registerId, S.mode, S.order?.id, S.order?.version, basket]);
  if (sig === LEFT.sig && !again) return;
  LEFT.sig = sig;
  const seq = ++LEFT.seq;     // an answer about an older basket is not shown
  clearTimeout(LEFT.timer);
  LEFT.timer = setTimeout(async () => {
    if (saleOnItsWay()) { askLeft({ again: true }); return; }
    let left = {};
    try { ({ data: { left } } = await api(`/api/v1/registers/${S.registerId}/left?basket=${encodeURIComponent(basket)}`)); } catch { LEFT.sig = ''; }
    if (seq !== LEFT.seq) return;
    if (saleOnItsWay()) askLeft({ again: true }); else showLeft(left);
  }, LEFT_WAIT_MS);
}

// --------------------------------------------------------------- cart + quote

function addProduct(id) {
  const p = product(id);
  if (!p) return;
  if (S.markSoldOut) { if (p.variants) openVariantDialog(p); else toggleSoldOut(p); return; }
  if (paymentLocked()) { announce('Pooleli makse: lõpeta see enne ostukorvi muutmist.'); return; }
  if (p.sold_out) { soldOutNotice(`${p.name} on otsas. Võta see uuesti müüki nupust „Toodete saadavus“.`); return; }
  if (p.extra) { soldOutNotice(`${p.name} on lisand. Lisa enne toode, siis vajuta selle real „+ Lisand“.`); return; }
  if (p.open_price) { openFreeAmountDialog(p); return; }
  if (p.variants) { openVariantDialog(p); return; }
  editLines((lines) => {
    const ln = plainLine(lines, id);
    if (ln?.quantity >= 999) return false;
    if (ln) ln.quantity += 1; else lines.push({ product_id: id, quantity: 1, ...(courseFor(id) ? { course: courseFor(id) } : {}) });
    return true;
  }, courseFor(id) ? `${p.name} lisatud, ${courseFor(id)}. käik` : `${p.name} lisatud`);
}

/** A combo of the basket that is no longer sold, or not with these parts: its parts cost their own price, and the person is told. */
function endGone() {
  const lines = S.walkin[S.registerId] || [], gone = new Set();
  for (const no of new Set(lines.filter((ln) => ln.combo).map((ln) => ln.combo.no))) {
    const mine = partsOf(lines, no), now = S.combos.find((x) => x.id === mine[0].combo.id);
    if (now?.offered && fits(now, mine.map((ln) => ln.product_id)) && new Set(mine.map((ln) => ln.quantity)).size === 1) continue;
    gone.add(mine[0].combo.name);
    for (const x of mine) {
      delete x.combo;
      const twin = twinOf(lines, x);
      if (twin && twin.quantity + x.quantity <= 999) { twin.quantity += x.quantity; lines.splice(lines.indexOf(x), 1); }
    }
  }
  if (gone.size) { S.gone = `Komplekt „${[...gone].join('“, „')}“ on muutunud või ei ole enam müügis. Selle tooted jäid korvi oma hinnaga.`; soldOutNotice(S.gone); }
  return gone.size > 0;
}

/** One press puts a combo without choices in the basket; otherwise the guest's choices are asked first. */
function addCombo(id) {
  const x = S.combos.find((c) => c.id === id);
  if (!x) return;
  if (paymentLocked()) { announce('Pooleli makse: lõpeta see enne ostukorvi muutmist.'); return; }
  const { parts, out } = choices(x, product);
  if (out) { const p = parts.find((y) => !y.products.some((z) => !z.sold_out)); soldOutNotice(`Komplekti „${x.name}“ ei saa müüa: ${p ? `${p.products.map((y) => y.name).join(', ') || p.name} on otsas` : 'osad maksavad siin eraldi vähem'}.`); return; }
  if (parts.every((p) => p.products.length === 1)) { putCombo(x, parts.map((p) => p.products[0].id)); return; }
  openComboDialog(x, parts);
}

function putCombo(x, ids) {
  editLines((lines) => {
    const same = plainCombo(lines, x.id, ids);
    if (same) { if (same[0].quantity >= 999) return false; for (const ln of same) ln.quantity += 1; return true; }
    const no = nextNo(lines);
    for (const id of ids) lines.push({ product_id: id, quantity: 1, combo: { id: x.id, no, name: x.name }, ...(courseFor(id) ? { course: courseFor(id) } : {}) });
    return true;
  }, `Komplekt ${x.name} lisatud`);
}

function openComboDialog(x, parts) {
  const chosen = parts.map((p) => (p.products.length === 1 ? p.products[0].id : null));
  const asked = parts.filter((p) => p.products.length > 1).length;
  const put = () => { closeModal(); putCombo(x, chosen); };
  openModal((c) => {
    const title = el('h2', null, `${x.name} · ${formatEuro(x.price_cents)}`); title.id = 'dialog-title';
    const fixed = parts.filter((p) => p.products.length === 1).map((p) => p.products[0].name);
    c.append(title); if (fixed.length) c.append(el('p', 'muted', `Komplektis on ${fixed.join(', ')}.`));
    const add = el('button', 'primary-btn', 'Lisa komplekt'); add.type = 'button'; add.id = 'combo-add';
    const draw = [];
    parts.forEach((p, i) => {
      if (p.products.length === 1) return;
      const box = el('div', 'combo-part'); box.setAttribute('role', 'group'); box.setAttribute('aria-label', p.name || 'Vali üks');
      const list = el('div', 'variant-list');
      for (const y of p.products) {
        const b = el('button', 'variant-option'); b.type = 'button'; b.dataset.choice = String(y.id); b.dataset.of = String(y.id);
        b.append(el('span', 'variant-name', y.name), el('span', 'variant-price')); paintChoice(y, b);
        b.addEventListener('click', () => { chosen[i] = y.id; if (asked === 1) put(); else draw.forEach((d) => d()); });
        draw.push(() => { b.classList.toggle('chosen', chosen[i] === y.id); b.setAttribute('aria-pressed', String(chosen[i] === y.id)); add.disabled = chosen.includes(null); });
        list.append(b);
      }
      box.append(el('strong', null, p.name || 'Vali üks'), list); c.append(box);
    });
    draw.forEach((d) => d());
    add.addEventListener('click', put);
    const cancel = el('button', 'secondary-btn', 'Loobu'); cancel.type = 'button'; cancel.addEventListener('click', closeModal);
    c.append(...(asked > 1 ? [add] : []), cancel);                     // one choice: choosing it is the whole job
  });
  document.querySelector('.combo-part .variant-option:not([disabled])')?.focus();
}

function changeCombo(no, delta) {
  if (paymentLocked()) { announce('Pooleli makse: lõpeta see enne ostukorvi muutmist.'); return; }
  const out = delta > 0 && partsOf(basketLines(), no).map((ln) => product(ln.product_id)).find((p) => p?.sold_out);
  if (out) { soldOutNotice(`${out.name} on otsas.`); return; }
  editLines((lines) => {
    const mine = partsOf(lines, no); if (!mine.length) return false;
    const n = mine[0].quantity + delta;
    if (n < Math.max(...mine.map(sentOf))) { setOrderMessage('Kööki saadetud kogust ei saa vähendada.', 'error'); return false; }
    if (n > 999) return false;
    for (const ln of mine) if (n <= 0) lines.splice(lines.indexOf(ln), 1); else ln.quantity = n;
    return true;
  });
}

/** Taking one part away ends the combo: what the rest will cost is said before. */
function askEndCombo(combo, saves) {
  if (paymentLocked()) { announce('Pooleli makse: lõpeta see enne ostukorvi muutmist.'); return; }
  openModal((c) => {
    const title = el('h2', null, `Lõpeta komplekt ${combo.name}?`); title.id = 'dialog-title';
    const go = el('button', 'primary-btn', 'Lõpeta komplekt'); go.type = 'button'; go.id = 'combo-end';
    go.addEventListener('click', () => { closeModal(); editLines((lines) => { if (!partsOf(lines, combo.no).length) return false; endCombo(lines, combo.no); return true; }, `Komplekt ${combo.name} lõpetatud`); });
    const back = el('button', 'secondary-btn', 'Loobu'); back.type = 'button'; back.addEventListener('click', closeModal);
    c.append(title, el('p', 'muted', `Tooted jäävad alles oma hinnaga${saves ? `: summa kasvab ${formatEuro(saves)}` : ''}. Siis saad neid ükshaaval muuta või eemaldada.`), go, back);
  });
}

/** One edit of the lines, on the counter at once and on a table bill through the server.
 * ``apply`` changes the list it is given and returns false when there is nothing to change. */
function editLines(apply, okMsg = '') {
  if (S.mode === 'tables') { mutateOrder(apply, okMsg); return; }
  const lines = basketLines();
  if (!apply(lines)) return;
  if (S.gone) { S.gone = ''; const n = $('sold-out-note'); if (n && !S.markSoldOut) n.hidden = true; }
  for (const ln of lines) ln.line_id ??= --lineIds;
  cartChanged();
  if (okMsg) announce(okMsg);
}

/** F80: the product a scanned code belongs to is added as if it had been tapped, whatever category is shown.
 * A code that fits nothing here, or two products, sells nothing; the cashier is told on the screen. */
function addScanned(code) {
  const p = S.products.find((x) => x.barcodes.includes(code));
  const no = (why) => soldOutNotice(why);
  if (S.markSoldOut) { no('Vajuta enne „Lõpeta saadavuse muutmine“, siis skaneeri. Otsas toote märgi puudutusega.'); return; }
  if (paymentLocked()) { no('Pooleli makse: lõpeta see enne ostukorvi muutmist.'); return; }
  if (S.mode === 'tables' && !S.tableId) { no('Vali enne laud, siis skaneeri.'); return; }
  if (!p) { no(`Triipkoodi ${code.slice(0, 40)} ei ole selle kassa menüüs. Midagi ei lisatud.`); return; }
  if (S.products.some((x) => x !== p && x.sku === code)) { no(`Kood ${code} sobib mitmele tootele. Vali toode loendist.`); return; }
  const note = $('sold-out-note'); if (note) note.hidden = true;     // what the last scan was told
  addProduct(p.id);
}

numberKeys($('modal-content'));
listenForScans((code) => {
  if (!$('auth-screen').hidden) return;
  if (!$('modal').hidden) { announce('Sulge enne aken, siis skaneeri.'); return; }
  if (S.mode === 'express' || S.mode === 'tables') addScanned(code);
  else announce('Skaneeri kiirmüügi või laudade vaates.');
}, (code, input) => {
  // F84: the code went into a sum and was taken out again; say so next to that sum until it is typed in.
  $('scan-note')?.remove();
  const note = el('div', 'dialog-error', `Skaneeriti kood ${code.slice(0, 40)}. Summa jäi samaks ja midagi ei lisatud.`);
  note.id = 'scan-note'; note.setAttribute('role', 'alert');
  input.after(note);
  input.addEventListener('input', () => note.remove(), { once: true });
});

function changeQuantity(p, lineId, delta) {
  if (paymentLocked()) { announce('Pooleli makse: lõpeta see enne ostukorvi muutmist.'); return; }
  if (delta > 0 && p.open_price) { openFreeAmountDialog(p); return; }   // a typed amount: + adds another amount, − removes the line
  if (delta > 0 && p.sold_out) { soldOutNotice(`${p.name} on otsas.`); return; }
  editLines((lines) => {
    const ln = lines.find((x) => x.line_id === lineId);
    if (!ln) return false;
    const n = ln.quantity + delta;
    if (n < sentOf(ln)) { setOrderMessage(p.open_price ? 'Kööki saadetud rida ei saa eemaldada.' : 'Kööki saadetud kogust ei saa vähendada.', 'error'); return false; }
    if (n > 999) return false;
    if (n <= 0) lines.splice(lines.indexOf(ln), 1); else ln.quantity = n;
    return true;
  });
}

/** The office took the counter's discount out of use: the sale goes on without it, and the person sees why the sum changed. */
function dropOff() {
  const own = ownOffs(), name = own.length ? null : S.off?.name;
  S.off = null; S.offLost = false; for (const ln of own) delete ln.off;
  soldOutNotice(own.length ? 'Kontor on soodustusi muutnud. Summa on nüüd ilma soodustuseta, vali vajadusel uuesti.'
    : `Soodustus${name ? ` „${name}“` : ''} siin enam ei kehti. Summa on nüüd ilma selleta.`); cartChanged();
}

/** A manager's word was for the sale as it stood. */
function loseApproved(gone) {
  let lost = false;
  if (S.mode === 'express' && S.off?.approved && gone(S.off)) { S.off = null; S.offLost = true; lost = true; for (const ln of ownOffs()) if (!ln.off.pct) delete ln.off; }
  if (S.mode === 'express') for (const ln of ownOffs()) if (ln.off.approved && gone(ln.off)) { delete ln.off; S.offLost = true; lost = true; }
  if (lost) announce('Korv muutus: juhataja soodustus vajab uut kinnitust.');
  return lost;
}

function cartChanged() {
  loseApproved((o) => o.sig !== counterSig());
  saveBasket(); drawBasket(); scheduleQuote(); }   // saved at once, drawn when no button is held

// ------------------------------------------------- kitchen note per line
// Owner 07.12: "ilma sibulata". Quick chips for the usual requests plus free text;
// on a table bill the note is saved on the server line (locked once the kitchen has it).
const NOTE_CHIPS = ['ilma sibulata', 'gluteenivaba', 'laktoosivaba', 'vegan', 'kaasa', 'vähem vürtsikas', 'kaste eraldi', 'kiire'];

async function openNoteDialog(p, lineId) {
  if (paymentLocked()) { announce('Pooleli makse: lõpeta see enne ostukorvi muutmist.'); return; }
  // Taps still on their way to the bill count too: the dialog says how many units there are.
  if (S.mode === 'tables') { await S.orderQueue; if (!$('modal').hidden || paymentLocked()) return; }
  const line = findLine(lineId);
  if (!line) return;
  const sent = sentOf(line), free = line.quantity - sent;
  openModal((c) => {
    c.replaceChildren();
    const title = el('h2', null, `Märkus köögile`); title.id = 'dialog-title';
    c.append(title, el('p', 'muted', sent ? `${p.name} – köögis on juba ${sent} tk, need jäävad nii. Märkus läheb järgmisele ${free} tükile.`
      : `${p.name} – köök näeb seda piletil rea all.`));
    const input = el('input', 'tender-input'); input.id = 'note-input'; input.setAttribute('aria-labelledby', 'dialog-title'); input.maxLength = 140; input.autocomplete = 'off';
    input.placeholder = 'nt ilma sibulata'; input.value = line.note || '';
    const chips = el('div', 'note-chips');
    for (const t of NOTE_CHIPS) {
      const b = el('button', null, t); b.type = 'button';
      b.addEventListener('click', () => {
        const cur = input.value.trim();
        if (!cur.split(', ').includes(t)) input.value = (cur ? `${cur}, ${t}` : t).slice(0, 140);
        input.focus();
      });
      chips.append(b);
    }
    const save = el('button', 'primary-btn', free > 1 ? `Märkus kõigile (${free} tk)` : 'Salvesta märkus'); save.type = 'button'; save.id = 'note-save';
    // "Üks burger sibulata, teine tavaline": one unit gets the note and a line of its own.
    const one = el('button', 'secondary-btn', 'Ainult ühele (1 tk)'); one.type = 'button'; one.id = 'note-one';
    one.hidden = free < 2;
    const clear = el('button', 'secondary-btn', 'Eemalda märkus'); clear.type = 'button'; clear.id = 'note-clear';
    clear.hidden = !line.note;
    const apply = (value, units) => {
      const note = value.replace(/[\u0000-\u001f\u007f]/g, ' ').trim().slice(0, 140) || null;
      editLines((lines) => {
        if (note === (lines.find((x) => x.line_id === lineId)?.note || null)) return false;   // says the same already
        const { error } = changeUnits(lines, lineId, units, { note });
        if (error) soldOutNotice(error);
        return !error;
      }, note ? `Märkus lisatud: ${note}` : 'Märkus eemaldatud');
      closeModal();
    };
    save.addEventListener('click', () => apply(input.value, free));
    one.addEventListener('click', () => apply(input.value, 1));
    clear.addEventListener('click', () => apply('', free));
    // The same key press must not reach the button that gets the focus back when the dialog closes (F131).
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); apply(input.value, free); } });
    c.append(input, chips, save, one, clear);
    input.focus();
  });
}

// ---------------------------------------------------------------- paid extras
// Owner 29.12: bacon on the burger. The office says what is offered with a product. A tap on the menu adds the
// dish at once; the extra is added from its line, to all units or to one of them ("üks peekoniga, teine tavaline").
async function openExtrasDialog(p, lineId) {
  if (paymentLocked()) { announce('Pooleli makse: lõpeta see enne ostukorvi muutmist.'); return; }
  if (S.mode === 'tables') { await S.orderQueue; if (!$('modal').hidden || paymentLocked()) return; }
  const line = findLine(lineId);
  const sent = sentOf(line), free = line ? line.quantity - sent : 0;
  if (free < 1) return;
  const was = extraRows(line);
  const n = new Map(was.map((x) => [x.id, x.n]));
  // What the line has stays choosable although the office offers it no more.
  const rows = [...new Set([...(p.extras || []), ...n.keys()])].map((id) => {
    const x = product(id), has = was.find((w) => w.id === id);
    return x || has ? { id, name: x?.name || has.name, price: has?.price ?? x.price_cents, out: !x || x.sold_out, had: has?.n || 0 } : null;
  }).filter(Boolean);
  openModal((c) => {
    const title = el('h2', null, 'Lisandid'); title.id = 'dialog-title';
    const list = el('div', 'variant-list'); list.setAttribute('role', 'group'); list.setAttribute('aria-label', `${p.name}: lisandid`);
    const full = el('p', 'muted'); full.id = 'extras-full'; full.setAttribute('role', 'status');
    const drawn = rows.map((x) => {
      const row = el('div', 'extra-row'); row.dataset.extra = x.name;
      const add = el('button', 'variant-option'); add.type = 'button';
      const minus = el('button', 'qty-btn', '−'); minus.type = 'button'; minus.setAttribute('aria-label', `Vähem: ${x.name}`);
      const count = el('span', 'qty-count');
      add.append(el('span', 'variant-name', x.name), el('span', 'variant-price', `${x.out ? 'OTSAS · ' : '+'}${formatEuro(x.price)}`));
      add.addEventListener('click', () => { n.set(x.id, (n.get(x.id) || 0) + 1); draw(); });
      minus.addEventListener('click', () => { n.set(x.id, n.get(x.id) - 1); draw(); if (minus.disabled) add.focus(); });
      row.append(add, minus, count); list.append(row);
      return () => {
        const has = n.get(x.id) || 0, all = [...n.values()].reduce((a, b) => a + b, 0);
        row.classList.toggle('chosen', has > 0);
        add.setAttribute('aria-label', `Lisa: ${x.name}, ${formatEuro(x.price)}${has ? `, valitud ${has}` : ''}`);
        add.disabled = all >= MAX_EXTRAS || (x.out && has >= x.had);
        minus.disabled = has < 1; count.textContent = String(has);
        full.textContent = all >= MAX_EXTRAS ? `Ühel tootel saab olla kuni ${MAX_EXTRAS} lisandit.` : '';
      };
    });
    const draw = () => drawn.forEach((d) => d());
    const apply = (units) => {
      const extras = [...n].flatMap(([id, k]) => Array(k).fill(id));
      closeModal();
      if (String(extraIds({ extras })) === String(extraIds(line))) return;            // says the same already
      editLines((lines) => {
        const { error } = changeUnits(lines, lineId, units, { extras });
        if (error) soldOutNotice(error);
        return !error;
      }, `${p.name}: lisandid muudetud`);
    };
    const save = el('button', 'primary-btn', free > 1 ? `Kõigile (${free} tk)` : 'Valmis'); save.type = 'button'; save.id = 'extras-save';
    const one = el('button', 'secondary-btn', 'Ainult ühele (1 tk)'); one.type = 'button'; one.id = 'extras-one'; one.hidden = free < 2;
    const cancel = el('button', 'secondary-btn', 'Loobu'); cancel.type = 'button'; cancel.addEventListener('click', closeModal);
    save.addEventListener('click', () => apply(free));
    one.addEventListener('click', () => apply(1));
    draw();
    c.append(title, el('p', 'muted', sent ? `${p.name} – köögis on juba ${sent} tk, need jäävad nii. Valik läheb järgmisele ${free} tükile.`
      : `${p.name} – hind on ühe tüki kohta.`), list, full, save, one, cancel);
  });
  document.querySelector('.extra-row .variant-option:not([disabled])')?.focus();
}

// ------------------------------------------------------------- line discounts
// Owner 07.12 ("allahindlus"): % off one line with a reason. Up to the POS limit the waiter
// decides; above it a DIFFERENT manager types their PIN. 100 % = on the house.
const DISCOUNT_PCTS = [5, 10, 15, 20, 25, 50, 100];
const DISCOUNT_REASONS = [['STAFF', 'Töötaja'], ['REGULAR', 'Püsiklient'], ['COMPLAINT', 'Heastamine'],
  ['PROMO', 'Kampaania'], ['OTHER', 'Muu põhjus']];
const discountLabel = (d) => d.discount_name || (d.discount_reason === 'OTHER' && d.discount_text) || (DISCOUNT_REASONS.find(([c]) => c === d.discount_reason)?.[1] || '').toLowerCase();
const discountLimit = () => S.discounting?.order?.discount_free_pct ?? S.order?.discount_free_pct ?? 10;
const isManager = () => (AUTH.me?.roles || []).some((r) => r === 'manager' || r === 'owner');
const needsManager = (d, pct) => AUTH.mode === 'server' && !isManager() && (d.named ? d.named.needs_manager : pct > discountLimit());
/** The most the office lets a product be put down (owner 30.12): 0 = never. */
const mostOff = (pid, ln = null) => (atTimePrice(pid, ln) ? 0 : product(pid)?.discount_max_pct ?? 100);
/** A time price takes no other discount: on a bill by when the line was ordered, at the counter by now. */
const atTimePrice = (pid, ln = null) => Boolean(S.mode === 'tables' && ln ? ln.at_time_price : product(pid)?.at_time_price);
const isFor = (n, pid) => !n.product_ids || n.product_ids.includes(pid);
/** The bill's own discount to show on its button: every line that may have it has the same one. */
function billOff(lines) {
  lines = lines.filter((x) => !x.combo);                     // a combo has its price already
  const given = lines.filter((x) => x.discount_pct); const top = given.sort((a, b) => b.discount_pct - a.discount_pct)[0];
  if (!top) return null;
  const same = (x) => (x.discount_name || null) === (top.discount_name || null) && x.discount_reason === top.discount_reason;
  const named = S.discounts.find((n) => n.name === top.discount_name);
  return lines.every((x) => (x.discount_pct ? same(x) && x.discount_pct === Math.min(top.discount_pct, mostOff(x.product_id, x))
    : !mostOff(x.product_id, x) || (named && !isFor(named, x.product_id)))) ? top : null;
}
/** The named discounts that mean something here: on this line, or for at least one product of the bill. */
const namedFor = (d) => S.discounts.filter((n) => (d.whole ? d.goods.some((g) => mostOff(g.id, g.line) && isFor(n, g.id))
  : isFor(n, d.product.id) && (n.up_to ? mostOff(d.product.id, findLine(d.lineId)) > 0 : n.pct <= mostOff(d.product.id, findLine(d.lineId)))));
const namedOf = (line) => S.discounts.find((n) => n.name === line?.discount_name) || null;
/** What the person has chosen, as ``askBody`` wants it. */
const chosen = (d, pct) => ({ pct, id: d.named?.id, name: d.named?.name, reason: d.reason, text: d.text });

function openDiscountDialog(p, lineId) {
  if (paymentLocked()) { announce('Pooleli makse: lõpeta see enne arve muutmist.'); return; }
  if (S.mode !== 'tables' || !S.order) return;
  const cur = findLine(lineId);
  if (!cur) return;
  S.discounting = { orderId: S.order.id, product: p, lineId, name: lineName(p, cur), pct: cur.discount_pct || null, reason: cur.discount_reason || '',
    text: cur.discount_text || '', approverId: '', approverPin: '', approvalId: null, state: 'edit', error: '', had: Boolean(cur.discount_pct),
    named: namedOf(cur), other: Boolean(cur.discount_pct && !cur.discount_name) };
  openModal((c) => renderDiscount(c));
}

/** The whole bill of a table, or the counter's sale (owner 29.12): the same percentage off every line now on it. */
async function openBillDiscount() {
  if (paymentLocked()) { announce('Pooleli makse: lõpeta see enne arve muutmist.'); return; }
  if (S.orderBusy || !cartLines().length) return;
  const counter = S.mode === 'express';
  if (!counter && S.order?.status !== 'open') return;
  const lines = counter ? [] : S.order.lines;
  const same = counter ? offLine() : billOff(lines);
  const d = { whole: true, counter, order: null, orderId: S.order?.id, pct: same?.discount_pct || null, reason: same?.discount_reason || '',
    text: same?.discount_text || '', approverId: '', approverPin: '', approvalId: null, state: 'edit', error: '',
    replaces: counter ? ownOffs().length > 0 : !same && lines.some((x) => x.discount_pct), had: Boolean(same) || lines.some((x) => x.discount_pct) || (counter && ownOffs().length > 0),
    named: namedOf(same), other: Boolean(same && !same.discount_name), goods: cartLines().filter((x) => !x.line.combo).map(({ product: p, line }) => ({ id: p.id, line })) };
  if (counter) {
    // The server's hidden bill of this counter: the discount and a manager's word are given on it.
    const left = waitWindow();
    S.orderBusy = true;
    try { d.order = await writeCounterOrder(); }
    catch (e) { if (!left()) openModal((c) => c.replaceChildren(stateBox('error', `Soodustust ei saa anda: ${e.message}`))); return; }
    finally { S.orderBusy = false; if (left()) drawBasket(); }
    if (left()) return;
    if (d.order.status !== 'open') { openModal((c) => c.replaceChildren(stateBox('error', 'Osa arvest on juba makstud: soodustust enam ei muudeta.'))); return; }
  }
  S.discounting = d;
  openModal((c) => renderDiscount(c));
}

/** At the counter the same dialog says what the discount is for: the whole sale or one line of it (owner 30.12). */
function discountTargets(d, busy) {
  const lines = cartLines().filter((x) => !x.line.combo); if (!d.counter || lines.length < 2) return null;
  const box = el('div', 'discount-for'); box.setAttribute('role', 'group'); box.setAttribute('aria-label', 'Millele soodustus antakse');
  const one = (text, on, pick, off, can = true) => {
    const b = el('button', on ? 'selected' : null); b.type = 'button'; b.setAttribute('aria-pressed', String(on)); b.disabled = busy || !can;
    b.append(el('strong', null, text), ...(off ? [el('span', null, off)] : [])); b.addEventListener('click', pick); box.append(b); return b;
  };
  const go = (next) => { S.discounting = { ...d, pct: null, reason: '', text: '', named: null, other: false, approvalId: null, state: 'edit', error: '', ...next }; renderDiscount($('modal-content')); };
  const fill = (o) => ({ pct: o?.discount_pct || null, reason: o?.discount_reason || '', text: o?.discount_text || '', named: namedOf(o), other: Boolean(o && !o.discount_name), had: Boolean(o) });
  one('Kogu müük', d.whole, () => go({ whole: true, product: null, lineId: null, ...fill(offLine()), had: Boolean(S.off || ownOffs().length) }), S.off ? `−${S.off.pct} %` : '').dataset.for = 'all';
  for (const { product: p, line, quantity } of lines) {
    const off = counterLineOff(line), most = mostOff(p.id);
    one(`${quantity > 1 ? `${quantity} × ` : ''}${lineName(p, line)}`, !d.whole && d.lineId === line.line_id,
      () => go({ whole: false, product: p, lineId: line.line_id, name: lineName(p, line), ...fill(off) }), off ? `−${off.discount_pct} %` : most ? '' : atTimePrice(p.id) ? 'ajahind' : 'soodustuseta', most > 0 || Boolean(off)).dataset.for = String(line.line_id);
  }
  return box;
}

const asLine = (o, pct = o.pct) => ({ discount_pct: pct, discount_name: o.name, discount_reason: o.reason, discount_text: o.text });
/** What a counter line is put down by: its own discount, else its share of the sale's. */
function counterLineOff(ln) {
  if (ln.combo) return null;
  if (ln.off) return ln.off.pct ? asLine(ln.off) : null;
  const named = S.off?.id ? S.discounts.find((n) => n.id === S.off.id) : null;
  const pct = S.off && (!named || isFor(named, ln.product_id)) ? Math.min(S.off.pct, mostOff(ln.product_id)) : 0;
  return pct ? asLine(S.off, pct) : null;
}

const offLine = () => S.off && asLine(S.off);

async function submitBillDiscount(pct) {
  const d = S.discounting;
  if (!d || d.state === 'sending') return;
  const draw = () => { if (S.discounting === d) renderDiscount($('modal-content')); };
  S.orderQueue = S.orderQueue.then(async () => {
    const o = d.counter ? d.order : S.order;
    if (!o || (!d.counter && o.id !== d.orderId)) { d.state = 'error'; d.error = 'arve on vahetunud'; draw(); return; }
    const want = pct ? { version: o.version, ...askBody(chosen(d, pct)) } : { version: o.version, pct: null };
    const asks = Boolean(pct) && needsManager(d, pct);
    d.state = 'sending'; d.error = ''; draw();
    S.orderBusy = true;
    try {
      const headers = {};
      if (asks) {
        const { data } = await api('/api/v1/auth/approvals', { method: 'POST', body: { action: 'bill_discount', ...approverBody(d), request: { order_id: o.id, ...want } } })
          .catch((e) => { if (e.code !== 'order_changed') e.message = `juhataja kinnitus ebaõnnestus: ${e.message}`; throw e; });
        headers['X-Approval-Id'] = data.approval_id;
      }
      const { data } = await api(`/api/v1/orders/${o.id}/discount`, { method: 'PUT', body: want, headers });
      if (d.counter) {
        S.off = pct ? { ...chosen(d, pct), text: d.reason === 'OTHER' ? d.text.trim() : '', approved: asks, sig: counterSig() } : null;
        S.offLost = false; for (const ln of ownOffs()) delete ln.off;               // the server put it on every line
        S.written = { ...S.written, sig: saleSig(), orderId: data.id, version: data.version };
      } else if (S.order?.id === data.id) S.order = data;
      S.discounting = null; closeModal();
      const without = [...new Set(data.lines.filter((x) => !x.discount_pct).map((x) => product(x.product_id)?.name).filter(Boolean))];
      const said = pct ? `${d.named ? `${d.named.name} ${pct} %` : `Soodustus ${pct} %`} antud${without.length ? `. Soodustuseta: ${without.join(', ')}.` : ' kogu arvele.'}` : 'Soodustus eemaldatud kogu arvelt.';
      if (d.counter) { announce(said); cartChanged(); } else setOrderMessage(said, 'ok');
    } catch (e) {
      d.state = 'error'; d.error = e.message;
      if (e instanceof ApiError && e.code === 'order_changed') {
        d.error = 'arvet muudeti vahepeal – vaata summa üle ja proovi uuesti';
        if (d.counter) d.order = await writeCounterOrder(); else { S.orderGen++; await reloadOrder(); }
      } else if (await refusedOff(e, d)) return;
      draw();
    } finally { d.approverPin = ''; S.orderBusy = false; }
    if (!d.counter) refreshTableView();
  }).catch(() => { S.orderBusy = false; });
}

function renderDiscount(c) {
  const d = S.discounting; if (!d) return;
  const submit = d.whole ? submitBillDiscount : submitDiscount;
  c.replaceChildren();
  const busy = d.state === 'sending';
  const title = el('h2', null, d.counter ? (d.whole ? 'Soodustus kogu müügile' : `Soodustus: ${d.name}`) : d.whole ? 'Soodustus kogu arvele' : `Soodustus: ${d.name}`); title.id = 'dialog-title';
  const limit = discountLimit();
  const most = d.whole ? 100 : mostOff(d.product.id, findLine(d.lineId)); const named = namedFor(d);
  const targets = discountTargets(d, busy);
  c.append(title, ...(targets ? [targets] : []));
  if (d.whole) {
    const names = (rows, say) => [...new Set(rows.map(say))], off = (g) => mostOff(g.id, g.line);
    const none = names(d.goods.filter((g) => !off(g)), (g) => `${product(g.id).name}${atTimePrice(g.id, g.line) ? ' (ajahind)' : ''}`);
    const less = names(d.goods.filter((g) => off(g) > 0 && off(g) < 100), (g) => `${product(g.id).name} kuni ${off(g)} %`);
    const said = [none.length ? `Soodustuseta: ${none.join(', ')}.` : '', less.length ? `Piiriga: ${less.join(', ')}.` : ''].filter(Boolean).join(' ');
    if (said) c.append(el('p', 'muted discount-less', said));
  } else if (most < 100) c.append(el('p', 'muted discount-less', most ? `Sellele tootele on lubatud kuni ${most} %.` : atTimePrice(d.product.id, findLine(d.lineId)) ? 'Tootel on ajahind, sellele soodustust ei lisata.' : 'Sellele tootele soodustust ei anta.'));
  if (named.length) {
    const list = el('div', 'discount-named'); list.setAttribute('role', 'group'); list.setAttribute('aria-label', 'Soodustused');
    for (const n of named) {
      const b = el('button', d.named?.id === n.id ? 'selected' : null); b.type = 'button'; b.dataset.discountId = String(n.id);
      b.append(el('strong', null, n.name), el('span', null, `${n.up_to ? 'kuni ' : '−'}${n.pct} %`));
      b.setAttribute('aria-pressed', String(d.named?.id === n.id)); b.disabled = busy;
      b.addEventListener('click', () => {
        d.named = n; d.other = false; d.reason = ''; d.approvalId = null; d.pct = n.up_to ? null : n.pct; d.state = 'edit';
        if (!n.up_to && !needsManager(d, n.pct)) submit(n.pct); else renderDiscount(c);     // nothing left to say: one press gives it
      });
      list.append(b);
    }
    c.append(list);
  }
  const up = d.named?.up_to; const own = most > 0 && (!named.length || d.other);
  if (named.length && most > 0 && !d.other) {
    const b = el('button', 'secondary-btn', 'Muu soodustus'); b.type = 'button'; b.id = 'discount-other'; b.disabled = busy;
    b.addEventListener('click', () => { d.other = true; d.named = null; d.pct = null; renderDiscount(c); });
    c.append(b);
  }
  if (own) c.append(el('p', 'muted', AUTH.mode === 'server' ? `Kuni ${limit} % annad ise, suurema soodustuse kinnitab teine juhataja.` : d.whole ? 'Soodustus kehtib kõigile praegustele ridadele.' : 'Soodustus kehtib selle rea kogu kogusele.'));
  if (d.replaces && d.whole) c.append(el('p', 'muted', 'Ridadel juba antud soodustused asendatakse sellega.'));
  const pcts = el('div', 'note-chips discount-pcts'); pcts.setAttribute('role', 'group'); pcts.setAttribute('aria-label', 'Protsent');
  const roof = Math.min(most, up ? d.named.pct : 100);
  for (const v of DISCOUNT_PCTS.includes(roof) ? DISCOUNT_PCTS.filter((x) => x <= roof) : [...DISCOUNT_PCTS.filter((x) => x < roof), roof]) {
    const b = el('button', d.pct === v ? 'selected' : null, v === 100 ? 'Tasuta (100 %)' : `${v} %`); b.type = 'button';
    b.dataset.pct = String(v); b.setAttribute('aria-pressed', String(d.pct === v)); b.disabled = busy;
    b.addEventListener('click', () => { d.pct = v; d.approvalId = null; if (up && !needsManager(d, v)) submit(v); else renderDiscount(c); });
    pcts.append(b);
  }
  const reasons = el('div', 'note-chips discount-reasons'); reasons.setAttribute('role', 'group'); reasons.setAttribute('aria-label', 'Põhjus');
  for (const [code, label] of DISCOUNT_REASONS) {
    const b = el('button', d.reason === code ? 'selected' : null, label); b.type = 'button';
    b.dataset.reason = code; b.setAttribute('aria-pressed', String(d.reason === code)); b.disabled = busy;
    b.addEventListener('click', () => { d.reason = code; d.approvalId = null; renderDiscount(c); });
    reasons.append(b);
  }
  if (up) c.append(el('div', 'section-label', `${d.named.name}: vali protsent`), pcts);
  if (own) c.append(el('div', 'section-label', 'Protsent'), pcts, el('div', 'section-label', 'Põhjus (kohustuslik)'), reasons);
  const ok = el('button', 'primary-btn', d.pct ? `Anna soodustus ${d.pct} %` : 'Vali protsent'); ok.type = 'button'; ok.id = 'discount-save';
  const needs = () => Boolean(d.pct) && needsManager(d, d.pct);
  const valid = () => Boolean(d.pct) && Boolean(d.named || d.reason) && (d.reason !== 'OTHER' || d.text.trim().length >= 3)
    && (!needs() || Boolean(d.approvalId) || approverReady(d));
  if (d.reason === 'OTHER') {
    const t = el('input', 'tender-input'); t.id = 'discount-text'; t.maxLength = 140; t.autocomplete = 'off';
    t.placeholder = 'Kirjelda põhjust'; t.value = d.text; t.disabled = busy;
    t.addEventListener('input', () => { d.text = t.value; d.approvalId = null; ok.disabled = !valid(); });
    c.append(t);
  }
  if (needs() && !busy) c.append(approvalFields(d, () => { ok.disabled = !valid(); }));
  if (busy) c.append(stateBox('busy', 'Salvestan soodustust…'));
  if (d.state === 'error') c.append(stateBox('error', `Soodustust ei salvestatud: ${d.error}`));
  ok.disabled = busy || !valid();
  ok.addEventListener('click', () => submit(d.pct));
  if (own || needs()) c.append(ok);
  if (d.had) {
    const rm = el('button', 'secondary-btn', 'Eemalda soodustus'); rm.type = 'button'; rm.id = 'discount-remove'; rm.disabled = busy;
    rm.addEventListener('click', () => submit(null));
    c.append(rm);
  }
}

/** The office has changed what may be given since this till last asked: ask again and show what holds now. */
async function refusedOff(e, d) {
  if (!(e instanceof ApiError && e.code === 'discount_refused')) return false;
  d.error = 'kontor on soodustusi muutnud. Vali uuesti'; d.named = null; d.pct = null; d.other = false; d.approvalId = null;
  try { await loadProducts(); } catch { /* the refusal stands; the lists are asked again later */ }
  if (S.discounting === d) renderDiscount($('modal-content'));
  return true;
}

/** Setting the same discount twice changes nothing, so a retry is always safe. */
function submitDiscount(pct) {
  const d = S.discounting;
  if (!d || d.state === 'sending') return;
  S.orderQueue = S.orderQueue.then(async () => {
    const o = d.counter ? d.order : S.order, ln = d.counter ? findLine(d.lineId) : null;
    const lineId = d.counter ? S.written?.ids?.[d.lineId] : d.lineId;       // the counter's line on the server's hidden bill
    if (!o || (!d.counter && o.id !== d.orderId) || (d.counter && (!ln || !lineId))) { d.state = 'error'; d.error = 'arve on vahetunud'; renderDiscount($('modal-content')); return; }
    const want = pct ? askBody(chosen(d, pct)) : { pct: null }, asks = Boolean(pct) && needsManager(d, pct);
    d.state = 'sending'; d.error = '';
    renderDiscount($('modal-content'));
    const headers = {};
    if (asks) {
      if (!d.approvalId) {
        try {
          const { data } = await api('/api/v1/auth/approvals', { method: 'POST', body: {
            action: 'discount', ...approverBody(d), request: { order_id: o.id, product_id: d.product.id, line_id: lineId, ...want } } });
          d.approvalId = data.approval_id;
        } catch (e) {
          d.state = 'error'; d.error = `juhataja kinnitus ebaõnnestus: ${e.message}`;
          renderDiscount($('modal-content')); return;
        } finally { d.approverPin = ''; }
      }
      headers['X-Approval-Id'] = d.approvalId;
    }
    S.orderBusy = true;
    try {
      const { data } = await api(`/api/v1/orders/${o.id}/lines/${d.product.id}/discount`, { method: 'PUT', body: { version: o.version, line_id: lineId, ...want }, headers });
      if (d.counter) {
        if (pct) ln.off = { ...chosen(d, pct), text: d.reason === 'OTHER' ? d.text.trim() : '', approved: asks, sig: counterSig() };
        else if (S.off) ln.off = { pct: 0 }; else delete ln.off;
        S.offLost = false; S.written = { ...S.written, sig: saleSig(), orderId: data.id, version: data.version };
      } else if (S.order?.id === data.id) S.order = data;
      S.discounting = null; closeModal();
      const said = pct ? `${d.named?.name || 'Soodustus'} ${pct} % antud: ${d.name}.` : `Soodustus eemaldatud: ${d.name}.`;
      if (d.counter) { S.orderBusy = false; announce(said); cartChanged(); } else setOrderMessage(said, 'ok');
    } catch (e) {
      d.state = 'error'; d.error = e instanceof ApiError && e.code === 'order_changed' ? 'arvet muudeti teises seadmes – proovi uuesti' : e.message;
      d.approvalId = null;
      if (e instanceof ApiError && e.code === 'order_changed') {
        if (d.counter) { d.error = 'arvet muudeti vahepeal – proovi uuesti'; d.order = await writeCounterOrder().catch((x) => { d.error = x.message; return d.order; }); }
        else { S.orderGen++; await reloadOrder(); }
      }
      if (await refusedOff(e, d)) return;
      if (S.discounting === d) renderDiscount($('modal-content'));
    } finally { S.orderBusy = false; }
    if (!d.counter) refreshTableView();
  }).catch(() => { S.orderBusy = false; });
}

// ------------------------------------------------ move a bill / merge two bills
// Owner 07.12: guests change tables (the whole bill moves, kitchen history too) and two
// tables pay together (one bill's lines join the other's). Money never moves here.
function openTableMoveDialog() {
  if (paymentLocked()) { announce('Pooleli makse: lõpeta see enne laua vahetamist.'); return; }
  if (S.mode !== 'tables' || !S.order) return;
  S.moving = { orderId: S.order.id, target: null, kind: null, state: 'pick', error: '', split: false, qty: {} };
  openModal((c) => renderTableMove(c));
  loadTables().then(() => { if (S.moving?.state === 'pick') renderTableMove($('modal-content')); });
}

function renderTableMove(c) {
  const m = S.moving, o = S.order; if (!m || !o) return;
  c.replaceChildren();
  const busy = m.state === 'sending';
  const partly = o.status === 'partially_paid';
  const title = el('h2', null, `Tõsta või ühenda: ${o.table_name}`); title.id = 'dialog-title';
  c.append(title);
  // Owner 08.12 ("jaga arve toodete järgi"): the whole bill, or only some guests' items.
  const units = unitsOf(o.lines);
  if (!partly && units > 1) {
    const tabs = el('div', 'kds-filter move-mode'); tabs.setAttribute('role', 'group'); tabs.setAttribute('aria-label', 'Mida tõsta');
    for (const [v, txt] of [[false, 'Kogu arve'], [true, 'Valitud tooted']]) {
      const b = el('button', m.split === v ? 'active' : '', txt); b.type = 'button'; b.dataset.moveMode = v ? 'split' : 'all';
      b.setAttribute('aria-pressed', String(m.split === v)); b.disabled = busy;
      b.addEventListener('click', () => { m.split = v; m.target = null; m.kind = null; m.state = 'pick'; m.error = ''; renderTableMove(c); });
      tabs.append(b);
    }
    c.append(tabs);
  }
  if (m.split) {
    c.append(el('p', 'muted', 'Vali tooted, mis lähevad teise lauda (nt kes maksab eraldi). Köögiinfo liigub kaasa, raha ei liigu.'));
    const list = el('ul', 'cart-items split-items');
    for (const row of rowsOf(o.lines)) {
      const q = m.qty[row.lines[0].line_id] || 0, name = rowName(row);
      const set = (n) => { for (const ln of row.lines) m.qty[ln.line_id] = n; m.state = 'pick'; renderTableMove(c); };
      const li = el('li', 'cart-row'); li.dataset.product = row.combo?.name || product(row.lines[0].product_id)?.name || String(row.lines[0].product_id);
      const ctr = el('div', 'cart-controls');
      const minus = el('button', 'qty-btn', '−'); minus.type = 'button'; minus.setAttribute('aria-label', `Vähem: ${name}`);
      const plus = el('button', 'qty-btn', '+'); plus.type = 'button'; plus.setAttribute('aria-label', `Rohkem: ${name}`);
      minus.disabled = busy || q <= 0; plus.disabled = busy || q >= row.quantity;
      minus.addEventListener('click', () => set(q - 1));
      plus.addEventListener('click', () => set(q + 1));
      ctr.append(minus, el('span', 'qty-count', `${q} / ${row.quantity}`), plus);
      li.append(el('span', 'cart-name', name), ctr);
      list.append(li);
    }
    c.append(list);
  } else {
    c.append(el('p', 'muted', 'Vaba laud: arve liigub sinna koos köögiinfoga. Laud, kus on arve: see arve liidetakse sinna ja tasutakse ühena.'));
    if (partly) c.append(el('p', 'muted', 'Osaliselt tasutud arvet saab tõsta ainult vabasse lauda.'));
  }
  const grid = el('div', 'table-grid move-grid'); grid.setAttribute('role', 'group'); grid.setAttribute('aria-label', 'Siht-laud');
  for (const tb of S.tables) {
    if (tb.id === o.table_id) continue;
    const oo = tb.open_order, count = oo?.item_count || 0, taken = count > 0;
    const blocked = taken && (oo.status === 'partially_paid' || partly);   // also for items: money stays put
    const b = el('button', `table-card${taken ? ' occupied' : ''}${m.target?.id === tb.id ? ' selected' : ''}`); b.type = 'button';
    b.dataset.table = tb.code; b.dataset.action = taken ? 'merge' : 'move';
    b.setAttribute('aria-pressed', String(m.target?.id === tb.id));
    b.append(el('strong', null, tb.name), el('small', null, !taken ? (m.split ? 'Vaba · uus arve' : 'Vaba · tõsta siia')
      : oo.status === 'partially_paid' ? 'Osaliselt tasutud' : m.split ? `Lisa arvele · ${count} tk` : `Ühenda · ${count} tk`));
    b.disabled = busy || blocked;
    b.addEventListener('click', () => { m.target = tb; m.kind = taken ? 'merge' : 'move'; m.state = 'pick'; m.error = ''; renderTableMove(c); });
    grid.append(b);
  }
  c.append(grid);
  const picked = Object.values(m.qty).reduce((n, q) => n + q, 0);
  const everything = m.split && o.lines.every((ln) => (m.qty[ln.line_id] || 0) === ln.quantity);
  if (busy) c.append(stateBox('busy', m.split ? 'Tõstan tooteid…' : m.kind === 'merge' ? 'Ühendan arveid…' : 'Tõstan arvet…'));
  if (m.state === 'error') c.append(stateBox('error', `Ei õnnestunud: ${m.error}`));
  if (everything) c.append(stateBox('error', 'Kõik tooted valitud – vali „Kogu arve“.'));
  const ok = el('button', 'primary-btn', m.split
    ? (!picked ? 'Vali tooted' : !m.target ? 'Vali laud' : `Tõsta ${picked} toodet lauda ${m.target.name}`)
    : !m.target ? 'Vali laud'
    : m.kind === 'merge' ? `Ühenda arve lauda ${m.target.name}` : `Tõsta lauda ${m.target.name}`);
  ok.type = 'button'; ok.id = 'table-move-confirm'; ok.disabled = busy || !m.target || (m.split && (!picked || everything));
  ok.addEventListener('click', submitTableMove);
  c.append(ok);
}

const MOVE_ERRORS = { table_occupied: 'sellel laual on vahepeal arve – vali see uuesti, et arved ühendada',
  lines_conflict: 'samal tootel on arvetel erinev soodustus – tee see enne samaks või tasuge need arved eraldi',
  order_not_open: 'osaliselt tasutud arvet ei ühendata', order_changed: 'arvet muudeti teises seadmes – proovi uuesti' };

function submitTableMove() {
  const m = S.moving;
  if (!m || m.state === 'sending' || !m.target) return;
  S.orderQueue = S.orderQueue.then(async () => {
    const o = S.order;
    if (!o || o.id !== m.orderId) { m.state = 'error'; m.error = 'arve on vahetunud'; renderTableMove($('modal-content')); return; }
    m.state = 'sending'; m.error = '';
    renderTableMove($('modal-content'));
    S.orderBusy = true;
    const from = o.table_name;
    try {
      let data;
      if (m.split) {
        const lines = o.lines.filter((ln) => m.qty[ln.line_id] > 0)
          .map((ln) => ({ product_id: ln.product_id, line_id: ln.line_id, quantity: m.qty[ln.line_id] }));
        ({ data } = await api(`/api/v1/orders/${o.id}/split`, { method: 'POST', body: { version: o.version, table_id: m.target.id, lines } }));
      } else if (m.kind === 'move') {
        ({ data } = await api(`/api/v1/orders/${o.id}/move`, { method: 'POST', body: { version: o.version, table_id: m.target.id } }));
      } else {
        const { data: dst } = await api(`/api/v1/orders/${m.target.open_order.id}`);  // its current version
        ({ data } = await api(`/api/v1/orders/${o.id}/merge`, { method: 'POST',
          body: { version: o.version, target_order_id: dst.id, target_version: dst.version } }));
      }
      S.orderGen++; S.order = data; S.tableId = data.table_id; S.kitchenPending = null; saveView();
      S.moving = null; closeModal();
      await loadTables();
      setOrderMessage(m.split ? `${Object.values(m.qty).reduce((n, q) => n + q, 0)} toodet tõsteti lauda ${m.target.name}.`
        : m.kind === 'merge' ? `${from} arve liideti: ${data.table_name}.` : `${from} tõsteti: ${data.table_name}.`, 'ok');
    } catch (e) {
      m.state = 'error'; m.target = null;
      m.error = e instanceof ApiError && e.code === 'lines_conflict' && /typed amount/.test(e.message)
        ? 'vaba summa on mõlemal arvel – tasuge need arved eraldi'
        : e instanceof ApiError && e.code === 'lines_conflict' && /amount owed/.test(e.message)
        ? (m.split ? 'jagamine muudaks makstavat summat (soodustuse ümardus) – tõsta kogu rida või maksa koos'
          : 'ühendamine muudaks makstavat summat (soodustuse ümardus) – tasuge need arved eraldi')
        : (e instanceof ApiError && MOVE_ERRORS[e.code]) || e.message;
      if (e instanceof ApiError && e.code === 'order_changed') { S.orderGen++; await reloadOrder(); }
      await loadTables();
      if (S.moving === m) renderTableMove($('modal-content'));
    } finally { S.orderBusy = false; }
    refreshTableView();
  }).catch(() => { S.orderBusy = false; });
}

// ------------------------------------------------ void after the kitchen has it
// Owner 07.12: an item the kitchen already has leaves the bill only as a void: a reason,
// a DIFFERENT manager's PIN (unless a manager does it), and a void ticket to the kitchen.
const VOID_REASONS = [['CUSTOMER_CHANGED', 'Klient loobus'], ['KITCHEN_ERROR', 'Köök tegi vea'],
  ['WRONG_ITEM', 'Vale toode'], ['OTHER', 'Muu põhjus']];
const voidNeedsApproval = () => AUTH.mode === 'server'
  && !(AUTH.me?.roles || []).some((r) => r === 'manager' || r === 'owner');

function openVoidDialog(p, lineId) {
  if (paymentLocked()) { announce('Pooleli makse: lõpeta see enne arve muutmist.'); return; }
  const line = findLine(lineId);
  if (S.mode !== 'tables' || !S.order || !sentOf(line)) return;
  const prev = S.voiding;   // an unanswered void is retried with the SAME key, never started again
  if (prev && prev.state === 'unconfirmed' && prev.orderId === S.order.id && prev.lineId === lineId) {
    openModal((c) => renderVoid(c)); return;
  }
  S.voiding = { orderId: S.order.id, product: p, lineId, name: lineName(p, line), combo: line.combo?.name, qty: 1, reason: '', text: '', key: null, sig: null, body: null,
    approverId: '', approverPin: '', approvalId: null, state: 'edit', error: '' };
  openModal((c) => renderVoid(c));
}

function renderVoid(c) {
  const v = S.voiding; if (!v) return;
  c.replaceChildren();
  const sent = Math.max(1, sentOf(findLine(v.lineId)));
  const locked = v.state === 'sending' || v.state === 'unconfirmed';
  const title = el('h2', null, `Tühista: ${v.name}`); title.id = 'dialog-title';
  c.append(title, el('p', 'muted', `Köök on selle juba saanud (${sent} tk). Köögile läheb tühistuspilet ja tühistus jääb aruandesse koos põhjusega.${v.combo ? ` Komplekt ${v.combo} lõpeb: teised tooted jäävad arvele oma hinnaga.` : ''}`));
  const ctr = el('div', 'cart-controls void-qty');
  const minus = el('button', 'qty-btn', '−'); minus.type = 'button'; minus.setAttribute('aria-label', 'Vähem');
  const plus = el('button', 'qty-btn', '+'); plus.type = 'button'; plus.setAttribute('aria-label', 'Rohkem');
  const count = el('span', 'qty-count', String(v.qty)); count.id = 'void-qty';
  minus.disabled = locked || v.qty <= 1; plus.disabled = locked || v.qty >= sent;
  minus.addEventListener('click', () => { v.qty = Math.max(1, v.qty - 1); renderVoid(c); });
  plus.addEventListener('click', () => { v.qty = Math.min(sent, v.qty + 1); renderVoid(c); });
  ctr.append(el('span', 'section-label', 'Kogus'), minus, count, plus);
  const chips = el('div', 'note-chips void-reasons'); chips.setAttribute('role', 'group'); chips.setAttribute('aria-label', 'Põhjus');
  for (const [code, label] of VOID_REASONS) {
    const b = el('button', v.reason === code ? 'selected' : null, label); b.type = 'button';
    b.dataset.reason = code; b.setAttribute('aria-pressed', String(v.reason === code)); b.disabled = locked;
    b.addEventListener('click', () => { v.reason = code; renderVoid(c); });
    chips.append(b);
  }
  c.append(ctr, el('div', 'section-label', 'Põhjus (kohustuslik)'), chips);
  const ok = el('button', 'primary-btn danger', v.state === 'unconfirmed' ? 'Proovi uuesti (sama tühistus)'
    : `Tühista ${v.qty} × ${v.name}`); ok.type = 'button'; ok.id = 'void-confirm';
  const valid = () => v.state === 'unconfirmed' || (Boolean(v.reason) && (v.reason !== 'OTHER' || v.text.trim().length >= 3)
    && (!voidNeedsApproval() || Boolean(v.approvalId) || approverReady(v)));
  if (v.reason === 'OTHER') {
    const t = el('input', 'tender-input'); t.id = 'void-text'; t.maxLength = 300; t.autocomplete = 'off';
    t.placeholder = 'Kirjelda põhjust'; t.value = v.text; t.disabled = locked;
    t.addEventListener('input', () => { v.text = t.value; ok.disabled = !valid(); });
    c.append(t);
  }
  if (voidNeedsApproval() && !locked) c.append(approvalFields(v, () => { ok.disabled = !valid(); }));
  if (v.state === 'sending') c.append(stateBox('busy', 'Saadan tühistust…'));
  if (v.state === 'unconfirmed') c.append(stateBox('unconfirmed', `Tühistuse olek on teadmata (${v.error}). Vajuta „Proovi uuesti“ – topelttühistust ei teki.`));
  if (v.state === 'error') c.append(stateBox('error', `Tühistust ei tehtud: ${v.error}`));
  ok.disabled = v.state === 'sending' || !valid();
  ok.addEventListener('click', submitVoid);
  c.append(ok);
}

function submitVoid() {
  const v = S.voiding;
  if (!v || v.state === 'sending') return;
  S.orderQueue = S.orderQueue.then(async () => {
    const o = S.order;
    if (!o || o.id !== v.orderId) { v.state = 'error'; v.error = 'arve on vahetunud'; renderVoid($('modal-content')); return; }
    const want = { product_id: v.product.id, line_id: v.lineId, quantity: v.qty, reason_code: v.reason,
      ...(v.reason === 'OTHER' ? { reason_text: v.text.trim() } : {}) };
    const sig = JSON.stringify(want);
    const retry = v.state === 'unconfirmed';
    if (!retry && (!v.key || v.sig !== sig)) { v.key = newKey(); v.sig = sig; v.approvalId = null; }
    if (!retry) v.body = { version: o.version, ...want };   // a retry re-sends exactly the same request
    v.state = 'sending'; v.error = '';
    renderVoid($('modal-content'));
    const headers = { 'Idempotency-Key': v.key };
    if (voidNeedsApproval()) {
      if (!v.approvalId) {
        try {
          const { data } = await api('/api/v1/auth/approvals', { method: 'POST', body: {
            action: 'order_void', ...approverBody(v), request: { order_id: o.id, ...want } } });
          v.approvalId = data.approval_id;
        } catch (e) {
          v.state = retry ? 'unconfirmed' : 'error'; v.error = `juhataja kinnitus ebaõnnestus: ${e.message}`;
          renderVoid($('modal-content')); return;
        } finally { v.approverPin = ''; }
      }
      headers['X-Approval-Id'] = v.approvalId;
    }
    S.orderBusy = true;
    try {
      const { data } = await api(`/api/v1/orders/${o.id}/void`, { method: 'POST', body: v.body, headers });
      if (S.order?.id === data.order.id) S.order = data.order;
      S.voiding = null; closeModal();
      setOrderMessage(`Tühistatud ${data.void.quantity} × ${data.void.name}. Köögile saadeti tühistuspilet #${data.ticket.ticket_no}.`, 'ok');
    } catch (e) {
      if (e instanceof ApiError && e.code === 'order_changed') {
        v.state = 'error'; v.error = 'arvet muudeti teises seadmes – vaata arve üle ja proovi uuesti'; v.key = null; v.approvalId = null;
        S.orderGen++; await reloadOrder();
      } else if (isUncertain(e)) { v.state = 'unconfirmed'; v.error = e.message; }   // keep the key: no double void
      else { v.state = 'error'; v.error = e.message; v.key = null; v.approvalId = null; }
      if (S.voiding === v) renderVoid($('modal-content'));
    } finally { S.orderBusy = false; }
    refreshTableView();
  }).catch(() => { S.orderBusy = false; });
}

// ------------------------------------------- free amount ("vaba summa")
// An open-price product: the cashier types the amount on a keypad. The server
// checks it is a real open-price product and within the POS limit, and computes
// the VAT; the same product added again adds to its amount (one line per bill).

function openFreeAmountDialog(p) {
  const limit = p.open_price_max_cents;
  const before = basketLines().find((ln) => ln.product_id === p.id)?.unit_price_cents || 0;
  openModal((c) => {
    const title = el('h2', null, p.name); title.id = 'dialog-title';
    const hint = el('p', 'muted', `Sisesta summa (km sees). Ülempiir ${formatEuro(limit)}${before ? ` · ostukorvis juba ${formatEuro(before)}` : ''}.`);
    const label = el('label', 'section-label', 'Summa (€)'); label.htmlFor = 'free-amount';
    const input = el('input', 'tender-input'); input.id = 'free-amount'; input.inputMode = 'decimal'; input.autocomplete = 'off';
    const pad = el('div', 'keypad'); pad.setAttribute('aria-label', 'Numbriklahvid');
    for (const k of ['1', '2', '3', '4', '5', '6', '7', '8', '9', ',', '0', '⌫']) {
      const b = el('button', 'key', k); b.type = 'button';
      if (k === '⌫') b.setAttribute('aria-label', 'Kustuta');
      b.addEventListener('click', () => {
        input.value = k === '⌫' ? input.value.slice(0, -1) : (input.value + k).slice(0, 10);
        input.focus();
      });
      pad.append(b);
    }
    const msg = el('div', 'dialog-error'); msg.setAttribute('role', 'alert');
    const ok = el('button', 'primary-btn', 'Lisa ostukorvi'); ok.type = 'button'; ok.id = 'free-amount-add';
    const add = () => {
      const cents = parseEuroInput(input.value);
      if (cents === null || cents < 1) { msg.textContent = 'Sisesta summa, nt 12,40'; return; }
      if (before + cents > limit) { msg.textContent = `Summa kokku ${formatEuro(before + cents)} ületab kassa seadetes lubatud ${formatEuro(limit)}.`; return; }
      closeModal();
      editLines((lines) => {
        const ln = lines.find((x) => x.product_id === p.id);
        if (ln) ln.unit_price_cents = before + cents; else lines.push({ product_id: p.id, quantity: 1, unit_price_cents: cents });
        return true;
      }, `${p.name} ${formatEuro(cents)} lisatud`);
    };
    ok.addEventListener('click', add);
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); add(); } });    // as in the note (F131)
    c.append(title, hint, label, input, pad, msg, ok);
  });
  $('free-amount')?.focus();
}

// Owner 08.12: "Latte" → which one? (forced choice; the server never sells the base itself)
function variantsOf(p) { return S.products.filter((x) => x.variant_of_id === p.id); }
/** One button of a window of choices. The window may stand open when a product is marked sold out, here or at another till. */
function paintChoice(p, b) {
  const price = b.querySelector('.variant-price');
  if (b.dataset.choice) { b.disabled = Boolean(p.sold_out); price.textContent = p.sold_out ? 'OTSAS' : leftText(p); return; }
  b.disabled = Boolean(p.sold_out) && !S.markSoldOut;       // in "Märgi otsas" mode a tap toggles it
  price.textContent = p.sold_out ? `OTSAS · ${formatEuro(p.price_cents)}` : formatEuro(p.price_cents);
}
const paintChoices = (p) => document.querySelectorAll(`#modal .variant-option[data-of="${p.id}"]`).forEach((b) => paintChoice(p, b));
function openVariantDialog(p) {
  openModal((c) => {
    const title = el('h2', null, p.name); title.id = 'dialog-title';
    const list = el('div', 'variant-list'); list.setAttribute('role', 'group'); list.setAttribute('aria-label', `${p.name}: vali`);
    for (const v of variantsOf(p)) {
      const b = el('button', 'variant-option', null); b.type = 'button'; b.dataset.variant = v.variant_label || v.name; b.dataset.of = String(v.id);
      b.append(el('span', 'variant-name', v.variant_label || v.name), el('span', 'variant-price')); paintChoice(v, b);
      if (leftText(v)) b.append(el('span', 'variant-left', leftText(v)));
      b.addEventListener('click', () => { closeModal(); if (S.markSoldOut) toggleSoldOut(v); else addProduct(v.id); });
      list.append(b);
    }
    const cancel = el('button', 'secondary-btn', 'Loobu'); cancel.type = 'button'; cancel.addEventListener('click', closeModal);
    c.append(title, el('p', 'muted', 'Vali variant – hind ja köögipilet järgivad valikut.'), list, cancel);
  });
  document.querySelector('.variant-option:not([disabled])')?.focus();
}

// --------------------------------------------------- sold out ("otsas")
// A cashier marks a product sold out at this place; every till of the place
// shows it greyed out and the server refuses to sell more of it.

function soldOutNotice(text) {
  announce(text);
  if (S.mode === 'tables') { setOrderMessage(text, 'error'); return; }
  const n = $('sold-out-note'); if (n) { n.textContent = text; n.hidden = false; }
}

async function toggleSoldOut(p) {
  const want = !p.sold_out;
  try {
    const { data } = await api(`/api/v1/registers/${S.registerId}/sold-out`, { method: 'PUT', body: { product_id: p.id, sold_out: want } });
    // The product list may have been read again meanwhile: mark the current entry, and let no
    // answer that was read before this mark overwrite it (loadProducts).
    S.soldOutMarks += 1;
    p = product(p.id) || p;
    p.sold_out = data.sold_out;
    announce(`${p.name}: ${p.sold_out ? 'märgitud otsas' : 'jälle müügis'}`);
  } catch (e) {
    soldOutNotice(`Ei saanud muuta: ${e.message}`);
  }
  paintProduct(p);
}

// UX gate 17.12 (L1): a quote lost to the network or a server error is asked again on its own,
// so the cashier does not have to change the basket to get Pay back after the connection returns.
const QUOTE_RETRY_MS = 3000;
const transient = (e) => e instanceof NetworkError || (e instanceof ApiError && e.status >= 500);

/** keep: a retry of a failed quote - the error stays on screen until the server answers. */
function scheduleQuote({ keep = false } = {}) {
  clearTimeout(S.quoteTimer);
  const lines = cartLines();
  const sig = cartSig(lines);
  if (!lines.length) { S.quote = null; S.quoteSig = sig; S.quoteError = ''; renderTotals(); return; }
  if (S.quote && S.quoteSig === sig) { renderTotals(); return; }
  S.quote = null; if (!keep) S.quoteError = '';
  renderTotals();
  const seq = ++S.quoteSeq;
  S.quoteTimer = setTimeout(async () => {
    try {
      const { data } = await askQuote(lines);
      if (seq !== S.quoteSeq) return;
      S.quote = data; S.quoteSig = sig; S.quoteError = '';
    } catch (e) {
      if (seq !== S.quoteSeq) return;
      if (e instanceof ApiError && e.code === 'combo_changed') await loadProducts().catch(() => {});     // ends what is gone (endGone)
      if (seq !== S.quoteSeq) return;
      if (anyOff() && e instanceof ApiError && e.code === 'discount_refused') { dropOff(); return; }
      S.quoteError = e.message;
      // Any basket change clears this timer and asks at once (scheduleQuote above).
      if (transient(e)) S.quoteTimer = setTimeout(retryQuote, QUOTE_RETRY_MS);
    }
    drawBasket(); // line amounts + totals from the server quote
  }, 120);
}

const askQuote = (lines) => api('/api/v1/sales/quote', { method: 'POST', body: { lines: requestLines(lines), register_id: S.registerId,
  ...(S.mode === 'tables' && S.order ? { order_id: S.order.id } : counterOff()) } });   // an open bill keeps its own prices

function retryQuote() { if (S.quoteError && cartLines().length) scheduleQuote({ keep: true }); }

// ------------------------------------------------------------------- rendering

/** Keep this register's counter basket in this tab (sessionStorage) so a reload does not lose it. */
let basketHad = false;
function saveBasket() {
  if (!S.registerId) return;
  try {
    const lines = S.walkin[S.registerId] || [];
    // Said before the first product it stays; once a basket is emptied or paid the next customer starts at „Kohapeal“.
    if (!lines.length) { if (basketHad) { S.away = false; S.off = null; S.offLost = false; basketHad = false; } sessionStorage.removeItem(SS_BASKET); return; }
    basketHad = true;
    sessionStorage.setItem(SS_BASKET, JSON.stringify({ ...basketRecord(lines), orderId: S.expressOrderId }));
  } catch { /* private mode / full: the basket stays in memory as before */ }
}

function basketRecord(lines) {
  // A product's first line is saved under its id, the next ones under "id:2", "id:3".
  const qty = {}, price = {}, note = {}, extras = {}, offs = {}, combo = {}, ids = {}, seen = {};
  for (const ln of lines) {
    const n = seen[ln.product_id] = (seen[ln.product_id] || 0) + 1;
    const k = n > 1 ? `${ln.product_id}:${n}` : String(ln.product_id);
    qty[k] = ln.quantity;
    if (ln.unit_price_cents != null) price[k] = ln.unit_price_cents;
    if (ln.note) note[k] = ln.note;
    if (ln.extras?.length) extras[k] = extraIds(ln);
    if (ln.off) offs[k] = ln.off;
    if (ln.combo) combo[k] = ln.combo;
    if (S.written?.ids?.[ln.line_id]) ids[k] = S.written.ids[ln.line_id];
  }
  const w = S.written?.sig === saleSig() ? { orderId: S.written.orderId, version: S.written.version, ids } : null;
  return { v: 1, registerId: S.registerId, at: Date.now(), qty, price, note, extras, away: S.away, off: S.off, offs, combo, written: w };
}

/** Remember this tab's screen; only the same person on the same register gets it back. */
function saveView() {
  try {
    sessionStorage.setItem(SS_VIEW, JSON.stringify({ v: 1, registerId: S.registerId, staff: AUTH.me?.staff_id ?? null,
      at: Date.now(), mode: S.mode, tableId: S.mode === 'tables' ? S.tableId : null, billId: S.mode === 'tables' ? S.order?.id ?? null : null }));
  } catch { /* private mode: the till still works, it just starts on the counter screen */ }
}

function savedView() {
  let rec;
  try { rec = JSON.parse(sessionStorage.getItem(SS_VIEW) || 'null'); } catch { rec = null; }
  if (!rec || rec.v !== 1 || rec.registerId !== S.registerId || rec.staff !== (AUTH.me?.staff_id ?? null)
      || typeof rec.at !== 'number' || Date.now() - rec.at > BASKET_MAX_AGE_MS || !VIEW_MODES.includes(rec.mode)) return null;
  const at = rec.mode === 'tables' && Number.isInteger(rec.tableId) && rec.tableId > 0;
  return { mode: rec.mode, tableId: at ? rec.tableId : null, billId: at && typeof rec.billId === 'string' ? rec.billId : null };
}

/** Re-open the table that was open before the reload - only while it still has an open bill (never creates one). */
async function restoreTable(id, billId) {
  await loadTables();
  const tb = S.tables.find((x) => x.id === id);
  if (S.mode !== 'tables' || S.tableId || !tb?.open_order) { saveView(); return; }
  if (billId && tb.open_order.versions?.[billId]) openAtTable(id, () => api(`/api/v1/orders/${billId}`));   // the guest's bill that was open
  else selectTable(id);
}

/** Put back a saved basket of THIS register; anything unknown or out of range is dropped. */
function restoreBasket() {
  let rec;
  try { rec = JSON.parse(sessionStorage.getItem(SS_BASKET) || 'null'); } catch { rec = null; }
  return putInBasket(rec);
}

function putInBasket(rec) {
  if (!rec || rec.v !== 1 || rec.registerId !== S.registerId || typeof rec.at !== 'number'
      || Date.now() - rec.at > BASKET_MAX_AGE_MS || typeof rec.qty !== 'object' || !rec.qty) return 0;
  const lines = [], ids = {}; let whole = true;             // whole: every line is back as it was written
  const okOff = (o) => (isInt(o?.pct, 1, 100) && (isInt(o.id, 1, 2147483647) || DISCOUNT_REASONS.some(([c]) => c === o.reason)) && typeof o.sig === 'string' ? o : null);
  for (const [k, n] of Object.entries(rec.qty)) {
    const p = product(Number(k.split(':')[0]));
    if (!p || !Number.isInteger(n) || n < 1 || n > 999) continue;
    const ln = { product_id: p.id, quantity: n };
    if (p.open_price) {
      const c = rec.price?.[k];
      if (!Number.isInteger(c) || c < 1 || c > 10_000_000) continue;     // the server checks the limit again
      ln.unit_price_cents = c;
    }
    const t = rec.note?.[k];
    if (typeof t === 'string' && t.trim() && t.length <= 200) ln.note = t;
    const xs = rec.extras?.[k];
    if (Array.isArray(xs)) ln.extras = xs.filter((x) => p.extras?.includes(x) && product(x)).slice(0, MAX_EXTRAS);
    const cb = rec.combo?.[k];
    if (isInt(cb?.id, 1, Number.MAX_SAFE_INTEGER) && isInt(cb.no, 1, 1_000_000) && isText(cb.name, 1, 200)) ln.combo = { id: cb.id, no: cb.no, name: cb.name };
    if (twinOf(lines, ln)) continue;
    ln.line_id = --lineIds;
    const own = rec.offs?.[k];
    if (own && !ln.combo && (own.pct === 0 || okOff(own))) ln.off = own;
    if (rec.written?.ids?.[k]) ids[ln.line_id] = rec.written.ids[k]; else whole = false;
    lines.push(ln);
  }
  S.walkin[S.registerId] = lines;
  if (endGone()) whole = false;
  S.away = lines.length > 0 && rec.away === true;
  S.off = lines.length ? okOff(rec.off) : null;
  S.written = whole && rec.written && UUID_RE.test(rec.written.orderId || '') && Number.isInteger(rec.written.version)
    ? { sig: saleSig(), orderId: rec.written.orderId, version: rec.written.version, ids } : null;
  S.expressOrderId = lines.length && UUID_RE.test(rec.orderId || '') ? rec.orderId : null;
  return lines.length;
}

// ------------------------------------------------------------------- a basket put aside
const parkedHere = () => { try { return readParked(localStorage, S.registerId, Date.now(), BASKET_MAX_AGE_MS); } catch { return []; } };
const pieces = (qty) => Object.values(qty).reduce((n, x) => n + x, 0);
const parkedNames = (qty) => Object.entries(qty).map(([k, n]) => `${n > 1 ? `${n} × ` : ''}${product(Number(k.split(':')[0]))?.name || 'toode, mida enam ei müüda'}`).join(', ');

/** Why the basket cannot leave the screen, or ''. Money already taken for it is known to the server only. */
async function heldHere() {
  if (saleOnItsWay() || S.orderBusy) return 'Makse on pooleli.';
  if (!S.expressOrderId) return '';
  try {
    const { data } = await api(`/api/v1/orders/${S.expressOrderId}`);
    return data.status === 'partially_paid' ? 'Osa sellest arvest on makstud. Lõpeta makse.' : '';
  } catch { return 'Server ei vastanud, seega ei ole teada, kas arvest on osa makstud. Proovi uuesti.'; }
}

/** The basket on the screen steps aside, or changes places with a waiting one. Nothing leaves the screen before it is kept. */
async function parkBasket(id = null) {
  if (S.mode !== 'express' || S.parking) return;
  S.parking = true;
  try {
    const registerId = S.registerId; const before = counterSig();
    const lines = S.walkin[registerId] || [];
    const why = lines.length ? await heldHere() : '';
    if (S.registerId !== registerId || S.mode !== 'express' || counterSig() !== before || saleOnItsWay()) return;      // the person went on meanwhile
    if (why) { soldOutNotice(why); return; }
    const mine = lines.length ? { id: newKey(), at: Date.now(), basket: basketRecord(lines) } : null;
    let back = null;
    if (id) {
      back = take(localStorage, registerId, id, Date.now(), BASKET_MAX_AGE_MS, mine);
      if (!back) { soldOutNotice('Seda tellimust enam ootel ei ole.'); return; }
    } else if (!mine) return;
    else if (!park(localStorage, registerId, mine, BASKET_MAX_AGE_MS)) {
      soldOutNotice(parkedHere().length >= MOST_PARKED ? `Ootel on juba ${MOST_PARKED} tellimust. Lõpeta või kustuta mõni.` : 'Seda ei saanud ootele panna. Tellimus jäi ekraanile.');
      return;
    }
    S.part = null; S.walkin[registerId] = []; S.off = null; S.offLost = false; S.away = false; S.expressOrderId = null;
    if (back) putInBasket(back.basket);
    const n = $('sold-out-note'); if (n) n.hidden = true;
    cartChanged();
    announce(back ? 'Tellimus on tagasi ekraanil' : 'Tellimus on ootel');
  } finally { S.parking = false; }
}

function showParked() {
  const all = parkedHere();
  if (all.length === 1 && !(S.walkin[S.registerId] || []).length) { parkBasket(all[0].id); return; }
  openModal((c) => {
    const title = el('h2', null, 'Ootel tellimused'); title.id = 'dialog-title';
    const list = el('div', 'parked-list');
    const draw = () => list.replaceChildren(...parkedHere().map((x) => {
      const row = el('div', 'parked-row');
      const open = el('button', 'parked-open'); open.type = 'button';
      open.append(el('strong', null, `${clock(new Date(x.at).toISOString())} · ${pieces(x.basket.qty)} tk${x.basket.away ? ' · kaasa' : ''}`), el('span', null, parkedNames(x.basket.qty)));
      open.addEventListener('click', () => { closeModal(); parkBasket(x.id); });
      const drop = el('button', 'text-btn', 'Kustuta'); drop.type = 'button'; drop.setAttribute('aria-label', `Kustuta: ${parkedNames(x.basket.qty)}`);
      drop.addEventListener('click', () => {
        if (!drop.classList.contains('sure')) { drop.classList.add('sure'); drop.textContent = 'Kustuta kindlasti'; return; }
        take(localStorage, S.registerId, x.id, Date.now(), BASKET_MAX_AGE_MS); drawBasket();
        if (parkedHere().length) draw(); else closeModal();
      });
      row.append(open, drop); return row;
    }));
    draw();
    const back = el('button', 'secondary-btn', 'Tagasi'); back.type = 'button'; back.addEventListener('click', closeModal);
    c.append(title, ...((S.walkin[S.registerId] || []).length ? [el('p', 'muted', 'Praegune tellimus jääb valitu asemele ootele.')] : []), list, back);
  });
}

function drawParked() {
  const n = S.mode === 'express' && S.registerId ? parkedHere().length : 0;
  const has = S.mode === 'express' && cartLines().length > 0;
  $('park-button').hidden = !has; $('parked-button').hidden = !n;
  $('park-button').disabled = $('parked-button').disabled = saleOnItsWay() || S.orderBusy;
  $('parked-button').textContent = `${n} ootel`;
  document.querySelector('.checkout-heading').classList.toggle('has-parked', n > 0);
}

// F75: while a finger or the mouse is on a button, the lists below are redrawn after it lifts (press.mjs).
/** Kohapeal or Kaasa: one press at the counter. A table's guest eats here. */
function drawDining() {
  $('dining').hidden = S.mode !== 'express';
  $('mini-away').hidden = S.mode !== 'express';
  for (const [id, on] of [['dine-here', !S.away], ['dine-away', S.away], ['mini-away', S.away]]) {
    $(id).setAttribute('aria-pressed', String(on));
    $(id).disabled = paymentLocked();
  }
}
function setAway(on) {
  if (paymentLocked() || S.orderBusy) return;
  S.away = on; cartChanged();
  announce(on ? 'Kaasa' : 'Kohapeal');
}
/** How many sit at the table (owner 30.12): two presses, asked by nobody. The kitchen sees it and an even share starts from it. */
let guestsOpen = null;                          // the bill whose number is being chosen
function drawGuests() {
  const o = S.mode === 'tables' ? S.order : null, b = $('guests-button'), pick = $('guests-pick');
  b.hidden = !o; if (!o) { guestsOpen = null; pick.hidden = true; return; }
  if (guestsOpen !== o.id) guestsOpen = null;
  const can = o.status === 'open' && !o.part_of && !paymentLocked();
  b.textContent = `Külalisi: ${o.guests ?? '–'}`; b.disabled = !can; b.setAttribute('aria-expanded', String(Boolean(guestsOpen)));
  if (!can) guestsOpen = null;
  pick.hidden = !guestsOpen; if (pick.hidden || pick.dataset.for === `${o.id}:${o.guests}`) return;
  pick.dataset.for = `${o.id}:${o.guests}`;
  const one = (text, n, label) => { const x = el('button', null, text); x.type = 'button'; x.setAttribute('aria-label', label); x.setAttribute('aria-pressed', String(o.guests === n)); x.addEventListener('click', () => setGuests(n)); return x; };
  const more = el('input'); more.id = 'guests-more'; more.inputMode = 'numeric'; more.maxLength = 3; more.autocomplete = 'off'; more.placeholder = '10+'; more.setAttribute('aria-label', 'Külaliste arv, kui neid on üle 9');
  if (o.guests > 9) more.value = String(o.guests);
  more.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); more.blur(); } });
  more.addEventListener('change', () => { const n = Number(more.value.trim()); if (Number.isInteger(n) && n >= 1 && n <= 200) setGuests(n); else if (more.value.trim()) { more.value = ''; announce('Külalisi saab olla 1 kuni 200'); more.placeholder = '1–200'; } });
  pick.replaceChildren(...Array.from({ length: 9 }, (_, i) => one(String(i + 1), i + 1, `${i + 1} külalist`)), more, ...(o.guests ? [one('Eemalda', null, 'Eemalda külaliste arv')] : []));
}
function setGuests(n) {
  const gen = S.orderGen; guestsOpen = null; drawGuests();
  S.orderQueue = S.orderQueue.then(async () => {
    const o = S.order;
    if (gen !== S.orderGen || !o || paymentLocked()) return;
    S.orderBusy = true;
    try {
      const { data } = await api(`/api/v1/orders/${o.id}/guests`, { method: 'PUT', body: { version: o.version, guests: n } });
      if (S.order?.id === data.id) S.order = data;
      announce(n ? `Külalisi ${n}` : 'Külaliste arv eemaldatud');
    } catch (e) {
      S.orderGen++; await reloadOrder();                 // the answer may be lost although the number is written
      if (S.order && S.order.guests !== n) setOrderMessage(e instanceof ApiError && e.code === 'order_changed'
        ? 'Arvet muudeti teises seadmes – näitan värsket arvet. Vali külaliste arv uuesti.' : `Külaliste arvu ei salvestatud: ${e.message}`, 'error');
    } finally { S.orderBusy = false; }
    refreshTableView();
  }).catch(() => { S.orderBusy = false; });
}
const drawBasket = () => whenReleased(renderBasket);
const drawTables = () => whenReleased(renderTableGrid);
const drawTickets = () => whenReleased(renderTicketGrid);

function comboCard(combo, quantity, sent) {
  const row = el('div', 'cart-row combo-card'); row.dataset.combo = String(combo.no);
  const saves = S.quote && S.quoteSig === cartSig(cartLines()) ? S.quote.lines.filter((x) => x.combo_no === combo.no).reduce((n, x) => n + (x.discount_cents || 0), 0) : 0;
  const head = el('div', 'combo-head'), ctr = el('div', 'cart-controls'), price = el('strong', 'cart-price', '…'), parts = el('div', 'combo-parts');
  const step = (text, word, delta, off) => {
    const b = el('button', 'qty-btn', text); b.type = 'button'; b.disabled = off; b.setAttribute('aria-label', `${word}: komplekt ${combo.name}`);
    b.addEventListener('click', () => changeCombo(combo.no, delta)); return b;
  };
  ctr.append(step('−', 'Vähenda', -1, sent), el('span', 'qty-count', String(quantity)), step('+', 'Lisa', 1, false));
  head.append(el('div', 'cart-name', combo.name), price, el('div', 'cart-detail', saves ? `Komplekt · võit ${formatEuro(saves)}` : 'Komplekt'), ctr);
  const end = el('button', 'combo-end', 'Lõpeta komplekt'); end.type = 'button'; end.disabled = S.mode === 'tables' && S.orderBusy;
  end.setAttribute('aria-label', `Lõpeta komplekt: ${combo.name}`); end.addEventListener('click', () => askEndCombo(combo, saves));
  row.append(head, parts, end);
  return { row, parts, price, cents: 0 };
}

function renderBasket() {
  saveBasket();
  askLeft();
  const panel = $('checkout-panel');
  panel.hidden = S.mode === 'kitchen' || S.mode === 'manager' || S.mode === 'pickup';
  document.querySelector('.app-shell').classList.toggle('no-checkout', panel.hidden);
  if (panel.hidden) return;
  const tableMode = S.mode === 'tables';
  const lines = cartLines();
  $('basket-title').textContent = !tableMode ? 'Kiirmüük'
    : S.order ? `${S.order.table_name} · arve` : S.tableId ? 'Avan arvet…' : 'Vali laud';
  $('basket-count').textContent = String(lines.reduce((n, x) => n + x.quantity, 0));
  drawDining(); drawGuests();
  const box = $('basket-items');
  box.replaceChildren();
  if (!lines.length) {
    const empty = el('div', 'empty-basket');
    const noTable = tableMode && !S.order;
    empty.append(el('span', null, '◇'), el('strong', null, noTable ? 'Vali laud' : 'Alusta tellimust'),
      el('small', null, noTable ? 'Puuduta lauda, et selle arve avada.' : 'Puuduta toodet, et see ostukorvi lisada.'));
    empty.firstChild.setAttribute('aria-hidden', 'true');
    box.append(empty);
  }
  // The quote answers line by line; an extra is a line of its own right after its dish and stands in the dish's sum here.
  const sums = S.quote && S.quoteSig === cartSig(lines) ? [] : null;
  for (const ql of sums ? S.quote.lines : []) if (ql.extra_of) sums[sums.length - 1] += ql.gross_cents; else sums.push(ql.gross_cents);
  const cards = new Map();     // {combo number: its card}
  for (const [i, { product: p, quantity, line }] of lines.entries()) {
    const name = lineName(p, line);
    const row = el('div', 'cart-row');
    row.dataset.product = String(p.id); row.dataset.line = String(line.line_id);
    const [icon] = ICONS[p.category] || ICONS.Muud;
    const body = el('div', 'cart-body');
    const ctr = el('div', 'cart-controls');
    const minus = el('button', 'qty-btn', '−'); minus.type = 'button'; minus.setAttribute('aria-label', `Vähenda: ${name}`);
    minus.disabled = tableMode && quantity <= sentOf(line);
    minus.addEventListener('click', () => changeQuantity(p, line.line_id, -1));
    const plus = el('button', 'qty-btn', '+'); plus.type = 'button'; plus.setAttribute('aria-label', `Lisa: ${name}`);
    plus.addEventListener('click', () => changeQuantity(p, line.line_id, 1));
    ctr.append(minus, el('span', 'qty-count', String(quantity)), plus);
    const acts = el('div', 'cart-actions');   // note / discount / void: own wrapping row (fits a phone)
    const sent = sentOf(line);
    const { note } = line;
    if (p.prep_station) {     // only items someone makes take a kitchen note
      const nb = el('button', `note-btn${note ? ' has-note' : ''}`, note ? '✎ Muuda' : '✎ Märkus'); nb.type = 'button';
      nb.dataset.note = String(p.id);
      nb.setAttribute('aria-label', `Märkus köögile: ${name}`);
      nb.disabled = quantity <= sent;   // units added after the send can still get a note
      if (nb.disabled) nb.title = 'Köök on selle juba saanud – märkust ei saa muuta';
      nb.addEventListener('click', () => openNoteDialog(p, line.line_id));
      acts.append(nb);
    }
    if (p.extras?.length || line.extras?.length) {
      const xb = el('button', 'extra-btn', '+ Lisand'); xb.type = 'button';
      xb.dataset.extras = String(p.id);
      xb.setAttribute('aria-label', `Lisandid: ${name}`);
      xb.disabled = quantity <= sent;
      if (xb.disabled) xb.title = 'Köök on selle juba saanud – lisandeid ei saa muuta';
      xb.addEventListener('click', () => openExtrasDialog(p, line.line_id));
      acts.append(xb);
    }
    if (tableMode && S.order && p.prep_station) {   // owner 08.12: courses – hold the main, call it later
      const course = line.course ?? null;
      const cb = el('button', `course-btn${course ? ' has-course' : ''}`, course ? `⏸ Käik ${course}` : '▶ Kohe'); cb.type = 'button';
      cb.dataset.course = String(p.id);
      cb.setAttribute('aria-label', `Käik: ${name} – ${course ? `käik ${course}` : 'kohe'}; puuduta, et muuta`);
      cb.disabled = S.orderBusy || sent > 0;
      if (sent > 0) cb.title = 'Köök on selle juba saanud – käiku ei saa muuta';
      cb.addEventListener('click', () => mutateOrder((all) => {
        const ln = all.find((x) => x.line_id === line.line_id);
        const { error } = changeUnits(all, line.line_id, ln?.quantity, { course: nextCourse(p.id, ln?.course) });
        if (error) setOrderMessage(error, 'error');
        return !error;
      }, `${name}: ${nextCourse(p.id, course) ? `käik ${nextCourse(p.id, course)} (ootab)` : 'kohe kööki'}`));
      acts.append(cb);
    }
    const disc = tableMode ? (line.discount_pct ? line : null) : counterLineOff(line);
    if (tableMode && S.order && !line.combo) {   // owner 07.12: % off this line with a reason
      const db = el('button', `discount-btn${disc ? ' has-discount' : ''}`, disc ? `−${disc.discount_pct} %` : mostOff(p.id, line) ? 'Soodustus' : 'Soodustuseta'); db.type = 'button';
      db.dataset.discount = String(p.id);
      db.setAttribute('aria-label', `Soodustus: ${name}`);
      db.disabled = S.orderBusy || (!disc && !mostOff(p.id, line));
      db.addEventListener('click', () => openDiscountDialog(p, line.line_id));
      acts.append(db);
    }
    if (tableMode && sent > 0) {  // the kitchen has it: it leaves the bill only as a void with a reason
      const vb = el('button', 'void-btn', '⊘ Tühista'); vb.type = 'button';
      vb.dataset.void = String(p.id);
      vb.setAttribute('aria-label', `Tühista köögis olev toode: ${name}`);
      vb.disabled = S.orderBusy;
      vb.addEventListener('click', () => openVoidDialog(p, line.line_id));
      acts.append(vb);
      if (minus.disabled) minus.title = 'Köök on selle juba saanud – kasuta „Tühista“';
    }
    // The price of one is said when it is not the sum at the end of the row, or when it is not the price on the menu.
    const one = p.open_price ? line.unit_price_cents : line.held_price_cents ?? p.price_cents;
    const tell = quantity > 1 || disc || line.extras?.length || (!p.open_price && one !== p.price_cents);
    const facts = line.combo ? [] : [p.open_price && 'vaba summa', tell && `${formatEuro(one)} / tk`, !p.open_price && atTimePrice(p.id, line) && 'ajahind'];
    body.append(softName(p.name, 'div', 'cart-name'));
    for (const x of extraRows(line)) body.append(el('div', 'cart-extra', `+ ${extraText(x)} · ${formatEuro(x.price)}${x.n > 1 ? ' / tk' : ''}${product(x.id)?.sold_out ? ' · OTSAS' : ''}`));
    if (note) body.append(el('div', 'cart-note', `↳ ${note}`));
    if (disc) body.append(el('div', 'cart-discount', `Soodustus −${disc.discount_pct} % · ${discountLabel(disc)}`));
    facts.push(tableMode && sent && `köögis ${sent}`, tableMode && line.held && quantity > sent && `ootab käiku ${line.course}`, p.sold_out && 'OTSAS');
    body.append(el('div', 'cart-detail', facts.filter(Boolean).join(' · ')), ctr);
    if (acts.childElementCount) body.append(acts);
    if (line.combo) {     // the parts stand inside their combo's card, which has the quantity and the sum of all
      const card = cards.get(line.combo.no) || comboCard(line.combo, quantity, tableMode && partsOf(S.order.lines, line.combo.no).some((x) => sentOf(x) >= quantity));
      if (!cards.has(line.combo.no)) { cards.set(line.combo.no, card); box.append(card.row); }
      ctr.remove(); body.className = 'combo-line'; row.className = 'combo-row'; row.append(body); card.parts.append(row);
      card.cents += sums ? sums[i] : 0; card.price.textContent = sums ? formatEuro(card.cents) : '…';
      continue;
    }
    body.classList.toggle('one-action', acts.childElementCount === 1 && !line.extras?.length);   // UX-1c: one action shares the quantity row
    // Line gross from the server quote when available (price × qty is display only).
    row.append(el('span', 'cart-icon', icon), body, el('strong', 'cart-price', sums ? formatEuro(sums[i]) : '…'));
    box.append(row);
  }
  $('send-button').hidden = !tableMode;
  renderDeliveredButton();
  $('table-move-button').hidden = !tableMode || !S.order || !lines.length;
  $('show-bill').hidden = $('table-move-button').hidden;
  drawBillChips();
  $('table-move-button').disabled = S.orderBusy;
  $('table-release-button').hidden = !tableMode || S.order?.status !== 'open' || lines.length > 0;
  $('table-release-button').disabled = S.orderBusy;
  if (tableMode) {
    // Only items a station makes go to the kitchen / bar (bottled drinks, retail do not).
    const unsent = unsentStationLines(lines);
    const any = lines.some((x) => x.product.prep_station);
    const retry = S.kitchenPending && S.kitchenPending.orderId === S.order?.id;
    const next = nextHeldCourse(lines);
    $('send-button').disabled = !S.order || S.orderBusy || !unsent.length;
    $('send-button').textContent = !lines.length ? 'Saada kööki ↗'
      : unsent.length ? `${retry && !S.kitchenPending.course ? 'Proovi uuesti: saada' : 'Saada'} ${stationWord(unsent)} (${unsent.reduce((n, x) => n + x.quantity - sentOf(x.line), 0)}) ↗`
        : next ? (lines.some((x) => sentOf(x.line)) ? 'Kohe-tooted saadetud ✓' : 'Kohe ei lähe midagi') : any ? 'Kõik tooted kööki saadetud ✓' : 'Pole köögi ega baari tooteid';
    const fb = $('fire-course-button');
    fb.hidden = !next;
    if (next) {
      fb.disabled = S.orderBusy;
      fb.textContent = `${retry && S.kitchenPending.course === next.course ? 'Proovi uuesti: saada' : 'Saada'} käik ${next.course} (${next.n}) ↗`;
      fb.dataset.course = String(next.course);
    }
  } else $('fire-course-button').hidden = true;
  const hint = $('kitchen-hint');
  const counterStation = !tableMode && lines.filter((x) => x.product.prep_station);
  hint.hidden = !(counterStation && counterStation.length);
  if (!hint.hidden) hint.textContent = `Läheb ${stationWord(counterStation, 'le')} · number tšekil`;
  renderTotals();
}

/** Lines with items a station still has to make (quantity beyond what was sent). */
function unsentStationLines(lines) {
  return lines.filter((x) => x.product.prep_station && x.quantity > sentOf(x.line) && !x.line.held);
}

/** "kööki", "baari" or "kööki ja baari" (suffix 'le' → "köögile", "baarile", "köögile ja baarile"). */
function stationWord(lines, suffix = '') {
  const st = new Set(lines.map((x) => x.product.prep_station).filter(Boolean));
  const k = suffix ? 'köögile' : 'kööki', b = suffix ? 'baarile' : 'baari';
  return st.has('kitchen') && st.has('bar') ? `${k} ja ${b}` : st.has('bar') ? b : k;
}

/** Phone: the basket sits below the menu, so a sticky bar keeps count, total
 * and the pay action in view while adding products. */
function renderMiniCart(lines, amounts) {
  const bar = $('mini-cart');
  if (!bar) return;
  const n = lines.reduce((s, x) => s + x.quantity, 0);
  bar.hidden = !n || !['express', 'tables'].includes(S.mode);
  $('mini-count').textContent = `${n} ${n === 1 ? 'toode' : 'toodet'}`;
  $('mini-total').textContent = amounts.miniTotal;
}
/** On a phone the bar holds the payment while the real buttons are out of sight. When they are seen, it goes: the same
    two buttons twice, one row over the other, hid what stands under them. */
function watchPayButtons() {
  const bar = $('mini-cart'), pay = $('pay-button'), nav = document.querySelector('nav');
  let watch = null, seen = false;
  const draw = () => {
    const held = bar.contains(document.activeElement);
    bar.classList.toggle('seen', seen);
    if (seen && held) pay.focus({ preventScroll: true });
  };
  const start = () => {
    watch?.disconnect();
    if (innerWidth > 640) { seen = false; draw(); return; }
    const under = Math.max(0, Math.round(innerHeight - nav.getBoundingClientRect().top));
    watch = new IntersectionObserver((all) => { seen = all.at(-1).intersectionRatio > 0.95; whenReleased(draw); },
      { rootMargin: `0px 0px -${under}px 0px`, threshold: [0, 0.95, 1] });
    watch.observe(pay);
  };
  addEventListener('resize', start);
  start();
}

function renderTotals() {
  const lines = cartLines();
  const ready = S.quote && S.quoteSig === cartSig(lines);
  const q = ready ? S.quote : null;
  const partly = S.mode === 'tables' && S.order?.status === 'partially_paid';
  const amounts = checkoutAmounts(q, lines.length > 0, partly);
  $('subtotal').textContent = amounts.whole;
  const offCents = q ? q.lines.reduce((n, x) => n + (x.discount_cents || 0), 0) : 0;
  $('discount-line').hidden = !offCents;
  $('discount-sum').textContent = formatEuro(-offCents);
  $('vat').textContent = amounts.vat;
  $('rounding').textContent = amounts.rounding;
  $('rounding-row').hidden = amounts.hideRounding;
  $('total-label').textContent = amounts.cashLabel;
  $('total').textContent = amounts.cashDue;
  const state = $('quote-state');
  state.classList.toggle('settled', ready && !S.quoteError && Boolean(S.drawer) && S.storageOk && S.locksOk && !S.recovery);
  state.classList.toggle('bad', Boolean(S.quoteError) || !S.drawer || !S.storageOk || !S.locksOk || Boolean(S.recovery));
  if (!S.storageOk) state.textContent = 'Seadme salvestus ei tööta – makseid ei saa turvaliselt teha (topelttehingu oht).';
  else if (!S.locksOk) state.textContent = 'Brauser ei toeta akende lukustust – makseid ei saa turvaliselt teha.';
  else if (S.recovery) state.textContent = 'Pooleli tehing ootab lõpetamist.';
  else if (!S.drawer) state.textContent = can('drawer') ? 'Vahetus on suletud. Ava kassavahetus, et müüa.' : 'Vahetus on suletud. Selle avab kassapidaja või juhataja.';
  else if (S.quoteError) state.textContent = `Hinda ei saanud serverist: ${S.quoteError}`;
  else if (lines.length && !ready) state.textContent = 'Arvutan serveris…';
  else if (ready) state.textContent = 'Summad arvutas server.';
  else state.textContent = '';
  renderMiniCart(lines, amounts);
  const pay = $('pay-button');
  const resuming = (S.payment?.state === 'unconfirmed' && S.payment.sig === cartSig(lines))
    || (S.mode === 'tables' && S.bill?.state === 'unconfirmed' && S.bill.orderId === S.order?.id);
  // A background refresh (this device's quote, or a bill update another device caused) is
  // "settling", not blocked: the button stays live and a tap waits for it (withKitchenFirst).
  // Disabling it for those ~0.1-1 s silently swallowed taps (#60 UX gate; CI cross-device test).
  const settling = Boolean(S.drawer && lines.length && !S.quoteError && (S.mode !== 'tables' || S.order)
    && (!ready || (S.mode === 'tables' && S.orderBusy)));
  const orderReady = S.mode !== 'tables' || (S.order && !S.orderBusy);
  pay.disabled = !S.storageOk || !S.locksOk || Boolean(S.recovery)
    || (!(S.drawer && ready && lines.length && orderReady) && !settling && !resuming);
  pay.setAttribute('aria-busy', String(settling && !resuming));
  pay.firstChild.textContent = resuming ? 'Lõpeta pooleli makse ' : partly ? 'Maksa ülejäänu ' : 'Sularaha ';
  const tills = S.mode === 'tables' || S.mode === 'express';
  // Card: the whole (remaining) amount straight to the terminal. Hidden while a
  // pending payment must be finished first, so the cashier sees one clear next step.
  const card = $('card-button');
  card.hidden = !tills || resuming;
  card.disabled = pay.disabled;
  const miniCard = $('mini-card');
  miniCard.hidden = card.hidden || partly || Boolean(S.bill?.state === 'unconfirmed');
  miniCard.disabled = card.disabled || miniCard.hidden;
  miniCard.setAttribute('aria-busy', pay.getAttribute('aria-busy'));
  const miniPay = $('mini-pay');
  miniPay.textContent = resuming ? 'Jätka' : partly ? 'Jääk' : pay.disabled ? 'Vaata' : 'Sularaha';
  if (!resuming && !partly && !pay.disabled && q?.cash_rounding_cents) {
    miniPay.append(el('small', 'mini-cash-due', formatEuro(q.cash_due_cents)));
  }
  const split = $('split-button');
  // Express (S1): card / transfer go through the register's hidden express bill.
  split.hidden = !tills;
  split.textContent = partly ? 'Jäägi tasumine' : S.mode === 'tables' ? 'Jaga arve' : 'Osamaksed ja makseviisid';
  split.disabled = pay.disabled && !resuming;
  const all = S.mode === 'tables' ? S.order?.lines || [] : [];
  const off = S.mode === 'express' ? offLine() : billOff(all);
  const none = !off && !all.some((x) => x.discount_pct) && lines.length > 0 && lines.every(({ product: p, line }) => line.combo || !mostOff(p.id, line));
  drawParked();
  const give = $('bill-discount');
  give.hidden = !tills || !lines.length || partly || resuming || !can('orders');
  give.disabled = S.orderBusy || paymentLocked() || none;
  give.classList.toggle('has-discount', Boolean(off));
  give.textContent = off ? `−${off.discount_pct} % · ${discountLabel(off)}` : S.offLost && S.mode === 'express' ? 'Küsi soodustusele uus kinnitus' : none ? 'Soodustuseta' : 'Arve soodustus';
}

let drawerDrawn = '';
function renderDrawerStatus() {
  const box = $('drawer-status');
  const at = register();                                     // read again and the same: the button stays under the hand
  const looks = JSON.stringify([at?.name, at?.location.name, can('drawer'), S.drawer?.id, S.drawer?.expected_cents]);
  if (looks === drawerDrawn) return;
  drawerDrawn = looks;
  const focused = box.contains(document.activeElement);      // the button drawn below takes the focus over (F131)
  box.replaceChildren();
  const reg = register();
  $('register-name').textContent = reg ? reg.name : 'Kassa puudub';
  $('location-name').textContent = reg ? reg.location.name : 'AXAR ONE';
  if (!reg || !can('drawer')) return;     // a cook does not open or close the till
  // Owner 07.12: drawer actions live in the top row and open as a dialog; the
  // order panel on the right is only for the order.
  if (!S.drawer) {
    box.append(el('span', 'sr-only', 'Kassavahetus on suletud.'));
    const b = el('button', 'drawer-chip closed', 'Ava kassavahetus'); b.type = 'button'; b.id = 'open-drawer';
    b.addEventListener('click', openDrawerDialog);
    box.append(b);
  } else {
    const b = el('button', 'drawer-chip'); b.type = 'button'; b.id = 'drawer-menu'; b.setAttribute('aria-label', `Vahetus avatud, sahtlis ${formatEuro(S.drawer.expected_cents)}`);
    b.setAttribute('aria-haspopup', 'dialog');
    b.setAttribute('aria-label', `Kassavahetus avatud, sularaha kassas ${formatEuro(S.drawer.expected_cents)}. Ava kassavahetuse tegevused`);
    b.append(el('span', 'chip-label', 'Vahetus avatud · '), el('strong', null, formatEuro(S.drawer.expected_cents)), el('span', 'chip-caret', ' ▾'));
    b.addEventListener('click', openDrawerMenu);
    box.append(b);
  }
  if (focused) box.querySelector('button').focus();
}

/** Kassa ja vahetus: cash in, cash out and closing the shift, in one place. */
function openDrawerMenu() {
  if (!S.drawer) return;
  openModal((c) => {
    const d = S.drawer;
    const title = el('h2', null, 'Kassavahetus'); title.id = 'dialog-title';
    const reg = register();
    c.append(title, el('p', 'muted', `${reg ? `${reg.location.name} · ${reg.name} · ` : ''}vahetus #${d.id} avatud · ${d.sale_count} müüki`));
    const fig = el('div', 'drawer-figure'); fig.append(el('span', null, 'Sularaha kassas (oodatav)'), el('strong', null, formatEuro(d.expected_cents)));
    const acts = el('div', 'drawer-actions');
    const btn = (id, text, cls, fn) => { const b = el('button', cls, text); b.type = 'button'; b.id = id; b.addEventListener('click', fn); acts.append(b); };
    btn('cash-in', 'Sularaha sissemakse', 'secondary-btn', () => openCashMovementDialog('in'));
    btn('cash-out', 'Sularaha väljamakse', 'secondary-btn', () => openCashMovementDialog('out'));
    btn('x-report', 'Vahearuanne (X)', 'secondary-btn', openXReport);
    btn('menu-close-drawer', 'Sulge kassavahetus', 'primary-btn', closeDrawerDialog);
    c.append(fig, acts);
  });
}

// Interim (X) report: the shift so far by payment method. Reads only, prints any time.
async function openXReport() {
  if (!S.drawer) return;
  const id = S.drawer.id;
  openModal((c) => {
    const title = el('h2', null, 'Vahearuanne (X)'); title.id = 'dialog-title';
    c.append(title, stateBox('busy', 'Laen aruannet…'));
  });
  const c = $('modal-content');
  try {
    const { data } = await api(`/api/v1/drawer/${id}/x-report`);
    const title = el('h2', 'sr-only', 'Vahearuanne (X)'); title.id = 'dialog-title';
    const acts = el('div', 'report-actions');
    const pr = el('button', 'primary-btn', 'Prindi'); pr.type = 'button'; pr.id = 'x-print'; pr.addEventListener('click', printReport);
    const back = el('button', 'secondary-btn', 'Tagasi'); back.type = 'button'; back.id = 'x-back'; back.addEventListener('click', openDrawerMenu);
    acts.append(pr, back);
    c.replaceChildren(title, reportView(data, xMeta(data)), acts);
    pr.focus({ preventScroll: true });                     // a report is read from its beginning
  } catch (e) {
    c.append(stateBox('error', e.message));
  }
}

function renderRegisterSelect() {
  // #81 + owner 07.12: the till belongs to a place. Location and register are
  // shown, never chosen here: the enrolled device fixes them (demo: the
  // ?kassa=CODE start parameter, for testing only).
  const reg = S.registers.find((r) => r.id === S.registerId);
  $('location-name').textContent = reg ? reg.location.name : 'AXAR ONE';
  $('register-name').textContent = reg ? reg.name : 'Kassa määramata';
}

// #60 UX-4b: a person sees only the views they can work in (a cook has no sale, table or
// drawer rights, so the kitchen screen is the start). UI hint only; the server enforces.
const MODE_PERMS = { express: ['sale'], tables: ['orders'], kitchen: ['kitchen.read'], pickup: ['kitchen.read'],
  manager: ['drawer', 'sales.read'] };
// The view "Tehingud ja vahetus" also holds everybody's own clock: whoever is signed in by name comes there to start and end work.
const hasOwnClock = () => AUTH.mode === 'server' && !!AUTH.me?.staff_id;
const clockScope = () => (AUTH.me && AUTH.session ? AUTH.me.tenant_id + ':' + AUTH.me.staff_id + ':' + AUTH.deviceInfo?.id : null);
const hasPermFor = (m) => (MODE_PERMS[m] || []).some(can);
const modeAllowed = (m) => hasPermFor(m) || (m === 'manager' && hasOwnClock());
const firstAllowedMode = () => (!can('sale') && can('kitchen.update') ? 'kitchen' : VIEW_MODES.find(modeAllowed) || 'express');

function renderNavPermissions() {
  document.querySelectorAll('.nav-item[data-mode]').forEach((b) => {
    b.hidden = !modeAllowed(b.dataset.mode);
    b.toggleAttribute('data-clock-only', !b.hidden && !hasPermFor(b.dataset.mode));   // nothing to refund there
  });
}

function activateMode(next) {
  if (!VIEW_MODES.includes(next)) return;
  if (!modeAllowed(next)) next = firstAllowedMode();
  S.mode = next; S.category = 'Kõik'; S.markSoldOut = false;
  saveView();
  document.querySelectorAll('.nav-item').forEach((b) => {
    const on = b.dataset.mode === next;
    b.classList.toggle('active', on);
    if (on) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
  });
  startPolling();
  if (next === 'express' || next === 'tables') refreshSoldOut();   // marks made on another till of this place
  if (next === 'kitchen') renderKitchen();
  else if (next === 'pickup') renderPickup();
  else if (next === 'manager') renderManager();
  else if (next === 'tables') renderTables();
  else renderExpress();
  renderBasket();
  scheduleQuote();
}

/** What the tiles are built from: also the published menu's own order and names, and its warning. The price and „otsas“ are left out: paintProduct writes them on the tiles that stand. */
const menuShape = () => JSON.stringify([S.combos, S.menuKnown, S.menu, S.menuProblem, S.products.map((p) => ({ ...p, price_cents: 0, price_until: null, at_time_price: false, price_changes_in_s: null, sold_out: false }))]);
let menuDrawn = '';
let looseTiles = () => [];
/** How big the product buttons of this till are: its screen and its hands decide, so the till keeps it, not the office. */
/** A long word on a narrow button breaks between syllables, with a hyphen: "Kaneeli-saiake", not "Kaneelisaia ke".
    The places are empty elements (the hyphen is drawn by the style sheet), so the name itself stays as it was written. */
const VOWEL = 'aeiouõäöüy';
function softBreaks(word) {
  const w = word.toLocaleLowerCase('et'); const at = [];
  if (w.length < 8 || !/^\p{L}+$/u.test(w)) return at;
  for (let i = 2; i < w.length - 2; i += 1) {
    if (VOWEL.includes(w[i]) || !VOWEL.includes(w[i + 1])) continue;               // a part begins with one consonant and a vowel …
    const pair = /^[bcdfgkpt][lr]$/.test(w[i - 1] + w[i]) && VOWEL.includes(w[i - 2]) ? i - 1 : i;     // … or with cr, kl, pr
    if (pair >= 2 && [...w.slice(0, pair)].some((x) => VOWEL.includes(x))) at.push(pair);
  }
  return at;
}
function softName(label, tag = 'span', cls = 'product-name') {
  const name = el(tag, cls);
  for (const piece of label.split(/(\s+|-)/)) {
    let from = 0;
    for (const i of softBreaks(piece)) { name.append(piece.slice(from, i), el('i', 'soft')); from = i; }
    name.append(piece.slice(from));
  }
  return name;
}

const TILE_SIZES = [['small', 'väikesed'], ['medium', 'keskmised'], ['large', 'suured']];
let chosenSize = null;
const tileSize = () => {
  if (chosenSize == null) { try { chosenSize = localStorage.getItem('axar.one.tiles'); } catch { /* not kept here */ } }
  return TILE_SIZES.some(([k]) => k === chosenSize) ? chosenSize : 'medium';
};

const photos = createTilePictures(async (id) => (await api(`/api/v1/kitchen/pictures/${id}?small=true`, { binary: true })).data);

function renderProductGrid(root) {
  photos.start();
  menuDrawn = menuShape();
  const wrapper = el('section'); wrapper.id = 'product-module';
  const toolbar = el('div', 'toolbar');
  const head = el('div'); head.append(el('div', 'section-label', 'Menüü'));
  const search = el('label', 'search-wrap');
  const input = el('input'); input.id = 'product-search'; input.type = 'search'; input.placeholder = 'Nimi, SKU või triipkood (/)'; input.enterKeyHint = 'go';
  input.setAttribute('aria-label', 'Otsi toodet'); input.autocomplete = 'off';
  search.append(el('span', null, '⌕'), input);
  const mark = el('button', `outline-button sold-out-toggle${S.markSoldOut ? ' active' : ''}`, S.markSoldOut ? 'Lõpeta saadavuse muutmine' : 'Toodete saadavus');
  mark.type = 'button'; mark.id = 'sold-out-mode'; mark.setAttribute('aria-pressed', String(S.markSoldOut));
  mark.addEventListener('click', () => { S.markSoldOut = !S.markSoldOut; const r = $('product-module'); const parent = r.parentNode; r.remove(); renderProductGrid(parent); });
  const size = el('button', 'outline-button tile-size'); size.type = 'button'; size.id = 'tile-size';
  const says = () => { const [, word] = TILE_SIZES.find(([k]) => k === tileSize()); size.replaceChildren(el('span', 'tile-size-icon', '▦'), el('span', 'tile-size-word', `Nupud: ${word}`)); size.setAttribute('aria-label', `Nuppude suurus: ${word}`); size.title = 'Nuppude suurus sellel kassal'; };
  size.addEventListener('click', () => {
    const at = TILE_SIZES.findIndex(([k]) => k === tileSize()); chosenSize = TILE_SIZES[(at + 1) % TILE_SIZES.length][0];
    try { localStorage.setItem('axar.one.tiles', chosenSize); } catch { /* this till cannot keep it: it holds until the page is closed */ }
    grid.dataset.size = chosenSize; says();
  });
  says(); toolbar.append(head, search, size, mark);
  const note = el('p', 'sold-out-note', S.markSoldOut ? 'Puuduta toodet, mis on otsas – või otsas toodet, mis on jälle müügis. Muudatus kehtib kõigis selle koha kassades.' : S.gone);
  note.id = 'sold-out-note'; note.setAttribute('role', 'status'); note.hidden = !S.markSoldOut && !S.gone;
  const cats = el('div', 'category-bar'); cats.id = 'category-bar';
  const grid = el('div', 'product-grid'); grid.id = 'product-grid';
  if (S.markSoldOut) grid.classList.add('marking');
  const revision = el('div', 'section-caption', S.menu
    ? `Avaldatud menüü · versioon ${S.menu.revision}`
    : S.menuKnown ? 'Kohalik avaldatud menüü puudub · tooterühmade vaade' : 'Menüü seis pole veel teada');
  revision.id = 'menu-revision'; head.append(revision);
  const warning = el('div', 'sold-out-note'); warning.id = 'menu-problem'; warning.setAttribute('role','status');
  warning.hidden = !S.menuProblem;
  if (S.menuProblem) {
    warning.append(el('span', null, S.menuProblem + ' '));
    const retry = el('button', 'outline-button', 'Proovi uuesti'); retry.type = 'button';
    retry.addEventListener('click', refreshSoldOut); warning.append(retry);
  }
  grid.dataset.size = tileSize(); root.append(wrapper);
  // A published menu says its own groups; without one the groups stand as in the office, those without a group
  // of the office by name and „Muud“ last. Either way the grid and the buttons keep the same order.
  const layout = S.menu ? new Map(S.menu.layout.groups.map(g => [g.key, g])) : null;
  const ancestry = key => {
    const path = [];
    while (key != null) { const g = layout.get(key); path.unshift(g); key = g.parent_key; }
    return path;
  };
  const place = new Map();
  // An extra has no button of its own: it is added from the line of its dish. Only „Märgi otsas“ shows them.
  const goods = S.products.filter((p) => !p.extra), extras = S.markSoldOut ? S.products.filter((p) => p.extra) : [];
  for (const p of goods) place.set(p.category, Math.min(place.get(p.category) ?? Infinity, p.category_place ?? Infinity));
  const groups = layout
    ? [...layout.values()].map(g => ({key: 'menu:' + g.key, label: ancestry(g.key).map(x => x.label).join(' › '), short: g.label, under: g.parent_key == null ? null : 'menu:' + g.parent_key}))
    : [...place.keys()].sort((a, b) => (place.get(a) === place.get(b) ? 0 : place.get(a) - place.get(b))
      || (a === 'Muud') - (b === 'Muud') || a.localeCompare(b, 'et')).map(c => ({key: c, label: c}));
  if (extras.length) groups.push({key: 'lisandid', label: 'Lisandid'});
  const combos = S.markSoldOut ? [] : S.combos;             // what is sold out is said of its products
  if (combos.length) groups.unshift({key: 'komplektid', label: 'Komplektid'});
  const byId = new Map(S.products.map(p => [p.id, p]));
  const categories = [{key: 'Kõik', label: 'Kõik'}, ...groups];
  if (!categories.some(c => c.key === S.category)) S.category = 'Kõik';      // its last product is gone: no empty menu
  // The groups of the menu stand in one row; the groups inside the chosen one come under it.
  const under = el('div', 'category-bar sub'); under.id = 'subcategory-bar';
  const above = (key) => groups.find((g) => g.key === key)?.under ?? null;
  const rootOf = (key) => { let k = key; while (above(k) != null) k = above(k); return k; };
  const mark2 = () => {
    const root = rootOf(S.category), kids = groups.filter((g) => g.under != null && g.under === (groups.some((x) => x.under === S.category) ? S.category : above(S.category)));
    cats.querySelectorAll('button').forEach((x) => { x.classList.toggle('active', x.dataset.groupKey === root); x.setAttribute('aria-pressed', String(x.dataset.groupKey === root)); });
    const up = kids[0]?.under;
    under.replaceChildren(...(up ? [{ key: up, label: 'Kõik siin' }, ...kids.map((g) => ({ key: g.key, label: g.short }))] : []).map(tab)); under.hidden = !up;
    under.querySelectorAll('button').forEach((x) => { x.classList.toggle('active', x.dataset.groupKey === S.category); x.setAttribute('aria-pressed', String(x.dataset.groupKey === S.category)); });
  };
  const tab = (c) => {
    const b = el('button', 'category-btn', c.short && c.under == null ? c.short : c.label); b.type = 'button'; b.dataset.groupKey = c.key;
    b.addEventListener('click', () => { S.category = c.key; mark2(); filterProducts(); });
    return b;
  };
  cats.append(...categories.filter((c) => c.under == null).map(tab)); mark2();
  const at = new Map(groups.map((g, i) => [g.key, i]));
  const own = layout ? groupTones(S.menu.layout) : null;
  const goodsFirst = groups.filter((g) => g.key !== 'komplektid');      // a combo does not recolour the groups after it
  const tone = new Map(goodsFirst.map((g, i) => [g.key, own?.get(g.key.slice(5)) || ICONS[g.key]?.[1] || TONES[i % TONES.length]]));
  tone.set('komplektid', 'plain');
  // The order inside a group: as published, else by name. A product whose offer is gone has no tile (never invent a price).
  const entries = layout
    ? S.menu.layout.placements.map(placement => ({p: byId.get(placement.product_id), placement, group: 'menu:' + placement.group_key}))
      .filter(x => x.p).sort((a, b) => at.get(a.group) - at.get(b.group))
    : goods.filter(p => !p.variant_of_id || !byId.has(p.variant_of_id))      // a variant is chosen in the base product's dialog
      .map(p => ({p, placement: null, group: p.category}))
      .sort((a, b) => at.get(a.group) - at.get(b.group) || a.p.name.localeCompare(b.p.name, 'et') || a.p.id - b.p.id);
  entries.push(...extras.map(p => ({p, placement: null, group: 'lisandid'})));
  let shown = null;
  const tileOf = ({p, placement, group}) => {
    const label = placement ? placement.label : p.name;
    const b = el('button', 'product'); b.dataset.tone = placement?.tone || tone.get(group); b.dataset.group = group; b.type = 'button';
    b.dataset.product = String(p.id); b.dataset.category = placement ? p.category : group; b.dataset.name = p.name.toLocaleLowerCase('et');
    b.dataset.label = label.toLocaleLowerCase('et');
    if (placement) {
      b.dataset.placement = placement.key;
      b.dataset.groupPath = ancestry(placement.group_key).map(g => 'menu:' + g.key).join(' ');
    }
    b.dataset.sku = (p.sku || '').toLocaleLowerCase('et');
    b.dataset.codes = [p, ...(p.variants ? variantsOf(p) : [])].flatMap((x) => x.barcodes).join(' ');
    b.append(softName(label), el('span', 'product-price'), el('span', 'product-left'));
    b.addEventListener('click', () => addProduct(p.id));
    if (p.picture) photos.put(b, p.picture);
    paintProduct(p, b);
    return b;
  };
  if (combos.length) {
    const h = el('h3', 'menu-group', 'Komplektid'); h.dataset.group = 'komplektid';
    grid.append(h, ...combos.map((x) => comboTile(x, tone.get('komplektid'))));
  }
  for (const x of entries) {
    if (x.group !== shown) { shown = x.group; const h = el('h3', 'menu-group', groups[at.get(shown)].label); h.dataset.group = shown; grid.append(h); }
    grid.append(tileOf(x));
  }
  // On sale here, but the office gave it no button: the search finds it, and its „otsas“ can be marked.
  const placed = new Set(layout ? S.menu.layout.placements.map((x) => x.product_id) : []);
  const loose = !layout ? [] : goods.filter((p) => !placed.has(p.id) && !(p.variant_of_id && byId.has(p.variant_of_id)))
    .sort((a, b) => a.name.localeCompare(b.name, 'et') || a.id - b.id);
  tone.set('nuputa', 'plain');
  looseTiles = () => loose.map((p) => tileOf({ p, placement: null, group: 'nuputa' }));
  wrapper.append(toolbar, warning, note, cats, under, grid);
  input.addEventListener('input', filterProducts);
  input.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' || event.isComposing || event.repeat) return;
    event.preventDefault();
    const q = input.value.trim().toLocaleLowerCase('et');
    const named = () => S.products.some((p) => p.name.toLocaleLowerCase('et') === q || (p.sku || '').toLocaleLowerCase('et') === q);
    if (S.products.some((p) => p.barcodes.includes(q)) || (/^\d{6,}$/.test(q) && !named())) {
      addScanned(q);
      if (document.activeElement === input) input.select();          // the next scan replaces this one
      return;
    }
    if (!q || S.markSoldOut || paymentLocked() || !$('modal').hidden || S.orderBusy ||
        (S.mode === 'tables' && !S.order)) return;
    // Never infer a sale from a partial match or an ambiguous name/code.
    const matches = [...grid.querySelectorAll('.product:not([hidden])')].filter((b) =>
      b.dataset.name === q || b.dataset.label === q || b.dataset.sku === q);
    const matchingIds = new Set(matches.map(b => b.dataset.product || `komplekt ${b.dataset.combo}`));
    if (matchingIds.size !== 1) { announce('Vali toode loendist või sisesta täpne nimi, SKU või triipkood.'); return; }
    const tile = matches[0];
    const p = product(Number(tile.dataset.product));
    if (tile.dataset.combo ? tile.classList.contains('sold-out') : !p || p.sold_out) { announce('Toode ei ole müügis.'); return; }
    tile.click();
    input.select();
  });
  filterProducts();
}

function comboTile(x, tone) {
  const b = el('button', 'product combo'); b.type = 'button'; b.dataset.tone = tone; b.dataset.group = b.dataset.category = 'komplektid'; b.dataset.combo = String(x.id);
  b.dataset.name = b.dataset.label = x.name.toLocaleLowerCase('et'); b.dataset.sku = b.dataset.codes = '';
  b.append(softName(x.name), el('span', 'product-price'));
  b.addEventListener('click', () => addCombo(x.id));
  paintCombo(x, b);
  return b;
}

function paintCombo(x, b = document.querySelector(`#product-grid .product[data-combo="${x.id}"]`)) {
  if (!b) return;
  const { out } = choices(x, product), price = formatEuro(x.price_cents);
  b.classList.toggle('sold-out', out);
  b.querySelector('.product-price').textContent = out ? `OTSAS · ${price}` : price;
  b.setAttribute('aria-label', `Lisa ostukorvi: komplekt ${x.name}, ${price}${out ? ' (otsas)' : ''}`);
}

/** Price text, sold-out badge and label of one product tile. */
function paintProduct(p, b = null) {
  if (!b) {
    document.querySelectorAll(`#product-grid .product[data-product="${p.id}"]`).forEach(tile => paintProduct(p, tile)); paintChoices(p);
    for (const x of S.combos) if (x.parts.some((part) => part.products.includes(p.id))) paintCombo(x);
    return;
  }
  const price = p.open_price ? 'Vaba summa' : p.variants ? `alates ${formatEuro(p.price_cents)}` : `${formatEuro(p.price_cents)}${p.price_until ? ` kuni\u00a0${p.price_until}` : ''}`;
  b.classList.toggle('sold-out', Boolean(p.sold_out));
  b.querySelector('.product-price').textContent = p.sold_out ? `OTSAS · ${price}` : price;
  const label = b.querySelector('.product-name').textContent;
  const few = leftText(p); const badge = b.querySelector('.product-left');
  badge.textContent = few; badge.hidden = !few; badge.classList.toggle('none', few === 'Laos 0');
  b.setAttribute('aria-label', S.markSoldOut
    ? `${p.sold_out ? 'Märgi jälle müüki' : 'Märgi otsas'}: ${label}`
    : `Lisa ostukorvi: ${label}, ${price}${p.sold_out ? ' (otsas)' : ''}${few ? `, ${few.toLowerCase()}` : ''}`);
}

/** Re-read sold-out marks (another till may have changed them). */
async function refreshSoldOut() {
  const hadMenuProblem = Boolean(S.menuProblem) || !S.menuKnown;
  try { if (!await loadProducts()) return; }
  catch {
    S.menuProblem = 'Menüüd ei saanud laadida. Proovi uuesti.';
    whenReleased(redrawMenu); return;
  }
  S.products.forEach(paintChoices);
  if (S.menu || S.menuProblem || hadMenuProblem) whenReleased(redrawMenu);
  else S.products.forEach((p) => paintProduct(p));
  cartChanged();          // loadProducts dropped the quote: ask the server again (else Pay stays disabled)
}

function filterProducts() {
  const input = $('product-search');
  if (!input) return;
  const q = input.value.toLocaleLowerCase('et').trim();
  let visible = 0;
  const wanted = Boolean(q) || S.markSoldOut, there = document.querySelectorAll('#product-grid .product[data-group="nuputa"]');
  if (wanted && !there.length) $('product-grid').append(...looseTiles()); else if (!wanted) there.forEach((b) => b.remove());
  document.querySelectorAll('#product-grid .product').forEach((b) => {
    const inGroup = S.category === 'Kõik' || (S.menu ? (b.dataset.groupPath || b.dataset.group).split(' ').includes(S.category) : S.category === b.dataset.category);
    const ok = (inGroup || (b.dataset.group === 'nuputa' && q)) && (b.dataset.name.includes(q) || b.dataset.label.includes(q) || b.dataset.sku.includes(q)
      || (q.length >= 4 && b.dataset.codes.split(' ').some((c) => c.startsWith(q))));
    b.hidden = !ok; if (ok) visible++;
  });
  // A heading only where several groups stand together.
  document.querySelectorAll('#product-grid .menu-group').forEach((h) => {
    h.hidden = S.category !== 'Kõik' || $('category-bar').childElementCount < 3
      || !document.querySelector(`#product-grid .product[data-group="${CSS.escape(h.dataset.group)}"]:not([hidden])`);
  });
  let empty = $('no-products');
  if (!visible && !empty) { empty = el('p', 'muted-p', 'Tooteid ei leitud. Proovi teist otsingut.'); empty.id = 'no-products'; $('product-module').append(empty); }
  if (empty) empty.hidden = visible !== 0;
}

function renderExpress() { const root = $('view-root'); root.replaceChildren(); renderProductGrid(root); }

/** Redraw the menu under the cashier's hands: only the products change. The typed search, the message, the
 * scrolling and the button or field in use stay (F79: also right after a tap, and also at a table).
 * The same products again (the first word of the live stream, a new connection): the tiles under the hand stay. */
function redrawMenu() {
  const old = $('product-module');        // none: it waited for a press that opened another view
  if (!old) return;
  if (menuDrawn === menuShape()) { S.products.forEach((p) => paintProduct(p)); return; }
  const typed = $('product-search'); const said = $('sold-out-note'); const cats = $('category-bar').scrollLeft;
  const used = old.contains(document.activeElement) ? document.activeElement : null;
  const fresh = document.createDocumentFragment();
  renderProductGrid(fresh);
  old.replaceWith(fresh);
  const input = $('product-search'); const note = $('sold-out-note');
  input.value = typed.value;
  note.textContent = said.textContent; note.hidden = said.hidden;
  $('category-bar').scrollLeft = cats;
  filterProducts();
  if (!used) return;
  const now = $('product-module');
  const same = used.id ? $(used.id)
    : used.dataset.placement ? now.querySelector(`.product[data-placement="${used.dataset.placement}"]`)
      : used.dataset.product ? now.querySelector(`.product[data-product="${used.dataset.product}"]`)
        : [...now.querySelectorAll('.category-btn')].find(b => b.dataset.groupKey === used.dataset.groupKey);
  same?.focus({ preventScroll: true });
  if (same === input) input.setSelectionRange(typed.selectionStart, typed.selectionEnd);
}


function renderTables() {
  const root = $('view-root'); root.replaceChildren();
  const section = el('section');
  const msg = el('div', 'order-message'); msg.id = 'order-message'; msg.setAttribute('role', 'status');
  const grid = el('div', 'table-grid'); grid.id = 'table-grid';
  // A phone has no room for the plan and the menu at once: with a table chosen only that table stands above the menu.
  const others = el('button', 'secondary-btn table-others'); others.type = 'button'; others.id = 'table-others';
  others.addEventListener('click', () => { S.wholeRoom = true; drawTables(); pressOver().then(() => $('table-grid')?.querySelector('button')?.focus()); });
  S.wholeRoom = true;                                      // „Lauad“ always begins with the room
  section.append(msg, tableJump(), openBillsButton(), grid, others);
  root.append(section);
  renderTableGrid();
  renderProductGrid(root);
  refreshTables();
}

/** Every open bill of the place in one list, oldest first, with what it still owes (owner 30.12). */
function openBillsButton() {
  const b = el('button', 'secondary-btn open-bills-btn'); b.type = 'button'; b.id = 'open-bills'; b.hidden = true;
  b.addEventListener('click', showOpenBills); return b;
}
function drawOpenBillsButton() {
  const b = $('open-bills'); if (!b) return;
  const n = S.tables.reduce((m, t) => m + (t.open_order?.item_count ? t.open_order.bills || 1 : 0), 0);
  b.hidden = !n; b.textContent = `Avatud arved (${n})`;
}
function showOpenBills() {
  openModal(async (c) => {
    const title = el('h2', null, 'Avatud arved'); title.id = 'dialog-title';
    const list = el('div', 'parked-list'); list.id = 'open-bills-list'; const sum = el('p', 'muted'); sum.id = 'open-bills-sum'; sum.setAttribute('role', 'status'); sum.textContent = 'Laadin arveid…';
    const again = el('button', 'secondary-btn', 'Proovi uuesti'); again.type = 'button'; again.hidden = true;
    const back = el('button', 'secondary-btn', 'Tagasi'); back.type = 'button'; back.addEventListener('click', closeModal);
    const read = async () => {
      again.hidden = true;
      try {
        const { data } = await api('/api/v1/open-bills'); if (!list.isConnected) return;
        sum.textContent = data.count ? `${data.count} ${data.count === 1 ? 'arve' : 'arvet'} · maksta ${formatEuro(data.remaining_cents)}${data.unknown ? ` · ${data.unknown} arvel puudub hind` : ''}` : 'Ühtegi avatud arvet ei ole.';
        list.replaceChildren(...data.bills.map((x) => {
          const b = el('button', 'parked-open open-bill'); b.type = 'button'; b.dataset.order = x.order_id;
          const mins = Math.max(0, Math.floor((Date.now() - Date.parse(x.opened_at)) / 60000));
          const top = el('strong'); top.append(el('span', null, `${x.table}${x.guest_bill ? ' · külalise arve' : ''}`), el('span', 'open-bill-sum', x.remaining_cents == null ? 'hind puudub' : formatEuro(x.remaining_cents)));
          b.append(top, el('span', null, [{ ready: 'Valmis, vii lauda', kitchen: 'Köögis', open: '' }[x.state], x.paid_cents ? `tasutud ${formatEuro(x.paid_cents)}` : '', `${x.item_count} tk`, x.old ? 'eelmisest päevast' : mins < 60 ? `${mins} min` : `${Math.floor(mins / 60)} h ${mins % 60} min`, x.opened_by || ''].filter(Boolean).join(' · ')));
          b.addEventListener('click', () => { closeModal(); openAtTable(x.table_id, () => api(`/api/v1/orders/${x.order_id}`)); });
          return b;
        }));
      } catch (e) { if (list.isConnected) { sum.textContent = `Arveid ei saanud laadida: ${e.message}`; again.hidden = false; } }
    };
    again.addEventListener('click', read); c.append(title, sum, list, again, back); await read(); list.querySelector('button')?.focus();
  });
}

/** Many tables: the number and Enter open one, also when it stands far down the map. */
const MANY_TABLES = 12;
function tableJump() {
  const box = el('div', 'table-jump'); box.id = 'table-jump'; box.hidden = S.tables.length < MANY_TABLES;
  const lab = el('label', null, 'Ava laud numbriga'); lab.htmlFor = 'table-nr';
  const nr = el('input'); nr.id = 'table-nr'; nr.autocomplete = 'off'; nr.inputMode = 'numeric'; nr.maxLength = 20; nr.placeholder = 'nt 12';
  const said = el('span', 'jump-found'); said.setAttribute('role', 'status');
  nr.addEventListener('input', () => { said.textContent = ''; });
  nr.addEventListener('keydown', (ev) => {
    if (ev.key !== 'Enter' || ev.isComposing) return;
    ev.preventDefault();
    const q = nr.value.trim().toLowerCase(); if (!q) return;
    const digits = (x) => x.replace(/\D/g, '').replace(/^0+(?=\d)/, '');
    const exact = S.tables.filter((t) => t.name.toLowerCase() === q || t.code.toLowerCase() === q);
    const found = exact.length ? exact : S.tables.filter((t) => /^\d+$/.test(q) && digits(t.name) === digits(q));
    const go = (t) => { nr.value = ''; said.replaceChildren(); nr.blur(); selectTable(t.id); };
    if (found.length === 1) { go(found[0]); return; }
    // „Laud 1“ and „Terrass 1“: the waiter says which.
    said.replaceChildren(...(found.length ? found.map((t) => { const b = el('button', 'secondary-btn', t.name); b.type = 'button'; b.addEventListener('click', () => go(t)); return b; }) : ['Sellist lauda pole']));
    if (!found.length) nr.select();
  });
  box.append(lab, nr, said); return box;
}

function renderTableGrid() {
  drawOpenBillsButton();
  const jump = $('table-jump'); if (jump) jump.hidden = S.tables.length < MANY_TABLES;
  const grid = $('table-grid');
  if (!grid) return;
  const others = $('table-others'), done = S.tables.filter((t) => t.id !== S.tableId && t.open_order?.state === 'ready').length;
  others.textContent = `Teised lauad${done ? ` · ${done} valmis` : ''}`; others.classList.toggle('has-ready', done > 0);
  grid.parentElement.classList.toggle('one-table', Boolean(S.tableId) && !S.wholeRoom);
  grid.replaceChildren();
  if (S.tablesError) grid.append(stateBox('error', `Laudu ei saanud serverist laadida: ${S.tablesError}`));
  // Owner 09.12 (saalikaart): placed tables stand where the office put them; the rest follow.
  const placed = S.tables.filter((tb) => tb.map_row && tb.map_col);
  const cols = Math.max(0, ...placed.map((tb) => tb.map_col));
  grid.classList.toggle('floor-map', placed.length > 0);
  grid.style.gridTemplateColumns = placed.length ? `repeat(${cols}, minmax(92px, 1fr))` : '';
  const rows = Math.max(0, ...placed.map((tb) => tb.map_row));
  for (const tb of S.tables) {
    const o = tb.open_order;
    const count = o?.item_count || 0;
    // Kitchen and payment are separate signals: ready food shows also on a part-paid bill (AION 10.12).
    const paid = Boolean(o && (o.partly_paid || o.status === 'partially_paid'));
    const state = o ? (o.state === 'open' && paid ? 'paying' : o.state || 'open') : 'free';
    const b = el('button', `table-card state-${state}${tb.id === S.tableId ? ' selected' : ''}${count ? ' occupied' : ''}`); b.type = 'button';
    b.dataset.table = tb.code; b.dataset.state = state;
    if (tb.map_row && tb.map_col) { b.style.gridRow = String(tb.map_row); b.style.gridColumn = String(tb.map_col); }
    else if (placed.length) b.style.gridRow = String(rows + 1);   // not placed: a row below the map
    const mins = o?.opened_at ? Math.max(0, Math.floor((Date.now() - Date.parse(o.opened_at)) / 60000)) : null;
    const word = [{ paying: 'Osaliselt tasutud', ready: 'Valmis – vii lauda', kitchen: 'Köögis', open: 'Arve avatud' }[state],
      state === 'ready' && o.cooking ? 'köögis veel' : '', paid && state !== 'paying' ? 'Osaliselt tasutud' : ''].filter(Boolean).join(' · ');
    const head = el('strong', null, tb.name);
    b.append(head, el('small', null, o ? `${word} · ${o.bills > 1 ? `${o.bills} arvet · ` : ''}${o.guests ? `${o.guests} külalist · ` : ''}${count} tk${mins != null ? ` · ${mins} min` : ''}` : `Vaba${tb.seats ? ` · ${tb.seats} kohta` : ''}`));
    b.setAttribute('aria-label', `${tb.name}: ${o ? `${word}, ${count} toodet` : 'vaba'}${tb.seats ? `, ${tb.seats} kohta` : ''}`);
    b.addEventListener('click', () => selectTable(tb.id));
    grid.append(b);
  }
  const msg = $('order-message');
  if (msg) { msg.textContent = S.orderMsg.text; msg.className = `order-message ${S.orderMsg.cls}`; msg.hidden = !S.orderMsg.text; }
}

function setOrderMessage(text, cls = '') {
  S.orderMsg = { text, cls };
  if (text) announce(text);
  drawTables();
}

/** {bill: version} of every unpaid bill at this bill's table, as this till last read them. */
const billVersions = (o) => Object.fromEntries([...(o.bills?.length ? o.bills : [o])].map((x) => [x.id, x.id === o.id ? o.version : x.version]));

/** Keep the table card's item count in step with our own edits until the next poll. */
function syncTableSummary() {
  if (!S.order) return;
  const tb = S.tables.find((x) => x.id === S.order.table_id);
  if (!tb) return;
  const others = (S.order.bills || []).filter((x) => x.id !== S.order.id);    // guests' own bills at the same table
  const count = S.order.lines.reduce((n, l) => n + l.quantity, 0);
  tb.open_order = { ...(tb.open_order || { state: 'open', opened_at: new Date().toISOString() }), versions: billVersions(S.order), bills: others.length + 1, guests: S.order.guests,
    ...(others.length ? {} : { id: S.order.id, version: S.order.version, status: S.order.status }),
    item_count: others.reduce((n, x) => n + x.item_count, count) };
}

function refreshTableView() {
  syncTableSummary();
  if (S.mode === 'tables') drawTables();
  drawBasket(); scheduleQuote();
}

async function loadTables() {
  try { S.tables = (await api('/api/v1/tables')).data; S.tablesError = ''; } catch (e) { S.tablesError = e.message; }
}

/** Re-read the open order from the server; never replaces it with an OLDER version. */
async function reloadOrder() {
  const cur = S.order;
  if (!cur) return;
  try {
    const { data } = await api(`/api/v1/orders/${cur.id}`);
    if (S.order?.id !== data.id) return;
    if (!['open', 'partially_paid'].includes(data.status)) {
      // Closed by the payment that this till is making: the news of it may come before its own answer, which says what is next.
      if (S.bill?.orderId === data.id && ['sending', 'unconfirmed'].includes(S.bill.state)) return;
      S.order = null; S.tableId = null; S.orderGen++; saveView();
      setOrderMessage(data.status === 'merged' ? `${data.table_name}: arve liideti teise laua arvega (teises seadmes).`
        : data.status === 'voided' ? `${data.table_name}: tühi arve on suletud ja laud vaba.`
        : `${data.table_name}: arve on tasutud (teises seadmes või aknas).`);
      return;
    }
    if (data.version >= S.order.version) { S.order = data; S.tableId = data.table_id; saveView(); } // moved on another device
  } catch (e) {
    if (!(e instanceof NetworkError) && S.order?.id === cur.id) { S.order = null; S.tableId = null; S.orderGen++; saveView(); }
  }
}

/** Poll: table list + our bill. Skipped while a money operation is pending. */
async function refreshTables() {
  await loadTables();
  let changed = false;
  if (S.order && !S.orderBusy && !paymentLocked()) {
    const summary = S.tables.find((x) => x.id === S.order.table_id)?.open_order;
    if (!summary || JSON.stringify(summary.versions) !== JSON.stringify(billVersions(S.order))) {
      const before = S.order?.version;
      await reloadOrder();
      changed = S.order?.version !== before || !S.order;
    }
  }
  if (S.mode !== 'tables') return;
  syncTableSummary();
  drawTables(); renderDeliveredButton();
  if (changed) { drawBasket(); scheduleQuote(); }
}

/** Several bills at one table (owner 29.12): one tap between them, each with what it still owes. */
function drawBillChips() {
  const box = $('bill-chips'), bills = S.mode === 'tables' ? S.order?.bills || [] : [];
  box.hidden = !bills.length;
  box.replaceChildren(...bills.map((x, i) => {
    const b = el('button'); b.type = 'button'; b.dataset.bill = x.id;
    b.append(`Arve ${i + 1}${x.status === 'partially_paid' ? ' · osaliselt tasutud' : ''}`, el('strong', null, formatEuro(x.remaining_cents)));
    b.setAttribute('aria-pressed', String(x.id === S.order.id)); b.disabled = S.orderBusy;
    b.addEventListener('click', () => { if (x.id !== S.order?.id) selectBill(x.id); });
    return b;
  }));
  if (!bills.length || !S.order.part_of || S.order.status !== 'open') return;
  const back = el('button', null, '↩ Ühenda'); back.type = 'button'; back.setAttribute('aria-label', 'Ühenda laua arvega'); back.id = 'bill-back'; back.disabled = S.orderBusy;
  back.addEventListener('click', putBillBack);
  box.append(back);
}

const selectBill = (id) => openAtTable(S.tableId, () => api(`/api/v1/orders/${id}`));

/** A guest's bill that nobody has paid goes back onto the table's bill. */
function putBillBack() {
  if (paymentLocked()) { announce('Pooleli makse: lõpeta see enne arvete ühendamist.'); return; }
  S.orderQueue = S.orderQueue.then(async () => {
    const o = S.order;
    if (!o?.part_of || S.orderBusy) return;
    S.orderBusy = true; drawBasket();
    try {
      const { data: whole } = await api(`/api/v1/orders/${o.part_of}`);
      const { data } = await api(`/api/v1/orders/${o.id}/merge`, { method: 'POST', body: { version: o.version, target_order_id: whole.id, target_version: whole.version } });
      S.orderGen++; S.order = data; S.kitchenPending = null;
      setOrderMessage('Tooted on tagasi laua arvel.', 'ok');
    } catch (e) {
      setOrderMessage(`Ei saanud ühendada: ${(e instanceof ApiError && MOVE_ERRORS[e.code]) || e.message}`, 'error');
      await reloadOrder();
    } finally { S.orderBusy = false; }
    refreshTableView();
  }).catch(() => { S.orderBusy = false; });
}

/** The bill as the guest may see it before paying, on the screen or on paper. Not a receipt. */
async function showBill() {
  const o = S.order;
  if (S.mode !== 'tables' || !o) return;
  await S.orderQueue;                                   // what was just tapped is on the bill
  openModal(async (c) => {
    const title = el('h2', null, `Arve kliendile: ${o.table_name}`); title.id = 'dialog-title';
    const text = el('pre', 'receipt print-area', 'Laadin arvet…'); text.id = 'bill-text';
    const print = el('button', 'primary-btn', 'Prindi'); print.type = 'button'; print.id = 'bill-print'; print.disabled = true;
    print.addEventListener('click', printReport);
    c.append(title, text, print);
    try { text.textContent = (await api(`/api/v1/orders/${o.id}/bill.txt`)).data; print.disabled = false; }
    catch (e) { text.textContent = `Arvet ei saanud laadida: ${e.message}`; }
  });
}

/** Opening the bill goes through the same queue as edits, so taps made right
 * after choosing a table are applied to that table's bill, not dropped. */
const selectTable = (id) => openAtTable(id, () => api(`/api/v1/tables/${id}/order`, { method: 'POST' }));   // get-or-create

function openAtTable(id, read) {
  if (paymentLocked()) { announce('Pooleli makse: lõpeta see enne laua vahetamist.'); return; }
  const gen = ++S.orderGen; // drop edits queued for the previous bill
  S.tableId = id; S.order = null; S.kitchenPending = null; S.orderMsg = { text: '', cls: '' }; S.wholeRoom = false;
  saveView();
  refreshTableView();
  if (matchMedia('(max-width: 640px)').matches) scrollTo(0, 0);      // the plan has shrunk: the table and the menu are in view
  S.orderQueue = S.orderQueue.then(async () => {
    if (gen !== S.orderGen) return;
    try {
      const { data } = await read();
      if (gen !== S.orderGen) return;
      S.order = data; saveView();
      announce(`Valitud ${data.table_name}`);
    } catch (e) {
      if (gen !== S.orderGen) return;
      S.tableId = null; saveView();
      setOrderMessage(`Arvet ei saanud avada: ${e.message}`, 'error');
    }
    refreshTableView();
  }).catch(() => {});
}

/** An empty bill (a table tapped by mistake) is closed; queued like every edit, so an item just tapped stays. */
/** F67: shown only while the kitchen has something ready for this bill (the server says so). */
function renderDeliveredButton() {
  const b = $('table-delivered-button');
  const mine = S.mode === 'tables' && S.order && S.tables.find((x) => x.id === S.order.table_id)?.open_order;
  b.hidden = !(mine && (mine.id === S.order.id || mine.versions?.[S.order.id]) && mine.state === 'ready');
  b.disabled = Boolean(S.deliverBusy);
}

async function tableDelivered() {
  const o = S.order;
  if (!o || S.deliverBusy) return;
  S.deliverBusy = true; renderDeliveredButton();
  try {
    await api(`/api/v1/orders/${o.id}/delivered`, { method: 'POST' });   // safe to repeat: takes only what is ready
    await loadTables();
    if (S.order?.id === o.id) setOrderMessage(`${o.table_name}: toit on lauas.`);
  } catch (e) {
    if (S.order?.id === o.id) setOrderMessage(`Ei saanud märkida: ${e.message}`, 'error');
  } finally { S.deliverBusy = false; drawTables(); renderDeliveredButton(); }
}

function releaseTable() {
  const gen = S.orderGen;
  S.orderQueue = S.orderQueue.then(async () => {
    const o = S.order;
    if (gen !== S.orderGen || !o || o.lines.length || paymentLocked()) return;
    S.orderBusy = true; drawBasket();
    try {
      await api(`/api/v1/orders/${o.id}/release`, { method: 'POST', body: { version: o.version } });
      S.orderGen++; S.order = null; S.tableId = null; saveView();
      const tb = S.tables.find((x) => x.id === o.table_id);
      if (tb) tb.open_order = null;
      setOrderMessage(`${o.table_name} on vaba.`);
    } catch (e) {
      S.orderGen++;
      await reloadOrder();   // the answer may be lost although the table is free
      if (S.order) setOrderMessage(e instanceof ApiError && e.code === 'order_changed'
        ? 'Arvet muudeti teises seadmes – näitan värsket arvet.' : `Lauda ei saanud vabastada: ${e.message}`, 'error');
    } finally { S.orderBusy = false; }
    refreshTableView();
    loadTables().then(drawTables);
  }).catch(() => { S.orderBusy = false; });
}

/**
 * Edits of the server bill are serialized: each queued edit is applied to the
 * LATEST order and sent with its version. A 409 means another device changed
 * the bill first: we reload, show it, and drop the edits still queued (they
 * were meant for the bill as it looked before).
 */
function mutateOrder(apply, okMsg = '') {
  const gen = S.orderGen;
  S.orderQueue = S.orderQueue.then(async () => {
    if (gen !== S.orderGen || !S.order || paymentLocked()) return;
    const changed = basketLines();
    if (!apply(changed)) { refreshTableView(); return; }
    // ``line_id`` keeps a line; a row without it is a new one.
    const lines = changed.sort((a, b) => a.product_id - b.product_id).map((ln) => ({ ...(ln.line_id && !ln.combo ? { combo: null } : {}), ...lineBody(ln), extras: extraIds(ln),
      ...(ln.course ? { course: ln.course } : {}), ...(ln.line_id ? { line_id: ln.line_id } : {}) }));
    const order = S.order;
    S.orderBusy = true; drawBasket();
    try {
      const { data } = await api(`/api/v1/orders/${order.id}/lines`, { method: 'PUT', body: { version: order.version, lines } });
      if (S.order?.id === data.id) S.order = data;
      S.orderMsg = { text: '', cls: '' };
      if (okMsg) announce(okMsg);
    } catch (e) {
      S.orderGen++;
      S.orderBusy = false;
      if (e instanceof ApiError && e.code === 'order_changed') {
        await reloadOrder();
        setOrderMessage('Arvet muudeti teises seadmes – näitan värsket arvet. Korda viimast muudatust.', 'error');
      } else if (e instanceof ApiError && e.code === 'order_not_open') {
        await reloadOrder();
        if (S.order?.status === 'partially_paid') setOrderMessage('Arve on osaliselt tasutud – ridu enam ei muudeta. Jätka maksmist.', 'error');
      } else if (e instanceof ApiError && e.code === 'combo_changed') {
        await reloadOrder(); await refreshSoldOut();
        setOrderMessage(e.message, 'error');
      } else if (e instanceof ApiError && e.code === 'sold_out') {
        await reloadOrder(); await refreshSoldOut();
        setOrderMessage('Toode on selles kohas otsas – rohkem seda lisada ei saa.', 'error');
      } else {
        setOrderMessage(`Arvet ei salvestatud: ${e.message}`, 'error');
      }
    } finally { S.orderBusy = false; }
    refreshTableView();
  }).catch(() => { S.orderBusy = false; });
  return S.orderQueue;
}

function renderKitchen() {
  const root = $('view-root'); root.replaceChildren();
  // Each station sees only what it makes (expo / manager: "Kõik").
  const filter = el('div', 'kds-filter'); filter.id = 'kds-filter'; filter.setAttribute('role', 'group'); filter.setAttribute('aria-label', 'Valmistuskoht');
  for (const [v, txt] of [['all', 'Kõik'], ['kitchen', 'Köök'], ['bar', 'Baar']]) {
    const fb = el('button', (S.kdsStation || 'all') === v ? 'active' : '', txt); fb.type = 'button'; fb.dataset.station = v;
    fb.setAttribute('aria-pressed', String((S.kdsStation || 'all') === v));
    fb.addEventListener('click', () => {
      S.kdsStation = v;
      filter.querySelectorAll('button').forEach((x) => { x.classList.toggle('active', x === fb); x.setAttribute('aria-pressed', String(x === fb)); });
      renderTicketGrid();
    });
    filter.append(fb);
  }
  const grid = el('div', 'kds-grid'); grid.id = 'kds-grid';
  // Owner 08.12: kitchens set up in the office ("Grill", "Baar" …). This screen picks which
  // kitchen it is and then shows and finishes only that kitchen's lines.
  const kitchens = el('div', 'kds-filter kds-kitchens'); kitchens.id = 'kds-kitchens'; kitchens.setAttribute('role', 'group');
  kitchens.setAttribute('aria-label', 'Köök'); kitchens.hidden = true;
  const book = el('button', 'secondary-btn', 'Retseptid ja üritused'); book.type = 'button'; book.id = 'dish-book'; book.addEventListener('click', () => dishes.showBook());
  const tools = el('div', 'kds-tools'); tools.append(filter, book);
  const near = el('div', 'kds-events'); near.id = 'kds-events'; near.setAttribute('role', 'group'); near.setAttribute('aria-label', 'Lähemad üritused');
  root.append(kitchens, tools, near, grid);
  dishes.showNear(near);
  renderTicketGrid();
  dishes.load().then(drawTickets).catch(() => { /* the button says it when it is pressed */ });
  loadTimers();
  loadKitchens().then(loadTickets);
}

// Owner 08.12: the office sets when a ticket turns yellow / red at this place.
async function loadTimers() {
  try { S.kdsTimers = (await api('/api/v1/kitchen/timers')).data; } catch { /* keep the defaults */ }
  drawTickets();
}

const KDS_KITCHEN_KEY = 'axar.kds.kitchen';
async function loadKitchens() {
  try { S.kitchens = (await api('/api/v1/kitchen/kitchens')).data; } catch { S.kitchens = []; }
  let saved = null;
  try { saved = Number(localStorage.getItem(KDS_KITCHEN_KEY)) || null; } catch { /* private mode */ }
  S.kdsKitchen = S.kitchens.some((k) => k.id === saved) ? saved : null;
  renderKitchenPicker();
}

function renderKitchenPicker() {
  const box = $('kds-kitchens');
  if (!box) return;
  box.replaceChildren();
  box.hidden = !S.kitchens?.length;
  const filter = $('kds-filter'); if (filter) filter.hidden = Boolean(S.kdsKitchen);
  if (box.hidden) return;
  for (const k of [{ id: null, name: 'Kõik köögid' }, ...S.kitchens]) {
    const on = S.kdsKitchen === k.id;
    const b = el('button', on ? 'active' : '', k.printer_name ? `${k.name} · 🖨 ${k.printer_name}` : k.name); b.type = 'button';
    b.dataset.kitchen = k.id === null ? 'all' : k.name; b.setAttribute('aria-pressed', String(on));
    b.addEventListener('click', () => {
      S.kdsKitchen = k.id;
      try { if (k.id) localStorage.setItem(KDS_KITCHEN_KEY, String(k.id)); else localStorage.removeItem(KDS_KITCHEN_KEY); } catch { /* ok */ }
      renderKitchenPicker(); loadTickets();
    });
    box.append(b);
  }
}

// AION review #171: a list the server answered before a ticket action finished must not put
// the old status back. Each ticket action stamps the ticket; a list started before that stamp
// (or while the action is still in flight) keeps the screen's newer copy of that ticket.
// Lists that come back out of order are dropped (only the newest started one is applied).
const KDS = { pending: new Set(), touched: new Map(), clock: 0, loadSeq: 0, applied: 0 };

async function loadTickets() {
  const q = S.kdsKitchen ? `?kitchen_id=${S.kdsKitchen}` : '';
  const seq = ++KDS.loadSeq; const startedAt = KDS.clock;
  try {
    const fresh = (await api(`/api/v1/kitchen/tickets${q}`)).data;
    if (seq < KDS.applied) return;                     // a newer list is already on screen
    KDS.applied = seq;
    const mine = new Map(S.tickets.map((x) => [x.id, x]));
    const newer = (id) => mine.has(id) && (KDS.pending.has(id) || (KDS.touched.get(id) ?? -1) > startedAt);
    S.tickets = fresh.map((x) => (newer(x.id) ? mine.get(x.id) : x));
    S.ticketsError = '';
  } catch (e) { if (seq >= KDS.applied) S.ticketsError = e.message; }
  drawTickets();
}

// #60 UX-4b: a failed tap on a ticket says WHICH ticket and WHAT did not happen; the same
// button is the retry, and the message goes away once an action succeeds.
const KDS_FAILED = { ready: 'ei märgitud valmis', start: 'ei läinud töösse', recall: 'ei tulnud tagasi', served: 'ei märgitud välja antuks', cross: 'jäi märkimata' };
const KDS_DONE = { ready: 'valmis', start: 'töös', recall: 'on tagasi ekraanil', served: 'välja antud', cross: 'märgitud' };

const KDS_SEND = { // each endpoint is idempotent; paths stay literal (tests/test_quote_and_ui_assets.py)
  ready: (tk, part) => api(`/api/v1/kitchen/tickets/${tk.id}/ready`, { method: 'POST', ...part }),
  start: (tk, part) => api(`/api/v1/kitchen/tickets/${tk.id}/start`, { method: 'POST', ...part }),
  recall: (tk, part) => api(`/api/v1/kitchen/tickets/${tk.id}/recall`, { method: 'POST', ...part }),
  cross: (tk, part, line) => api(`/api/v1/kitchen/tickets/${tk.id}/lines/${line.line_id}/done`, { method: 'POST', body: { ...part.body, done: !line.crossed } }),
  served: (tk) => api(`/api/v1/kitchen/tickets/${tk.id}/served`, { method: 'POST' }),
};

// AION review #171: the lock belongs to the TICKET, not to the tapped DOM button – a poll or
// live refresh during the request re-draws the cards, and the new buttons stay locked until
// the server answers. Other tickets stay usable; after an error the same button is the retry.
/** part: the kitchen or the station on the screen when it was tapped. */
async function ticketAction(tk, action, btn, part = {}, line = null) {
  if (KDS.pending.has(tk.id)) return;
  KDS.pending.add(tk.id);
  const card = btn.closest('.ticket');        // locked where it stands; a list drawn meanwhile locks it by KDS.pending
  card?.setAttribute('aria-busy', 'true');
  (card || btn.parentElement).querySelectorAll('button').forEach((x) => { x.disabled = true; });
  try {
    const { data } = await KDS_SEND[action](tk, part, line);
    S.tickets = S.tickets.map((x) => (x.id === data.id ? data : x));
    S.kdsActionError = '';
    announce(`${tk.express && action === 'served' ? 'Tellimus' : 'Pilet'} #${tk.ticket_no} ${KDS_DONE[action]}`);
  } catch (e) {
    S.kdsActionError = `Pilet #${tk.ticket_no} ${KDS_FAILED[action]}: ${e.message} Proovi uuesti.`;
  } finally {
    KDS.pending.delete(tk.id);
    KDS.touched.set(tk.id, ++KDS.clock);
  }
  drawTickets();
}

function renderTicketGrid() {
  const grid = $('kds-grid');
  if (!grid) return;
  grid.replaceChildren();
  if (S.kdsActionError) grid.append(stateBox('error', S.kdsActionError));
  if (S.ticketsError) grid.append(stateBox('error', `Pileteid ei saanud serverist laadida: ${S.ticketsError}`));
  // Open tickets oldest first (cook in order), then the most recent ready ones.
  const st = S.kdsKitchen ? 'all' : S.kdsStation || 'all';   // a chosen kitchen already filters on the server
  const shows = (l) => st === 'all' || (l.station || 'kitchen') === st;
  const mine = (tk) => tk.lines.some(shows);
  // What this screen finishes is exactly what it shows: the bar never marks the kitchen's food.
  const ownPart = S.kdsKitchen ? { body: { kitchen_id: S.kdsKitchen } } : st === 'all' ? {} : { body: { station: st } };
  // A station view has its own state, as a named kitchen has from the server.
  const statusOf = (tk) => {
    if (st === 'all' || ['ready', 'served'].includes(tk.status)) return tk.status;
    const own = tk.lines.filter(shows);
    return own.every((l) => l.ready) ? 'ready' : own.some((l) => l.started && !l.ready) ? 'in_progress' : 'new';
  };
  const isDone = (x) => ['ready', 'served'].includes(statusOf(x));
  const open = S.tickets.filter((x) => !isDone(x) && mine(x)).sort((a, b) => a.ticket_no - b.ticket_no);
  const ready = S.tickets.filter((x) => isDone(x) && mine(x)).slice(0, 12);
  if (!open.length && !ready.length && !S.ticketsError) grid.append(el('p', 'muted-p', st === 'bar' ? 'Baaril tellimusi pole.' : 'Köögipileteid pole.'));
  for (const tk of [...open, ...ready]) {
    const status = statusOf(tk);
    const done = status === 'ready' || status === 'served';
    const served = status === 'served';
    const started = status === 'in_progress';
    const card = el('article', `ticket${done ? ' done' : ''}${started ? ' started' : ''}${tk.express ? ' counter' : ''}${tk.void ? ' void' : ''}`); card.dataset.ticket = String(tk.ticket_no);
    card.dataset.status = status;
    const busy = KDS.pending.has(tk.id);
    if (busy) card.setAttribute('aria-busy', 'true');
    const mins = Math.max(0, Math.floor((Date.now() - Date.parse(tk.created_at)) / 60000));
    // Ticket timer colours like a kitchen display; the office sets the minutes (default 8 / 15).
    const { warn_min: warnMin = 8, late_min: lateMin = 15 } = S.kdsTimers || {};
    const age = el('small', `ticket-age${!done && mins >= lateMin ? ' late' : !done && mins >= warnMin ? ' warn' : ''}`, served ? 'VÄLJA ANTUD' : done ? 'VALMIS' : mins < 1 ? 'just nüüd' : `${mins} min`);
    const head = el('div', 'ticket-head');
    const name = el('strong');
    if (tk.void) name.append(el('span', 'ticket-kind void', 'TÜHISTUS'));   // stop making these
    if (started) name.append(el('span', 'ticket-kind started', 'TÖÖS'));
    if (tk.express) { const k = el('span', `ticket-kind${tk.away ? ' away' : ''}`, tk.away ? 'KAASA' : 'LETT'); name.append(k, `Tellimus #${tk.ticket_no}`); }
    else name.append(`${tk.table_name} · #${tk.ticket_no}`);
    if (tk.guests) name.append(el('span', 'ticket-moved ticket-guests', `${tk.guests} külalist`));
    if (tk.moved_from) name.append(el('span', 'ticket-moved', `enne ${tk.moved_from}`));   // F66: the bill moved
    head.append(name, age);
    const list = el('ul', 'ticket-list');
    // Several items: each is ticked off as it is made; the last tick is "Märgi valmis". One item has that button already.
    const ticks = !done && !tk.void && can('kitchen.update') && tk.lines.filter(shows).length > 1;
    for (const it of tk.lines) {
      if (!shows(it)) continue;
      const li = el('li', tk.void ? 'voided' : null);
      if (!tk.void && dishes.has(it.product_id)) {                     // the picture, the goods for this many and the steps
        const see = el('button', 'ticket-dish', `${it.quantity} × ${it.name}`); see.type = 'button'; see.setAttribute('aria-label', `${it.quantity} × ${it.name}: retsept`);
        see.addEventListener('click', () => dishes.open({ product_id: it.product_id }, it.quantity, { note: [it.extras, it.note].filter(Boolean).join(' · ') })); li.append(see);
      } else li.append(`${it.quantity} × ${it.name}`);
      if (it.kitchen && !S.kdsKitchen) li.append(el('span', 'station-tag kitchen-tag', it.kitchen.toUpperCase()));
      else if (it.station && !S.kdsKitchen) li.append(el('span', `station-tag ${it.station}`, it.station === 'bar' ? 'BAAR' : 'KÖÖK'));
      if (it.course) li.append(el('span', 'station-tag course-tag', `K${it.course}`));
      if (it.to_table) li.append(el('span', 'station-tag to-table', `→ ${it.to_table}`));   // F66: these units moved
      if ((it.ready || it.crossed) && !done) li.classList.add('line-done');
      if (ticks) {
        const c = el('button', 'line-tick', it.crossed || it.ready ? '✓' : ''); c.type = 'button';
        c.setAttribute('aria-pressed', String(it.crossed || it.ready)); c.setAttribute('aria-label', `Tehtud: ${it.quantity} × ${it.name}`);
        c.disabled = it.ready;                                          // another kitchen's part is already out
        c.addEventListener('click', () => ticketAction(tk, 'cross', c, ownPart, it));
        li.classList.add('has-tick'); li.prepend(c);
      }
      if (it.combo) li.append(el('span', 'station-tag combo-tag', it.combo));
      if (it.extras) li.append(el('div', 'ticket-extra', it.extras));
      if (it.note) li.append(el('div', 'ticket-note', `↳ ${it.note}`));
      list.append(li);
    }
    const b = el('button', `ticket-ready${done ? ' done' : ''}`, done ? (tk.void ? 'Nähtud ✓' : 'Valmis ✓') : tk.void ? 'Selge, ei tee' : 'Märgi valmis'); b.type = 'button';
    b.disabled = done;
    if (!done && !can('kitchen.update')) { // only kitchen staff / managers mark tickets ready
      b.hidden = true;
      card.append(el('small', 'muted', 'Valmis märgib köök.'));
    }
    b.addEventListener('click', () => ticketAction(tk, 'ready', b, ownPart));
    card.append(head, list);
    // Owner 08.12 ("töös"): the cook takes the ticket; the waiter and the pickup screen see it.
    if (status === 'new' && !tk.void && can('kitchen.update')) {
      const go = el('button', 'secondary-btn ticket-start', 'Alusta'); go.type = 'button';
      go.setAttribute('aria-label', `Alusta: pilet #${tk.ticket_no}`);
      go.addEventListener('click', () => ticketAction(tk, 'start', go, ownPart));
      card.append(go);
    }
    card.append(b);
    // Owner 08.12: "valmis" tapped by mistake – bring the ticket back (this kitchen's lines only).
    // Owner 08.12: a ready counter order handed to the customer leaves the pickup screen.
    if (done && !served && tk.express && tk.ticket_status === 'ready' && can('kitchen.update')) {
      const give = el('button', 'primary-btn ticket-served', 'Välja antud'); give.type = 'button';
      give.setAttribute('aria-label', `Välja antud: tellimus #${tk.ticket_no}`);
      give.addEventListener('click', () => ticketAction(tk, 'served', give));
      card.append(give);
    }
    if (done && !served && can('kitchen.update')) {
      const back = el('button', 'secondary-btn ticket-recall', 'Kutsu tagasi'); back.type = 'button';
      back.setAttribute('aria-label', `Kutsu tagasi: pilet #${tk.ticket_no}`);
      back.addEventListener('click', () => ticketAction(tk, 'recall', back, ownPart));
      card.append(back);
    }
    if (busy) card.querySelectorAll('button').forEach((x) => { x.disabled = true; });
    grid.append(card);
  }
}

const POLL_MS = 4000;
// ---------------------------------------------------------------- realtime
// Server-sent events read with fetch() (EventSource cannot send the Bearer and
// device headers). Frames are invalidations only: on each we re-read the
// affected view through the normal API. If the stream drops we reconnect with
// the last sequence (no event is missed); polling covers the gap.

const LIVE_SAFETY_POLL_MS = 30000;
const LIVE = { ctl: null, cursor: null, connected: false, backoff: 1000, pending: new Set(), timer: null };

function setLive(on) {
  LIVE.connected = on;
  const pill = $('net-status');
  pill.dataset.live = on ? '1' : '0';
  if (S.online) sayOnline(pill, on);
}

function stopLive() {
  const ctl = LIVE.ctl; LIVE.ctl = null;
  if (ctl) ctl.abort();
  setLive(false);
}

async function startLive() {
  stopLive();
  const ctl = new AbortController(); LIVE.ctl = ctl;
  let ended = false;
  try {
    const q = LIVE.cursor != null ? `?after=${LIVE.cursor}` : '';
    const res = await fetch(`/api/v1/events/stream${q}`, { headers: authHeaders(), signal: ctl.signal, cache: 'no-store' });
    if (LIVE.ctl !== ctl) return;
    if (res.status === 401) { if (AUTH.mode === 'server') sessionLost(); return; }
    if (!res.ok || !res.body) throw new Error(`HTTP ${res.status}`);
    setLive(true); LIVE.backoff = 1000;
    const reader = res.body.getReader(); const dec = new TextDecoder(); let buf = '';
    for (;;) {
      const { value, done } = await reader.read();
      if (done) { ended = true; break; }
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf('\n\n')) >= 0) { liveFrame(buf.slice(0, i)); buf = buf.slice(i + 2); }
    }
  } catch { if (ctl.signal.aborted) return; }
  if (LIVE.ctl !== ctl) return;           // replaced or stopped
  setLive(false);
  const wait = ended ? 200 : LIVE.backoff; // normal end (max duration): reconnect at once
  if (!ended) LIVE.backoff = Math.min(LIVE.backoff * 2, 30000);
  setTimeout(() => { if (LIVE.ctl === ctl) startLive(); }, wait);
}

function liveFrame(frame) {
  let type = 'message', id = null, data = null;
  for (const line of frame.split('\n')) {
    if (line.startsWith('event:')) type = line.slice(6).trim();
    else if (line.startsWith('id:')) id = line.slice(3).trim();
    else if (line.startsWith('data:')) { try { data = JSON.parse(line.slice(5)); } catch { data = null; } }
  }
  if (type === 'auth') { if (AUTH.mode === 'server') sessionLost(); return; }
  if (type === 'hello') {
    if (LIVE.cursor == null && data) LIVE.cursor = data.seq;
    LIVE.pending.add('snapshot');            // (re)connected: re-read what is on screen
  } else if (id && /^\d+$/.test(id)) {
    LIVE.cursor = Number(id);
    if (type.startsWith('order.')) LIVE.pending.add('tables');
    else if (type.startsWith('kitchen.')) { LIVE.pending.add('kitchen'); LIVE.pending.add('tables'); }
    else if (type.startsWith('drawer.') || type.startsWith('pos.')) LIVE.pending.add('drawer');
    else if (type.startsWith('catalog.') || type.startsWith('pricing.')) LIVE.pending.add('catalog');
  }
  clearTimeout(LIVE.timer);
  LIVE.timer = setTimeout(applyLive, 80);   // coalesce bursts
}

async function applyLive() {
  if (!BOOT.ready) return;      // the till is being loaded, for the next person too: that reads everything anew
  const session = AUTH.session;
  const p = LIVE.pending; LIVE.pending = new Set();
  askLeft({ again: true });     // any sale, bill or stock movement of this place may have changed it
  const all = p.has('snapshot');
  if ((all || p.has('tables')) && S.mode === 'tables') await refreshTables();
  if ((all || p.has('kitchen')) && S.mode === 'kitchen') await loadTickets();
  if ((all || p.has('kitchen')) && S.mode === 'pickup') await loadPickup();
  if (all || p.has('drawer')) await refreshDrawer();
  if ((all || p.has('tables')) && S.bill && !$('modal').hidden && ['input', 'error'].includes(S.bill.state)) await loadBill({ background: true });
  if (!BOOT.ready || session !== AUTH.session) return;
  if (all || p.has('catalog')) {
    try {
      if (!await loadProducts()) return;
      whenReleased(redrawMenu);
      // loadProducts dropped the quote (prices may have changed): ask the server again, else the
      // basket waits on "Arvutan serveris…" with Pay disabled until the cashier changes it.
      if (S.mode === 'express' || S.mode === 'tables') cartChanged();
    } catch { /* the next event or reload retries */ }
  }
}

function startPolling() {
  clearInterval(S.pollTimer);
  S.pollTimer = ['tables', 'kitchen', 'pickup'].includes(S.mode) ? setInterval(poll, POLL_MS) : null;
}
async function poll() {
  if (document.hidden || S.pollBusy) return;
  // With a live stream, polling is only a slow safety net.
  if (LIVE.connected && Date.now() - S.lastPoll < LIVE_SAFETY_POLL_MS) return;
  S.lastPoll = Date.now();
  S.pollBusy = true;
  try {
    if (S.mode === 'tables') await refreshTables();
    else if (S.mode === 'kitchen') { dishes.nearAgain($('kds-events')); await loadTickets(); }
    else if (S.mode === 'pickup') await loadPickup();
  } finally { S.pollBusy = false; }
}

// ------------------------------------------------------------ pickup display
// Owner 08.12: the customer screen at the counter. Big order numbers only (no names or
// items): "Valmistamisel" while the kitchen works, "Valmis" until handed over.
function renderPickup() {
  const root = $('view-root'); root.replaceChildren();
  const board = el('section', 'pickup-board'); board.id = 'pickup-board'; board.setAttribute('aria-live', 'polite');
  root.append(board);
  renderPickupBoard();
  loadPickup();
}

async function loadPickup() {
  try { S.pickup = (await api('/api/v1/kitchen/pickup')).data; S.pickupError = ''; } catch (e) { S.pickupError = e.message; }
  renderPickupBoard();
}

function renderPickupBoard() {
  const board = $('pickup-board');
  if (!board) return;
  board.replaceChildren();
  if (S.pickupError) board.append(stateBox('error', `Ei saanud serverist laadida: ${S.pickupError}`));
  const p = S.pickup || { preparing: [], ready: [] };
  for (const [key, title, nos] of [['preparing', 'Valmistamisel', p.preparing], ['ready', 'Valmis – tule järele', p.ready]]) {
    const col = el('div', `pickup-col ${key}`); col.id = `pickup-${key}`;
    col.append(el('h2', null, title));
    const list = el('ul', 'pickup-numbers');
    for (const no of nos) list.append(el('li', null, String(no)));
    if (!nos.length) list.append(el('li', 'pickup-empty', '—'));
    col.append(list);
    board.append(col);
  }
}

async function renderManager() {
  const root = $('view-root'); root.replaceChildren();
  const stats = el('div', 'stats-grid'); stats.id = 'report';
  const actions = el('div', 'manager-actions');
  const close = el('button', 'secondary-btn', 'Sulge kassavahetus'); close.type = 'button'; close.id = 'close-drawer';
  close.disabled = !S.drawer;
  close.addEventListener('click', closeDrawerDialog);
  actions.append(close, guideSetting());
  const salesBox = el('section'); salesBox.id = 'sales-list';
  if(hasOwnClock())root.append(clockPanel({api,el,stateBox,staffScope:clockScope}));
  if (!hasPermFor('manager')) { root.append(guideSetting()); return; }   // a cook: the own clock, no drawer and no sales
  root.append(stats, actions, receiptLookup(), salesBox);
  stats.append(el('p', 'muted-p', 'Laadin aruannet…'));
  // The tenant-wide report needs a manager/owner; the sales list (for
  // refunds) is loaded independently so a cashier can still request refunds.
  let bdate = today();
  try {
    if (!can('reports')) {                       // do not even ask; show the cashier's own shift instead
      stats.replaceChildren();
      const d = S.drawer;
      for (const [label, value, note] of d ? [
        ['Sularaha kassas (oodatud)', formatEuro(d.expected_cents), `vahetusraha ${formatEuro(d.opening_float_cents)}`],
        ['Sularahamüük', formatEuro(d.cash_sales_cents), 'selles vahetuses'],
        ['Tagastused', formatEuro(d.cash_refunds_cents), 'selles vahetuses'],
      ] : [['Vahetus', 'suletud', 'ava kassavahetus kiirmüügi vaates']]) {
        const box = el('div', 'stat'); box.append(el('small', null, label), el('strong', null, value), el('p', null, note)); stats.append(box);
      }
    } else {
      const { data: rep } = await api('/api/v1/reports/daily');
      if (S.mode !== 'manager') return;
      bdate = rep.business_date;
      stats.replaceChildren();
      for (const [label, value, note] of [
        ['Müük', formatEuro(rep.total_cents), `${rep.sale_count} tšekki`],
        ['Tagastused', formatEuro(rep.refund_total_cents), `${rep.refund_count} tagastust`],
        ['Sularaha neto', formatEuro(rep.net_cash_cents), 'laekunud − tagastatud'],
        ['Käibemaks neto', formatEuro(rep.net_vat_cents), day(rep.business_date)],
      ]) {
        const d = el('div', 'stat'); d.append(el('small', null, label), el('strong', null, value), el('p', null, note)); stats.append(d);
      }
    }
  } catch (e) {
    if (S.mode !== 'manager') return;
    stats.replaceChildren(el('div', 'pay-state error', e instanceof ApiError && e.status === 403
      ? 'Päevaaruannet näeb ainult juhataja või omanik.' : `Aruannet ei saanud laadida: ${e.message}`));
  }
  try {
    const { data: sales } = await api(`/api/v1/sales?business_date=${encodeURIComponent(bdate)}`);
    if (S.mode !== 'manager') return;
    salesBox.replaceChildren(el('div', 'section-label', 'Tänased müügid'));
    if (!sales.length) { salesBox.append(el('p', 'muted-p', 'Täna pole veel müüke.')); return; }
    salesBox.append(salesTable(sales));
  } catch (e) {
    salesBox.replaceChildren(el('div', 'pay-state error', `Müüke ei saanud laadida: ${e.message}`));
  }
}

// #48: a customer may bring a receipt back on a later day. The list below shows today only, so the
// receipt is found by the number printed on it (tenant-wide "123" or the till's own "K1-000123").
function receiptLookup() {
  const box = el('section', 'receipt-lookup'); box.id = 'receipt-lookup';
  const form = el('form', 'receipt-lookup-form');
  const label = el('label', null, 'Leia tšekk numbri järgi (ka varasem päev)'); label.htmlFor = 'receipt-find';
  const input = el('input'); input.id = 'receipt-find'; input.type = 'search'; input.autocomplete = 'off';
  input.placeholder = 'nt 123 või K1-000123'; input.maxLength = 24; input.enterKeyHint = 'search';
  const go = el('button', 'secondary-btn', 'Otsi'); go.type = 'submit'; go.id = 'receipt-find-go';
  const row = el('div', 'receipt-lookup-row'); row.append(input, go);
  const out = el('div'); out.id = 'receipt-found'; out.setAttribute('role', 'status'); out.setAttribute('aria-live', 'polite');
  form.append(label, row);
  box.append(form, out);
  let seq = 0;
  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const q = input.value.trim().replace(/^#/, '');
    if (!q) { out.replaceChildren(el('p', 'muted-p', 'Sisesta tšeki number.')); input.focus(); return; }
    const mine = ++seq;
    go.disabled = true; out.replaceChildren(el('p', 'muted-p', 'Otsin…'));
    try {
      const { data: found } = await api(`/api/v1/sales?receipt=${encodeURIComponent(q)}`);
      if (mine !== seq) return;
      out.replaceChildren(found.length ? salesTable(found, { withDate: true })
        : el('p', 'pay-state error', `Tšekki „${q}“ ei leitud. Kontrolli numbrit tšekil.`));
    } catch (e) {
      if (mine === seq) out.replaceChildren(el('p', 'pay-state error', `Otsing ebaõnnestus: ${e.message}`));
    } finally { if (mine === seq) go.disabled = false; }
  });
  return box;
}

function salesTable(sales, { withDate = false } = {}) {
  const table = el('table', 'sales-table day-sales');
  const thead = el('thead'); const hr = el('tr');
  for (const [h, cls] of [['Tšekk', ''], [withDate ? 'Kuupäev' : 'Aeg', ''], ['Kassa', ''], ['Makse', ''], ['Summa', 'num'], ['', '']]) hr.append(el('th', cls, h));
  thead.append(hr);
  const tbody = el('tbody');
  for (const sale of [...sales].reverse()) {
    const tr = el('tr'); tr.dataset.sale = sale.id;
    const time = (withDate ? when : clock)(sale.created_at);
    const reg = S.registers.find((r) => r.id === sale.register_id);
    const td = el('td'); const acts = el('div', 'sale-actions'); td.append(acts);
    const again = el('button', 'sale-receipt', 'Tšekk'); again.type = 'button';
    again.setAttribute('aria-label', `Näita tšekki ${sale.receipt_no}`);
    again.addEventListener('click', () => openReceiptCopy(sale));
    acts.append(again);
    if (['cash', 'card', 'mixed', 'transfer'].includes(sale.payment_method)) {
      // #48: a card sale goes back to the card through the terminal, never as cash from the drawer;
      // a mixed sale goes back to its card first, the rest in cash; a transfer sale is refunded by
      // crediting its (unpaid) invoice — no money moves.
      const card = sale.payment_method === 'card';
      const transfer = sale.payment_method === 'transfer';
      const label = card ? 'Tagasta kaardile' : transfer ? 'Krediteeri arve' : 'Tagasta';
      const b = el('button', null, `${label}…`); b.type = 'button';
      b.setAttribute('aria-label', `${label} tšekk ${sale.receipt_no}`);
      b.addEventListener('click', () => openRefundDialog(sale.id));
      acts.append(b);
    } else {
      // Said BEFORE a manager types a PIN: an unknown payment method is never refunded blindly.
      acts.append(el('small', 'muted refund-later', 'Tagastus pole selle makseviisi puhul võimalik'));
    }
    const no = sale.receipt_label && sale.receipt_label !== String(sale.receipt_no)
      ? `#${sale.receipt_no} (${sale.receipt_label})` : `#${sale.receipt_no}`;
    tr.append(el('td', null, no), el('td', null, time), el('td', null, reg ? reg.name : String(sale.register_id)),
      el('td', null, METHOD_ET[sale.payment_method] || sale.payment_method), el('td', 'num', formatEuro(sale.total_cents)), td);
    tbody.append(tr);
  }
  table.append(thead, tbody);
  return table;
}

// ----------------------------------------------------------------------- modal

// UX-4 (#60): while a dialog or the PIN screen is up, everything behind it is inert - Tab, Enter and a
// barcode/keyboard wedge cannot add a product, switch view or open the drawer menu behind an open
// payment (found: a product added behind the cash dialog vanished from the basket after the sale).
// One observer covers every path that shows or hides them, including the recovery screen.
function syncInert() {
  const auth = !$('auth-screen').hidden;
  const blocked = auth || !$('modal').hidden;
  document.querySelector('.app-shell').inert = blocked;
  $('mini-cart').inert = blocked;
  $('modal').inert = auth;
}
new MutationObserver(syncInert).observe($('modal'), { attributes: true, attributeFilter: ['hidden'] });
new MutationObserver(syncInert).observe($('auth-screen'), { attributes: true, attributeFilter: ['hidden'] });
let modalOpener = null;
const canFocus = (b) => b && b.isConnected && !b.disabled && !b.hidden && !b.closest('[inert]') && b.getClientRects().length > 0;

/** The window shown while the server writes something down. The answer is true once the person has closed it or gone on:
    then nothing may open by itself, and no money may be taken (F199). */
function waitWindow(text = 'Valmistan arvet…') {
  const box = stateBox('busy', text);
  openModal((c) => c.replaceChildren(box));
  return () => $('modal').hidden || !box.isConnected;
}
/** The counter's hidden bill is written for one window at a time. A window closed early leaves its writing behind:
    the next press waits for it and is not lost (F214). True when the bill is free and the person still wants it. */
async function counterFree() {
  if (!S.orderBusy) return true;
  const left = waitWindow(), asked = saleSig();
  for (let i = 0; i < 200 && S.orderBusy && !left(); i++) await new Promise((r) => setTimeout(r, 50));
  if (left()) return false;
  if (S.orderBusy) openModal((c) => c.replaceChildren(stateBox('error', 'Server ei ole veel vastanud. Sulge aken ja proovi uuesti.')));
  else if (saleSig() !== asked || !S.quote) { closeModal(); announce('Summa muutus – vaata see üle ja vajuta uuesti.'); }
  else return true;
  return false;
}
function openModal(build) {
  const overlay = $('modal');
  if (overlay.hidden) { const a = document.activeElement; modalOpener = a && a !== document.body && !overlay.contains(a) ? a : null; }
  overlay.hidden = false; syncInert();
  const content = $('modal-content'); content.replaceChildren();
  build(content);
  const focusable = content.querySelector('input[data-first]') || content.querySelector('input, button.primary-btn, button');
  if (focusable) focusable.focus();
}
// The second press of a double one belongs to the dialog that the first press closed, not to the product that was under it.
let modalGone = -Infinity;
document.addEventListener('click', (ev) => {
  if (ev.detail > 1 && performance.now() - modalGone < 500 && !ev.target.closest?.('#modal')) { ev.stopPropagation(); ev.preventDefault(); }
}, true);
function closeModal() {
  if (S.discounting?.state === 'sending') return;
  if (S.payment?.state === 'sending' || S.refund?.state === 'sending' || S.bill?.state === 'sending' || S.cashMove?.state === 'sending') return; // never abandon an in-flight request
  if (S.cashMove && (S.cashMove.state === 'sending' || S.cashMove.state === 'unconfirmed')) return;
  if (S.cashMove && S.cashMove.state !== 'done') S.cashMove = null;
  const b = S.bill, unpaid = b && ['input', 'error'].includes(b.state) && b.data?.status === 'open' && !b.data.in_flight_cents;
  if (S.bill && S.bill.state !== 'unconfirmed') S.bill = null;
  if (unpaid && S.part && !S.orderBusy) joinBasket();
  if (S.recovery) return; // recovery screen is blocking until resolved
  if (S.moving?.state === 'sending') return;
  S.moving = null;
  $('modal').hidden = true; syncInert(); modalGone = performance.now();
  renderBasket();
  // Focus goes back where the cashier was; if that button is gone (e.g. "Ava kassa" became the drawer
  // menu), to the payment button, else the first product - never lost on <body>, never an input (a
  // focused input pops the tablet keyboard up).
  let opener = modalOpener; modalOpener = null;
  if (opener?.id && !opener.isConnected) opener = $(opener.id);     // the same button, drawn anew behind the dialog
  const next = [opener, $('pay-button'), document.querySelector('#product-grid .product:not([disabled])')].find(canFocus);
  if (next) next.focus();
}
const dishes = createDishView({ api: (...a) => api(...a), el, openModal: (...a) => openModal(...a), stateBox: (...a) => stateBox(...a) });
const stateBox = (cls, text) => { const d = el('div', `pay-state ${cls}`, text); d.setAttribute('role', cls === 'error' || cls === 'unconfirmed' ? 'alert' : 'status'); return d; };

// --------------------------------------------------------------------- drawer

function openDrawerDialog() {
  openModal((c) => {
    c.append(el('h2', null, 'Ava kassavahetus')); c.firstChild.id = 'dialog-title';
    const row = el('div', 'form-row');
    const label = el('label', 'section-label', 'Vahetusraha kassas (€)'); label.htmlFor = 'float-input';
    const input = el('input'); input.id = 'float-input'; input.inputMode = 'decimal'; input.value = '50,00'; typeOver(input);
    row.append(label, input);
    const msg = el('div', 'dialog-error'); msg.setAttribute('role', 'alert');
    const ok = el('button', 'primary-btn', 'Ava kassavahetus'); ok.type = 'button'; ok.id = 'confirm-open-drawer';
    ok.addEventListener('click', async () => {
      const cents = parseEuroInput(input.value);
      if (cents === null) { msg.textContent = 'Sisesta summa, nt 50,00'; return; }
      ok.disabled = true;
      try {
        await api('/api/v1/drawer/open', { method: 'POST', body: { register_id: S.registerId, opening_float_cents: cents } });
        await refreshDrawer();
        closeModal();
        announce('Kassavahetus avatud');
      } catch (e) {
        msg.textContent = e instanceof ApiError && e.code === 'day_closed'
          ? 'Selle koha tänane päev on juba suletud (Z). Uut vahetust täna avada ei saa.' : OFFLINE_MSG[e.code] || e.message;
        ok.disabled = false;
        if (e instanceof ApiError && e.code === 'drawer_already_open') { await refreshDrawer(); closeModal(); }
      }
    });
    c.append(row, msg, ok);
  });
}

async function closeDrawerDialog() {
  await refreshDrawer();
  if (!S.drawer) return;
  const d = S.drawer;
  openModal((c) => {
    const title = el('h2', null, 'Sulge kassavahetus'); title.id = 'dialog-title';
    const row = el('div', 'form-row');
    const label = el('label', 'section-label', 'Loetud sularaha (€)'); label.htmlFor = 'counted-input';
    const input = el('input'); input.id = 'counted-input'; input.inputMode = 'decimal';
    row.append(label, input);
    const info = el('p', 'muted', `Kassas peaks olema ${formatEuro(d.expected_cents)} (vahetusraha ${formatEuro(d.opening_float_cents)} + müük ${formatEuro(d.cash_sales_cents)} − tagastused ${formatEuro(d.cash_refunds_cents)}${d.cash_in_cents ? ` + sissemaksed ${formatEuro(d.cash_in_cents)}` : ''}${d.cash_out_cents ? ` − väljamaksed ${formatEuro(d.cash_out_cents)}` : ''}).`);
    const waiting = parkedHere().length;
    if (waiting) info.append(` Ootel on veel ${waiting} ${waiting === 1 ? 'maksmata tellimus' : 'maksmata tellimust'}.`);
    const msg = el('div', 'dialog-error'); msg.setAttribute('role', 'alert');
    const next = el('button', 'primary-btn', 'Edasi'); next.type = 'button'; next.id = 'close-next';
    next.addEventListener('click', () => {
      const counted = parseEuroInput(input.value);
      if (counted === null) { msg.textContent = 'Sisesta loetud summa, nt 57,95'; return; }
      const preview = counted - d.expected_cents;
      // Second explicit step prevents an accidental close.
      c.replaceChildren(title, el('p', null, `Loetud ${formatEuro(counted)} · oodatud ${formatEuro(d.expected_cents)} · vahe ${formatEuro(preview)}`));
      const confirm = el('button', 'primary-btn', 'Kinnita sulgemine'); confirm.type = 'button'; confirm.id = 'confirm-close';
      const err = el('div', 'dialog-error'); err.setAttribute('role', 'alert');
      // Known up front (same rule as the server): a cashier closing with a variance needs a manager's PIN.
      // Ask for it now instead of after a refused attempt; the server still decides.
      const isManager = AUTH.mode === 'demo' || (AUTH.me?.roles || []).some((r) => r === 'manager' || r === 'owner');
      const ap = { needed: preview !== 0 && !isManager, approverId: '', approverPin: '', approvalId: null };
      confirm.addEventListener('click', async () => {
        confirm.disabled = true;
        try {
          const headers = {};
          if (ap.needed) {
            if (!ap.approvalId) {
              const { data: a } = await api('/api/v1/auth/approvals', { method: 'POST', body: {
                action: 'drawer_close', ...approverBody(ap),
                request: { drawer_id: d.id, counted_cents: counted } } });
              ap.approvalId = a.approval_id; ap.approverPin = '';
            }
            headers['X-Approval-Id'] = ap.approvalId;
          }
          const { data } = await api(`/api/v1/drawer/${d.id}/close`, { method: 'POST', body: { counted_cents: counted }, headers });
          await refreshDrawer();
          c.replaceChildren(title, stateBox(data.variance_cents === 0 ? 'ok' : 'unconfirmed',
            `Kassa suletud. Oodatud ${formatEuro(data.expected_cents)}, loetud ${formatEuro(data.counted_cents)}, vahe ${formatEuro(data.variance_cents)}.`));
          const done = el('button', 'primary-btn', 'Valmis'); done.type = 'button'; done.addEventListener('click', closeModal);
          c.append(done);
          if (S.mode === 'manager') renderManager();
        } catch (e) {
          if (e instanceof ApiError && e.code === 'approval_required' && !ap.needed) {
            // Counted cash differs: a manager approves exactly this count (step-up).
            ap.needed = true;
            c.insertBefore(approvalFields(ap, () => {}), err);
            err.textContent = 'Kassas on vahe – sulgemise peab kinnitama juhataja oma PIN-iga.';
          } else {
            if (e instanceof ApiError && e.code === 'approval_invalid') ap.approvalId = null;
            err.textContent = e.message;
          }
          confirm.disabled = false;
        }
      });
      if (ap.needed) {
        c.append(approvalFields(ap, () => {}));
        err.textContent = 'Kassas on vahe – sulgemise kinnitab juhataja oma PIN-iga.';
      }
      c.append(err, confirm);
    });
    c.append(title, info, row, msg, next);
  });
}

async function refreshDrawer() {
  if (!S.registerId || !can('sales.read')) { S.drawer = null; return; }      // the kitchen is not told what is in the drawer
  try {
    const { data } = await api(`/api/v1/registers/${S.registerId}/drawer`);
    S.drawer = data.drawer;
  } catch (e) {
    // Offline: keep the last known drawer state instead of claiming "closed".
    if (!(e instanceof NetworkError)) S.drawer = null;
    announce(e.message);
  }
  whenReleased(renderDrawerStatus); renderTotals();
}


function openCashMovementDialog(direction) {
  if (!S.drawer || !can('drawer')) return;
  S.cashMove = { drawerId: S.drawer.id, direction, amount: '',
    reasonCode: direction === 'out' ? 'SAFE_DROP' : 'FLOAT_TOPUP',
    reason: '', approverId: '', approverPin: '', approvalId: null,
    key: null, bodySig: null, state: 'input', error: '' };
  openModal(renderCashMovement);
}

function renderCashMovement(c) {
  const m = S.cashMove; if (!m) return;
  c.replaceChildren();
  const title = el('h2', null, m.direction === 'in' ? 'Sularaha sissemakse' : 'Sularaha väljamakse');
  title.id = 'dialog-title';
  c.append(title, el('p', 'muted', 'See ei ole müük. Iga üleandmine lisatakse eraldi kassapäevikusse.'));
  const locked = m.state === 'sending' || m.state === 'unconfirmed';
  const row = el('div', 'form-row');
  const amountLabel = el('label', 'section-label', 'Summa eurodes'); amountLabel.htmlFor = 'cash-move-amount';
  const input = el('input'); input.id = 'cash-move-amount'; input.inputMode = 'decimal'; input.value = m.amount;
  input.disabled = locked;
  input.addEventListener('input', () => { m.amount = input.value; ok.disabled = !valid(); });
  row.append(amountLabel, input); c.append(row);
  const code = el('select'); code.id = 'cash-move-code'; code.disabled = locked;
  for (const [value, label] of [['SAFE_DROP','Seifi üleandmine'], ['FLOAT_TOPUP','Vahetusraha täiendamine'],
                                 ['BANK_DEPOSIT','Panka üleandmine'], ['CASH_CORRECTION','Kassa korrigeerimine'], ['OTHER','Muu']]) {
    const opt = el('option', null, label); opt.value = value; code.append(opt);
  }
  code.value = m.reasonCode;
  code.addEventListener('change', () => { m.reasonCode = code.value; m.approvalId = null; ok.disabled = !valid(); });
  const cl = el('label', 'section-label', 'Põhjus'); cl.htmlFor = 'cash-move-code'; c.append(cl, code);
  const rr = el('div', 'form-row');
  const rl = el('label', 'section-label', 'Kirjeldus (vähemalt 5 märki)'); rl.htmlFor = 'cash-move-reason';
  const reason = el('input'); reason.id = 'cash-move-reason'; reason.maxLength = 300; reason.disabled = locked;
  reason.value = m.reason;
  reason.addEventListener('input', () => { m.reason = reason.value; m.approvalId = null; ok.disabled = !valid(); });
  rr.append(rl, reason); c.append(rr);
  const needsApproval = m.direction === 'out' && AUTH.mode === 'server'
    && !(AUTH.me?.roles || []).some((r) => r === 'manager' || r === 'owner');
  if (needsApproval && !locked) c.append(approvalFields(m, () => { ok.disabled = !valid(); }));
  if (m.state === 'sending') c.append(stateBox('busy', 'Salvestan kassaliikumist…'));
  if (m.state === 'unconfirmed') c.append(stateBox('unconfirmed',
    'Serveri tulemus pole teada. Ära anna raha uuesti välja. Korda sama kirjega.'));
  if (m.state === 'error') c.append(stateBox('error', m.error));
  const ok = el('button', 'primary-btn', m.state === 'unconfirmed' ? 'Kontrolli sama tehingut' : 'Kinnita kassaliikumine');
  ok.type = 'button'; ok.id = 'confirm-cash-movement';
  const valid = () => m.state === 'unconfirmed' || (
    parseEuroInput(m.amount) > 0 && m.reason.trim().length >= 5 &&
    (!needsApproval || Boolean(m.approvalId) || approverReady(m)));
  ok.disabled = m.state === 'sending' || !valid();
  ok.addEventListener('click', submitCashMovement);
  c.append(ok);
}

async function submitCashMovement() {
  const m = S.cashMove; if (!m || m.state === 'sending') return;
  if (!S.online && m.state !== 'unconfirmed') {
    m.state = 'error'; m.error = 'Puudub kinnitatud serveriühendus. Ära liiguta sularaha offline-režiimis.';
    renderCashMovement($('modal-content')); return;
  }
  const amount = parseEuroInput(m.amount);
  if (!(amount > 0) || m.reason.trim().length < 5) return;
  const body = {direction: m.direction, amount_cents: amount,
                reason_code: m.reasonCode, reason_text: m.reason.trim()};
  const bodySig = JSON.stringify(body);
  if (m.state === 'unconfirmed' && bodySig !== m.bodySig) {
    m.error = 'Tundmatu tulemusega tehingut ei tohi muuta'; renderCashMovement($('modal-content')); return;
  }
  if (!m.key || m.bodySig !== bodySig) {
    m.key = newKey(); m.bodySig = bodySig; m.approvalId = null;
  }
  const retry = m.state === 'unconfirmed';
  const needsApproval = m.direction === 'out' && AUTH.mode === 'server'
    && !(AUTH.me?.roles || []).some((r) => r === 'manager' || r === 'owner');
  let headers = {};
  if (needsApproval && !m.approvalId) {
    try {
      const { data } = await api('/api/v1/auth/approvals', {method:'POST', body: {
        action:'drawer_cash_out', ...approverBody(m),
        request:{drawer_id:m.drawerId, ...body}}});
      m.approvalId = data.approval_id;
    } catch (e) { m.error = 'Juhataja kinnitust ei saanud: ' + e.message; m.state = retry ? 'unconfirmed' : 'error';
      renderCashMovement($('modal-content')); return; }
    finally { m.approverPin = ''; }
  }
  if (m.approvalId) headers['X-Approval-Id'] = m.approvalId;
  m.state = 'sending'; renderCashMovement($('modal-content'));
  const rec = {op:'cashmove', key:m.key, path:'/api/v1/drawer/' + m.drawerId + '/movements',
    body, headers, registerId:S.registerId, createdAt:new Date().toISOString()};
  const out = await runMoneyOperation(rec, null);
  if (out.blocked) { m.state='error'; m.error=out.blocked; }
  else if (out.data) { m.state='done'; await showCashMovementResult(out.data); return; }
  else if (isUncertain(out.err)) { m.state='unconfirmed'; m.error=out.err.message; }
  else { m.state='error'; m.error=out.err.message; m.key=null; m.bodySig=null; m.approvalId=null; }
  renderCashMovement($('modal-content'));
}

async function showCashMovementResult(data) {
  const c = $('modal-content'); c.replaceChildren();
  const h = el('h2', null, 'Kassaliikumine kinnitatud'); h.id='dialog-title';
  const msg = el('p', null, (data.direction === 'in' ? 'Sisse ' : 'Välja ') + formatEuro(data.amount_cents) +
                ' · ' + data.reason_text);
  const done = el('button', 'primary-btn', 'Valmis'); done.type='button';
  done.addEventListener('click', () => { S.cashMove=null; closeModal(); });
  c.append(h,msg,el('p','muted','Tehingu ID: ' + data.id),done);
  await refreshDrawer();
  done.focus();
}

// -------------------------------------------------------------------- payment

function openPayment() {
  const lines = cartLines();
  if (!lines.length) return;
  const sig = cartSig(lines);
  if (!(S.payment && S.payment.sig === sig && S.payment.state === 'unconfirmed')) {
    if (!S.quote || S.quoteSig !== sig) return;
    const order = S.mode === 'tables' ? S.order : null;
    if (S.mode === 'tables' && (!order || S.orderBusy)) return;
    S.payment = { sig, cartKey: cartKey(), lines: requestLines(lines), away: !order && S.away, orderId: order?.id || null, version: order?.version || null,
      due: S.quote.cash_due_cents, total: S.quote.total_cents, key: null, bodySig: null, tendered: S.quote.cash_due_cents, state: 'input', error: '', sale: null };
  }
  openModal(renderPayment);
}

function renderPayment(c) {
  const p = S.payment;
  c.replaceChildren();
  const title = el('h2', null, 'Sularahamakse'); title.id = 'dialog-title';
  // The two numbers a cashier works with, side by side: what to take and what to give back.
  const hero = el('div', 'cash-hero');
  const due = el('strong', null, formatEuro(p.due)); due.id = 'payment-due';
  const changeValue = el('strong'); changeValue.id = 'change-preview';
  for (const [name, value] of [['Tasuda', due], ['Tagasi', changeValue]]) { const half = el('div'); half.append(el('small', null, name), value); hero.append(half); }
  c.append(title, el('p', 'muted', 'DEMO: päris raha ei liigu.'), hero);
  const locked = p.state === 'sending' || p.state === 'unconfirmed';
  const row = el('div', 'form-row');
  const label = el('label', 'section-label', 'Kliendilt saadud (€)'); label.htmlFor = 'tender-input';
  const input = el('input', 'tender-input'); input.id = 'tender-input'; input.inputMode = 'decimal'; input.value = centsToInput(p.tendered); input.disabled = locked;
  row.append(label, input);
  // Same suggestions as the bill dialog: never an amount below the total.
  const quick = el('div', 'quick-amounts'); quick.id = 'payment-quick';
  cashSuggestions(p.due).forEach((cents, i) => {
    const b = el('button', null, i === 0 ? `Täpne ${formatEuro(cents)}` : formatEuro(cents));
    b.type = 'button'; b.disabled = locked; b.dataset.cents = String(cents); asNote(b, cents, i);
    b.addEventListener('click', () => { input.value = centsToInput(cents); update(); });
    quick.append(b);
  });
  const msg = el('div', 'dialog-error'); msg.id = 'payment-error'; msg.setAttribute('role', 'alert');
  const confirm = el('button', 'primary-btn'); confirm.type = 'button'; confirm.id = 'confirm-payment';
  c.append(row, quick, msg);

  if (p.state === 'sending') c.append(stateBox('busy', 'Salvestan makset…'));
  if (p.state === 'unconfirmed') {
    c.append(stateBox('unconfirmed', `Makse olek on teadmata (${p.error}). Server võis makse juba salvestada. Ära võta raha uuesti vastu ega alusta uut müüki – vajuta „Proovi uuesti“. Sama makset ei registreerita kaks korda.`));
  }
  if (p.state === 'error') c.append(stateBox('error', `Makset ei salvestatud: ${p.error}`));
  confirm.textContent = p.state === 'unconfirmed' ? 'Proovi uuesti (sama makse)' : p.state === 'sending' ? 'Saadan…' : 'Kinnita makse';
  confirm.disabled = p.state === 'sending';
  c.append(confirm);
  const rest = restButton(confirm, (cents) => payPartCash(p, cents));

  function update() {
    rest.offer(0);
    if (locked) { changeValue.textContent = formatEuro(p.tendered - p.due); return; }
    const cents = parseEuroInput(input.value);
    if (cents === null) { changeValue.textContent = '—'; msg.textContent = 'Sisesta korrektne summa, nt 10,00'; confirm.disabled = true; return; }
    p.tendered = cents;
    if (cents < p.due) { changeValue.textContent = '—'; msg.textContent = cents < p.total ? 'Sularahast ei piisa.' : `Sularahas ümardatakse 5 sendini: vaja ${formatEuro(p.due)}.`; confirm.disabled = true; rest.offer(cents, p.total); return; }
    changeValue.textContent = formatEuro(cents - p.due); msg.textContent = ''; confirm.disabled = false;
  }
  input.addEventListener('input', update); typeOver(input);
  confirm.addEventListener('click', submitPayment);
  update();
}

/** A suggested sum that is one banknote has the colour of that note: the hand knows it before the eye has read it. */
function asNote(b, cents, i) { if (i > 0 && [500, 1000, 2000, 5000, 10000, 20000].includes(cents)) b.dataset.note = String(cents / 100); }

/** The suggested sum gives way to what is typed: nobody has to erase it first. A second touch sets the cursor as usual. */
function typeOver(input) {
  let fresh = false;
  input.addEventListener('focus', () => { fresh = true; input.select(); });
  input.addEventListener('click', () => { if (fresh) input.select(); fresh = false; });
  input.addEventListener('blur', () => { fresh = false; });
}

/** The client has less cash than the bill (owner 30.12): in place of a dead "Kinnita makse" one press takes this cash and
 * the terminal is asked for the rest. Any amount, to the cent. */
function restButton(confirm, take) {
  const b = el('button', 'primary-btn rest-by-card'); b.type = 'button'; b.id = 'cash-then-card';
  let cash = 0;
  b.addEventListener('click', () => { b.disabled = true; take(cash); });
  return { offer(cents, total) {
    cash = cents > 0 && cents < total ? cents : 0;
    if (cash) { b.disabled = false; b.replaceChildren(el('span', null, `Võta ${formatEuro(cash)} sularahas`), el('small', null, `ülejäänud ${formatEuro(total - cash)} kaardiga`)); }
    const now = cash ? b : confirm, was = cash ? confirm : b;
    if (was.isConnected) was.replaceWith(now);
  } };
}

/** The cash the client has goes on the bill as a part; its dialog goes on with the rest by card. */
async function payPartCash(p, cents) {
  if (S.orderBusy || S.payment !== p || p.state !== 'input') return;
  S.orderBusy = true;
  const left = waitWindow();
  let ready = false;
  try {
    const id = p.orderId || (await writeCounterOrder()).id;
    if (left()) return;
    S.payment = null;
    S.bill = newBill(id, p.orderId ? p.cartKey : `order:${id}`, 'cash', true, 'loading');
    const b = S.bill;
    openModal(renderBill);
    await loadBill();
    // Somebody paid or changed it meanwhile: the bill is shown and the person decides.
    ready = S.bill === b && !$('modal').hidden && b.state === 'input' && !b.data.payments.length && b.data.total_cents === p.total && b.data.remaining_cents === p.total;
    if (ready) { b.amount = cents; b.tendered = cents; }
  } catch (e) {
    if (!left()) openModal((c) => c.replaceChildren(stateBox('error', `Arvet ei saanud luua: ${e.message}`)));
  } finally { S.orderBusy = false; if (left()) drawBasket(); }
  if (ready) await submitBillPayment();
}

async function submitPayment() {
  const p = S.payment;
  if (!p || p.state === 'sending' || p.state === 'done') return; // double-tap guard
  // A table bill is paid by order id + the version the cashier saw: the server
  // takes the lines from the order and closes it in the same transaction.
  const body = p.orderId
    ? { version: p.version, register_id: S.registerId, tendered_cents: p.tendered }
    : { register_id: S.registerId, lines: p.lines, tendered_cents: p.tendered, expected_total_cents: p.total, ...(p.away ? { away: true } : {}) };
  const path = p.orderId ? `/api/v1/orders/${p.orderId}/pay-cash` : '/api/v1/sales/cash';
  const bodySig = JSON.stringify([path, body]);
  if (p.state === 'unconfirmed') {
    // Retry: must be byte-for-byte the same request with the same key.
    if (bodySig !== p.bodySig) { p.error = 'muutunud makset ei saa korrata'; renderPayment($('modal-content')); return; }
  } else if (!p.key || p.bodySig !== bodySig) {
    p.key = newKey(); p.bodySig = bodySig;
  }
  const retry = p.state === 'unconfirmed';
  p.state = 'sending'; p.error = ''; // set before awaiting the lock: double-tap guard
  renderPayment($('modal-content'));
  const rec = { op: 'sale', key: p.key, path, body, headers: {}, cartKey: p.cartKey, createdAt: new Date().toISOString() };
  const counter = !p.orderId || p.orderId === S.expressOrderId;
  const out = await runMoneyOperation(rec, () => clearPaidCart(p.cartKey));
  if (out.blocked) {
    p.error = out.blocked;
    if (retry) p.state = 'unconfirmed'; else { p.state = 'error'; p.key = null; p.bodySig = null; }
  } else if (out.data) {
    p.state = 'done'; p.sale = out.data;
    await showReceipt(out.data, out.cleaned ? '' : CLEANUP_WARNING, { kitchen: counter });
    refreshDrawer();
    return;
  } else if (isUncertain(out.err)) {
    p.state = 'unconfirmed'; p.error = out.err.message; // journal stays
  } else if (out.err.code === 'price_changed') {
    await priceMoved(p.total, p.orderId ? openDiscountedCash : openPayment);
    return;
  } else {
    p.state = 'error'; p.error = out.err.message; p.key = null; p.bodySig = null;
    if (out.err.code === 'no_open_drawer') refreshDrawer();
    if (out.err.code === 'sold_out') { p.error = 'mõni toode on vahepeal otsas märgitud – eemalda see ostukorvist'; refreshSoldOut(); }
    if (out.err.code === 'order_changed') {
      p.error = 'arvet muudeti teises seadmes või see on juba tasutud – kontrolli arvet ja alusta maksmist uuesti';
      reloadOrder().then(refreshTableView);
    }
  }
  if (!$('modal').hidden) renderPayment($('modal-content'));
  renderTotals();
}


// --------------------------------------------------- table bill payments (C3)
// One bill, many tenders: cash, card (SIMULATED terminal) and bank transfer
// (a receivable until the bank statement matches it). The server owns every
// amount; the device sends the total it showed and the server refuses a bill
// that changed meanwhile. Each tender goes through the same crash-safe
// journal + Idempotency-Key as a sale.

const METHOD_ET = { cash: 'Sularaha', card: 'Kaart', transfer: 'Ülekanne', mixed: 'Segamakse' };
const PAY_STATUS_ET = { captured: 'laekunud', pending: 'ootab panka', unknown: 'teadmata', sending: 'terminalis', declined: 'keeldutud' };
const roundCash5 = (c) => Math.floor((2 * c + 5) / 10) * 5; // == server round_cash(c, 5), c >= 0

/**
 * Table service: what is still waiting for the kitchen / bar goes out before the
 * bill is paid (a paid order can no longer be sent). If the send fails the
 * payment does not open – the cashier sees why and retries.
 */
/** Resolves true once no bill refresh is running and the quote matches the cart (max ~6 s). */
async function settled() {
  for (let i = 0; i < 60 && S.mode === 'tables' && S.orderBusy; i++) await new Promise((r) => setTimeout(r, 100));
  if (S.mode === 'tables' && S.orderBusy) return false;
  return freshQuote();
}

async function withKitchenFirst(open) {
  if (S.payOpening) return;                    // a second tap while the first one waits
  S.payOpening = true;
  try {
    const resuming = S.payment?.state === 'unconfirmed' || S.bill?.state === 'unconfirmed';
    if (!resuming && $('pay-button').getAttribute('aria-busy') === 'true') {
      announce('Arvutan serveris – makse avaneb kohe.');
      if (!(await settled())) { renderTotals(); announce('Summasid ei saanud serverist – proovi uuesti.'); return; }
      renderTotals();
      if ($('pay-button').disabled) return;    // the refresh showed a real block (drawer, error…)
    }
    return await kitchenThenOpen(open);
  } finally { S.payOpening = false; }
}

async function kitchenThenOpen(open) {
  const waiting = () => unsentStationLines(cartLines()).length || nextHeldCourse(cartLines());
  if (S.mode === 'tables' && S.order?.status === 'open' && waiting()) {
    const held = nextHeldCourse(cartLines());
    sendToKitchen(held ? held.last : null);   // calling the last course sends every earlier one with it
    await S.orderQueue;
    if (waiting()) return;
  }
  // A kitchen send (here or from another device, seen via the live stream) bumps
  // the order version, so the quote must match it before payment opens.
  if (S.mode === 'tables' && S.order?.status === 'open' && !(await freshQuote())) return;
  open();   // not awaited: a dialog stays open for as long as the cashier needs it
}

/** Resolves true once the server quote matches the current cart (max ~5 s). */
async function freshQuote() {
  scheduleQuote();
  for (let i = 0; i < 50; i++) {
    if (S.quote && S.quoteSig === cartSig(cartLines())) return true;
    if (S.quoteError) return false;
    await new Promise((r) => setTimeout(r, 100));
  }
  return false;
}

function newBill(orderId, cartKeyValue, method, split, state) {
  return { orderId, cartKey: cartKeyValue, data: null, method, split: Boolean(split), amount: null, tendered: null,
    simulate: 'approved', customer: '', key: null, bodySig: null, body: null, state, error: '', note: '', loadSeq: 0,
    how: 'sum', people: 2, done: 0, pick: {}, pickSeq: 0, owes: null, pickError: '', whole: false, after: '' };
}

/** One guest's share when the rest is shared evenly: whole cents, cash in 5 cents, the last one pays what is left. */
function evenShare(b) {
  const left = b.people - b.done, rest = b.data.remaining_cents;
  if (left <= 1) return rest;
  const share = Math.ceil(rest / left);
  return Math.min(rest, b.method === 'cash' ? Math.ceil(share / 5) * 5 : share);
}

/** The lines of the bill in the payment dialog, when a guest's items can be put on a bill of their own. */
const atCounter = (b) => S.mode === 'express' && b.orderId === S.expressOrderId;
const pickLines = (b) => {
  if (b.data?.status !== 'open' || b.data.in_flight_cents) return [];
  const all = atCounter(b) ? S.walkin[S.registerId] || [] : S.mode === 'tables' && S.order?.id === b.orderId ? S.order.lines : [];
  return unitsOf(all) > 1 ? all : [];
};

// Item by item at the counter (owner 30.12). Nothing is on the server before it is paid, so the basket itself is cut: what
// this client pays stays on the screen, the rest waits under „Ootel“ – kept there through a reload – and comes back by itself.
const cutBasket = (b) => pickLines(b).reduce(([mine, rest], ln) => {
  const n = b.pick[ln.line_id] || 0;
  if (n) mine.push({ ...ln, quantity: n });
  if (n < ln.quantity) rest.push({ ...ln, quantity: ln.quantity - n });
  return [mine, rest];
}, [[], []]);

async function previewCut(b) {
  if (S.off?.approved || ownOffs().some((ln) => ln.off.approved)) throw new Error('juhataja kinnitas soodustuse tervele arvele – jaga summa järgi');
  const [part, left] = await Promise.all(cutBasket(b).map((lines) => askQuote(lines.map((line) => ({ line })))));
  if (part.data.total_cents + left.data.total_cents !== b.data.total_cents) throw new Error(ROUNDING);
  return { part_cents: part.data.total_cents, left_cents: left.data.total_cents };
}

/** The whole basket is back on the screen when its part was not paid after all. */
function joinBasket() {
  const p = S.part; S.part = null;
  // Not under „Ootel“ any more (taken in another window): what is on the screen stays, nothing is sold twice.
  if (!p || p.registerId !== S.registerId || !take(localStorage, p.registerId, p.id, Date.now(), BASKET_MAX_AGE_MS)) return;
  putInBasket(p.whole); cartChanged();
}

/** This client's part is paid: what is left of the basket comes back for the next one. */
function restOfBasket() {
  const p = S.part; S.part = null;
  const back = p?.registerId === S.registerId ? take(localStorage, p.registerId, p.id, Date.now(), BASKET_MAX_AGE_MS) : null;
  if (!back || !putInBasket(back.basket)) return;
  S.paidAt = { counter: true, items: true };
}

async function takeCut(b) {
  const owed = b.owes.part_cents, [mine, rest] = cutBasket(b), whole = basketRecord(S.walkin[S.registerId]);
  S.written = null;
  const id = newKey();
  if (!park(localStorage, S.registerId, { id, at: Date.now(), basket: basketRecord(rest) }, BASKET_MAX_AGE_MS)) {
    b.pickError = parkedHere().length >= MOST_PARKED ? `ootel on juba ${MOST_PARKED} tellimust – lõpeta või kustuta mõni` : 'ülejäänud tooteid ei saanud ootele panna';
    renderBill($('modal-content')); return;
  }
  S.part = { id, registerId: S.registerId, whole };
  S.walkin[S.registerId] = mine;
  b.state = 'splitting'; S.orderBusy = true; cartChanged(); renderBill($('modal-content'));
  let why = '';
  try {
    const order = await writeCounterOrder();
    if (S.bill === b) {
      const next = S.bill = newBill(order.id, `order:${order.id}`, b.method, false, 'loading');
      next.after = 'items';
      await loadBill();
      if (S.bill === next && next.data && next.data.total_cents !== owed) why = 'summa muutus – vaata valik üle';
      else if (S.bill === next) return;
    }
  } catch (e) { why = e.message; } finally { S.orderBusy = false; }
  joinBasket();                                              // closed or refused before anything was paid
  if (!why || $('modal').hidden) return;
  S.bill = null;
  openModal((c) => c.replaceChildren(stateBox('error', `Eraldi arvet ei saanud teha: ${why}. Kõik tooted on ostukorvis tagasi.`)));
}

const pickedBody = (b) => ({ version: S.order.version, lines: S.order.lines.filter((ln) => b.pick[ln.line_id] > 0)
  .map((ln) => ({ product_id: ln.product_id, line_id: ln.line_id, quantity: b.pick[ln.line_id] })) });

const ROUNDING = 'jagamine muudaks makstavat summat (soodustuse ümardus) – vali kogu rida või makske koos';
const splitError = (e) => (e instanceof ApiError && e.code === 'order_changed' ? 'arvet muudeti teises seadmes – vaata valik üle'
  : e instanceof ApiError && /amount owed/.test(e.message) ? ROUNDING : e.message);

/** What the chosen items and the rest would owe: the server counts, a later tap makes an earlier answer void. */
async function previewPick(b) {
  const seq = ++b.pickSeq;
  b.owes = null; b.pickError = '';
  const all = pickLines(b), units = all.reduce((n, ln) => n + (b.pick[ln.line_id] || 0), 0);
  b.whole = units > 0 && units === all.reduce((n, ln) => n + ln.quantity, 0);
  if (units && !b.whole) {
    try {
      const data = atCounter(b) ? await previewCut(b) : (await api(`/api/v1/orders/${b.orderId}/split/preview`, { method: 'POST', body: pickedBody(b) })).data;
      if (S.bill !== b || seq !== b.pickSeq) return;
      b.owes = data;
    } catch (e) {
      if (S.bill !== b || seq !== b.pickSeq) return;
      b.pickError = splitError(e);
      if (e instanceof ApiError && e.code === 'order_changed') { await reloadOrder(); b.pick = {}; }
    }
  }
  if (S.bill === b && seq === b.pickSeq && b.how === 'items' && b.state === 'input') renderBill($('modal-content'));
}

/** Item by item: a tap gives one to the guest who is paying now. */
function renderPick(c, b) {
  const list = el('ul', 'split-pick'); list.id = 'split-pick';
  for (const row of rowsOf(pickLines(b))) {
    const [ln] = row.lines, n = b.pick[ln.line_id] || 0, name = rowName(row);
    const set = (q) => { for (const x of row.lines) b.pick[x.line_id] = q; previewPick(b); renderBill(c); };
    const li = el('li', n ? 'on' : '');
    const add = el('button', 'pick', name); add.type = 'button'; add.dataset.pick = String(ln.line_id);
    add.append(el('small', null, ln.quantity > 1 ? `${ln.quantity} tk arvel` : '1 tk arvel'));
    add.setAttribute('aria-label', `${name}: ${n} / ${ln.quantity}, puuduta, et lisada`);
    add.disabled = b.state !== 'input';
    add.addEventListener('click', () => set(n < ln.quantity ? n + 1 : ln.quantity > 1 ? n : 0));
    const less = el('button', 'less', '−'); less.type = 'button'; less.setAttribute('aria-label', `Vähem: ${name}`); less.dataset.less = String(ln.line_id);
    less.disabled = !n || b.state !== 'input'; less.addEventListener('click', () => set(n - 1));
    li.append(add, el('span', 'n', `${n} / ${ln.quantity}`), less);
    list.append(li);
  }
  const picked = Object.values(b.pick).some((q) => q > 0);
  const sums = el('div', 'bill-sums');
  for (const [id, label, cents] of [['pick-part', 'Tema arve', b.owes?.part_cents], ['pick-left', atCounter(b) ? 'Jääb teistele' : 'Lauale jääb', b.owes?.left_cents]]) {
    const row = el('div', 'summary-line'), v = el('strong', null, cents == null ? '—' : formatEuro(cents)); v.id = id;
    row.append(el('span', null, label), v); sums.append(row);
  }
  c.append(el('p', 'muted', atCounter(b) ? 'Puuduta tooteid, mille see klient tasub.' : 'Puuduta, mida see inimene sõi ja jõi.'), list, sums);
  if (b.whole) c.append(el('p', 'muted', 'Kõik on valitud: võta terve arve tasu vaates „Summa“.'));
  if (b.pickError) c.append(stateBox('error', `Ei õnnestunud: ${b.pickError}`));
  if (b.state === 'splitting') c.append(stateBox('busy', 'Teen eraldi arvet…'));
  const go = el('button', 'primary-btn', b.owes ? `Võta tasu ${formatEuro(b.owes.part_cents)}` : picked && !b.whole && !b.pickError ? 'Arvutan…' : 'Vali tooted');
  go.type = 'button'; go.id = 'split-pay'; go.disabled = !b.owes || b.state !== 'input';
  go.addEventListener('click', () => takePicked(b));
  c.append(go);
}

/** The chosen items become a bill of their own at this table, and its payment opens at once. */
function takePicked(b) {
  if (!b.owes || b.state !== 'input' || S.orderBusy) return;
  if (atCounter(b)) { takeCut(b); return; }
  const body = pickedBody(b);
  b.state = 'splitting'; S.orderBusy = true; renderBill($('modal-content'));
  S.orderQueue = S.orderQueue.then(async () => {
    try {
      const { data } = await api(`/api/v1/orders/${b.orderId}/split`, { method: 'POST', body });
      if (S.order?.id === data.id) S.order = data;           // the chips know the new bill even if the next read fails
      const { data: mine } = await api(`/api/v1/orders/${data.split_to}`);
      S.orderGen++; S.order = mine; S.kitchenPending = null; saveView();
      S.orderBusy = false;
      if (S.bill !== b) return;
      S.bill = newBill(mine.id, `order:${mine.id}`, b.method, false, 'loading');
      S.bill.after = 'items';                                // the next guest is asked the same way
      renderBill($('modal-content'));
      await loadBill();
    } catch (e) {
      S.orderBusy = false;
      b.pick = {}; b.owes = null; b.state = 'input';
      b.pickError = e instanceof NetworkError ? 'vastus jäi saamata – vaata laua arveid, enne kui uuesti jagad' : splitError(e);
      await reloadOrder();
      if (S.bill === b && !$('modal').hidden) renderBill($('modal-content'));
    } finally { S.orderBusy = false; refreshTableView(); }
  }).catch(() => { S.orderBusy = false; });
}

async function openBillPayment(method = 'cash', split = false, how = 'sum') {
  const order = S.order;
  if (S.mode !== 'tables' || !order || S.orderBusy) return;
  if (!(S.bill && S.bill.orderId === order.id && S.bill.state === 'unconfirmed')) {
    S.bill = newBill(order.id, cartKey(), method, split || order.status === 'partially_paid', 'loading');
    S.bill.how = how;
  }
  openModal(renderBill);
  await loadBill();
}

/** The counter's basket on the server's hidden bill, with its discount. A partly paid bill keeps its frozen lines. */
async function writeCounterOrder() {
  const mine = cartLines().map(({ line }) => line), lines = mine.map(lineBody);
  const sig = saleSig();                          // of what is sent: the basket may be changed before the answer comes (F200)
  let { data: order } = await api(`/api/v1/registers/${S.registerId}/express-order`, { method: 'POST' });
  const written = S.written && S.written.sig === sig && S.written.orderId === order.id && S.written.version === order.version;
  if (order.status === 'open' && !written) {
    if (!lines.length) throw new Error('ostukorv on tühi');
    // An earlier try may have left its lines on the hidden bill: each one is used again for a line of the same product.
    const left = [...order.lines];
    const named = lines.map((ln) => {
      const at = left.findIndex((x) => x.product_id === ln.product_id);
      return at < 0 ? ln : { extras: [], ...ln, line_id: left.splice(at, 1)[0].line_id };
    });
    ({ data: order } = await api(`/api/v1/orders/${order.id}/lines`, { method: 'PUT', body: { version: order.version, lines: named, away: S.away } }));
    // Which line of the hidden bill is which of ours: the same goods, note and extras.
    const free = [...order.lines], ids = {};
    const looks = (x) => JSON.stringify([x.product_id, x.quantity, x.unit_price_cents ?? null, x.note || null, extraIds(x), x.combo?.no ?? null]);
    for (const ln of mine) {
      const at = free.findIndex((x) => looks(x) === looks(ln));
      if (at < 0) throw new Error('arve ja ostukorv ei klapi – proovi uuesti');
      ids[ln.line_id] = free.splice(at, 1)[0].line_id;
    }
    if (loseApproved(() => true)) {            // the manager's word was for the bill as it stood
      cartChanged();
      throw new Error('arve muutus – juhataja peab soodustuse uuesti kinnitama');
    }
    const off = S.off;
    if (off) {
      try {
        ({ data: order } = await api(`/api/v1/orders/${order.id}/discount`, { method: 'PUT', body: { version: order.version, ...askBody(off) } }));
      } catch (e) {
        if (!(e instanceof ApiError && e.code === 'discount_refused')) throw e;
        // Nothing in the basket takes it: the sum shown was already without it. Otherwise the person looks at the new sum first.
        if (S.quote?.lines.some((x) => x.discount_cents)) { dropOff(); throw new Error('soodustus enam ei kehti – vaata uus summa üle'); }
      }
    }
    for (const ln of mine) {
      if (!ln.off || (!ln.off.pct && !off)) continue;
      try {
        ({ data: order } = await api(`/api/v1/orders/${order.id}/lines/${ln.product_id}/discount`, { method: 'PUT', body: { version: order.version, line_id: ids[ln.line_id], ...ownBody(ln.off) } }));
      } catch (e) {
        if (!(e instanceof ApiError && e.code === 'discount_refused')) throw e;
        dropOff(); throw new Error('soodustus enam ei kehti – vaata uus summa üle');
      }
    }
    S.written = { sig, orderId: order.id, version: order.version, ids };
  }
  S.expressOrderId = order.id;
  saveBasket();
  return order;
}

/** Cash for a counter sale with a discount: the same dialog as any cash sale, paid from the hidden bill that holds the discount. */
async function openDiscountedCash() {
  const sig = cartSig(cartLines());
  if (S.payment?.sig === sig && S.payment.state === 'unconfirmed') { openModal(renderPayment); return; }
  if (!(await counterFree()) || !S.quote || S.quoteSig !== sig) return;
  const due = S.quote.cash_due_cents, total = S.quote.total_cents;
  S.orderBusy = true;
  const left = waitWindow();
  try {
    const order = await writeCounterOrder();
    if (left()) return;
    if (order.status !== 'open') { S.orderBusy = false; await openExpressBill('cash'); return; }
    S.payment = { sig, cartKey: `order:${order.id}`, lines: [], away: false, orderId: order.id, version: order.version,
      due, total, key: null, bodySig: null, tendered: due, state: 'input', error: '', sale: null };
    openModal(renderPayment);
  } catch (e) {
    if (!left()) openModal((c) => c.replaceChildren(stateBox('error', `Arvet ei saanud luua: ${e.message}`)));
  } finally { S.orderBusy = false; if (left()) drawBasket(); }
}

/**
 * Express card / transfer / split (day simulation S1). The register has one
 * hidden express table on the server; the walk-in basket becomes its order and
 * the SAME bill flow as a table runs: terminal, declines, lost answers and the
 * crash journal are all already proven there. A partly paid express bill keeps
 * its frozen lines and simply continues.
 */
async function openExpressBill(method = 'card', split = false, how = 'sum') {
  if (S.mode !== 'express' || !S.registerId || !(await counterFree())) return;
  if (S.bill?.state === 'unconfirmed' && S.bill.orderId === S.expressOrderId) { openModal(renderBill); await loadBill(); return; }
  S.orderBusy = true;
  const left = waitWindow();
  try {
    const order = await writeCounterOrder();
    if (left()) return;
    S.bill = newBill(order.id, `order:${order.id}`, method, split || order.status === 'partially_paid', 'loading');
    S.bill.how = how;
    openModal(renderBill);
    await loadBill();
  } catch (e) {
    if (!left()) openModal((c) => c.replaceChildren(stateBox('error', `Arvet ei saanud luua: ${e.message}`)));
  } finally { S.orderBusy = false; if ($('modal').hidden) drawBasket(); }
}

async function loadBill({ background = false, refusal = false } = {}) {
  const b = S.bill; if (!b) return false;
  const seq = ++b.loadSeq;
  const current = () => S.bill === b && b.loadSeq === seq;
  const usable = () => current() && (!background || ['input', 'error'].includes(b.state));
  let loaded = false;
  try {
    const { data } = await api(`/api/v1/orders/${b.orderId}/bill`);
    if (!usable()) return false;
    // Live events also arrive for unrelated orders. An unchanged bill must
    // not replace the input under the cashier's cursor or close the keyboard.
    if (background && b.state === 'input' && b.data && JSON.stringify(b.data) === JSON.stringify(data)) return true;
    b.data = data; loaded = true;
    if (b.state === 'loading') b.state = 'input';
    if ((b.state === 'input' || refusal) && (b.amount == null || b.amount > data.remaining_cents)) {
      b.amount = data.remaining_cents; b.tendered = null;
    }
  } catch (e) {
    if (!usable()) return false;
    if (refusal) return false; // do not replace the already-proven payment refusal with a read error
    if (background && b.state === 'error' && b.error) {
      // A later invalidation whose read failed makes even the last refreshed
      // amount stale. Keep the known refusal and offer a read-only retry.
      b.state = 'refresh_error';
    } else if (!['unconfirmed', 'sending'].includes(b.state)) { b.state = 'error'; b.error = e.message; }
  }
  if (!refusal && !$('modal').hidden && current() && b.state !== 'sending') renderBill($('modal-content'));
  return loaded;
}

// A definitive 409 is distinct from an unknown payment result. Show the
// refusal immediately, and do not let an old amount become payable until a
// new authoritative bill was actually read. Retry this READ, never the money.
async function refreshRefusedBill(b) {
  if (S.bill !== b || b.state === 'refreshing') return;
  b.state = 'refreshing'; b.note = '';
  if (!$('modal').hidden) renderBill($('modal-content'));
  const loaded = await loadBill({ refusal: true });
  if (S.bill !== b) return;
  b.state = loaded ? 'error' : 'refresh_error';
  if (!$('modal').hidden) renderBill($('modal-content'));
}

function billDue(b) {
  const d = b.data;
  if (b.method !== 'cash' || !d) return b.amount;
  const final = b.amount === d.remaining_cents && d.in_flight_cents === 0;
  if (!final) return b.amount;
  // == server last_cash: the bill's cash is rounded as a whole, parts were taken to the cent.
  const before = d.payments.reduce((n, p) => n + (p.method === 'cash' && p.status === 'captured' ? p.amount_cents : 0), 0);
  return Math.max(0, roundCash5(before + b.amount) - before);
}

const METHOD_ICON = { cash: '€', card: '▭', transfer: '⇄' };

/** Cash amounts a customer actually hands over for `due`: the exact total, the
 * next rounded 5 € and the next euro notes. Never below the total (a button that
 * can only answer "not enough cash" is a trap) and the next note above the total
 * is always offered, however large the bill. */
function cashSuggestions(due) {
  const out = [due];
  const add = (v) => { if (v > due && !out.includes(v)) out.push(v); };
  add(Math.ceil(due / 500) * 500);                        // rounded cash total
  for (const note of [1000, 2000, 5000, 10000, 20000]) add(note);
  return out.slice(0, 5);
}

function renderBill(c) {
  const b = S.bill;
  c.replaceChildren();
  const d = b.data;
  const partly = d && d.status === 'partially_paid';
  const at = S.mode === 'tables' && S.order?.id === b.orderId ? S.order : null, nr = (at?.bills || []).findIndex((x) => x.id === b.orderId) + 1;
  const heading = (b.split || partly ? (partly ? 'Tasumata jääk' : S.mode === 'tables' ? 'Jaga arve' : 'Osamaksed ja makseviisid') : b.method === 'card' ? 'Kaardimakse' : 'Arve tasumine')
    + (nr ? ` · arve ${nr}` : '');
  const title = el('h2', null, heading); title.id = 'dialog-title';
  c.append(title, el('p', 'muted', 'DEMO: päris raha ei liigu.'));
  if (!d) { c.append(b.state === 'error' ? stateBox('error', `Arvet ei saanud laadida: ${b.error}`) : stateBox('busy', 'Laadin arvet…')); return; }

  // The one number the cashier needs: what is still to pay.
  const hero = el('div', 'pay-hero');
  const left = el('div'); const rem = el('strong', null, formatEuro(d.remaining_cents)); rem.id = 'bill-remaining';
  left.append(el('small', null, 'Jääk tasuda'), rem);
  const side = el('div', 'pay-hero-side');
  const tot = el('strong', null, formatEuro(d.total_cents)); tot.id = 'bill-total';
  const paid = el('strong', null, formatEuro(d.paid_cents)); paid.id = 'bill-paid';
  const l1 = el('div'); l1.append('Arve kokku ', tot);
  const l2 = el('div'); l2.append('Tasutud ', paid);
  side.append(l1, l2); l1.hidden = l2.hidden = d.remaining_cents === d.total_cents;       // nothing paid yet: the same sum twice
  if (d.each_cents) { const l3 = el('div'); const each = el('strong', null, formatEuro(d.each_cents)); each.id = 'bill-each'; l3.append(`${d.guests} külalist, igaüks `, each); side.append(l3); }
  side.hidden = l1.hidden && !d.each_cents;
  hero.append(left, side);
  const sums = el('div', 'bill-sums'); sums.id = 'bill-sums';
  sums.append(hero);
  const sum = (id, label, cents, cls = '') => {
    const row = el('div', `summary-line ${cls}`); const v = el('strong', null, formatEuro(cents)); v.id = id;
    row.append(el('span', null, label), v); sums.append(row);
  };
  if (d.pending_transfer_cents) sum('bill-pending', 'Ülekandega (ootab panka)', d.pending_transfer_cents);
  if (d.in_flight_cents) sum('bill-inflight', 'Kaardimakse olek teadmata', d.in_flight_cents, 'bad');
  c.append(sums);

  const list = el('ul', 'bill-payments'); list.id = 'bill-payments';
  for (const p of d.payments) {
    const li = el('li', `pay-${p.status}`);
    li.append(el('span', null, `${METHOD_ET[p.method]} ${formatEuro(p.amount_cents)}${p.rounding_cents ? ` (ümardus ${formatEuro(p.rounding_cents)})` : ''}`),
      el('span', 'muted', PAY_STATUS_ET[p.status] || p.status));
    if (p.method === 'card' && (p.status === 'unknown' || p.status === 'sending')) {
      const rb = el('button', 'secondary-btn', 'Küsi terminalist'); rb.type = 'button'; rb.dataset.reconcile = p.id;
      rb.addEventListener('click', () => reconcileCard(p.id, rb));
      li.append(rb);
    }
    list.append(li);
  }
  if (d.payments.length) c.append(el('div', 'section-label', 'Juba makstud'), list);

  if (d.status !== 'open' && d.status !== 'partially_paid') {
    c.append(stateBox('ok', d.status === 'invoiced' ? 'Arve on tasutud; ülekande osa ootab panka.' : 'Arve on tasutud.'));
    if (b.error) c.append(stateBox('error', `Makset ei salvestatud: ${b.error}`));
    return;
  }
  if (d.in_flight_cents) c.append(stateBox('unconfirmed', 'Kaardimakse vastus jäi saamata. Ära küsi kliendilt sama summat uuesti – vajuta „Küsi terminalist“.'));
  if (b.note) c.append(stateBox('ok', b.note));
  // Three ways to share (owner 29.12): any sum, evenly, or each what they had.
  const ways = b.split && !b.after ? [['sum', 'Summa'], ['even', 'Võrdselt'], ...(pickLines(b).length ? [['items', 'Toodete kaupa']] : [])] : [];
  if (b.how === 'items' && !pickLines(b).length && b.state !== 'splitting') b.how = 'sum';
  if (ways.length) {
    const tabs = el('div', 'split-how'); tabs.setAttribute('role', 'group'); tabs.setAttribute('aria-label', 'Kuidas jagada');
    tabs.style.gridTemplateColumns = `repeat(${ways.length}, 1fr)`;
    for (const [v, txt] of ways) {
      const t = el('button', null, txt); t.type = 'button'; t.dataset.how = v; t.setAttribute('aria-pressed', String(b.how === v));
      t.disabled = !['input', 'error'].includes(b.state);
      t.addEventListener('click', () => {
        if (b.how === v) return;
        b.how = v; b.done = 0; b.tendered = null; b.state = 'input'; b.error = ''; b.note = '';
        if (v === 'even' && d.guests > 1 && !b.counted) { b.people = d.guests; b.counted = true; }      // counted at the table already
        b.amount = v === 'even' ? evenShare(b) : d.remaining_cents;
        renderBill(c);
      });
      tabs.append(t);
    }
    c.append(tabs);
  }
  if (b.how === 'items') { renderPick(c, b); return; }
  if (partly) c.append(el('p', 'muted', 'Osaliselt tasutud arve ridu enam ei muudeta.'));

  const locked = ['sending', 'unconfirmed', 'refreshing', 'refresh_error'].includes(b.state);
  const methods = el('div', 'method-tabs'); methods.setAttribute('role', 'group'); methods.setAttribute('aria-label', 'Makseviis');
  for (const m of ['cash', 'card', 'transfer']) {
    const mb = el('button', m === b.method ? 'active' : ''); mb.type = 'button'; mb.id = `method-${m}`;
    const ic = el('span', null, METHOD_ICON[m]); ic.setAttribute('aria-hidden', 'true');
    mb.append(ic, METHOD_ET[m]);
    mb.setAttribute('aria-pressed', String(m === b.method)); mb.disabled = locked;
    mb.addEventListener('click', () => { b.method = m; b.tendered = null; if (b.how === 'even') b.amount = evenShare(b); renderBill(c); });
    methods.append(mb);
  }
  c.append(methods);

  if (b.how === 'even') {
    const row = el('div', 'people');
    const set = (n) => { b.people = n; b.amount = evenShare(b); b.tendered = null; renderBill(c); };
    const less = el('button', null, '−'); less.type = 'button'; less.id = 'people-less'; less.setAttribute('aria-label', 'Vähem inimesi');
    const more = el('button', null, '+'); more.type = 'button'; more.id = 'people-more'; more.setAttribute('aria-label', 'Rohkem inimesi');
    less.disabled = locked || b.people <= Math.max(2, b.done + 1); more.disabled = locked || b.people >= Math.max(20, d.guests || 0);
    less.addEventListener('click', () => set(b.people - 1)); more.addEventListener('click', () => set(b.people + 1));
    const who = el('span', 'muted', `${b.done + 1}. maksab`); who.id = 'people-now';
    const many = el('strong', null, `${b.people} inimest`); many.id = 'people';
    row.append(less, many, more, who);
    c.append(row);
  }
  const row = el('div', 'form-row');
  const lab = el('label', 'section-label', `Maksab ${b.method === 'cash' ? 'sularahas' : b.method === 'card' ? 'kaardiga' : 'ülekandega'}`);
  lab.htmlFor = 'bill-amount';
  const amount = el('input', 'tender-input'); amount.id = 'bill-amount'; amount.inputMode = 'decimal';
  amount.value = centsToInput(b.amount ?? d.remaining_cents); amount.disabled = locked;
  row.append(lab, amount);
  const quick = el('div', 'quick-amounts');
  const allBtn = el('button', null, 'Kogu jääk '); allBtn.append(el('span', 'sum', formatEuro(d.remaining_cents))); allBtn.type = 'button'; allBtn.disabled = locked;
  allBtn.addEventListener('click', () => setAmount(d.remaining_cents));
  quick.append(allBtn);
  // Cash asks for two sums: side by side, so that both, the notes and the button are seen at once.
  const fields = el('div', b.method === 'cash' ? 'bill-fields two' : 'bill-fields'), first = el('div');
  first.append(row, ...(b.how === 'even' ? [] : [quick])); fields.append(first); c.append(fields);

  let tender = null, change = null, cust = null, sim = null, cashQuick = null;
  if (b.method === 'cash') {
    const tr = el('div', 'form-row');
    const tl = el('label', 'section-label', 'Kliendilt saadud'); tl.htmlFor = 'bill-tendered';
    tender = el('input', 'tender-input'); tender.id = 'bill-tendered'; tender.inputMode = 'decimal'; tender.disabled = locked;
    if (b.how !== 'sum' || !b.split) tender.dataset.first = '1';           // the share is known: what is typed is the client's money
    tender.value = centsToInput(b.tendered ?? billDue(b));
    tr.append(tl, tender);
    cashQuick = el('div', 'quick-amounts'); cashQuick.id = 'cash-quick';
    const back = el('div', 'pay-hero-back'); change = el('strong'); change.id = 'bill-change';
    back.append(el('small', null, 'Tagasi'), change); left.after(back);
    const second = el('div'); second.append(tr, cashQuick); fields.append(second);
  } else if (b.method === 'card') {
    c.append(el('p', 'muted', 'Klient maksab terminalis kaardi või telefoniga.'));
    const sr = el('div', 'demo-terminal');
    const sl = el('label', null, 'DEMO: vastus'); sl.htmlFor = 'bill-simulate';
    sim = el('select'); sim.id = 'bill-simulate'; sim.disabled = locked;
    for (const [v, txt] of [['approved', 'Kinnitatud'], ['declined', 'Keeldutud'], ['timeout', 'Vastus kadus (side katkes)']]) {
      const o = el('option', null, txt); o.value = v; o.selected = v === b.simulate; sim.append(o);
    }
    sim.addEventListener('change', () => { b.simulate = sim.value; });
    sr.append(sl, sim); c.append(sr);
  } else {
    const cr = el('div', 'form-row');
    const cl = el('label', 'section-label', 'Maksja (ettevõte või isik)'); cl.htmlFor = 'bill-customer';
    cust = el('input'); cust.id = 'bill-customer'; cust.autocomplete = 'off'; cust.value = b.customer; cust.disabled = locked;
    cr.append(cl, cust);
    c.append(cr, el('p', 'muted', 'Arve saab viitenumbri. Tasutuks loetakse see, kui raha on pangas.'));
  }
  const msg = el('div', 'dialog-error'); msg.id = 'bill-error'; msg.setAttribute('role', 'alert');
  c.append(msg);
  if (b.state === 'sending') c.append(stateBox('busy', b.method === 'card' ? 'Ootan terminali vastust…' : 'Salvestan makset…'));
  if (b.state === 'unconfirmed') c.append(stateBox('unconfirmed', `Makse olek on teadmata (${b.error}). Server võis selle juba salvestada – ära võta raha uuesti, vajuta „Proovi uuesti“. Sama makset ei registreerita kaks korda.`));
  if (['error', 'refreshing', 'refresh_error'].includes(b.state) && b.error) c.append(stateBox('error', `Makset ei salvestatud: ${b.error}`));
  if (b.state === 'refreshing') c.append(stateBox('busy', 'Värskendan arvet…'));
  if (b.state === 'refresh_error') {
    c.append(stateBox('error', 'Arve värskendamine ebaõnnestus. Enne uut makset värskenda arvet.'));
    const refresh = el('button', 'secondary-btn', 'Värskenda arvet'); refresh.type = 'button'; refresh.id = 'bill-refresh';
    refresh.addEventListener('click', () => refreshRefusedBill(b)); c.append(refresh);
  }
  const confirm = el('button', 'primary-btn'); confirm.type = 'button'; confirm.id = 'bill-confirm';
  c.append(confirm);
  const rest = restButton(confirm, (cents) => { amount.value = centsToInput(cents); b.amount = cents; b.tendered = cents; submitBillPayment(); });

  function confirmLabel() {
    if (b.state === 'unconfirmed') return 'Proovi uuesti (sama makse)';
    if (b.state === 'sending') return 'Saadan…';
    if (b.state === 'refreshing') return 'Värskendan arvet…';
    if (b.state === 'refresh_error') return 'Värskenda enne maksmist';
    const a = b.amount != null ? formatEuro(b.method === 'cash' ? billDue(b) : b.amount) : '';
    if (b.method === 'cash') return `Võta sularaha ${a}`;
    if (b.method === 'card') return `Saada terminali ${a}`;
    return `Koosta arve ${a}`;
  }
  function setAmount(cents) {
    amount.value = centsToInput(cents);
    b.amount = cents;
    if (tender) { b.tendered = null; tender.value = centsToInput(billDue(b)); }
    paintCashQuick(); update();
  }
  function paintCashQuick() {
    if (!cashQuick || locked) return;
    cashQuick.replaceChildren();
    const due = billDue(b);
    if (!due) return;
    cashSuggestions(due).forEach((v, i) => {
      const qb = el('button', null, i === 0 ? `Täpne ${formatEuro(v)}` : formatEuro(v)); qb.type = 'button'; asNote(qb, v, i);
      qb.addEventListener('click', () => { tender.value = centsToInput(v); update(); });
      cashQuick.append(qb);
    });
  }
  function update() {
    rest.offer(0);
    if (locked) { confirm.disabled = b.state !== 'unconfirmed'; confirm.textContent = confirmLabel(); return; }
    const cents = parseEuroInput(amount.value);
    confirm.disabled = true;
    const fail = (t) => { msg.textContent = t; confirm.textContent = confirmLabel(); if (change) change.textContent = '—'; };
    if (cents === null || cents <= 0) return fail('Sisesta korrektne summa, nt 20,00');
    if (cents > d.remaining_cents) return fail(`Summa ületab jäägi (${formatEuro(d.remaining_cents)}).`);
    b.amount = cents;
    if (b.method === 'cash') {
      const final = cents === d.remaining_cents && d.in_flight_cents === 0;
      const due = billDue(b);
      const tc = parseEuroInput(tender.value);
      if (tc === null) return fail('Sisesta saadud summa');
      b.tendered = tc;
      if (tc < due) {
        fail(`Sularahast ei piisa (vaja ${formatEuro(due)}).`);
        if (final && b.how === 'sum') rest.offer(tc, d.remaining_cents);
        return;
      }
      change.textContent = formatEuro(tc - due);
    }
    if (b.method === 'transfer') {
      b.customer = cust.value;
      if (cust.value.trim().length < 2) return fail('Sisesta maksja nimi.');
    }
    msg.textContent = ''; confirm.disabled = false; confirm.textContent = confirmLabel();
    // What happens next stands on the button itself: what goes back, and what the next one still pays.
    const back = b.method === 'cash' ? b.tendered - billDue(b) : 0, rests = d.remaining_cents - cents;
    const after = [back > 0 && `tagasi ${formatEuro(back)}`, rests > 0 && `tasuda jääb ${formatEuro(rests)}`].filter(Boolean);
    if (after.length) confirm.append(el('small', null, after.join(' · ')));
  }
  amount.addEventListener('input', () => {
    const x = parseEuroInput(amount.value);
    if (x !== null) { b.amount = x; if (tender) tender.value = centsToInput(billDue(b)); }
    paintCashQuick(); update();
  });
  tender?.addEventListener('input', update); typeOver(amount); if (tender) typeOver(tender);
  cust?.addEventListener('input', update);
  confirm.addEventListener('click', submitBillPayment);
  if (b.amount == null) b.amount = d.remaining_cents;
  paintCashQuick();
  update();
  if (!locked && b.method === 'card' && !confirm.disabled) confirm.focus();
}

async function submitBillPayment() {
  const b = S.bill;
  if (!b || !b.data || ['sending', 'refreshing', 'refresh_error'].includes(b.state)) return; // double-tap/refresh guard
  let body;
  if (b.state === 'unconfirmed') body = b.body;         // retry: byte-for-byte the same request
  else {
    body = { method: b.method, register_id: S.registerId, expected_total_cents: b.data.total_cents, amount_cents: b.amount };
    if (b.method === 'cash') body.tendered_cents = b.tendered;
    if (b.method === 'card') body.simulate = b.simulate;
    if (b.method === 'transfer') body.customer_name = b.customer.trim();
    const sig = JSON.stringify(body);
    if (!b.key || b.bodySig !== sig) { b.key = newKey(); b.bodySig = sig; }
    b.body = body;
  }
  const retry = b.state === 'unconfirmed';
  ++b.loadSeq; // a live read started before this payment cannot replace its bill
  b.state = 'sending'; b.error = ''; b.note = '';
  renderBill($('modal-content'));
  const path = `/api/v1/orders/${b.orderId}/payments`;
  const rec = { op: 'billpay', key: b.key, path, body, headers: {}, cartKey: b.cartKey, createdAt: new Date().toISOString() };
  const out = await runMoneyOperation(rec, null);
  if (out.blocked) {
    b.error = out.blocked;
    if (retry) b.state = 'unconfirmed'; else { b.state = 'error'; b.key = null; b.bodySig = null; }
  } else if (out.data) {
    b.key = null; b.bodySig = null; b.body = null;
    await billPaid(b.orderId, out.data);
    return;
  } else if (isUncertain(out.err)) {
    b.state = 'unconfirmed'; b.error = out.err.message;   // journal stays
  } else if (out.err.code === 'price_changed') {
    await priceMoved(b.data.total_cents, () => openExpressBill(b.method, b.split, b.how));
    return;
  } else {
    b.state = 'error'; b.error = out.err.message; b.key = null; b.bodySig = null;
    if (out.err.code === 'no_open_drawer') refreshDrawer();
    if (out.err.code === 'bill_changed') b.error = 'arvet muudeti teises seadmes – kontrolli summat ja proovi uuesti';
    if (out.err.code === 'bill_closed') b.error = 'arve on tasutud (teises seadmes või aknas) – uut makset ei tehtud';
    if (['bill_changed', 'overpayment', 'bill_closed'].includes(out.err.code)) await refreshRefusedBill(b);
  }
  if (!$('modal').hidden && S.bill === b) renderBill($('modal-content'));
  renderTotals();
}

/** After a recorded tender: show the receipt when the bill is settled, else the bill. */
async function billPaid(orderId, data, note = '') {
  const { payment, bill } = data;
  refreshDrawer();
  if (bill.sale_id) {
    const express = orderId === S.expressOrderId;
    clearPaidCart(`order:${orderId}`);
    S.bill = null;
    try {
      const { data: sale } = await api(`/api/v1/sales/${bill.sale_id}`);
      if ($('modal').hidden) openModal(() => {});
      await showReceipt(sale, bill.status === 'invoiced' ? 'Ülekande osa on arvel ja ootab panka.' : '', { kitchen: express });
    } catch (e) {
      openModal((c) => c.replaceChildren(stateBox('ok', `Arve on tasutud (tšeki laadimine ebaõnnestus: ${e.message}).`)));
    }
    return;
  }
  if (!S.bill || S.bill.orderId !== orderId) {
    S.bill = newBill(orderId, `order:${orderId}`, 'cash', true, 'input');
  }
  const b = S.bill;
  b.data = bill; b.state = 'input'; b.tendered = null; b.split = true;
  const taken = payment.status !== 'declined', chip = S.order?.id === orderId && S.order.bills?.find((x) => x.id === orderId);
  if (chip) chip.remaining_cents = bill.remaining_cents;
  if (b.how === 'even' && taken) { b.done++; if (b.people <= b.done) b.people = b.done + 1; }
  b.amount = b.how === 'even' ? evenShare(b) : bill.remaining_cents;
  // Typical split: part cash, the rest by card (and vice versa) – preselect the other method.
  if (taken && b.how !== 'even' && payment.method !== 'transfer') b.method = payment.method === 'cash' ? 'card' : 'cash';
  b.note = note || (payment.status === 'declined' ? ''
    : `${METHOD_ET[payment.method]} ${formatEuro(payment.amount_cents)} registreeritud. Jääk ${formatEuro(bill.remaining_cents)}${b.how === 'even' ? '' : ' – vali, kuidas klient maksab ülejäänu'}.`);
  if (payment.status === 'declined') { b.state = 'error'; b.error = 'kaart keeldus – küsi teist makseviisi'; }
  if ($('modal').hidden) openModal(renderBill); else renderBill($('modal-content'));
  announce(b.note || 'Kaart keeldus');
  refreshTables().then(drawBasket);   // bill status + table card (also without the live stream)
}

async function reconcileCard(paymentId, btn) {
  btn.disabled = true; btn.textContent = 'Küsin…';
  try {
    const { data } = await api(`/api/v1/payments/${paymentId}/reconcile`, { method: 'POST' });
    const p = data.payments.find((x) => x.id === paymentId);
    await billPaid(S.bill.orderId, { payment: p, bill: data },
      p.status === 'captured' ? 'Terminal kinnitas: kaardimakse laekus.' : '');
    if (p.status === 'declined' && S.bill) { S.bill.state = 'error'; S.bill.error = 'terminali andmetel makset ei toimunud – küsi uuesti'; renderBill($('modal-content')); }
  } catch (e) {
    btn.disabled = false; btn.textContent = 'Küsi terminalist';
    if (S.bill) { S.bill.error = e.message; S.bill.state = 'error'; renderBill($('modal-content')); }
  }
}

const CLEANUP_WARNING = 'Makse on serveris salvestatud, aga seadme olekut ei õnnestunud puhastada (salvestus ei tööta). Kassa on lukus; pärast salvestuse taastumist laadi leht uuesti – sama makset ei registreerita kaks korda.';

/**
 * One money operation (sale/refund/recovery) under an origin-wide Web Lock:
 * journal check+write → POST (same key) → local cleanup → journal delete.
 * The journal is deleted ONLY after a definitive answer AND successful cleanup,
 * so a crash at any point leaves a record that a same-key retry resolves.
 * Returns {blocked} | {data, cleaned} | {err}.
 */
async function runMoneyOperation(rec, cleanup) {
  return withMoneyLock(async () => {
    const blocked = guardJournal(rec.key, rec);
    if (blocked) return { blocked };
    try {
      const { data } = await api(rec.path, { method: 'POST', body: rec.body, headers: { 'Idempotency-Key': rec.key, ...(rec.headers || {}) } });
      const cleaned = cleanup ? cleanup() !== false : true;
      if (cleaned) clearPending(rec.key); else { S.storageOk = false; renderTotals(); }
      return { data, cleaned };
    } catch (err) {
      if (!isUncertain(err)) clearPending(rec.key); // proven not recorded
      return { err };
    }
  });
}

async function withMoneyLock(fn) {
  if (!S.locksOk) return { blocked: 'brauser ei toeta akende lukustust – makseid ei saa turvaliselt teha' };
  let out = null;
  try {
    await navigator.locks.request('axar-one-money', { ifAvailable: true }, async (lock) => { if (lock) out = await fn(); });
  } catch (e) { return { blocked: `lukustus ebaõnnestus (${e.message})` }; }
  return out ?? { blocked: 'teises aknas on rahatehing pooleli – oota, kuni see lõpeb' };
}

/** Writes the journal record; returns an error text if sending must be blocked. */
function guardJournal(key, rec) {
  const cur = readPending();
  if (cur.state === 'corrupt' || cur.state === 'unreadable') return 'seadmes on loetamatu pooleli tehing – laadi leht uuesti';
  if (cur.state === 'ok' && cur.rec.key !== key) return 'teises aknas või varem on pooleli tehing – lõpeta see enne';
  try { writePending({ ...rec, registerId: rec.registerId || rec.body.register_id }); } catch {
    S.storageOk = false; renderTotals();
    return 'seadme salvestus ei tööta, tehingut ei saadetud (topelttehingu oht)';
  }
  return null;
}

function clearPaidCart(key) {
  if (key.startsWith('order:')) {
    // The server closed the bill in the payment transaction: nothing durable
    // is kept on this device, we only drop our view of it.
    const id = key.slice('order:'.length);
    // The counter's hidden bill was its basket, also when the answer came after this page was opened again.
    if (id === S.expressOrderId) { S.expressOrderId = null; S.walkin[S.registerId] = []; restOfBasket(); }
    if (S.order?.id === id) S.paidAt = { tableId: S.order.table_id, items: S.bill?.after === 'items' };
    else if (S.recovered?.id === id) S.paidAt = { tableId: S.recovered.table_id, items: false };
    if (S.order?.id === id) { S.order = null; S.tableId = null; S.orderGen++; saveView(); }
    S.tables.forEach((tb) => { if (tb.open_order?.id === id) tb.open_order = null; });
    loadTables().then(drawTables);
  } else if (key.startsWith('walkin:')) {
    S.walkin[key.split(':')[1]] = []; S.expressOrderId = null; restOfBasket();
  } // legacy 'table:' keys (device-local demo bills of PR #12): nothing left to clean
  S.quote = null; S.quoteSig = '';
  if (S.mode === 'tables') drawTables();
  saveBasket(); drawBasket();
  if (S.paidAt?.counter) scheduleQuote();
  return true;
}

/**
 * Counter service (quick-service flow): once the sale is paid, the items a
 * station makes go to the kitchen / bar with the order number the customer
 * gets. Idempotent per sale on the server, so a retry or a recovered sale
 * never makes a second ticket.
 */
async function sendSaleToKitchen(sale, box) {
  box.replaceChildren(el('span', null, 'Saadan tellimust kööki…'));
  try {
    const { data } = await api(`/api/v1/sales/${sale.id}/kitchen`, { method: 'POST' });
    await pressOver();                               // the words push „Järgmine klient“ down, away from under the finger
    const t = data.ticket;
    const where = stationWord(t.lines.map((l) => ({ product: { prep_station: l.station } })));
    const no = el('strong', null, `#${t.ticket_no}`); no.id = 'order-number';
    box.replaceChildren(no, el('span', null, ` Tellimus saadeti ${where}. Ütle kliendile number.`));
    announce(`Tellimus ${t.ticket_no} saadeti ${where}`);
  } catch (e) {
    await pressOver();
    if (e instanceof ApiError && ['nothing_to_send', 'table_sale'].includes(e.code)) { box.remove(); return; }
    box.replaceChildren(el('span', null, `Kööki saatmine ebaõnnestus (${e.message}). `));
    const again = el('button', 'secondary-btn', 'Saada uuesti kööki'); again.type = 'button'; again.id = 'kitchen-retry';
    again.addEventListener('click', () => sendSaleToKitchen(sale, box));
    box.append(again);
  }
}

/** A bill of a table was just paid: is somebody there still to pay? Then the table stays chosen. */
async function nextPayer() {
  const at = S.paidAt; S.paidAt = null;
  if (at?.counter) return S.mode === 'express' && S.walkin[S.registerId]?.length ? at : null;
  if (!at || S.mode !== 'tables') return null;
  await loadTables();
  if (!S.tables.find((x) => x.id === at.tableId)?.open_order?.item_count) return null;
  selectTable(at.tableId);
  return at;
}

async function showReceipt(sale, warning = '', opts = {}) {
  const next = await nextPayer();
  const c = $('modal-content');
  c.replaceChildren();
  const title = el('h2', null, 'Makse kinnitatud'); title.id = 'dialog-title';
  const paid = el('div', 'paid-hero');
  const change = el('div', 'paid-change'); change.id = 'change-due';
  change.append(el('small', null, 'Tagasi '), el('strong', null, formatEuro(sale.change_cents)));
  paid.append(change, el('span', 'paid-tick'));
  const receipt = el('pre', 'receipt', 'Laadin tšekki…'); receipt.id = 'receipt';
  const done = el('button', 'primary-btn', next ? (next.counter ? 'Järgmine maksja' : 'Järgmine maksja samas lauas') : 'Järgmine klient'); done.type = 'button'; done.id = 'next-customer';
  done.addEventListener('click', async () => {
    S.payment = null; closeModal();
    if (!next) return;
    if (next.counter) {
      const many = unitsOf(S.walkin[S.registerId] || []) > 1;
      openExpressBill('cash', many, many ? 'items' : 'sum');
      return;
    }
    await S.orderQueue;                                        // the table's next bill is being read
    if (S.order?.table_id !== next.tableId) return;
    const units = S.order.lines.reduce((n, ln) => n + ln.quantity, 0);
    openBillPayment('cash', units > 1, next.items && units > 1 ? 'items' : 'sum');
  });
  c.append(title, el('p', 'muted', `Tšekk nr ${sale.receipt_label || sale.receipt_no} · makse on kinnitatud.`), paid);
  if (warning) c.append(stateBox('unconfirmed', warning));
  // Above everything that arrives later (and the dialog hangs from the top): the button stands still from the first
  // moment. Below the receipt it moved under the hand twice, and on a phone it was a scroll away.
  c.append(done);
  let kitchen = null;
  if (opts.kitchen) { kitchen = el('div', 'kitchen-sent'); kitchen.id = 'kitchen-sent'; kitchen.setAttribute('role', 'status'); c.append(kitchen); }
  c.append(receipt);
  if (kitchen) await sendSaleToKitchen(sale, kitchen);
  announce(`Makse kinnitatud. Tagasi ${formatEuro(sale.change_cents)}`);
  try {
    const { data } = await api(`/api/v1/sales/${sale.id}/receipt.txt`);
    await pressOver();
    receipt.textContent = data;
  } catch (e) {
    await pressOver();
    receipt.textContent = `Makse on salvestatud, aga tšeki laadimine ebaõnnestus (${e.message}). Tšeki saab hiljem uuesti avada vaatest „Tehingud ja vahetus“ (nupp „Tšekk“).`;
  }
  done.focus();
}


/** A copy of an earlier receipt (the text the server stored), e.g. when the customer asks again. */
function openReceiptCopy(sale) {
  openModal(async (c) => {
    const title = el('h2', null, `Tšekk #${sale.receipt_label || sale.receipt_no} · koopia`); title.id = 'dialog-title';
    const receipt = el('pre', 'receipt', 'Laadin tšekki…'); receipt.id = 'receipt-copy';
    const done = el('button', 'primary-btn', 'Sulge'); done.type = 'button'; done.addEventListener('click', closeModal);
    c.append(title, receipt, done);
    try { receipt.textContent = (await api(`/api/v1/sales/${sale.id}/receipt.txt`)).data; }
    catch (e) { receipt.textContent = `Tšekki ei saanud laadida: ${e.message}`; }
  });
}

// --------------------------------------------------------------------- tables

/** Idempotent per key: a retry after a lost answer re-sends the SAME key, so
 * the kitchen never gets the same ticket twice. */
function sendToKitchen(course = null) {
  if (typeof course !== 'number') course = null;   // the click handler passes an event
  if (S.mode !== 'tables' || !S.order) return;
  const gen = S.orderGen;
  S.orderQueue = S.orderQueue.then(async () => {
    const o = S.order;
    if (gen !== S.orderGen || !o || paymentLocked()) return;
    const kpOld = S.kitchenPending;
    if (!kpOld || kpOld.orderId !== o.id || kpOld.version !== o.version || kpOld.course !== course) {
      S.kitchenPending = { orderId: o.id, version: o.version, course, key: newKey() };
    }
    const kp = S.kitchenPending;
    S.orderBusy = true; drawBasket();
    try {
      const { data } = await api(`/api/v1/orders/${o.id}/kitchen`, { method: 'POST', body: { version: kp.version, ...(kp.course ? { course: kp.course } : {}) }, headers: { 'Idempotency-Key': kp.key } });
      S.kitchenPending = null;
      if (S.order?.id === data.order.id) S.order = data.order;
      S.orderBusy = false;
      setOrderMessage(`${kp.course ? `Käik ${kp.course}: k` : 'K'}öögipilet #${data.ticket.ticket_no} saadetud; arve jäi avatuks.`, 'ok');
    } catch (e) {
      S.orderBusy = false;
      if (e instanceof ApiError && ['order_changed', 'nothing_to_send', 'order_not_open'].includes(e.code)) {
        S.kitchenPending = null; S.orderGen++;
        await reloadOrder();
        if (e.code !== 'order_not_open') setOrderMessage(e.code === 'nothing_to_send' ? (course ? `Käigus ${course} pole enam midagi saata.` : 'Kõik tooted on juba kööki saadetud.') : 'Arvet muudeti teises seadmes – kontrolli arvet ja saada uuesti.', 'error');
      } else {
        // Unknown outcome: keep the key, the retry cannot create a second ticket.
        setOrderMessage(`Köögipileti saatmine ebaõnnestus (${e.message}). Proovi uuesti – topeltpiletit ei teki.`, 'error');
      }
    } finally { S.orderBusy = false; }
    refreshTableView();
  }).catch(() => { S.orderBusy = false; });
}

// -------------------------------------------------------------------- refunds

async function openRefundDialog(saleId) {
  let sale;
  try { ({ data: sale } = await api(`/api/v1/sales/${saleId}`)); } catch (e) { announce(e.message); return; }
  S.refund = { saleId, sale, qty: {}, disp: {}, reason: '', key: null, bodySig: null, state: 'input', error: '', result: null,
    approverId: '', approverPin: '', approvalId: null, forceManager: false };
  openModal(renderRefund);
}

// #48 per-line disposition: which choices a product's stock mode allows.
const DISPOSITION_OPTIONS = {
  item: [['restock', 'Tagasi lattu (müügikõlblik, kontrollitud)'], ['waste', 'Maha kanda (põhjus = tagastuse põhjus)'],
    ['none', 'Laos ei liigu (kaupa ei väljastatud)']],
  recipe: [['waste', 'Maha kanda (põhjus = tagastuse põhjus)'], ['none', 'Laos ei liigu (toitu ei valmistatud)']],
  unknown: [['none', 'Ainult raha – algne laoseos vajab kontrolli']],
};
const stockModeOf = (ln) => ln.refund_stock_mode || 'unknown';

// #48: what the chosen units are worth (an estimate for the PIN prompt only — the server prices
// the refund and checks the POS limit itself; a 1-cent rounding difference is caught there).
function refundPreviewCents(r) {
  return r.sale.lines.reduce((sum, ln) => sum + Math.round(ln.gross_cents * (r.qty[ln.line_no] || 0) / ln.quantity), 0);
}
// A manager's PIN is asked only above the cashier's limit (cash / transfer sales); card refunds always.
const refundNeedsManager = (r) => AUTH.mode === 'server'
  && (r.forceManager || refundPreviewCents(r) > (r.sale.refund_free_left_cents || 0));

function renderRefund(c) {
  const r = S.refund;
  c.replaceChildren();
  const title = el('h2', null, `Tagastus · tšekk #${r.sale.receipt_label || r.sale.receipt_no}`); title.id = 'dialog-title';
  const kind = r.sale.payment_method === 'card'
    ? 'Raha läheb tagasi samale kaardile (simuleeritud terminal); kassast sularaha ei anta.'
    : r.sale.payment_method === 'transfer'
      ? 'Kreeditarve: raha ei liigu, kliendi arve summa väheneb. Juba makstud arvet nii krediteerida ei saa.'
      : r.sale.payment_method === 'mixed'
        ? 'Segamakse: raha läheb esmalt samale kaardile (kuni kaardiga makstud summani), ülejäänu antakse sularahas.'
        : 'Simuleeritud sularaha tagastus.';
  if (r.sale.refund_at) {
    // That till refunds without asking the centre: refunding here as well would pay the customer twice.
    const box = stateBox('error', `See ost tehti kassas „${r.sale.refund_at}“ ja tagastatakse samas kassas. Kui seda kassat enam ei ole, tühistab juhataja selle seadme kontoris; siis saab tagastada siin.`);
    box.id = 'refund-elsewhere';
    c.append(title, box);
    return;
  }
  const free = r.sale.refund_free_left_cents || 0;
  const how = el('p', 'muted', `${kind} ${AUTH.mode !== 'server'
    ? 'DEMO: juhataja PIN-i ei küsita.'
    : free > 0 ? `Selle tšeki pealt saad ise tagastada kuni ${formatEuro(free)}; suurema summa kinnitab juhataja oma PIN-iga.`
      : 'Tagastuse kinnitab teine juhataja oma PIN-iga.'}`);
  how.id = 'refund-how';
  c.append(title, how);
  const locked = r.state === 'sending' || r.state === 'unconfirmed';
  for (const ln of r.sale.lines) {
    const remaining = ln.quantity - (ln.refunded_quantity || 0);
    const row = el('div', 'refund-line');
    const info = el('div'); info.append(el('strong', null, ln.extra_of ? `+ ${ln.name}` : ln.name), el('br'), el('small', null, `${ln.combo_name ? `Komplekt ${ln.combo_name} · ` : ''}Müüdud ${ln.quantity} · tagastatav ${remaining}`));
    const ctr = el('div', 'cart-controls');
    const n = r.qty[ln.line_no] || 0;
    const minus = el('button', 'qty-btn', '−'); minus.type = 'button'; minus.disabled = locked || n <= 0; minus.setAttribute('aria-label', `Vähenda tagastust: ${ln.name}`);
    const plus = el('button', 'qty-btn', '+'); plus.type = 'button'; plus.disabled = locked || n >= remaining; plus.setAttribute('aria-label', `Tagasta veel: ${ln.name}`);
    plus.dataset.line = String(ln.line_no);
    // A dish comes back with its extras; each of them can still be taken off or added by itself.
    const set = (k) => {
      r.qty[ln.line_no] = k;
      for (const x of r.sale.lines) if (x.extra_of === ln.line_no) {
        r.qty[x.line_no] = Math.min(x.quantity - (x.refunded_quantity || 0), k * x.quantity / ln.quantity);
      }
      r.approvalId = null; renderRefund(c);
    };
    minus.addEventListener('click', () => set(n - 1));
    plus.addEventListener('click', () => set(n + 1));
    ctr.append(minus, el('span', 'qty-count', String(n)), plus);
    row.append(info, ctr);
    c.append(row);
    // #48: what happens to the returned goods. Only for stock-tracked products;
    // sealed goods may go back to stock, prepared food never does. The server
    // enforces the same rules; the cashier must choose (no hidden default).
    const options = DISPOSITION_OPTIONS[stockModeOf(ln)];
    if (n > 0 && options) {
      const sel = el('select', 'refund-disposition'); sel.dataset.line = String(ln.line_no); sel.disabled = locked;
      sel.setAttribute('aria-label', `Mis saab tagastatud kaubast: ${ln.name}`);
      sel.append(Object.assign(el('option', null, '– vali, mis saab kaubast –'), { value: '' }));
      for (const [v, text] of options) { const o = el('option', null, text); o.value = v; o.selected = r.disp[ln.line_no] === v; sel.append(o); }
      sel.addEventListener('change', () => { r.disp[ln.line_no] = sel.value; ok.disabled = !valid(); });
      c.append(sel);
    }
  }
  const fr = el('div', 'form-row');
  const label = el('label', 'section-label', 'Põhjus (kohustuslik)'); label.htmlFor = 'refund-reason';
  const reason = el('input'); reason.id = 'refund-reason'; reason.value = r.reason; reason.disabled = locked; reason.maxLength = 500;
  reason.addEventListener('input', () => { r.reason = reason.value; ok.disabled = !valid(); });
  fr.append(label, reason);
  c.append(fr);
  if (refundNeedsManager(r) && !locked) c.append(approvalFields(r, () => { ok.disabled = !valid(); }));
  if (r.state === 'sending') c.append(stateBox('busy', 'Salvestan tagastust…'));
  if (r.state === 'unconfirmed') c.append(stateBox('unconfirmed', `Tagastuse olek on teadmata (${r.error}). Ära maksa raha uuesti välja – vajuta „Proovi uuesti“.`));
  if (r.state === 'error') c.append(stateBox('error', `Tagastust ei salvestatud: ${r.error}`));
  const ok = el('button', 'primary-btn', r.state === 'unconfirmed' ? 'Proovi uuesti (sama tagastus)' : 'Kinnita tagastus'); ok.type = 'button'; ok.id = 'confirm-refund';
  const chosen = () => r.sale.lines.every((ln) => !(r.qty[ln.line_no] > 0) || !DISPOSITION_OPTIONS[stockModeOf(ln)]
    || Boolean(r.disp[ln.line_no]));
  const valid = () => r.state === 'unconfirmed' || (Object.values(r.qty).some((q) => q > 0) && r.reason.trim().length >= 3
    && chosen()
    && (!refundNeedsManager(r) || Boolean(r.approvalId) || approverReady(r)));
  ok.disabled = r.state === 'sending' || !valid();
  ok.addEventListener('click', submitRefund);
  c.append(ok);
}

async function submitRefund() {
  const r = S.refund;
  if (!r || r.state === 'sending' || r.state === 'done') return;
  const lines = Object.entries(r.qty).filter(([, q]) => q > 0).map(([n, q]) => {
    const d = r.disp[n] || 'none';
    return { line_no: Number(n), quantity: q, ...(d === 'none' ? {} : { disposition: d }),
      ...(d === 'waste' ? { waste_reason: [...r.reason.trim()].slice(0, WASTE_REASON_MAX).join('') } : {}) };
  });
  const body = { register_id: S.registerId, lines, reason: r.reason.trim() };
  const bodySig = JSON.stringify(body);
  if (r.state === 'unconfirmed') {
    if (bodySig !== r.bodySig) { r.error = 'muutunud tagastust ei saa korrata'; renderRefund($('modal-content')); return; }
  } else if (!r.key || r.bodySig !== bodySig) { r.key = newKey(); r.bodySig = bodySig; r.approvalId = null; }
  const retry = r.state === 'unconfirmed';
  r.state = 'sending'; r.error = '';
  renderRefund($('modal-content'));
  let headers = DEMO_MANAGER;
  if (AUTH.mode === 'server' && !refundNeedsManager(r)) headers = {};   // within the cashier's limit
  else if (AUTH.mode === 'server') {
    // Step-up: a DIFFERENT manager approves exactly this refund with their PIN.
    if (!r.approvalId) {
      try {
        const { data } = await api('/api/v1/auth/approvals', { method: 'POST', body: {
          action: 'refund', ...approverBody(r),
          request: { sale_id: r.saleId, ...body } } });
        r.approvalId = data.approval_id;
      } catch (e) {
        r.state = retry ? 'unconfirmed' : 'error'; r.error = `juhataja kinnitus ebaõnnestus: ${e.message}`;
        if (!retry) { r.key = null; r.bodySig = null; }
        renderRefund($('modal-content')); return;
      } finally { r.approverPin = ''; }
    }
    headers = { 'X-Approval-Id': r.approvalId };
  }
  const rec = { op: 'refund', key: r.key, path: `/api/v1/sales/${r.saleId}/refunds`, body, headers, saleId: r.saleId, createdAt: new Date().toISOString() };
  const out = await runMoneyOperation(rec, null);
  if (out.blocked) {
    r.error = out.blocked;
    if (retry) r.state = 'unconfirmed'; else { r.state = 'error'; r.key = null; r.bodySig = null; }
  } else if (out.data) {
    r.state = 'done'; r.result = out.data;
    await showRefundResult(out.data);
    return;
  } else if (isUncertain(out.err)) { r.state = 'unconfirmed'; r.error = out.err.message; } // journal stays
  else {
    r.state = 'error'; r.key = null; r.bodySig = null; r.approvalId = null;
    let code = out.err instanceof ApiError ? out.err.code : '';
    // Over the limit, or the limit was lowered/removed meanwhile (sent without a PIN → the server
    // asks for an approval): ask for the manager's PIN now, in the same dialog.
    if (code === 'approval_invalid' && !headers['X-Approval-Id']) code = 'approval_required';
    if (code === 'approval_required') r.forceManager = true;
    r.error = code === 'invoice_already_paid'
      ? 'Arve on juba (osaliselt) tasutud – makstud osa krediteerida ei saa. Raha tagasimakse kliendi pangakontole on hilisem samm.'
      : code === 'approval_required' ? 'summa ületab kassapidaja piiri – juhataja kinnitab tagastuse oma PIN-iga (väljad allpool).'
        : out.err.message;
  }
  renderRefund($('modal-content'));
}

async function showRefundResult(data) {
  const c = $('modal-content'); c.replaceChildren();
  const title = el('h2', null, 'Tagastus kinnitatud'); title.id = 'dialog-title';
  const amount = el('div', 'amount', data.payment_method === 'card'
    ? `Kaardile tagasi ${formatEuro(data.card_refund_cents)}`
    : data.payment_method === 'transfer' ? `Arvelt maha ${formatEuro(data.total_cents)}`
    : data.payment_method === 'mixed'
      ? `Kaardile tagasi ${formatEuro(data.card_refund_cents)} · Välja ${formatEuro(data.cash_paid_cents)}`
      : `Välja ${formatEuro(data.cash_paid_cents)}`); amount.id = 'refund-paid';
  const receipt = el('pre', 'receipt', 'Laadin tagastuse tšekki…'); receipt.id = 'refund-receipt';
  const done = el('button', 'primary-btn', 'Valmis'); done.type = 'button';
  done.addEventListener('click', () => { S.refund = null; closeModal(); if (S.mode === 'manager') renderManager(); });
  c.append(title, amount, receipt, done);
  refreshDrawer();
  try { receipt.textContent = (await api(`/api/v1/refunds/${data.id}/receipt.txt`)).data; } catch (e) { receipt.textContent = `Tagastus on salvestatud; tšeki laadimine ebaõnnestus (${e.message}).`; }
}

// -------------------------------------------------------------- recovery

/** Blocking screen for a persisted pending operation found on boot or from
 * another tab. The only ways out are a definitive server answer for the SAME
 * key and body, or (for an unreadable record) an explicit two-step discard. */
function showRecovery(found) {
  S.recovery = found;
  $('close-modal').hidden = true;
  openModal((c) => renderRecovery(c));
  renderTotals();
  if (found.state === 'ok') {
    api(`/api/v1/operations/${encodeURIComponent(found.rec.key)}`).then(({ data }) => {
      found.serverStatus = data.status;
      const st = $('recovery-server-status');
      if (S.recovery === found && st) st.textContent = data.status === 'recorded'
        ? 'Serveri andmetel on see tehing salvestatud – „Proovi uuesti“ näitab selle tšekki.'
        : 'Serveri andmetel pole seda tehingut (veel) salvestatud.';
    }).catch(() => {
      const st = $('recovery-server-status');
      if (S.recovery === found && st) st.textContent = 'Serverist ei saanud olekut kontrollida.';
    });
  }
}

function renderRecovery(c, note = '', cls = 'unconfirmed') {
  const found = S.recovery;
  c.replaceChildren();
  const box = el('div'); box.id = 'recovery';
  const bad = found.state === 'corrupt' || found.state === 'unreadable';
  const title = el('h2', null, bad ? 'Pooleli tehingu kirje on loetamatu'
    : found.rec.op === 'refund' ? 'Pooleli tagastus' : found.rec.op === 'cashmove' ? 'Pooleli sularahaliikumine' : 'Pooleli makse');
  title.id = 'dialog-title';
  box.append(title);
  if (bad) {
    box.append(stateBox('error', 'Seadmes on pooleli rahatehingu kirje, mida ei saa lugeda. Kontrolli kontoris tänaseid müüke ja tagastusi, enne kui kirjest loobud. Uut müüki enne seda ei tehta.'));
    if (note) box.append(stateBox(cls, note));
    // DEMO: this is NOT a verified manager authorization (that needs #2).
    const discard = el('button', 'secondary-btn', 'Loobu kirjest (DEMO – pole päris juhataja kinnitus)'); discard.type = 'button'; discard.id = 'recover-discard';
    discard.addEventListener('click', () => {
      discard.remove();
      const sure = el('button', 'primary-btn', 'Kinnitan: loobu loetamatust kirjest'); sure.type = 'button'; sure.id = 'recover-discard-confirm';
      sure.addEventListener('click', () => {
        clearPending(null);
        if (readPending().state !== 'none') { renderRecovery(c, 'Kirjet ei õnnestunud kustutada: seadme salvestus ei tööta.', 'error'); return; }
        endRecovery();
      });
      box.append(sure);
    });
    box.append(discard);
  } else {
    const { rec } = found;
    const what = rec.op === 'cashmove' ? 'Kassa rahaliikumine ' + rec.body.direction.toUpperCase() + ' ' + formatEuro(rec.body.amount_cents) + '. Põhjus: ' + rec.body.reason_text
      : rec.op === 'billpay'
      ? `Lauaarve osamakse: ${METHOD_ET[rec.body.method]} ${formatEuro(rec.body.amount_cents)}.`
      : rec.op === 'sale'
      ? `${rec.body.lines ? `Kiirmüük, ${rec.body.lines.length} rida` : 'Lauaarve tasumine'}. Kliendilt vastu võetud ${formatEuro(rec.body.tendered_cents)}.`
      : `Tagastus tšekist, ${rec.body.lines.length} rida. Põhjus: ${rec.body.reason}`;
    box.append(el('p', 'muted', `${what} Alustatud ${when(rec.createdAt)}.`));
    box.append(stateBox(cls, note || 'Server võis selle tehingu juba salvestada. Ära võta raha uuesti vastu ega maksa välja. Vajuta „Proovi uuesti“ – sama tehingut ei registreerita kaks korda.'));
    // Informational only: the way out is still the same-key retry below.
    const st = el('p', 'muted', found.serverStatus === 'recorded' ? 'Serveri andmetel on see tehing salvestatud – „Proovi uuesti“ näitab selle tšekki.'
      : found.serverStatus === 'not_recorded' ? 'Serveri andmetel pole seda tehingut (veel) salvestatud.' : 'Kontrollin serverist tehingu olekut…');
    st.id = 'recovery-server-status';
    box.append(st);
    const retry = el('button', 'primary-btn', 'Proovi uuesti (sama tehing)'); retry.type = 'button'; retry.id = 'recover-retry';
    retry.addEventListener('click', () => recoverPending(retry));
    if (AUTH.mode === 'server' && rec.registerId !== S.registerId) {
      box.append(stateBox('error',
        'See pooleli tehing kuulub teisele kassale. Turvalisuse huvides ei saa seda siin uuesti saata. ' +
        'Ära võta raha teist korda vastu; palu juhatajal kontrollida algset kassat ja tehingu olekut.'));
    } else {
      box.append(retry);
    }
  }
  c.append(box);
}

async function recoverPending(btn) {
  const { rec } = S.recovery;
  btn.disabled = true; btn.textContent = 'Saadan…';
  // Same lock + same order as a normal operation: cleanup BEFORE journal delete.
  const cleanup = rec.op === 'sale' && rec.cartKey ? () => clearPaidCart(rec.cartKey) : null;
  // The page was opened again, so it no longer knows whose bill this was: who else at that table still has to pay?
  const bill = /^order:(.+)$/.exec(rec.cartKey || '')?.[1];
  S.recovered = bill && S.mode === 'tables' ? await api(`/api/v1/orders/${bill}`).then((r) => r.data, () => null) : null;
  const out = await runMoneyOperation(rec, cleanup);
  if (out.blocked) { renderRecovery($('modal-content'), `Ei saanud jätkata: ${out.blocked}.`); return; }
  if (out.data && rec.op === 'billpay') {
    S.recovery = null; $('close-modal').hidden = false;
    if (S.bill?.key === rec.key) S.bill = null;
    await billPaid(rec.path.split('/')[4], out.data, 'Pooleli makse lõpetati.');
    return;
  }
  if (out.data) {
    if (S.payment?.key === rec.key) S.payment = null;
    if (S.refund?.key === rec.key) S.refund = null;
    if (!out.cleaned) { renderRecovery($('modal-content'), CLEANUP_WARNING, 'error'); return; } // journal kept
    S.recovery = null; $('close-modal').hidden = false;
    if (rec.op === 'sale') await showReceipt(out.data, '', { kitchen: rec.path === '/api/v1/sales/cash' }); else if (rec.op === 'cashmove') await showCashMovementResult(out.data); else await showRefundResult(out.data);
    return;
  }
  if (isUncertain(out.err)) { renderRecovery($('modal-content'), `Tulemus on endiselt teadmata (${out.err.message}). Proovi hetke pärast uuesti.`); return; }
  S.recovery = null; $('close-modal').hidden = false; // proven not recorded; journal cleared
  $('modal-content').replaceChildren(stateBox('error', `Tehingut ei salvestatud: ${out.err.message}`));
  renderTotals();
}

function endRecovery() {
  S.recovery = null;
  $('close-modal').hidden = false;
  closeModal();
  renderTotals();
}

function checkPendingJournal() {
  if (S.recovery) return;
  const found = readPending();
  if (found.state === 'none') return;
  // Our own in-flight attempt in this tab is handled by its own dialog.
  if (found.state === 'ok' && [S.payment?.key, S.refund?.key, S.bill?.key, S.cashMove?.key].includes(found.rec.key)) return;
  // Recovery data can be stale or belong to an earlier provisioned register.
  // It must NEVER redirect a real cashier to another register.
  if (AUTH.mode !== 'server' && found.state === 'ok' && found.rec.registerId &&
      S.registers.some((r) => r.id === found.rec.registerId)) {
    if (S.registerId !== found.rec.registerId) {
      S.registerId = found.rec.registerId; S.menu = null; S.menuKnown = false; S.products = [];
      whenReleased(redrawMenu); refreshSoldOut();
    }
    renderRegisterSelect(); refreshDrawer();
  }
  showRecovery(found);
}

// ---------------------------------------------------------------- server auth

/** #81: with the server's PIN index the approving manager types ONLY their
 * PIN (no name list on the till); the server finds them and checks they are a
 * different manager of this location. */
const approverPinOnly = () => AUTH.deviceInfo?.pin_only === true;
const approverReady = (st) => /^\d{4,8}$/.test(st.approverPin) && (approverPinOnly() || Boolean(st.approverId));
const approverBody = (st) => ({ ...(approverPinOnly() ? {} : { approver_id: st.approverId }), pin: st.approverPin });

/** Manager step-up fields: a DIFFERENT manager of this location + their PIN. */
function approvalFields(state, onChange) {
  const box = el('div', 'approval-box'); box.id = 'approval-box';
  box.append(el('strong', null, 'Juhataja kinnitus'));
  if (approverPinOnly()) {
    box.append(el('p', 'muted', 'Teine juhataja sisestab siia oma PIN-i.'));
    const pin = el('input'); pin.id = 'approver-pin'; pin.type = 'password'; pin.inputMode = 'numeric';
    pin.autocomplete = 'off'; pin.maxLength = 8; pin.setAttribute('aria-label', 'Juhataja PIN');
    pin.addEventListener('input', () => { state.approverPin = pin.value; state.approvalId = null; onChange(); });
    box.append(pin);
    return box;
  }
  const sel = el('select'); sel.id = 'approver-select'; sel.setAttribute('aria-label', 'Kinnitav juhataja');
  sel.append(el('option', null, '– vali juhataja –'));
  sel.firstChild.value = '';
  for (const st of AUTH.deviceInfo?.staff || []) {
    if (!st.can_approve || st.id === AUTH.me?.staff_id) continue;
    const o = el('option', null, st.display_name); o.value = st.id; sel.append(o);
  }
  sel.value = state.approverId;
  const pin = el('input'); pin.id = 'approver-pin'; pin.type = 'password'; pin.inputMode = 'numeric';
  pin.autocomplete = 'off'; pin.maxLength = 8; pin.setAttribute('aria-label', 'Juhataja PIN');
  sel.addEventListener('change', () => { state.approverId = sel.value; state.approvalId = null; onChange(); });
  pin.addEventListener('input', () => { state.approverPin = pin.value; state.approvalId = null; onChange(); });
  box.append(sel, pin);
  return box;
}

function showAuth(build) {
  $('auth-screen').hidden = false;
  const c = $('auth-content'); c.replaceChildren();
  build(c);
  const f = c.querySelector('input, button'); if (f) f.focus();
}
function hideAuth() { $('auth-screen').hidden = true; }

function showEnroll(note = '') {
  showAuth((c) => {
    const h = el('h2', null, 'Seadme registreerimine'); h.id = 'auth-title';
    c.append(h, el('p', 'muted', 'Sisesta ühekordne registreerimiskood. Selle loob juhataja kontoris vaates „Seadmed“. Kood seob seadme koha ja kassaga.'));
    const input = el('input'); input.id = 'enroll-code'; input.autocomplete = 'off'; input.setAttribute('aria-label', 'Registreerimiskood');
    const msg = el('div', 'dialog-error', note); msg.setAttribute('role', 'alert');
    const ok = el('button', 'primary-btn', 'Registreeri seade'); ok.type = 'button'; ok.id = 'enroll-submit';
    ok.addEventListener('click', async () => {
      if (input.value.trim().length < 8) { msg.textContent = input.value.trim() ? 'Kood on liiga lühike. Sisesta see täpselt nii, nagu kontor näitab.' : 'Sisesta registreerimiskood.'; input.focus(); return; }
      ok.disabled = true;
      try {
        const { data } = await api('/api/v1/auth/devices/enroll', { method: 'POST', body: { code: input.value.trim() } });
        AUTH.device = data.device_token; writeStore(localStorage, LS_DEVICE, AUTH.device);
        await showPinLogin();
      } catch (e) { msg.textContent = e.status === 401 ? 'See kood ei kehti: see on vale, juba kasutatud või aegunud. Küsi juhatajalt uus kood või loo see kontoris.' : e.message; ok.disabled = false; }
    });
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') ok.click(); });   // a disabled button ignores it
    c.append(input, msg, ok);
  });
}

// UX gate 17.12 (4c): the PIN screen could not reach the server (e.g. the till was locked during a
// connection drop). It used to show only the reason, with no button and no retry, so the till stayed
// dead until the page was reloaded. Now it keeps the reason, offers a retry and retries on its own.
const PIN_RETRY_MS = 5000;
// F215: the browser says `online` before the network really carries. For a few seconds after it a failed try is
// repeated soon, so that the till does not stand for 5 s though the connection is back.
let backOnline = -Infinity;
window.addEventListener('online', () => { backOnline = performance.now(); });
const retryAfter = (ms) => (performance.now() - backOnline < 5000 ? 1000 : ms);
const PIN_RETRY = { timer: null, busy: false, note: '' };

function stopPinRetry() { clearTimeout(PIN_RETRY.timer); PIN_RETRY.timer = null; }

function showPinLoadError(e, note) {
  stopPinRetry();
  PIN_RETRY.note = note;
  showAuth((c) => {
    const h = el('h2', null, 'Sisselogimine'); h.id = 'auth-title';
    const box = stateBox('error', `Serveriga ei saanud ühendust: ${e.message} Kassa proovib ise uuesti iga ${PIN_RETRY_MS / 1000} s järel.`);
    box.id = 'pin-load-error';
    const retry = el('button', 'primary-btn', 'Proovi uuesti'); retry.type = 'button'; retry.id = 'pin-retry';
    retry.addEventListener('click', retryPinLogin);
    c.append(h, box, retry);
  });
  PIN_RETRY.timer = setTimeout(retryPinLogin, retryAfter(PIN_RETRY_MS));
}

/** One attempt at a time: the button, the timer and the `online` event must not start two. */
async function retryPinLogin() {
  if (PIN_RETRY.busy || !$('pin-retry')) return;
  stopPinRetry();
  PIN_RETRY.busy = true;
  const btn = $('pin-retry'); btn.disabled = true; btn.textContent = 'Ühendun…';
  try { await showPinLogin(PIN_RETRY.note); } finally { PIN_RETRY.busy = false; }
}

window.addEventListener('online', () => { if ($('pin-retry')) retryPinLogin(); });

async function showPinLogin(note = '') {
  stopPinRetry();
  try {
    AUTH.deviceInfo = (await api('/api/v1/auth/device')).data;
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) { // revoked or unknown device
      AUTH.device = null; writeStore(localStorage, LS_DEVICE, null); showEnroll('Seade pole registreeritud või registreering tühistati.');
    } else showPinLoadError(e, note);
    return;
  }
  const info = AUTH.deviceInfo;
  // #81: the PIN is the identity. With the server's PIN index on, the cashier
  // types only the PIN; the name grid exists only for a pre-#81 server.
  const pinOnly = info.pin_only === true;
  let chosen = null;
  showAuth((c) => {
    const h = el('h2', null, 'Sisselogimine'); h.id = 'auth-title';
    const parts = [info.tenant_name, info.location_name, info.register_name, info.device.name].filter(Boolean);
    const where = el('p', 'muted', [...new Set(parts)].join(' · '));
    where.id = 'device-where';
    c.append(h, where);
    if (note) c.append(stateBox('unconfirmed', note));
    if (info.register_ready === false) {      // #81: no bound, active register = no selling, no PIN entry
      const box = stateBox('error', 'Kassa ei ole sellele seadmele õigesti määratud. Teenindaja ei saa kassat valida. ' +
        'Palu juhatajal kontrollida seadme sidumist kontoris.');
      box.id = 'device-not-ready';
      c.append(box);
      return;
    }
    const grid = el('div', 'staff-grid');
    if (pinOnly) grid.hidden = true;
    for (const st of pinOnly ? [] : info.staff) {
      const b = el('button', 'staff-btn', st.display_name); b.type = 'button'; b.dataset.staff = st.id;
      b.addEventListener('click', () => { chosen = st.id; grid.querySelectorAll('.staff-btn').forEach((x) => x.classList.toggle('selected', x === b)); pin.focus(); });
      grid.append(b);
    }
    if (!pinOnly && !info.staff.length) grid.append(el('p', 'muted', 'Selles kohas pole PIN-iga töötajaid. Lisa need kontoris: Kohad ja inimesed → Töötajad.'));
    const pin = el('input'); pin.id = 'pin-input'; pin.type = 'password'; pin.inputMode = 'numeric'; pin.autocomplete = 'off';
    pin.maxLength = 8; pin.setAttribute('aria-label', 'PIN');
    const msg = el('div', 'dialog-error'); msg.setAttribute('role', 'alert');
    const ok = el('button', 'primary-btn', 'Logi sisse'); ok.type = 'button'; ok.id = 'pin-submit';
    let busy = false;
    const submit = async () => {
      if (busy) return;
      if (!pinOnly && !chosen) { msg.textContent = 'Vali enda nimi.'; return; }
      if (pin.value.length < 4) { msg.textContent = 'Sisesta oma PIN.'; return; }
      busy = true; ok.disabled = true; msg.textContent = ''; pin.readOnly = true;
      try {
        const body = pinOnly ? { pin: pin.value } : { staff_id: chosen, pin: pin.value };
        const { data } = await api('/api/v1/auth/pin-login', { method: 'POST', body });
        AUTH.session = data.token; writeStore(sessionStorage, SS_SESSION, AUTH.session);
        pin.value = '';
        await afterLogin();
      } catch (e) {
        pin.value = ''; pin.readOnly = false; ok.disabled = false; busy = false;
        msg.textContent = e instanceof ApiError && e.status === 429 ? 'Liiga palju valesid PIN-e. Oota veidi ja proovi uuesti.'
          : e instanceof ApiError && e.code === 'invalid_credentials' ? 'Vale PIN.'
          : e instanceof NetworkError ? `${e.message} PIN-i ei kontrollitud – sisesta see uuesti, kui ühendus on tagasi.`
          : PIN_LOGIN_MSG[e.code] || e.message;
        pin.focus();
      }
    };
    ok.addEventListener('click', submit);
    pin.addEventListener('keydown', (e) => { if (e.key === 'Enter') submit(); else if (/^\d$/.test(e.key)) usesScreenKeys(false); });
    pin.placeholder = pinOnly ? 'Sisesta oma PIN' : 'PIN'; // existing longer codes remain usable until deliberately renewed
    // Large on-screen keypad for shared touch tills (the field still accepts a keyboard).
    const pad = el('div', 'pin-pad');
    for (const k of ['1', '2', '3', '4', '5', '6', '7', '8', '9', '⌫', '0', '✓']) {
      const kb = el('button', `pin-key${k === '✓' ? ' ok' : ''}`, k); kb.type = 'button';
      kb.setAttribute('aria-label', k === '⌫' ? 'Kustuta' : k === '✓' ? 'Logi sisse' : k);
      kb.addEventListener('click', () => {
        if (busy) return; // the preceding PIN decision must finish first
        if (k === '⌫') pin.value = pin.value.slice(0, -1);
        else if (k === '✓') submit();
        else if (pin.value.length < 8) pin.value += k;
        usesScreenKeys(true);
      });
      pad.append(kb);
    }
    c.append(grid, pin, pad, msg, ok);
  });
}

function sessionLost() {
  if (!AUTH.session) return;
  stopLive(); BOOT.run++; BOOT.ready = false; loadOk();
  AUTH.session = null; AUTH.me = null; writeStore(sessionStorage, SS_SESSION, null); dishes.forget();
  showPinLogin('Sessioon lõppes (lukustus või aegumine). Logi uuesti sisse – pooleli tehing jätkub sama võtmega.');
}

async function lockTill() {
  stopLive(); BOOT.run++; BOOT.ready = false; loadOk();
  try { await api('/api/v1/auth/logout', { method: 'POST' }); } catch { /* the session ends anyway */ }
  AUTH.session = null; AUTH.me = null; writeStore(sessionStorage, SS_SESSION, null); dishes.forget();
  await showPinLogin();
}

const ROLE_ET = { cashier: 'kassapidaja', waiter: 'teenindaja', kitchen: 'köök', manager: 'juhataja', owner: 'omanik' };
/** UI hint only; the server enforces every permission. */
const can = (perm) => AUTH.mode === 'demo' || Boolean(AUTH.me?.permissions?.includes(perm));

function renderIdentity() {
  const me = AUTH.me;
  const name = AUTH.mode === 'demo' ? 'DEMO kassapidaja' : me?.display_name || '';
  $('cashier-name').textContent = name;
  $('cashier-initials').textContent = name.split(/\s+/).map((x) => x[0] || '').join('').slice(0, 2).toUpperCase();
  $('mode-pill').classList.toggle('role', AUTH.mode !== 'demo');
  $('mode-pill').textContent = AUTH.mode === 'demo' ? '● DEMO' : `● ${(me?.roles || []).map((r) => ROLE_ET[r] || r).join(', ')}`;
  $('lock-top').hidden = AUTH.mode !== 'server';
  $('lock-button').hidden = AUTH.mode !== 'server';
}

async function afterLogin() {
  AUTH.me = (await api('/api/v1/auth/me')).data;
  hideAuth();
  renderIdentity();
  await loadWorkspace();
}

// ------------------------------------------------------------------------ boot

/** The outlet's sellable products at its approved prices (P1-1a). Re-read on
 * register change and when the office publishes a price or product change. */
/** No unverified menu can become the legacy fallback; stable keys are validated
 * before rendering. Menu layout is presentation only, all offers still come from products. */
function checkedMenu(data, locationId, previous) {
  if (!data || data.location_id !== locationId || !Object.hasOwn(data, 'published')) throw new Error('Vale müügikoha menüüvastus.');
  const p = data.published;
  if (p === null) {
    if (previous) throw new Error('Avaldatud menüü kadus vastusest.');
    return null;
  }
  const key = x => typeof x === 'string' && /^[A-Za-z0-9_-]{1,64}$/.test(x);
  const label = x => typeof x === 'string' && x.trim().length > 0 && x.length <= 100;
  if (!p || !Number.isSafeInteger(p.revision) || p.revision < 1 ||
      !/^[a-f0-9]{64}$/.test(p.layout_hash || '') ||
      !Array.isArray(p.layout?.groups) || p.layout.groups.length > 300 ||
      !Array.isArray(p.layout?.placements) || !p.layout.placements.length || p.layout.placements.length > 3000 ||
      (previous && (p.revision < previous.revision ||
        (p.revision === previous.revision && (p.layout_hash !== previous.layout_hash ||
          JSON.stringify(p.layout) !== JSON.stringify(previous.layout)))))) throw new Error('Menüüversioon on vigane.');
  const groups = new Map();
  for (const g of p.layout.groups) {
    if (!g || !key(g.key) || !label(g.label) || groups.has(g.key) ||
        (g.parent_key !== null && !key(g.parent_key))) throw new Error('Menüürühma viga.');
    groups.set(g.key, g);
  }
  for (const g of groups.values()) {
    const seen = new Set(); let k = g.key;
    while (k !== null) {
      if (!groups.has(k) || seen.has(k) || seen.size >= 6) throw new Error('Menüüpuu viga.');
      seen.add(k); k = groups.get(k).parent_key;
    }
  }
  const placements = new Set(), pairs = new Set();
  for (const x of p.layout.placements) {
    if (!x || !key(x.key) || !label(x.label) || !groups.has(x.group_key) ||
        !Number.isSafeInteger(x.product_id) || x.product_id < 1 || placements.has(x.key) ||
        pairs.has(x.group_key + ':' + x.product_id)) throw new Error('Menüünupu viga.');
    placements.add(x.key); pairs.add(x.group_key + ':' + x.product_id);
  }
  return p;
}

async function loadProducts() {
  const reg = S.registerId, session = AUTH.session, locationId = register()?.location.id;
  const seq = ++S.catalogLoad;
  const current = () => seq === S.catalogLoad && reg === S.registerId && session === AUTH.session;
  const known = S.menuKnown && S.menuRegister === reg && S.menuSession === session;
  const q = reg ? `?register_id=${reg}` : '';
  let marks, data, menu, named, combos;
  try {
    do {
      marks = S.soldOutMarks;
      const [offers, layout, discounts, sets] = await Promise.all([api(`/api/v1/products${q}`),
        api(`/api/v1/menu${q}&layout_only=true`), api(`/api/v1/discounts${q}`), api(`/api/v1/combos${q}`)]);
      if (!current()) return false;
      data = offers.data; named = discounts.data; combos = sets.data;
      menu = checkedMenu(layout.data, locationId, known ? S.menu : null);
      if (!Array.isArray(data)) throw new Error('Toodete vastus on vigane.');
    } while (marks !== S.soldOutMarks);
  } catch(e) {
    if (!current()) return false;
    if (!known) throw e; // no trusted layout for this register/session yet
    S.menuProblem = 'Menüüd ei saanud uuendada. Kuvatud on viimati kontrollitud menüü ja hinnad.';
    return true;
  }
  if (!current()) return false;
  const was = S.menuRegister === reg && new Map(S.products.map((p) => [p.id, p.price_cents]));
  S.products = data; S.menu = menu; S.menuKnown = true; S.discounts = Array.isArray(named) ? named : [];
  S.combos = Array.isArray(combos) ? combos : []; endGone();
  S.menuRegister = reg; S.menuSession = session; S.menuProblem = '';
  S.quote = null; S.quoteSig = '';
  if (was && [...was].some(([id, cents]) => product(id)?.price_cents !== cents)) S.written = null;     // the hidden bill of the counter has the old ones
  awaitPrices();
  return true;
}

/** A time price begins and ends by the clock: the till asks for the new prices at that moment, without a press. */
let priceTimer = null;
function awaitPrices() {
  clearTimeout(priceTimer);
  const waits = S.products.map((p) => p.price_changes_in_s).filter((x) => x != null);
  if (waits.length) priceTimer = setTimeout(pricesTurn, Math.min(Math.min(...waits) * 1000 + 200, 6 * 3600_000));
}

async function pricesTurn() {
  if (!BOOT.ready) { priceTimer = setTimeout(pricesTurn, 5000); return; }
  const was = new Map(S.products.map((p) => [p.id, p.price_cents])), session = AUTH.session;
  const done = await loadProducts().catch(() => false);
  if (session !== AUTH.session) return;
  if (!done || S.menuProblem) { priceTimer = setTimeout(pricesTurn, 15_000); if (!done) return; }
  whenReleased(redrawMenu);
  if (S.mode !== 'express' && S.mode !== 'tables') return;
  cartChanged();
  const lines = S.mode === 'express' ? cartLines().filter((x) => !x.line.combo) : [];     // a table's bill keeps what was ordered
  const ids = new Set(lines.flatMap(({ product: p, line }) => [p.id, ...extraIds(line)]));
  const moved = [...ids].map(product).filter((p) => p && was.get(p.id) !== p.price_cents);
  if (moved.length) soldOutNotice(`Hind muutus kellaajaga: ${moved.map((p) => `${p.name} ${formatEuro(p.price_cents)}`).join(', ')}. Ütle kliendile uus summa.`);
}

/** The server took no money: a price changed between the sum on the screen and the press. The same dialog opens again with the new sum. */
async function priceMoved(total, again) {
  S.written = null; S.payment = null; S.bill = null;
  openModal((c) => c.replaceChildren(stateBox('busy', 'Hind muutus. Arvutan uue summa…')));
  await loadProducts().catch(() => false);
  whenReleased(redrawMenu); cartChanged();
  if (!(await freshQuote())) { openModal((c) => c.replaceChildren(stateBox('error', 'Hind muutus ja uut summat ei saanud serverist. Makset ei salvestatud. Proovi uuesti.'))); return; }
  const now = S.quote.total_cents;
  await again();
  const d = S.payment || S.bill;
  if (!d || d.state !== 'input' || $('modal').hidden) return;
  d.state = 'error'; d.error = `hind muutus kellaajaga. Uus summa on ${formatEuro(now)}, enne oli ${formatEuro(total)}. Ütle see kliendile, siis võta raha.`;
  (S.payment ? renderPayment : renderBill)($('modal-content'));
}

// ------------------------------------------------------ offline limit (O1c)
// Only an edge till answers /api/v1/sync/status (404 centrally). The banner warns
// before the offline limit locks the till and explains a lock. Sales already
// made are never affected; they sync when the connection returns.

const OFFLINE_MSG = {
  till_revoked: 'Juhataja on selle kassa kontoris tühistanud. Siin ei saa enam müüa ega raha tagasi anda. Sahtli saab kokku lugeda ja sulgeda.',
  offline_limit_exceeded: 'Kassa on lukus: keskserveriga pole ühendust olnud lubatud aja jooksul. Senised müügid on alles ja sünkroonitakse, kui ühendus taastub.',
  clock_moved_back: 'Kassa kell on tagasi keeratud – müük on peatatud. Paranda kassa kell.',
  authority_denied: 'Sul pole selles kassas selleks õigust. Midagi ei salvestatud. Küsi juhatajalt õigust või lase teha see kolleegil, kellel õigus on.',
  authority_missing: 'Kassa pole keskserverist töötajate õigusi saanud. Ühenda kassa korra internetti, siis saab müüa.',
};
// The same refusals before anyone is signed in (#81 O2b: a till that asks its centre about the PIN).
const PIN_LOGIN_MSG = {
  till_revoked: 'Juhataja on selle kassa kontoris tühistanud. Siin ei saa enam sisse logida.',
  unauthorized: 'Keskserver ei luba seda kassat enam kasutada. Palu juhatajal seade kontoris üle vaadata.',
  offline_limit_exceeded: 'Keskserveriga pole ühendust olnud lubatud aja jooksul. Sisse saab logida, kui ühendus taastub.',
  clock_moved_back: 'Kassa kell on tagasi keeratud. Paranda kassa kell, siis saab sisse logida.',
  authority_denied: 'Sul pole selles kassas töötamise õigust. Küsi seda juhatajalt.',
  authority_missing: OFFLINE_MSG.authority_missing,
};
const OFFLINE_WARN_S = 12 * 3600;
const OFFLINE = { edge: null, timer: null };

function fmtLeft(s) {
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h} h ${m} min` : `${m} min`;
}

async function refreshOfflineBanner() {
  if (OFFLINE.edge === false) return;
  const box = $('offline-banner');
  if (!box) return;
  let st;
  try {
    const res = await fetch('/api/v1/sync/status', { headers: authHeaders(), cache: 'no-store' });
    if (!res.ok) return;                 // e.g. not logged in yet: keep the last state
    st = await res.json();
    if (st.edge === false) { OFFLINE.edge = false; box.hidden = true; clearInterval(OFFLINE.timer); return; }
  } catch { return; }                    // no connection to the till's own server: keep the last state
  OFFLINE.edge = true;
  let text = '', kind = '';
  if (st.blocked) {
    kind = 'blocked';
    text = st.reason === 'never_connected' ? 'Kassa pole veel keskserveriga ühendunud. Ühenda kassa korra internetti, siis saab müüa.'
      : OFFLINE_MSG[st.reason] || OFFLINE_MSG.offline_limit_exceeded;
    if (st.reason === 'till_revoked' && st.queue?.pending) {
      text += ` Keskserverisse jäi saatmata ${st.queue.pending} kirjet. Teata juhatajale, enne kui kassa andmed kustutatakse.`;
    }
  } else if (st.remaining_s <= OFFLINE_WARN_S) {
    kind = 'warn';
    text = `Keskserveriga pole ühendust. Kassa lukustub ${fmtLeft(st.remaining_s)} pärast (piirang ${st.limit_hours} h), kui ühendus ei taastu. Müügid on alles.`;
  }
  if (!text && st.queue?.overdue) {         // signing in may work while the sales do not get through
    kind = 'warn';
    text = 'Osa selle kassa müükidest pole üle tunni aja keskserverisse jõudnud. Müüa saab edasi, müügid on kassas alles. Kontrolli internetti. Kui see töötab, teata juhatajale.';
  }
  if (!text && st.catalog_problem) {
    kind = 'warn';
    text = 'Uued hinnad ja tooted ei jõua sellesse kassasse. Müüa saab edasi, aga hind võib olla vana. Teata juhatajale.';
  }
  if (!st.blocked && st.queue?.stopped) {   // selling goes on, but nothing reaches the centre until a person looks
    kind = 'blocked';
    text = 'Selle kassa müügid ei jõua enam keskserverisse. Müügid on alles kassas. Teata kohe juhatajale.';
  }
  box.hidden = !text;
  box.className = `offline-banner ${kind}`;
  box.textContent = text;
  box.dataset.reason = st.reason || (kind ? 'warning' : '');
}

function startOfflineBanner() {
  clearInterval(OFFLINE.timer);
  refreshOfflineBanner();
  OFFLINE.timer = setInterval(refreshOfflineBanner, 60_000);
}

// UX gate 17.12 (L2): the server could not be reached while the till loads. One screen keeps the
// reason and a retry; the till also retries on its own, so it comes back after an outage untouched.
const BOOT_RETRY_MS = 5000;
const BOOT = { run: 0, ready: false, retry: null, timer: null, busy: false, wantMode: null };

function showLoadError(e, fn, context="") {
  clearTimeout(BOOT.timer);
  BOOT.retry = fn;
  $('register-name').textContent = 'Serveriga ühendus puudub';
  const retry = el('button', 'primary-btn', 'Proovi uuesti'); retry.type = 'button'; retry.id = 'boot-retry';
  retry.addEventListener('click', () => runLoad(fn));
  $('view-root').replaceChildren(
    stateBox('error', `${context ? context+". " : ""}Serveriga ei saanud ühendust: ${e.message} Kassa proovib ise uuesti iga ${BOOT_RETRY_MS / 1000} s järel.`), retry);
  BOOT.timer = setTimeout(() => runLoad(fn), retryAfter(BOOT_RETRY_MS));
}

function loadOk() { clearTimeout(BOOT.timer); BOOT.retry = null; }

/** One load attempt at a time (a tap and the timer must not start two). */
async function runLoad(fn) {
  if (BOOT.busy) return;
  clearTimeout(BOOT.timer);
  BOOT.busy = true;
  const btn = $('boot-retry');
  if (btn) { btn.disabled = true; btn.textContent = 'Ühendun…'; }
  try { await fn(); } finally {
    BOOT.busy = false;
    const b = $('boot-retry');
    if (b) { b.disabled = false; b.textContent = 'Proovi uuesti'; }
  }
}

async function boot() {
  try {
    const { data } = await api('/api/v1/auth/config');
    setZone(data.timezone); AUTH.mode = data.mode; tellTime();
  } catch (e) {
    showLoadError(e, boot);
    return;
  }
  if (AUTH.mode === 'demo') { renderIdentity(); await loadWorkspace(); return; }
  AUTH.device = readStore(localStorage, LS_DEVICE);
  AUTH.session = readStore(sessionStorage, SS_SESSION);
  if (!AUTH.device) { showEnroll(); return; }
  if (AUTH.session) {
    try {
      AUTH.deviceInfo = (await api('/api/v1/auth/device')).data;
      await afterLogin();
      return;
    } catch { /* fall through to PIN */ }
  }
  await showPinLogin();
}

async function loadWorkspace() {
  BOOT.ready = false;                   // also after another person signed in: the last one's till is not loaded for them
  const run = ++BOOT.run, left = () => run !== BOOT.run;        // F195: a load left behind neither draws nor stops the next one
  startOfflineBanner();
  const root = $('view-root');
  if (!BOOT.retry) root.replaceChildren(el('p', 'muted-p', 'Laadin tooteid ja kassasid serverist…'));
  S.catalogLoad++; S.menu = null; S.menuKnown = false; S.menuProblem = ''; S.products = [];
  try {
    const { data: registers } = await api('/api/v1/registers');
    if (left()) return;
    S.registers = registers;
  } catch (e) {
    if (left()) return;
    showLoadError(e, loadWorkspace);
    return;
  }
  if (!S.registers.length) { root.replaceChildren(stateBox('error', 'Sellel ettevõttel pole ühtegi kassat.')); return; }
  let saved = null;
  try { saved = Number(localStorage.getItem(LS_REGISTER)); } catch { /* ignore */ }
  const bound = AUTH.me?.register_id;
  if (AUTH.mode === 'server') {
    if (!Number.isInteger(bound) || !S.registers.some((r) => r.id === bound)) {
      root.replaceChildren(stateBox('error',
        'Kassa ei ole sellele seadmele õigesti määratud. Teenindaja ei saa kassat valida. ' +
        'Palu juhatajal kontrollida seadme sidumist kontoris.'));
      return;
    }
    S.registerId = bound; // ONLY the server-authenticated device controls the till.
  } else {
    const code = new URLSearchParams(location.search).get('kassa');
    const byCode = code && S.registers.find((r) => r.code === code);
    if (byCode) { saved = byCode.id; try { localStorage.setItem(LS_REGISTER, String(saved)); } catch { /* ignore */ } }
    S.registerId = S.registers.some((r) => r.id === saved) ? saved : S.registers[0].id;
  }
  // F128: the second read may be the one that is lost; the till must not stay on "Laadin…" for good.
  // Another reading of the menu may overtake this one: then it is asked again, for the load must not end without a menu.
  try { while (!await loadProducts()) if (left()) return; } catch (e) { if (!left()) showLoadError(e, loadWorkspace, "Menüüd ei saanud laadida"); return; }
  if (left()) return;
  loadOk();
  const restored = restoreBasket();
  renderRegisterSelect();
  renderIdentity();
  S.storageOk = storageWorks();
  S.locksOk = Boolean(globalThis.navigator?.locks && typeof navigator.locks.request === 'function');
  await refreshDrawer();
  if (left()) return;
  let view = savedView();
  if (view && !hasPermFor(view.mode)) view = null;      // a cook who used the clock comes back to the kitchen screen
  BOOT.ready = true;
  const want = BOOT.wantMode; BOOT.wantMode = null;      // a view tapped while loading wins over the saved one
  renderNavPermissions();
  // An unsure clock press comes first: with one more press the person is on the clock, or sees that they already are.
  const unsure = hasOwnClock() && clockUnsure(clockScope()) ? 'manager' : null;
  activateMode(want || unsure || view?.mode || firstAllowedMode());
  if (view?.tableId && S.mode === view.mode) await restoreTable(view.tableId, view.billId);
  if (restored) { scheduleQuote(); announce(`Ostukorv taastati (${restored} toodet).`); }
  checkPendingJournal(); // crash/reload recovery before any new sale
  startLive();
}

document.querySelectorAll('[data-mode]').forEach((b) => b.addEventListener('click', () => {
  if (!BOOT.ready) {
    // Still loading (e.g. right after the PIN): the tap is kept and opens that view once the till has loaded.
    BOOT.wantMode = b.dataset.mode;
    document.querySelectorAll('.nav-item').forEach((x) => x.classList.toggle('active', x === b));
    // L2: the load failed - a view would be empty and say "no products"; keep the reason and the retry.
    if (BOOT.retry) { announce('Kassa ei ole veel serverist laaditud. Ootan ühendust.'); $('boot-retry')?.focus(); }
    return;
  }
  activateMode(b.dataset.mode);
}));
// Tables: one-shot cash stays the quick path; a partially paid bill (or a
// pending tender) always continues in the split-payment dialog.
const startPayment = () => withKitchenFirst(() => (S.mode === 'tables' && (S.order?.status === 'partially_paid' || S.bill?.state === 'unconfirmed')
  ? openBillPayment() : anyOff() ? openDiscountedCash() : openPayment()));
$('bill-discount').addEventListener('click', openBillDiscount);
$('split-button').addEventListener('click', () => withKitchenFirst(() => (S.mode === 'express' ? openExpressBill('cash', true) : openBillPayment('cash', true))));
$('card-button').addEventListener('click', () => withKitchenFirst(() => (S.mode === 'express' ? openExpressBill('card') : openBillPayment('card'))));
$('pay-button').addEventListener('click', startPayment);
$('park-button').addEventListener('click', () => parkBasket());
$('parked-button').addEventListener('click', showParked);
$('lock-button').addEventListener('click', lockTill);
$('lock-top').addEventListener('click', lockTill);
$('mini-card').addEventListener('click', () => {
  const card = $('card-button');
  if (!card.hidden && !card.disabled && $('modal').hidden) card.click();
});
$('mini-pay').addEventListener('click', () => {
  if (!$('pay-button').disabled) startPayment();
  else $('checkout-panel').scrollIntoView({ behavior: 'smooth', block: 'start' });
});
$('dine-here').addEventListener('click', () => setAway(false));
$('guests-button').addEventListener('click', () => { guestsOpen = guestsOpen ? null : S.order?.id || null; drawGuests(); });
$('dine-away').addEventListener('click', () => setAway(true));
$('mini-away').addEventListener('click', () => setAway(!S.away));
watchPayButtons();
$('mini-view').addEventListener('click', () => $('checkout-panel').scrollIntoView({ behavior: 'smooth', block: 'start' }));
$('send-button').addEventListener('click', sendToKitchen);
$('fire-course-button').addEventListener('click', (e) => sendToKitchen(Number(e.currentTarget.dataset.course)));
$('table-move-button').addEventListener('click', openTableMoveDialog);
$('show-bill').addEventListener('click', showBill);
$('table-delivered-button').addEventListener('click', tableDelivered);
$('table-release-button').addEventListener('click', releaseTable);
$('close-modal').addEventListener('click', closeModal);
// Beside the window: closes it. Not the second press of a double one, nor while the server is being waited for (× and Esc do).
$('modal').addEventListener('click', (e) => {
  if (e.target === $('modal') && e.detail < 2 && !document.querySelector('#modal-content > .pay-state.busy:only-child')) closeModal();
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && !$('modal').hidden) closeModal();
  // Enter in a field goes on to the button that confirms; it does not press it, so no key and no scanner alone moves money.
  if (e.key === 'Enter' && !e.defaultPrevented && !e.isComposing && e.target.matches?.('#modal-content input:not([type=checkbox],[type=radio])')) {
    const go = [...document.querySelectorAll('#modal-content .primary-btn')].filter(canFocus).pop();
    if (go) { e.preventDefault(); go.focus(); }
  }
  if (e.key === '/' && $('modal').hidden) {
    const input = $('product-search');
    if (input && document.activeElement !== input) { e.preventDefault(); input.focus(); }
  }
});
// Another tab started or finished a money operation.
window.addEventListener('storage', (e) => {
  if (e.key !== LS_PENDING) return;
  if (e.newValue == null) {
    // Another tab settled the operation (confirmed, or proven not recorded).
    // Reload the server's view instead of trusting our memory.
    if (S.recovery) endRecovery();
    reloadOrder().then(() => { if (S.mode === 'tables') refreshTables(); refreshTableView(); });
    refreshDrawer();
    return;
  }
  checkPendingJournal();
});
window.addEventListener('offline', () => setOnline(false));
window.addEventListener('online', () => {
  setOnline(true);
  if (!BOOT.ready) { if (BOOT.retry) runLoad(BOOT.retry); return; }
  refreshDrawer(); retryQuote();
});
/** The clock in the bar goes on: before, it showed all day when the page had been opened. */
function tellTime() { const now = when(new Date().toISOString()); if ($('local-clock').textContent !== now) $('local-clock').textContent = now; }
setInterval(tellTime, 5000);
initGuide();
boot();
