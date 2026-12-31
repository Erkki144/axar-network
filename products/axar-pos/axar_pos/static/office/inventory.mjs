// AXAR ONE — inventory screens (#14): invoice inbox, stock & stock card,
// recipe editor with live cost. All amounts and costs come from the server;
// the browser only parses what the user typed and formats what it received.
import { STOCK_VIEWS } from './office-navigation.mjs';
import { press } from './once.mjs';
import { renderOpeningStock } from './opening-stock.mjs';
import { createFileBox } from './file-box.mjs';
import { createDishCards } from './dish-card.mjs';
import { enterPresses, nextField, onEnter, unsavedWork, wrong, wrongField } from './fill.mjs';
import { said, shortOf } from './stock-words.mjs';
import { byCode, countSaver, matches, reviewOf } from './stock-count.mjs';
import { sayBox } from './count-say.mjs';
import { formatEuro, parseEuroInput } from '../one/format.mjs';
import { day as dayOf, lately, today, typedMoment, when } from '../one/dates.mjs';
import { groupOrder, makeList } from './lists.mjs';
import { countBelow, groupMover, groupTree } from './group-tools.mjs';
import { pressOver } from '../one/press.mjs';
import { ALLERGENS, allergen } from '../ui-shared/allergen-words.mjs';
import { printSheet } from './print.mjs';
import { saveBar } from './save-bar.mjs';

const SCALE = 1_000_000n;
const UOM_ET = { kg: 'kg', l: 'l', pcs: 'tk' };
const KIND_ET = {
  receipt: 'Vastuvõtt', supplier_return: 'Tagastus tarnijale', sale_consumption: 'Müük',
  production_consumption: 'Tootmisse', production_output: 'Toodang',
  invoice_adjustment: 'Arve hinnavahe (laos)', cogs_adjustment: 'Arve hinnavahe (kulu)',
  refund_late_cost: 'Tagastus: arve hinnavahe tagasi lattu',
  refund_restock: 'Tagastus lattu (müügikõlblik)',   // #48
  transfer_out: 'Liikumine välja', transfer_in: 'Liikumine sisse',   // #14
  opening_balance: 'Alginventuur', write_off: 'Mahakandmine', count_gain: 'Inventuuri ülejääk', count_loss: 'Inventuuri puudujääk',   // #60 S1
};
const REASON_ET = { spoiled: 'Riknenud', damaged: 'Purunenud / kahjustatud', expired: 'Aegunud', staff: 'Töötaja toit',
  sample: 'Degusteerimine / näidis', other: 'Muu (kirjuta selgitus)' };

/** Counted quantity: like parseQty but 0 is a valid count; '' = not counted (undefined); null if invalid. */
export function parseCount(text) {
  const t = String(text).trim();
  if (t === '') return undefined;
  if (/^0+(?:[.,]0*)?$/.test(t)) return 0;
  return parseQty(t);
}
const VAT_RATES = [[2400, '24 %'], [1300, '13 %'], [900, '9 %'], [0, '0 %']];

/** "0,2" / "10" / "1.25" -> integer micro units (exact, no floats); null if invalid. */
export function parseQty(text) {
  const t = String(text).trim().replace(/\s/g, '').replace(',', '.');
  const m = /^(\d{1,9})(?:\.(\d{1,6}))?$/.exec(t);
  if (!m) return null;
  const micro = BigInt(m[1]) * SCALE + BigInt((m[2] || '').padEnd(6, '0'));
  return micro > 0n ? Number(micro) : null;
}

/** micro units -> "9,6 kg" (up to 3 decimals, Estonian format). Under one kilo or litre, what three
 * decimals cannot hold is written in g/ml ("7,5 g"), so a small dose never looks like another one. */
export function formatQty(micro, uom) {
  const neg = micro < 0; const v = BigInt(Math.abs(micro));
  if (SMALL_UNIT[uom] && v < SCALE && v % 1000n) return `${neg ? '−' : ''}${inputQty(v, true)} ${SMALL_UNIT[uom]}`;
  const whole = v / SCALE; const frac = (v % SCALE).toString().padStart(6, '0').slice(0, 3).replace(/0+$/, '');
  return `${neg ? '−' : ''}${whole.toLocaleString('et-EE')}${frac ? `,${frac}` : ''} ${UOM_ET[uom] || uom}`;
}

/** Kitchen units: a thousandth of the stock unit. The stock itself is always kept in kg / l. */
const SMALL_UNIT = { kg: 'g', l: 'ml' };

/** Like parseQty, but ``small`` reads grams / millilitres ("7,5" -> 7500 micro kg). Exact; finer than
 * the ledger can hold (0,001 g) is refused, not rounded. */
export function parseQtyIn(text, small) {
  if (!small) return parseQty(text);
  const m = /^(\d{1,9})(?:\.(\d{1,3}))?$/.exec(String(text).trim().replace(/\s/g, '').replace(',', '.'));
  if (!m) return null;
  const micro = BigInt(m[1]) * 1000n + BigInt((m[2] || '').padEnd(3, '0'));
  return micro > 0n ? Number(micro) : null;
}

/** micro units -> the exact text for an input field ("0,0075", or "7,5" when ``small``). An input is
 * read back and saved, so it is never cut as for display; parseQtyIn(inputQty(x, s), s) === x. */
export function inputQty(micro, small = false) {
  const v = BigInt(micro); const one = small ? 1000n : SCALE;
  const frac = (v % one).toString().padStart(small ? 3 : 6, '0').replace(/0+$/, '');
  return `${v / one}${frac ? `,${frac}` : ''}`;
}

/** cents -> the exact text for an amount field: 12345 -> "123,45". */
const euroInput = (cents) => `${Math.trunc(cents / 100)},${String(cents % 100).padStart(2, '0')}`;

/** Whether a saved quantity is easier to read in g / ml: anything under one kilo or litre. */
const readsSmall = (micro, uom) => Boolean(SMALL_UNIT[uom]) && micro < Number(SCALE);

/** The exact quantity with its unit, in g / ml when that reads better: "7,5 g", "1,25 kg". */
const exactQty = (micro, uom) => (readsSmall(micro, uom) ? `${inputQty(micro, true)} ${SMALL_UNIT[uom]}`
  : `${inputQty(micro)} ${UOM_ET[uom] || uom}`);

/** cents per base unit scaled by 1e6 -> "5,00 €/kg". */
const unitCost = (scaled, uom) => `${formatEuro(Math.round(scaled / 1e6))}/${UOM_ET[uom] || uom}`;
const slug = (s) => s.normalize('NFKD').replace(/[^\w]+/g, '-').replace(/^-|-$/g, '').toUpperCase().slice(0, 24) || 'ITEM';

// crypto.randomUUID is missing where the office is opened without https (a local server by its address)
export const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : [...crypto.getRandomValues(new Uint8Array(16))].map((x) => x.toString(16).padStart(2, '0')).join(''));

export { STOCK_VIEWS as INVENTORY_TABS };

