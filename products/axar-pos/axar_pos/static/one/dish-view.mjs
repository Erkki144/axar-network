// The cook's view: what the dish looks like, what goes into this many portions and how it is made. Also the cook's book
// of all dishes and the confirmed catering events. The server counts the quantities; no price and no cost comes here.
import { ALLERGENS } from '../ui-shared/allergen-words.mjs';
import { shortDay, today } from './dates.mjs';
import { pictureBox, pictureStore } from '../ui-shared/pictures.mjs';

const UNIT = { kg: ['kg', 'g'], l: ['l', 'ml'], pcs: ['tk', 'tk'] };
/** A weight as a cook says it: under a kilogram in grams. */
export function kitchenQty(micro, uom) {
  const [big, small] = UNIT[uom] || [uom, uom];
  if (small !== big && micro < 1_000_000) return `${(micro / 1000).toLocaleString('et-EE', { maximumFractionDigits: micro < 10_000 ? 1 : 0 })} ${small}`;
  return `${(micro / 1_000_000).toLocaleString('et-EE', { maximumFractionDigits: 3 })} ${big}`;
}
export const allergenLine = (a) => {
  const words = a.contains.map((c) => (ALLERGENS.find(([x]) => x === c) || [c, c])[1]).join(', ');
  return a.known ? (words ? `Sisaldab: ${words}` : 'Kontrollitud: allergeene pole märgitud') : `Allergeenid KONTROLLIMATA${words ? `, vähemalt: ${words}` : ''}`;
};

