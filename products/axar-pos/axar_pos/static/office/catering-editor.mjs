// One event: who and when, the menu by courses, the other costs; what it costs and leaves is always beside it.
import { centsToInput, formatEuro, parseEuroInput } from '../one/format.mjs';
import { createHistory } from './catering-history.mjs';
import { offerPill } from './catering-offer.mjs';
import { createWorkDone } from './catering-work-done.mjs';
import { createWorkPlan } from './catering-work.mjs';
import { COSTS, SECTIONS, showResult } from './catering-result.mjs';
import { groupOrder } from './lists.mjs';

const P = '/api/v1/inventory/catering';
const WAIT_MS = 350;                                       // after the last key, before the figures are asked again
const whole = (input) => (/^\d+$/.test(input.value) && Number(input.value) > 0 && Number(input.value) <= 10000 ? Number(input.value) : null);

export function createEditor({ call, el, stateBox, button, field, errText, recipePanel, ownsPay, openShares }, { offers, warehouses, meta, menus }, { back, offer, saved: gotNumber, copied }) {
  const box = el('div', 'catering-workspace'); box.id = 'catering';
  const rows = []; const costInputs = new Map();
  let stands = null;                                       // the offer this event stands in
  let saved = null;                                        // { id, revision } of the event on the server
  let version = 0, estimate = null, dirty = false, saving = false, pendingSave = null, timer = 0, section = '', group = null, asking = null;

  const input = (id, value, type = 'text') => { const i = el('input'); if (id) i.id = id; i.type = type; i.value = value; return i; };
  const select = (id, values, value) => {
    const s = el('select'); if (id) s.id = id;
    for (const [v, t] of values) { const o = el('option', null, t); o.value = v; s.append(o); }
    if (value != null) s.value = value; return s;
  };
  const watch = (node) => { node.addEventListener('input', changed); return node; };

  // ------------------------------------------------------------ the event
  const title = input('catering-title', ''); title.maxLength = 160; title.placeholder = 'Näiteks: Kase 50. sünnipäev';
  title.addEventListener('input', () => { dirty = true; leaving = false; msg.textContent = ''; state(); });
  const guests = watch(input('catering-guests', '', 'number')); guests.min = '1'; guests.max = '10000'; guests.inputMode = 'numeric';
  const date = watch(input('catering-day', '', 'date')); date.min = meta.today;            // today is almost never the day of the party
  const warehouse = watch(select('catering-warehouse', warehouses.map((w) => [w.id, w.name]), (warehouses.find((w) => w.is_default) || warehouses[0])?.id));
  const about = el('div', 'catering-grid catering-about');
  const fromWhere = field('Ladu, kust kaup tuleb', warehouse); fromWhere.hidden = warehouses.length < 2;
  about.append(field('Sündmuse nimi', title), field('Kuupäev', date), field('Külalisi', guests), fromWhere);

  // ------------------------------------------------------------ the menu
  const menu = el('div', 'catering-lines'); menu.id = 'catering-lines';
  const courses = new Map(SECTIONS.map(([key, label]) => {
    const part = el('section', 'catering-course'); part.dataset.section = key; part.hidden = true;
    const h = el('h3', null, label); part.append(h); menu.append(part); return [key, part];
  }));
  const heads = el('div', 'catering-line catering-heads'); heads.setAttribute('aria-hidden', 'true');
  heads.append(...['Roog', 'Kogus', 'Arvestus', 'Hind KM-ga', 'Kokku', ''].map((t) => el('span', null, t))); menu.prepend(heads);
  const nothing = el('p', 'muted', 'Menüü on tühi.'); menu.append(nothing);

  function place(model) { courses.get(model.section.value).append(model.row); shape(); }
  function shape() { for (const part of courses.values()) part.hidden = !part.querySelector('.catering-line'); nothing.hidden = rows.length > 0; heads.hidden = !rows.length; }
  function addLine(p, from = null, focus = false) {
    if (rows.length >= 100) { pickMsg.textContent = 'Ühes menüüs kuni 100 rida.'; return; }
    const row = el('div', 'catering-line'); row.dataset.product = p.id;
    const count = watch(input(null, String(from?.count ?? 1), 'number')); count.min = '1'; count.max = '10000'; count.inputMode = 'numeric';
    const basis = watch(select(null, [['per_guest', 'inimese kohta'], ['fixed', 'kokku']], from?.basis));
    const price = watch(input(null, from?.proposed_unit_gross_cents == null ? '' : centsToInput(from.proposed_unit_gross_cents)));
    price.inputMode = 'decimal'; price.placeholder = p.price_cents ? centsToInput(p.price_cents) : 'Hind puudub';
    const course = select(null, SECTIONS, from ? from.section || 'other' : section || courseOf(p));
    if (focus) { const same = rows.find((r) => r.p.id === p.id && r.section.value === course.value); if (same) { pickMsg.textContent = `${p.name} on juba menüüs. Muuda kogust.`; same.count.focus(); same.count.select(); return; } }
    const sum = el('span', 'catering-sum num'); const model = { p, count, basis, price, section: course, row, sum };
    course.addEventListener('change', () => { place(model); course.focus(); changed(); });
    const off = button('Eemalda', 'secondary-btn', null, () => { rows.splice(rows.indexOf(model), 1); row.remove(); shape(); changed(); });
    off.setAttribute('aria-label', `Eemalda: ${p.name}`);
    const rest = el('div', 'catering-rest'); rest.hidden = true; rest.append(field('Käik', course), off);
    const more = button('⋯', 'secondary-btn catering-off', null, () => { rest.hidden = !rest.hidden; more.setAttribute('aria-expanded', String(!rest.hidden)); if (!rest.hidden) course.focus(); });
    more.setAttribute('aria-label', `Käik või eemaldamine: ${p.name}`); more.setAttribute('aria-expanded', 'false'); more.title = 'Muuda käiku või eemalda';
    const dish = el('div', 'catering-name');
    const how = button(p.name, 'link-btn row-link', null, () => dishDialog(p, how)); how.dataset.recipe = p.id; how.setAttribute('aria-label', `Retsept ja pildid: ${p.name}`); dish.append(how);
    row.append(dish, field('Kogus', count), field('Arvestus', basis), field('Hind KM-ga', price), sum, more, rest);
    rows.push(model); place(model); changed();
    if (focus) pickMsg.textContent = `Lisatud: ${p.name} → ${SECTIONS.find(([k]) => k === course.value)[1]}.`;
  }

  /** Where the dish stood the last time; a new one goes by its group and can be moved from its row. */
  const courseOf = (p) => meta.sections?.[p.id] || (/joo[gk]|kohv|tee\b|vein|õlu|mahl/i.test(p.group || '') ? 'drinks' : /magus|kook|dessert/i.test(p.group || '') ? 'dessert' : /eelroa|salat|suupis/i.test(p.group || '') ? 'starter' : 'main');

  /** The recipe of a dish over the menu: the menu being written stays as it is underneath. */
  function dishDialog(p, from) {
    const over = el('dialog', 'dish-dialog'); over.id = 'dish-dialog'; over.setAttribute('aria-label', `Retsept ja pildid: ${p.name}`);
    const box = el('div'); let newRecipe = false; const ways = { unsaved: () => false, saved: () => { newRecipe = true; } };
    const ask = stateBox('unconfirmed', 'Siin on salvestamata muudatusi. Salvesta need või sulge salvestamata.'); ask.hidden = true;
    const shut = button('Sulge', 'secondary-btn', 'dish-dialog-close', () => {
      if (ways.unsaved() && ask.hidden) { ask.hidden = false; shut.textContent = 'Sulge salvestamata'; return; }
      over.close();
    });
    box.addEventListener('input', () => { ask.hidden = true; shut.textContent = 'Sulge'; });
    const head = el('div', 'dish-dialog-head'); head.append(el('h2', null, p.name), shut);
    over.addEventListener('cancel', (e) => { e.preventDefault(); shut.click(); });
    over.addEventListener('close', () => { over.remove(); from.focus(); if (newRecipe) changed(); });       // the cost is counted anew
    over.append(head, ask, box); (from.closest('.office-main') || document.body).append(over); over.showModal(); recipePanel(box, p.id, ways);
  }

  // ------------------------------------------------------------ what can be added
  const pickMsg = el('p', 'muted'); pickMsg.setAttribute('role', 'status');
  const search = input('catering-search', '', 'search'); search.placeholder = 'Roa nimi või kood';
  const matches = el('div', 'catering-matches'); matches.id = 'catering-matches';
  const groups = [...new Set(offers.map((p) => p.group).filter(Boolean))].sort(groupOrder);
  const chips = (cls, label, all, now, choose) => {
    const strip = el('div', cls); strip.setAttribute('role', 'group'); strip.setAttribute('aria-label', label);
    for (const [key, text] of all) {
      const b = button(text, `category-btn${key === now ? ' active' : ''}`, null, () => {
        for (const x of strip.children) { x.classList.toggle('active', x === b); x.setAttribute('aria-pressed', String(x === b)); } choose(key);
      });
      b.setAttribute('aria-pressed', String(key === now)); b.dataset.key = key ?? ''; strip.append(b);
    }
    return strip;
  };
  const words = (x) => x.toLocaleLowerCase('et-EE');
  function showMatches() {
    const asked = words(search.value.trim());
    const found = offers.filter((p) => (asked ? words(`${p.name} ${p.sku}`).includes(asked) : !group || p.group === group));
    matches.replaceChildren(...found.slice(0, 40).map((p) => {
      const b = button('', 'secondary-btn catering-dish', null, () => { addLine(p, null, true); if (search.value && matchMedia('(pointer: fine)').matches && document.activeElement === b) search.select(); }); b.dataset.productId = p.id;
      b.append(el('span', null, p.name), el('small', 'muted', p.price_cents ? formatEuro(p.price_cents) : 'hind puudub')); return b;
    }));
    if (!found.length) matches.append(el('p', 'muted', 'Sellist rooga ei leitud.'));
    if (found.length > 40) matches.append(el('p', 'muted', `${found.length} rooga, näha 40. Täpsusta otsingut.`));
  }
  search.addEventListener('input', showMatches);
  const picker = el('section', 'catering-picker'); picker.id = 'catering-picker';
  const into = select('catering-into', [['', 'Käik: pakub programm'], ...SECTIONS], ''); into.addEventListener('change', () => { section = into.value; });
  const top = el('div', 'catering-find'); top.append(field('Lisa roog', search), field('Käik', into)); picker.append(top);
  search.addEventListener('keydown', (e) => { if (e.key !== 'Enter' || !search.value.trim()) return; e.preventDefault(); const first = matches.querySelector('button'); if (first) { first.click(); search.select(); } });
  if (groups.length > 1) picker.append(chips('catering-chips', 'Tooterühm', [[null, 'Kõik'], ...groups.map((g) => [g, g])], null, (g) => { group = g; search.value = ''; showMatches(); }));
  picker.append(matches, pickMsg);

  // ------------------------------------------------------------ menu templates
  const useMenu = select('catering-menu-select', [['', 'Vali menüümall…'], ...menus.map((m) => [m.menu_id, `${m.name} · ${m.lines.length} rooga`])]);
  useMenu.addEventListener('change', () => { const m = menus.find((x) => x.menu_id === useMenu.value); if (m) fillFrom(m); });
  const menuMsg = el('p', 'muted'); menuMsg.setAttribute('role', 'status'); menuMsg.id = 'catering-menu-msg';
  function fillFrom(m) {
    const lost = [];
    for (const ln of m.lines) { const p = offers.find((x) => x.id === ln.product_id); if (p && ln.sold) addLine(p, ln); else lost.push(ln.name); }
    menuMsg.textContent = `Lisatud menüü „${m.name}“.${lost.length ? ` Enam ei müüda, jäi välja: ${lost.join(', ')}.` : ''}`; useMenu.value = '';
  }
  const menuName = input('catering-menu-name', ''); menuName.maxLength = 120; menuName.placeholder = 'Näiteks: Kohvipaus';
  const menuFor = select('catering-menu-place', [...(meta.whole_company ? [['', 'Kogu ettevõte']] : []), ...meta.places.map((x) => [x.id, x.name])]);
  const sameMenu = () => menus.find((m) => m.may_change && String(m.location_id ?? '') === menuFor.value && words(m.name) === words(menuName.value.trim()));
  const nameMenu = () => { menuSave.textContent = sameMenu() ? 'Uuenda malli' : 'Salvesta mall'; };
  menuName.addEventListener('input', nameMenu); menuFor.addEventListener('change', nameMenu);
  let menuAsk = null;                                      // the same press again must not make a second menu
  const menuSave = button('Salvesta mall', 'secondary-btn', 'catering-menu-save', async () => {
    let lines; const name = menuName.value.trim();
    try { lines = linesNow(); } catch (e) { menuSaid.textContent = e.message; return; }
    if (!name) { menuSaid.textContent = 'Kirjuta mallile nimi.'; menuName.focus(); return; }
    const old = sameMenu();
    const ask = { menu_id: old?.menu_id ?? null, expected_revision: old?.revision ?? 0, location_id: menuFor.value ? Number(menuFor.value) : null, name, lines };
    if (!menuAsk || menuAsk.text !== JSON.stringify(ask)) menuAsk = { text: JSON.stringify(ask), key: crypto.randomUUID() };
    try {
      const { data: m } = await call(`${P}/menus`, { method: 'POST', body: { ...ask, request_key: menuAsk.key } });
      const at = menus.findIndex((x) => x.menu_id === m.menu_id); if (at < 0) menus.push(m); else menus[at] = m;
      let o = [...useMenu.options].find((x) => x.value === m.menu_id); if (!o) { o = el('option'); o.value = m.menu_id; useMenu.append(o); }
      o.textContent = `${m.name} · ${m.lines.length} rooga`; menuUse.hidden = false; nameMenu();
      menuSaid.textContent = `Mall „${m.name}“ salvestatud.`;
    } catch (e) { menuSaid.textContent = !e.status || e.status >= 500 ? 'Salvestuse vastus jäi saamata. Vajuta uuesti: teist malli ei teki.' : errText(e); }
  });
  const menuSaid = el('p', 'muted'); menuSaid.setAttribute('role', 'status'); menuSaid.id = 'catering-menu-said';
  const keepMenu = el('details', 'offer-fold'); keepMenu.id = 'catering-menu-keep';
  const keepForm = el('div', 'catering-grid'); keepForm.append(field('Malli nimi', menuName), field('Kellele', menuFor), menuSave);
  keepMenu.append(el('summary', null, 'Salvesta menüü mallina'), keepForm, menuSaid);
  const menuUse = field('Alusta mallist', useMenu); menuUse.hidden = !menus.length;

  // ------------------------------------------------------------ other costs
  const costs = el('div', 'catering-grid');
  for (const [key, label] of COSTS) {
    const i = watch(input(`catering-cost-${key}`, '')); i.inputMode = 'decimal'; i.placeholder = 'Teadmata'; costInputs.set(key, i); costs.append(field(label, i));
  }
  // Planned hours give the cost of work; the plain field stays for who knows only the sum. Never both.
  const labour = costInputs.get('labour'); const plan = createWorkPlan({ el, button, field }, { changed: () => { labourCents = undefined; byHours(); changed(); } });
  let labourCents;                                         // the server's sum of the hours; undefined until it answers
  const byHours = () => { labour.closest('.inv-field').hidden = plan.any(); };
  const typed = () => [...costInputs].filter(([key]) => key !== 'labour' || !plan.any()).map(([, i]) => i);
  const zero = button('Teisi kulusid ei ole', 'secondary-btn', 'catering-zero-costs', () => { for (const i of typed()) if (!i.value.trim()) i.value = '0'; changed(); });
  zero.title = 'Kirjutab tühjadesse kulude lahtritesse 0';
  const costNow = el('span', 'offer-holds'); const costHead = el('summary', null, 'Töö ja muud kulud'); costHead.append(costNow);
  const costCard = el('details', 'offer-fold catering-card catering-costs'); costCard.id = 'catering-costs'; costCard.append(costHead, el('p', 'muted', 'Eurodes, käibemaksuta. Klient neid ei näe.'), plan.box, costs, zero);
  /** What the closed line holds: the sum of what is typed and how many are still unknown. */
  function costsSaid() {
    if (plan.any() && labourCents === undefined) { costNow.textContent = 'arvutan'; return; }
    const all = typed().map((i) => i.value.trim()); const known = all.filter(Boolean); const cents = known.map(parseEuroInput);
    if (plan.any()) { all.push('hours'); if (labourCents !== null) { known.push('hours'); cents.push(labourCents); } }
    costNow.textContent = !known.length ? 'lisamata, ainult meile näha' : cents.includes(null) ? 'kontrolli summasid' : `${formatEuro(cents.reduce((a, b) => a + b, 0))}${known.length < all.length ? ` · ${all.length - known.length} teadmata` : ''}`;
  }

  // ------------------------------------------------------------ the figures
  // On a phone the figures are below the menu: the main two stay at the lower edge and lead there.
  const miniText = el('strong'); const mini = el('div', 'catering-mini'); mini.id = 'catering-mini'; mini.hidden = true;
  mini.append(miniText, button('Vaata', 'secondary-btn', null, () => side.scrollIntoView({ block: 'start' })));
  const result = el('div', 'catering-result'); result.id = 'catering-result'; result.setAttribute('aria-live', 'polite');
  const calc = el('p', 'muted'); calc.id = 'catering-calc'; calc.setAttribute('role', 'status');
  const msg = el('div', 'dialog-error'); msg.id = 'catering-msg'; msg.setAttribute('role', 'alert');
  const status = el('span', 'muted'); status.id = 'catering-draft-status';
  const client = el('p', 'event-stands'); client.id = 'catering-client'; client.setAttribute('role', 'status'); client.hidden = true;

  let note = null;                                         // "saved" is true only until the next change
  function tell(kind, text) { note?.remove(); note = stateBox(kind, text); result.prepend(note); }
  function linesNow() {
    if (!rows.length) throw Error('Lisa menüüsse vähemalt üks roog.');
    const order = SECTIONS.map(([k]) => k);
    return [...rows].sort((a, b) => order.indexOf(a.section.value) - order.indexOf(b.section.value)).map((r) => {
      const n = whole(r.count); const c = r.price.value.trim() ? parseEuroInput(r.price.value) : null;
      if (!n) throw Error(`${r.p.name}: kogus on täisarv 1–10 000.`);
      if (r.price.value.trim() && (c === null || c > 100000000)) throw Error(`${r.p.name}: kontrolli hinda.`);
      return { product_id: r.p.id, count: n, basis: r.basis.value, proposed_unit_gross_cents: c, section: r.section.value };
    });
  }
  function requestNow() {
    if (!warehouse.value) throw Error('Vali ladu, kust kaup tuleb.');
    if (!date.value) throw Error('Vali sündmuse kuupäev.');
    if (date.value < meta.today) throw Error('Sündmus on möödas: seda ei arvutata ümber. Näha on salvestatud arvestus.');
    const n = whole(guests); if (!n) throw Error('Kirjuta külaliste arv.');
    const lines = linesNow(); const work = plan.now(); const other = {};
    for (const [key, i] of costInputs) {
      if (key === 'labour' && work.length) { other[key] = null; continue; }
      const c = i.value.trim() ? parseEuroInput(i.value) : null;
      if (i.value.trim() && (c === null || c > 100000000)) throw Error('Kontrolli kulude summasid.');
      other[key] = c;
    }
    return { warehouse_id: Number(warehouse.value), event_date: date.value, guests: n, lines, costs: other, ...(work.length ? { work } : {}) };
  }
  function changed() {
    version++; dirty = true; estimate = null; leaving = false; note?.remove(); msg.textContent = ''; clearTimeout(timer); state();
    timer = setTimeout(() => { calculate(); }, WAIT_MS);
  }
  /** The figures of what is on the screen now, or null with the reason said. An older answer never replaces a newer one. */
  function calculate() {
    clearTimeout(timer); const mine = version;
    let request;
    try { request = requestNow(); } catch (e) { stale(e.message); return Promise.resolve(null); }
    if (asking?.version === mine) return asking.answer;
    result.setAttribute('aria-busy', 'true'); calc.textContent = 'Arvutan…';
    const answer = (async () => {
      try {
        const { data } = await call(`${P}/preview`, { method: 'POST', body: request });
        if (version !== mine) return null;
        estimate = data; show(data); calc.textContent = ''; state();
        return data;
      } catch (e) {
        if (version === mine) stale(e.code === 'variant_required' ? 'Seda toodet müüakse variantidena. Vali otsingust kindel variant.' : errText(e), true);
        return null;
      } finally { if (asking?.version === mine) asking = null; }
    })();
    asking = { version: mine, answer }; return answer;
  }
  /** What is shown is no longer about what is typed: it stays readable, but marked. */
  function stale(why, again = false) {
    if (!result.querySelector('.catering-first')) result.replaceChildren();
    result.setAttribute('aria-busy', result.children.length ? 'true' : 'false'); calc.textContent = why;
    if (again) calc.append(' ', button('Proovi uuesti', 'secondary-btn', 'catering-calculate', () => calculate()));
  }
  function show(d) {
    miniText.textContent = `${formatEuro(d.gross_per_guest_cents)} inimene ${d.estimated_result_cents == null ? '' : `· tulemus ${formatEuro(d.estimated_result_cents)}`}`.trim(); mini.hidden = false;
    showResult({ el, stateBox, button, timezone: meta.timezone, addCosts: () => { costCard.open = true; costCard.scrollIntoView({ block: 'center' }); typed().find((i) => !i.value.trim())?.focus({ preventScroll: true }); } }, d, result); result.removeAttribute('aria-busy');
    plan.show(d.work); if (d.work) labourCents = d.work.cost_cents; costsSaid();
    const left = [...rows];                                // the answer comes in the order the lines were asked
    for (const l of d.menu) {
      const at = left.findIndex((r) => r.p.id === l.product_id && (r.section.value === (l.section || 'other')) && whole(r.count) === l.count && r.basis.value === l.basis);
      if (at >= 0) left.splice(at, 1)[0].sum.replaceChildren(el('strong', null, formatEuro(l.gross_cents)), el('small', 'muted', `${l.quantity} portsjonit`));
    }
  }

  // ------------------------------------------------------------ saving
  const save = button('Salvesta', 'secondary-btn', 'catering-draft-save', () => saveNow());
  /** True when the event on the screen is the saved one. */
  async function saveNow() {
    if (saving) return false;
    if (!pendingSave) {
      if (!title.value.trim()) { msg.textContent = 'Kirjuta sündmusele nimi.'; title.focus(); return false; }
      const now = estimate || await calculate();
      if (!now) { msg.textContent = calc.textContent || 'Andmed muutusid. Vajuta uuesti.'; return false; }
      pendingSave = { draft_id: saved?.id ?? null, expected_revision: saved?.revision ?? 0, request_key: crypto.randomUUID(),
        title: title.value, preview: requestNow(), estimate_hash: now.estimate_hash };
    }
    saving = true; lock(true); msg.textContent = '';
    try {
      const { data: d } = await call(`${P}/drafts`, { method: 'POST', body: pendingSave });
      box.parentElement?.parentElement?.querySelector(':scope > .inv-kept')?.remove();      // said true only until it is saved
      pendingSave = null; dirty = false; identity(d.draft_id, d.revision, d.offer); gotNumber(d.draft_id); estimate = d.estimate; show(d.estimate); workDone.show(d);
      tell('ok', `Sündmus v${d.revision} salvestatud.`);
      save.textContent = 'Salvesta'; lock(false); return true;
    } catch (e) {
      if (!e.status || e.status >= 500) {                  // nobody knows whether it was saved: the same request answers that
        msg.textContent = 'Salvestuse vastus jäi saamata. Proovi sama salvestust uuesti.'; save.textContent = 'Proovi salvestamist uuesti';
      } else {
        const gone = pendingSave.draft_id; pendingSave = null; lock(false); save.textContent = 'Salvesta'; msg.textContent = errText(e);
        if (e.status === 409) await why409(gone);
      }
      return false;
    } finally { saving = false; state(); }
  }
  /** Refused: either somebody else saved this event, or prices and stock moved since the figures were worked out. */
  async function why409(id) {
    let newest = null;
    if (id) { try { newest = (await call(`${P}/drafts/${encodeURIComponent(id)}`)).data; } catch { /* said below */ } }
    if (newest && newest.revision !== saved.revision) { msg.textContent = `Keegi salvestas vahepeal versiooni v${newest.revision}. Sinu muudatused on alles: salvesta need koopiana või ava sündmus uuesti.`; return; }
    estimate = null; version++; await calculate();
    msg.textContent = 'Hinnad või laoseis muutusid vahepeal. Arvutasin uuesti: vaata üle ja salvesta.';
  }
  const lock = (on) => { work.inert = on; history.panel.inert = on; };
  const history = createHistory({ call, el, stateBox, button, field, errText, timezone: meta.timezone, onScreen: () => box.isConnected,
    current: () => saved, back: () => historyOpen.focus() });
  const historyOpen = button('Versioonid', 'secondary-btn', 'catering-history-open', () => history.open());
  const offerOpen = button('Salvesta ja tee pakkumine', 'primary-btn', 'catering-offer-open', async () => {
    if ((dirty || pendingSave || !saved) && !await saveNow()) return;                                     // the offer is of a saved version: one press does both
    offer(saved.id);
  });
  const stop = (text) => { msg.textContent = text; msg.scrollIntoView({ block: 'nearest' }); };           // the message stands beside the price, the press may be far from it
  const workDone = createWorkDone({ call, el, stateBox, button, field, errText, ownsPay }, { today: meta.today, openShares: (day) => {
    if (dirty || pendingSave) { stop('Salvesta enne: sündmuse muudatused läheksid muidu kaotsi.'); return; }
    if (workDone.unsaved()) { stop('Kulu või kaup on kirjutamata: kirjuta see enne või loobu.'); return; }
    openShares(day);
  }, place: (over) => {                                    // from its day on what an event took is the work here; before it, the menu is
    const after = over ? about : costCard; if (after.nextElementSibling !== workDone.box) after.after(workDone.box);
  } });
  const copy = button('Tee koopia', 'secondary-btn', 'catering-copy', () => {
    copied(); identity(null, 0); title.value = `${title.value.trim()} – variant`.slice(0, 160); changed(); title.focus(); title.select();
  });
  let leaving = false;
  const leave = button('← Sündmused', 'secondary-btn', 'catering-back', () => {
    if (pendingSave) { msg.textContent = 'Viimase salvestuse vastus on teadmata. Vajuta enne „Proovi salvestamist uuesti“.'; return; }
    if (((dirty && rows.length) || workDone.unsaved()) && !leaving) { leaving = true; msg.textContent = 'Muudatused on salvestamata. Lahkumiseks vajuta „← Sündmused“ veel kord.'; return; }
    back();
  });
  function identity(id, revision, offered = null) {
    if (saved?.id !== id) { history.close(); workDone.clear(); }
    stands = offered; saved = id ? { id, revision } : null; warehouse.disabled = Boolean(id); state();
  }
  /** Whose event it is, what the client has said and what a change means to them and to the kitchen. */
  function standing() {
    client.hidden = !stands; if (!stands) return;
    const old = stands.event_revision < saved.revision, yes = stands.state === 'accepted' && stands.chosen;
    const warn = yes && old ? `Klient kinnitas versiooni v${stands.event_revision}. Köök teeb selle järgi, kuni klient on uue kinnitanud.`
      : yes && dirty ? 'Muudad kinnitatud sündmust. Köök teeb senise järgi, kuni klient on muudatuse kinnitanud.'
        : old ? `Pakkumises on versioon v${stands.event_revision}, uuemat klient ei näe.` : '';
    const key = `${stands.offer_id} ${stands.revision} ${stands.state} ${stands.expired} ${warn}`; if (client.dataset.key === key) return;      // said once, not at every letter
    client.dataset.key = key; client.replaceChildren(offerPill(el, stands), el('strong', null, stands.client), el('span', 'muted', stands.number), el('span', 'stands-warn', warn));
  }
  function state() {
    standing();
    status.textContent = `${saved ? `Salvestatud v${saved.revision}` : 'Salvestamata'}${saved && dirty ? ' · muudatused salvestamata' : ''} · sisemine arvestus`;
    save.disabled = saving; offerOpen.disabled = saving; offerOpen.textContent = saved && !dirty && !pendingSave ? 'Kliendi pakkumine →' : 'Salvesta ja tee pakkumine'; for (const b of [historyOpen, copy]) b.hidden = !saved; costsSaid();
  }

  // ------------------------------------------------------------ the page
  const work = el('div', 'catering-work');
  const menuCard = el('section', 'catering-card'); menuCard.append(el('h2', 'today-title', 'Menüü'), menuUse, menuMsg, menu, picker, keepMenu); about.classList.add('catering-card');
  work.append(about, menuCard, costCard, workDone.box);
  const side = el('aside', 'catering-side'); side.setAttribute('aria-label', 'Hind ja tulemus');
  const actions = el('div', 'catering-actions'); actions.append(offerOpen, save, copy, historyOpen);
  side.append(calc, result, msg, actions);
  const head = el('div', 'catering-bar'); head.append(leave, status);
  const page = el('div', 'catering-page'); page.append(work, side);
  box.append(head, client, history.panel, page, mini);

  /** ``start``: { id } a saved event, { menu } a new one from a menu, {} an empty one. */
  async function show_(body, start) {
    body.replaceChildren(box); showMatches(); identity(null, 0); shape();
    if (start.menu) { fillFrom(start.menu); }
    if (!start.id) { dirty = false; state(); calc.textContent = 'Hind tuleb siia, kui kuupäev, külaliste arv ja menüü on olemas.'; clearTimeout(timer); title.focus(); return; }
    lock(true); actions.inert = true; calc.textContent = 'Laadin sündmust…';
    try {
      const { data: d } = await call(`${P}/drafts/${encodeURIComponent(start.id)}`);
      if (!box.isConnected) return;
      title.value = d.title; warehouse.value = String(d.warehouse_id); guests.value = String(d.guests); date.value = d.event_date;
      if (d.event_date < meta.today) date.min = d.event_date;
      for (const [key, i] of costInputs) { const n = d.request.costs[key]; i.value = n == null ? '' : centsToInput(n); }
      plan.fill(d.request.work); byHours();
      for (const ln of d.request.lines) addLine(offers.find((x) => x.id === ln.product_id)
        || { id: ln.product_id, name: d.estimate.menu.find((x) => x.product_id === ln.product_id)?.name || 'Toodet enam ei müüda' }, ln);
      clearTimeout(timer); dirty = false; identity(d.draft_id, d.revision, d.offer); show(d.estimate); workDone.show(d); calc.textContent = '';
      tell('empty', `Salvestatud arvestus v${d.revision}. Tänaste hindadega arvutan uuesti, kui midagi muudad.`);
      estimate = null; lock(false); actions.inert = false;
    } catch (e) { if (box.isConnected) box.replaceChildren(stateBox('error', errText(e)), button('← Sündmused', 'secondary-btn', null, back)); }
  }
  return { show: show_, unsaved: () => dirty || Boolean(pendingSave) || workDone.unsaved(), resumed: () => state() };
}
