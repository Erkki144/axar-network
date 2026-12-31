// PEOPLE in the office: time, money and words shared by the views (docs/discovery/people-office.md).
import { inBox, momentsOf } from '../one/dates.mjs';
import { formatEuro, parseEuroInput } from '../one/format.mjs';

export const API = '/api/v1/admin/people';
/** Wall time of the business at an instant: 2026-12-27T13:00:00. Empty stays empty. */
export const wall = (iso) => inBox(iso, true);
export const dayOf = (iso) => wall(iso).slice(0, 10);
export const clock = (iso) => wall(iso).slice(11).replace(/:00$/, '');

/** The instant of a wall time of the business. An hour that the clock change skips or repeats is never guessed. */
export function instant(value) {
  if (!value) return null;
  if (!Number.isFinite(Date.parse(`${value}Z`))) throw Error('Vigane kuupäev või kellaaeg.');
  const found = momentsOf(value);
  if (found.length !== 1) throw Error('See kellaaeg on ajamuutuse tõttu ebaselge või puudub. Jaga vahetus üheselt määratud osadeks.');
  return found[0];
}

/** "8", "830", "8.30", "08:30" → "08:30"; anything else → null. Seconds are kept when they are written. */
export function clockText(raw) {
  const text = String(raw).trim().replace(/[.,\s]/g, ':');
  let m = /^(\d{1,2})(?::(\d{2}))?(?::(\d{2}))?$/.exec(text);
  if (!m) { m = /^(\d{1,2})(\d{2})$/.exec(text); }
  if (!m || Number(m[1]) > 23 || Number(m[2] || 0) > 59 || Number(m[3] || 0) > 59) return null;
  return `${m[1].padStart(2, '0')}:${m[2] || '00'}${m[3] && m[3] !== '00' ? `:${m[3]}` : ''}`;
}
/** Two stretches of time share a moment; one that ends when the other starts does not. */
export const meet = (a, b, c, d) => Date.parse(a) < Date.parse(d) && Date.parse(b) > Date.parse(c);
export const plusDays = (day, n) => { const d = new Date(`${day}T00:00:00Z`); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); };
export const mondayOf = (day) => plusDays(day, -((new Date(`${day}T00:00:00Z`).getUTCDay() + 6) % 7));
const DAYS = ['P', 'E', 'T', 'K', 'N', 'R', 'L'];
export const weekday = (day) => DAYS[new Date(`${day}T00:00:00Z`).getUTCDay()];
/** 2026-12-01 → 1.12.2026 */
export const fullDay = (day) => `${Number(day.slice(8, 10))}.${Number(day.slice(5, 7))}.${day.slice(0, 4)}`;
export const shortDay = (day) => `${Number(day.slice(8))}.${Number(day.slice(5, 7))}`;
/** "P 27.12 13:00" */
export const readable = (iso) => (iso ? `${weekday(dayOf(iso))} ${shortDay(dayOf(iso))} ${clock(iso)}` : '');
export const span = (a, b) => `${clock(a)}–${b ? `${clock(b)}${dayOf(b) > dayOf(a) ? ' (+1)' : ''}` : '…'}`;
export function weekNumber(monday) {
  const thursday = new Date(`${plusDays(monday, 3)}T00:00:00Z`);
  return 1 + Math.floor((thursday - Date.UTC(thursday.getUTCFullYear(), 0, 1)) / (7 * 86400000));
}

export function money(value, signed = false) {
  const text = String(value).trim(); const neg = signed && text.startsWith('-');
  const cents = parseEuroInput(neg ? text.slice(1) : text);
  if (cents === null) throw Error('Sisesta summa eurodes, kuni kaks komakohta.');
  return neg ? -cents : cents;
}
export const eur = (n) => (n == null ? 'Puudub' : formatEuro(n));
export const hours = (seconds) => (seconds == null ? 'Puudub' : `${(seconds / 3600).toLocaleString('et-EE', { maximumFractionDigits: 2 })} h`);

/** Hours of a part of a shift: "2", "2,5" or "2:30" → seconds; anything else, nothing and more than a day → null. */
export function partSeconds(raw) {
  const text = String(raw).trim(); const m = /^(\d{1,2}):([0-5]\d)$/.exec(text); const n = /^\d{1,2}(?:[.,]\d{1,4})?$/.test(text) ? Number(text.replace(',', '.')) : null;
  const seconds = m ? Number(m[1]) * 3600 + Number(m[2]) * 60 : n === null ? 0 : Math.round(n * 3600);
  return seconds > 0 && seconds <= 86400 ? seconds : null;
}
/** The same back into the field: whole minutes as they are said, 2,5 or 2:20. */
export function hoursText(seconds) {
  const quarter = seconds / 900; if (Number.isInteger(quarter)) return String(quarter / 4).replace('.', ',');
  const minutes = Math.floor(seconds / 60); return `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, '0')}`;
}

