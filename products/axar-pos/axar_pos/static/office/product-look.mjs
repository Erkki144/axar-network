// The product card's figures and the blocks „Soodustused“ and „Laoseis“ (owner 30.12).
//
// Who and how, written down before the code:
// - The owner opens a product and sees at once what it earns, what is left, how it sold in a week. No press is needed.
// - A shelf looks wrong: the number is typed beside the warehouse, „Loendatud“ books it. Zero is asked about once more.
// - The minimum is set where the stock is seen. The place manager writes on the own warehouse, sees the others.
// - A discount that holds for everything or through a group is told, not offered to be taken off here.
// - Nothing is worked out in the browser: every figure comes from the server.
import { formatEuro } from '../one/format.mjs';
import { formatQty, inputQty, parseQty } from './inventory.mjs';
import { enterPresses, wrongField } from './fill.mjs';

const percent = (bp) => `${(bp / 100).toLocaleString('et-EE', { maximumFractionDigits: 1 })} %`;

export function createProductLook({ call, el, stateBox, announce, button, field, errText, wholeCompany, openStock }) {
  const range = (values, words) => {
    const known = values.filter((v) => v != null); if (!known.length) return '—';
    const low = Math.min(...known), high = Math.max(...known); return low === high ? words(low) : `${words(low)}–${words(high)}`;
  };

  /** The strip under the name. */
  function facts(p, d) {
    const box = el('dl', 'card-facts'); box.id = 'card-facts';
    const say = (key, name, value, small, bad = false) => {
      const x = el('div', bad ? 'card-fact bad' : 'card-fact'); x.dataset.fact = key;
      x.append(el('dt', null, name), el('dd', null, value)); if (small) x.append(el('small', null, small)); box.append(x);
    };
    const base = p.prices[0].price_cents, own = p.places.filter((x) => x.own && x.price_cents != null).length;
    if (p.kind === 'open_price') say('price', 'Hind', 'Vaba summa', 'küsitakse kassas');
    else say('price', 'Põhihind', base == null ? 'kinnitamata' : formatEuro(base), own ? `oma hind ${own} kohas` : 'koos käibemaksuga');
    const m = d.margins, bad = m.some((r) => r.over), blind = [...new Set(m.flatMap((r) => r.no_price))];
    if (m.length) {
      say('cost', 'Toorainekulu', range(m.map((r) => r.cost_cents), formatEuro), blind.length ? `ostuhind puudub: ${blind.join(', ')}` : range(m.map((r) => r.cost_bp), percent), bad);
      say('earns', 'Müügikate', range(m.map((r) => r.earns_cents), formatEuro), bad ? 'toorainekulu on üle piiri' : 'hinnast ilma käibemaksuta', bad);
    } else say('cost', 'Toorainekulu', '—', p.stock_mode === 'none' ? 'laoga sidumata' : 'arvutamiseks pole andmeid');
    if (d.stock?.length === 1) {
      const x = d.stock[0], all = x.warehouses.reduce((n, w) => n + w.qty_micro, 0);
      say('stock', p.stock_mode === 'item' ? 'Laos' : `Laos: ${x.name}`, formatQty(all, x.uom), x.warehouses.length > 1 ? `${x.warehouses.length} laos kokku` : x.warehouses[0].name, all < 0);
    } else if (d.stock?.length) {
      const out = d.stock.filter((x) => x.warehouses.every((w) => w.qty_micro <= 0));
      say('stock', 'Koostisosi', String(d.stock.length), out.length ? `otsas: ${out.map((x) => x.name).join(', ')}` : 'kõiki on laos', out.length > 0);
    }
    say('sold', 'Müüdud 7 päevaga', `${d.sales.qty.toLocaleString('et-EE')} tk`, `${formatEuro(d.sales.net_cents)} koos käibemaksuga`);
    return box;
  }

  // ------------------------------------------------------------------ discounts

  const size = (d) => `${d.up_to ? 'kuni ' : ''}${d.pct} %${d.needs_manager ? ', juhataja PIN-iga' : ''}`;

  function discountsBox(p, d, limitField, again) {
    const box = el('section', 'cat-stock'); box.id = 'card-discounts';
    const msg = el('div'); msg.id = 'card-discounts-msg'; msg.setAttribute('role', 'status');
    const put = async (x, on) => {
      try {
        await call(`/api/v1/catalog/products/${p.id}/discounts/${x.id}`, { method: 'POST', body: { on } });
        const text = on ? `Soodustus „${x.name}“ kehtib nüüd ka sellele tootele.` : `Soodustus „${x.name}“ sellele tootele enam ei kehti.`;
        announce(text); await again(stateBox('ok', text));
      } catch (e) {
        msg.replaceChildren(stateBox('error', /only product of the discount/.test(e.message) ? `See on soodustuse „${x.name}“ ainus toode. Lõpeta soodustus vaates „Soodustused“.` : errText(e)));
      }
    };
    box.append(el('div', 'section-label', 'Soodustused'));
    if (limitField) box.append(limitField);
    const list = el('ul', 'trace-list'); list.id = 'card-discount-list';
    for (const x of d.discounts.filter((y) => y.by && y.by !== 'all')) {
      const li = el('li'); li.dataset.discount = x.name;
      li.append(el('strong', null, x.name), ` · ${size(x)}${x.by === 'group' ? ' · rühma kaudu' : x.by === 'base' ? ' · põhitoote kaudu' : ''} `);
      if (x.by === 'product' && wholeCompany()) {
        const off = button('Eemalda', 'link-btn', null, () => put(x, false)); off.setAttribute('aria-label', `Eemalda soodustus: ${x.name}`); li.append(off);
      }
      list.append(li);
    }
    const all = d.discounts.filter((x) => x.by === 'all'), free = d.discounts.filter((x) => !x.by);
    if (!list.children.length) list.append(el('li', 'muted', 'Ainult selle toote soodustusi pole.'));
    box.append(list);
    if (p.discount_max_now === 0) box.append(el('p', 'muted', 'Sellele tootele soodustust ei anta: ka allolevad jätavad selle vahele.'));
    if (all.length) box.append(el('p', 'muted', `Kõigile toodetele kehtivad: ${all.map((x) => `${x.name} (${size(x)})`).join(', ')}.`));
    if (free.length && wholeCompany()) {
      const pick = el('select'); pick.id = 'card-discount-pick';
      pick.append(...[['', 'Vali soodustus'], ...free.map((x) => [String(x.id), `${x.name} · ${size(x)}`])].map(([v, t]) => { const o = el('option', null, t); o.value = v; return o; }));
      const add = button('Lisa soodustus', 'secondary-btn', 'card-discount-add', async () => {
        const x = free.find((y) => String(y.id) === pick.value);
        if (!x) { msg.replaceChildren(stateBox('error', 'Vali soodustus.')); wrongField(pick); return undefined; }
        return put(x, true);
      });
      const line = el('div', 'card-line'); line.append(field('Lisa sellele tootele', pick), add); box.append(line);
    }
    box.append(msg); return box;
  }

  // ------------------------------------------------------------------ stock

  function stockRows(p, d, again) {
    const box = el('section', 'cat-stock'); box.id = 'card-stock';
    const msg = el('div'); msg.id = 'card-stock-msg'; msg.setAttribute('role', 'status');
    box.append(el('div', 'section-label', p.stock_mode === 'recipe' ? 'Koostisosade laoseis' : 'Laoseis'));
    if (!d.stock) { box.append(el('p', 'muted', 'Laoseisu nägemiseks on vaja lao õigust.')); return box; }
    if (!d.stock.length) { box.append(el('p', 'muted', 'See toode ei võta laost midagi. Vali all „Retsept“ või „Laokaup“, siis näed siin laoseisu.')); return box; }
    for (const x of d.stock) box.append(goods(x, d.stock.length > 1, msg, again));
    box.append(msg); return box;
  }

  function goods(x, folded, msg, again) {
    const table = el('table', 'cat-table card-stock-table'); table.dataset.goods = x.name;
    const LABELS = ['Ladu', 'Laos', 'Miinimum', 'Tarnija', 'Loetud kogus'];
    const hr = el('tr'); for (const h of LABELS) hr.append(el('th', null, h)); table.append(hr);
    for (const w of x.warehouses) {
      const tr = el('tr'); tr.dataset.warehouse = w.name; if (w.qty_micro < 0) tr.classList.add('bad');
      const low = w.min_qty_micro != null && w.qty_micro < w.min_qty_micro;
      const left = el('td', null); left.append(el('strong', null, formatQty(w.qty_micro, x.uom)));
      if (low) left.append(el('small', 'price-late', 'alla miinimumi'));
      if (w.on_way_qty_micro) left.append(el('small', null, `tulemas ${formatQty(w.on_way_qty_micro, x.uom)}`));
      const name = el('td', null, w.name); if (w.sells) name.append(el('small', null, 'siit võtab müük'));
      if (!w.yours) { tr.append(name, left, el('td', 'muted', '—'), el('td', 'muted', '—'), el('td', 'muted', 'teine koht')); }
      else {
        const min = el('input', 'card-qty'); min.inputMode = 'decimal'; min.autocomplete = 'off'; min.value = w.min_qty_micro == null ? '' : inputQty(w.min_qty_micro);
        min.placeholder = 'pole'; min.setAttribute('aria-label', `${x.name}, ${w.name}: miinimum`);
        const keep = button('Salvesta', 'secondary-btn card-min-save', null, () => saveMin(x, w, min, msg, again)); keep.hidden = true;
        min.addEventListener('input', () => { keep.hidden = min.value.trim() === (w.min_qty_micro == null ? '' : inputQty(w.min_qty_micro)); inSight(keep); });
        const seen = el('input', 'card-qty'); seen.inputMode = 'decimal'; seen.autocomplete = 'off'; seen.setAttribute('aria-label', `${x.name}, ${w.name}: loetud kogus`);
        const book = button('Loendatud', 'secondary-btn card-count', null, () => count(x, w, seen, msg, again)); book.hidden = true;
        seen.addEventListener('input', () => { book.hidden = !seen.value.trim(); inSight(book); });
        enterPresses([min], keep); enterPresses([seen], book);
        const a = el('td'), b = el('td'); a.append(min, keep); b.append(seen, book);
        tr.append(name, left, a, el('td', null, w.supplier || '—'), b);
      }
      [...tr.cells].forEach((c, n) => { c.dataset.label = LABELS[n]; }); table.append(tr);
    }
    const more = button('Ava laokaart', 'link-btn card-open-stock', null, () => openStock(x.item_id));
    if (!folded) { const wrap = el('div'); wrap.append(table, more); return wrap; }
    const all = x.warehouses.reduce((n, w) => n + w.qty_micro, 0), det = el('details', 'card-goods'); det.dataset.goods = x.name;
    const head = el('summary'); head.append(el('span', null, x.name), el('strong', all <= 0 ? 'bad' : null, formatQty(all, x.uom)));
    det.append(head, table, more); return det;
  }

  /** A button that appears while typing stands inside the window, not half under its edge. */
  const inSight = (b) => { if (!b.hidden) b.scrollIntoView({ block: 'nearest' }); };

  async function saveMin(x, w, input, msg, again) {
    const typed = input.value.trim(), min = typed ? parseQty(typed) : null;
    if (typed && min == null) { msg.replaceChildren(stateBox('error', `Vigane kogus: ${typed}. Kirjuta näiteks 2,5; tühi = miinimumi pole.`)); wrongField(input); return; }
    const target = min == null ? null : w.target_qty_micro == null || w.target_qty_micro >= min ? w.target_qty_micro : min;
    try {
      await call('/api/v1/inventory/levels', { method: 'PUT', body: { warehouse_id: w.warehouse_id, lines: [{ item_id: x.item_id,
        min_qty_micro: min, target_qty_micro: target, was_min: w.min_qty_micro, was_target: w.target_qty_micro }] } });
      const text = min == null ? `${x.name}, ${w.name}: miinimumi enam pole.` : `${x.name}, ${w.name}: miinimum ${formatQty(min, x.uom)}.`;
      announce(text); await again(stateBox('ok', text));
    } catch (e) { msg.replaceChildren(stateBox('error', e.status === 409 ? 'Keegi muutis seda miinimumi vahepeal. Ava tootekaart uuesti.' : errText(e))); }
  }

  async function count(x, w, input, msg, again) {
    const typed = input.value.trim(), none = /^0+([.,]0+)?$/.test(typed), qty = none ? 0 : parseQty(typed);
    if (qty == null) { msg.replaceChildren(stateBox('error', `Vigane kogus: ${typed}. Kirjuta, kui palju on riiulis, näiteks 2,5.`)); wrongField(input); return; }
    if (none && !window.confirm(`Kas laos „${w.name}“ pole kaupa „${x.name}“ enam üldse?`)) return;
    try {
      const { data } = await call(`/api/v1/inventory/items/${x.item_id}/count`, { method: 'POST', body: { warehouse_id: w.warehouse_id, counted_qty_micro: qty, confirm_zero: none } });
      const diff = data.lines.find((l) => l.item_id === x.item_id)?.adjustment_qty_micro ?? 0;
      const text = `${x.name}, ${w.name}: laos ${formatQty(qty, x.uom)}${diff ? ` (${diff > 0 ? 'juurde' : 'puudu'} ${formatQty(Math.abs(diff), x.uom)})` : ', seis klappis'}. Kirjas inventuuride all.`;
      announce(text); await again(stateBox('ok', text));
    } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
  }

  return { facts, discountsBox, stockRows, load: async (id) => (await call(`/api/v1/catalog/products/${id}/overview`)).data };
}
