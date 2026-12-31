// The goods an event takes from the stock, and what of them comes back (#415 W2). The plan fills the form; a person takes. The
// server counts the cost. One form at a time; a press after a lost answer takes nothing twice.
import { formatEuro } from '../one/format.mjs';
import { typedMoment, when } from '../one/dates.mjs';
import { wrong, wrongField } from './fill.mjs';
import { UOM_ET, formatQty, inputQty, parseQtyIn } from './inventory.mjs';
import { unitTools } from './qty-unit.mjs';

const P = '/api/v1/admin/catering'; const STOCK = '/api/v1/inventory';

/** ``saved(result)``: the server's whole result. ``reread()`` asks for it again. */
export function createGoods({ call, el, stateBox, button, field, errText }, { saved, reread }) {
  const box = el('div', 'event-costs event-goods'); const { unitPick } = unitTools(el);
  let event = null; let open = null; let asked = null; let opening = false;
  const close = () => { open?.f.remove(); open = null; asked = null; };
  const once = (path, body) => {
    const words = JSON.stringify([path, body]);
    if (asked?.words !== words) asked = { words, key: crypto.randomUUID() };
    return call(path, { method: 'POST', body: { ...body, request_key: asked.key } });
  };

  /** One line of goods: its name, what is known of it, how much. ``start`` is what stands there at first. */
  function line(g, start) {
    const li = el('li'); const qty = el('input'); qty.type = 'text'; qty.inputMode = 'decimal'; qty.autocomplete = 'off'; qty.className = 'goods-qty'; qty.setAttribute('aria-label', `${g.name}: kogus`);
    const unit = unitPick('goods-unit', false); const small = g.uom !== 'pcs' && start > 0 && start < 1_000_000; unit.set(g.uom, small); unit.setAttribute('aria-label', `${g.name}: ühik`);
    const fill = (micro) => { qty.value = micro > 0 ? inputQty(micro, unit.isSmall()) : ''; echo.show(); };
    const echo = el('small', 'muted'); echo.setAttribute('aria-live', 'polite');      // a thousand grams are read as a kilo
    echo.show = () => { const q = unit.isSmall() ? parseQtyIn(qty.value, true) : null; echo.textContent = q >= 1_000_000 ? `= ${formatQty(q, g.uom)}` : ''; };
    qty.addEventListener('input', echo.show); unit.addEventListener('change', echo.show); const put = el('span', 'goods-put'); put.append(qty, unit); if (unit.hidden) put.append(el('span', 'muted', UOM_ET[g.uom]));
    const say = el('span'); const told = el('small'); say.append(el('strong', null, g.name), told, echo); li.append(say, put); fill(start);
    qty.dataset.start = qty.value;
    return { li, qty, item: g.item_id, fill, tell([t, short]) { told.textContent = t; told.className = short ? 'catering-shortage' : 'muted'; }, read() {
      const t = qty.value.trim(); if (!t || /^0+([.,]0*)?$/.test(t)) return null;
      const micro = parseQtyIn(t, unit.isSmall()); if (micro === null) throw wrong(`Kirjuta kogus arvuna: ${g.name}.`, qty);
      return { item_id: g.item_id, qty_micro: micro };
    } };
  }

  /** ``head`` stands above the lines, ``foot`` below them; ``send(lines, happened_at, seen)`` gives the request. */
  function form(place, { rows, head = [], foot = [], label, none, send }) {
    close();
    const f = el('div', 'event-cost-form'); const msg = el('div'); msg.setAttribute('role', 'alert'); const list = el('ul', 'goods-lines'); list.append(...rows.map((r) => r.li));
    const me = { f, rows, list, seen: event.goods.seen }; let busy = false;
    const at = el('input'); at.type = 'datetime-local'; at.id = 'event-goods-at'; const past = field('Millal see oli', at); past.hidden = true;
    const earlier = button('Oli varem?', 'secondary-btn', 'event-goods-earlier', () => { earlier.hidden = true; past.hidden = false; at.focus(); });
    const go = async () => {
      if (busy) return;
      msg.replaceChildren(); let work;
      try {
        const lines = me.rows.map((r) => r.read()).filter(Boolean); if (!lines.length) throw wrong(none, me.rows[0]?.qty);
        work = send(lines, { seen: me.seen, ...(at.value ? { happened_at: typedMoment(at.value) } : {}) });
      } catch (e) { msg.append(stateBox('error', e.message)); if (e.input) wrongField(e.input); return; }
      busy = true; f.inert = true;
      try { const { data } = await work; if (open === me) close(); saved(data); } catch (e) {
        const lost = !e.status || e.status >= 500;
        msg.append(stateBox('error', lost ? 'Vastus jäi saamata. Vajuta uuesti: topelt kaupa ei võeta.' : errText(e)));
        if (/event goods changed meanwhile/.test(e.message || '') && await reread()) { me.seen = event.goods.seen; me.follow?.(event.goods.plan); }   // now they see it, and may press again
      } finally { busy = false; f.inert = false; }
    };
    const ok = button(label, 'primary-btn', 'event-goods-save', go); const act = el('div', 'event-cost-do'); act.append(ok, button('Loobu', 'secondary-btn', 'event-goods-cancel', close));
    f.addEventListener('input', () => { msg.replaceChildren(); for (const x of f.querySelectorAll('[aria-invalid]')) x.removeAttribute('aria-invalid'); });
    f.addEventListener('keydown', (ev) => {
      if (ev.key !== 'Enter' || ev.isComposing || !ev.target.matches('.goods-qty')) return;
      ev.preventDefault(); const all = [...f.querySelectorAll('.goods-qty')]; const next = all[all.indexOf(ev.target) + 1];
      if (next) { next.focus(); next.select(); } else ok.focus();                 // the last one leads to the button, it does not press it
    });
    f.append(...head, list, ...foot, earlier, past, msg, act); place.append(f); open = me;
    me.rows[0]?.qty.focus(); me.rows[0]?.qty.select(); f.scrollIntoView({ block: 'nearest' });
    return me;
  }

  async function take(place, said) {
    if (opening) return;
    opening = true; said.replaceChildren(); let stock; let items; const about = event.draft_id;
    try { [{ data: stock }, { data: items }] = await Promise.all([call(`${STOCK}/stock`), call(`${STOCK}/items?in_use=true`)]); } catch (e) {
      said.append(stateBox('error', `Laoseis jäi lugemata. ${errText(e)} Vajuta uuesti.`)); return;
    } finally { opening = false; }
    if (event?.draft_id !== about) return;
    const g = event.goods; const house = el('select'); house.id = 'event-goods-from'; for (const w of g.warehouses) house.append(new Option(w.name, w.id, false, w.id === g.warehouse_id));
    const there = (item) => stock.find((x) => x.item_id === item && x.warehouse_id === Number(house.value))?.qty_micro || 0;
    const lacks = (p) => there(p.item_id) < Math.max(0, p.planned_micro - p.taken_micro);
    const known = (p) => [[`${lacks(p) ? 'Laos ainult' : 'Laos'} ${formatQty(there(p.item_id), p.uom)}`, p.planned_micro ? `plaanis ${formatQty(p.planned_micro, p.uom)}` : null, p.taken_micro > 0 ? `juba võetud ${formatQty(p.taken_micro, p.uom)}` : null].filter(Boolean).join(' · '), lacks(p)];
    const row = (p) => { const r = Object.assign(line(p, Math.max(0, p.planned_micro - p.taken_micro)), { p }); r.tell(known(p)); return r; };
    const rows = g.plan.map(row); const more = el('select'); more.id = 'event-goods-more';
    const choices = () => more.replaceChildren(new Option('Vali kaup', ''), ...items.filter((x) => !me.rows.some((r) => r.item === x.id)).sort((a, b) => a.name.localeCompare(b.name, 'et')).map((x) => new Option(`${x.name} (${UOM_ET[x.uom] || x.uom})`, x.id)));
    const me = form(place, { rows, label: 'Võta laost', none: 'Kirjuta vähemalt ühe kauba kogus.',
      head: [el('p', 'muted', 'Kogused on plaanist: muuda, kui võtad teisiti. Kassas müüdud roogade kaup on laost juba maha läinud.'), ...(g.warehouses.length > 1 ? [field('Laost', house)] : [])],
      foot: [field('Lisa kaup, mida plaanis ei ole', more)],
      send: (lines, rest) => once(`${P}/drafts/${encodeURIComponent(event.draft_id)}/goods`, { warehouse_id: Number(house.value), lines, ...rest }) });
    choices(); me.under = 'take'; if (!rows.length) more.focus();
    // Somebody took meanwhile: what nobody has touched here follows the plan again, what was typed stays.
    me.follow = (plan) => { for (const r of me.rows) {
      const now = plan.find((x) => x.item_id === r.item); if (!now) continue;
      const own = r.qty.value !== r.qty.dataset.start; r.p = now; r.tell(known(now));
      if (!own) { r.fill(Math.max(0, now.planned_micro - now.taken_micro)); r.qty.dataset.start = r.qty.value; }
    } };
    house.addEventListener('change', () => { for (const r of me.rows) r.tell(known(r.p)); });
    more.addEventListener('change', () => {
      const x = items.find((i) => i.id === Number(more.value)); if (!x) return;
      const r = row({ item_id: x.id, name: x.name, uom: x.uom, planned_micro: 0, taken_micro: 0 }); me.rows.push(r); me.list.append(r.li); choices(); r.qty.focus();
    });
  }

  function giveBack(t, place) {
    const left = t.lines.filter((x) => x.qty_micro > x.back_micro);
    const rows = left.map((x) => { const r = line(x, 0); r.tell([`Väljas ${formatQty(x.qty_micro - x.back_micro, x.uom)}`]); return r; });
    const all = button('Kõik tagasi', 'secondary-btn', 'event-goods-all', () => { rows.forEach((r, i) => r.fill(left[i].qty_micro - left[i].back_micro)); });
    const me = form(place, { rows, label: 'Too lattu tagasi', none: 'Kirjuta, kui palju tagasi tuli.', head: [all],
      send: (lines, rest) => once(`${P}/goods/${encodeURIComponent(t.entry_id)}/back`, { lines, ...rest }) });
    me.under = t.entry_id;
  }

  /** What is typed in the open form stays where it was while the figures around it are drawn anew. */
  function draw(r) {
    if (event?.draft_id !== r.draft_id) close();
    event = r; const g = r.goods; const list = el('ul', 'event-cost-list'); const places = {}; const under = el('div'); const said = el('div'); said.setAttribute('role', 'alert');
    for (const t of g.takes) {
      const li = el('li'); const out = t.lines.some((x) => x.qty_micro > x.back_micro); const say = el('span'); li.className = out ? '' : 'gone';
      say.append(el('strong', null, [when(t.at), g.warehouses.length > 1 ? g.warehouses.find((w) => w.id === t.warehouse_id)?.name : null, t.by].filter(Boolean).join(' · ')),
        ...t.lines.map((x) => el('small', 'muted', `${x.name} ${formatQty(x.qty_micro, x.uom)}${x.back_micro ? `, tagasi ${formatQty(x.back_micro, x.uom)}` : ''}`)));
      if (t.lines.some((x) => x.negative_stock && x.qty_micro > x.back_micro)) say.append(el('small', 'catering-shortage', 'Laos ei olnud nii palju: laoseis läks miinusesse.'));
      li.append(say, el('span', 'num', formatEuro(t.value_cents)));
      if (out) { const b = button('Too tagasi', 'secondary-btn', null, () => giveBack(t, li)); b.setAttribute('aria-label', `Too tagasi: ${t.lines.map((x) => x.name).join(', ')}`); li.append(b); }
      places[t.entry_id] = li; list.append(li);
    }
    const add = el('div', 'catering-chips'); add.append(button(g.took ? 'Võta veel kaupa' : 'Võta kaup laost', 'secondary-btn', 'event-goods-take', () => take(under, said)));
    box.replaceChildren(el('strong', null, 'Kaup laost'), list);
    if (g.unpriced.length) box.append(stateBox('warning', `Kauba kulu ei saa öelda: ostuhind puudub (${g.unpriced.join(', ')}).`));
    box.append(add, said, under);
    if (open) (places[open.under] || under).append(open.f);
  }
  return { box, draw, clear() { close(); event = null; box.replaceChildren(); },
    unsaved: () => Boolean(open?.rows.some((r) => r.qty.value !== r.qty.dataset.start)) };
}