export const STATUS = { draft: 'Mustand', approved: 'Kinnitatud', cancelled: 'Tühistatud', missing: 'Puudub', estimated: 'Hinnang',
  estimate: 'Hinnang', confirmed: 'Kinnitatud sisend', confirmed_input: 'Kinnitatud sisend', observed_working: 'Tööl · kellast',
  observed_break: 'Pausil · kellast', incomplete: 'Puudulik', working: 'Tööl', on_break: 'Pausil',
  working_elsewhere: 'Teises kohas/ametis', not_recorded: 'Tööle tulek registreerimata' };

const REFUSALS = [
  ['one person cannot work overlapping locations/jobs', 'Sellel töötajal on samal ajal juba teine vahetus. Muuda kellaaega või olemasolevat vahetust.'],
  ['split work at the effective pay change', 'Palgatingimus muutub vahetuse sees. Jaga vahetus kaheks.'],
  ['reason required to correct approved work', 'Avaldatud või kinnitatud aja muutmiseks lisa põhjus.'],
  ['shift end must follow start', 'Vahetuse lõpp peab olema algusest hilisem.'],
  ['actual work cannot be in the future', 'Tegelikku tööaega ei saa tulevikku sisestada. Kasuta graafikut.'],
  ['work changed; refresh before saving', 'Vahetust muudeti vahepeal. Vaata uus seis üle ja proovi uuesti.'],
  ['the shares are more than the paid time', 'Osad on kokku pikemad kui vahetus.'],
  ['the same work is written twice', 'Sama töö on kirjas kaks korda. Pane tunnid kokku ühele reale.'],
  ['a shift that still goes on cannot be divided', 'Töö kestab veel. Jaga vahetus siis, kui see on lõppenud.'],
  ['cancelled work is not divided', 'Tööaeg on tühistatud. Vaata uus seis üle.'],
  ['a part of this shift is for another place', 'Osa sellest vahetusest on jagatud mujale. Seda muudab omanik.'],
  ['work series not found', 'Seda vahetust siin enam ei ole. Vaata uus seis üle.'],
  ['PEOPLE action is not permitted', 'Sul ei ole selle koha töötajate vaatamise õigust.'],
  ['event not found', 'Sündmust ei leitud. Vaata uus seis üle.'],
  ['result evidence changed; refresh and review the new amount', 'Päeva andmed muutusid. Värskenda ja kontrolli uus summa enne kinnitamist.'],
  ['finish open attendance before closing the result', 'Lõpeta registreeritud avatud tööaeg enne päeva kinnitamist.'],
  ['actual attendance exists; cannot declare no work', 'Töötunnid on juba registreeritud. Nulltööaega ei saa kinnitada.'],
  ['late work conflicts with no-work declaration', 'Registreeriti hilinenud tööaeg. Võta nulltööaja kinnitus tagasi ja kontrolli tulemust.'],
  ['pay evidence missing or changed', 'Töötajal ei ole selle töö jaoks kehtivat palgatingimust. Lisa see vaates „Palk ja lepingud“.'],
  ['classify every observed break', 'Määra iga pausi kohta, kas see on tasustatud.'],
  ['clock source changed', 'Kella andmed muutusid vahepeal. Vaata uus seis üle.'],
  ['clock source already reviewed', 'See tööaeg on juba üle vaadatud.'],
  ['missing job needs an explicit explanation', 'Kellal ametit ei valitud. Lisa selgitus.'],
  ['active job not found', 'Amet on arhiveeritud. Vali aktiivne amet.'],
  ['job is archived', 'Amet on arhiveeritud. Vali aktiivne amet.'],
  ['staff member not found', 'Töötaja ei ole enam aktiivne.'],
  ['shifts trade places', 'Need tööajad vahetavad omavahel kohad. Tühista üks, salvesta teine ja lisa tühistatud uuesti.'],
  ['date is outside the calendar in use', 'Kuupäev ei ole võimalik. Kontrolli aastat.'],
  ['text holds a sign that cannot be stored', 'Tekstis on märk, mida ei saa salvestada. Kirjuta tekst uuesti.'],
  ['your right to do this ended meanwhile', 'Sinu õigus selleks lõppes vahepeal. Logi uuesti sisse.'],
];
/** What the server refused, in Estonian; null when these views do not know the words. */
export const refusal = (text) => REFUSALS.find(([from]) => text?.includes(from))?.[1] || null;

