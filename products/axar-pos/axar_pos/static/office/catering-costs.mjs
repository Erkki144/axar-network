// What an event really cost beside work and goods: one bill at a time, with its source (#415 W2). The server keeps and counts.
import { formatEuro, parseEuroInput } from '../one/format.mjs';
import { COSTS } from './catering-result.mjs';
import { enterSteps, wrong, wrongField } from './fill.mjs';
import { shortDay } from './office-people-kit.mjs';

const P = '/api/v1/admin/catering';
const KINDS = COSTS.filter(([key]) => key !== 'labour');
export const costName = (kind) => KINDS.find(([k]) => k === kind)?.[1] || kind;

/** ``saved(result)``: the server's whole result after a cost was written or taken back. */
export function createCosts({ call, el, stateBox, button, field, errText }, { today, saved }) {
  const box = el('div', 'event-costs'); let event = null; let open = null; let asked = null;

  /** The same words under the same key: a press after a lost answer writes nothing twice. */
  const once = (path, body) => {
    const words = JSON.stringify([path, body]);
    if (asked?.words !== words) asked = { words, key: crypto.randomUUID() };
    return call(path, { method: 'POST', body: { ...body, request_key: asked.key } });
  };
  const close = () => { open?.remove(); open = null; asked = null; };

  /** One small form at a time, under what it is about; it stays through a redraw and a failed save. */
  function form(place, fields, label, send, more = () => null) {
    close();
    const f = el('div', 'event-cost-form'); const msg = el('div'); msg.setAttribute('role', 'alert'); let busy = false;
    const go = async (twice) => {
      if (busy) return;
      msg.replaceChildren(); let work;
      try { work = send(twice === true); } catch (e) { msg.append(stateBox('error', e.message)); if (e.input) wrongField(e.input); return; }
      busy = true; f.inert = true;
      try { const { data } = await work; if (open === f) close(); saved(data); } catch (e) {
        const lost = !e.status || e.status >= 500;
        msg.append(stateBox('error', lost ? 'Vastus jäi saamata. Vajuta uuesti: topelt seda ei kirjutata.' : errText(e)), ...[more(e, () => go(true))].filter(Boolean));
      } finally { busy = false; f.inert = false; }
    };
    const ok = button(label, 'primary-btn', 'event-cost-save', () => go(false)); const row = el('div', 'event-cost-do');
    row.append(ok, button('Loobu', 'secondary-btn', 'event-cost-cancel', close)); enterSteps(fields.map(([, i]) => i), ok);
    f.addEventListener('input', () => msg.replaceChildren());                  // said of what stood there before
    f.append(...fields.map(([text, i]) => field(text, i)), msg, row); place.append(f); open = f;
    fields.find(([, i]) => !i.value)?.[1].focus(); f.scrollIntoView({ block: 'nearest' });
  }
  const input = (id, hint = '') => { const i = el('input'); i.type = 'text'; i.id = id; i.placeholder = hint; i.maxLength = 200; i.autocomplete = 'off'; return i; };

  function write(kind, place) {
    const sum = input('event-cost-sum', '0, kui kulu ei olnud'); sum.inputMode = 'decimal';
    const source = input('event-cost-source', 'nt Kiirvedu, arve 17'); const day = el('input'); day.type = 'date'; day.id = 'event-cost-day'; day.min = '2000-01-01'; day.max = today;
    day.value = event.event_date < today ? event.event_date : today;
    form(place, [[`${costName(kind)}: summa ilma käibemaksuta €`, sum], ['Kellelt, mis arve', source], ['Arve päev', day]], 'Kirjuta kulu', (twice) => {
      const cents = parseEuroInput(sum.value); const from = source.value.trim();
      if (cents === null || cents > 100_000_000) throw wrong('Kirjuta summa eurodes, näiteks 180 või 180,50.', sum);
      if (!from) throw wrong(cents ? 'Kirjuta, kellelt või mis arve järgi.' : 'Kirjuta, miks kulu ei olnud.', source);
      if (!day.value || day.value > today || day.value < day.min) throw wrong('Vali arve päev, mitte hilisem kui täna.', day);
      return once(`${P}/drafts/${encodeURIComponent(event.draft_id)}/costs`, { kind, amount_cents: cents, cost_date: day.value, source: from, twice });
    }, (e, again) => (/same event cost is already written/.test(e.message || '') ? button('See on teine samasugune kulu', 'secondary-btn', 'event-cost-twice', again) : null));
  }

  function takeBack(r, place) {
    const why = input('event-cost-why', 'nt vale sündmus');
    form(place, [['Miks see kulu tagasi võetakse', why]], 'Võta tagasi', () => {
      if (!why.value.trim()) throw wrong('Kirjuta põhjus.', why);
      return once(`${P}/costs/${encodeURIComponent(r.entry_id)}/void`, { reason: why.value.trim() });
    });
  }

  /** Half-written words of the form stay where they were while the figures around them are drawn anew. */
  function draw(r) {
    const kept = event?.draft_id === r.draft_id && open?.dataset.under; if (event?.draft_id !== r.draft_id) close();
    event = r; const list = el('ul', 'event-cost-list'); const places = {};
    for (const c of r.cost_rows) {
      const li = el('li'); const back = c.taken_back; li.className = back ? 'gone' : '';
      const say = el('span'); say.append(el('strong', null, costName(c.kind)), el('small', 'muted', `${c.source} · ${shortDay(c.cost_date)}`)); if (back) say.append(el('small', 'muted', `Tagasi võetud: ${back.reason}`));
      li.append(say, el('span', 'num', formatEuro(c.amount_cents)));
      if (!back) { const b = button('Võta tagasi', 'secondary-btn', null, () => { takeBack(c, li); open.dataset.under = c.entry_id; }); b.setAttribute('aria-label', `Võta tagasi: ${costName(c.kind)}, ${c.source}`); li.append(b); }
      places[c.entry_id] = li; list.append(li);
    }
    const add = el('div', 'catering-chips'); add.setAttribute('role', 'group'); add.setAttribute('aria-label', 'Lisa tegelik kulu'); const under = el('div');
    for (const [kind, label] of KINDS) add.append(button(`+ ${label}`, 'secondary-btn', `event-cost-${kind}`, () => { write(kind, under); open.dataset.under = 'add'; }));
    box.replaceChildren(el('strong', null, 'Arved ja muud kulud'), list, add, under);
    if (kept) (kept === 'add' ? under : places[kept] || under).append(open);
  }
  const words = () => [...(open?.querySelectorAll('input[type="text"]') || [])].some((i) => i.value.trim());
  return { box, draw, clear() { close(); event = null; box.replaceChildren(); }, unsaved: () => words() };
}