export function createInventory({ api, el, stateBox, announce, ApiError, wholeCompany = () => true, canRebalance = () => false, openRebalance = () => {},
  openProduct = () => {}, openCard = () => {}, at = () => {} }) {
  const st = { tab: 'invoices', items: [], suppliers: [], warehouses: [], offers: [], recipeOffer: null, card: null, count: null,
    find: {},                                      // what is looked for among the invoices
    last: {},                                      // the warehouses and the reason chosen last time in each form
    ordered: new Map(), extra: new Map(), arriving: null,   // typed in the order list, goods added to it by hand; the order whose goods came
    kept: new Map(), recipes: new Map() };         // unsaved work: a tab's page, and recipes by product
  let root = null; let current = null;             // the page on screen: {tab, body}
  const work = unsavedWork(); let saver = null;     // saver: counted numbers on their way (stock-count.mjs)

  const dishCards = createDishCards({ api, el, announce, stateBox, errText: (e) => errText(e), wholeCompany: () => wholeCompany(), work });
  async function loadMasters() {
    const [items, suppliers, warehouses, offers, groups] = await Promise.all([
      api('/api/v1/inventory/items'), api('/api/v1/inventory/suppliers'),
      api('/api/v1/inventory/warehouses'), api('/api/v1/inventory/offers'), api('/api/v1/inventory/item-groups')]);
    st.groupPath = new Map(groups.data.map((g) => [g.id, g.path]));
    st.items = items.data; st.suppliers = suppliers.data; st.warehouses = warehouses.data; st.offers = offers.data;
  }
  const item = (id) => st.items.find((x) => x.id === id);
  /** Every list of the stock: on a phone a row is a card, and each value keeps the name of its column. On a
   *  computer the name of a column of numbers stands above the numbers, at their edge. */
  function rowsOf(table, th, tb) {
    table.classList.add('stock-rows'); const heads = [...th.querySelectorAll('th')];
    for (const tr of tb.rows) [...tr.cells].forEach((c, i) => {
      if (c.colSpan !== 1 || !heads[i]?.textContent) return;
      c.dataset.label = heads[i].textContent; if (c.classList.contains('num')) heads[i].classList.add('num');
    });
    table.append(th, tb); return makeList(table, { find: table.dataset.find });
  }
  /** The warehouses this person may act in; the server refuses the others (F114). Another place's warehouse is
   *  offered only where goods are sent to. Returns false when there is none to choose. */
  const ownWarehouses = () => st.warehouses.filter((w) => w.can_receive !== false);
  function fillOwn(select, chosen = (w, i) => i === 0) {
    const own = ownWarehouses();
    select.append(...(own.length ? own.map((w, i) => option(w.id, w.name, chosen(w, i))) : [option('', 'Sinu kohal pole ladu')]));
    select.disabled = !own.length;
    return own.length > 0;
  }
  const whName = (id) => st.warehouses.find((w) => w.id === id)?.name || `ladu ${id}`;
  const errText = (e) => (e instanceof ApiError && e.status === 403 ? 'Selleks on vaja omanikku või kõigi kohtade juhatajat.' : said(e));
  /** The problem beside the form, and the person in the field that needs them. */
  function refuse(msg, text, input) {
    msg.replaceChildren(stateBox('error', text)); if (input) wrongField(input);
  }

  // Goods with their groups, and recipes, from a file: the plan is seen before anything is written.
  const fileUi = { el, stateBox, announce, errText: (e) => errText(e),
    button: (text, cls, id, work) => { const b = el('button', cls, text); b.type = 'button'; b.id = id; press(b, 'click', work); return b; },
    field: (label, input) => { const w = el('label', 'inv-field'); w.append(el('span', null, label), input); return w; } };
  const goodsFile = createFileBox(fileUi, {
    id: 'goods-file', title: 'Laokaubad ja lao rühmad failist', what: 'kaupa', column: 'Kaup', noNumber: 'kaubakood puudub', said: 'Laokaubad loetud sisse',
    help: 'Laadi kaubad alla, muuda või lisa tabelis ridu ja vali fail siin. Enne sisselugemist näed kõiki muudatusi. Uuel kaubal on vaja nime ja ühikut (kg, l või tk); koodi võib jätta tühjaks. Rühma saab kirjutada kujul Kuivained > Jahud. Tühi lahter jätab olemasoleva kauba välja muutmata.',
    download: ['Laadi laokaubad alla (CSV)', 'laokaubad.csv', () => api('/api/v1/inventory/items/export')],
    look: (body) => api('/api/v1/inventory/items/import/preview', { method: 'POST', body }),
    load: (body) => api('/api/v1/inventory/items/import', { method: 'POST', body }),
  });
  const recipeFile = createFileBox(fileUi, {
    id: 'recipe-file', title: 'Retseptid failist', what: 'retsepti', column: 'Toode', noNumber: 'toode puudub', said: 'Retseptid loetud sisse',
    help: 'Üks rida on üks koostisosa ühe portsjoni kohta: toode, koostisosa, kogus ja ühik (g, kg, ml, l või tk). Toote võib kirjutada ainult selle esimesele reale. Kogus on see, mis võetakse laost, koos kaoga; kao protsent jääb alles. Failis olev retsept asendab tänase; toodet, mida failis pole, ei muudeta. Uus retsept kehtib tänasest, varasemad müügid ei muutu.',
    download: ['Laadi retseptid alla (CSV)', 'retseptid.csv', () => api('/api/v1/inventory/recipes/export')],
    look: (body) => api('/api/v1/inventory/recipes/import/preview', { method: 'POST', body }),
    load: (body) => api('/api/v1/inventory/recipes/import', { method: 'POST', body }),
  });

  const batchFile = createFileBox(fileUi, {
    id: 'batch-file', title: 'Partii retseptid failist', what: 'retsepti', column: 'Valmib', noNumber: 'kaup puudub', said: 'Partii retseptid loetud sisse',
    help: 'Üks rida on üks koostisosa ühe partii kohta: mis valmib, kui palju sellest valmib, koostisosa, kogus ja ühik (g, kg, ml, l või tk). Valmiva kauba ja selle koguse võib kirjutada ainult esimesele reale. Kogus on see, mis võetakse laost, koos kaoga; kao protsent jääb alles. Failis olev retsept asendab tänase; kaupa, mida failis pole, ei muudeta. Uus retsept kehtib tänasest, tehtud partiid ei muutu.',
    download: ['Laadi partii retseptid alla (CSV)', 'partii-retseptid.csv', () => api('/api/v1/inventory/batch-recipes/export')],
    look: (body) => api('/api/v1/inventory/batch-recipes/import/preview', { method: 'POST', body }),
    load: (body) => api('/api/v1/inventory/batch-recipes/import', { method: 'POST', body }),
  });

  function option(value, text, selected) { const o = el('option', null, text); o.value = String(value); if (selected) o.selected = true; return o; }
  /** "g / kg" (or "ml / l") beside a quantity. Changing it never rewrites the number a person typed.
   * It disappears for goods counted in pieces. ``set(uom, small)`` follows the chosen item. */
  function unitPick(cls, startSmall) {
    const sel = el('select', cls); sel.setAttribute('aria-label', 'Ühik'); let small = startSmall;
    sel.addEventListener('change', () => { small = sel.value === 'small'; });
    sel.set = (uom, want = small) => {
      small = want; sel.hidden = !SMALL_UNIT[uom];
      sel.replaceChildren(...(sel.hidden ? [] : [option('small', SMALL_UNIT[uom], small), option('base', UOM_ET[uom], !small)]));
    };
    sel.isSmall = () => !sel.hidden && sel.value === 'small';
    sel.set(null);
    return sel;
  }
  /** The same quantity in the other unit ("= 0,018 kg"), so a wrong g / kg is seen before saving. */
  function unitEcho(input, unit, uomNow) {
    const out = el('span', 'inv-qty-hint muted unit-echo'); out.setAttribute('aria-live', 'polite');
    const show = () => {
      const q = unit.hidden ? null : parseQtyIn(input.value, unit.isSmall());
      out.textContent = q === null ? '' : unit.isSmall() ? `= ${inputQty(q)} ${UOM_ET[uomNow()]}` : `= ${inputQty(q, true)} ${SMALL_UNIT[uomNow()]}`;
    };
    input.addEventListener('input', show); unit.addEventListener('change', show);
    return Object.assign(out, { show });
  }
  /** Cost preview while a person types. Only the answer to the LATEST input is shown: a slower answer
   * to an earlier one (18 g after the unit became kg) is dropped, and the old sum goes away at once. */
  // F119: the server gives a place manager no cost of another place (null). Such a cell is a dash, never 0 €.
  const costCell = (cents, show = formatEuro) => el('td', 'num', cents == null ? '—' : show(cents));
  const hiddenNote = (rows, key = 'value_cents') => (rows.some((r) => r[key] == null)
    ? [el('p', 'muted costs-hidden', 'Teiste kohtade kogused on näha, omahinnad mitte.')] : []);
  function costPreview(out, read, show) {
    let gen = 0; let timer = null;
    return () => {
      const mine = ++gen; clearTimeout(timer);
      out.style.minHeight = `${out.offsetHeight}px`;           // F207: what stands under it does not jump at every key
      out.replaceChildren(el('p', 'muted', 'Arvutan omahinda…'));
      timer = setTimeout(async () => {
        const { body, problems = [] } = read();
        if (!body) out.style.minHeight = '';
        if (!body) { out.replaceChildren(...problems.map((x) => el('p', 'dialog-error', x))); return; }
        let data = null; let error = null;
        try { ({ data } = await api('/api/v1/inventory/recipes/preview', { method: 'POST', body })); } catch (e) { error = e; }
        if (mine !== gen) return;
        out.style.minHeight = '';
        if (error) { out.replaceChildren(el('p', 'dialog-error', errText(error))); return; }
        show(data);
        if (!wholeCompany()) out.append(el('p', 'muted', 'Arvutatud sinu koha lao hindadega.'));
      }, 150);
    };
  }
  /** The options of a goods list. ``data-goods`` lets a page that comes back learn goods added meanwhile. */
  const inUse = (goods, keep) => goods.filter((x) => x.active !== false || x.id === keep);
  function goodsSelect(sel, goods, { prefix = '', skip = null, keep = null } = {}) {
    sel.dataset.goods = prefix; if (skip) sel.dataset.skip = String(skip);
    for (const x of inUse(goods, keep)) putGoods(sel, x, prefix);
  }
  /** Nothing is chosen for the person (F158), unless there is only one thing to choose. */
  function onlyOne(sel) { const real = [...sel.options].filter((o) => o.value); if (real.length === 1) sel.value = real[0].value; }
  /** One more goods in the choices, under its own group once the goods have groups at all. */
  function putGoods(sel, x, prefix) {
    const o = option(`${prefix}${x.id}`, `${x.name} (${UOM_ET[x.uom] || x.uom})`); const end = [...sel.children].find((c) => c.value === 'new' || c.dataset.after) || null;
    if (!st.items.some((i) => st.groupPath?.has(i.group_id))) { sel.insertBefore(o, end); return; }
    const g = st.groupPath.get(x.group_id) || 'Rühmata'; const all = [...sel.children].filter((c) => c.dataset.goodsGroup !== undefined);
    let box = all.find((c) => c.dataset.goodsGroup === g);
    if (!box) {
      box = el('optgroup'); box.label = g; box.dataset.goodsGroup = g;
      sel.insertBefore(box, all.find((c) => groupOrder(c.dataset.goodsGroup, g) > 0) || (all.length ? all.at(-1).nextSibling : end));
    }
    box.append(o);
  }
  function addNewGoods(node) {
    for (const sel of node.querySelectorAll('select[data-goods]')) {
      const known = new Set([...sel.options].map((o) => o.value));
      for (const x of inUse(st.items)) {
        const v = `${sel.dataset.goods}${x.id}`;
        if (!known.has(v) && String(x.id) !== sel.dataset.skip) putGoods(sel, x, sel.dataset.goods);
      }
    }
  }
  /** Quantity with its unit; goods kept in kg or l may be written in g or ml too. ``read()`` gives micro units or null. */
  function qtyBox(id, sel) {
    const qty = el('input'); qty.id = `${id}-qty`; qty.inputMode = 'decimal'; qty.placeholder = 'nt 2 või 0,5';
    const unit = unitPick(`${id}-unit`, false); unit.id = `${id}-unit`;
    const uom = () => item(Number(sel.value))?.uom; const echo = unitEcho(qty, unit, uom);
    const show = () => { unit.set(uom()); echo.show(); };
    sel.addEventListener('change', show); show();
    const box = el('span', 'qty-with-unit'); box.append(qty, unit, echo);
    return { box, qty, unit, read: () => parseQtyIn(qty.value, unit.isSmall()) };
  }
  /** Choices made last time stay chosen: the next line is usually for the same warehouse and reason. */
  function remember(key, sel) {
    const v = st.last[key];
    if (v !== undefined && [...sel.options].some((o) => o.value === v)) sel.value = v;
    sel.addEventListener('change', () => { st.last[key] = sel.value; });
  }

  // Nothing typed is lost (owner 25.12): a page with unsaved work is put aside when the person looks at
  // another tab, and comes back as it was. A saved form is drawn again, so its fields are gone from the page.
  /** Unsaved work on the card of one item waits for that item: another item's card is not covered by it. */
  const keptKey = (tab, card, order) => (card ? `${tab}/${card.item_id}` : order ? `${tab}/${order}` : tab);
  const keptOf = (tab) => [...st.kept.keys()].filter((k) => (k === tab || k.startsWith(`${tab}/`)) && work.in(st.kept.get(k).body));
  function putAside() {
    if (current && work.in(current.body)) st.kept.set(keptKey(current.tab, st.card, st.order), { body: current.body, count: st.count, card: st.card, order: st.order });
    current = null;
    work.prune([...st.kept.values()].map((k) => k.body).concat([...st.recipes.values()]));
  }
  /** Something typed in this view is not saved yet: said beside its name in the menu. */
  const unfinished = (tab) => keptOf(tab).length > 0 || (tab === 'recipes' && st.recipes.size > 0) || (current?.tab === tab && work.in(current.body));
  function keptBar(startOver) {
    const bar = el('div', 'inv-kept'); bar.id = 'inv-kept'; bar.setAttribute('role', 'status');
    const b = el('button', 'secondary-btn', 'Alusta uuesti'); b.type = 'button'; b.id = 'inv-start-over';
    b.addEventListener('click', startOver);
    bar.append(el('span', null, 'Sinu pooleli töö on alles. See ei ole veel salvestatud.'), b);
    return bar;
  }
  /** Another person signed in: nothing of the previous one stays. */
  function forget() { saver?.stop(); saver = null; current = null; st.look = null; st.kept.clear(); st.recipes.clear(); work.clear(); st.last = {}; st.card = null; st.count = null; st.order = null; st.find = {}; st.recFind = null;
    st.ordered.clear(); st.extra.clear(); st.arriving = null; }

  /** A box on a line of many: as field(), sized by what it holds. */
  function cell(kind, label, input) { const w = el('label', `line-cell line-${kind}`); w.append(el('span', null, label), input); return w; }
  function field(label, input) { const w = el('label', 'inv-field'); w.append(el('span', null, label), input); return w; }

  async function render(container) {
    putAside();
    root = container; root.replaceChildren();
    // the menu brings back whatever is unfinished there; an address or a link opens exactly what it names
    const own = keptKey(st.tab, st.card, st.order); const key = st.exact || own !== st.tab ? own : keptOf(st.tab)[0] || own; st.exact = false;
    const aside = st.kept.get(key); st.kept.delete(key);
    const kept = aside && work.in(aside.body) ? aside : null;       // saved while the person was elsewhere: draw it anew
    const page = (body) => root.append(body);
    if (kept) {
      const { body } = kept; current = { tab: st.tab, body }; st.count = kept.count; st.card = kept.card; st.order = kept.order;
      here();
      body.querySelector('#inv-kept')?.remove();
      body.prepend(keptBar(() => { work.settle(body); st.count = null; st.card = null; st.order = null; render(root); }));
      page(body);
      try { await loadMasters(); addNewGoods(body); } catch { /* the goods list stays as it was; saving still checks everything */ }
      await refresh();                             // an open stock card: today's numbers beside the unsaved pack
      return;
    }
    const body = el('section', 'inv-body'); body.id = 'inv-body';
    page(body); current = { tab: st.tab, body }; work.watch(body); here();
    body.append(el('p', 'muted-p', 'Laadin…'));
    try { await loadMasters(); } catch (e) { body.replaceChildren(stateBox('error', `Laoandmeid ei saanud laadida: ${errText(e)}`)); return; }
    if (!body.isConnected) return;                 // a newer tab took the screen while this one loaded
    if (st.tab === 'warehouses') { await renderWarehouses(body); return; }
    if (st.tab === 'items') { const look = st.look || {}; st.look = null; await renderItems(body, look); return; }       // the register needs no warehouse
    if (st.tab === 'allergens') { await renderAllergens(body); return; }
    if (!st.warehouses.length) {
      body.replaceChildren(stateBox('error', 'Ladu puudub. Lisa kõigepealt ladu.'));
      const go = el('button', 'primary-btn', 'Lisa ladu'); go.type = 'button'; go.id = 'wh-first';
      go.addEventListener('click', () => { st.tab = 'warehouses'; render(root); });
      body.append(go); return;
    }
    if (st.tab === 'invoices') {
      const came = st.arriving; st.arriving = null;
      await (came ? renderInvoiceForm(body, null, came) : renderInvoices(body));
    }
    else if (st.tab === 'stock') await openStock(body);
    else if (st.tab === 'transfers') await renderTransfers(body);
    else if (st.tab === 'writeoffs') await renderWriteOffs(body);
    else if (st.tab === 'counts') await (st.count ? renderCount(body) : renderCounts(body));
    else if (st.tab === 'production') await renderProduction(body);
    else await renderRecipes(body);
  }

  // ---------------------------------------------------------------- items (G1)

  /** PRODUCT CORE G1: the stock item register. Group tree on the left, a searchable table on the
   * right; a subgroup and a new item are made in the selected group; moving items shows exactly what
   * changes first. Master data only: nothing here moves stock or changes a value. */
  const ITEM_KIND_ET = { ingredient: 'tooraine', finished: 'valmistoode / pooltoode', resale: 'müügikaup', packaging: 'pakend' };
  let itemsGen = 0;
  async function renderItems(body, keep = {}) {
    const sel = keep.sel ?? st.itemGroup ?? 'all';
    st.itemGroup = sel;
    const gen = ++itemsGen;                       // two quick clicks: only the last one draws
    const query = keep.q ? `&q=${encodeURIComponent(keep.q)}` : '';
    const [{ data: groups }, { data: stock }, { data: found }] = await Promise.all([
      api('/api/v1/inventory/item-groups'), api('/api/v1/inventory/stock'),
      api(`/api/v1/inventory/items?in_use=${sel !== 'off'}${sel === 'none' ? '&ungrouped=true' : typeof sel === 'number' ? `&group_id=${sel}` : ''}${query}`)]);
    // a large catalogue (100k items) is not drawn whole: the first ROW_CAP, then the server searches
    const ROW_CAP = 500; const rows = found.slice(0, ROW_CAP); const capped = found.length > ROW_CAP;
    if (gen !== itemsGen || !body.isConnected) return;
    const byId = new Map(groups.map((g) => [g.id, g]));
    const path = (id) => (id == null ? 'rühmata' : byId.get(id)?.path || '?');
    const depth = (g) => { let d = 0; let x = g; while (x?.parent_id != null) { d += 1; x = byId.get(x.parent_id); } return d; };
    const typed = (id) => { const x = body.querySelector(`#${id}`); return !keep.fresh && work.in(x?.closest('.grp-new-item, .grp-tools') || x?.parentElement) ? x?.value : null; };
    const open = body.querySelector('#item-edit');      // a correction half done stays when another group is chosen
    const editing = open && !keep.saved && work.in(open) ? open : null;
    const was = Object.fromEntries(['item-new-name', 'item-new-kind', 'item-new-uom', 'grp-new-name'].map((id) => [id, typed(id)]));
    body.replaceChildren();
    const carry = (x) => { if (was[x.id]) { x.value = was[x.id]; if (!(keep.added && x.id !== 'grp-new-name')) work.add(x); } };      // typed before another group was chosen
    const wrap = el('div', 'grp-wrap');
    const have = new Map(); for (const x of stock) have.set(x.sku, (have.get(x.sku) || 0) + x.qty_micro);     // in all warehouses
    // left: the tree
    const tree = groupTree(el, { id: 'grp-tree', label: 'Kaubarühmad', chosen: sel, open: (key) => renderItems(body, { sel: key }), rows: [
      { key: 'all', label: 'Kõik kaubad' },
      ...groups.map((x) => ({ key: x.id, depth: depth(x), quiet: !x.active, label: `${x.name}${x.active ? '' : ' – arhiivis'}`, count: countBelow(groups, x.id, (y) => y.item_count) })),
      { key: 'none', label: 'Rühmata' }, { key: 'off', label: 'Kasutusest väljas', quiet: true }] });
    // right: actions for the selected group, search, the table, moving
    const pane = el('section', 'grp-pane');
    const g = typeof sel === 'number' ? byId.get(sel) : null;
    const msg = el('div', 'grp-msg'); msg.id = 'grp-msg'; msg.setAttribute('role', 'status');
    const fail = (e) => msg.replaceChildren(stateBox('error', errText(e)));
    pane.append(el('div', 'section-label', g ? g.path : sel === 'none' ? 'Rühmata kaubad' : sel === 'off' ? 'Kasutusest väljas kaubad' : 'Kõik kaubad'));
    if (sel === 'off') pane.append(el('p', 'muted', 'Neid kaupu ei pakuta ostudel, retseptides ega müügis. Varasemad dokumendid ja liikumised on alles.'));
    const tools = el('div', 'grp-tools');
    const gName = el('input'); gName.id = 'grp-new-name'; gName.placeholder = g ? `${g.name} › …` : 'nt Kuivained'; gName.maxLength = 100;
    const gAdd = el('button', 'secondary-btn', g ? '+ Alamrühm' : '+ Rühm'); gAdd.type = 'button'; gAdd.id = 'grp-add';
    carry(gName); enterPresses([gName], gAdd);
    press(gAdd, 'click', async () => {
      if (!gName.value.trim()) { refuse(msg, 'Sisesta rühma nimi.', gName); return; }
      try {
        const { data } = await api('/api/v1/inventory/item-groups', { method: 'POST', body: { name: gName.value.trim(), parent_id: g ? g.id : null } });
        announce(`Rühm ${data.name} loodud`); work.settle(tools); renderItems(body, { sel: data.id });
      } catch (e) { fail(e); }
    });
    tools.append(field(g ? 'Alamrühma nimi' : 'Uue rühma nimi', gName), gAdd);
    if (g && wholeCompany()) {
      const ren = el('button', 'secondary-btn', 'Muuda nime'); ren.type = 'button'; ren.id = 'grp-rename';
      press(ren, 'click', async () => {
        if (!gName.value.trim()) { refuse(msg, 'Kirjuta uus nimi lahtrisse.', gName); return; }
        try { await api(`/api/v1/inventory/item-groups/${g.id}`, { method: 'PUT', body: { name: gName.value.trim(), parent_id: g.parent_id, sort: g.sort, active: g.active } }); work.settle(tools); renderItems(body, { sel: g.id }); }
        catch (e) { fail(e); }
      });
      const arc = el('button', 'secondary-btn', g.active ? 'Arhiveeri rühm' : 'Taasta rühm'); arc.type = 'button'; arc.id = 'grp-archive';
      press(arc, 'click', async () => {
        try { await api(`/api/v1/inventory/item-groups/${g.id}`, { method: 'PUT', body: { name: g.name, parent_id: g.parent_id, sort: g.sort, active: !g.active } }); renderItems(body, { sel: g.id }); }
        catch (e) { fail(e); }
      });
      tools.append(ren, arc);
    }
    // new item straight into the selected group
    const nf = el('form', 'grp-new-item'); nf.noValidate = true;
    const nName = el('input'); nName.id = 'item-new-name'; nName.placeholder = g ? `rühma ${g.name}` : 'nt Jahu';
    const nKind = el('select'); nKind.id = 'item-new-kind';
    nKind.append(...Object.entries(ITEM_KIND_ET).map(([k, v]) => option(k, v)));
    const nUom = el('select'); nUom.id = 'item-new-uom'; nUom.append(option('kg', 'kg'), option('l', 'l'), option('pcs', 'tk'));
    const nGo = el('button', 'primary-btn', 'Lisa kaup'); nGo.type = 'submit'; nGo.id = 'item-new-add';
    nf.append(field('Uue kauba nimi', nName), field('Liik', nKind), field('Ühik', nUom), nGo);
    for (const x of [nName, nKind, nUom]) carry(x);
    press(nf, 'submit', async (ev) => {
      ev.preventDefault();
      if (!nName.value.trim()) { refuse(msg, 'Sisesta kauba nimi.', nName); return; }
      if (g && !g.active) { msg.replaceChildren(stateBox('error', 'Arhiveeritud rühma ei saa kaupa lisada.')); return; }
      try {
        const { data } = await api('/api/v1/inventory/items', { method: 'POST', body: {
          name: nName.value.trim(), kind: nKind.value, uom: nUom.value, ...(g ? { group_id: g.id } : {}) } });
        st.items.push(data); announce(`Kaup ${data.name} lisatud`); nName.value = '';     // the next one is often of the same kind
        await renderItems(body, { sel, added: true, ok: `Lisatud: ${data.name}, kood ${data.sku}.` });
        body.querySelector('#item-new-name')?.focus();
      } catch (e) { fail(e); if (/exist already/.test(e.message)) wrongField(nName); }
    });
    const q = el('input'); q.id = 'item-q'; q.type = 'search'; q.placeholder = 'nimi või kood';
    q.value = keep.q || '';
    const capNote = el('p', 'muted grp-cap'); capNote.id = 'item-cap';
    capNote.textContent = capped ? `Näitan ${ROW_CAP} / ${found.length}. Kirjuta otsingusse ja vajuta Enter või vali kitsam rühm.` : '';
    const table = el('table', 'sales-table grp-items'); if (capped) table.dataset.whole = 'no'; const th = el('thead'); const hr = el('tr');
    const all = el('input'); all.type = 'checkbox'; all.id = 'item-pick-all'; all.className = 'pick-all'; all.setAttribute('aria-label', 'Vali kõik nähtavad');
    const allLabel = el('label', 'grp-pick'); const picks = sel !== 'off' && wholeCompany(); if (picks) allLabel.append(all);
    const h0 = el('th'); h0.append(allLabel); hr.append(h0);
    for (const h of ['Kaup', 'Kood', 'Liik', 'Laos', '']) hr.append(el('th', null, h));
    th.append(hr); const tb = el('tbody');
    for (const r of rows) {
      const tr = el('tr'); tr.dataset.item = r.sku; tr.dataset.words = `${r.name} ${r.sku}`; tr.dataset.name = tr.dataset.words.toLocaleLowerCase('et');
      tr.dataset.group = r.group_id == null ? 'Rühmata' : path(r.group_id);
      const pick = el('input', 'item-pick'); pick.type = 'checkbox'; pick.value = String(r.id); pick.setAttribute('aria-label', `Vali ${r.name}`);
      const lab = el('label', 'grp-pick'); if (picks) lab.append(pick); const c0 = el('td'); c0.append(lab);
      const card = el('button', 'link-btn row-link', r.name); card.type = 'button'; card.setAttribute('aria-label', `Laokaart: ${r.name}`);
      card.addEventListener('click', () => openCard(r.id));
      const c1 = el('td'); if (sel === 'off') c1.textContent = r.name; else c1.append(card);
      tr.append(c0, c1, el('td', null, r.sku), el('td', null, ITEM_KIND_ET[r.kind] || r.kind), el('td', 'num item-left', have.has(r.sku) ? formatQty(have.get(r.sku), r.uom) : `– ${UOM_ET[r.uom]}`));
      const edit = el('button', 'secondary-btn item-edit-open', 'Muuda'); edit.type = 'button'; edit.setAttribute('aria-label', `Muuda: ${r.name}`);
      edit.addEventListener('click', () => {
        const now = pane.querySelector('#item-edit');
        if (now && work.in(now)) { refuse(msg, 'Pooleli muudatus on salvestamata. Salvesta see või vajuta „Loobu“.', now.querySelector('input')); return; }
        msg.replaceChildren(); now?.remove();
        const form = itemForm(r, groups, (id) => path(id), (ok) => renderItems(body, { sel: st.itemGroup, q: q.value.trim(), ok, saved: true }));
        msg.before(form); const name = form.querySelector('#item-edit-name'); name.focus(); name.select();
      });
      const back = el('button', 'secondary-btn item-back', 'Võta kasutusse'); back.type = 'button'; back.setAttribute('aria-label', `Võta kasutusse: ${r.name}`);
      press(back, 'click', async () => {
        msg.replaceChildren();
        try {
          const { data } = await setUse(r, true);
          await renderItems(body, { sel, q: q.value.trim(), ok: `Kasutusel: ${data.name}, ${r.group_id && !data.group_id ? 'rühmata, sest vana rühm on arhiivis' : path(data.group_id)}.` });
        } catch (e) { fail(e); }
      });
      const use = el('button', 'secondary-btn item-use-open', 'Kus kasutatakse'); use.type = 'button'; use.setAttribute('aria-label', `Kus kasutatakse: ${r.name}`);
      use.addEventListener('click', () => {
        if (work.in(body)) { refuse(msg, 'Pooleli muudatus on salvestamata. Salvesta see või vajuta „Loobu“.'); return; }
        renderUse(body, r, () => renderItems(body, { sel, q: keep.q }));
      });
      const c6 = el('td', 'item-acts'); if (sel !== 'off') c6.append(use); if (wholeCompany()) c6.append(sel === 'off' ? back : edit); tr.append(c6);
      tb.append(tr);
    }
    if (!rows.length) { const tr = el('tr'); const c = el('td', 'muted', sel === 'off' ? 'Kõik kaubad on kasutusel.' : 'Selles rühmas kaupu pole.'); c.colSpan = 6; tr.append(c); tb.append(tr); }
    table.dataset.tree = '1'; const list = rowsOf(table, th, tb);
    q.addEventListener('keydown', (ev) => {      // Enter: ask the server (the whole catalogue, not only the drawn rows)
      if (ev.key === 'Enter') { ev.preventDefault(); renderItems(body, { sel, q: q.value.trim() }); }
    });
    q.addEventListener('input', () => {
      if (capped) return;                          // only part is drawn: filtering it would mislead
      if (list) { list.find(q.value); return; }
      const s = q.value.trim().toLocaleLowerCase('et');
      for (const tr of tb.querySelectorAll('tr[data-item]')) tr.hidden = s !== '' && !tr.dataset.name.includes(s);
    });
    const mover = groupMover({ el, field, stateBox, errText, table, one: 'kaup', many: 'kaupa', path,
      targets: groups.filter((x) => x.active).map((x) => [x.id, x.path]),
      keeps: 'Muutub ainult rühm. Laoseis, väärtus ja kood jäävad samaks.',
      send: async (ids, group, preview) => (await api('/api/v1/inventory/items/regroup', { method: 'POST', body: { item_ids: ids, group_id: group, preview } })).data.changes,
      done: async (ok) => { announce(ok); await renderItems(body, { sel, q: q.value.trim(), ok }); } });
    if (keep.ok) msg.append(stateBox('ok', keep.ok));
    table.dataset.noDraft = '';                                             // ticks are not typing
    for (const x of [tools, nf]) x.hidden = sel === 'off';        // what is typed there stays
    pane.append(nf, ...(editing ? [editing] : []), msg, field('Otsing', q), capNote, ...(picks ? [mover] : []), table);
    const left = el('div', 'grp-left'); left.append(tree, tools);       // a group is made beside the groups
    wrap.append(left, pane);
    body.append(wrap);
    if (wholeCompany()) body.append(goodsFile.box(async () => { await loadMasters(); await renderItems(body, { sel }); }));
  }

  async function setUse(r, active) {
    const answer = await api(`/api/v1/inventory/items/${r.id}/in-use`, { method: 'PUT', body: { active } });
    st.items = st.items.map((x) => (x.id === r.id ? { ...x, active: answer.data.active, group_id: answer.data.group_id } : x));
    return answer;
  }

  /** Correct goods that exist. The unit is shown and locked: stock and recipes are counted in it. */
  function itemForm(r, groups, path, done) {
    const f = el('form', 'inv-form item-edit'); f.id = 'item-edit'; f.noValidate = true;
    const name = el('input'); name.id = 'item-edit-name'; name.maxLength = 200; name.value = r.name;
    const sku = el('input'); sku.id = 'item-edit-sku'; sku.maxLength = 64; sku.autocomplete = 'off'; sku.value = r.sku;
    const kind = el('select'); kind.id = 'item-edit-kind';
    kind.append(...Object.entries(ITEM_KIND_ET).map(([k, v]) => option(k, v, k === r.kind)));
    const grp = el('select'); grp.id = 'item-edit-group';
    grp.append(option('', '– rühmata –'), ...groups.filter((x) => x.active || x.id === r.group_id)
      .map((x) => option(x.id, x.active ? x.path : `${x.path} – arhiivis`, x.id === r.group_id)));
    const out = el('button', 'secondary-btn', 'Võta kasutusest'); out.type = 'button'; out.id = 'item-edit-out';
    press(out, 'click', async () => {
      const err = f.querySelector('#item-edit-err'); err.textContent = '';
      if (work.in(f)) { err.textContent = 'Salvesta enne muudatus või vajuta „Loobu“.'; return; }
      try {
        const { data } = await setUse(r, false);
        const ok = `Kasutusest väljas: ${data.name}. Tagasi saab selle vaatest „Kasutusest väljas“.`; announce(ok); await done(ok);
      } catch (e) { err.textContent = errText(e); }
    });
    return editForm(f, { title: `Muuda kaupa: ${r.name}`, extra: out, fields: [['Nimi', name], ['Kood', sku], ['Liik', kind], ['Lao rühm', grp]],
      note: `Ühik ${UOM_ET[r.uom]} jääb: laoseis ja retseptid on selles arvestatud. Uus nimi on ka vanadel dokumentidel; kogused, hinnad ja omahind ei muutu.`,
      id: 'item-edit', done, save: async () => {
        if (!name.value.trim()) throw wrong('Sisesta kauba nimi.', name);
        if (!sku.value.trim()) throw wrong('Sisesta kauba kood.', sku);
        const pick = (x) => ({ sku: x.sku, name: x.name, kind: x.kind, group_id: x.group_id ?? null });
        const { data } = await api(`/api/v1/inventory/items/${r.id}`, { method: 'PUT', body: { was: pick(r),
          sku: sku.value.trim(), name: name.value.trim(), kind: kind.value, group_id: grp.value ? Number(grp.value) : null } });
        st.items = st.items.map((x) => (x.id === data.id ? { ...x, ...data } : x));
        return `Salvestatud: ${data.name}, kood ${data.sku}, ${path(data.group_id)}.`;
      },
      field: (e) => (/goods with this name/.test(e.message) ? name : /this SKU exists/.test(e.message) ? sku : /sold directly|batch recipe/.test(e.message) ? kind : /archived|group/.test(e.message) ? grp : null) });
  }

  /** The frame of a short correction form: Enter goes on and saves, a refusal stands at its field. */
  function editForm(f, { title, fields, note, id, save, done, field: at, extra = null }) {
    const err = el('div', 'dialog-error'); err.id = `${id}-err`; err.setAttribute('role', 'alert');
    const go = el('button', 'primary-btn', 'Salvesta'); go.type = 'submit'; go.id = `${id}-save`;
    const off = el('button', 'secondary-btn', 'Loobu'); off.type = 'button'; off.id = `${id}-cancel`;
    off.addEventListener('click', () => { work.settle(f); f.remove(); });
    const grid = el('div', 'inv-grid'); grid.append(...fields.map(([label, input]) => field(label, input)));
    const acts = el('div', 'edit-actions'); acts.append(go, off, ...(extra ? [extra] : []));
    f.append(el('div', 'section-label', title), grid, err, el('p', 'muted', note), acts);
    f.addEventListener('input', () => { err.textContent = ''; });
    press(f, 'submit', async (ev) => {
      ev.preventDefault(); err.textContent = '';
      try { const ok = await save(); work.settle(f); announce(ok); await done(ok); }
      catch (e) { err.textContent = errText(e); const x = e.input || at(e); if (x) wrongField(x); }
    });
    return f;
  }

  // ---------------------------------------------------------------- suppliers

  /** A code made of the name; the server guards the name itself. A renamed supplier may still hold the plain one. */
  function freeCode(name) {
    const base = slug(name); const used = new Set(st.suppliers.map((x) => x.code.toLowerCase()));
    let code = base; for (let n = 2; used.has(code.toLowerCase()); n += 1) code = `${base}-${n}`;
    return code;
  }

  async function renderSuppliers(body, ok = '') {
    const gen = ++docsGen;
    try { st.suppliers = (await api('/api/v1/inventory/suppliers')).data; }
    catch (e) { if (gen === docsGen) body.replaceChildren(stateBox('error', errText(e))); return; }
    if (gen !== docsGen || !body.isConnected) return;
    const back = el('button', 'secondary-btn inv-add', '← Kõik arved'); back.type = 'button'; back.id = 'sup-back';
    const undone = () => {
      const now = body.querySelector('#sup-edit'); if (!now || !work.in(now)) return false;
      refuse(msg, 'Pooleli muudatus on salvestamata. Salvesta see või vajuta „Loobu“.', now.querySelector('input')); return true;
    };
    back.addEventListener('click', () => { if (!undone()) renderInvoices(body); });
    const head = el('div', 'inv-head'); head.append(el('div', 'section-label', 'Tarnijad'), back);
    const msg = el('div'); msg.id = 'sup-msg'; msg.setAttribute('role', 'status'); if (ok) msg.append(stateBox('ok', ok));
    const tb = el('tbody');
    const q = el('input'); q.id = 'sup-q'; q.type = 'search'; q.placeholder = 'nimi või kood';
    q.addEventListener('input', () => {
      const s = q.value.trim().toLocaleLowerCase('et');
      for (const tr of tb.children) tr.hidden = s !== '' && !tr.dataset.name.includes(s);
    });
    for (const r of st.suppliers) {
      const tr = el('tr'); tr.dataset.supplier = r.code; tr.dataset.name = `${r.name} ${r.code}`.toLocaleLowerCase('et');
      const edit = el('button', 'secondary-btn sup-edit-open', 'Muuda'); edit.type = 'button'; edit.setAttribute('aria-label', `Muuda: ${r.name}`);
      edit.addEventListener('click', () => {
        if (undone()) return;
        msg.replaceChildren(); body.querySelector('#sup-edit')?.remove();
        const form = supplierForm(r, (text) => renderSuppliers(body, text)); msg.before(form);
        const name = form.querySelector('#sup-edit-name'); name.focus(); name.select();
      });
      const c = el('td'); if (wholeCompany()) c.append(edit); tr.append(el('td', null, r.name), el('td', null, r.code), c); tb.append(tr);
    }
    const table = el('table', 'sales-table sup-list'); const th = el('thead'); const hr = el('tr');
    for (const h of ['Tarnija', 'Kood', '']) hr.append(el('th', null, h));
    th.append(hr); rowsOf(table, th, tb);
    body.replaceChildren(head, el('p', 'muted', 'Uue tarnija saab lisada ostuarvet või saatelehte sisestades.'), msg, ...(st.suppliers.length ? [field('Otsi tarnijat', q), table] : [el('p', 'muted-p', 'Tarnijaid veel pole.')]));
  }

  /** What the suppliers owe back (goods sent back, goods that never came), and the credit notes that settled it.
   * The accountant has the paper in hand: ticks what it is for, the amounts stand there already. */
  async function renderCredits(body, ok = '') {
    const gen = ++docsGen; let owed; let notes;
    try {
      [{ data: owed }, { data: notes }, { data: st.suppliers }] = await Promise.all(
        ['credits/owed', 'credits', 'suppliers'].map((x) => api(`/api/v1/inventory/${x}`)));
    } catch (e) { if (gen === docsGen) body.replaceChildren(stateBox('error', errText(e))); return; }
    if (gen !== docsGen || !body.isConnected) return;
    const nameOf = (id) => st.suppliers.find((x) => x.id === id)?.name || '?';
    const back = el('button', 'secondary-btn inv-add', '← Kõik arved'); back.type = 'button'; back.id = 'cr-back';
    back.addEventListener('click', () => renderInvoices(body));
    const head = el('div', 'inv-head'); head.append(el('div', 'section-label', 'Tarnija võlgneb'), back);
    const said_ = el('div'); said_.id = 'cr-said'; said_.setAttribute('role', 'status'); if (ok) said_.append(stateBox('ok', ok));
    body.replaceChildren(head, el('p', 'muted', 'Tagastatud kaup ja kaup, mis oli arvel, aga ei tulnud. Kui tarnija saadab kreeditarve, linnuta, mille kohta see on. Hilisem allahindlus muudab kauba omahinda, kogused jäävad samaks.'), said_);
    if (!owed.length) body.append(el('p', 'muted-p', 'Ükski tarnija ei võlgne midagi.'));
    if (st.suppliers.length) body.append(creditForm(body, owed, nameOf));
    if (!notes.length) return;
    const table = el('table', 'sales-table cr-list'); const tb = el('tbody'); const th = el('thead'); const hr = el('tr');
    for (const h of ['Tarnija', 'Kreeditarve', 'Kuupäev', 'Mille eest', 'Krediteeriti', 'Vahe', '']) hr.append(el('th', null, h));
    th.append(hr);
    for (const c of notes) {
      const tr = el('tr'); tr.dataset.credit = c.credit_no; const td = el('td'); const less = c.net_cents - c.owed_cents;
      if (c.cancelled) td.append(el('span', 'muted', 'Tühistatud'));
      else {
        const undo = el('button', 'secondary-btn cr-undo', 'Tühista'); undo.type = 'button'; undo.setAttribute('aria-label', `Tühista kreeditarve ${c.credit_no}`);
        press(undo, 'click', async () => {
          if (!window.confirm(`Tühistada kreeditarve ${c.credit_no}? Tarnija võlg tuleb tagasi; kirje jääb alles.`)) return;
          undo.disabled = true;
          try { await api(`/api/v1/inventory/credits/${c.id}/cancel`, { method: 'POST' }); await renderCredits(body, `Kreeditarve ${c.credit_no} on tühistatud.`); }
          catch (e) { undo.disabled = false; td.append(stateBox('error', errText(e))); }
        });
        td.append(undo);
      }
      tr.append(el('td', null, nameOf(c.supplier_id)), el('td', null, c.credit_no), el('td', null, dayOf(c.credit_date)),
        el('td', null, c.lines.map((l) => owedText(l)).join('; ') + wentText(c)), el('td', 'num', formatEuro(c.net_cents)),
        el('td', 'num', less ? formatEuro(less) : '—'), td);
      tb.append(tr);
    }
    rowsOf(table, th, tb); body.append(el('div', 'section-label', 'Kreeditarved'), table);
  }

  const OWED_ET = { return: 'tagastatud', claim: 'puudu', discount: 'allahindlus' };
  const owedText = (x) => `${x.name}${x.qty_micro ? ` ${formatQty(x.qty_micro, x.uom)}` : ''} (${OWED_ET[x.kind]}, ${x.doc_no})`;
  // Where a discount went: the goods still here, the goods already sold, what could not be followed.
  const wentText = (c) => {
    const p = !c.cancelled && c.placed; if (!p) return '';
    const parts = [['laos olev kaup', p.stock_cents], ['müüdud kaup', p.cogs_cents], ['selgitamata', p.open_cents]].filter((x) => x[1]);
    return parts.length ? `. Omahind: ${parts.map(([t, v]) => `${t} ${formatEuro(v)}`).join(', ')}` : '';
  };

  function creditForm(body, owed, nameOf) {
    const f = el('form', 'inv-form cr-form'); f.id = 'cr-form'; f.noValidate = true;
    const sup = el('select'); sup.id = 'cr-supplier';
    const owes = new Set(owed.map((x) => x.supplier_id));
    const ids = st.suppliers.map((x) => x.id).sort((a, b) => owes.has(b) - owes.has(a) || nameOf(a).localeCompare(nameOf(b), 'et'));
    const sum = (rows) => rows.reduce((a, x) => a + x.net_cents, 0);
    for (const id of ids) sup.append(option(id, owes.has(id) ? `${nameOf(id)}: ${formatEuro(sum(owed.filter((x) => x.supplier_id === id)))}` : nameOf(id)));
    const no = el('input'); no.id = 'cr-no'; no.maxLength = 64; no.autocomplete = 'off';
    const day = el('input'); day.id = 'cr-date'; day.type = 'date'; day.value = today();
    const list = el('div', 'cr-things'); const total = el('p', 'cr-total'); total.id = 'cr-total'; total.setAttribute('role', 'status');
    const msg = el('div', 'dialog-error'); msg.setAttribute('role', 'alert');
    const save = el('button', 'primary-btn', 'Salvesta kreeditarve'); save.type = 'submit'; save.id = 'cr-save';
    const more = el('button', 'secondary-btn inv-add', '+ Hilisem allahindlus'); more.type = 'button'; more.id = 'cr-discount';
    const rows = () => [...list.children].filter((r) => r.classList.contains('cr-off') || r.querySelector('input[type="checkbox"]')?.checked);
    const addUp = () => {
      const all = rows().map((r) => parseEuroInput(r.querySelector('.cr-net').value));
      total.textContent = !all.length ? 'Linnuta, mille kohta kreeditarve on, või lisa allahindlus.' : all.some((x) => x === null) ? 'Kokku km-ta —'
        : `Kokku km-ta ${formatEuro(all.reduce((a, x) => a + x, 0))}`;
    };
    const draw = () => {
      const mine = owed.filter((x) => x.supplier_id === Number(sup.value));
      list.replaceChildren(...mine.map((x) => {
        const r = el('div', 'cr-thing'); r.dataset.source = x.source;
        const t = el('input'); t.type = 'checkbox'; t.checked = mine.length === 1;
        const lab = el('label', 'cr-pick'); lab.append(t, el('span', null, `${owedText(x)} · ${dayOf(x.date)}${x.kind === 'return' ? ` · leht ${x.paper}` : ''}`));
        const net = el('input', 'cr-net'); net.inputMode = 'decimal'; net.autocomplete = 'off'; net.value = euroInput(x.net_cents);
        net.setAttribute('aria-label', `Krediteeriti km-ta €: ${x.name}`); net.disabled = !t.checked;
        t.addEventListener('change', () => { net.disabled = !t.checked; msg.textContent = ''; addUp(); });
        net.addEventListener('input', () => { msg.textContent = ''; addUp(); });
        r.append(lab, cell('net', 'Summa km-ta €', net)); return r;
      })); addUp();
    };
    /** A price put down after the invoice: which invoice, which goods (or all), how much. */
    const discount = async () => {
      const id = sup.value; more.disabled = true; let docs;
      try { ({ data: docs } = await api(`/api/v1/inventory/credits/discountable?supplier_id=${id}`)); }
      catch (e) { msg.textContent = errText(e); return; }
      finally { more.disabled = false; }
      if (id !== sup.value || !f.isConnected) return;
      if (!docs.length) { msg.textContent = 'Sellel tarnijal pole kinnitatud arvet, mille hinda alandada.'; return; }
      msg.textContent = '';
      const r = el('div', 'cr-thing cr-off'); const doc = el('select', 'cr-doc'); const item = el('select', 'cr-item');
      for (const d of docs) doc.append(option(d.document_id, `${d.doc_no} · ${dayOf(d.date)}`));
      const net = el('input', 'cr-net'); net.inputMode = 'decimal'; net.autocomplete = 'off'; net.setAttribute('aria-label', 'Allahindlus km-ta €');
      const say = () => { r.dataset.source = `discount:${doc.value}${item.value ? `:${item.value}` : ''}`; msg.textContent = ''; };
      const goods = () => {
        const d = docs.find((x) => x.document_id === doc.value);
        item.replaceChildren(option('', `Kogu arve: ${formatEuro(d.left_cents)}`),
          ...d.lines.filter((x) => x.left_cents > 0).map((x) => option(x.item_id, `${x.name}: ${formatEuro(x.left_cents)}`))); say();
      };
      doc.addEventListener('change', goods); item.addEventListener('change', say); goods();
      net.addEventListener('input', () => { msg.textContent = ''; addUp(); });
      const drop = el('button', 'secondary-btn', 'Eemalda'); drop.type = 'button'; drop.setAttribute('aria-label', 'Eemalda allahindlus');
      drop.addEventListener('click', () => { r.remove(); addUp(); more.focus(); });
      r.append(cell('doc', 'Arve', doc), cell('item', 'Kaup', item), cell('net', 'Allahindlus km-ta €', net), drop);
      list.append(r); addUp(); doc.focus();
    };
    more.addEventListener('click', discount);
    sup.addEventListener('change', () => { msg.textContent = ''; draw(); });
    draw();
    const grid = el('div', 'inv-grid'); grid.append(field('Tarnija', sup), field('Kreeditarve number', no), field('Kuupäev', day));
    f.append(grid, list, more, total, msg, save);
    press(f, 'submit', async (ev) => {
      ev.preventDefault(); msg.textContent = ''; save.disabled = true;
      try {
        const picked = rows();
        if (!no.value.trim()) throw wrong('Sisesta kreeditarve number.', no);
        if (!day.value) throw wrong('Vali kreeditarve kuupäev.', day);
        if (!picked.length) throw wrong('Linnuta vähemalt üks asi, mille kohta kreeditarve on, või lisa allahindlus.', list.querySelector('input') || more);
        const lines = picked.map((r) => {
          const net = r.querySelector('.cr-net'); const cents = parseEuroInput(net.value);
          if (!cents) throw wrong('Sisesta summa, mis on kreeditarvel (nt 8,00).', net);
          return { source: r.dataset.source, net_cents: cents };
        });
        await api('/api/v1/inventory/credits', { method: 'POST',
          body: { supplier_id: Number(sup.value), credit_no: no.value.trim(), credit_date: day.value, lines } });
        await renderCredits(body, `Kreeditarve ${no.value.trim()} on salvestatud.`);
      } catch (e) { save.disabled = false; refuse(msg, errText(e), e.input || (/number of the supplier/.test(e.message) ? no : null)); }
    });
    return f;
  }

  function supplierForm(r, done) {
    const f = el('form', 'inv-form sup-edit'); f.id = 'sup-edit'; f.noValidate = true;
    const name = el('input'); name.id = 'sup-edit-name'; name.maxLength = 200; name.value = r.name;
    const code = el('input'); code.id = 'sup-edit-code'; code.maxLength = 32; code.autocomplete = 'off'; code.value = r.code;
    return editForm(f, { title: `Muuda tarnijat: ${r.name}`, fields: [['Nimi', name], ['Kood', code]], id: 'sup-edit', done,
      note: 'Uus nimi on ka vanadel arvetel; arvete numbrid ja summad ei muutu.',
      save: async () => {
        if (!name.value.trim()) throw wrong('Sisesta tarnija nimi.', name);
        if (!code.value.trim()) throw wrong('Sisesta tarnija kood.', code);
        const { data } = await api(`/api/v1/inventory/suppliers/${r.id}`, { method: 'PUT',
          body: { was: { code: r.code, name: r.name }, code: code.value.trim(), name: name.value.trim() } });
        return `Salvestatud: ${data.name}.`;
      },
      field: (e) => (/with this name/.test(e.message) ? name : /with this code/.test(e.message) ? code : null) });
  }

  // ---------------------------------------------------------------- invoices

  let docsGen = 0;                                 // a slow list never lands on the page opened after it
  const LISTED = 200;                              // inventory.LISTED: the server sends no more at once
  async function renderInvoices(body, openCheck, cancelled = false, find = st.find) {
    st.find = { q: find.q, from: find.from, to: find.to };      // looked for: still so after a return or a posting
    const gen = ++docsGen; body.replaceChildren();
    const head = el('div', 'inv-head');
    const add = el('button', 'primary-btn inv-add', 'Uus ostuarve'); add.type = 'button'; add.id = 'new-invoice';
    add.addEventListener('click', () => renderInvoiceForm(body));
    const addNote = el('button', 'secondary-btn inv-add', 'Uus saateleht'); addNote.type = 'button'; addNote.id = 'new-note';
    addNote.addEventListener('click', () => renderInvoiceForm(body, null, { type: 'delivery_note' }));
    const canReceive = ownWarehouses().length > 0;
    add.disabled = addNote.disabled = !canReceive;
    head.append(el('div', 'section-label', 'Ostuarved ja saatelehed'), add, addNote);
    if (!canReceive) head.append(el('span', 'muted', 'Sul pole kauba vastuvõtuks ühtegi lubatud ladu.'));
    body.append(head, el('p', 'muted', 'Kaup võetakse lattu ostuarve või saatelehe alusel. Mustand ei muuda laoseisu; „Kinnita“ võtab kauba lattu. Kui arve tuleb hiljem, lisa see saatelehele – kaup teist korda lattu ei lähe.'));
    const sups = el('button', 'secondary-btn inv-add', 'Tarnijad'); sups.type = 'button'; sups.id = 'inv-suppliers';
    sups.addEventListener('click', () => renderSuppliers(body));
    // old papers: by number, supplier, goods and date. Looking for something is not unsaved work.
    const ff = el('form', 'inv-find'); ff.noValidate = true; ff.dataset.noDraft = ''; ff.setAttribute('role', 'search');
    const fq = el('input'); fq.id = 'inv-find-q'; fq.type = 'search'; fq.maxLength = 100; fq.placeholder = 'number, tarnija või kaup'; fq.value = find.q || '';
    const from = el('input'); from.id = 'inv-find-from'; from.type = 'date'; from.value = find.from || '';
    const to = el('input'); to.id = 'inv-find-to'; to.type = 'date'; to.value = find.to || '';
    const fgo = el('button', 'secondary-btn', 'Otsi'); fgo.type = 'submit'; fgo.id = 'inv-find-go';
    ff.append(field('Otsi dokumenti', fq), field('Alates', from), field('Kuni', to), fgo);
    const looking = Boolean(find.q || find.from || find.to);
    if (looking) {
      const all = el('button', 'secondary-btn', 'Näita kõiki'); all.type = 'button'; all.id = 'inv-find-clear';
      all.addEventListener('click', () => renderInvoices(body, null, cancelled, {})); ff.append(all);
    }
    const fmsg = el('div'); fmsg.id = 'inv-find-msg'; fmsg.setAttribute('role', 'status');
    ff.addEventListener('submit', (ev) => {
      ev.preventDefault();
      if (from.value && to.value && from.value > to.value) { refuse(fmsg, 'Alguskuupäev on lõpust hilisem.', from); return; }
      renderInvoices(body, null, cancelled, { q: fq.value.trim(), from: from.value, to: to.value, again: true });
    });
    const owes = el('button', 'secondary-btn inv-add', 'Tarnija võlgneb'); owes.type = 'button'; owes.id = 'inv-credits';
    owes.addEventListener('click', () => renderCredits(body));
    api('/api/v1/inventory/credits/owed').then(({ data }) => {
      if (data.length) owes.textContent = `Tarnija võlgneb ${formatEuro(data.reduce((a, x) => a + x.net_cents, 0))}`;
    }).catch(() => {});                                // the list itself says what went wrong
    head.append(sups, owes); body.append(ff, fmsg);
    if (find.again) fq.focus();
    const ask = new URLSearchParams(Object.entries({ status: cancelled ? 'cancelled' : '', q: find.q, date_from: find.from, date_to: find.to }).filter(([, v]) => v));
    let docs;
    try { docs = (await api(`/api/v1/inventory/documents${ask.size ? `?${ask}` : ''}`)).data; }
    catch (e) { if (gen === docsGen) fmsg.replaceChildren(stateBox('error', errText(e))); return; }
    if (gen !== docsGen || !body.isConnected) return;
    const other = el('button', 'secondary-btn', cancelled ? '← Kõik arved' : 'Kustutatud mustandid'); other.type = 'button'; other.id = 'inv-cancelled';
    other.addEventListener('click', () => renderInvoices(body, null, !cancelled));
    head.append(other);
    if (docs.length >= LISTED) fmsg.append(el('p', 'muted', `Näitan ${LISTED} viimast. Vanema leiad otsinguga.`));
    if (!docs.length) { body.append(el('p', 'muted-p', looking ? 'Selliseid dokumente ei leitud.' : cancelled ? 'Kustutatud mustandeid pole.' : 'Arveid veel pole.')); return; }
    const table = el('table', 'sales-table inv-docs'); const tb = el('tbody');
    const hr = el('tr'); for (const h of ['Tarnija', 'Nr', 'Kuupäev', 'Summa km-ta', 'Kaubad km-ga', 'Olek', '']) hr.append(el('th', null, h));
    const th = el('thead'); th.append(hr);
    for (const d of docs) {
      const tr = el('tr'); tr.dataset.doc = d.doc_no;
      const sup = st.suppliers.find((x) => x.id === d.supplier_id);
      const td = el('td');
      const extra = [];
      const allChecked = !d.review || d.checked === d.lines.length;
      if (d.status === 'draft' && d.review && !d.source_restricted) {   // S2: what arrived is checked line by line first
        const chk = el('button', 'secondary-btn inv-check', `Kontrolli kaupa (${d.checked}/${d.lines.length})`); chk.type = 'button';
        chk.addEventListener('click', () => {
          const open = tb.querySelector(`tr.inv-check-row[data-doc="${CSS.escape(d.doc_no)}"]`);
          if (open) { open.remove(); return; }
          tr.after(checkRow(d, body));
        });
        td.append(chk);
        if (openCheck === d.id) extra.push(checkRow(d, body));
      }
      if (d.status === 'draft' && !d.source_restricted) {
        const post = el('button', 'secondary-btn inv-post', d.matches_document_id ? 'Kinnita arve' : 'Kinnita ja võta lattu'); post.type = 'button';
        post.disabled = !allChecked;
        if (!allChecked) post.title = 'Kontrolli enne iga rida';
        press(post, 'click', async () => {
          const book = async (body_) => { await api(`/api/v1/inventory/documents/${d.id}/post`, { method: 'POST', ...(body_ ? { body: body_ } : {}) }); announce(`${d.doc_type === 'invoice' ? 'Arve' : 'Saateleht'} ${d.doc_no} kinnitatud`); renderInvoices(body); };
          post.disabled = true; td.querySelector('.inv-came')?.remove();
          try { await book(); } catch (e) {
            post.disabled = false;
            if (!(e instanceof ApiError && e.code === 'counted_since')) { td.append(stateBox('error', errText(e))); return; }
            try { td.append(cameWhen((await api(`/api/v1/inventory/documents/${d.id}/counted-since`)).data, book)); } catch (e2) { td.append(stateBox('error', errText(e2))); }
          }
        });
        const edit = el('button', 'secondary-btn inv-edit', 'Muuda'); edit.type = 'button';
        press(edit, 'click', async () => {
          edit.disabled = true;
          try { await renderInvoiceForm(body, d, { type: d.doc_type }); } catch (e) { edit.disabled = false; td.append(stateBox('error', errText(e))); }
        });
        const drop = el('button', 'secondary-btn inv-cancel', 'Kustuta mustand'); drop.type = 'button';
        press(drop, 'click', async () => {
          if (!window.confirm(`Kustutada mustand ${d.doc_no}? Laoseis ei muutu. Kirje jääb kustutatud mustandite alla.`)) return;
          drop.disabled = true;
          try { await api(`/api/v1/inventory/documents/${d.id}/cancel`, { method: 'POST' }); announce(`Mustand ${d.doc_no} kustutatud`); renderInvoices(body); } catch (e) { drop.disabled = false; td.append(stateBox('error', errText(e))); }
        });
        const acts = el('div', 'inv-draft-actions'); acts.append(post, edit, drop); td.append(acts);
      }
      if (d.source_restricted) td.append(el('p', 'muted', 'Algne saateleht on teise lao õigustes. Selle dokumendi toimingud teeb kontori üldõigusega kasutaja.'));
      else td.append(documentMovements(d));
      if (d.review && d.status === 'posted') {          // the claim: what the supplier owes back
        const diffs = d.lines.filter((l) => l.difference && (l.difference.qty_micro || l.difference.net_cents));
        if (diffs.length) {
          const cr = el('tr', 'inv-claim'); cr.dataset.doc = d.doc_no;
          const c = el('td', null, `Pretensioon: ${diffs.map((l) => `${item(l.item_id)?.name || l.item_id} ${
            formatQty(l.difference.qty_micro, item(l.item_id)?.uom)} (${CHECK_ET[l.check.status]}${l.check.note ? `: ${l.check.note}` : ''})`).join('; ')} · kokku ${
            formatEuro(diffs.reduce((a, l) => a + l.difference.net_cents, 0))}`);
          c.colSpan = 7; cr.append(c); extra.push(cr);
        }
      }
      if (d.status === 'posted' && !d.source_restricted && !(d.doc_type === 'invoice' && d.matches_document_id)) {
        const back = el('button', 'secondary-btn inv-return', 'Tagasta tarnijale'); back.type = 'button';
        back.addEventListener('click', () => {
          const open = tb.querySelector(`tr.inv-return-row[data-doc="${CSS.escape(d.doc_no)}"]`);
          if (open) { open.remove(); return; }
          const row = returnRow(d, body); tr.after(row); row.scrollIntoView({ block: 'nearest' });       // with its button, also low in the list
        });
        td.append(back);
      }
      if (d.status === 'posted' && d.doc_type === 'delivery_note' && !d.linked_no && !d.linked_restricted) {
        const inv = el('button', 'secondary-btn inv-from-note', 'Lisa arve'); inv.type = 'button';
        press(inv, 'click', async () => {
          inv.disabled = true;
          try { await renderInvoiceForm(body, null, { type: 'invoice', note: d }); } catch (e) { inv.disabled = false; td.append(stateBox('error', errText(e))); }
        });
        td.append(inv);
      }
      for (const r of d.returns || []) {
        const rr = el('tr', 'inv-returned'); rr.dataset.doc = d.doc_no; rr.dataset.return = r.return_no;
        const c = el('td', 'muted', `↩ Tagastus ${r.return_no} (${dayOf(r.business_date)}): ${r.name} ${formatQty(r.qty_micro, r.uom)}, laost välja ${formatEuro(r.value_cents)}`);
        c.colSpan = 7; rr.append(c); extra.push(rr);
      }
      tr.append(el('td', null, sup ? sup.name : '?'), numberCell(d), el('td', null, dayOf(d.doc_date)),
        netCell(d), el('td', 'num', formatEuro(d.gross_cents)),
        el('td', null, ({ draft: 'Mustand', cancelled: 'Kustutatud' }[d.status] || 'Kinnitatud') + (d.review && d.status === 'draft' ? ` · kontrollitud ${d.checked}/${d.lines.length}` : '')), td);
      tb.append(tr, ...extra);
    }
    rowsOf(table, th, tb); body.append(table);
  }

  /** What the paper says before VAT: the goods and the freight, as the form added them up. */
  function netCell(d) {
    const td = el('td', 'num', formatEuro(d.net_cents + d.freight_cents));
    if (d.freight_cents) td.append(el('div', 'muted inv-freight-in', `sh transport ${formatEuro(d.freight_cents)}`));
    return td;
  }

  /** The number, what kind of paper it is, and the paper it belongs with. */
  function numberCell(d) {
    const td = el('td', null, d.doc_no);
    if (d.doc_type === 'delivery_note') td.append(el('div', 'muted inv-kind', d.linked_restricted ? 'saateleht · seotud arve teise lao õigustes' :
      d.linked_no ? `saateleht · arve ${d.linked_no}` : 'saateleht · arve puudub'));
    else if (d.source_restricted) td.append(el('div', 'muted inv-kind', 'arve · saateleht teise lao õigustes'));
    else if (d.matches_document_id) td.append(el('div', 'muted inv-kind', `arve ${(d.matches_document_ids || []).length > 1 ? 'saatelehtedele' : 'saatelehele'} ${d.linked_no || ''}`.trim()));
    return td;
  }

  function documentMovements(d) {
    return stockEntriesDetails({
      css: 'purchase-stock-movements', path: `/api/v1/inventory/documents/${encodeURIComponent(d.id)}/stock-entries` +
        (d.doc_type === 'invoice' && d.matches_document_id ? '?include_cost_evidence=true' : ''),
      empty: d.status === 'draft' ? 'Mustandil pole laokandeid.' : 'Sellel dokumendil pole seotud laokandeid.',
    });
  }

  function stockEntriesDetails({ css, path, empty, recipeVersion, showCogs = true }) {
    const details = el('details', css);
    details.append(el('summary', null, 'Laokanded'));
    const output = el('div'); output.setAttribute('aria-live', 'polite'); details.append(output);
    let generation = 0;
    details.addEventListener('toggle', async () => {
      const current = ++generation;
      if (!details.open) return;
      output.replaceChildren(el('p', 'muted', 'Laadin laokandeid…'));
      try {
        const { data } = await api(path);
        if (current !== generation || !details.isConnected) return;
        const moves = Array.isArray(data) ? data : data.movements;
        output.replaceChildren();
        if (data.cost_evidence && data.cost_evidence.status !== 'not_applicable') {
          output.append(purchaseCostEvidence(data.cost_evidence));
        }
        if (!moves.length) {
          output.append(el('p', 'muted', empty));
          return;
        }
        if (recipeVersion != null) output.append(el('p', 'muted', `Kasutatud retsepti versioon: ${recipeVersion}`));
        output.append(stockEntriesList(moves, showCogs));
      } catch (e) {
        if (current !== generation || !details.isConnected) return;
        output.replaceChildren(stateBox('error', e.status === 403
          ? 'Selle lao laokannete vaatamiseks pole õigust.'
          : `Laokandeid ei saanud laadida. Sulge ja ava uuesti. ${errText(e)}`));
      }
    });
    return details;
  }

  function purchaseCostEvidence(evidence) {
    const box = el('div', 'purchase-cost-evidence');
    box.append(el('strong', null, 'Hinnavahe kontroll'));
    if (evidence.status === 'pending') {
      box.append(el('p', 'muted', 'Ostuarve on kinnitamata. Hinnavahet ei ole laos kajastatud.'));
    } else if (evidence.status === 'held') {
      const reasons = {
        source_document: 'Algne saateleht ei ole tõendatud.',
        duplicate_link: 'Saatelehega on seotud mitu ostudokumenti.',
        quantity: 'Arve ja saatelehe kogused ei klapi.',
        freight: 'Transpordikulu ei ole võimalik netohinna põhjal jaotada.',
        receipt: 'Saatelehe algsed laokanded ei klapi.',
        warehouse: 'Lao seos ei ole tõendatud.',
        posting_sequence: 'Hinnavahe kannete järjekord ei klapi.',
        movement: 'Hinnavahe laokanded on vastuolus.',
        variance: 'Avatud hinnavahe on vastuolus.',
        cogs_shares: 'Müüdud kauba kulu seosed ei klapi.',
        sum: 'Hinnavahe kogusumma ei klapi.',
        offsetting_rows: 'Vastassuunalised hinnavahed ei klapi.',
      };
      box.append(stateBox('error', reasons[evidence.reason] || 'Hinnavahe vajab kontrolli.'));
    } else {
      box.append(el('p', null, `Saateleht ${evidence.delivery_note_no} · algne kaubaväärtus ${formatEuro(evidence.received_cost_cents)} · ` +
        `arvestuslik kaubaväärtus arvel ${formatEuro(evidence.invoiced_cost_cents)} · hinnavahe ${formatEuro(evidence.difference_cents)}`));
      box.append(el('p', null, `Laoväärtuse muutus ${formatEuro(evidence.stock_cents)} · ` +
        `müüdud kauba kulu muutus ${formatEuro(evidence.cogs_cents)} · avatud hinnavahe ${formatEuro(evidence.open_cents)}`));
      box.append(stateBox(evidence.status === 'balanced_open' ? 'warning' : 'ok',
        evidence.status === 'balanced_open' ? `Summad klapivad, kuid ${evidence.open_count} hinnavahe(t) vajab lahendamist.` : 'Hinnavahe summa klapib.'));
      box.append(el('p', 'muted', 'Summa kontroll, mitte raamatupidamise vastuvõtukinnitus.'));
    }
    return box;
  }

  function stockEntriesList(moves, showCogs) {
    const list = el('ul', 'trace-list');
    for (const m of moves) {
      const product = item(m.item_id);
      const qty = m.qty_micro === 0 ? 'Kogus ei muutunud' : formatQty(m.qty_micro, product?.uom || '');
      const row = el('li', null, `${KIND_ET[m.kind] || m.kind} · ${dayOf(m.business_date)} · ${product?.name || 'Kaup nr ' + m.item_id} · ` +
        `${whName(m.warehouse_id)} · ${qty} · laoväärtuse muutus ${formatEuro(m.value_cents)}` +
        (showCogs ? ` · müüdud kauba kulu muutus ${formatEuro(m.cogs_cents)}` : '') +
        (m.negative_stock ? ' · Koostisosa laoseis läks miinusesse' : ''));
      row.dataset.kind = m.kind;
      list.append(row);
    }
    return list;
  }

  /** S2 receiving check: per line, what actually arrived – OK, short, damaged or extra. Each
   * answer is stored at once (append-only, newest wins); the invoice posts what arrived. */
  const CHECK_ET = { ok: 'OK', short: 'puudu', damaged: 'kahjustatud', extra: 'üle' };
  function checkRow(d, body) {
    const row = el('tr', 'inv-check-row'); row.dataset.doc = d.doc_no;
    const cell = el('td'); cell.colSpan = 7;
    const msg = el('div'); msg.setAttribute('role', 'status'); msg.className = 'chk-msg';
    const send = async (lineNo, payload) => {
      await api(`/api/v1/inventory/documents/${d.id}/lines/${lineNo}/check`, { method: 'POST', body: payload });
    };
    const list = el('div', 'chk-lines');
    for (const l of d.lines) {
      const x = item(l.item_id);
      const box = el('div', 'chk-line'); box.dataset.line = String(l.line_no);
      const paper = l.pack_id ? `${l.pack_count} pakki = ${formatQty(l.qty_micro, x?.uom)}` : formatQty(l.qty_micro, x?.uom);
      const state = el('span', 'chk-state', l.check ? `✓ ${CHECK_ET[l.check.status]}${
        l.check.status === 'ok' ? '' : `: saabus ${formatQty(l.check.received_qty_micro, x?.uom)}, ${formatEuro(l.check.received_net_cents)}`}` : 'kontrollimata');
      if (!l.check) state.classList.add('chk-open');
      const qty = el('input', 'chk-qty'); qty.inputMode = 'decimal'; qty.hidden = true;
      qty.placeholder = l.pack_id ? 'Saabus pakke' : `Saabus (${UOM_ET[x?.uom || 'kg']})`; qty.setAttribute('aria-label', qty.placeholder);
      const note = el('input', 'chk-note'); note.placeholder = 'Märkus (kahjustuse korral kohustuslik)'; note.maxLength = 200; note.hidden = true;
      note.setAttribute('aria-label', 'Märkus');
      const save = el('button', 'primary-btn chk-save', 'Salvesta'); save.type = 'button'; save.hidden = true;
      let status = null;
      const btns = ['ok', 'short', 'damaged', 'extra'].map((k) => {
        const b = el('button', `secondary-btn chk-${k}`, CHECK_ET[k] === 'OK' ? 'OK' : CHECK_ET[k][0].toUpperCase() + CHECK_ET[k].slice(1));
        b.type = 'button';
        press(b, 'click', async () => {
          msg.replaceChildren();
          if (k === 'ok') {
            b.disabled = true;
            try { await send(l.line_no, { status: 'ok' }); renderInvoices(body, d.id); } catch (e) { b.disabled = false; msg.replaceChildren(stateBox('error', errText(e))); }
            return;
          }
          status = k; qty.hidden = note.hidden = save.hidden = false; qty.focus();
          for (const o of btns) o.classList.toggle('chk-on', o === b);
        });
        return b;
      });
      enterPresses([qty, note], save);
      press(save, 'click', async () => {
        const payload = { status };
        if (l.pack_id) {
          if (!/^\d{1,7}$/.test(qty.value.trim())) { refuse(msg, 'Pakkide arv peab olema täisarv (nt 3 või 0).', qty); return; }
          payload.received_pack_count = Number(qty.value.trim());
        } else {
          const q = qty.value.trim() === '0' ? 0 : parseQty(qty.value);
          if (q === null) { refuse(msg, 'Kogus on vigane (nt 7,5 või 0).', qty); return; }
          payload.received_qty_micro = q;
        }
        if (note.value.trim()) payload.note = note.value.trim();
        else if (status === 'damaged') { refuse(msg, 'Kirjuta, mis on kahjustatud.', note); return; }
        save.disabled = true;
        try { await send(l.line_no, payload); renderInvoices(body, d.id); }
        catch (e) { save.disabled = false; msg.replaceChildren(stateBox('error', errText(e))); }
      });
      box.append(el('span', 'chk-name', `${l.line_no}. ${x ? x.name : l.item_id}${l.supplier_name ? ` („${l.supplier_name}“)` : ''} – arvel ${paper}`),
        state, ...btns, qty, note, save);
      list.append(box);
    }
    const allOk = el('button', 'secondary-btn chk-all-ok', 'Kõik ülejäänud OK'); allOk.type = 'button';
    allOk.hidden = d.lines.every((l) => l.check);
    press(allOk, 'click', async () => {
      allOk.disabled = true;
      try {
        for (const l of d.lines) if (!l.check) await send(l.line_no, { status: 'ok' });
        renderInvoices(body, d.id);
      } catch (e) { allOk.disabled = false; msg.replaceChildren(stateBox('error', errText(e))); }
    });
    cell.append(el('p', 'muted', 'Võrdle saabunud kaupa arvega. Puudu ja kahjustatud kaup jääb laost välja ja läheb pretensiooni; lattu läheb see, mis saabus.'),
      list, allOk, msg);
    row.append(cell);
    return row;
  }

  /** Return to the supplier (G8): goods of a posted receipt go back at average cost. The return
   * note number is the server's idempotency key, so a double click or a retry returns once. */
  function returnRow(d, body) {
    const row = el('tr', 'inv-return-row'); row.dataset.doc = d.doc_no;
    const cell = el('td'); cell.colSpan = 7;
    const itSel = el('select'); itSel.id = 'ret-item'; itSel.setAttribute('aria-label', 'Tagastatav kaup');
    for (const id of [...new Set(d.lines.map((l) => l.item_id))]) {
      const x = item(id); const got = d.lines.filter((l) => l.item_id === id).reduce((a, l) => a + l.qty_micro, 0);
      const gone = (d.returns || []).filter((r) => r.item_id === id).reduce((a, r) => a + r.qty_micro, 0);
      itSel.append(option(id, `${x ? x.name : `kaup ${id}`} (saadud ${formatQty(got, x?.uom)}, tagastatud ${formatQty(gone, x?.uom)})`));
    }
    const amount = qtyBox('ret', itSel); const { qty } = amount;
    const no = el('input'); no.id = 'ret-no'; no.autocomplete = 'off'; no.placeholder = 'tagastuslehe nr';
    const msg = el('div'); msg.setAttribute('role', 'status'); msg.id = 'ret-msg';
    const go = el('button', 'primary-btn', 'Kinnita tagastus'); go.type = 'button'; go.id = 'ret-save';
    enterPresses([qty, no], go);
    press(go, 'click', async () => {
      const q = amount.read();
      if (q === null) { refuse(msg, 'Kogus on vigane (nt 2 või 0,5).', qty); return; }
      if (!no.value.trim()) { refuse(msg, 'Sisesta tagastuslehe number.', no); return; }
      go.disabled = true;
      try {
        await api(`/api/v1/inventory/documents/${d.id}/returns`, { method: 'POST',
          body: { item_id: Number(itSel.value), qty_micro: q, return_no: no.value.trim() } });
        announce(`Tagastus ${no.value.trim()} kinnitatud`);
        renderInvoices(body);
      } catch (e) {
        go.disabled = false;
        refuse(msg, errText(e), /return number/.test(e.message) ? no : /more than was received/.test(e.message) ? qty : null);
      }
    });
    const form = el('div', 'inv-form transfer-form');
    form.append(field('Kaup', itSel), field('Kogus', amount.box), field('Tagastuslehe nr', no), go, msg);
    cell.append(el('p', 'muted', 'Kaup läheb laost välja keskmise omahinnaga; kulusse ei lähe midagi. Tarnija võlg jääb „Tarnija võlgneb“ alla ootama, kuni tuleb kreeditarve.'), form);
    row.append(cell);
    return row;
  }

  /** ``draft``: correct a saved draft. The server cancels it and stores the corrected one in one step.
   * ``note``: the invoice of a delivery note already in stock. Goods and quantities come from what was
   * received and stay locked; only the prices are the invoice's own (the server adjusts the cost).
   * Several notes on one paper: the others of the same supplier are ticked in the form and bring their lines.
   * ``order``: goods of a sent order came. Supplier, warehouse, goods and what is still missing are filled in.
   * ``keep``: number and date already written before the person said which notes the invoice is for. */
  async function renderInvoiceForm(body, draft, { type = 'invoice', note = null, order = null, keep = null } = {}) {
    const isNote = type === 'delivery_note'; const what = isNote ? 'Saatelehe' : 'Arve';
    const matches = note ? note.id : draft?.matches_document_id || null;
    const mine = note ? [note.id] : draft?.matches_document_ids || [];
    const waiting = matches ? (await api(`/api/v1/inventory/documents/open-notes?supplier_id=${(note || draft).supplier_id}${draft ? `&invoice_id=${draft.id}` : ''}`)).data : [];
    const received = (l) => (l.check ? { ...l, qty_micro: l.check.received_qty_micro, net_cents: l.check.received_net_cents } : l);
    const came = (n) => n.lines.map(received).filter((l) => l.qty_micro > 0).map((l) => ({ ...l, pack_id: null, pack_count: null }));
    const start = note || (matches ? draft : null) || (order ? { ...order, freight_cents: 0, lines: order.lines.filter((l) => l.left_qty_micro)
      .map((l) => { const whole = l.pack_qty_micro && l.left_qty_micro % l.pack_qty_micro === 0;
        return { item_id: l.item_id, qty_micro: l.left_qty_micro, net_cents: null, vat_recoverable: true,
          pack_id: whole ? l.pack_id : null, pack_count: whole ? l.left_qty_micro / l.pack_qty_micro : null }; }) } : draft);
    const rowsFor = async (all) => {
      const out = [];
      for (const l of all) { const r = lineRow(); await r.fill(l); if (matches) r.lockGoods(); out.push(r); }
      return out;
    };
    // The goods of each note stand together; a note taken off keeps what was written, should it be ticked again.
    const groups = new Map();
    const groupOf = async (n, all) => {
      const box = el('div', 'inv-note-goods'); box.dataset.note = n.id; box.setAttribute('role', 'group'); box.setAttribute('aria-label', `Saateleht ${n.doc_no}`);
      box.append(el('div', 'inv-note-name', `Saateleht ${n.doc_no} · ${dayOf(n.doc_date)}`), ...await rowsFor(all));
      groups.set(n.id, box);
    };
    // read the packs first: a failure leaves the list in place
    if (matches) for (const id of mine) await groupOf(waiting.find((n) => n.id === id) || note || { id, doc_no: draft.linked_no, doc_date: draft.doc_date }, note ? came(note) : draft.lines.filter((l) => !l.note_id || l.note_id === id));
    const filled = matches ? [...groups.values()] : await rowsFor(start?.lines || []);
    docsGen += 1; body.replaceChildren();
    const form = el('form', 'inv-form'); form.noValidate = true;
    const title = el('div', 'section-label', draft ? `Muuda mustandit ${draft.doc_no}` : note ? `Arve saatelehele ${note.doc_no}` : order ? `${isNote ? 'Saateleht' : 'Ostuarve'} tellimusele ${dayOf(order.ordered_at)}` : isNote ? 'Uus saateleht' : 'Uus ostuarve');
    const supSel = el('select'); supSel.id = 'inv-supplier';
    supSel.append(option('', '– vali tarnija –'), ...st.suppliers.map((x) => option(x.id, x.name)), option('new', '+ uus tarnija…'));
    const newSup = el('input'); newSup.id = 'inv-new-supplier'; newSup.placeholder = 'Tarnija nimi'; newSup.hidden = true;
    supSel.addEventListener('change', () => { newSup.hidden = supSel.value !== 'new'; if (!newSup.hidden) newSup.focus(); });
    const no = el('input'); no.id = 'inv-no'; no.autocomplete = 'off';
    const dt = el('input'); dt.id = 'inv-date'; dt.type = 'date'; dt.value = today();
    const whSel = el('select'); whSel.id = 'inv-warehouse';
    fillOwn(whSel, (w) => w.is_default);
    const freight = el('input'); freight.id = 'inv-freight'; freight.inputMode = 'decimal'; freight.placeholder = '0,00';
    const review = el('label', 'inv-review'); const reviewc = el('input'); reviewc.type = 'checkbox'; reviewc.id = 'inv-review';
    review.append(reviewc, el('span', null, 'Kontrolli kaup enne lattu võtmist (rida-realt: OK / puudu / kahjustatud / üle)'));
    const lines = el('div', 'inv-lines'); lines.id = 'inv-lines';
    const scan = el('input'); scan.id = 'inv-scan'; scan.autocomplete = 'off';
    scan.placeholder = 'Skanni pakendi ribakood või sisesta tarnija kood + Enter';
    const scanMsg = el('div', 'muted'); scanMsg.id = 'inv-scan-msg'; scanMsg.setAttribute('aria-live', 'polite');
    // A scanner fires codes faster than a lookup answers: take each code off the field at once (the
    // next one may already be arriving) and handle the codes one after another, in order, so none is
    // lost and the same pack never gets two lines.
    let scanQueue = Promise.resolve();
    async function handleScan(code) {
      const sup = Number(supSel.value);
      const q = /^\d+$/.test(code) ? `barcode=${encodeURIComponent(code)}`
        : sup ? `supplier_id=${sup}&supplier_sku=${encodeURIComponent(code)}` : null;
      if (!q) { scanMsg.textContent = `${code}: tarnija koodi otsimiseks vali enne tarnija.`; return; }
      try {
        const { data: pk } = await api(`/api/v1/inventory/packs/lookup?${q}`);
        if (pk.supplier_id && !supSel.value) supSel.value = String(pk.supplier_id);   // the pack knows its supplier
        const rows = [...lines.querySelectorAll('.inv-line')];
        const same = rows.find((r) => r.packId() === pk.id);
        if (same) {                                   // the same pack again: one more pack, no new line
          const qn = same.querySelector('.inv-qty'); qn.value = String((Number(qn.value) || 0) + 1);
          qn.dispatchEvent(new Event('input'));
        } else {
          const target = rows.find((r) => r.isEmpty()) || lines.appendChild(lineRow());
          if (!(await target.usePack(pk))) { scanMsg.textContent = 'Kauba valik muutus. Loe pakend uuesti.'; return; }
        }
        scanMsg.textContent = `${item(pk.item_id)?.name || 'Kaup'}: ${pk.name}`;
      } catch (e) {
        scanMsg.textContent = e instanceof ApiError && e.status === 404
          ? `${code}: seda koodi ei leitud. Vali kaup ja pakend reale käsitsi.` : errText(e);
      }
    }
    scan.addEventListener('keydown', (ev) => {
      if (ev.key !== 'Enter') return;
      ev.preventDefault();
      const code = scan.value.trim(); scan.value = '';
      if (!code) return;
      scanQueue = scanQueue.then(() => handleScan(code));
    });
    const addLine = el('button', 'secondary-btn', '+ rida'); addLine.type = 'button'; addLine.id = 'inv-add-line';
    addLine.addEventListener('click', () => lines.append(lineRow()));
    const msg = el('div', 'dialog-error'); msg.setAttribute('role', 'alert');
    const save = el('button', 'primary-btn', 'Salvesta mustandina'); save.type = 'submit'; save.id = 'inv-save';
    const cancel = el('button', 'secondary-btn', 'Loobu'); cancel.type = 'button'; cancel.addEventListener('click', () => renderInvoices(body));
    const grid = el('div', 'inv-grid');
    grid.append(field('Tarnija', supSel), field('Uus tarnija', newSup), field(`${what} number`, no), field(`${what} kuupäev`, dt),
      field('Ladu', whSel), field('Transport (€, jagatakse ridadele)', freight), review);
    newSup.parentElement.hidden = true;
    supSel.addEventListener('change', () => { newSup.parentElement.hidden = supSel.value !== 'new'; });
    if (start) {
      supSel.value = String(start.supplier_id); whSel.value = String(start.warehouse_id);
      freight.value = start.freight_cents ? euroInput(start.freight_cents) : '';
    }
    if (order) {
      supSel.disabled = whSel.disabled = true;
      grid.append(el('p', 'inv-order-info', 'Read on tellimusest. Paranda kogus, kui tuli teisiti, ja eemalda rida, mis ei tulnud. Puuduolev jääb tellimusse ootele.'));
    }
    const ticked = () => waiting.filter((n) => picks.querySelector(`input[value="${CSS.escape(n.id)}"]`)?.checked);
    const picks = el('fieldset', 'inv-notes'); picks.id = 'inv-notes';
    if (matches && waiting.length > 1) {
      picks.append(el('legend', null, 'Saatelehed sellel arvel'), el('p', 'muted', 'Linnuta kõik saatelehed, mis arvel kirjas on. Nende kaup tuleb ridadele ise.'));
      let freightOwn = Boolean(draft); freight.addEventListener('input', () => { freightOwn = true; });
      for (const n of waiting) {
        const lab = el('label', 'grp-pick'); const t = el('input'); t.type = 'checkbox'; t.value = n.id; t.checked = mine.includes(n.id);
        lab.append(t, el('span', null, `${n.doc_no} · ${dayOf(n.doc_date)} · ${formatEuro(n.net_cents + n.freight_cents)}${n.warehouse_id === start.warehouse_id ? '' : ` · ${whName(n.warehouse_id)}`}`));
        t.addEventListener('change', async () => {
          t.disabled = true; save.disabled = true; msg.textContent = '';
          try { if (t.checked && !groups.has(n.id)) await groupOf(n, came(n)); } catch (e) { t.checked = false; msg.textContent = errText(e); }
          t.disabled = false; save.disabled = Boolean(picks.querySelector('input:disabled'));
          showNotes();
          if (!freightOwn) { const sum = ticked().reduce((a, x) => a + x.freight_cents, 0); freight.value = sum ? euroInput(sum) : ''; }
          addUp();
        });
        picks.append(lab);
      }
    }
    function showNotes() {
      const on = ticked(); lines.classList.toggle('several-notes', on.length > 1);
      lines.replaceChildren(...on.map((n) => groups.get(n.id)).filter(Boolean));
      title.textContent = draft ? `Muuda mustandit ${draft.doc_no}` : on.length > 1 ? `Koondarve: ${on.length} saatelehte` : `Arve saatelehele ${(on[0] || note).doc_no}`;
    }
    if (matches) {
      supSel.disabled = whSel.disabled = true; review.hidden = true;
      grid.append(el('p', 'inv-from-note-info', 'Kaup on saatelehega juba laos ja teist korda sinna ei lähe. Kontrolli ainult hindu: vahe läheb kauba omahinda. Kui arvel on teine kogus, küsi tarnijalt õige arve.'));
    } else if (isNote) {
      grid.append(el('p', 'muted inv-note-info', 'Kui saatelehel hinda pole, kirjuta netosummaks 0. Kauba omahind on siis 0 €, kuni lisad arve.'));
    }
    if (keep) { no.value = keep.no; dt.value = keep.date; }
    // Goods that came with a note are in stock already: written down once more they would be there twice.
    const came_ = el('div', 'inv-came'); came_.id = 'inv-came'; came_.setAttribute('role', 'status');
    let cameGen = 0;
    if (type === 'invoice' && !matches && !order) {
      const look = async () => {
        const mineNow = ++cameGen; came_.replaceChildren();
        if (!Number(supSel.value)) return;
        let open; try { open = (await api(`/api/v1/inventory/documents/open-notes?supplier_id=${supSel.value}`)).data; } catch { return; }
        if (mineNow !== cameGen || !open.length) return;
        const go = el('button', 'secondary-btn', 'See arve on saatelehtede kohta'); go.type = 'button'; go.id = 'inv-for-notes';
        press(go, 'click', async () => {
          if (draft) { msg.textContent = 'Kustuta enne see mustand; siis lisa arve saatelehe juurest.'; return; }
          go.disabled = true;
          try { await renderInvoiceForm(body, null, { type: 'invoice', note: open[0], keep: { no: no.value, date: dt.value } }); } catch (e) { go.disabled = false; msg.textContent = errText(e); }
        });
        came_.append(el('p', null, `Selle tarnija kaup on saatelehega juba laos, aga arve puudub: ${open.map((n) => n.doc_no).join(', ')}. Kui arve on selle kauba kohta, ära sisesta seda uuesti, muidu tuleb kaup lattu kaks korda.`), go);
      };
      supSel.addEventListener('change', look);
      if (draft) look();
    }
    if (draft) {
      no.value = draft.doc_no; dt.value = draft.doc_date;
      reviewc.checked = draft.review;
      if (draft.checked) grid.append(el('p', 'inv-recheck', 'Kauba kontroll algab pärast muutmist otsast peale.'));
    }
    // What the lines add up to, beside what the paper says. The server compares the same two numbers once more.
    const sums = el('p', 'inv-sums'); sums.id = 'inv-sums';
    const paper = el('input'); paper.id = 'inv-paper'; paper.inputMode = 'decimal'; paper.autocomplete = 'off'; paper.placeholder = 'võib jääda tühjaks';
    const fits = el('span', 'inv-fits'); fits.id = 'inv-fits'; fits.setAttribute('aria-live', 'polite');
    function addUp() {
      const cents = (x) => (x.value.trim() ? parseEuroInput(x.value) : 0);
      const rows = [...lines.querySelectorAll('.inv-line')].map((r) => ({ net: cents(r.querySelector('.inv-net')), bp: Number(r.querySelector('.inv-vat').value) }));
      const carriage = cents(freight); const said = paper.value.trim() ? cents(paper) : null;
      const unread = carriage === null || rows.some((r) => r.net === null);
      const goods = rows.reduce((a, r) => a + (r.net || 0), 0); const total = goods + (carriage || 0);
      const vat = rows.reduce((a, r) => a + Math.round((r.net || 0) * r.bp / 10000), 0);
      sums.replaceChildren(unread ? 'Mõni summa ei ole loetav (nt 12,50).' : el('strong', null, `Kokku km-ta ${formatEuro(total)}`),
        unread ? '' : `${carriage ? ` · sh transport ${formatEuro(carriage)}` : ''} · kaubad km-ga ${formatEuro(goods + vat)}`);
      const gap = unread || said === null ? null : said - total;
      fits.dataset.fits = gap === null ? '' : gap === 0 ? 'yes' : 'no';
      fits.textContent = gap === null ? '' : gap === 0 ? '✓ Klapib' : `Paberil on ${formatEuro(Math.abs(gap))} ${gap > 0 ? 'rohkem' : 'vähem'}`;
    }
    for (const kind of ['input', 'change', 'click']) form.addEventListener(kind, addUp);        // click: a line was taken away
    const check = el('div', 'inv-check'); check.append(sums, field(`${what} summa km-ta (paberilt)`, paper), fits);
    const acts = el('div', 'q-actions'); acts.append(save, cancel);
    form.append(title, grid, ...(picks.children.length ? [picks] : []), came_, el('div', 'section-label', 'Read'), ...(matches ? [lines] : [field('Skanner', scan), scanMsg, lines, addLine]), check, msg, acts);
    lines.append(...(filled.length ? filled : [lineRow()])); if (picks.children.length) showNotes(); addUp();
    press(form, 'submit', async (ev) => {
      ev.preventDefault(); msg.textContent = '';
      try {
        // Everything is looked at first: a wrong line below never leaves a new supplier or new goods behind.
        let supplierId = Number(supSel.value);
        if (supSel.value === 'new' ? !newSup.value.trim() : !supplierId) throw supSel.value === 'new' ? wrong('Sisesta tarnija nimi.', newSup) : wrong('Vali tarnija.', supSel);
        if (!no.value.trim()) throw wrong(isNote ? 'Sisesta saatelehe number.' : 'Sisesta arve number.', no);
        if (!Number(whSel.value)) throw wrong('Vali vastuvõtuks lubatud ladu.', whSel);
        const fc = freight.value.trim() ? parseEuroInput(freight.value) : 0;
        if (fc === null) throw wrong('Transpordi summa on vigane.', freight);
        const said = paper.value.trim() ? parseEuroInput(paper.value) : null;
        if (paper.value.trim() && said === null) throw wrong('Paberil olev summa on vigane (nt 125,40).', paper);
        const on = picks.children.length ? ticked().map((n) => n.id) : mine;
        if (matches && !on.length) throw wrong('Vali vähemalt üks saateleht.', picks.querySelector('input'));
        const rows = [...lines.querySelectorAll('.inv-line')]; const used = rows.filter((x) => !x.isEmpty());
        const toRead = used.length ? used : rows;    // an empty row left over is not a mistake
        if (!toRead.length) throw new Error('Lisa vähemalt üks rida.');
        for (const row of toRead) await row.check();
        if (fits.dataset.fits === 'no') throw wrong(`${fits.textContent} kui ridadel ja transpordil kokku. Paranda summa või jäta see lahter tühjaks.`, paper);
        if (supSel.value === 'new') {
          const { data } = await api('/api/v1/inventory/suppliers', { method: 'POST', body: { code: freeCode(newSup.value), name: newSup.value.trim() } });
          supplierId = data.id;
          // keep it: if a line below is refused, the next save must not create the supplier again
          st.suppliers.push(data);
          supSel.insertBefore(option(data.id, data.name), supSel.lastElementChild); supSel.value = String(data.id);
          newSup.value = ''; newSup.parentElement.hidden = true;
        }
        const body2 = { supplier_id: supplierId, doc_type: type, doc_no: no.value.trim(), doc_date: dt.value,
          warehouse_id: Number(whSel.value), freight_cents: fc, lines: [], ...(reviewc.checked ? { review: true } : {}),
          ...(said === null ? {} : { paper_net_cents: said }),
          ...(matches ? { matches_document_ids: on } : {}), ...(order ? { order_id: order.id } : {}), ...(draft ? { replaces_document_id: draft.id } : {}) };
        for (const row of toRead) body2.lines.push({ ...await row.read(), ...(on.length > 1 ? { note_id: row.closest('.inv-note-goods').dataset.note } : {}) });
        save.disabled = true;
        await api('/api/v1/inventory/documents', { method: 'POST', body: body2 });
        announce(isNote ? 'Saateleht salvestatud mustandina' : 'Arve salvestatud mustandina');
        renderInvoices(body, null, false, {});         // the new paper is seen whatever was looked for before
      } catch (e) {
        save.disabled = false; msg.textContent = errText(e);
        const field_ = e.input || (e.code === 'duplicate_document' && !matches ? no : null); if (field_) wrongField(field_);
      }
    });
    // Enter goes on to the next field; after the sum of a line, to the next line. Saving has its own button.
    onEnter(form, (from) => {
      const row = from.closest('.inv-line');
      if (row && !matches && row.isEmpty() && lines.children.length > 1) { paper.focus(); return; }
      if (row && from.classList.contains('inv-net')) {
        if (matches) { const all = [...lines.querySelectorAll('.inv-net')]; (all[all.indexOf(from) + 1] || paper).focus(); return; }
        const next = row.nextElementSibling || lines.appendChild(lineRow());
        next.querySelector('.inv-sup-name').focus(); return;
      }
      (nextField(form, from) || save).focus();
    });
    supSel.addEventListener('change', () => { for (const row of lines.querySelectorAll('.inv-line')) row.supplierChanged(); });
    body.append(form);
    (matches || order ? no : supSel).focus();
  }

  // P1 (#60 product chain): an item is bought in packs ("Kott 25 kg"). The line takes the pack
  // and how many came; the server derives the kilos, so nobody converts by hand.
  const packCache = new Map();
  async function packsOf(itemId) {
    if (!packCache.has(itemId)) packCache.set(itemId, (await api(`/api/v1/inventory/items/${itemId}/packs`)).data);
    return packCache.get(itemId);
  }

  function lineRow(preset) {
    const row = el('div', 'inv-line');
    const itSel = el('select', 'inv-item'); itSel.setAttribute('aria-label', 'Kaup');
    itSel.append(option('', '– kaup –')); goodsSelect(itSel, st.items); itSel.append(option('new', '+ uus kaup…'));
    const newName = el('input', 'inv-new-item'); newName.placeholder = 'Uue kauba nimi'; newName.hidden = true;
    const newUom = el('select', 'inv-new-uom'); newUom.append(option('kg', 'kg'), option('l', 'l'), option('pcs', 'tk')); newUom.hidden = true;
    const newKind = el('select', 'inv-new-kind'); newKind.setAttribute('aria-label', 'Kauba liik'); newKind.hidden = true;
    newKind.append(option('ingredient', 'tooraine'), option('resale', 'müügikaup (nt pudel)'));
    const unit = el('select', 'inv-unit'); unit.setAttribute('aria-label', 'Ühik või pakend');
    const packName = el('input', 'inv-new-pack'); packName.placeholder = 'Pakendi nimi (nt Kott 25 kg)'; packName.hidden = true;
    packName.setAttribute('aria-label', 'Uue pakendi nimi');
    const packSize = el('input', 'inv-new-pack-size'); packSize.inputMode = 'decimal'; packSize.hidden = true;
    const packUnit = unitPick('inv-new-pack-unit', false);
    const newPackSize = () => parseQtyIn(packSize.value, packUnit.isSmall());
    const qty = el('input', 'inv-qty'); qty.inputMode = 'decimal'; qty.placeholder = 'nt 10'; qty.setAttribute('aria-label', 'Kogus');
    const hint = el('span', 'inv-qty-hint muted'); hint.setAttribute('aria-live', 'polite');
    const net = el('input', 'inv-net'); net.inputMode = 'decimal'; net.placeholder = '0,00'; net.setAttribute('aria-label', 'Rea netosumma');
    const vat = el('select', 'inv-vat'); vat.setAttribute('aria-label', 'Käibemaks');
    vat.append(...VAT_RATES.map(([bp, t]) => option(bp, t)));
    const nr = el('label', 'inv-nonrec'); const nrc = el('input'); nrc.type = 'checkbox'; nr.append(nrc, el('span', null, 'KM ei ole tagasinõutav'));
    const del = el('button', 'qty-btn', '×'); del.type = 'button'; del.setAttribute('aria-label', 'Eemalda rida');
    del.addEventListener('click', () => row.remove());
    const uomNow = () => (itSel.value === 'new' ? newUom.value : item(Number(itSel.value))?.uom) || 'kg';
    let packs = []; let supplierCode = null; let unitsGen = 0;
    const qtyCell = cell('qty', 'Kogus', qty);
    const packNow = () => packs.find((x) => String(x.id) === unit.value);
    function showUnit() {
      const inPacks = unit.value !== 'base';
      packName.hidden = packSize.hidden = unit.value !== 'new-pack';
      packUnit.set(unit.value === 'new-pack' ? uomNow() : null);
      packSize.placeholder = `Mitu ${packUnit.isSmall() ? SMALL_UNIT[uomNow()] : UOM_ET[uomNow()]} on pakis`; packSize.setAttribute('aria-label', packSize.placeholder);
      qtyCell.firstChild.textContent = inPacks ? 'Pakkide arv' : 'Kogus'; qty.setAttribute('aria-label', qtyCell.firstChild.textContent);
      const n = /^\d{1,7}$/.test(qty.value.trim()) ? Number(qty.value.trim()) : 0;
      const size = unit.value === 'new-pack' ? newPackSize() : packNow()?.qty_micro;
      hint.textContent = inPacks && n > 0 && size ? `= ${formatQty(size * n, uomNow())}` : '';
      showPrice();
    }
    const currentUnits = (gen, key) => gen === unitsGen && key === itSel.value;
    async function refreshUnits(selectPack) {
      const key = itSel.value, id = Number(key), gen = ++unitsGen;
      packs = [];
      unit.replaceChildren(option('base', UOM_ET[uomNow()])); // never offer the previous item's packs
      readPrices().catch(() => {});                // only a help: the line is filled without it too
      showUnit();
      let found;
      try { found = id ? await packsOf(id) : []; }
      catch (e) {
        if (!currentUnits(gen, key)) return false; // a stale error must not cover the current hint either
        hint.textContent = errText(e);
        throw e;
      }
      if (!currentUnits(gen, key)) return false;
      packs = found;
      unit.replaceChildren(option('base', UOM_ET[uomNow()]),
        ...packs.map((x) => option(x.id, `${x.name} (${formatQty(x.qty_micro, uomNow())})`, x.id === selectPack)),
        ...(itSel.value ? [option('new-pack', '+ uus pakend…')] : []));
      showUnit();
      return gen;
    }
    itSel.addEventListener('change', () => {
      newName.hidden = newUom.hidden = newKind.hidden = itSel.value !== 'new';
      refreshUnits().catch(() => {});             // the current error is already shown by refreshUnits
    });
    newKind.addEventListener('change', () => { if (newKind.value === 'resale') newUom.value = 'pcs'; refreshUnits().catch(() => {}); });   // sold by the piece
    newUom.addEventListener('change', () => refreshUnits().catch(() => {}));
    unit.addEventListener('change', () => { showUnit(); if (unit.value === 'new-pack') packName.focus(); });
    for (const x of [qty, packSize]) x.addEventListener('input', showUnit);
    packUnit.addEventListener('change', showUnit);
    // PRODUCT CORE S1: the supplier's own wording. A known code/name fills the line; a similar
    // name is only offered (a click is the person's choice); nothing is learned unless ticked.
    const supName = el('input', 'inv-sup-name'); supName.placeholder = 'võib jääda tühjaks';
    supName.setAttribute('aria-label', 'Tarnija nimetus arvel'); supName.maxLength = 200;
    const rem = el('label', 'inv-remember'); const remc = el('input'); remc.type = 'checkbox';
    rem.append(remc, el('span', null, 'Jäta meelde'));
    const sugg = el('div', 'inv-suggest'); sugg.setAttribute('aria-live', 'polite');
    // What one unit costs on this line, beside what it cost the last time (this supplier's price before others').
    const price = el('div', 'inv-price'); price.setAttribute('aria-live', 'polite');
    let priced = null; let priceGen = 0;
    const lineQty = () => {
      if (unit.value === 'base') return parseQty(qty.value);
      const size = unit.value === 'new-pack' ? newPackSize() : packNow()?.qty_micro;
      return size && /^[1-9]\d{0,6}$/.test(qty.value.trim()) ? size * Number(qty.value.trim()) : null;
    };
    function showPrice() {
      const q = lineQty(); const cents = net.value.trim() ? parseEuroInput(net.value) : null;
      const now = q && cents ? Number((BigInt(cents) * 2n * SCALE * SCALE + BigInt(q)) / (2n * BigInt(q))) : null;
      const supplier = Number(row.closest('form')?.querySelector('#inv-supplier')?.value);
      const old = priced?.find((x) => x.supplier_id === supplier) || priced?.[0];
      const far = Boolean(now && old) && (now >= 2 * old.unit_cost_micro || 2 * now <= old.unit_cost_micro);
      const from = old && old.supplier_id !== supplier ? `, ${st.suppliers.find((x) => x.id === old.supplier_id)?.name || 'teine tarnija'}` : '';
      price.classList.toggle('inv-price-far', far);
      price.textContent = [now ? `Ühiku hind ${unitCost(now, uomNow())}` : '',
        old ? `eelmine ost ${unitCost(old.unit_cost_micro, uomNow())} (${dayOf(old.doc_date)}${from})` : ''].filter(Boolean).join(' · ')
        + (far ? ' · Hind erineb palju: kontrolli kogust ja summat.' : '');
    }
    async function readPrices() {
      const id = Number(itSel.value); const gen = ++priceGen; priced = null; showPrice();
      if (!id) return;
      const { data } = await api(`/api/v1/inventory/items/${id}/last-prices`);
      if (gen === priceGen) { priced = data; showPrice(); }                     // the goods may have changed meanwhile
    }
    for (const kind of ['input', 'change']) row.addEventListener(kind, showPrice);
    // AION #197: every answer belongs to one context (row, supplier, wording). Any change to that
    // context makes older answers stale and withdraws the "remember" consent given for it.
    let matchGen = 0; let pending = null;
    function invalidate() { matchGen += 1; remc.checked = false; sugg.replaceChildren(); }
    async function choose(itemId, packId, gen) {
      try { await packsOf(itemId); }             // load first, so the line is set in one step
      catch (e) { if (gen !== matchGen || !row.isConnected) return false; throw e; }
      if (gen !== matchGen || !row.isConnected) return false;
      itSel.value = String(itemId); newName.hidden = newUom.hidden = newKind.hidden = true;
      if (!(await refreshUnits(packId ?? undefined)) || gen !== matchGen || !row.isConnected) return false;
      unit.value = packId ? String(packId) : 'base'; showUnit();
      return true;
    }
    async function matchName() {
      const gen = ++matchGen;                      // before any early return: blanks cancel too
      const supplierId = Number(row.closest('form')?.querySelector('#inv-supplier')?.value);
      const name = supName.value.trim();
      sugg.replaceChildren();
      if (!supplierId || !name) return;
      const { data } = await api('/api/v1/inventory/receiving/match', { method: 'POST',
        body: { supplier_id: supplierId, lines: [{ name }] } });
      if (gen !== matchGen || !row.isConnected) return;   // the context changed: the answer is stale
      const r = data[0];
      if (r.status === 'matched') {
        if (await choose(r.item_id, r.pack_id, gen)) sugg.append(el('span', 'inv-known', '✓ tuntud nimetus'));
      } else if (r.status === 'conflict') {
        sugg.append(el('span', 'inv-conflict', 'Vastuolu: tarnija kood ja nimetus näitavad eri kaupu – vali ise.'));
      } else if (r.status === 'suggested') {
        sugg.append(el('span', 'muted', 'Kas see on:'));
        for (const c of r.candidates) {
          const b = el('button', 'inv-cand', c.label); b.type = 'button';
          if (c.relation === 'differs') {
            b.classList.add('inv-differs');
            b.textContent = `${c.label} ⚠ ${c.differs.map((d) => `${d.line} ≠ ${d.ours}`).join(', ')}`;
          }
          press(b, 'click', async () => {
            const g = matchGen;                    // a choice is not consent to learn: the person ticks it
            if (!(await choose(c.item_id, c.pack_id, g))) return;
            remc.checked = false; sugg.replaceChildren(
              el('span', 'inv-known', 'Valitud. Märgi „Jäta meelde“, kui see nimetus on alati see kaup.'));
          });
          sugg.append(b);
        }
      } else {
        sugg.append(el('span', 'muted', 'Tundmatu – vali kaup või loo uus.'));
      }
    }
    supName.addEventListener('input', () => { supplierCode = null; invalidate(); });   // the code belonged to the old wording
    supName.addEventListener('change', () => {
      pending = matchName().catch((e) => { sugg.textContent = errText(e); });
    });
    itSel.addEventListener('change', invalidate);
    unit.addEventListener('change', invalidate);
    row.supplierChanged = () => { supplierCode = null; invalidate(); showPrice(); };
    row.append(cell('sup', 'Nimetus arvel', supName), cell('item', 'Kaup', itSel), newName, newKind, newUom, cell('unit', 'Ühik või pakend', unit),
      packName, packSize, packUnit, qtyCell, hint, cell('net', 'Summa km-ta €', net), cell('vat', 'Käibemaks', vat), nr, rem, del, price, sugg);
    row.packId = () => packNow()?.id;
    row.isEmpty = () => !itSel.value && !qty.value.trim() && !net.value.trim() && !supName.value.trim();
    row.usePack = async (pk) => {                  // from a scan: item and pack chosen, one pack
      itSel.value = String(pk.item_id); newName.hidden = newUom.hidden = newKind.hidden = true;
      if (!(await refreshUnits(pk.id))) return false;
      unit.value = String(pk.id); qty.value = '1'; showUnit();
      return true;
    };
    row.fill = async (l) => {                      // a saved line, exactly as it was entered
      if (![...itSel.options].some((o) => o.value === String(l.item_id))) {      // on an old paper: goods out of use by now
        const x = item(l.item_id); if (x) itSel.append(option(x.id, `${x.name} (${UOM_ET[x.uom] || x.uom})`));
      }
      itSel.value = String(l.item_id); newName.hidden = newUom.hidden = newKind.hidden = true;
      const gen = await refreshUnits(l.pack_id ?? undefined);
      if (!gen) return;
      if (l.pack_id && !packNow()) {               // a pack no longer in use still belongs to this line
        const { data: oldPacks } = await api(`/api/v1/inventory/items/${l.item_id}/packs?include_inactive=true`);
        if (!currentUnits(gen, String(l.item_id))) return;
        packs.push(oldPacks.find((x) => x.id === l.pack_id));
        unit.insertBefore(option(l.pack_id, packs.at(-1).name), unit.lastElementChild);
      }
      unit.value = l.pack_id ? String(l.pack_id) : 'base';
      qty.value = l.pack_id ? String(l.pack_count) : inputQty(l.qty_micro);
      net.value = l.net_cents === null ? '' : euroInput(l.net_cents);      // from an order: the price is on the paper
      if (l.vat_rate_bp !== undefined && ![...vat.options].some((o) => Number(o.value) === l.vat_rate_bp)) vat.append(option(l.vat_rate_bp, `${l.vat_rate_bp / 100} %`));
      if (l.vat_rate_bp !== undefined) vat.value = String(l.vat_rate_bp); nrc.checked = !l.vat_recoverable;
      supName.value = l.supplier_name || ''; supplierCode = l.supplier_code; showUnit(); showPrice();
    };
    row.lockGoods = () => { for (const x of [supName, itSel, unit, qty, remc]) x.disabled = true; rem.hidden = del.hidden = true; };
    row.check = async () => {                      // everything this line needs; writes nothing
      if (pending) await pending;                  // a save waits for the answer it may depend on
      if (itSel.value === 'new') {
        const twin = sameName(newName.value);
        if (!newName.value.trim()) throw wrong('Sisesta uue kauba nimi.', newName);
        if (twin) throw wrong(`Laokaup „${twin.name}“ on juba olemas: vali see nimekirjast.`, itSel);
      } else if (!itSel.value) throw wrong('Vali igale reale kaup.', itSel);
      if (unit.value === 'base' ? parseQty(qty.value) === null : !/^\d{1,7}$/.test(qty.value.trim()) || Number(qty.value.trim()) < 1) {
        throw wrong(unit.value === 'base' ? 'Kogus on vigane (nt 10 või 0,5).' : 'Pakkide arv peab olema täisarv (nt 4).', qty);
      }
      if (unit.value === 'new-pack' && (!packName.value.trim() || newPackSize() === null)) {
        throw wrong('Sisesta uue pakendi nimi ja suurus (nt 25).', packName.value.trim() ? packSize : packName);
      }
      if (parseEuroInput(net.value) === null) throw wrong('Rea netosumma on vigane (nt 50,00).', net);
      if (remc.checked && !supName.value.trim()) throw wrong('Meelde jätmiseks kirjuta tarnija nimetus arvelt.', supName);
    };
    row.read = async () => {                       // after check(): makes what is new and gives the line
      let itemId = Number(itSel.value);
      if (itSel.value === 'new') {
        const { data } = await api('/api/v1/inventory/items', { method: 'POST', body: {
          name: newName.value.trim(), kind: newKind.value, uom: newUom.value } });
        st.items.push(data); itemId = data.id;
        addNewGoods(row.parentElement); itSel.value = String(data.id);
        newName.hidden = newUom.hidden = newKind.hidden = true;
      }
      const c = parseEuroInput(net.value);
      const out = { item_id: itemId, net_cents: c, vat_rate_bp: Number(vat.value), vat_recoverable: !nrc.checked };
      if (supplierCode) out.supplier_code = supplierCode;
      if (supName.value.trim()) Object.assign(out, { supplier_name: supName.value.trim(), remember_name: remc.checked });
      if (unit.value === 'base') return { ...out, qty_micro: parseQty(qty.value) };
      if (unit.value === 'new-pack') {
        const size = newPackSize();
        const known = await packsOf(itemId);       // asked before the pack is made: a failure leaves the line as it was typed
        const { data } = await api(`/api/v1/inventory/items/${itemId}/packs`, { method: 'POST',
          body: { name: packName.value.trim(), qty_micro: size } });
        packCache.set(itemId, [...known, data]);   // no second question that could fail and turn 2 packs into 2 kg (F113)
        if (!(await refreshUnits(data.id))) throw wrong('Kauba valik muutus. Kontrolli pakendit.', itSel);
        unit.value = String(data.id); showUnit();
      }
      return { ...out, pack_id: Number(unit.value), pack_count: Number(qty.value.trim()) };
    };
    refreshUnits(preset?.id).then((gen) => { if (gen && preset) return row.usePack(preset); }).catch(() => {});
    return row;
  }

  // ------------------------------------------------------------- stock & card

  // The stock list and the stock card are redrawn by clicks AND by live
  // "stock changed" events, so two renders can overlap. Each render fetches
  // first and draws only if it is still the newest one (otherwise both would
  // append their table to the same view).
  let stockGen = 0;

  // F69: both wait for a press to end before they touch the page (one/press.mjs).

  async function renderStock(body) {
    const gen = ++stockGen;
    const [{ data: rows }, { data: variances }, { data: low }] = await Promise.all([
      api('/api/v1/inventory/stock'), api('/api/v1/inventory/price-variances'), api('/api/v1/inventory/to-order')]);
    await pressOver();
    if (gen !== stockGen) return;
    here();
    const top = el('div', 'back-head'); top.append(el('div', 'section-label', 'Laoseis'));
    body.replaceChildren(top, el('p', 'muted', 'Väärtus on keskmise omahinnaga, km-ta. Müük võtab kauba laost ise.'), ...hiddenNote(rows));
    const order = el('button', 'secondary-btn', low.lines.length ? `Tellimine (${low.lines.length})` : 'Tellimine'); order.type = 'button'; order.id = 'ord-open';
    order.addEventListener('click', () => { st.order = 'list'; renderOrder(body); });
    top.append(order);
    if (!rows.length) { body.append(el('p', 'muted-p', 'Laos pole veel midagi. Kinnita esimene ostuarve.')); return; }
    const table = el('table', 'sales-table inv-stock'); table.dataset.find = 'otsi kaupa'; const th = el('thead'); const hr = el('tr');
    const many = st.warehouses.length > 1;
    for (const h of ['Kaup', ...(many ? ['Ladu'] : []), 'Kogus', 'Väärtus', 'Keskmine hind']) hr.append(el('th', null, h));
    th.append(hr); const tb = el('tbody');
    let total = 0;
    for (const r of rows) {
      total += r.value_cents;
      const tr = el('tr'); tr.dataset.item = r.sku; tr.dataset.group = r.group || 'Rühmata'; if (r.negative) tr.classList.add('negative');
      const open = el('button', 'link-btn row-link', r.name); open.type = 'button'; open.setAttribute('aria-label', `Laokaart: ${r.name}`);
      open.addEventListener('click', () => { st.card = r; renderCard(body); });
      const td = el('td'); td.append(open);
      tr.append(td, ...(many ? [el('td', 'inv-wh', whName(r.warehouse_id))] : []),
        el('td', 'num', formatQty(r.qty_micro, r.uom) + (r.negative ? ' ⚠' : '')),
        costCell(r.value_cents), el('td', 'num', r.unit_cost_micro ? unitCost(r.unit_cost_micro, r.uom) : '—'));
      tb.append(tr);
    }
    rowsOf(table, th, tb);
    body.append(table, el('p', 'inv-total', `${wholeCompany() ? 'Laovaru' : 'Sinu koha laovaru'} kokku ${formatEuro(total)}`));
    if (variances.length) body.append(varianceBox(variances));
  }

  /** The address of what is on screen: the view, and in the stock the open card or the ordering page. */
  const ORDER_AT = { list: 'tellimine', levels: 'miinimumid' };
  function here() {
    const label = STOCK_VIEWS.find(([k]) => k === st.tab)?.[1];
    if (st.tab !== 'stock') at(st.tab, null, label);
    else at('stock', st.card ? st.card.item_id : ORDER_AT[st.order] || null, st.card?.name || label);
  }
  /** A card asked for by its number alone gets its name and unit from the goods list; goods that are gone are said to be. */
  const openStock = async (body) => {
    if (st.card && !st.card.name) {
      const x = item(st.card.item_id);
      if (!x) { st.card = null; await renderStock(body); body.prepend(stateBox('none', 'Seda kaupa enam ei leitud. Siin on kogu laoseis.')); return; }
      st.card = { item_id: x.id, name: x.name, uom: x.uom };
    }
    await showStock(body);
  };
  const showStock = (body) => (st.card ? renderCard(body) : st.order === 'levels' ? renderLevels(body)
    : st.order ? renderOrder(body) : renderStock(body));

  // ---------------------------------------------------------------- ordering (roadmap 3.6)
  // What is below its minimum, by warehouse and supplier, and the orders on their way. The person sends the order
  // themselves; "Märgi tellituks" only remembers it, so that the same goods are not asked for again.

  const orderQty = (x) => (x.pack_count ? `${x.pack_count} × ${x.pack_name}` : formatQty(x.order_qty_micro ?? x.qty_micro, x.uom));
  const supplierName = (id) => st.suppliers.find((x) => x.id === id)?.name || `Tarnija nr ${id}`;
  function copyBar(text) {
    const note = el('span', 'muted'); note.setAttribute('role', 'status');
    const copy = el('button', 'secondary-btn', 'Kopeeri'); copy.type = 'button';
    press(copy, 'click', async () => {
      try { await navigator.clipboard.writeText(text.value); note.textContent = 'Kopeeritud. Kleebi see kirja või sõnumisse.'; }
      catch { text.focus(); text.select(); note.textContent = 'Tekst on valitud: kopeeri see ise.'; }
    });
    const row = el('div', 'ord-bar'); row.append(copy, note); return row;
  }
  /** The words for the supplier. ``write(lines)`` keeps them the same as the quantities above. */
  function orderText(who, wh, open) {
    const more = el('details', 'ord-text'); more.open = open;
    const text = el('textarea'); text.readOnly = true; text.setAttribute('aria-label', `Tellimuse tekst: ${who}`);
    more.append(el('summary', null, 'Tellimuse tekst'), field('Saada see tarnijale', text), copyBar(text));
    more.write = (lines) => {
      text.rows = lines.length + 2;
      text.value = [`Tellimus · ${whName(wh)}`, ...lines.map((x) => `${x.name}${x.supplier_code ? ` (kood ${x.supplier_code})` : ''}: ${orderQty(x)}`)].join('\n');
    };
    return more;
  }
  function orderTable(heads) {
    const table = el('table', 'ord-lines'); const th = el('thead'); const hr = el('tr'); const tb = el('tbody');
    heads.forEach((h, i) => hr.append(el('th', i ? 'num' : null, h)));
    th.append(hr); table.append(th, tb);
    table.row = (...cells) => {
      const tr = el('tr'); tr.append(...cells); tb.append(tr);
      cells.forEach((td, i) => { td.dataset.label = heads[i]; });        // on a phone each number says what it is
      return tr;
    };
    return table;
  }

  /** One order on its way: what is still missing, and one press when goods come. */
  function sentOrder(o, body, open) {
    const box = el('section', 'ord-group ord-sent'); box.dataset.order = o.id; box.dataset.state = o.state;
    box.append(el('h3', null, `${supplierName(o.supplier_id)} · ${whName(o.warehouse_id)}`), el('p', 'muted', `Tellitud ${dayOf(o.ordered_at)}`));
    const table = orderTable(['Kaup', 'Tellitud', 'Saabunud', 'Tulemata']);
    for (const x of o.lines) {
      const left = el('td', 'num'); left.append(el('strong', null, x.left_qty_micro ? formatQty(x.left_qty_micro, x.uom) : '✓'));
      const asked = el('td', 'num'); asked.append(el('span', null, orderQty(x)));
      if (x.pack_count) asked.append(el('div', 'muted', `= ${formatQty(x.qty_micro, x.uom)}`));
      table.row(el('td', null, x.name), asked, el('td', 'num', formatQty(x.arrived_qty_micro, x.uom)), left);
    }
    box.append(table);
    const waiting = o.papers.filter((p) => p.status === 'draft').map((p) => p.doc_no);
    if (waiting.length) box.append(el('p', 'ord-draft', `Kinnitamata dokument: ${waiting.join(', ')}. Kaup jõuab lattu, kui selle „Arved“ lehel kinnitad.`));
    const msg = el('div'); msg.setAttribute('role', 'alert');
    const act = el('div', 'ord-bar');
    const button = (cls, label, name, go) => { const b = el('button', cls, label); b.type = 'button'; b.dataset.act = name; press(b, 'click', go); act.append(b); };
    const close = (closed) => async () => {
      try { await api(`/api/v1/inventory/orders/${o.id}`, { method: 'PUT', body: { closed } }); await renderOrder(body); } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    };
    if (o.state === 'open') {
      const came = (type) => () => {
        if (work.in(st.kept.get('invoices')?.body)) { msg.replaceChildren(stateBox('error', 'Lehel „Arved“ on pooleli dokument. Salvesta see enne või alusta seda uuesti.')); return; }
        st.arriving = { type, order: o }; st.kept.delete('invoices'); st.tab = 'invoices'; st.order = null; render(root);
      };
      button('primary-btn', 'Saabus arvega', 'invoice', came('invoice'));
      button('secondary-btn', 'Saabus saatelehega', 'note', came('delivery_note'));
      button('secondary-btn', o.lines.some((x) => x.arrived_qty_micro) ? 'Rohkem ei tule' : 'Tühista tellimus', 'close', close(true));
      button('secondary-btn', 'Prindi', 'print', () => printSheet({ name: 'Tellimus', facts: [['Tarnija', supplierName(o.supplier_id)], ['Kuhu', whName(o.warehouse_id)], ['Tellitud', dayOf(o.ordered_at)]],
        heads: ['Kaup', 'Tarnija kood', 'Kogus'], rows: o.lines.map((x) => [x.name, x.supplier_code || '', `${orderQty(x)}${x.pack_count ? ` = ${formatQty(x.qty_micro, x.uom)}` : ''}`]) }));
      const more = orderText(supplierName(o.supplier_id), o.warehouse_id, open); more.write(o.lines); box.append(act, msg, more);
    } else {
      act.append(el('span', 'muted', o.state === 'arrived' ? 'Kõik on saabunud.' : 'Lõpetatud: rohkem ei oodata.'));
      if (o.state === 'closed') button('secondary-btn', 'Võta tagasi', 'reopen', close(false));
      box.append(act, msg);
    }
    return box;
  }

  const orderKey = (wh, sid) => `${wh}/${sid || ''}`;
  /** The pack and the price are the supplier's own: from anybody else the goods are ordered in their own unit. */
  const fromSupplier = (x, sid) => (x.supplier_id === sid ? x : { ...x, supplier_id: sid, pack_id: null, pack_name: null, pack_count: null,
    pack_qty_micro: null, supplier_code: null, unit_cost_micro: null });

  /** What to order from one supplier: ``advised`` lines and the goods added by hand (st.extra) out of ``goods``.
   * The quantities can be changed; an empty one is left out. */
  function adviceGroup(key, { made, sid, wh, advised, goods }, body, open) {
    const added = new Set((st.extra.get(key) || []).filter((id) => goods.some((x) => x.item_id === id) && !advised.some((x) => x.item_id === id)));
    const lines = [...advised, ...[...added].map((id) => fromSupplier(goods.find((x) => x.item_id === id), sid))];
    const redraw = (focus) => {
      const now = adviceGroup(key, { made, sid, wh, advised, goods }, body, more.open); box.replaceWith(now);
      const to = now.querySelector(focus); to?.focus(); to?.select?.();
    };
    const who = made ? 'Toodetakse ise' : sid ? supplierName(sid) : 'Pole veel ostetud: tarnija teadmata';
    const box = el('section', 'ord-group'); box.dataset.order = key; box.dataset.noDraft = '';      // typed quantities stay in st.ordered
    box.append(el('h3', null, `${who} · ${whName(wh)}`));
    const table = orderTable(['Kaup', 'Laos', 'Miinimum', made ? 'Valmista' : 'Telli', ...(made ? [] : ['Umbes km-ta'])]);
    const rows = lines.map((x) => {
      const name = el('td', null, x.name);
      if (added.has(x.item_id)) {
        const off = el('button', 'secondary-btn ord-off', '×'); off.type = 'button'; off.setAttribute('aria-label', `${x.name}: võta tellimusest ära`);
        press(off, 'click', () => { st.extra.set(key, st.extra.get(key).filter((id) => id !== x.item_id)); st.ordered.delete(`${key}/${x.item_id}`); redraw('.ord-add'); });
        const top = el('div', 'ord-name'); top.append(el('span', null, x.name), off); name.replaceChildren(top);
      }
      if (x.on_way_qty_micro) name.append(el('div', 'ord-draft', `Teel juba ${formatQty(x.on_way_qty_micro, x.uom)}`));
      if (x.draft_qty_micro) name.append(el('div', 'ord-draft', `Kinnitamata ostudokumendil juba ${formatQty(x.draft_qty_micro, x.uom)}`));
      const cells = [name, el('td', 'num', formatQty(x.qty_micro, x.uom)), el('td', 'num', x.min_qty_micro === null ? '—' : formatQty(x.min_qty_micro, x.uom))];
      const want = el('td', 'num');
      if (made) { want.append(el('strong', null, orderQty(x))); table.row(...cells, want).dataset.item = x.sku; return null; }
      const input = el('input', 'ord-qty'); input.inputMode = x.pack_id ? 'numeric' : 'decimal'; input.autocomplete = 'off';
      const at = `${key}/${x.item_id}`; const unit = x.pack_id ? `× ${x.pack_name}` : UOM_ET[x.uom] || x.uom;
      input.setAttribute('aria-label', `${x.name}: telli (${x.pack_id ? x.pack_name : unit})`);
      input.value = st.ordered.get(at) ?? (!x.order_qty_micro ? '' : x.pack_id ? String(x.pack_count) : inputQty(x.order_qty_micro));
      input.dataset.item = x.item_id;
      const box2 = el('span', 'ord-want'); box2.append(input, el('span', null, unit)); const hint = el('div', 'muted'); want.append(box2, hint);
      const cost = el('td', 'num'); table.row(...cells, want, cost).dataset.item = x.sku;
      const read = () => {                         // null: not a quantity; 0: not ordered this time
        const n = parseCount(input.value); if (n === null) return null;
        if (!n) return 0;
        if (!x.pack_id) return { order_qty_micro: n };
        return /^\d{1,6}$/.test(input.value.trim()) ? { pack_count: Number(input.value), order_qty_micro: Number(input.value) * x.pack_qty_micro } : null;
      };
      const net = (q) => (x.unit_cost_micro === null || !q ? null : Number((BigInt(x.unit_cost_micro) * BigInt(q.order_qty_micro) * 2n + SCALE * SCALE) / (2n * SCALE * SCALE)));
      return { x, input, read, net, show: () => {
        const q = read(); input.classList.toggle('invalid', q === null);
        hint.textContent = q && x.pack_id ? `= ${formatQty(q.order_qty_micro, x.uom)}` : q === 0 ? 'ei telli' : q === null ? 'vigane kogus' : '';
        cost.textContent = q === 0 || q === null ? '—' : x.unit_cost_micro === null ? 'hind teadmata' : formatEuro(net(q));
      }, typed: () => st.ordered.set(at, input.value) };
    });
    if (lines.length) box.append(table);
    if (made) return box;
    const total = el('p', 'inv-total'); const more = orderText(who, wh, open); const msg = el('div'); msg.setAttribute('role', 'alert');
    const wanted = () => rows.map((r) => ({ ...r, q: r.read() })).filter((r) => r.q);
    const show = () => {
      for (const r of rows) r.show();
      const some = wanted(); const blank = some.filter((r) => r.x.unit_cost_micro === null).length;
      total.hidden = !some.length; total.textContent = blank < some.length ? `Kokku umbes ${formatEuro(some.reduce((a, r) => a + (r.net(r.q) || 0), 0))}${blank ? ` · ${blank} kaubal pole hinda` : ''}` : '';
      more.write(some.map((r) => ({ ...r.x, ...r.q })));
    };
    for (const r of rows) r.input.addEventListener('input', () => { r.typed(); show(); });
    const act = el('div', 'ord-bar'); let from = null; let fresh = null;
    if (!sid) {
      from = el('select', 'ord-from'); from.append(option('', '– vali tarnija –'), ...st.suppliers.map((s) => option(s.id, s.name)), option('new', '+ uus tarnija…'));
      fresh = el('input', 'ord-new-from'); fresh.placeholder = 'Tarnija nimi'; fresh.maxLength = 200; const named = field('Uus tarnija', fresh);
      from.value = st.ordered.get(`${key}/from`) || ''; fresh.value = st.ordered.get(`${key}/new`) || ''; named.hidden = from.value !== 'new';
      from.addEventListener('change', () => { st.ordered.set(`${key}/from`, from.value); named.hidden = from.value !== 'new'; if (!named.hidden) fresh.focus(); });
      fresh.addEventListener('input', () => st.ordered.set(`${key}/new`, fresh.value));
      act.append(field('Kellelt tellid?', from), named);
    }
    // Goods that are not below their minimum: this supplier's own first. The rest is ordered in kg, l or pieces.
    const add = el('select', 'ord-add'); add.append(option('', '+ lisa kaup…'));
    const free = goods.filter((x) => !lines.some((l) => l.item_id === x.item_id));
    const own = sid ? free.filter((x) => x.supplier_id === sid) : [];
    for (const [title, some] of [['Sellelt tarnijalt ostetud', own], [own.length ? 'Muud kaubad' : 'Kaubad', free.filter((x) => !own.includes(x))]]) {
      if (!some.length) continue;
      const part = el('optgroup'); part.label = title; part.append(...some.map((x) => option(x.item_id, x.name))); add.append(part);
    }
    add.addEventListener('change', () => {
      const id = Number(add.value); if (!id) return;
      st.extra.set(key, [...(st.extra.get(key) || []), id]); redraw(`.ord-qty[data-item="${id}"]`);
    });
    if (free.length) { const f = field('Lisa kaup', add); f.classList.add('ord-more'); box.append(f); }
    const go = el('button', 'primary-btn', 'Märgi tellituks'); go.type = 'button'; go.dataset.act = 'ordered'; act.append(go);
    if (st.extra.has(key) && !advised.length) {
      const drop = el('button', 'secondary-btn', 'Loobu'); drop.type = 'button'; drop.dataset.act = 'drop'; act.append(drop);
      press(drop, 'click', () => { forgetOrder(key); box.remove(); });
    }
    onEnter(table, (at) => { const next = nextField(table, at); if (next) { next.focus(); next.select(); } else go.focus(); });
    press(go, 'click', async () => {
      msg.replaceChildren();
      const bad = rows.find((r) => r.read() === null); if (bad) { refuse(msg, `${bad.x.name}: kogus on vigane (nt ${bad.x.pack_id ? '3' : '10 või 0,5'}).`, bad.input); return; }
      const some = wanted(); if (!some.length) { refuse(msg, rows.length ? 'Kirjuta vähemalt ühele kaubale kogus.' : 'Lisa vähemalt üks kaup.', rows[0]?.input || add); return; }
      const isNew = !sid && from.value === 'new';
      let supplier = sid || Number(from.value);
      if (isNew && !fresh.value.trim()) { refuse(msg, 'Sisesta tarnija nimi.', fresh); return; }
      if (!isNew && !supplier) { refuse(msg, 'Vali tarnija.', from); return; }
      go.disabled = true;
      try {
        if (isNew) {
          const { data } = await api('/api/v1/inventory/suppliers', { method: 'POST', body: { code: freeCode(fresh.value), name: fresh.value.trim() } });
          supplier = data.id; st.suppliers.push(data);           // it exists now: a second press orders from it, not from one more
          from.insertBefore(option(data.id, data.name), from.lastElementChild); from.value = String(data.id);
          st.ordered.set(`${key}/from`, from.value); st.ordered.delete(`${key}/new`); fresh.value = ''; fresh.parentElement.hidden = true;
        }
        await api('/api/v1/inventory/orders', { method: 'POST', body: { supplier_id: supplier, warehouse_id: wh, lines: some.map(({ x, q }) => ({ item_id: x.item_id,
          was_on_way_micro: x.on_way_qty_micro, ...(q.pack_count ? { pack_id: x.pack_id, pack_count: q.pack_count } : { qty_micro: q.order_qty_micro }) })) } });
        forgetOrder(key);
        await renderOrder(body, { ok: `Märgitud tellituks: ${supplierName(supplier)}.` });
      } catch (e) {
        go.disabled = false;
        if (e instanceof ApiError && e.status === 409) await renderOrder(body, { error: errText(e) }); else msg.replaceChildren(stateBox('error', errText(e)));
      }
    });
    show(); box.append(total, act, msg, more);
    return box;
  }

  function forgetOrder(key) {
    st.extra.delete(key);
    for (const k of [...st.ordered.keys()]) if (k.startsWith(`${key}/`)) st.ordered.delete(k);
  }

  /** An order nobody advised: the supplier, and the warehouse when there are several. Then goods are added to it. */
  function newOrder(places, body) {
    const row = el('div', 'ord-bar'); row.id = 'ord-new'; row.dataset.noDraft = '';
    const who = el('select'); who.id = 'ord-new-supplier';
    who.append(option('', '– vali tarnija –'), ...st.suppliers.map((x) => option(x.id, x.name)), option('new', '+ uus tarnija…'));
    const where = el('select'); where.id = 'ord-new-warehouse'; where.append(...places.map((x) => option(x.id, x.name)));
    where.value = String((places.find((x) => String(x.id) === st.last.order) || places.find((x) => x.is_default) || places[0]).id);
    where.addEventListener('change', () => { st.last.order = where.value; });
    if (places.length > 1) row.append(field('Ladu', where));
    row.append(field('Uus tellimus tarnijale', who));
    who.addEventListener('change', async () => {
      if (!who.value) return;
      const key = orderKey(Number(where.value), who.value === 'new' ? null : Number(who.value));
      if (!st.extra.has(key)) st.extra.set(key, []);
      if (who.value === 'new') st.ordered.set(`${key}/from`, 'new');
      st.orderAt = key;                            // whoever draws next goes there: a live update may come first (F123)
      try { await renderOrder(body); } catch (e) { st.orderAt = null; body.querySelector('#ord-msg')?.replaceChildren(stateBox('error', errText(e))); }
    });
    return row;
  }

  async function renderOrder(body, flash = null) {
    const gen = ++stockGen; here();
    const [{ data }, { data: sent }] = await Promise.all([api('/api/v1/inventory/to-order'), api('/api/v1/inventory/orders')]);
    const groups = new Map();
    const group = (wh, sid, made = false) => {
      const key = made ? `${wh}/made` : orderKey(wh, sid);
      if (!groups.has(key)) groups.set(key, { wh, sid, made, advised: [], goods: [] });
      return groups.get(key);
    };
    for (const x of data.lines) group(x.warehouse_id, x.supplier_id, x.made).advised.push(x);
    for (const key of st.extra.keys()) { const [wh, sid] = key.split('/'); group(Number(wh), Number(sid) || null); }
    const goods = new Map(await Promise.all([...new Set([...groups.values()].filter((g) => !g.made).map((g) => g.wh))].map(async (wh) =>
      [wh, (await api(`/api/v1/inventory/orderable?warehouse_id=${wh}`)).data.lines])));
    for (const g of groups.values()) if (!g.made) g.goods = goods.get(g.wh);
    await pressOver();
    if (gen !== stockGen) return;
    const open = new Set([...body.querySelectorAll('.ord-text[open]')].map((d) => d.closest('section').dataset.order));
    const seen = body.querySelector('#ord-done')?.open;
    const back = el('button', 'secondary-btn', '← Laoseis'); back.type = 'button'; back.id = 'ord-back';
    back.addEventListener('click', () => { st.order = null; st.orderAt = null; renderStock(body); });
    const set = el('button', 'secondary-btn', 'Määra miinimumid'); set.type = 'button'; set.id = 'ord-levels';
    set.addEventListener('click', () => { st.order = 'levels'; renderLevels(body); });
    const bar = el('div', 'ord-bar'); bar.append(back, set);
    const said = el('div'); said.id = 'ord-msg'; said.setAttribute('role', flash?.error ? 'alert' : 'status');
    if (flash) said.append(stateBox(flash.error ? 'error' : 'ok', flash.error || flash.ok));
    body.replaceChildren(bar, said);
    if(data.lines.length && canRebalance()){
      const rebalance=el('button','secondary-btn','Kontrolli esmalt sisemisi laosiirdeid');rebalance.type='button';rebalance.id='ord-rebalance';
      rebalance.addEventListener('click',openRebalance);
      body.append(rebalance,el('p','muted','AXAR võib leida kauba teisest müügikohast, enne kui tellid juurde.'));
    }
    const places = st.warehouses.filter((w) => w.can_receive); if (places.length) body.append(newOrder(places, body));
    for (const [key, g] of groups) if (!g.advised.length) body.append(adviceGroup(key, g, body, open.has(key)));
    const coming = sent.filter((o) => o.state === 'open'); const done = sent.filter((o) => o.state !== 'open');
    if (coming.length) body.append(el('div', 'section-label', 'Teel'), ...coming.map((o) => sentOrder(o, body, open.has(o.id))));
    body.append(el('div', 'section-label', 'Vaja tellida'));
    if (data.lines.length) body.append(el('p', 'muted', 'Siin on kaup, mida koos teel olevaga on alla sinu määratud miinimumi. Tarnija, pakend ja hind on viimaselt kinnitatud ostult. Programm ise tarnijale midagi ei saada: kopeeri tellimuse tekst, saada see ja vajuta „Märgi tellituks“.'));
    if (!data.lines.length) body.append(el('p', 'muted-p', 'Midagi pole vaja tellida. Kui mõnel kaubal miinimumi veel pole, vajuta „Määra miinimumid“. Muud kaupa saad tellida, kui valid ülevalt tarnija.'));
    for (const [key, g] of groups) if (g.advised.length) body.append(adviceGroup(key, g, body, open.has(key)));
    if (done.length) {
      const old = el('details'); old.id = 'ord-done'; old.open = Boolean(seen);
      old.append(el('summary', null, `Lõpetatud tellimused (${done.length})`), ...done.map((o) => sentOrder(o, body, false))); body.append(old);
    }
    if (st.orderAt) {
      const box = body.querySelector(`[data-order="${st.orderAt}"]`); st.orderAt = null;
      box?.scrollIntoView({ block: 'center' }); box?.querySelector('.ord-add')?.focus();
    }
  }

  /** Two numbers for each goods in one warehouse; Enter goes down the list. Only changed lines are sent. */
  async function renderLevels(body, flash) {
    const gen = ++stockGen;
    const { data: { warehouses } } = await api('/api/v1/inventory/to-order');       // the ones this person looks after
    const mine = st.warehouses.filter((w) => warehouses.includes(w.id));
    const wh = mine.find((w) => String(w.id) === st.last['levels-wh']) || mine.find((w) => w.is_default) || mine[0];
    const rows = wh ? (await api(`/api/v1/inventory/levels?warehouse_id=${wh.id}`)).data : [];
    await pressOver();
    if (gen !== stockGen || st.order !== 'levels') return;
    const msg = el('div'); msg.id = 'lvl-msg'; msg.setAttribute('role', 'status');
    if (flash) msg.append(stateBox('ok', flash));
    const back = el('button', 'secondary-btn', '← Tellimine'); back.type = 'button'; back.id = 'lvl-back';
    const head = el('div', 'ord-bar'); head.append(back);
    const unsaved = () => { refuse(msg, 'Siin on salvestamata muudatusi. Vajuta enne „Salvesta miinimumid“.', lines.find((x) => x.changed()).low); };
    back.addEventListener('click', () => { if (lines.some((x) => x.changed())) { unsaved(); return; } st.order = 'list'; renderOrder(body); });
    const lines = [];
    body.replaceChildren(head, el('div', 'section-label', 'Miinimumid'),
      el('p', 'muted', 'Kirjuta, millisest kogusest allapoole on aeg juurde tellida ja kui palju peaks laos siis olema. Tühi lahter: seda kaupa ei jälgita. „Telli kuni“ võib jääda tühjaks, siis tellitakse miinimumini.'));
    if (!wh) { body.append(el('p', 'muted-p', 'Sinu kohal pole veel ladu.')); return; }
    if (!rows.length) { body.append(el('p', 'muted-p', 'Laokaupu pole veel. Lisa need vahelehel „Kaubad“.')); return; }
    const top = el('div', 'ord-bar');
    if (mine.length > 1) {
      const sel = el('select'); sel.id = 'lvl-wh'; sel.append(...mine.map((w) => option(w.id, w.name, w === wh)));
      sel.addEventListener('change', () => {
        if (lines.some((x) => x.changed())) { sel.value = String(wh.id); unsaved(); return; }
        st.last['levels-wh'] = sel.value; renderLevels(body);
      });
      const f = field('Ladu', sel); f.dataset.noDraft = ''; top.append(f);
    }
    const find = el('input'); find.type = 'search'; find.id = 'lvl-find'; find.placeholder = 'nimi või kood';
    top.append(field('Otsi kaupa', find));
    const table = el('div', 'lvl-lines');
    for (const x of rows) {
      const unit = UOM_ET[x.uom] || x.uom; const tr = el('div', 'lvl-line'); tr.dataset.item = x.sku;
      const box = (cls, label, v) => {
        const i = el('input', cls); i.inputMode = 'decimal'; i.autocomplete = 'off'; i.value = v === null ? '' : inputQty(v);
        i.setAttribute('aria-label', `${x.name}: ${label} (${unit})`);
        return [i, field(`${label[0].toUpperCase()}${label.slice(1)} (${unit})`, i)];
      };
      const [low, a] = box('lvl-min', 'telli, kui alla', x.min_qty_micro); const [top2, b] = box('lvl-target', 'telli kuni', x.target_qty_micro);
      const read = (i) => (i.value.trim() === '' || parseCount(i.value) === 0 ? null : parseQty(i.value) ?? undefined);   // undefined = not a quantity
      lines.push({ x, tr, low, top: top2, read: () => [read(low), read(top2)],
        changed: () => read(low) !== x.min_qty_micro || read(top2) !== x.target_qty_micro });
      const what = el('div', 'lvl-what'); what.append(el('strong', null, x.name), el('span', 'muted', `laos ${formatQty(x.qty_micro, x.uom)}`));
      tr.append(what, a, b); table.append(tr);
    }
    find.addEventListener('input', () => {
      const q = find.value.trim().toLocaleLowerCase('et');
      for (const { x, tr } of lines) tr.hidden = Boolean(q) && !`${x.name} ${x.sku}`.toLocaleLowerCase('et').includes(q);
    });
    const save = el('button', 'primary-btn', 'Salvesta miinimumid'); save.type = 'button'; save.id = 'lvl-save';
    onEnter(table, (from) => { const next = nextField(table, from); if (next) { next.focus(); next.select(); } else save.focus(); });
    press(save, 'click', async () => {
      msg.replaceChildren();
      const send = lines.filter((x) => x.changed());
      const show = (ln, text, input) => { ln.tr.hidden = false; refuse(msg, `${ln.x.name}: ${text}`, input); };
      for (const ln of send) {
        const [low, target] = ln.read();
        if (low === undefined || target === undefined) { show(ln, 'kogus on vigane (nt 10 või 0,5).', low === undefined ? ln.low : ln.top); return; }
        if (target !== null && low === null) { show(ln, 'kirjuta ka, millisest kogusest alates tellida.', ln.low); return; }
        if (target !== null && target < low) { show(ln, '„Telli kuni“ ei saa olla väiksem kui „Telli, kui alla“.', ln.top); return; }
      }
      if (!send.length) { msg.append(stateBox('none', 'Midagi pole muudetud.')); return; }
      try {
        await api('/api/v1/inventory/levels', { method: 'PUT', body: { warehouse_id: wh.id, lines: send.map((ln) => {
          const [low, target] = ln.read();
          return { item_id: ln.x.item_id, min_qty_micro: low, target_qty_micro: target, was_min: ln.x.min_qty_micro, was_target: ln.x.target_qty_micro };
        }) } });
      } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); return; }
      announce('Miinimumid salvestatud');
      await renderLevels(body, `Salvestatud (${send.length}).`);
    });
    const foot = el('div', 'ord-bar lvl-foot'); foot.append(save, msg);
    body.append(top, table, foot);
  }

  /** Owner gate 18.12: a late invoice difference whose goods could not be followed is never
   * booked as cost of goods sold; it is shown here, open, until finance decides. */
  const VARIANCE_REASON = {
    mixed_stock: 'Kaup oli segatud vanema varuga ja läks mitmes suunas',
    supplier_return: 'Osa kaubast tagastati tarnijale',
    unexplained: 'Koguse vähenemine pole laoliikumistest jälitatav',
    too_deep: 'Liikumiste ahel on liiga pikk',
    production_output: 'Tootmise väljund pole üheselt määratud',
    no_inflow: 'Laosse saabumist ei leitud',
    mixed_refund: 'Segatud varust müüdud kaup tuli tagastusega lattu tagasi – pole teada, kumb partii',
    ambiguous_sale_ref: 'Algne müügirida või selle laokanne ei ole üheselt tõendatud',
  };
  function varianceBox(rows) {
    const box = el('section', 'inv-variances'); box.id = 'inv-variances';
    const sum = rows.reduce((a, v) => a + v.amount_cents, 0);
    box.append(el('div', 'section-label', 'Avatud hinnavahed'),
      el('p', 'muted', `Hilinenud ostuarve hinnavahe ${formatEuro(sum)}, mida ei saanud kindlalt kaubaga siduda. `
        + 'Seda ei ole kantud laoväärtusse ega müügikuluks – otsuse teeb raamatupidaja.'));
    const table = el('table', 'sales-table'); const th = el('thead'); const hr = el('tr');
    for (const h of ['Arve', 'Kaup', 'Ladu', 'Summa', 'Põhjus']) hr.append(el('th', null, h));
    th.append(hr); const tb = el('tbody');
    for (const v of rows) {
      const tr = el('tr'); tr.dataset.variance = String(v.id);
      tr.append(el('td', null, v.doc_no), el('td', null, item(v.item_id)?.name || `kaup ${v.item_id}`),
        el('td', null, whName(v.warehouse_id)), el('td', 'num', formatEuro(v.amount_cents)),
        el('td', null, VARIANCE_REASON[v.reason] || v.reason));
      tb.append(tr);
    }
    rowsOf(table, th, tb); box.append(table);
    return box;
  }

  function supplierSource(d, m, itemId) {
    const supplier = st.suppliers.find(x => x.id === d.supplier_id);
    const type = d.doc_type === 'delivery_note' ? 'Saateleht' : 'Ostuarve';
    const panel = el('div', 'movement-document');
    panel.append(el('strong', null, `${type} ${d.doc_no}`),
      el('p', null, `${supplier?.name || 'Tarnija nr ' + d.supplier_id} · ${dayOf(d.doc_date)} · ${whName(d.warehouse_id)}`),
      el('p', null, `Dokumendi netosumma ${formatEuro(d.net_cents)}`));
    // Only a receipt's movement ref_line is a supplier line number.
    // On a revaluation or return it identifies a posting, not an invoice row.
    if (m.kind === 'receipt') {
      const row = d.lines.find(l => l.line_no === m.ref_line && l.item_id === itemId);
      if (row) {
        const product = item(row.item_id);
        panel.append(el('p', 'movement-document-line', `Rida ${row.line_no}: ${product?.name || 'Kaup nr ' + row.item_id} · ` +
          `dokumendil ${formatQty(row.qty_micro, product?.uom || '')} · neto ${formatEuro(row.net_cents)}`));
      } else {
        panel.append(el('p', 'muted', 'Täpset dokumendirida ei leitud.'));
      }
    }
    return panel;
  }

  /** A batch made from goods without a price has no known cost: a sum would leave them out without saying so. */
  const batchCost = (b) => (b.no_price.length ? `omahind teadmata, ostuhind puudub: ${b.no_price.join(', ')}`
    : `omahind ${formatEuro(b.cost_cents)} (${formatEuro(b.unit_cost_cents)}/${UOM_ET[b.uom] || b.uom})`);

  function productionSource(batch) {
    const panel = el('div', 'movement-production');
    panel.dataset.batch = batch.id;
    panel.append(el('strong', null, `Tootmispartii: ${batch.name}`),
      el('p', null, `${when(batch.created_at)} · ${whName(batch.warehouse_id)} · Retsepti versioon ${batch.recipe_version}`),
      el('p', null, `Toodetud ${formatQty(batch.output_qty_micro, batch.uom)} · partii ${batchCost(batch)}`));
    if (batch.stock_entries.length) panel.append(stockEntriesList(batch.stock_entries, false));
    else panel.append(el('p', 'muted', 'Selle partii laokandeid ei leitud.'));
    return panel;
  }

  // The movement already records its exact source. Never search by price, date,
  // or item name. Each source applies its own existing read permissions.
  function movementSource(m, itemId) {
    const sale = m.ref_type === 'sale' && m.kind === 'sale_consumption';
    const refund = m.ref_type === 'refund' && ['refund_restock', 'refund_late_cost'].includes(m.kind);
    const purchase = m.ref_type === 'supplier_document' &&
      ['receipt', 'supplier_return', 'invoice_adjustment', 'cogs_adjustment'].includes(m.kind);
    const production = m.ref_type === 'production' && ['production_consumption', 'production_output'].includes(m.kind);
    if (!m.ref_id || (!sale && !refund && !purchase && !production)) return null;
    const label = sale ? 'Müügitšekk' : refund ? 'Tagastustšekk' : production ? 'Tootmispartii' :
      m.kind === 'supplier_return' ? 'Algne ostudokument' : 'Ostudokument';
    const details = el('details', 'movement-receipt');
    details.dataset.movement = String(m.id);
    details.append(el('summary', null, label));
    const output = el('div'); output.setAttribute('aria-live', 'polite'); details.append(output);
    let loading = false;
    async function load() {
      if (loading) return;
      loading = true;
      output.replaceChildren(el('p', 'muted', 'Laadin dokumenti…'));
      try {
        const ref = encodeURIComponent(m.ref_id);
        const path = purchase ? `/api/v1/inventory/documents/${ref}` :
          production ? `/api/v1/inventory/production/${ref}` : `/api/v1/${sale ? 'sales' : 'refunds'}/${ref}/receipt.txt`;
        const { data } = await api(path);
        output.replaceChildren(purchase ? supplierSource(data, m, itemId) :
          production ? productionSource(data) : el('pre', 'recon-detail', data));
      } catch (e) {
        const retry = el('button', 'secondary-btn', 'Proovi uuesti'); retry.type = 'button';
        retry.addEventListener('click', load);
        output.replaceChildren(stateBox('error', e.status === 403
          ? 'Selle dokumendi vaatamiseks pole õigust.' : errText(e)), retry);
      } finally { loading = false; }
    }
    details.addEventListener('toggle', () => { if (details.open) load(); });
    return details;
  }

  async function renderCard(body) {
    const gen = ++stockGen;
    const r = st.card; here();
    // A live redraw (a sale at the till) must not wipe the pack form someone is typing in: the panel
    // of the same item is kept as it is (typed text, open state, messages); it is built only for a new item.
    const kept = body.querySelector('#inv-packs');
    const reuse = kept && kept.dataset.item === String(r.item_id);
    const [{ data: moves }, packs, use] = await Promise.all([api(`/api/v1/inventory/items/${r.item_id}/card`),
      reuse ? kept : packsPanel(r), reuse ? null : useFold(r)]);
    await pressOver();
    if (gen !== stockGen) return;
    // The panel may have been replaced while the card was being read (a pack was just saved): the one
    // on screen now is the current one, putting ``kept`` back would hide the new pack.
    const shown = body.querySelector('#inv-packs');
    const panel = shown && shown.dataset.item === String(r.item_id) ? shown : packs;
    // Keep an open source document on a live stock refresh, like the pack editor.
    const opened = new Map(reuse ? [...body.querySelectorAll('.movement-receipt[open]')]
      .map(d => [d.dataset.movement, d]) : []);
    // The same item's panel is not even moved: taking it out and putting it back would drop the keyboard
    // focus, and the rest of a half-typed name would go nowhere (F69). Only the table below is new.
    if (panel === shown) while (panel.nextSibling) panel.nextSibling.remove();
    else {
      const back = el('button', 'secondary-btn', '← Laoseis'); back.type = 'button'; back.addEventListener('click', () => { st.card = null; renderStock(body); });
      body.replaceChildren(back, el('div', 'section-label', `Laokaart: ${r.name}`), pricesFold(r), use, panel);
    }
    const table = el('table', 'sales-table inv-card'); const th = el('thead'); const hr = el('tr');
    for (const h of ['Kuupäev', 'Liik', 'Ladu', 'Kogus', 'Väärtus', 'Omahinda (kulu)', 'Alusdokument']) hr.append(el('th', null, h));
    th.append(hr); const tb = el('tbody');
    for (const m of moves) {
      const tr = el('tr'); tr.dataset.kind = m.kind;
      tr.append(el('td', null, when(m.at)), el('td', null, m.ref_type === 'stock_count_late' ? 'Inventuuri parandus: hiljem saabunud varasem kanne' : KIND_ET[m.kind] || m.kind), el('td', null, whName(m.warehouse_id)),
        el('td', 'num', m.qty_micro ? formatQty(m.qty_micro, r.uom) : '—'), costCell(m.value_cents),
        el('td', 'num', m.cogs_cents ? formatEuro(m.cogs_cents) : ''));
      const source = el('td');
      // The papers of another place are refused to its neighbour: no link that only says no (F117).
      const details = m.value_cents == null ? null : opened.get(String(m.id)) || movementSource(m, r.item_id);
      if (details) source.append(details);
      tr.append(source);
      tb.append(tr);
    }
    rowsOf(table, th, tb); body.append(...hiddenNote(moves), table);
  }

  /** What the goods have cost: every purchase, and how the price moved with the same supplier. Read when it is opened. */
  function pricesFold(r) {
    const box = el('details', 'inv-packs'); box.id = 'inv-prices'; const holder = el('div'); let gen = 0;
    box.append(el('summary', null, 'Ostuhinnad'), holder);
    const percent = (bp) => `${bp > 0 ? '+' : '−'}${(Math.abs(bp) / 100).toLocaleString('et-EE', { maximumFractionDigits: 1 })} %`;
    box.addEventListener('toggle', async () => {
      if (!box.open) return;
      const mine = ++gen; if (!holder.firstChild) holder.append(el('p', 'muted', 'Laen…'));
      let data; try { ({ data } = await api(`/api/v1/inventory/items/${r.item_id}/price-history`)); } catch (e) { if (mine === gen) holder.replaceChildren(el('p', 'dialog-error', errText(e))); return; }
      if (mine !== gen) return;
      if (!data.rows.length) { holder.replaceChildren(el('p', 'muted', 'Ühtegi hinnaga ostu veel ei ole.')); return; }
      const who = (id) => st.suppliers.find((x) => x.id === id)?.name || 'tarnija';
      const costs = data.rows.map((x) => x.unit_cost_micro); const last = data.rows[0];
      const say = el('p', null, `Viimati ${unitCost(last.unit_cost_micro, r.uom)} (${dayOf(last.doc_date)}, ${who(last.supplier_id)}).`
        + (data.rows.length > 1 ? ` Odavaim ${unitCost(Math.min(...costs), r.uom)}, kalleim ${unitCost(Math.max(...costs), r.uom)}.` : ''));
      const table = el('table', 'sales-table'); const hr = el('tr'); const th = el('thead'); const tb = el('tbody');
      for (const h of ['Kuupäev', 'Tarnija', 'Dokument', 'Kogus', 'Ühiku hind', 'Muutus']) hr.append(el('th', null, h));
      for (const x of data.rows) {
        const tr = el('tr'); const moved = el('td', 'num', x.change_bp ? percent(x.change_bp) : x.change_bp === 0 ? 'sama' : 'esimene');
        if (x.change_bp >= 500) moved.classList.add('inv-dearer');
        tr.append(el('td', null, dayOf(x.doc_date)), el('td', null, who(x.supplier_id)), el('td', null, x.doc_no),
          el('td', 'num', formatQty(x.qty_micro, r.uom)), el('td', 'num', unitCost(x.unit_cost_micro, r.uom)), moved);
        tb.append(tr);
      }
      th.append(hr); rowsOf(table, th, tb);
      holder.replaceChildren(say, el('p', 'muted', `Ilma käibemaksu ja veota. Muutus on sama tarnija eelmise ostuga võrreldes.${data.more ? ' Näha on viimased ostud.' : ''}`), table);
    });
    return box;
  }

  // Where goods are used, on a page of its own (from „Kaubad“) or folded on the stock card.
  async function renderUse(body, r, goBack) {
    const panel = await usePanel({ id: r.id, name: r.name, uom: r.uom });
    if (!body.isConnected) return;
    const back = el('button', 'secondary-btn', '← Kaubad'); back.type = 'button'; back.id = 'use-back';
    back.addEventListener('click', () => {
      if (work.in(panel)) { refuse(panel.querySelector('#use-msg'), 'Siin on salvestamata muudatusi. Salvesta need või vajuta „Loobu“.'); return; }
      goBack();
    });
    body.replaceChildren(back, el('div', 'section-label', `Kus kasutatakse: ${r.name}`), panel);
  }
  async function useFold(r) {
    const box = el('details', 'inv-packs'); box.id = 'inv-use'; const head = el('summary');
    const count = (n) => { head.textContent = `Kus kasutatakse (${n})`; };
    box.append(head, await usePanel({ id: r.item_id, name: r.name, uom: r.uom }, count));
    return box;
  }

  /** Every recipe with these goods and the quantity in it. The quantity is corrected in place; other goods can take
   * their place in all or some of the recipes. Saved together or not at all, as new versions of the recipes. */
  async function usePanel(r, count = () => {}) {
    const box = el('div', 'use-box');
    const load = async () => (await api(`/api/v1/inventory/items/${r.id}/used-in`)).data;
    const keyOf = (x) => `${x.product_id || ''}/${x.output_item_id || ''}/${x.valid_from}`;
    const draw = (d, note = null, before = null) => {
      count(d.recipes.length + d.offers.length);
      const msg = el('div'); msg.id = 'use-msg'; msg.setAttribute('role', 'status'); if (note) msg.append(note);
      if (d.offers.length) {
        const sold = el('p', null, 'Müüakse otse laost: ');
        d.sold_as.forEach((p, i) => { const b = el('button', 'link-btn row-link', p.name); b.type = 'button'; b.addEventListener('click', () => openProduct(p.product_id)); sold.append(i ? ', ' : '', b); });
        box.replaceChildren(sold);
      } else box.replaceChildren();
      if (!d.recipes.length) { box.append(...(d.offers.length ? [] : [el('p', 'muted', 'Seda kaupa ei kasuta ükski retsept.')]), msg); return; }
      const to = el('select'); to.id = 'use-to'; to.append(option('', `– ei vaheta, jääb ${r.name} –`));
      goodsSelect(to, st.items.filter((x) => x.id !== r.id), { skip: r.id }); if (before) to.value = before.to;
      const other = () => item(Number(to.value)) || null;
      const table = el('table', 'ord-lines use-lines'); const hr = el('tr'); const tb = el('tbody');
      hr.append(el('th', null, 'Retsept'), el('th', 'num', 'Kogus')); const th = el('thead'); th.append(hr);
      const go = el('button', 'primary-btn', 'Salvesta'); go.type = 'button'; go.id = 'use-save';
      let gen = 0; let timer = null;
      const costs = () => {                        // only the answer to the latest quantities is shown; the old sum goes away at once
        const mine = ++gen; clearTimeout(timer);
        timer = setTimeout(async () => {
          const lines = rows.map((x) => x.now()).filter(Boolean); let data = [];
          if (lines.length) { try { ({ data } = await api(`/api/v1/inventory/items/${r.id}/used-in/preview`, { method: 'POST', body: { lines } })); } catch { /* saving tells what is wrong */ } }
          if (mine === gen) for (const x of rows) { const c = data.find((y) => y.recipe_id === x.x.recipe_id); if (c) x.showCost(c); }
        }, 150);
        for (const x of rows) x.cost.textContent = '';
      };
      const rows = d.recipes.map((x) => {
        const tr = el('tr'); tr.dataset.recipe = x.name;
        const own = () => to.value !== '' && Number(to.value) === x.output_item_id;      // a recipe cannot take its own goods
        const tick = el('input'); tick.type = 'checkbox'; tick.checked = true; tick.setAttribute('aria-label', `Vaheta: ${x.name}`);
        const lab = el('label', 'grp-pick use-tick'); lab.append(tick);
        const open = el('button', 'link-btn', x.name); open.type = 'button'; open.setAttribute('aria-label', `Ava retsept: ${x.name}`);
        open.addEventListener('click', () => {
          if (x.product_id) st.recipeOffer = x.product_id; else st.prodItem = x.output_item_id;
          putAside(); st.tab = x.product_id ? 'recipes' : 'production'; st.card = null; render(root);
        });
        const name = el('div', 'use-name'); const c1 = el('td'); c1.append(name);
        const made = x.product_id ? 'ühes portsjonis' : `partii, millest valmib ${exactQty(x.yield_micro, x.output_uom)}`;
        const about = [made, x.loss_bp && `koos kaoga ${lossText(x.loss_bp)} %`, x.later && `kehtib alates ${dayOf(x.valid_from)}`, !x.in_use && 'praegu seda retsepti ei kasutata'].filter(Boolean).join('; ');
        if (about) c1.append(el('div', 'muted', about));
        const c2 = el('td', 'num'); c1.dataset.label = 'Retsept'; c2.dataset.label = 'Kogus';
        if (!x.in_use || !wholeCompany()) { c2.append(el('span', null, exactQty(x.qty_micro, r.uom))); name.append(open); tr.append(c1, c2); tb.append(tr); return null; }
        name.append(lab, open);
        const qty = el('input', 'use-qty'); qty.inputMode = 'decimal'; qty.setAttribute('aria-label', `${x.name}: kogus`);
        const unit = unitPick('use-unit', false); const want = el('span', 'ord-want'); want.append(qty, unit);
        const hint = el('div', 'muted use-hint'); const cost = el('div', 'muted use-hint use-cost'); c2.append(want, hint, cost);
        const uomNow = () => (other() && tick.checked ? other().uom : r.uom);
        let uom = null; let wish = true;           // the person's own tick: it comes back when another goods is chosen
        const read = () => parseQtyIn(qty.value, unit.isSmall());
        const tell = () => {
          const now = read(); const swap = other() && tick.checked; const has = swap && x.others.find((o) => o.item_id === other().id);
          hint.textContent = own() ? 'See ongi kaup, mida siin tehakse.'
            : has && now ? `${other().name} on selles juba ${exactQty(has.qty_micro, uom)}; kokku tuleb ${exactQty(has.qty_micro + now, uom)}.`
              : uom !== r.uom || (now !== null && now !== x.qty_micro) ? `Seni ${exactQty(x.qty_micro, r.uom)}.` : '';
        };
        const sync = () => {
          tick.disabled = own(); tick.checked = wish && !own();
          if (uomNow() !== uom) {                  // a quantity in another unit is never guessed: it is asked for
            uom = uomNow(); unit.set(uom, uom === r.uom && readsSmall(x.qty_micro, uom)); qty.value = uom === r.uom ? inputQty(x.qty_micro, unit.isSmall()) : '';
          }
          tell();
        };
        tick.addEventListener('change', () => { wish = tick.checked; sync(); costs(); });
        qty.addEventListener('input', () => { tell(); costs(); }); unit.addEventListener('change', () => { tell(); costs(); });
        sync();
        const old = before?.rows.get(keyOf(x));
        if (old) { wish = old.tick; sync(); if (old.was === x.qty_micro && old.uom === uom) { unit.set(uom, old.small); qty.value = old.text; tell(); } }
        tr.append(c1, c2); tb.append(tr);
        const per = x.product_id ? '' : `/${UOM_ET[x.output_uom]}`;
        return { x, qty, sync, cost, showCost: (d) => {
          const { now: was, then } = d;
          if (then.cost_cents == null) { cost.textContent = `${then.no_price.join(', ')}: ostuhinda veel ei ole, omahinda ei saa arvutada.`; return; }
          const step = (key, show) => (was[key] == null || was[key] === then[key] ? '' : `${show(was[key])} → `) + show(then[key]);
          const pct = (bp) => `${(bp / 100).toLocaleString('et-EE', { maximumFractionDigits: 1 })}\u00a0%`;
          cost.textContent = `Omahind ${step('cost_cents', (c) => formatEuro(c) + per)}${then.food_cost_bp == null ? '' : `, toorainekulu ${step('food_cost_bp', pct)}`}`;
        }, now: () => { const q = read(); const swap = other() && tick.checked; return q === null ? null : { recipe_id: x.recipe_id, item_id: swap ? other().id : r.id, qty_micro: q }; },
          state: () => ({ tick: wish, was: x.qty_micro, uom, small: unit.isSmall(), text: qty.value }),
          line: () => {
            const swap = other() && tick.checked; const q = read();
            if (q === null) throw wrong(`${x.name}: ${qty.value.trim() ? `„${qty.value.trim()}“ ei ole kogus. Kirjuta näiteks 0,5.` : 'kogus puudub.'}`, qty);
            return swap || q !== x.qty_micro ? { recipe_id: x.recipe_id, item_id: swap ? other().id : r.id, qty_micro: q } : null;
          } };
      }).filter(Boolean);
      table.append(th, tb);
      const ticks = () => { for (const c of table.querySelectorAll('.use-tick')) c.hidden = !other(); };      // only when there is a swap
      to.addEventListener('change', () => { msg.replaceChildren(); ticks(); rows.forEach((x) => x.sync()); costs(); }); ticks(); costs();
      onEnter(table, (from) => { const all = rows.map((x) => x.qty); const next = all[all.indexOf(from) + 1]; if (next) { next.focus(); next.select(); } else go.focus(); });
      const off = el('button', 'secondary-btn', 'Loobu'); off.type = 'button'; off.id = 'use-cancel';
      off.addEventListener('click', () => { work.settle(box); draw(d); });
      press(go, 'click', async () => {
        msg.replaceChildren();
        try {
          const lines = rows.map((x) => x.line()).filter(Boolean);
          if (!lines.length) { refuse(msg, to.value ? 'Märgi vähemalt üks retsept.' : 'Midagi ei ole muudetud. Vali uus kaup või muuda kogust.', to.value ? null : to); return; }
          const { data } = await api(`/api/v1/inventory/items/${r.id}/used-in`, { method: 'POST', body: { lines } });
          const text = to.value && lines.some((x) => x.item_id !== r.id) ? `Vahetatud: ${r.name} → ${other().name}. ` : '';
          const ok = `${text}Muudetud retsepte: ${data.changed}. Varasemad müügid ei muutu.`;
          work.settle(box); announce(ok); draw(data, stateBox('ok', ok)); box.querySelector('#use-msg').scrollIntoView({ block: 'nearest' });
        } catch (e) {
          if (e instanceof ApiError && /a recipe was changed meanwhile/.test(e.message)) {      // fresh rows; what was typed for the others stays
            const typed = { to: to.value, rows: new Map(rows.map((x) => [keyOf(x.x), x.state()])) };
            try { draw(await load(), stateBox('error', errText(e)), typed); work.add(box.querySelector('.use-qty')); return; } catch { /* the first refusal is shown */ }
          }
          msg.replaceChildren(stateBox('error', errText(e))); if (e.input) wrongField(e.input);
        }
      });
      const acts = el('div', 'edit-actions'); acts.append(go, ...(rows.length ? [off] : []));
      const swap = el('div', 'ord-bar'); swap.append(field('Vaheta teise kauba vastu', to));
      const fresh = newIngredient((made) => { addNewGoods(box); to.value = String(made.id); to.dispatchEvent(new Event('change', { bubbles: true })); });
      swap.append(fresh);
      if (rows.length) box.append(swap, table, msg, el('p', 'muted', 'Muudatus kehtib tänasest kõigis kohtades. Varem müüdu ja tehtu ei muutu.'),
        acts);
      else box.append(table, msg, ...(wholeCompany() ? [] : [everywhere()]));
    };
    draw(await load());
    return box;
  }

  // P1: how this item is bought. Folded away until needed (progressive disclosure); the size of
  // a pack never changes once made (old invoice lines stay true), so only the name and "in use".
  async function packsPanel(r) {
    const { data: all } = await api(`/api/v1/inventory/items/${r.item_id}/packs?include_inactive=true`);
    const box = el('details', 'inv-packs'); box.id = 'inv-packs'; box.dataset.item = String(r.item_id);
    const live = all.filter((x) => x.active);
    box.append(el('summary', null, `Pakendid ja koodid (${live.length})`));
    const supName = (id) => st.suppliers.find((x) => x.id === id)?.name || '';
    const list = el('ul', 'inv-pack-list');
    for (const x of all) {
      const li = el('li'); li.dataset.pack = x.name;
      const codes = [x.barcode && `ribakood ${x.barcode}`, x.supplier_sku && `${supName(x.supplier_id)} kood ${x.supplier_sku}`]
        .filter(Boolean).join(' · ');
      li.append(el('span', x.active ? null : 'muted', `${x.name} = ${formatQty(x.qty_micro, r.uom)}${codes ? ` · ${codes}` : ''}${x.active ? '' : ' (ei kasutata)'}`));
      const tog = el('button', 'secondary-btn', x.active ? 'Lõpeta kasutus' : 'Võta uuesti kasutusse'); tog.type = 'button';
      press(tog, 'click', async () => {
        await api(`/api/v1/inventory/packs/${x.id}`, { method: 'PUT', body: { active: !x.active } });
        packCache.delete(r.item_id); box.replaceWith(await packsPanel(r)); document.getElementById('inv-packs').open = true;
      });
      if (wholeCompany()) li.append(tog); list.append(li);
    }
    if (!all.length) list.append(el('li', 'muted', 'Pakendeid pole. Lisa, kui kaup tuleb kotis, kastis või pudelis.'));
    const f = el('form', 'inv-pack-form'); f.noValidate = true;
    const name = el('input'); name.id = 'pack-name'; name.placeholder = 'nt Kott 25 kg';
    const size = el('input'); size.id = 'pack-size'; size.inputMode = 'decimal';
    const code = el('input'); code.id = 'pack-barcode'; code.inputMode = 'numeric'; code.autocomplete = 'off';
    const sup = el('select'); sup.id = 'pack-supplier'; sup.append(option('', '– kõik tarnijad –'), ...st.suppliers.map((x) => option(x.id, x.name)));
    const sku = el('input'); sku.id = 'pack-sku'; sku.autocomplete = 'off';
    const err = el('div', 'dialog-error'); err.setAttribute('role', 'alert');
    const sizeUnit = unitPick('pack-unit', false); sizeUnit.id = 'pack-unit'; sizeUnit.set(r.uom);
    const sizeBox = el('span', 'qty-with-unit'); sizeBox.append(size, sizeUnit, unitEcho(size, sizeUnit, () => r.uom));
    const add = el('button', 'primary-btn', 'Lisa pakend'); add.type = 'submit'; add.id = 'pack-add';
    f.append(field('Nimi', name), field('Suurus', sizeBox), field('Ribakood (valikuline)', code),
      field('Tarnija (valikuline)', sup), field('Tarnija tootekood (valikuline)', sku), err, add);
    press(f, 'submit', async (ev) => {
      ev.preventDefault(); err.textContent = '';
      try {
        const q = parseQtyIn(size.value, sizeUnit.isSmall());
        if (!name.value.trim()) throw wrong('Sisesta pakendi nimi.', name);
        if (q === null) throw wrong('Suurus on vigane (nt 25 või 0,5).', size);
        if (code.value.trim() && !/^\d{1,32}$/.test(code.value.trim())) throw wrong('Ribakood koosneb ainult numbritest.', code);
        if (sku.value.trim() && !sup.value) throw wrong('Tarnija koodi jaoks vali tarnija.', sup);
        await api(`/api/v1/inventory/items/${r.item_id}/packs`, { method: 'POST', body: {
          name: name.value.trim(), qty_micro: q, barcode: code.value.trim() || null,
          supplier_id: sup.value ? Number(sup.value) : null, supplier_sku: sku.value.trim() || null } });
        packCache.delete(r.item_id); announce('Pakend lisatud');
        const fresh = await packsPanel(r); box.replaceWith(fresh); fresh.open = true;
      } catch (e) {
        err.textContent = errText(e); if (e.input) wrongField(e.input);
      }
    });
    box.append(list, f);
    return box;
  }

  // ------------------------------------------------------------- recipes

  // ---------------------------------------------------------------- transfers (#14)
  // Goods from one warehouse to another at average cost. The server refuses more than is on
  // hand. One Idempotency-Key per filled-in form: a retry after a lost answer moves nothing twice.

  let transferKey = null;
  const refused = (e) => e instanceof ApiError && e.status > 0 && e.status < 500;      // the server answered: nothing was booked

  async function renderTransfers(body, flash) {
    const [{ data: done }, { data: stock }] = await Promise.all([api('/api/v1/inventory/transfers'), api('/api/v1/inventory/stock')]);
    body.replaceChildren(el('div', 'section-label', 'Liikumised ladude vahel'),
      el('p', 'muted', 'Kaup liigub keskmise omahinnaga: laovaru väärtus kokku ei muutu ja kulusse ei lähe midagi. ' +
        'Rohkem kui laos on, liigutada ei saa.'));
    if (flash) body.append(stateBox('ok', flash));
    if (st.warehouses.length < 2) { body.append(stateBox('none', 'Liikumiseks on vaja vähemalt kahte ladu (iga uus koht saab oma lao).')); return; }
    transferKey = transferKey || newKey();
    const from = el('select'); from.id = 'tr-from'; const to = el('select'); to.id = 'tr-to';
    const mayAct = fillOwn(from);
    const other = st.warehouses.find((w) => String(w.id) !== from.value);
    to.append(...st.warehouses.map((w) => option(w.id, w.name, w === other)));
    const it = el('select'); it.id = 'tr-item';
    it.append(option('', '– vali kaup –', true)); goodsSelect(it, st.items); onlyOne(it); remember('tr-from', from); remember('tr-to', to);
    const amount = qtyBox('tr', it); const { qty } = amount;
    const msg = el('div'); msg.setAttribute('role', 'status'); msg.id = 'tr-msg';
    const past = earlier('tr-when', 'Juhtus varem?', 'Millal liigutati');
    const go = el('button', 'primary-btn', 'Liiguta'); go.type = 'button'; go.id = 'tr-save'; go.disabled = !mayAct;
    const more = el('button', 'secondary-btn', 'Lisa veel kaup'); more.type = 'button'; more.id = 'tr-more'; more.disabled = !mayAct;
    enterPresses([qty], go);
    // One goods is moved with one press. Several: „Lisa veel kaup“ puts the filled line on the list, all go together or none.
    const lines = []; const list = el('table', 'ord-lines tr-lines'); list.hidden = true;
    const have = (id) => stock.find((x) => x.item_id === id && String(x.warehouse_id) === from.value)?.qty_micro ?? 0;
    const hint = el('small', 'use-hint tr-have'); hint.id = 'tr-have'; hint.setAttribute('aria-live', 'polite');
    const showHave = () => { const x = item(Number(it.value)); hint.textContent = x ? `Laos ${formatQty(have(x.id), x.uom)}` : ''; };
    const drawLines = (short = []) => {
      list.hidden = !lines.length; go.textContent = lines.length ? 'Liiguta kõik' : 'Liiguta';
      const hr = el('tr'); for (const h of ['Kaup', 'Kogus', 'Laos', '']) hr.append(el('th', ['Kogus', 'Laos'].includes(h) ? 'num' : null, h));
      const th = el('thead'); th.append(hr); const tb = el('tbody');
      for (const ln of lines) {
        const x = item(ln.item_id); const tr = el('tr'); tr.dataset.item = x.sku; tr.classList.toggle('short', short.includes(x.id));
        const q = el('td', 'num', formatQty(ln.qty_micro, x.uom)); q.dataset.label = 'Kogus';
        const h = el('td', 'num', formatQty(have(x.id), x.uom)); h.dataset.label = 'Laos';
        const edit = el('button', 'secondary-btn', 'Muuda'); const off = el('button', 'secondary-btn', 'Eemalda');
        for (const [btn, word] of [[edit, 'Muuda'], [off, 'Eemalda']]) { btn.type = 'button'; btn.setAttribute('aria-label', `${word}: ${x.name}`); }
        const drop = () => { lines.splice(lines.indexOf(ln), 1); msg.replaceChildren(); drawLines(); };
        off.addEventListener('click', () => { drop(); it.focus(); });
        edit.addEventListener('click', () => {
          if ((it.value || qty.value.trim()) && !take()) return;                    // what stands in the fields goes on the list first
          drop(); it.value = String(x.id); it.dispatchEvent(new Event('change', { bubbles: true })); qty.value = ln.typed; amount.unit.value = ln.unit;
          qty.dispatchEvent(new Event('input', { bubbles: true })); qty.focus(); qty.select();
        });
        const acts = el('td', 'item-acts'); acts.append(edit, off); tr.append(el('td', null, x.name), q, h, acts); tb.append(tr);
      }
      list.replaceChildren(th, tb);
    };
    /** The filled fields as a line of the list; false (and the reason on the page) when something is missing. */
    function take() {
      const q = amount.read(); const id = Number(it.value);
      if (!it.value) { refuse(msg, 'Vali kaup.', it); return false; }        // never the first of the list by itself (F158)
      if (q === null) { refuse(msg, 'Kogus on vigane (nt 4 või 0,5).', qty); return false; }
      if (lines.some((x) => x.item_id === id)) { refuse(msg, `${item(id).name} on juba nimekirjas. Muuda seda rida.`, it); return false; }
      if (lines.length >= 50) { refuse(msg, 'Korraga saab liigutada kuni 50 kaupa. Liiguta need ja jätka siis.', it); return false; }
      lines.push({ item_id: id, qty_micro: q, typed: qty.value, unit: amount.unit.value });
      it.value = ''; it.dispatchEvent(new Event('change', { bubbles: true })); qty.value = ''; qty.dispatchEvent(new Event('input', { bubbles: true }));
      msg.replaceChildren(); drawLines(); return true;
    }
    it.addEventListener('change', showHave); from.addEventListener('change', () => { showHave(); drawLines(); }); showHave();
    more.addEventListener('click', () => { if (take()) it.focus(); });
    press(go, 'click', async () => {
      if (from.value === to.value) { refuse(msg, 'Vali kaks erinevat ladu.', to); return; }
      const alone = !lines.length;
      if ((alone || it.value || qty.value.trim()) && !take()) return;
      const back = () => { if (alone && lines.length) { const ln = lines.pop(); drawLines(); it.value = String(ln.item_id); it.dispatchEvent(new Event('change', { bubbles: true }));
        qty.value = ln.typed; amount.unit.value = ln.unit; qty.dispatchEvent(new Event('input', { bubbles: true })); } };
      const sent = lines.map(({ item_id, qty_micro }) => ({ item_id, qty_micro }));
      go.disabled = true; more.disabled = true;
      try {
        const { data } = await api('/api/v1/inventory/transfers', { method: 'POST', headers: { 'Idempotency-Key': transferKey },
          body: { from_warehouse_id: Number(from.value), to_warehouse_id: Number(to.value), lines: sent, happened_at: past.iso() } });
        transferKey = null;
        announce('Kaup liigutatud');
        const what = data.lines.map((l) => `${formatQty(l.qty_micro, l.uom)} ${l.name}`).join(', ');
        await renderTransfers(body, `Liigutatud ${what}: ${whName(data.from_warehouse_id)} → ${whName(data.to_warehouse_id)} (${formatEuro(data.value_cents)}).`);
        body.querySelector('#tr-item')?.focus();
      } catch (e) {
        go.disabled = false; more.disabled = false;
        // A refusal changes nothing; a new attempt with changed input gets a new key (F94: at once, on this form).
        if (refused(e)) transferKey = newKey();
        const short = shortOf(e);
        if (alone) back(); else drawLines(short);
        refuse(msg, short.length && !alone ? `Laos pole nii palju: ${short.map((id) => item(id)?.name).join(', ')}. Midagi ei liigutatud.` : errText(e),
          alone && short.length ? qty : null);
      }
    });
    const form = el('div', 'inv-form transfer-form move-form');
    const goods = field('Kaup', it); goods.append(hint);
    form.append(field('Kust', from), field('Kuhu', to), goods, field('Kogus', amount.box), more, list, go, past.box, msg);
    body.append(form);
    if (!done.length) { body.append(el('p', 'muted-p', 'Liikumisi pole veel tehtud.')); return; }
    const table = el('table', 'sales-table inv-transfers'); table.dataset.find = 'otsi liikumist'; const th = el('thead'); const hr = el('tr');
    for (const h of ['Kuupäev', 'Kust', 'Kuhu', 'Kaup', 'Väärtus', '']) hr.append(el('th', null, h));
    th.append(hr); const tb = el('tbody');
    for (const t of done) {
      const tr = el('tr'); tr.dataset.transfer = t.id;
      tr.append(el('td', null, dayOf(t.business_date)), el('td', null, whName(t.from_warehouse_id)), el('td', null, whName(t.to_warehouse_id)),
        el('td', null, t.lines.map((l) => `${l.name} ${formatQty(l.qty_micro, l.uom)}`).join(', ')), costCell(t.value_cents));
      const paper = el('button', 'secondary-btn tr-print', 'Saateleht'); paper.type = 'button'; paper.title = 'Prindi saateleht';
      paper.addEventListener('click', () => printSheet({ name: 'Saateleht', facts: [['Kuupäev', dayOf(t.business_date)], ['Kust', whName(t.from_warehouse_id)], ['Kuhu', whName(t.to_warehouse_id)]],
        heads: ['Kaup', 'Kogus'], rows: t.lines.map((l) => [l.name, formatQty(l.qty_micro, l.uom)]), signs: ['Andis välja', 'Võttis vastu'] }));
      const last = el('td'); last.append(paper); tr.append(last);
      tb.append(tr);
    }
    rowsOf(table, th, tb); body.append(...hiddenNote(done), table);
  }

  // ---------------------------------------------------------------- write-offs (#60 S1)
  // Goods off the stock without a sale (spoiled, broken, staff meal ...). They leave at average
  // cost and are an expense, not cost of goods sold. One Idempotency-Key per filled-in form.

  let writeOffKey = null;

  async function renderWriteOffs(body, flash) {
    const { data: done } = await api('/api/v1/inventory/write-offs');
    body.replaceChildren(el('div', 'section-label', 'Mahakandmine'),
      el('p', 'muted', 'Riknenud, purunenud või ära söödud kaup läheb laost välja keskmise omahinnaga. ' +
        'See on kulu, mitte müüdud kauba kulu. Menüütoote mahakandmine võtab laost selle retsepti koostisosad.'));
    if (flash) body.append(stateBox('ok', flash));
    writeOffKey = writeOffKey || newKey();
    const wh = el('select'); wh.id = 'wo-wh';
    const mayAct = fillOwn(wh);
    const what = el('select'); what.id = 'wo-item'; what.setAttribute('aria-label', 'Mahakantav kaup');
    const g2 = el('optgroup'); g2.label = 'Menüütoode (portsjonid)'; g2.dataset.after = 'goods';
    for (const o of st.offers.filter((o) => o.stock_mode !== 'none')) g2.append(option(`p${o.id}`, `${o.name} (portsjon)`));
    what.append(option('', '– vali kaup –', true)); if (g2.children.length) what.append(g2);
    goodsSelect(what, st.items, { prefix: 'i' }); onlyOne(what);
    const qty = el('input'); qty.id = 'wo-qty'; qty.inputMode = 'decimal'; qty.placeholder = 'nt 2 või 0,5';
    const unit = unitPick('wo-unit', false); unit.id = 'wo-unit';
    const woUom = () => (what.value.startsWith('i') ? item(Number(what.value.slice(1)))?.uom : null);
    const echo = unitEcho(qty, unit, woUom);
    const showUnit = () => { unit.set(woUom()); echo.show(); };
    what.addEventListener('change', showUnit); showUnit();
    const qtyCell = el('span', 'qty-with-unit'); qtyCell.append(qty, unit, echo);
    const reason = el('select'); reason.id = 'wo-reason';
    for (const [k, label] of Object.entries(REASON_ET)) reason.append(option(k, label, k === 'spoiled'));
    remember('wo-wh', wh); remember('wo-reason', reason);
    const note = el('input'); note.id = 'wo-note'; note.maxLength = 300; note.placeholder = 'selgitus (muu puhul kohustuslik)';
    const msg = el('div'); msg.setAttribute('role', 'status'); msg.id = 'wo-msg';
    const past = earlier('wo-when', 'Juhtus varem?', 'Millal juhtus');
    const go = el('button', 'primary-btn', 'Kanna maha'); go.type = 'button'; go.id = 'wo-save'; go.disabled = !mayAct;
    enterPresses([qty, note], go);
    press(go, 'click', async () => {
      if (!what.value) { refuse(msg, 'Vali kaup.', what); return; }
      const offer = what.value.startsWith('p'); const id = Number(what.value.slice(1));
      let line;
      if (offer) {
        const n = Number(qty.value.trim());
        if (!Number.isInteger(n) || n < 1) { refuse(msg, 'Portsjonite arv on täisarv (nt 2).', qty); return; }
        line = { product_id: id, quantity: n };
      } else {
        const q = parseQtyIn(qty.value, unit.isSmall());
        if (q === null) { refuse(msg, 'Kogus on vigane (nt 2 või 0,5).', qty); return; }
        line = { item_id: id, qty_micro: q };
      }
      if (reason.value === 'other' && !note.value.trim()) { refuse(msg, 'Kirjuta, mis juhtus.', note); return; }
      go.disabled = true;
      try {
        const { data } = await api('/api/v1/inventory/write-offs', { method: 'POST', headers: { 'Idempotency-Key': writeOffKey },
          body: { warehouse_id: Number(wh.value), reason: reason.value, note: note.value.trim() || null, lines: [line], happened_at: past.iso() } });
        writeOffKey = null;
        announce('Kaup maha kantud');
        const neg = data.lines.some((l) => l.negative_stock) ? ' Laoseis läks miinusesse – kontrolli laoseisu või tee inventuur.' : '';
        await renderWriteOffs(body, `Maha kantud: ${data.lines.map((l) => `${l.name} ${formatQty(l.qty_micro, l.uom)}`).join(', ')} (${formatEuro(data.value_cents)}).${neg}`);
        body.querySelector('#wo-item')?.focus();
      } catch (e) {
        go.disabled = false;
        if (refused(e)) writeOffKey = newKey();
        msg.replaceChildren(stateBox('error', errText(e)));
      }
    });
    const form = el('div', 'inv-form transfer-form writeoff-form');
    form.append(field('Ladu', wh), field('Kaup', what), field('Kogus', qtyCell), field('Põhjus', reason), field('Selgitus', note), go, past.box, msg);
    body.append(form);
    if (!done.length) { body.append(el('p', 'muted-p', 'Mahakandmisi pole veel tehtud.')); return; }
    const table = el('table', 'sales-table inv-writeoffs'); table.dataset.find = 'otsi mahakandmist'; const th = el('thead'); const hr = el('tr');
    for (const h of ['Kuupäev', 'Ladu', 'Põhjus', 'Kaup', 'Väärtus', 'Kes']) hr.append(el('th', null, h));
    th.append(hr); const tb = el('tbody');
    for (const w of done) {
      const tr = el('tr'); tr.dataset.writeOff = w.id;
      tr.append(el('td', null, dayOf(w.business_date)), el('td', null, whName(w.warehouse_id)),
        el('td', null, `${REASON_ET[w.reason] || w.reason}${w.note ? `: ${w.note}` : ''}`),
        el('td', null, w.lines.map((l) => `${l.name} ${formatQty(l.qty_micro, l.uom)}`).join(', ')),
        el('td', 'num', formatEuro(w.value_cents)), el('td', null, w.created_by));
      tb.append(tr);
    }
    rowsOf(table, th, tb); body.append(table);
  }

  // ---------------------------------------------------------------- stocktake (#60 S1)
  // A count of one warehouse at a moment. Counting is blind by default (the book quantity is not
  // shown, so it does not lead the counter). Posting books counted − book-at-that-moment on the
  // current stock; sales after the moment stay. Uncounted rows change nothing.

  const STATUS_ET = { draft: 'Pooleli', posted: 'Kinnitatud', cancelled: 'Tühistatud' };
  /** The goods of this document were counted meanwhile: were they on the shelf then? One press answers. */
  function cameWhen(counted, book) {
    const box = el('div', 'inv-came'); const say = el('div'); say.setAttribute('role', 'status');
    const first = counted.map((x) => x.counted_at).sort()[0];
    const names = counted.map((x) => `${x.name} (${when(x.counted_at)})`).join(', ');
    const past = earlier(null, 'Tean täpset aega', 'Kaup jõudis kohale');
    const answer = (text, cls, at) => { const b = el('button', `secondary-btn ${cls}`, text); b.type = 'button';
      press(b, 'click', async () => { try { await book({ happened_at: at() }); } catch (e) { say.replaceChildren(stateBox('error', errText(e))); } }); return b; };
    const exact = answer('Kinnita selle ajaga', 'inv-came-exact', () => past.iso() || new Date().toISOString());
    exact.hidden = true; past.box.querySelector('.when-open').addEventListener('click', () => { exact.hidden = false; });
    const acts = el('div', 'inv-draft-actions');
    acts.append(answer('Jah, kaup oli juba loetud', 'inv-came-before', () => first), answer('Ei, kaup tuli pärast', 'inv-came-after', () => new Date().toISOString()), past.box, exact);
    box.append(stateBox('unconfirmed', `Need kaubad on vahepeal inventuuris üle loetud: ${names}. Kas selle arve kaup oli siis juba riiulis?`), acts, say);
    return box;
  }

  /** Booked now, happened earlier: closed until somebody needs it, so the ordinary way has no extra field (F156). */
  function earlier(id, ask, label) {
    const box = el('div', 'when-box'); const at = el('input'); at.type = 'datetime-local'; at.id = id;
    const open = el('button', 'secondary-btn when-open', ask); open.type = 'button'; const f = field(label, at); f.hidden = true;
    open.addEventListener('click', () => { open.hidden = true; f.hidden = false; at.focus(); });
    box.append(open, f);
    return { box, iso: () => (f.hidden || !at.value ? null : typedMoment(at.value)) };
  }


  async function renderCounts(body, flash) {
    const { data: counts } = await api('/api/v1/inventory/counts');
    body.replaceChildren(el('div', 'section-label', 'Inventuur'),
      el('p', 'muted', 'Loe kaup riiul riiuli haaval üle. Müüa võib samal ajal: iga kaupa võrreldakse selle hetke laoseisuga, mil sa selle lugesid.'));
    if (flash) body.append(stateBox('ok', flash));
    const opening = el('button', 'secondary-btn', 'Alginventuur'); opening.type='button'; opening.id='opening-stock-button';
    opening.addEventListener('click', () => renderOpeningStock(body,{api,el,field,stateBox,announce,errText,fillOwn,goodsSelect,items:st.items,whName,formatQty,parseQty,wholeCompany,back:()=>renderCounts(body)}));
    body.append(opening);
    const wh = el('select'); wh.id = 'cnt-wh';
    const mayAct = fillOwn(wh);
    const note = el('input'); note.id = 'cnt-note'; note.maxLength = 300; note.placeholder = 'nt kuu lõpp';
    const msg = el('div'); msg.setAttribute('role', 'status'); msg.id = 'cnt-msg';
    const past = earlier('cnt-when', 'Loetud varem paberile?', 'Millal loeti');
    const go = el('button', 'primary-btn', 'Alusta inventuuri'); go.type = 'button'; go.id = 'cnt-new'; go.disabled = !mayAct;
    remember('cnt-wh', wh); enterPresses([note], go);
    press(go, 'click', async () => {
      go.disabled = true;
      try {
        const { data } = await api('/api/v1/inventory/counts', { method: 'POST', body: { warehouse_id: Number(wh.value), note: note.value.trim() || null, as_of: past.iso() } });
        st.count = { id: data.id, blind: true };
        announce('Inventuur alustatud');
        await renderCount(body);
      } catch (e) {
        go.disabled = false;
        msg.replaceChildren(stateBox('error', errText(e)));
      }
    });
    const form = el('div', 'inv-form transfer-form count-form');
    form.append(field('Ladu', wh), field('Märkus', note), go, past.box, msg);
    body.append(form);
    if (!counts.length) { body.append(el('p', 'muted-p', 'Inventuure pole veel tehtud.')); return; }
    const table = el('table', 'sales-table inv-counts'); const th = el('thead'); const hr = el('tr');
    for (const h of ['Loendushetk', 'Ladu', 'Olek', 'Ülejääk', 'Puudujääk', 'Märkus', '']) hr.append(el('th', null, h));
    th.append(hr); const tb = el('tbody');
    for (const c of counts) {
      const tr = el('tr'); tr.dataset.count = c.id; tr.dataset.status = c.status;
      const open = el('button', 'secondary-btn cnt-open', c.status === 'draft' ? 'Jätka' : 'Vaata'); open.type = 'button';
      open.addEventListener('click', () => { st.count = { id: c.id, blind: c.status === 'draft' }; renderCount(body); });
      const td = el('td'); td.append(open);
      tr.append(el('td', null, when(c.as_of)), el('td', null, whName(c.warehouse_id)), el('td', null, STATUS_ET[c.status] || c.status),
        el('td', 'num', c.status === 'posted' ? formatEuro(c.gain_cents) : '–'), el('td', 'num', c.status === 'posted' ? formatEuro(c.loss_cents) : '–'),
        el('td', null, c.note || ''), td);
      tb.append(tr);
    }
    rowsOf(table, th, tb); body.append(table);
  }

  const PENDING_POLL_MS = 1000; const PENDING_TRIES = 20;     // sales normally reach the stock within seconds
  const pause = (ms) => new Promise((done) => { setTimeout(done, ms); });

  const orDash = (v, show) => (v === null || v === undefined ? '–' : show(v));
  const bookCells = (ln) => [
    el('td', 'num cnt-book', orDash(ln.book_qty_micro, (v) => formatQty(v, ln.uom))),
    el('td', 'num cnt-diff', orDash(ln.adjustment_qty_micro, (v) => formatQty(v, ln.uom))),
    el('td', 'num cnt-value', orDash(ln.adjustment_value_cents, formatEuro))];
  const summaryText = (sum, blind) => `Ridu ${sum.lines}, loetud ${sum.counted}, lugemata ${sum.uncounted}` +
    (blind ? '' : ` · ülejääk ${formatEuro(sum.gain_cents)}, puudujääk ${formatEuro(sum.loss_cents)}, kokku ${formatEuro(sum.net_cents)}`);

  /** Sales made before the count are still on their way to the stock, so the shown differences are not
   * final. Say so, and update only the book columns when they arrive: typed quantities stay. */
  async function followBook(c, sumLine, take) {
    const note = stateBox('unconfirmed', 'Viimased müügid jõuavad alles laoseisu. Vahed uuenevad ise.');
    note.classList.add('cnt-pending'); sumLine.after(note);
    for (let i = 0; i < PENDING_TRIES; i += 1) {
      await pause(PENDING_POLL_MS);
      if (!note.isConnected) return;
      let now;
      try { ({ data: now } = await api(`/api/v1/inventory/counts/${c.id}`)); } catch { continue; }
      if (!note.isConnected || now.status !== 'draft') return;
      take(now);
      if (!now.pending_stock_events) { note.remove(); return; }
    }
    note.textContent = 'Mõni müük pole ikka veel laoseisu jõudnud. Näidatud vahed ei ole lõplikud.';
  }

  let countGen = 0;

  async function renderCount(body, flash) {
    const gen = ++countGen; const opened = st.count;
    const blind = opened.blind;
    const { data: c } = await api(`/api/v1/inventory/counts/${opened.id}${blind ? '?blind=true' : ''}`);
    if (gen !== countGen || st.count !== opened) return;           // F85: a newer view was opened meanwhile
    const draft = c.status === 'draft';
    saver?.stop(); saver = null;
    body.replaceChildren();
    const back = el('button', 'secondary-btn', '← Kõik inventuurid'); back.type = 'button'; back.id = 'cnt-back';
    // What was counted goes into the count before the page changes; it moves no stock (a count in progress).
    const leave = async () => (!draft || saveAll());
    press(back, 'click', async () => { if (await leave() && st.count === opened) { work.settle(body); st.count = null; await renderCounts(body); } });
    const head = el('div', 'back-head'); body.append(head);
    head.append(back, el('div', 'section-label', `Inventuur: ${whName(c.warehouse_id)} · ${c.as_you_go ? 'algus' : 'loetud'} ${when(c.as_of)} · ${STATUS_ET[c.status] || c.status}`));
    if (c.note) body.append(el('p', 'muted', c.note));
    if (flash) body.append(stateBox('ok', flash));
    const msg = el('div'); msg.setAttribute('role', 'status'); msg.id = 'cnt-view-msg';
    const table = el('table', 'sales-table inv-count-lines'); const th = el('thead'); const hr = el('tr');
    const heads = ['Kaup', 'Loetud'];
    if (!blind) heads.push('Arvel', 'Vahe', 'Väärtus');
    for (const h of heads) hr.append(el('th', null, h));
    th.append(hr); const tb = el('tbody');
    const sumLine = el('p', 'muted cnt-summary', summaryText(c.summary, blind));
    const rows = c.lines.map((ln) => countRow(ln));
    tb.append(...rows.map((r) => r.tr));

    /** One item: how many cases, how many loose, together. ``line()`` is what the server gets, null if it is not a number. */
    function countRow(ln) {
      const tr = el('tr'); tr.dataset.item = ln.sku;
      const cell = el('td'); const row = { ln, tr };
      if (draft) {
        const box = el('div', 'cnt-cell'); const unit = UOM_ET[ln.uom] || ln.uom;
        const qtyIn = (cls, label, aria) => {
          const input = el('input', cls); input.inputMode = 'decimal'; input.dataset.item = String(ln.item_id); input.setAttribute('aria-label', aria);
          const w = el('span', 'cnt-part'); w.append(input, el('span', 'muted', label)); box.append(w); return input;
        };
        const sizes = new Set();
        row.packs = ln.packs.filter((p) => !sizes.has(p.qty_micro) && sizes.add(p.qty_micro)).slice(0, 2)
          .map((p) => ({ p, input: qtyIn('cnt-pack', p.name, `${ln.name} loetud: ${p.name}`) }));
        const inp = qtyIn('cnt-qty', unit, `${ln.name} loetud kogus (${unit})`); row.inp = inp;
        const zl = el('label', 'cnt-zero'); const z = el('input'); z.type = 'checkbox'; z.className = 'cnt-zero-ok';
        zl.append(z, el('span', null, 'jah, 0'));
        const total = el('span', 'muted cnt-total');
        const at = el('span', 'muted cnt-at'); box.append(total, at, zl); cell.append(box);
        row.at = (iso) => { at.textContent = iso ? `loetud ${lately(iso)}` : ''; };
        row.inputs = [...row.packs.map((x) => x.input), inp];
        row.bad = () => row.inputs.find((i) => parseCount(i.value) === null || (i !== inp && i.value.trim() && !/^\d{1,6}$/.test(i.value.trim())));
        row.total = () => (row.inputs.every((i) => i.value.trim() === '') ? null
          : row.packs.reduce((n, x) => n + (parseCount(x.input.value) || 0) / 1_000_000 * x.p.qty_micro, parseCount(inp.value) || 0));
        row.line = () => (row.bad() ? null : { item_id: ln.item_id, counted_qty_micro: row.total(), confirm_zero: row.total() === 0 && z.checked });
        const look = () => {
          const l = row.line(); zl.hidden = l?.counted_qty_micro !== 0;
          total.textContent = l?.counted_qty_micro && row.packs.some((x) => x.input.value.trim()) ? `= ${formatQty(l.counted_qty_micro, ln.uom)}` : '';
        };
        row.fill = (x) => {
          for (const p of row.packs) p.input.value = '';
          inp.value = x.counted_qty_micro === null ? '' : inputQty(x.counted_qty_micro); z.checked = x.confirm_zero;
          row.sent = JSON.stringify([x.counted_qty_micro, x.confirm_zero]); work.settle(tr); look(); row.at(x.counted_at);
        };
        /** Written or said in the box above (count-say.mjs): one whole amount, sent like a typed one. */
        row.say = (total) => {
          for (const p of row.packs) p.input.value = '';
          inp.value = inputQty(total); z.checked = total === 0; look(); closeReview(); return row.commit();
        };
        row.changed = () => { const l = row.line(); return !l || JSON.stringify([l.counted_qty_micro, l.confirm_zero]) !== row.sent; };
        /** Typed and left: on its way to the server. Not a number: says so and stays. */
        row.commit = () => {
          if (!row.changed()) { if (!saver.has(ln.item_id)) work.settle(tr); return true; }
          const l = row.line(); if (!l) { refuse(msg, `Vigane kogus: ${ln.name}`, row.bad()); return false; }
          row.sent = JSON.stringify([l.counted_qty_micro, l.confirm_zero]); saver.put(l); return true;
        };
        for (const i of row.inputs) { i.addEventListener('input', () => { look(); closeReview(); }); i.addEventListener('change', () => row.commit()); }
        z.addEventListener('change', () => { closeReview(); row.commit(); });
        row.fill(ln);
      } else {
        cell.textContent = ln.counted_qty_micro === null ? '–' : formatQty(ln.counted_qty_micro, ln.uom);
        if (ln.counted_at) cell.append(el('span', 'muted cnt-at', `loetud ${lately(ln.counted_at)}`));
        if (ln.late_qty_micro) cell.append(el('span', 'muted cnt-late', `Hiljem jõudis kohale varasem ${ln.late_qty_micro > 0 ? 'müük või väljaminek' : 'sissetulek'}: ${formatQty(Math.abs(ln.late_qty_micro), ln.uom)}. Loetud kogus jäi kehtima.`));
      }
      tr.append(el('td', null, ln.name), cell);
      if (!blind) tr.append(...bookCells(ln));
      return row;
    }
    if (!draft) { rowsOf(table, th, tb); body.append(table, sumLine); return; }

    const saved = el('span', 'muted cnt-saved'); saved.id = 'cnt-saved'; saved.setAttribute('role', 'status');
    /** The server's view after a save: book columns, the sums, and what a second person counted meanwhile. */
    function take(now) {
      for (const x of now.lines) {
        const row = rows.find((r) => r.ln.item_id === x.item_id); if (!row) continue;
        if (!blind) bookCells(x).forEach((cell) => row.tr.querySelector(`.${cell.classList[1]}`).replaceWith(cell));
        row.at?.(x.counted_at); row.ln = { ...row.ln, counted_qty_micro: x.counted_qty_micro };
        if (!saver.has(x.item_id) && !row.changed() && !row.tr.contains(document.activeElement)
          && row.sent !== JSON.stringify([x.counted_qty_micro, x.confirm_zero])) row.fill(x);
        else if (!saver.has(x.item_id) && !row.changed()) work.settle(row.tr);
      }
      if (!blind) [...tb.rows].forEach((tr) => [...tr.cells].forEach((cell, i) => { cell.dataset.label = heads[i]; }));
      sumLine.textContent = summaryText(now.summary, blind);
    }
    const mine = countSaver({ refused,
      send: async (lines) => (await api(`/api/v1/inventory/counts/${c.id}/lines${blind ? '?blind=true' : ''}`, { method: 'PUT', body: { lines } })).data,
      show: (state, { data, waiting, error, lines = [] }) => {
        if (saver !== mine) return;
        saved.className = `cnt-saved ${state === 'offline' || state === 'refused' ? 'bad' : 'muted'}`;
        saved.textContent = state === 'saving' ? 'Salvestan…' : state === 'saved' ? 'Kõik loetu on salvestatud.'
          : state === 'offline' ? `Ühendust pole: ${waiting === 1 ? '1 kaup ootab' : `${waiting} kaupa ootab`}. Saadan ise, ära sulge lehte.` : 'Viimane kogus ei salvestunud.';
        if (state === 'refused') { for (const l of lines) { const r = rows.find((x) => x.ln.item_id === l.item_id); if (r) r.sent = ''; } msg.replaceChildren(stateBox('error', errText(error))); }
        if (data) take(data);
      } });
    saver = mine;
    /** Everything typed is with the server; false (and a message) if something is not a number or cannot be sent. */
    async function saveAll() {
      for (const row of rows) if (!row.commit()) return false;
      if (await mine.flush()) return true;
      if (!msg.textContent) msg.replaceChildren(stateBox('error', 'Ühendust pole. Loetud kogused on siin alles.'));
      return false;
    }

    const sw = el('label', 'inv-field cnt-blind'); const cb = el('input'); cb.type = 'checkbox'; cb.id = 'cnt-blind'; cb.checked = blind;
    press(cb, 'change', async () => {
      const want = cb.checked; cb.disabled = true;      // until the other list is here, one press is one choice
      try {
        if (!(await leave())) { cb.checked = blind; return; }
        if (st.count === opened) { st.count.blind = want; await renderCount(body); }
      } catch (e) { opened.blind = blind; cb.checked = blind; msg.replaceChildren(stateBox('error', errText(e))); } finally { cb.disabled = false; }
    });
    sw.dataset.noDraft = '';
    sw.append(cb, el('span', null, 'Pime loendus (laoseisu ei näidata)'));

    // ---- finding the goods: a scanner or a name, a group, what is still to count
    const find = el('input'); find.type = 'search'; find.id = 'cnt-find'; find.placeholder = 'nimi või triipkood'; find.autocomplete = 'off';
    const grp = el('select'); grp.id = 'cnt-group';
    const groups = [...new Set(c.lines.map((x) => x.group).filter(Boolean))].sort((a, b) => a.localeCompare(b, 'et'));
    grp.append(option('', 'Kõik rühmad'), ...groups.map((g) => option(g, g))); if (c.lines.some((x) => !x.group)) grp.append(option('-', 'Rühmata'));
    const left = el('input'); left.type = 'checkbox'; left.id = 'cnt-left';
    const leftBox = el('label', 'inv-field cnt-left'); leftBox.append(left, el('span', null, 'Ainult lugemata'));
    const tools = el('div', 'cnt-tools'); tools.dataset.noDraft = '';
    const grpField = field('Rühm', grp); grpField.hidden = !groups.length;
    tools.append(field('Otsi või skänni', find), grpField, leftBox, sw);
    const none = el('div', 'cnt-none');
    /** Goods the book does not know in this warehouse, as a line of the count. */
    const lineOf = async (x) => ({ item_id: x.id, sku: x.sku, name: x.name, uom: x.uom, group: null, packs: (await packsOf(x.id)).filter((p) => p.active), barcodes: [],
      counted_qty_micro: null, confirm_zero: false, book_qty_micro: 0, adjustment_qty_micro: null, adjustment_value_cents: null });
    function addRow(ln) {
      const row = countRow(ln); rows.push(row); tb.append(row.tr);
      [...row.tr.cells].forEach((cell, i) => { cell.dataset.label = heads[i]; });
      return row;
    }
    const inGroup = (g) => !grp.value || (grp.value === '-' ? !g : g === grp.value || String(g || '').startsWith(`${grp.value} › `));
    function filter() {
      const q = find.value.trim();
      for (const r of rows) r.tr.hidden = !(inGroup(r.ln.group) && (!q || matches(r.ln, q)) && (!left.checked || r.ln.counted_qty_micro === null));
      const seen = rows.some((r) => !r.tr.hidden); table.hidden = !seen; none.replaceChildren();
      if (seen) return;
      none.append(stateBox('none', q ? `„${q}“: selles loenduses sellist kaupa pole.` : left.checked ? 'Siin on kõik loetud.' : 'Selles laos pole veel ühtegi kaupa.'));
      // Found on the shelf although the book knows nothing of it here: it can be counted all the same.
      for (const x of q ? inUse(st.items).filter((i) => !rows.some((r) => r.ln.item_id === i.id) && matches(i, q)).slice(0, 5) : []) {
        const add = el('button', 'secondary-btn cnt-add', `Lisa loendusse: ${x.name}`); add.type = 'button';
        press(add, 'click', async () => { const row = addRow(await lineOf(x)); find.value = ''; filter(); goTo(row.inputs[0]); });
        none.append(add);
      }
    }
    const goTo = (input) => { input.focus(); input.select(); input.scrollIntoView({ block: 'center' }); };
    let found = false;                             // came through the search: after the number the next search follows
    find.addEventListener('input', filter); grp.addEventListener('change', filter); left.addEventListener('change', filter);
    find.addEventListener('keydown', (ev) => {
      if (ev.key !== 'Enter' || ev.isComposing) return;
      ev.preventDefault();
      const q = find.value.trim(); if (!q) return;
      const hit = byCode(rows.map((r) => r.ln), q); const row = hit ? rows.find((r) => r.ln.item_id === hit.line.item_id) : rows.find((r) => !r.tr.hidden);
      if (!row) return;
      if (hit) { find.value = ''; grp.value = ''; left.checked = false; filter(); }
      found = true; msg.replaceChildren();
      goTo((hit?.pack && row.packs.find((x) => x.p.qty_micro === hit.pack.qty_micro)?.input) || (hit ? row.inp : row.inputs[0]));
    });
    onEnter(table, (from) => {                     // down the shelf: the next field in sight, then the end of the count
      const all = rows.filter((r) => !r.tr.hidden).flatMap((r) => r.inputs); const at = all.indexOf(from);
      const own = rows.find((r) => r.inputs.includes(from));
      if (own.inputs.at(-1) !== from) { goTo(all[at + 1]); return; }
      if (!own.commit()) return;
      if (found) { found = false; find.value = ''; filter(); goTo(find); } else if (all[at + 1]) goTo(all[at + 1]); else reviewBtn.focus();
    });

    // ---- the end: what was not counted and where the large differences are, before anything is booked
    const review = el('div', 'cnt-review'); review.id = 'cnt-review'; review.hidden = true;
    function closeReview() { if (!review.hidden) { review.hidden = true; review.replaceChildren(); reviewBtn.hidden = false; } }
    const reviewBtn = el('button', 'primary-btn', 'Vaata üle ja kinnita'); reviewBtn.type = 'button'; reviewBtn.id = 'cnt-check';
    press(reviewBtn, 'click', async () => {
      msg.replaceChildren();
      if (!(await saveAll())) return;
      const zero = rows.filter((r) => r.line().counted_qty_micro === 0 && !r.line().confirm_zero);
      if (zero.length) { find.value = ''; grp.value = ''; left.checked = false; filter(); refuse(msg, `Kas seda tõesti pole? Märgi „jah, 0“: ${zero.map((r) => r.ln.name).join(', ')}.`, zero[0].tr.querySelector('.cnt-zero-ok')); return; }
      let now;
      try { ({ data: now } = await api(`/api/v1/inventory/counts/${c.id}`)); } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); return; }
      if (st.count !== opened || !reviewBtn.isConnected) return;
      if (!now.summary.counted) { refuse(msg, 'Ühtegi kaupa pole veel loetud.', rows[0]?.inputs[0]); return; }
      const r = reviewOf(now.lines);
      review.replaceChildren(el('strong', 'cnt-review-title', 'Enne kinnitamist'));
      if (now.pending_stock_events) review.append(stateBox('unconfirmed', 'Viimased müügid jõuavad alles laoseisu. Need vahed ei ole veel lõplikud.'));
      review.append(el('p', null, `Loetud ${now.summary.counted} kaupa. Ülejääk ${formatEuro(now.summary.gain_cents)}, puudujääk ${formatEuro(now.summary.loss_cents)}.`));
      if (r.largest.length) {
        const list = el('ul', 'cnt-largest');
        for (const x of r.largest) list.append(el('li', null, `${x.name}: arvel ${formatQty(x.book_qty_micro, x.uom)}, loetud ${formatQty(x.counted_qty_micro, x.uom)}, vahe ${formatQty(x.adjustment_qty_micro, x.uom)} (${formatEuro(x.adjustment_value_cents)})`));
        review.append(el('p', 'muted', r.more ? `Suurimad vahed (veel ${r.more} väiksemat):` : 'Vahed:'), list);
      } else review.append(el('p', null, 'Kõik loetud kogused klapivad.'));
      if (r.uncounted.length) {
        const names = r.uncounted.slice(0, 10).map((x) => x.name).join(', ');
        const show = el('button', 'secondary-btn', 'Näita lugemata'); show.type = 'button'; show.id = 'cnt-show-left';
        press(show, 'click', () => { closeReview(); find.value = ''; grp.value = ''; left.checked = true; filter(); const first = rows.find((x) => !x.tr.hidden); if (first) goTo(first.inputs[0]); });
        review.append(stateBox('unconfirmed', `Lugemata ${r.uncounted.length}: ${names}${r.uncounted.length > 10 ? ' …' : ''}. Nende laoseis jääb nii, nagu on.`), show);
      }
      review.append(el('p', 'muted', 'Kinnitamisel kantakse vahed lattu. Seda enam muuta ei saa.'), postBtn);
      review.hidden = false; reviewBtn.hidden = true; postBtn.focus();
    });
    const postBtn = el('button', 'primary-btn', 'Kinnita inventuur'); postBtn.type = 'button'; postBtn.id = 'cnt-post';
    press(postBtn, 'click', async () => {
      // What was confirmed is what gets posted: nothing may be typed while the request is on its way.
      const held = [...body.querySelectorAll('.inv-count-lines input, .cnt-tools input, .cnt-tools select, #cnt-post, #cnt-show-left, #cnt-cancel')].filter((x) => !x.disabled);
      held.forEach((x) => { x.disabled = true; });
      const here = () => postBtn.isConnected && st.count?.id === c.id;
      try {
        let data;
        for (let tries = PENDING_TRIES; ; tries -= 1) {
          if (!here()) return;                    // the person left the count: do not post behind their back
          try { ({ data } = await api(`/api/v1/inventory/counts/${c.id}/post`, { method: 'POST' })); break; }
          catch (e) {
            if (!(e instanceof ApiError && e.code === 'pending_stock_events') || tries <= 0) throw e;
            if (tries === PENDING_TRIES) msg.replaceChildren(stateBox('unconfirmed', 'Viimased müügid jõuavad alles laoseisu. Inventuur kinnitatakse ise, kui need on kirjas.'));
            await pause(PENDING_POLL_MS);
          }
        }
        if (!here()) return;
        st.count.blind = false;
        announce('Inventuur kinnitatud');
        await renderCount(body, `Kinnitatud: ülejääk ${formatEuro(data.summary.gain_cents)}, puudujääk ${formatEuro(data.summary.loss_cents)}.`);
      } catch (e) {
        held.forEach((x) => { x.disabled = false; });
        msg.replaceChildren(stateBox('error', e instanceof ApiError && e.code === 'pending_stock_events'
          ? 'Mõni müük enne loendushetke on alles laoseisu jõudmas. Proovi mõne hetke pärast uuesti.'
          : errText(e)));
      }
    });
    const cancelBtn = el('button', 'secondary-btn', 'Tühista inventuur'); cancelBtn.type = 'button'; cancelBtn.id = 'cnt-cancel';
    press(cancelBtn, 'click', async () => {
      if (!window.confirm('Tühistada see inventuur? Laoseis ei muutu.')) return;
      cancelBtn.disabled = true;
      try { await api(`/api/v1/inventory/counts/${c.id}/cancel`, { method: 'POST' }); work.settle(body); st.count = null; announce('Inventuur tühistatud'); await renderCounts(body, 'Inventuur tühistatud. Laoseis ei muutunud.'); }
      catch (e) { cancelBtn.disabled = false; msg.replaceChildren(stateBox('error', errText(e))); }
    });
    rowsOf(table, th, tb);
    const bar = el('div', 'inv-form cnt-actions'); bar.append(reviewBtn, cancelBtn, msg);
    const say = sayBox({ el, option, qty: formatQty, unitName: (u) => UOM_ET[u] || u, memory: opened.said ||= {},
      lines: () => rows.map((r) => r.ln),
      more: async (words) => Promise.all(inUse(st.items).filter((i) => !rows.some((r) => r.ln.item_id === i.id) && words.some((w) => w.length > 2 && matches(i, w.slice(0, 4)))).slice(0, 8).map(lineOf)),
      counted: (id) => { const r = rows.find((x) => x.ln.item_id === id); return r && !r.bad() ? r.total() : null; },
      put: (ln, total) => (rows.find((r) => r.ln.item_id === ln.item_id) || addRow(ln)).say(total),
      done: filter });
    body.append(tools, say, sumLine, saved, none, table, review, bar);
    filter();
    if (!blind && c.pending_stock_events) followBook(c, sumLine, take);
  }

  async function renderRecipes(body) {
    body.replaceChildren(el('div', 'section-label', 'Retseptid'));
    const wrap = el('div', 'inv-recipes');
    const list = el('div', 'inv-offer-list'); list.setAttribute('role', 'list');
    const say = { recipe: 'retsept', item: 'laokaup', none: 'laoga sidumata' }; const modeOf = (o) => (say[o.stock_mode] ? o.stock_mode : 'none');
    const look = (st.recFind ||= { q: '', mode: '', closed: new Set(), top: 0 });
    const lower = (x) => String(x).toLocaleLowerCase('et');
    const goodsOf = (o) => (o.stock_mode === 'item' ? [o.stock_item_id] : o.uses || []).map((id) => item(id)?.name).filter(Boolean);
    const open = (o) => {
      const now = body.querySelector('#recipe-editor'); look.top = list.scrollTop;
      if (o.id !== st.recipeOffer && work.in(now)) st.recipes.set(st.recipeOffer, now);
      else if (o.id === st.recipeOffer && work.in(now)) return;                      // already open, with work in it
      st.recipeOffer = o.id;
      renderRecipes(body).then(() => {           // on a phone the recipe is under the whole list
        const at = body.querySelector('#recipe-editor'); if (at && at.getBoundingClientRect().top > window.innerHeight / 2) at.scrollIntoView();
      });
    };
    const made = inUse(st.items).filter((x) => x.kind === 'finished');              // half-products: their recipe is for a batch
    const find = el('input'); find.type = 'search'; find.id = 'rec-q'; find.placeholder = 'nt supp või jahu'; find.value = look.q;
    const modes = el('div', 'list-modes'); modes.setAttribute('role', 'group'); modes.setAttribute('aria-label', 'Näita');
    for (const [k, words, n] of [['', 'Kõik', st.offers.length], ['recipe', 'Retsept', 0], ['item', 'Laokaup', 0], ['none', 'Sidumata', 0]]) {
      const b = el('button', 'list-mode', words); b.type = 'button'; b.dataset.mode = k;
      b.append(el('span', 'list-group-count', String(k ? st.offers.filter((o) => modeOf(o) === k).length : n)));
      b.addEventListener('click', () => { look.mode = k; drawList(); }); modes.append(b);
    }
    /** The menu in its own groups. What is looked for is a product, its group, or the goods it is made of. */
    function drawList() {
      for (const b of modes.children) b.setAttribute('aria-pressed', String(b.dataset.mode === look.mode));
      const q = lower(look.q.trim()); const groups = new Map(); let shown = 0;
      for (const o of st.offers) {
        const goods = goodsOf(o); const hit = q && !lower(`${o.name} ${o.group || ''}`).includes(q) ? goods.filter((g) => lower(g).includes(q)) : [];
        if ((look.mode && modeOf(o) !== look.mode) || (q && !hit.length && !lower(`${o.name} ${o.group || ''}`).includes(q))) continue;
        const b = el('button', `inv-offer${st.recipeOffer === o.id ? ' selected' : ''}`); b.type = 'button'; b.dataset.offer = o.name; shown += 1;
        if (st.recipeOffer === o.id) b.setAttribute('aria-current', 'true');
        b.append(el('strong', null, o.name), el('small', null, st.recipes.has(o.id) && o.id !== st.recipeOffer ? 'pooleli' : hit.length ? hit.join(', ') : say[modeOf(o)]));
        b.addEventListener('click', () => open(o));
        const g = o.group || 'Rühmata'; if (!groups.has(g)) groups.set(g, []); groups.get(g).push(b);
      }
      if (!look.mode || look.mode === 'recipe') for (const x of made) {
        if (q && !lower(x.name).includes(q)) continue;
        const b = el('button', 'inv-offer inv-made'); b.type = 'button'; b.dataset.made = x.name; shown += 1; b.append(el('strong', null, x.name), el('small', null, 'partii retsept'));
        b.addEventListener('click', () => { st.prodItem = x.id; show('production'); render(root); });
        if (!groups.has('Pooltooted')) groups.set('Pooltooted', []); groups.get('Pooltooted').push(b);
      }
      const names = [...groups.keys()].sort((a, b) => (a === 'Pooltooted') - (b === 'Pooltooted') || groupOrder(a, b)); const out = [];
      for (const g of names) {
        const closed = look.closed.has(g) && !q;
        if (names.length > 1) {
          const h = el('button', 'list-group-name'); h.type = 'button'; h.dataset.group = g; h.setAttribute('aria-expanded', String(!closed));
          h.append(el('span', null, g), el('span', 'list-group-count', String(groups.get(g).length)));
          h.addEventListener('click', () => { if (!look.closed.delete(g)) look.closed.add(g); drawList(); list.querySelector(`[data-group="${CSS.escape(g)}"]`)?.focus(); }); out.push(h);
        }
        if (!closed) out.push(...groups.get(g));
      }
      list.replaceChildren(...(shown ? out : [el('p', 'muted-p', 'Midagi ei leitud.')]));
    }
    find.addEventListener('input', () => { look.q = find.value; drawList(); });
    drawList();
    const side = el('div', 'inv-side'); side.append(field('Otsi toodet või toorainet', find), modes, list);
    const kept = st.recipes.get(st.recipeOffer); st.recipes.delete(st.recipeOffer);
    const editor = kept || el('div', 'inv-editor'); editor.id = 'recipe-editor';
    wrap.append(side, editor);
    body.append(wrap); list.scrollTop = look.top;
    if (wholeCompany()) body.append(recipeFile.box(async () => { await loadMasters(); await renderRecipes(body); }));
    if (!st.recipeOffer) { editor.append(el('p', 'muted-p', 'Vali vasakult menüütoode, ' + (wholeCompany() ? 'et muuta selle retsepti või siduda see laokaubaga.' : 'et näha, mida selle müük laost võtab.'))); return; }
    if (kept) {
      kept.querySelector('#inv-kept')?.remove(); addNewGoods(kept);
      kept.prepend(keptBar(() => { work.settle(kept); renderRecipes(body); }));
      return;
    }
    const offer = st.offers.find((o) => o.id === st.recipeOffer);
    const product = el('button', 'link-btn row-link', 'Tootekaart'); product.type = 'button'; product.id = 'recipe-product'; product.setAttribute('aria-label', `Tootekaart: ${offer.name}`);
    product.addEventListener('click', () => openProduct(offer.id)); editor.append(product);
    const redraw = async () => {                   // after a save; the person may have moved on meanwhile
      work.settle(editor); await loadMasters();
      if (st.recipeOffer !== offer.id) { st.recipes.delete(offer.id); return; }
      if (current?.tab === 'recipes') await renderRecipes(current.body);
    };
    if (offer.stock_mode === 'item') {
      editor.append(el('div', 'section-label', `Laokaup: ${offer.name}`), stockLink(offer, redraw), (await dishCards.card({ product_id: offer.id }, offer.name)).node); return;
    }
    await recipeEditor(editor, offer, redraw);
    if (wholeCompany()) editor.append(el('div', 'section-label', 'Või müü valmis laokaupa'), stockLink(offer, redraw));
  }

  /** The recipe of one offer, drawn into ``editor``; ``redraw`` runs after a new version is saved. */
  async function recipeEditor(editor, offer, redraw) {
    const { data: current } = await api(`/api/v1/inventory/recipes?product_id=${offer.id}`);
    if (!wholeCompany()) {                         // F125: seen with the quantities and the own cost, nothing to fill in
      const seen = el('div', 'inv-cost'); seen.id = 'recipe-cost';
      editor.append(el('div', 'section-label', `Retsept: ${offer.name}`), el('p', 'muted', !current ? 'Retsepti veel pole.'
        : `Kehtib alates ${dayOf(current.valid_from)}. Kogused ühe portsjoni kohta.${offer.stock_mode === 'recipe' ? '' : ' Praegu müük seda ei kasuta.'}`), seen, everywhere());
      if (current) costPreview(seen, () => ({ body: { product_id: offer.id, lines: linesOf(current) } }), (data) => renderCost(seen, data))();
      editor.append((await dishCards.card({ product_id: offer.id }, offer.name)).node);
      return;
    }
    const dish = await dishCards.card({ product_id: offer.id }, offer.name);     // asked first: the heading and its rows are drawn together
    editor.append(el('div', 'section-label', `Retsept: ${offer.name}`),
      el('p', 'muted', current ? `Kehtiv versioon ${current.version} (alates ${dayOf(current.valid_from)}). Salvestamine loob uue versiooni; vanad müügid ei muutu.${offer.stock_mode === 'recipe' ? '' : ' Praegu müük seda ei kasuta; salvestamine võtab selle kasutusse.'}` : 'Retsepti veel pole. Koostisosad ühe portsjoni kohta.'));
    const rows = el('div', 'inv-lines'); rows.id = 'recipe-lines';
    const result = el('div', 'inv-cost'); result.id = 'recipe-cost'; result.setAttribute('role', 'status');
    const preview = costPreview(result, () => {
      const { lines, problems } = readRecipeLines(rows);
      return { problems, body: problems.length || !lines.length ? null : { product_id: offer.id, lines } };
    }, (data) => renderCost(result, data));
    const addRow = rowAdder(rows, preview, st.items, 'Kogus portsjonis', true);
    for (const ln of current?.lines || []) addRow(ln.item_id, ln.clean_micro, ln.loss_bp);
    if (!current) addRow();
    const add = el('button', 'secondary-btn', '+ koostisosa'); add.type = 'button'; add.id = 'recipe-add';
    add.addEventListener('click', () => addRow());
    const fresh = newIngredient((made) => {
      addNewGoods(rows);
      const empty = [...rows.querySelectorAll('.recipe-line')].find((r) => !r.querySelector('.inv-item').value);
      if (empty) { const sel = empty.querySelector('.inv-item'); sel.value = String(made.id); sel.dispatchEvent(new Event('change')); }
      else addRow(made.id);
      (empty || rows.lastElementChild).querySelector('.inv-qty').focus();
    });
    const msg = el('div', 'dialog-error'); msg.setAttribute('role', 'alert');
    const save = el('button', 'primary-btn', 'Salvesta uus versioon'); save.type = 'button'; save.id = 'recipe-save';
    press(save, 'click', async () => {
      const { lines, problems } = readRecipeLines(rows);
      if (problems.length) { msg.textContent = `Salvestamata: ${problems.join(' ')}`; rows.querySelector('[aria-invalid]')?.focus(); return; }
      if (!lines.length) { msg.textContent = 'Lisa vähemalt üks koostisosa koos kogusega.'; return; }
      msg.textContent = '';
      save.disabled = true;
      if (!await dish.save()) { msg.textContent = 'Retsept on salvestamata: paranda enne valmistamise juhis.'; save.disabled = false; return; }
      try {
        await api('/api/v1/inventory/recipes', { method: 'POST', body: { product_id: offer.id, lines, valid_from: today() } });
        announce('Retsept salvestatud'); await redraw();
      } catch (e) { msg.textContent = errText(e); save.disabled = false; }
    });
    rows.addEventListener('input', () => { msg.textContent = ''; });      // what it said is being put right
    editor.append(rows, add, lossNote(), fresh, result, msg, saveBar(save), dish.node);
    preview(); const before = JSON.stringify(readRecipeLines(rows));
    return () => dish.touched() || JSON.stringify(readRecipeLines(rows)) !== before;
  }

  /** The recipe, the pictures and the steps of one dish, for a menu that is being written elsewhere in the office.
   * ``ways.unsaved()`` says whether something typed here is not saved; ``ways.saved()`` is called after a new recipe. */
  async function recipePanel(box, productId, ways, saved = '') {
    box.replaceChildren(el('p', 'muted-p', 'Laadin…'));
    try {
      const [items, offers] = await Promise.all([api('/api/v1/inventory/items'), api('/api/v1/inventory/offers')]);
      st.items = items.data; st.offers = offers.data;
      const offer = st.offers.find((o) => o.id === productId);
      if (!offer) throw new Error('Toodet ei leitud.');
      const pane = el('div', 'inv-editor'); const one = async () => { const d = await dishCards.card({ product_id: offer.id }, offer.name); ways.unsaved = d.touched; return d; };
      if (offer.stock_mode === 'item') pane.append(el('p', 'muted', `${offer.name} on valmis laokaup: retsepti ei ole.`), (await one()).node);
      else ways.unsaved = await recipeEditor(pane, offer, () => { ways.saved(); return recipePanel(box, productId, ways, 'Retsept salvestatud.'); }) || ways.unsaved;
      box.replaceChildren(...(saved ? [stateBox('ok', saved)] : []), pane);
    } catch (e) { box.replaceChildren(stateBox('error', errText(e))); }
  }

  /** Stock group choice with „+ uus rühm“. ``resolve()`` gives the group id (null = none), making the new group first. */
  function groupPick(id) {
    const box = el('div', 'grp-choice');
    const sel = el('select'); sel.id = id; sel.append(option('', 'rühmata'));
    const name = el('input'); name.id = `${id}-name`; name.maxLength = 100; name.placeholder = 'nt Joogid'; name.hidden = true;
    name.setAttribute('aria-label', 'Uue lao rühma nimi');
    const fill = (async () => {
      const { data } = await api('/api/v1/inventory/item-groups');
      sel.append(...data.filter((g) => g.active).map((g) => option(g.id, g.path)), option('new', '+ uus rühm'));
    })();
    fill.catch(() => {});                          // told when the item is added; the goods themselves need no group
    sel.addEventListener('change', () => { name.hidden = sel.value !== 'new'; if (!name.hidden) name.focus(); });
    box.append(field('Lao rühm', sel), name);
    box.resolve = async () => {
      await fill;
      if (sel.value !== 'new') return sel.value ? Number(sel.value) : null;
      if (!name.value.trim()) throw new Error('Sisesta uue rühma nimi.');
      const { data } = await api('/api/v1/inventory/item-groups', { method: 'POST', body: { name: name.value.trim(), parent_id: null } });
      sel.insertBefore(option(data.id, data.name, true), sel.lastElementChild);     // kept if the next step fails
      name.value = ''; name.hidden = true;
      return data.id;
    };
    return box;
  }
  const sameName = (text) => inUse(st.items).find((x) => x.name.trim().toLocaleLowerCase('et') === text.trim().toLocaleLowerCase('et'));
  const groupErr = (e) => (/a group with this name already exists here/.test(e.message) ? 'Sellise nimega lao rühm on juba olemas: vali see nimekirjast.' : errText(e));

  /** „+ uus laokaup“ inside a recipe: the ingredient is made without leaving the recipe being written. */
  function newIngredient(onMade) {
    const box = el('details', 'new-item'); box.id = 'recipe-new-item';
    const name = el('input'); name.id = 'ing-name'; name.maxLength = 200;
    const uom = el('select'); uom.id = 'ing-uom'; uom.append(option('kg', 'kg'), option('l', 'l'), option('pcs', 'tk'));
    const group = groupPick('ing-group');
    const msg = el('div'); msg.id = 'ing-msg'; msg.setAttribute('role', 'status');
    const go = el('button', 'secondary-btn', 'Lisa laokaup retsepti'); go.type = 'button'; go.id = 'ing-add';
    enterPresses([name], go);
    press(go, 'click', async () => {
      const text = name.value.trim(); const twin = sameName(text);
      if (!text) { refuse(msg, 'Sisesta laokauba nimi.', name); return; }
      if (twin) { refuse(msg, `Laokaup „${twin.name}“ on juba olemas: vali see koostisosade nimekirjast.`, name); return; }
      go.disabled = true;
      try {
        const group_id = await group.resolve();
        const { data } = await api('/api/v1/inventory/items', { method: 'POST', body: {
          name: text, kind: 'ingredient', uom: uom.value, group_id } });
        st.items.push(data); name.value = ''; box.open = false;
        msg.replaceChildren(); announce(`Laokaup ${data.name} lisatud`); onMade(data);
      } catch (e) { msg.replaceChildren(stateBox('error', groupErr(e))); }
      finally { go.disabled = false; }
    });
    box.append(el('summary', null, '+ uus laokaup'), field('Nimi', name), field('Ühik', uom), group, go, msg);
    return box;
  }

  // ---------------------------------------------------------------- allergens
  // A person marks the goods; what an offer contains is counted by the server from its recipe. Goods nobody has
  // checked are always named beside the offer: „ei sisalda“ is said only when everything in it has been checked.

  async function renderAllergens(body, { next = null, ok = '' } = {}) {
    let data;
    try { ({ data } = await api('/api/v1/inventory/allergens')); } catch (e) { body.replaceChildren(stateBox('error', errText(e))); return; }
    if (!body.isConnected) return;
    const parts = [el('div', 'section-label', 'Allergeenid')];
    parts.push(wholeCompany() ? allergenForm(data.goods, body, next, ok) : el('p', 'muted', 'Mida kaup sisaldab, märgib omanik või kõigi kohtade juhataja.'));
    const q = el('input'); q.id = 'alg-q'; q.type = 'search'; q.placeholder = 'toote nimi';
    const free = el('select'); free.id = 'alg-free'; free.dataset.noDraft = '';
    free.append(option('', '– kõik tooted –'), ...ALLERGENS.map(([c, name]) => option(c, name)));
    const note = el('p', 'muted'); note.id = 'alg-note'; note.setAttribute('role', 'status');
    const table = el('table', 'sales-table alg-table'); const th = el('thead'); const hr = el('tr'); const tb = el('tbody');
    for (const h of ['Toode', 'Sisaldab', 'Kontrollimata']) hr.append(el('th', null, h)); th.append(hr);
    const rows = data.products.map((p) => {
      const tr = el('tr'); tr.dataset.product = p.name; const sure = p.linked && !p.unchecked.length;
      const has = el('td', p.contains.length ? null : 'muted', p.contains.length ? '' : !p.linked ? 'Ei tea: tootel ei ole retsepti ega laokaupa.' : sure ? 'Ei sisalda ühtegi 14 allergeenist.' : 'Ei tea veel.');
      for (const c of p.contains) { const line = el('div'); line.append(el('strong', null, allergen(c.code)), el('span', 'muted', ` ${c.from.join(', ')}`)); has.append(line); }
      tr.append(el('td', null, p.name), has, el('td', p.unchecked.length ? 'alg-open' : null, p.unchecked.join(', ')));
      tb.append(tr); return { p, tr, sure };
    });
    const show = () => {
      const s = q.value.trim().toLocaleLowerCase('et'); let unsure = 0; let shown = 0;
      for (const { p, tr, sure } of rows) {
        const named = p.name.toLocaleLowerCase('et').includes(s);
        const fits = !free.value || (sure && !p.contains.some((c) => c.code === free.value));
        if (named && free.value && !sure && !p.contains.some((c) => c.code === free.value)) unsure += 1;
        tr.hidden = !(named && fits); shown += !tr.hidden;
      }
      note.textContent = `${free.value ? `Ilma allergeenita „${allergen(free.value)}“: ${shown}. Ei tea kindlalt: ${unsure}, neid siin ei näidata.` : shown ? '' : 'Sellist toodet ei leitud.'}`;
    };
    q.addEventListener('input', show); free.addEventListener('change', show);
    const find = el('div', 'ord-bar'); find.append(field('Otsi toodet', q), field('Näita tooteid ilma', free));
    rowsOf(table, th, tb);
    body.replaceChildren(...parts, find, note, table,
      el('p', 'muted', 'Arvutatud tänaste retseptide järgi. Köögis võib toit kokku puutuda ka teiste allergeenidega.')); show();
  }

  /** One of the goods at a time: those in recipes first; after saving the next unchecked one is open. */
  function allergenForm(goods, body, next, ok) {
    const open = goods.filter((g) => !g.allergens && !g.made).sort((a, b) => b.used - a.used);
    const done = goods.filter((g) => g.allergens && !g.made); const made = goods.filter((g) => g.made);
    const box = el('section', 'alg-form'); box.id = 'alg-form';
    if (!goods.length) { box.append(el('p', 'muted', 'Laokaupu veel ei ole. Lisa need vaates „Kaubad“.')); return box; }
    const sel = el('select'); sel.id = 'alg-item'; sel.dataset.noDraft = '';
    for (const [label, list] of [[`Kontrollimata (${open.length})`, open], [`Kontrollitud (${done.length})`, done], [`Tehakse ise, arvutatakse retseptist (${made.length})`, made]]) {
      if (!list.length) continue;
      const grp = el('optgroup'); grp.label = label; grp.append(...list.map((g) => option(g.item_id, g.name))); sel.append(grp);
    }
    if (next && goods.some((g) => g.item_id === next)) sel.value = String(next);
    const now = () => goods.find((g) => g.item_id === Number(sel.value));
    const ticks = el('fieldset', 'alg-ticks'); ticks.append(el('legend', null, 'Mida see kaup sisaldab? Vaata pakendilt.'));
    const marks = ALLERGENS.map(([code, name, hint]) => {
      const t = el('input'); t.type = 'checkbox'; t.value = code; const w = el('label', 'alg-tick'); const text = el('span', null, name);
      if (hint) text.append(el('small', 'muted', hint)); w.append(t, text); ticks.append(w); return t;
    });
    const msg = el('div'); msg.id = 'alg-msg'; msg.setAttribute('role', 'status'); if (ok) msg.append(stateBox('ok', ok));
    const button = (id, cls, text) => { const b = el('button', cls, text); b.type = 'button'; b.id = id; return b; };
    const save = button('alg-save', 'primary-btn', 'Salvesta'); const none = button('alg-none', 'secondary-btn', 'Ei sisalda ühtegi');
    const back = button('alg-back', 'secondary-btn', 'Märgi kontrollimata');
    const ticked = () => marks.filter((t) => t.checked).map((t) => t.value);
    let shown = null;
    const fill = () => {
      shown = sel.value; const g = now();
      for (const t of marks) t.checked = Boolean(g.allergens?.includes(t.value));
      back.hidden = !g.allergens; work.settle(ticks);
    };
    sel.addEventListener('change', () => {
      const g = goods.find((x) => String(x.item_id) === shown);
      if (ticked().join() !== (g.allergens || []).join()) { sel.value = shown; refuse(msg, `„${g.name}“ on salvestamata. Salvesta või pane linnukesed tagasi.`); return; }
      msg.replaceChildren(); fill();
    });
    const send = async (list) => {
      const g = now(); msg.replaceChildren();
      try {
        const { data } = await api(`/api/v1/inventory/items/${g.item_id}/allergens`, { method: 'PUT', body: { was: g.allergens, now: list } });
        const text = `${data.name}: ${!list ? 'kontrollimata' : list.length ? list.map(allergen).join(', ') : 'ei sisalda ühtegi'}.`;
        work.settle(box); announce(`Salvestatud. ${text}`);
        const rest = open.filter((x) => x.item_id !== g.item_id);
        await renderAllergens(body, { next: list && !g.allergens && rest.length ? rest[0].item_id : g.item_id,
          ok: `Salvestatud. ${text}${list && !g.made && !rest.length ? ' Kõik kaubad on kontrollitud.' : ''}` });
        body.querySelector('#alg-item')?.focus();
      } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    };
    press(save, 'click', async () => {
      if (!ticked().length) { refuse(msg, 'Märgi, mida kaup sisaldab, või vajuta „Ei sisalda ühtegi“.'); return; }
      await send(ticked());
    });
    press(none, 'click', async () => {
      if (ticked().length) { refuse(msg, 'Mõni allergeen on märgitud. Võta linnukesed ära, kui kaup ei sisalda ühtegi.'); return; }
      await send([]);
    });
    press(back, 'click', () => send(null));
    // the next goods open under the same finger: a second press must not answer for them
    if (ok) { for (const b of [save, none]) { b.disabled = true; setTimeout(() => { b.disabled = false; }, 600); } }
    fill();
    const acts = el('div', 'edit-actions'); acts.append(save, none, back);
    box.append(field('Kaup', sel), ticks, msg, acts);
    return box;
  }

  /** What a sale of this product takes from stock, for the product card in the office. The same editors as
   * under „Retseptid“; choosing a way only shows it, nothing changes before it is saved.
   * ``changed(version)``: the product's new version after a change that moved it. */
  async function offerPanel(box, product, changed, flash) {
    const head = el('div', 'section-label', 'Ladu: mida müük võtab');
    box.replaceChildren(head, el('p', 'muted-p', 'Laadin…'));
    if (!product.active) { box.replaceChildren(head, el('p', 'muted', 'Mitteaktiivset toodet ei müüda. Laoga sidumiseks tee toode aktiivseks ja salvesta kaart.')); return; }
    let offer;
    try {
      const [items, offers] = await Promise.all([api('/api/v1/inventory/items'), api('/api/v1/inventory/offers')]);
      st.items = items.data; st.offers = offers.data;
      offer = st.offers.find((o) => o.id === product.id);
      if (!offer) throw new Error('Toodet ei leitud. Ava tootekaart uuesti.');
    } catch (e) {
      box.replaceChildren(head, stateBox('error', e instanceof ApiError && e.status === 403 ? 'Laoga sidumiseks on vaja lao õigust.' : `Laoandmeid ei saanud laadida: ${errText(e)}`));
      return;
    }
    const redraw = (text, version) => { changed(version); return offerPanel(box, product, changed, stateBox('ok', text)); };
    const none = product.variant_of_id ? 'Nagu põhitoode' : 'Ei arvesta ladu';
    const ways = [['recipe', 'Retsept'], ['item', 'Laokaup'], ['none', none]];
    const pick = el('div', 'stock-ways'); pick.setAttribute('role', 'group'); pick.setAttribute('aria-label', 'Mida müük laost võtab');
    const panes = {}; const buttons = {};
    const show = async (way) => {
      for (const [k] of ways) { buttons[k].setAttribute('aria-pressed', String(k === way)); if (panes[k]) panes[k].hidden = k !== way; }
      if (panes[way]) return;                      // drawn before: what was typed there is kept
      const pane = el('div', 'inv-editor'); pane.dataset.way = way; panes[way] = pane; area.append(pane);
      if (way === 'recipe') {
        if (offer.stock_mode === 'item') { pane.append(el('p', 'muted', wholeCompany() ? 'Praegu müük võtab laokauba. Retsepti jaoks eemalda enne seos laokaubaga.' : 'Müük võtab laokauba, mitte retsepti.')); return; }
        try { await recipeEditor(pane, offer, () => redraw('Retsept salvestatud. Järgmised müügid võtavad laost selle koostisosad.')); }
        catch (e) { panes[way] = null; pane.replaceChildren(stateBox('error', errText(e))); }
      } else if (way === 'item') pane.append(stockLink(offer, (version) => redraw('Laokauba seos muudetud.', version)));
      else pane.append(noStock(offer, product, none, redraw));
    };
    const area = el('div');
    for (const [k, label] of ways) {
      const b = el('button', 'category-btn', k === offer.stock_mode ? `${label} ✓` : label); b.type = 'button'; b.dataset.way = k;
      b.addEventListener('click', () => show(k)); buttons[k] = b; pick.append(b);
    }
    box.replaceChildren(head, ...(flash ? [flash] : []), pick, area);
    await show(offer.stock_mode);
  }

  const everywhere = () => el('p', 'muted', 'Retsept kehtib kõigis müügikohtades: seda muudab omanik või kõigi kohtade juhataja.');
  const elsewhere = () => el('p', 'muted', 'See seos kehtib kõigis müügikohtades: seda muudab omanik või kõigi kohtade juhataja.');

  function noStock(offer, product, label, redraw) {
    const box = el('div', 'inv-form');
    const base = Boolean(product.variant_of_id);
    if (offer.stock_mode === 'none') {
      box.append(el('p', 'muted', base ? 'Müük võtab laost sama, mis põhitoode. Kui variant vajab oma koostist, vali retsept või laokaup.'
        : 'Müük ei muuda laoseisu. Sobib teenusele või kaubale, mille ladu sa ei jälgi.'));
      return box;
    }
    if (!wholeCompany()) { box.append(elsewhere()); return box; }
    const msg = el('div'); msg.id = 'stock-off-msg'; msg.setAttribute('role', 'status');
    const go = el('button', 'secondary-btn', base ? 'Kasuta põhitoote seadet' : 'Ära arvesta ladu'); go.type = 'button'; go.id = 'stock-off';
    press(go, 'click', async () => {
      go.disabled = true;
      try {
        const { data } = await api(`/api/v1/catalog/products/${product.id}`, { method: 'PUT', body: { version: product.version, stock_mode: 'none' } });
        announce(label); await redraw(base ? 'Variant võtab laost sama, mis põhitoode.' : 'Müük laoseisu enam ei muuda.', data.version);
      } catch (e) { go.disabled = false; msg.replaceChildren(stateBox('error', e instanceof ApiError && e.status === 409 ? 'Toodet on vahepeal muudetud. Ava tootekaart uuesti.' : errText(e))); }
    });
    box.append(el('p', 'muted', `${base ? 'Edaspidi võtab müük laost sama, mis põhitoode.' : 'Edaspidised müügid ei võta laost midagi.'}${offer.stock_mode === 'recipe' ? ' Retsept jääb alles.' : ''} Varasemad müügid ei muutu.`), go, msg);
    return box;
  }

  /** G8: the offer sells a ready stock item (a bottle, a bun), one piece per sale. The server decides
   * which items may be sold so; an item once entered as an ingredient is marked resale goods here. */
  const cardLink = (x) => { const b = el('button', 'link-btn row-link', `Laokaart: ${x.name}`); b.type = 'button'; b.addEventListener('click', () => openCard(x.id)); return b; };
  function stockLink(offer, redraw) {
    const box = el('div', 'inv-form transfer-form'); box.id = 'stock-link';
    const linked = offer.stock_mode === 'item' ? item(offer.stock_item_id) : null;
    if (!wholeCompany()) {
      if (linked) box.append(el('p', 'muted', 'Iga müük võtab laost 1 tk:'), cardLink(linked));
      box.append(elsewhere()); return box;
    }
    const msg = el('div'); msg.id = 'link-msg'; msg.setAttribute('role', 'status');
    const pieces = inUse(st.items).filter((x) => x.uom === 'pcs' && x.kind !== 'packaging');
    const sel = el('select'); sel.id = 'link-item';
    sel.append(option('', '– vali laokaup –'));
    for (const x of pieces) sel.append(option(x.id, x.kind === 'ingredient' ? `${x.name} (praegu tooraine, märgitakse müügikaubaks)` : x.name, x.id === linked?.id));
    const go = el('button', linked ? 'secondary-btn' : 'primary-btn', linked ? 'Muuda laokaupa' : 'Seo laokaubaga'); go.type = 'button'; go.id = 'link-save';
    const send = async (button, itemId) => {
      button.disabled = true;
      try {
        const { data } = await api('/api/v1/inventory/sell-item', { method: 'POST', body: { product_id: offer.id, item_id: itemId,
          as_resale: itemId !== null && item(itemId)?.kind === 'ingredient' } });
        announce(itemId === null ? 'Seos laokaubaga eemaldatud' : 'Toode seotud laokaubaga');
        await redraw(data.version);
      } catch (e) { button.disabled = false; msg.replaceChildren(stateBox('error', e instanceof ApiError && e.status === 403 ? 'Seos kehtib kõigis müügikohtades: seda saab muuta omanik või kogu ettevõtte juhataja.' : errText(e))); }
    };
    press(go, 'click', async () => {
      if (!sel.value) { refuse(msg, 'Vali laokaup.', sel); return; }
      await send(go, Number(sel.value));
    });
    box.append(el('p', 'muted', linked ? `Iga müük võtab laost 1 tk: ${linked.name}. Avamata kauba saab tagastusel lattu tagasi panna.`
      : `Iga müük võtab laost 1 tk valitud kaupa.${offer.stock_mode === 'recipe' ? ' Retsept jääb alles, aga müük seda enam ei kasuta.' : ''}`));
    if (pieces.length) box.append(field('Laokaup', sel), go);
    if (linked) {
      const off = el('button', 'secondary-btn', 'Eemalda seos'); off.type = 'button'; off.id = 'link-remove';
      press(off, 'click', () => send(off, null));
      box.append(off);
    }
    if (!linked) box.append(newSoldItem(offer, redraw, !pieces.length));
    box.append(msg);
    return box;
  }

  /** A drink or other goods sold as bought: the stock item is made and linked in one step, so it is entered once. */
  function newSoldItem(offer, redraw, open) {
    const box = el('details', 'new-item'); box.id = 'link-new-item'; box.open = open;
    const name = el('input'); name.id = 'link-new-name'; name.maxLength = 200; name.value = offer.name;
    const group = groupPick('link-new-group');
    const msg = el('div'); msg.id = 'link-new-msg'; msg.setAttribute('role', 'status');
    const go = el('button', 'primary-btn', 'Lisa lattu ja seo'); go.type = 'button'; go.id = 'link-new-save';
    enterPresses([name], go);
    press(go, 'click', async () => {
      const text = name.value.trim(); const twin = sameName(text);
      if (!text) { refuse(msg, 'Sisesta laokauba nimi.', name); return; }
      if (twin) { msg.replaceChildren(stateBox('error', twin.uom === 'pcs' ? `Laokaup „${twin.name}“ on juba olemas: vali see nimekirjast.`
        : `Laokaup „${twin.name}“ on juba olemas, aga ühikuga ${UOM_ET[twin.uom]}. Kasuta retsepti või anna uuele kaubale teine nimi.`)); return; }
      go.disabled = true;
      try {
        const group_id = await group.resolve();
        const { data } = await api('/api/v1/inventory/sell-item', { method: 'POST', body: { product_id: offer.id, item_id: null, new_item: { name: text, group_id } } });
        announce('Laokaup lisatud ja seotud'); await redraw(data.version);
      } catch (e) {
        go.disabled = false;
        msg.replaceChildren(stateBox('error', e instanceof ApiError && e.status === 403 ? 'Seos kehtib kõigis müügikohtades: seda saab muuta omanik või kogu ettevõtte juhataja.'
          : /an item with this SKU exists/.test(e.message) ? `Laokaup koodiga ${offer.sku} on juba olemas. Ava vaade uuesti ja vali see nimekirjast.` : groupErr(e)));
      }
    });
    box.append(el('summary', null, '+ uus laokaup'), el('p', 'muted', 'Loeb tükkides. Kogus ja omahind tekivad ostuarvest.'), field('Nimi laos', name), group, go, msg);
    return box;
  }

  // ---------------------------------------------------------------- warehouses (G8)
  // Every place has one warehouse its sales take stock from („müük võtab siit“); more may be added
  // (a cold store, a bar). Changing which one sales use is the place's own decision and is logged.

  async function renderWarehouses(body, flash) {
    const { data: places } = await api('/api/v1/inventory/locations');
    body.replaceChildren(el('div', 'section-label', 'Laod'),
      el('p', 'muted', 'Igal kohal on üks ladu, kust müük kaubad võtab. Lisalao (nt külmladu, baar) kaupa saab sinna ' +
        'liigutada ja seal toota. Kumb ladu on müügi oma, otsustab koht ise; muudatus jääb logisse.'));
    if (flash) body.append(stateBox('ok', flash));
    const placeName = (id) => places.find((x) => x.id === id)?.name;
    const table = el('table', 'sales-table inv-warehouses'); const th = el('thead'); const hr = el('tr');
    for (const h of ['Koht', 'Ladu', 'Kood', 'Müük', '']) hr.append(el('th', null, h));
    th.append(hr); const tb = el('tbody');
    for (const w of [...st.warehouses].sort((a, b) => a.location_id - b.location_id || a.id - b.id)) {
      const mine = placeName(w.location_id) !== undefined;
      const tr = el('tr'); tr.dataset.warehouse = w.code;
      const act = el('td'); const msg = el('div'); msg.setAttribute('role', 'status');
      const put = async (bodyIn, done) => {
        try {
          await api(`/api/v1/inventory/warehouses/${w.id}`, { method: 'PUT', body: bodyIn });
          announce(done); await loadMasters(); await renderWarehouses(body, done);
        } catch (e) { msg.replaceChildren(stateBox('error', e instanceof ApiError && e.status === 403 ? 'Seda ladu haldab tema oma koht.' : errText(e))); }
      };
      if (mine && st.whEdit === w.id) {
        const name = el('input'); name.className = 'wh-edit-name'; name.value = w.name; name.maxLength = 100;
        const save = el('button', 'primary-btn wh-rename-save', 'Salvesta'); save.type = 'button';
        press(save, 'click', async () => { const n = name.value.trim(); if (!n) { refuse(msg, 'Nimi puudub.', name); return; } st.whEdit = null; await put({ name: n }, `Ladu ${n} salvestatud`); });
        const cancel = el('button', 'secondary-btn', 'Loobu'); cancel.type = 'button';
        cancel.addEventListener('click', () => { st.whEdit = null; renderWarehouses(body); });
        enterPresses([name], save);
        act.append(name, save, cancel);
      } else if (mine) {
        const ren = el('button', 'secondary-btn wh-rename', 'Muuda nime'); ren.type = 'button';
        ren.addEventListener('click', () => { st.whEdit = w.id; renderWarehouses(body); });
        act.append(ren);
        if (!w.is_default) {
          const def = el('button', 'secondary-btn wh-make-default', 'Müük võtab siit'); def.type = 'button';
          press(def, 'click', () => put({ is_default: true }, `${placeName(w.location_id)}: müük võtab nüüd laost ${w.name}`));
          act.append(def);
        }
      }
      act.append(msg);
      tr.append(el('td', null, placeName(w.location_id) || '(teine koht)'), el('td', null, w.name), el('td', null, w.code),
        el('td', null, w.is_default ? 'müük võtab siit' : '—'), act);
      tb.append(tr);
    }
    rowsOf(table, th, tb);
    if (st.warehouses.length) body.append(table);
    if (!places.length) return;
    const name = el('input'); name.id = 'wh-name'; name.placeholder = 'nt Külmladu'; name.maxLength = 100;
    const loc = el('select'); loc.id = 'wh-loc';
    places.forEach((x, i) => loc.append(option(x.id, x.name, i === 0)));
    const def = el('input'); def.type = 'checkbox'; def.id = 'wh-default';
    const defL = el('label', 'inv-field'); defL.append(def, el('span', null, ' Müük võtab siit'));
    const mark = Date.now().toString(36).slice(-5).toUpperCase();        // of this form, not of this press: pressed again it is the same warehouse (F116)
    const msg = el('div'); msg.setAttribute('role', 'status'); msg.id = 'wh-msg';
    const save = el('button', 'primary-btn', 'Lisa ladu'); save.type = 'button'; save.id = 'wh-save';
    enterPresses([name], save);
    press(save, 'click', async () => {
      const n = name.value.trim();
      if (!n) { refuse(msg, 'Kirjuta lao nimi.', name); return; }
      save.disabled = true;
      try {
        await api('/api/v1/inventory/warehouses', { method: 'POST', body: {
          location_id: Number(loc.value), name: n, is_default: def.checked,
          code: `${slug(n).slice(0, 20)}-${mark}` } });
        announce(`Ladu ${n} lisatud`); await loadMasters(); await renderWarehouses(body, `Ladu ${n} lisatud.`);
      } catch (e) { save.disabled = false; msg.replaceChildren(stateBox('error', e instanceof ApiError && e.status === 403 ? 'Ladu saab lisada ainult oma kohta.' : errText(e))); }
    });
    const form = el('div', 'inv-form transfer-form');
    form.append(field('Uue lao nimi', name), field('Koht', loc), defL, save, msg);
    body.append(el('div', 'section-label', 'Lisa ladu'), form);
  }

  /** One ingredient row (select + quantity + remove) appended to ``rows``; ``onChange`` re-prices. */
  function rowAdder(rows, onChange, choices, qtyLabel, startSmall, skip = null) {
    const add = (itemId = '', qtyMicro = null, lossBp = 0) => {
      const row = el('div', 'inv-line recipe-line');
      const sel = el('select', 'inv-item'); sel.setAttribute('aria-label', 'Koostisosa');
sel.append(option('', '– koostisosa –')); goodsSelect(sel, choices, { skip, keep: itemId }); if (itemId) sel.value = String(itemId);
      const q = el('input', 'inv-qty'); q.inputMode = 'decimal'; q.placeholder = 'nt 0,5'; q.setAttribute('aria-label', qtyLabel);
      const unit = unitPick('recipe-unit', startSmall);
      const uomNow = () => item(Number(sel.value))?.uom;
      if (qtyMicro) { unit.set(uomNow(), readsSmall(qtyMicro, uomNow())); q.value = inputQty(qtyMicro, unit.isSmall()); }
      else if (itemId) unit.set(uomNow());         // a chosen item without a quantity: its unit is shown at once
      row.readQty = () => parseQtyIn(q.value, unit.isSmall());
      const loss = el('input', 'inv-loss'); loss.inputMode = 'decimal'; loss.placeholder = '0'; loss.setAttribute('aria-label', 'Kadu %');
      if (lossBp) loss.value = lossText(lossBp);
      loss.addEventListener('input', onChange);
      const del = el('button', 'qty-btn', '×'); del.type = 'button'; del.setAttribute('aria-label', 'Eemalda koostisosa');
      del.addEventListener('click', () => { row.remove(); work.add(rows); onChange(); });      // a row taken out is work too
      sel.addEventListener('change', () => { unit.set(uomNow()); onChange(); });
      unit.addEventListener('change', onChange); q.addEventListener('input', onChange);
      onEnter(row, () => {                         // the next ingredient without the mouse
        if (!sel.value && !q.value.trim()) return;
        if (!row.nextElementSibling) add();
        row.nextElementSibling.querySelector('.inv-item').focus();
      });
      row.append(cell('item', 'Koostisosa', sel), cell('qty', qtyLabel, q), unit, cell('loss', 'Kadu %', loss), del); rows.append(row);
    };
    return add;
  }

  // ------------------------------------------------------------ production (G8)
  // A batch recipe ("10 portions of soup take 2 kg potatoes") and the "Toota" button: the
  // ingredients leave the warehouse and the output enters it at exactly their cost. One
  // Idempotency-Key per filled-in form, so a double click or a retry produces once.

  let produceKey = null;

  async function renderProduction(body, flash) {
    body.replaceChildren(el('div', 'section-label', 'Tootmine (partiid)'),
      el('p', 'muted', 'Partii retsept ütleb, mis kulub ja mis valmib (nt 2 kg kartulit → 10 portsjonit suppi). ' +
        '„Toota“ võtab koostisosad laost ja paneb valmistoote lattu täpselt nende omahinnaga. ' +
        'Menüütoode võtab valmistoodet laost, kui see on toote juures laokaubaga seotud.'));
    if (flash) body.append(flash);
    const done = el('div'); done.id = 'prod-done';
    const plan = el('div', 'prep-plan'); plan.id = 'prep-plan'; body.append(plan);
    const outputs = inUse(st.items).filter((x) => x.kind !== 'resale');
    const pick = el('select'); pick.id = 'prod-item'; pick.setAttribute('aria-label', 'Mida toodetakse');
    pick.append(option('', '– vali valmistoode –'), ...outputs.map((x) => option(x.id, `${x.name} (${UOM_ET[x.uom] || x.uom})`, x.id === st.prodItem)),
      ...(wholeCompany() ? [option('new', '+ uus valmistoode')] : []));
    const head = el('div', 'inv-form transfer-form'); head.append(field('Valmistoode', pick));
    body.append(head);
    const area = el('div', 'inv-editor'); area.id = 'prod-editor'; body.append(area);
    pick.addEventListener('change', () => {
      if (pick.value === 'new') { st.prodItem = null; newOutputForm(area, body); return; }
      st.prodItem = Number(pick.value) || null; produceKey = null; renderProduction(body);
    });
    if (st.prodItem) await renderBatchRecipe(area, item(st.prodItem), body);
    body.append(done);
    await Promise.all([renderBatches(done), renderPlan(plan, done)]);
    if (wholeCompany()) body.append(batchFile.box(async () => { await loadMasters(); produceKey = null; await renderProduction(body); }));
  }

  function newOutputForm(area, body) {
    const name = el('input'); name.id = 'prod-new-name'; name.placeholder = 'nt Supp portsjon';
    const uom = el('select'); uom.id = 'prod-new-uom';
    for (const [v, t] of [['pcs', 'tk (portsjon)'], ['kg', 'kg'], ['l', 'l']]) uom.append(option(v, t));
    const msg = el('div'); msg.setAttribute('role', 'status');
    const save = el('button', 'primary-btn', 'Lisa valmistoode'); save.type = 'button'; save.id = 'prod-new-save';
    enterPresses([name], save);
    press(save, 'click', async () => {
      const n = name.value.trim();
      if (!n) { refuse(msg, 'Kirjuta valmistoote nimi.', name); return; }
      save.disabled = true;
      try {
        const { data } = await api('/api/v1/inventory/items', { method: 'POST',
          body: { name: n, kind: 'finished', uom: uom.value } });
        announce(`${n} lisatud`); await loadMasters(); st.prodItem = data.id; renderProduction(body);
      } catch (e) { save.disabled = false; msg.replaceChildren(stateBox('error', errText(e))); }
    });
    const form = el('div', 'inv-form transfer-form');
    form.append(field('Nimi', name), field('Ühik', uom), save, msg);
    area.replaceChildren(form); name.focus();
  }

  async function renderBatchRecipe(area, out, body) {
    const { data: current } = await api(`/api/v1/inventory/recipes?output_item_id=${out.id}`);
    const u = UOM_ET[out.uom] || out.uom;
    const showCost = (box) => (data) => {
      const part = data.lines.some((x) => x.no_cost_yet);
      const per = el('strong', null, part ? '—' : `${formatEuro(data.cost_per_unit_cents)}/${u}`); per.id = 'prod-unit-cost';
      const line = el('div', 'summary-line'); line.append(el('span', null, `Partii omahind ${part ? '—' : formatEuro(data.batch_cost_cents)}, ühik`), per);
      box.replaceChildren(line);
      if (part) box.append(noPrice());
    };
    if (!wholeCompany()) {                         // F125: what goes in and what comes out; making it stays open
      const seen = el('div', 'inv-cost'); seen.id = 'prod-cost';
      area.append(el('div', 'section-label', `Partii retsept: ${out.name}`), el('p', 'muted', current
        ? `Kehtib alates ${dayOf(current.valid_from)}. Ühest partiist valmib ${exactQty(current.yield_micro, out.uom)}.` : 'Retsepti veel pole.'), seen, everywhere());
      if (!current) return;
      costPreview(seen, () => ({ body: { yield_micro: current.yield_micro, lines: linesOf(current) } }), (data) => { showCost(seen)(data); seen.prepend(costLines(data)); })();
      area.append(produceForm(out, current, body), (await dishCards.card({ output_item_id: out.id }, out.name)).node); return;
    }
    const dish = await dishCards.card({ output_item_id: out.id }, out.name);     // asked first: the heading and its rows are drawn together
    area.append(el('div', 'section-label', `Partii retsept: ${out.name}`),
      el('p', 'muted', current ? `Kehtiv versioon ${current.version} (alates ${dayOf(current.valid_from)}). Salvestamine loob uue versiooni; tehtud partiid ei muutu.`
        : 'Retsepti veel pole. Kirjuta, mis ühte partiisse kulub ja kui palju sellest valmib.'));
    const rows = el('div', 'inv-lines'); rows.id = 'prod-lines';
    const yieldIn = el('input'); yieldIn.id = 'prod-yield'; yieldIn.inputMode = 'decimal'; yieldIn.placeholder = `nt 10 (${u})`;
    if (current) yieldIn.value = inputQty(current.yield_micro);
    const cost = el('div', 'inv-cost'); cost.id = 'prod-cost'; cost.setAttribute('role', 'status');
    const preview = costPreview(cost, () => {
      const { lines, problems } = readRecipeLines(rows); const y = parseQty(yieldIn.value);
      return { problems, body: problems.length || !lines.length || y === null ? null : { lines, yield_micro: y } };
    }, showCost(cost));
    const addRow = rowAdder(rows, preview, st.items.filter((x) => x.id !== out.id), 'Kogus partiis', false, out.id);
    for (const ln of current?.lines || []) addRow(ln.item_id, ln.clean_micro, ln.loss_bp);
    if (!current) addRow();
    yieldIn.addEventListener('input', preview);
    const add = el('button', 'secondary-btn', '+ koostisosa'); add.type = 'button'; add.id = 'prod-add';
    add.addEventListener('click', () => addRow());
    const msg = el('div', 'dialog-error'); msg.setAttribute('role', 'alert');
    const save = el('button', 'secondary-btn', 'Salvesta retsept'); save.type = 'button'; save.id = 'prod-recipe-save';
    enterPresses([yieldIn], save);
    press(save, 'click', async () => {
      const { lines, problems } = readRecipeLines(rows); const y = parseQty(yieldIn.value);
      if (problems.length) { msg.textContent = `Salvestamata: ${problems.join(' ')}`; rows.querySelector('[aria-invalid]')?.focus(); return; }
      if (!lines.length) { msg.textContent = 'Lisa vähemalt üks koostisosa koos kogusega.'; return; }
      if (y === null) { msg.textContent = `Kirjuta, kui palju partiist valmib (${u}).`; wrongField(yieldIn); return; }
      msg.textContent = ''; save.disabled = true;
      if (!await dish.save()) { msg.textContent = 'Retsept on salvestamata: paranda enne valmistamise juhis.'; save.disabled = false; return; }
      try {
        await api('/api/v1/inventory/recipes', { method: 'POST', body: { output_item_id: out.id, lines, yield_micro: y, valid_from: today() } });
        announce('Partii retsept salvestatud'); produceKey = null; renderProduction(body);
      } catch (e) { msg.textContent = errText(e); save.disabled = false; }
    });
    rows.addEventListener('input', () => { msg.textContent = ''; });      // what it said is being put right
    area.append(rows, add, lossNote(), field(`Partiist valmib (${u})`, yieldIn), cost, msg, save);
    preview();
    if (current) area.append(produceForm(out, current, body));
    area.append(dish.node);
  }

  const batchCount = (n) => { const v = /^\d{1,5}$/.test(n.value.trim()) ? Number(n.value.trim()) : 0; return v >= 1 && v <= 10000 ? v : 0; };
  /** Books made batches once: the key stays the same until the server has answered, so a lost answer books nothing twice. */
  function bookBatches(go, n, msg, what, key, then) {
    press(go, 'click', async () => {
      const batches = batchCount(n);
      if (!batches) { refuse(msg, 'Partiide arv on täisarv 1…10 000.', n); return; }
      go.disabled = true;
      try {
        const { data } = await api('/api/v1/inventory/production', { method: 'POST', headers: { 'Idempotency-Key': key.get() },
          body: { ...(typeof what === 'function' ? what() : what), batches } });
        key.drop();
        announce('Partii toodetud');
        const flash = el('div');
        flash.append(stateBox('ok', `Toodetud ${formatQty(data.output_qty_micro, data.uom)} ${data.name} (${whName(data.warehouse_id)}), ` +
          `${batchCost(data)}.`));
        if (data.short_ingredients) flash.append(stateBox('unconfirmed', 'Osa koostisosi oli laos vähem kui vaja: nende laoseis on nüüd miinuses. Kontrolli laoseisu ja ostuarveid.'));
        await then(flash);
      } catch (e) {
        go.disabled = false;
        if (refused(e)) key.drop();              // nothing moved
        msg.replaceChildren(stateBox('error', e instanceof ApiError && e.status === 403
          ? 'Toota saab ainult oma koha laos.' : errText(e)));
      }
    });
  }

  function produceForm(out, recipe, body) {
    const wh = el('select'); wh.id = 'prod-wh';
    const mayAct = fillOwn(wh);
    const n = el('input'); n.id = 'prod-batches'; n.inputMode = 'numeric'; n.value = '1';
    const msg = el('div'); msg.setAttribute('role', 'status'); msg.id = 'prod-msg';
    const past = earlier('prod-when', 'Tehtud varem?', 'Millal valmis');
    const go = el('button', 'primary-btn', 'Toota'); go.type = 'button'; go.id = 'prod-go'; go.disabled = !mayAct;
    remember('prod-wh', wh); enterPresses([n], go);
    bookBatches(go, n, msg, () => ({ output_item_id: out.id, warehouse_id: Number(wh.value), happened_at: past.iso() }),
      { get: () => (produceKey ||= newKey()), drop: () => { produceKey = null; } }, (flash) => renderProduction(body, flash));
    const form = el('div', 'inv-form transfer-form produce-form');
    form.append(field('Ladu', wh), field(`Partiisid (1 partii = ${formatQty(recipe.yield_micro, out.uom)})`, n), go, past.box, msg);
    return form;
  }

  /** „Mida valmis teha“: the batches tomorrow (or the rest of today) takes, ready to be booked when they are made.
   * Only this box and the list of batches are drawn again, so a recipe being written below stays as it is. */
  async function renderPlan(box, done, flash) {
    if (!ownWarehouses().length) return;
    const wh = el('select'); wh.id = 'prep-wh'; fillOwn(wh); remember('prod-wh', wh);
    const ahead = st.prepAhead ?? 1;
    const days = el('div', 'prep-days'); days.setAttribute('role', 'group'); days.setAttribute('aria-label', 'Mis päevaks');
    for (const [v, t] of [[1, 'Homseks'], [0, 'Tänaseks']]) {
      const b = el('button', 'secondary-btn', t); b.type = 'button'; b.id = `prep-day-${v}`; b.setAttribute('aria-pressed', String(v === ahead));
      b.addEventListener('click', () => { st.prepAhead = v; renderPlan(box, done).then(() => box.querySelector(`#prep-day-${v}`)?.focus()); });
      days.append(b);
    }
    wh.addEventListener('change', () => renderPlan(box, done).then(() => box.querySelector('#prep-wh')?.focus()));
    const turn = box.turn = {};                                  // a slower answer of an earlier choice is not drawn
    let d;
    try {
      ({ data: d } = await api(`/api/v1/inventory/production/plan?warehouse_id=${wh.value}&ahead=${ahead}`));
    } catch (e) {
      if (box.turn === turn) box.replaceChildren(el('div', 'section-label', 'Mida valmis teha'), stateBox('error', errText(e)));
      return;
    }
    if (box.turn !== turn) return;
    if (!d.make.length && !d.unknown.length) { box.replaceChildren(...(flash ? [flash] : [])); return; }       // no batch recipes yet
    const head = el('div', 'inv-form transfer-form');
    if (ownWarehouses().length > 1) head.append(field('Ladu', wh));
    head.append(days);
    box.replaceChildren(el('div', 'section-label', 'Mida valmis teha'), ...(flash ? [flash] : []), head);
    const todo = d.make.filter((x) => x.batches);
    if (!todo.length && d.make.length) box.append(stateBox('ok', ahead ? 'Homseks on kõike piisavalt.' : 'Tänaseks on kõike piisavalt.'));
    for (const x of todo) box.append(planRow(x, d.warehouse_id, ahead, box, done));
    if (d.short.length) {
      const note = el('div', 'pay-state unconfirmed prep-short'); note.setAttribute('role', 'status'); note.append(el('strong', null, 'Koostisosi jääb puudu'));
      for (const x of d.short) note.append(el('div', null, `${x.name}: vaja ${exactQty(x.need_micro, x.uom)}, laos ${inStock(x.have_micro, x.uom)}, puudu ${exactQty(x.short_micro, x.uom)}${x.made_here ? '. Tee see enne valmis.' : ''}`));
      box.append(note);
    }
    const rest = d.make.filter((x) => !x.batches);
    if (rest.length && todo.length) box.append(el('p', 'muted', `Piisab: ${rest.map((x) => `${x.name} (laos ${formatQty(x.have_micro, x.uom)})`).join(', ')}.`));
    if (d.unknown.length) box.append(el('p', 'muted', `Müüki on veel liiga vähe, et kogust öelda: ${d.unknown.map((x) => x.name).join(', ')}.`));
  }

  const inStock = (v, uom) => (v ? exactQty(v, uom) : formatQty(0, uom));      // "0 kg", never "0 g" beside kilograms
  const WEEKDAY = ['pühapäeva', 'esmaspäeva', 'teisipäeva', 'kolmapäeva', 'neljapäeva', 'reede', 'laupäeva'];
  function planWhy(x, ahead) {
    const q = (v) => exactQty(v, x.uom); const took = x.days.map((d) => inputQty(d.qty_micro)).join(', ');
    const from = x.basis === 'closed' ? 'Sel nädalapäeval on koht olnud kinni.'
      : x.basis === 'weekday' ? `Viimase ${x.days.length} ${WEEKDAY[new Date(`${x.days[0].date}T12:00:00Z`).getUTCDay()]} kulu: ${took}, keskmiselt ${q(x.usual_micro)}.`
        : `Viimase ${x.days.length} lahtioleku päeva kulu: ${took}, keskmiselt ${q(x.usual_micro)}.`;
    return [from, ahead && x.rest_of_today_micro ? `Täna kulub veel umbes ${q(x.rest_of_today_micro)}.` : '',
      !ahead && x.used_today_micro ? `Täna on kulunud ${q(x.used_today_micro)}.` : '',
      x.have_micro < 0 ? `Laoseis on miinuses (${q(x.have_micro)}): mõni valmis tehtud partii on kirja panemata.` : `Laos ${inStock(x.have_micro, x.uom)}.`].filter(Boolean).join(' ');
  }

  function planRow(x, warehouseId, ahead, box, done) {
    const row = el('div', 'margin-card prep-row'); row.dataset.item = x.item_id;
    const n = el('input'); n.id = `prep-n-${x.item_id}`; n.inputMode = 'numeric'; n.value = String(x.batches);
    const says = () => `Valmib ${batchCount(n) ? exactQty(x.yield_micro * batchCount(n), x.uom) : '–'}`;
    const gives = el('p', 'muted', says()); n.addEventListener('input', () => { gives.textContent = says(); });
    const msg = el('div'); msg.setAttribute('role', 'status');
    const go = el('button', 'primary-btn', 'Valmis, pane kirja'); go.type = 'button'; go.id = `prep-go-${x.item_id}`;
    enterPresses([n], go);
    const keys = st.prepKeys ||= {}; const at = `${warehouseId}:${x.item_id}`;
    bookBatches(go, n, msg, { output_item_id: x.item_id, warehouse_id: warehouseId }, { get: () => (keys[at] ||= newKey()), drop: () => { delete keys[at]; } },
      async (flash) => { done.replaceChildren(); await Promise.all([renderPlan(box, done, flash), renderBatches(done)]); });
    row.append(el('strong', null, x.name), el('p', null, planWhy(x, ahead)), el('p', null, `Vaja juurde teha ${exactQty(x.need_micro, x.uom)}.`),
      field(`Partiisid (1 partii = ${formatQty(x.yield_micro, x.uom)})`, n), gives, go, msg);
    return row;
  }

  async function renderBatches(body) {
    const { data: done } = await api('/api/v1/inventory/production');
    if (!done.length) { body.append(el('p', 'muted-p', 'Partiisid pole veel toodetud.')); return; }
    const table = el('table', 'sales-table inv-batches'); const th = el('thead'); const hr = el('tr');
    for (const h of ['Aeg', 'Valmistoode', 'Ladu', 'Kogus', 'Omahind', 'Ühik']) hr.append(el('th', null, h));
    th.append(hr); const tb = el('tbody');
    for (const b of done) {
      const tr = el('tr'); tr.dataset.batch = b.id;
      const name = el('td', null, `${b.name}${b.short_ingredients ? ' ⚠' : ''}`);
      if (b.cost_cents != null) name.append(stockEntriesDetails({
        css: 'batch-stock-entries', path: `/api/v1/inventory/production/${encodeURIComponent(b.id)}/stock-entries`,
        empty: 'Selle partii laokandeid ei leitud.', recipeVersion: b.recipe_version, showCogs: false,
      }));
      tr.append(el('td', null, b.created_at.slice(0, 16).replace('T', ' ')), name,
        el('td', null, whName(b.warehouse_id)), el('td', 'num', formatQty(b.output_qty_micro, b.uom)),
        ...(b.no_price.length && b.cost_cents != null
          ? ['hind puudub', 'hind puudub'].map((t) => { const c = el('td', 'num', t); c.title = b.no_price.join(', '); return c; })
          : [costCell(b.cost_cents), costCell(b.unit_cost_cents, (x) => `${formatEuro(x)}/${UOM_ET[b.uom] || b.uom}`)]));
      tb.append(tr);
    }
    rowsOf(table, th, tb); body.append(el('div', 'section-label', 'Toodetud partiid'), ...hiddenNote(done, 'cost_cents'), table);
  }

  /** Recipe rows -> {lines, problems}. Every problem names its ingredient and
   * marks its field, so the user sees exactly which row to fix. */
  function readRecipeLines(rows) {
    const lines = []; const problems = [];
    for (const row of rows.querySelectorAll('.recipe-line')) {
      const sel = row.querySelector('.inv-item'); const input = row.querySelector('input');
      const id = Number(sel.value); const raw = input.value.trim();
      const loss = row.querySelector('.inv-loss');
      for (const x of [input, loss]) { x.classList.remove('invalid'); x.removeAttribute('aria-invalid'); }
      sel.classList.remove('invalid'); sel.removeAttribute('aria-invalid');
      if (!id && !raw && !loss.value.trim()) continue;
      const name = id ? (item(id)?.name || 'Koostisosa') : 'Koostisosa';
      if (!id) { problems.push(raw ? `Vali koostisosa kogusele „${raw}“.` : 'Vali koostisosa, mille kadu on kirjas.'); sel.classList.add('invalid'); sel.setAttribute('aria-invalid', 'true'); continue; }
      const q = row.readQty();
      if (q === null) {
        problems.push(raw ? `${name}: „${raw}“ ei ole kogus. Kirjuta näiteks 0,5.` : `${name}: kogus puudub.`);
        input.classList.add('invalid'); input.setAttribute('aria-invalid', 'true'); continue;
      }
      const lost = readLoss(loss.value);
      if (lost === null) {
        problems.push(`${name}: kadu „${loss.value.trim()}“ ei sobi. Kirjuta protsent 0 kuni 90, näiteks 20.`);
        loss.classList.add('invalid'); loss.setAttribute('aria-invalid', 'true'); continue;
      }
      lines.push({ item_id: id, clean_micro: q, loss_bp: lost });
    }
    return { lines, problems };
  }

  const linesOf = (recipe) => recipe.lines.map((x) => ({ item_id: x.item_id, qty_micro: x.qty_micro }));
  const noPrice = () => el('p', 'muted', 'Osal koostisosadel pole veel ostuhinda, seepärast omahinda ei saa arvutada. Kinnita nende ostuarve.');
  const lossNote = () => el('p', 'muted', 'Kirjuta kogus, mis läheb toitu. Kui osa kaubast läheb koorimisel või puhastamisel kaotsi, lisa kadu: laost võetakse siis rohkem.');
  const lossText = (bp) => String(bp / 100).replace('.', ',');
  /** „20“, „12,5“ or „20 %“ -> hundredths of a per cent; empty = no loss; null = not a loss (0 to 90). */
  function readLoss(text) {
    const m = /^(\d{1,2})(?:[.,](\d{1,2}))?\s*%?$/.exec(text.trim());
    if (!m) return text.trim() ? null : 0;
    const bp = Number(m[1]) * 100 + Number((m[2] || '').padEnd(2, '0'));
    return bp <= 9000 ? bp : null;
  }

  function costLines(d) {
    const tbl = el('table', 'sales-table'); const tb = el('tbody'); const th = el('thead'); const hr = el('tr');
    for (const [h, num] of [['Koostisosa'], ['Laost läheb', 1], ['Omahind', 1]]) hr.append(el('th', num ? 'num' : null, h)); th.append(hr);
    for (const ln of d.lines) {
      const tr = el('tr');
      tr.append(el('td', null, ln.name), el('td', 'num', exactQty(ln.qty_micro, ln.uom)),
        el('td', 'num', ln.no_cost_yet ? 'hind puudub' : formatEuro(ln.cost_cents)));
      tb.append(tr);
    }
    tbl.append(th, tb); return tbl;
  }

  function renderCost(box, d) {
    const sum = el('div', 'inv-summary');
    const part = d.lines.some((x) => x.no_cost_yet);                    // a sum with a price missing would look too good
    const pct = part || d.food_cost_bp == null ? '—' : `${(d.food_cost_bp / 100).toLocaleString('et-EE', { maximumFractionDigits: 1 })} %`;
    for (const [k, v, id] of [['Omahind portsjonis', part ? '—' : formatEuro(d.cost_per_unit_cents), 'cost-per-portion'],
      ['Müügihind (km-ta)', formatEuro(d.price_net_cents), 'price-net'], ['Toorainekulu %', pct, 'food-cost'],
      ['Marginaal portsjonilt', part ? '—' : formatEuro(d.margin_cents), 'margin']]) {
      const row = el('div', 'summary-line'); const val = el('strong', null, v); val.id = id;
      row.append(el('span', null, k), val); sum.append(row);
    }
    box.replaceChildren(costLines(d), sum);
    if (part) box.append(noPrice());
  }

  /** Live update (stock.changed): re-read the stock list or the open card;
   * never touches a form the user is typing in. */
  async function refresh() {
    const body = root && root.querySelector('#inv-body');
    if (!body || st.tab !== 'stock' || (st.card && !st.card.name)) return;      // the card is only being opened
    if (st.order === 'levels') return;             // a form: the person is typing in it
    if (body.contains(document.activeElement) && document.activeElement.matches('.ord-qty, .ord-from, .ord-new-from, .ord-add, #ord-new select')) return;    // typing a quantity
    try { await (st.card ? renderCard(body) : st.order ? renderOrder(body) : renderStock(body)); } catch { /* next event or reopen */ }
  }

  /** The tab the next render opens; unsaved work of the one before is put aside there as always. */
  function show(tab, look = null) { putAside(); st.tab = tab; st.look = look; st.count = null; st.exact = Boolean(look?.exact);
    st.card = look?.card ? { item_id: look.card } : null;
    st.order = look?.order === 'tellimine' ? 'list' : look?.order === 'miinimumid' ? 'levels' : null; }

  return { render, refresh, offerPanel, recipePanel, unfinished, forget, show };
}