export function createDishView({ api, el, openModal, stateBox }) {
  const K = '/api/v1/kitchen';
  const store = pictureStore(async (id, small) => (await api(`${K}/pictures/${id}?small=${small}`, { binary: true })).data);
  let book = null, turn = 0;

  async function load() { const { data } = await api(`${K}/dishes`); book = data; return data; }
  const has = (productId) => Boolean(book?.some((x) => x.product_id === productId));
  const btn = (cls, text, go, id) => { const b = el('button', cls, text); b.type = 'button'; if (id) b.id = id; b.addEventListener('click', go); return b; };

  /** ``back``: draws where the person came from. ``note``: what this order says about the dish. */
  function open(what, times = 1, { back = null, note = '' } = {}) {
    const mine = ++turn; const asked = Object.entries(what).map(([k, v]) => `${k}=${v}`).join('&');
    openModal((modal) => {
      const c = el('div', 'dish-view'); modal.append(c); const title = el('h2', null, 'Roog'); title.id = 'dialog-title';
      const body = el('div'); body.id = 'dish-body'; c.append(...(back ? [btn('secondary-btn dish-back', '← Tagasi', back, 'dish-back')] : []), title, body);
      let count = times, seen = null, asking = 0;
      const goods = el('ul', 'dish-goods'); goods.id = 'dish-goods'; const steps = el('ol', 'dish-steps'); steps.id = 'dish-steps';
      const many = el('output', 'dish-times'); many.id = 'dish-times'; const makes = el('p', 'muted-p');
      const word = () => (what.product_id ? (count === 1 ? 'portsjon' : 'portsjonit') : count === 1 ? 'partii' : 'partiid');

      function drawGoods() {
        many.textContent = `${count} ${word()}`;
        makes.textContent = seen.makes_micro ? `Valmib ${kitchenQty(seen.makes_micro, seen.makes_uom)}` : ''; makes.hidden = !seen.makes_micro;
        goods.replaceChildren(...seen.goods.map((g) => {
          const li = el('li'); li.dataset.good = g.name;
          li.append(g.made ? btn('dish-part', g.name, () => open({ output_item_id: g.item_id }, 1, { back: () => open(what, count, { back, note }) })) : el('span', null, g.name),
            el('strong', null, kitchenQty(g.qty_micro, g.uom)));
          if (g.take_micro) li.append(el('small', null, `puhastamata ${kitchenQty(g.take_micro, g.uom)}`));
          return li;
        }));
        if (!seen.goods.length) goods.append(el('li', 'muted', 'Koostist ei ole kirjas.'));
      }
      async function ask(n) {
        const my = ++asking; const old = count; count = n;
        if (seen) many.textContent = `${count} ${word()}`;
        try {
          const { data } = await api(`${K}/dish?${asked}&times=${n}`);
          if (my !== asking || mine !== turn) return false;
          seen = data; return true;
        } catch (e) {
          if (my !== asking || mine !== turn) return false;
          count = old; throw e;
        }
      }
      const step = (d) => async () => {
        const n = Math.min(10_000, Math.max(1, count + d)); if (n === count) return;
        try { if (await ask(n)) { drawGoods(); bad.replaceChildren(); } } catch (e) { drawGoods(); bad.replaceChildren(stateBox('error', e.message)); }
      };
      const bad = el('div'); bad.setAttribute('role', 'alert');
      async function first() {
        body.replaceChildren(stateBox('busy', 'Laadin…'));
        try { if (!await ask(count)) return; }
        catch (e) { if (mine === turn) body.replaceChildren(stateBox('error', e.message), btn('secondary-btn', 'Proovi uuesti', first, 'dish-retry')); return; }
        title.textContent = seen.name;
        const show = el('div', 'dish-show'); show.id = 'dish-show'; const strip = el('div', 'dish-strip');
        const pick = (p, i) => { show.replaceChildren(pictureBox(() => store(p), `${seen.name}, pilt ${i + 1}`, 'large'));
          for (const b of strip.children) b.setAttribute('aria-pressed', String(b.dataset.picture === p)); };
        if (seen.pictures.length > 1) strip.append(...seen.pictures.map((p, i) => { const b = btn('dish-thumb', null, () => pick(p, i)); b.dataset.picture = p; b.setAttribute('aria-label', `Pilt ${i + 1}`);
          b.append(pictureBox(() => store(p, true), '')); return b; }));
        if (seen.pictures.length) pick(seen.pictures[0], 0);
        const less = btn('people-step', '−', step(-1), 'dish-less'); less.setAttribute('aria-label', 'Vähem'); const more = btn('people-step', '+', step(1), 'dish-more'); more.setAttribute('aria-label', 'Rohkem');
        const bar = el('div', 'dish-count'); bar.append(less, many, more);
        const al = el('p', `dish-allergens${seen.allergens.known ? '' : ' unknown'}`, allergenLine(seen.allergens)); al.id = 'dish-allergens';
        steps.replaceChildren(...seen.steps.map((x) => { const li = el('li'); const b = btn('dish-step', x, () => b.setAttribute('aria-pressed', String(b.getAttribute('aria-pressed') !== 'true')));
          b.setAttribute('aria-pressed', 'false'); li.append(b); return li; }));
        const left = el('div', 'dish-left'), right = el('div', 'dish-right');
        if (seen.pictures.length) left.append(show); if (strip.children.length) left.append(strip);
        left.append(al);
        if (note) right.append(el('p', 'dish-note', note));
        right.append(bar, bad, makes, goods);
        if (seen.steps.length) right.append(el('h3', null, `Valmistamine${seen.minutes ? ` · ${seen.minutes} min` : ''}`), steps);
        else right.append(el('p', 'muted-p', `Valmistamise juhist ei ole.${seen.minutes ? ` Aeg ${seen.minutes} min.` : ''}`));
        body.replaceChildren(left, right); drawGoods();
      }
      first();
    });
  }

  /** All dishes, and the confirmed events with their dishes. */
  function showBook(asked = '', opened = null) {
    const mine = ++turn;
    openModal((modal) => {
      const c = el('div', 'dish-view dish-book'); modal.append(c); const title = el('h2', null, 'Retseptid'); title.id = 'dialog-title';
      const find = el('input'); find.type = 'search'; find.id = 'dish-find'; find.placeholder = 'Otsi rooga'; find.setAttribute('aria-label', 'Otsi rooga'); find.value = asked;
      const list = el('div', 'dish-list'); list.id = 'dish-list'; const events = el('div', 'dish-events'); events.id = 'dish-events'; c.append(title, find, events, list);
      const again = () => showBook(find.value);
      function draw() {
        const q = find.value.trim().toLocaleLowerCase('et'); const hits = book.filter((x) => `${x.name} ${x.group || ''}`.toLocaleLowerCase('et').includes(q));
        list.replaceChildren(...hits.map((x) => {
          const b = btn('dish-tile', null, () => open(x.product_id ? { product_id: x.product_id } : { output_item_id: x.output_item_id }, 1, { back: again })); b.dataset.dish = x.name;
          b.append(x.picture ? pictureBox(() => store(x.picture, true), '') : el('div', 'dish-picture none'), el('strong', null, x.name),
            el('small', null, [x.group || (x.product_id ? '' : 'pooltoode'), x.minutes ? `${x.minutes} min` : ''].filter(Boolean).join(' · ')));
          return b;
        }));
        if (!hits.length) list.append(el('p', 'muted-p', book.length ? 'Sellist rooga ei leitud.' : 'Retsepte veel ei ole. Need lisab juhataja kontoris: Ladu → Retseptid.'));
      }
      find.addEventListener('input', () => { if (book) draw(); });
      const drawEvents = (rows) => { events.replaceChildren(...rows.map((e) => {
        const d = el('details', 'dish-event'); d.dataset.event = e.title; d.open = e.number === opened;
        d.append(el('summary', null, `${shortDay(e.event_date)}${e.starts ? ` kell ${e.starts}` : ''} · ${e.title} · ${e.guests} külalist`));
        if (e.changing) d.append(el('p', 'dish-note', 'Kontor muudab seda üritust. Küsi enne ettevalmistust üle.'));
        if (e.venue) d.append(el('p', 'muted-p', e.venue));
        for (const s of e.sections) for (const l of s.lines) {
          const b = btn('dish-order', null, () => open({ product_id: l.product_id }, l.quantity, { back: () => showBook(find.value, e.number) })); b.append(el('strong', null, `${l.quantity} × ${l.name}`),
            el('small', l.allergens.known ? null : 'unknown', allergenLine(l.allergens))); d.append(b);
        }
        return d;
      })); events.querySelector('details[open]')?.scrollIntoView({ block: 'nearest' }); };
      list.append(stateBox('busy', 'Laadin…'));
      load().then(() => { if (mine === turn) draw(); }).catch((e) => { if (mine === turn) list.replaceChildren(stateBox('error', e.message), btn('secondary-btn', 'Proovi uuesti', again)); });
      api(`${K}/events`).then(({ data }) => { if (mine === turn) drawEvents(data); }).catch((e) => { if (mine === turn) events.replaceChildren(stateBox('error', `Üritusi ei saanud laadida: ${e.message}`)); });
    });
  }

  /** On the kitchen screen itself: the confirmed events of today and tomorrow, so nobody has to go and look for them. */
  const strip = { read: null, at: 0, turn: 0 };
  async function showNear(box) {
    const mine = ++strip.turn; strip.at = Date.now();
    drawNear(box);
    try { const { data } = await api(`${K}/events`); if (mine !== strip.turn) return; strip.read = data; } catch { if (mine !== strip.turn) return; if (!strip.read) { box.replaceChildren(el('p', 'muted-p', 'Üritusi ei saanud laadida.')); return; } }
    drawNear(box);
  }
  function drawNear(box) {
    const now = today(), next = today(new Date(Date.parse(`${now}T12:00Z`) + 86_400_000));
    const rows = (strip.read || []).filter((e) => e.event_date === now || e.event_date === next);
    const text = JSON.stringify([now, rows]); if (box.dataset.shown === text) return;     // what did not change stays under the finger
    box.dataset.shown = text;
    box.replaceChildren(...rows.map((e) => {
      const b = btn(`kds-event${e.event_date === now ? ' now' : ''}`, null, () => showBook('', e.number)); b.dataset.near = e.title;
      b.append(el('strong', null, `${e.event_date === now ? 'Täna' : 'Homme'}${e.starts ? ` kell ${e.starts}` : ''}`), el('span', null, `${e.title} · ${e.guests} külalist`));
      if (e.changing) b.append(el('small', null, 'Kontor muudab, küsi üle'));
      return b;
    }));
  }
  /** While the kitchen screen stays on: asked again now and then, and after midnight tomorrow becomes today. */
  const nearAgain = (box) => { if (box && Date.now() - strip.at > 300_000) showNear(box); };
  const forget = () => { strip.read = null; strip.turn += 1; book = null; };
  return { open, showBook, load, has, showNear, nearAgain, forget };
}
