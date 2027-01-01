import { officeLabel } from './office-navigation.mjs';
// AXAR ONE — office: the price labels of one place (price_labels.py).
//
// The server says what is sold there on the day, at which price and with which allergens; here the person chooses whose
// labels go on paper. What is new or has changed in a week is chosen beforehand. The sheet on the screen is the one that
// prints. A label never says that food is free of an allergen: what is not checked, it tells to ask.
import { allergen } from '../ui-shared/allergen-words.mjs';
import { formatEuro } from '../one/format.mjs';
import { day as dayOf, when } from '../one/dates.mjs';
import { printPart } from './print.mjs';

const SIZES = [['small', 'Väike, 21 lehel'], ['middle', 'Keskmine, 8 lehel'], ['large', 'Suur, 2 lehel']];
const ASK = 'Allergeenide kohta küsi teenindajalt.';

export function createLabelsOffice({ call, el, stateBox, button, field, errText, openProduct }) {
  const st = { place: null, day: '', size: 'small', food: true, q: '', picked: new Set(), key: '', told: new Set() };
  let turn = 0;

  async function render(body) {
    const mine = ++turn;
    if (!body.querySelector('#labels')) body.replaceChildren(el('p', 'muted-p', 'Laadin…'));
    let data;
    try {
      const q = new URLSearchParams(); if (st.place) q.set('location_id', st.place); if (st.day) q.set('day', st.day);
      ({ data } = await call(`/api/v1/pricing/labels?${q}`));
    } catch (e) {
      if (mine !== turn) return;
      st.place = null; st.day = '';
      body.replaceChildren(el('div', 'section-label', officeLabel('labels')), stateBox('error', errText(e)), button('Proovi uuesti', 'secondary-btn', 'labels-refresh', () => render(body)));
      return;
    }
    if (mine !== turn || !body.isConnected) return;
    const key = `${data.location_id}/${data.day}`;                   // another place or day has other changed prices
    if (st.key !== key) { st.key = key; st.picked = new Set(); st.told = new Set(); }
    // Chosen beforehand once for each price: one the person took off stays off, a price approved since then comes along.
    for (const x of data.labels) if (x.changed && !st.told.has(`${x.product_id}/${x.price_cents}`)) { st.told.add(`${x.product_id}/${x.price_cents}`); st.picked.add(x.product_id); }
    const at = document.activeElement?.id;
    body.replaceChildren(draw(body, data));
    if (at) body.querySelector(`#${CSS.escape(at)}`)?.focus({ preventScroll: true });
  }

  function choice(id, options, value, change) {
    const s = el('select'); s.id = id;
    for (const [v, text] of options) { const o = el('option', null, text); o.value = v; s.append(o); }
    s.value = value; s.addEventListener('change', () => change(s.value)); return s;
  }

  function draw(body, data) {
    const box = el('div'); box.id = 'labels';
    box.append(el('div', 'section-label', officeLabel('labels')),
      el('p', 'muted', `Uued ja viimase ${data.new_days} päeva jooksul muutunud hinnad on ette valitud. Sildil on sama hind, mida küsib selle koha kassa.`));
    const sheet = el('article', 'paper label-sheet'); sheet.id = 'label-sheet';                  // „paper“: the print button above prints it too
    sheet.dataset.name = `Hinnasildid ${data.places.find((x) => x.id === data.location_id).name} ${data.day}`;
    const print = button('', 'primary-btn', 'labels-print', () => printPart(sheet, sheet.dataset.name)); sheet.setAttribute('aria-label', 'Trükileht');
    const count = el('p', 'muted'); count.setAttribute('role', 'status');
    const warn = el('div'); warn.id = 'labels-warn';

    const set = el('div', 'cat-form');
    if (data.places.length > 1) set.append(field('Müügikoht', choice('labels-place', data.places.map((x) => [String(x.id), x.name]), String(data.location_id), (v) => { st.place = v; render(body); })));
    const on = el('input'); on.type = 'date'; on.id = 'labels-day'; on.min = data.today; on.value = data.day;
    on.addEventListener('change', () => { if (!on.value) on.value = data.today; st.day = on.value === data.today ? '' : on.value; render(body); });
    set.append(field('Hinnad päeval', on), field('Sildi suurus', choice('labels-size', SIZES, st.size, (v) => { st.size = v; show(); })));
    const food = el('input'); food.type = 'checkbox'; food.id = 'labels-food'; food.checked = st.food;
    food.addEventListener('change', () => { st.food = food.checked; show(); });
    const foodL = el('label', 'cat-check'); foodL.append(food, el('span', null, 'Allergeenid sildile'));

    const list = el('div', 'label-picks'); list.setAttribute('role', 'group'); list.setAttribute('aria-label', 'Tooted');
    const rows = [...data.labels].sort((a, b) => (a.group_place ?? 1e9) - (b.group_place ?? 1e9) || a.group.localeCompare(b.group, 'et') || a.name.localeCompare(b.name, 'et'));
    const heads = new Map(); const lines = [];
    for (const x of rows) {
      if (!heads.has(x.group)) { const h = el('h3', null, x.group); heads.set(x.group, h); list.append(h); }
      const i = el('input'); i.type = 'checkbox'; i.value = String(x.product_id); i.checked = st.picked.has(x.product_id);
      i.addEventListener('change', () => { if (i.checked) st.picked.add(x.product_id); else st.picked.delete(x.product_id); show(); });
      const l = el('label', 'cat-check'); const words = el('span', 'label-words'); words.append(el('span', null, x.name));
      const more = [x.changed ? (x.was_cents == null ? 'uus' : `enne ${formatEuro(x.was_cents)}`) : '',
        x.timed ? 'on ka ajahind, sildil on tavahind' : '',
        x.next ? `alates ${when(x.next.from)} ${x.next.price_cents == null ? 'ei müüda' : formatEuro(x.next.price_cents)}` : ''].filter(Boolean).join(' · ');
      if (more) words.append(el('small', null, more));
      l.append(i, words, el('strong', 'num', formatEuro(x.price_cents))); list.append(l); lines.push({ x, l, i });
    }
    const pick = (text, id, test) => button(text, 'secondary-btn', id, () => { st.picked = new Set(rows.filter(test).map((x) => x.product_id)); for (const r of lines) r.i.checked = st.picked.has(r.x.product_id); show(); });
    const fresh = rows.filter((x) => x.changed).length;
    const quick = el('div', 'q-actions label-quick'); quick.append(pick(`Uued hinnad (${fresh})`, 'labels-new', (x) => x.changed), pick(`Kõik (${rows.length})`, 'labels-all', () => true), pick('Tühjenda', 'labels-none', () => false));
    const find = el('input'); find.type = 'search'; find.id = 'labels-find'; find.placeholder = 'otsi toodet või rühma'; find.value = st.q; find.setAttribute('aria-label', 'Otsi toodet');
    const none = el('p', 'muted', 'Sellist toodet siin ei müüda.');
    const search = () => {
      st.q = find.value; const q = find.value.trim().toLocaleLowerCase('et'); const seen = new Set();
      for (const r of lines) { r.l.hidden = !`${r.x.name} ${r.x.group} ${r.x.sku}`.toLocaleLowerCase('et').includes(q); if (!r.l.hidden) seen.add(r.x.group); }
      for (const [g, h] of heads) h.hidden = !seen.has(g);
      none.hidden = seen.size > 0;
    };
    find.addEventListener('input', search);

    function label(x) {
      const a = el('section', 'price-label'); a.dataset.product = String(x.product_id);
      a.append(el('strong', 'label-name', x.name));
      if (x.description && st.size !== 'small') a.append(el('p', 'label-about', x.description));
      a.append(el('strong', 'label-price', formatEuro(x.price_cents)));
      if (st.food && (x.contains.length || !x.allergens_known)) {
        a.append(el('p', 'label-food', [x.contains.length ? `Sisaldab: ${x.contains.map(allergen).join(', ')}.` : '', x.allergens_known ? '' : x.contains.length ? 'Muude allergeenide kohta küsi teenindajalt.' : ASK].filter(Boolean).join(' ')));
      }
      return a;
    }
    function show() {
      const chosen = rows.filter((x) => st.picked.has(x.product_id));
      sheet.dataset.size = st.size; sheet.replaceChildren(...chosen.map(label));
      if (!chosen.length) sheet.append(el('p', 'muted', 'Vali tooted, mille silte on vaja.'));
      print.textContent = chosen.length === 1 ? 'Prindi 1 silt' : `Prindi ${chosen.length} silti`; print.disabled = !chosen.length;
      count.textContent = data.day === data.today ? 'Hinnad kehtivad praegu.' : `Hinnad kehtivad alates ${dayOf(data.day)}. Ära pane neid välja varem.`;
      const open = st.food ? chosen.filter((x) => !x.allergens_known) : [];
      warn.replaceChildren();
      if (open.length) {
        const w = stateBox('unconfirmed', `${open.length === 1 ? 'Ühe toote' : `${open.length} toote`} allergeenid ei ole kõik kontrollitud. Sildil on „küsi teenindajalt“.`);
        const names = el('span', 'label-open'); for (const x of open.slice(0, 5)) names.append(button(x.name, 'link-btn row-link', null, () => openProduct(x.product_id)));
        if (open.length > 5) names.append(el('span', 'muted', `ja veel ${open.length - 5}`));
        warn.append(w, names);
      }
    }
    if (!rows.length) { box.append(set, stateBox('empty', 'Selles müügikohas ei ole sel päeval müügil ühtegi hinnaga toodet.')); return box; }
    const left = el('section', 'cat-box label-left'); left.append(quick, find, list, none);
    const acts = el('div', 'label-acts'); acts.append(print, foodL);
    const right = el('section', 'label-right'); right.append(acts, count, warn, sheet);
    const page = el('div', 'label-page'); page.append(left, right);
    box.append(set, page); search(); show();
    return box;
  }
  return { render };
}