const key = (name) => name.trim().normalize('NFC').toLocaleLowerCase('et-EE');
export const jobNamed = (positions, name) => positions.find((p) => [p.name, ...(p.aliases || [])].some((n) => key(n) === key(name)));

/** One key per content: a press that lost its answer is the same press, changed content is a new one. */
export function sameKey() {
  let last = ''; let id = null;
  return { of(data) { const text = JSON.stringify(data); if (text !== last) { last = text; id = crypto.randomUUID(); } return id; },
    done() { last = ''; id = null; } };
}

const PART = 100;
/** Many rows, sent in parts: a big week is under way in sight and nobody else waits for it. Every row keeps its own key, so
    pressing again after a lost answer finishes what is left and makes nothing twice. A row that waited for another part
    (the later shift had to move first) is asked again as long as anything goes through.
    Answer: {saved: count, refused: [{index, reason}]}; a cut connection throws an error that knows how many are saved. */
export async function inParts(send, items, progress = () => {}) {
  const saved = new Set(); let left = items.map((_, n) => n); let refused = [];
  try {
    for (;;) {
      const before = left.length; refused = [];
      for (let n = 0; n < left.length; n += PART) {
        if (items.length > PART) progress(`Salvestan… ${saved.size} / ${items.length}`);
        const part = left.slice(n, n + PART); const data = await send(part.map((i) => items[i]));
        for (const r of data.saved) saved.add(part[r.index]);
        refused.push(...data.refused.map((r) => ({ index: part[r.index], reason: r.reason })));
      }
      left = refused.map((r) => r.index);
      if (items.length <= PART || !left.length || left.length === before) break;
    }
  } catch (e) { e.saved = saved.size; throw e; }
  return { saved: saved.size, refused };
}
/** What to say when the connection was cut in the middle. */
export const cutOff = (e, total, words) => (total > PART && e.saved ? `Salvestatud ${e.saved} / ${total}, siis ühendus katkes. Vajuta uuesti: jätkan sealt, midagi ei tehta kaks korda.` : words);

export function tools(el) {
  const input = (id, type = 'text', value = '') => { const x = el('input'); x.id = id; x.type = type; x.value = value; return x; };
  const select = (id, options, value) => {
    const x = el('select'); x.id = id;
    for (const [v, text] of options) { const o = el('option', null, text); o.value = String(v); x.append(o); }
    if (value != null) x.value = String(value);
    return x;
  };
  /** A clock field that takes "8", "830" or "8:30" and shows 08:30 when the person leaves it. */
  const time = (id, value = '') => {
    const x = input(id, 'text', value); x.inputMode = 'numeric'; x.maxLength = 8; x.placeholder = 'nt 8 või 8:30'; x.autocomplete = 'off';
    x.addEventListener('focus', () => x.select());
    x.addEventListener('blur', () => { const ok = clockText(x.value); if (ok) x.value = ok; });
    return x;
  };
  const table = (headers, rows, id) => {
    const box = el('div', 'report-scroll people-report-scroll'); const t = el('table', 'report-table people-table'); t.id = id;
    // A column of amounts stands to the right with its heading, also where an amount is missing.
    const amount = (v) => typeof v === 'number' || (typeof v === 'string' && /^[−-]?\d[\d\s]*(?:[.,]\d+)?\s?(?:€|h$|%)/.test(v));
    const numeric = headers.map((_, i) => rows.some((r) => amount(r[i])));
    const top = el('tr'); for (const [i, v] of headers.entries()) { const th = el('th', numeric[i] ? 'people-number' : null, v); th.scope = 'col'; top.append(th); }
    const head = el('thead'); head.append(top); const body = el('tbody');
    for (const values of rows) {
      const tr = el('tr');
      for (const [i, v] of values.entries()) {
        const td = el('td'); td.dataset.label = headers[i] || '';
        if (v instanceof Node) td.append(v);
        else { td.textContent = String(v ?? ''); if (numeric[i]) td.classList.add('people-number'); }
        tr.append(td);
      }
      body.append(tr);
    }
    t.append(head, body); box.append(t); return box;
  };
  const heading = (text, section) => { const h = el('h2', 'today-title', text); if (section) h.id = `people-section-${section}`; return h; };
  /** A form that is needed now and then stays closed until it is asked for. */
  const more = (id, label, ...inside) => {
    const box = el('details', 'people-more'); const top = el('summary', null, label); top.id = id; box.append(top, ...inside); return box;
  };
  return { input, select, time, table, heading, more };
}
