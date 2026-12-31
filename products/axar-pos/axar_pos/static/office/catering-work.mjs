// The planned work of an event: which stage, how many people, how long, what an hour costs us. The server counts the cost.
import { centsToInput, formatEuro, parseEuroInput } from '../one/format.mjs';
import { hours, hoursText, partSeconds } from './office-people-kit.mjs';
import { DOING } from './office-people-shares.mjs';

const STAGES = DOING.filter(([key]) => key);
const nameOf = (key) => STAGES.find(([k]) => k === key)?.[1] || key;

/** One saved plan in words: "Köök 3 × 6 h · Teenindus 4 × 5,5 h". */
export const workWords = (work) => work.lines.map((x) => `${nameOf(x.stage)} ${x.people} × ${hours(x.seconds)}`).join(' · ');

export function createWorkPlan({ el, button, field }, { changed }) {
  const rows = [];
  const box = el('div', 'catering-hours'); box.id = 'catering-work';
  const list = el('div'); const total = el('p', 'catering-work-total'); total.hidden = true;
  const add = el('div', 'catering-chips'); add.setAttribute('role', 'group'); add.setAttribute('aria-label', 'Lisa töö etapp');
  for (const [key, label] of STAGES) add.append(button(`+ ${label}`, 'secondary-btn', `catering-work-${key}`, () => { put({ stage: key }, true); changed(); }));
  box.append(el('strong', null, 'Töö etappide kaupa'), el('p', 'muted', 'Vali etapp ja kirjuta tunnid: tööjõukulu arvutatakse ise. Tunni hind on kulu meile koos maksudega.'), list, total, add);

  function put(from, focus = false) {
    if (rows.length >= 20) return;
    const input = (value, mode, hint) => { const i = el('input'); i.type = 'text'; i.inputMode = mode; i.value = value; i.placeholder = hint; i.addEventListener('input', () => { total.hidden = true; sum.textContent = ''; changed(); }); return i; };
    const row = el('div', 'catering-work-row'); row.dataset.stage = from.stage;
    const sum = el('span', 'catering-sum num');
    const last = rows.at(-1)?.price.value || '';                 // the next stage usually costs the same an hour
    const people = input(String(from.people ?? 1), 'numeric', ''); const time = input(from.seconds ? hoursText(from.seconds) : '', 'decimal', 'nt 6');
    const price = input(from.hourly_cents == null ? (focus ? last : '') : centsToInput(from.hourly_cents), 'decimal', 'Teadmata');
    const model = { stage: from.stage, people, time, price, sum };
    const off = button('✕', 'secondary-btn catering-off', null, () => { rows.splice(rows.indexOf(model), 1); row.remove(); total.hidden = true; changed(); });
    off.setAttribute('aria-label', `Eemalda töö: ${nameOf(from.stage)}`);
    row.append(el('strong', 'catering-name', nameOf(from.stage)), sum, off, field('Inimesi', people), field('Tunde igaüks', time), field('Tunni hind €', price));
    rows.push(model); list.append(row); if (focus) time.focus();
  }

  return { box,
    any: () => rows.length > 0,
    /** What is asked from the server; an unfinished row says what it lacks. */
    now() {
      return rows.map((r) => {
        const name = nameOf(r.stage); const n = /^\d{1,3}$/.test(r.people.value.trim()) ? Number(r.people.value) : 0;
        if (n < 1 || n > 500) throw Error(`${name}: kirjuta, mitu inimest.`);
        const seconds = partSeconds(r.time.value); if (!seconds) throw Error(`${name}: kirjuta, mitu tundi igaüks töötab (kuni 24).`);
        const cents = r.price.value.trim() ? parseEuroInput(r.price.value) : null;
        if (r.price.value.trim() && (cents === null || cents > 100000)) throw Error(`${name}: kontrolli tunni hinda.`);
        return { stage: r.stage, people: n, seconds, hourly_cents: cents };
      });
    },
    fill(lines) { for (const x of lines || []) put(x); },
    /** The server's sums, in the order the rows were asked. */
    show(work) {
      if (!work || work.lines.length !== rows.length) return;
      work.lines.forEach((x, i) => { rows[i].sum.textContent = x.cost_cents == null ? hours(x.total_seconds) : formatEuro(x.cost_cents); });
      total.textContent = `Kokku ${hours(work.seconds)}${work.cost_cents == null ? ' · mõne etapi tunni hind puudub' : ` · tööjõukulu ${formatEuro(work.cost_cents)}`}`; total.hidden = false;
    } };
}
