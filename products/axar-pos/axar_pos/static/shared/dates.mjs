// AXAR ONE — one way to write a day and a time, for the till, the office and the page of the employee.
//
// 28.12.2026 · 14:05 · 28.12.2026 14:05. A time is the time of the business (``AXAR_POS_TIMEZONE`` of the server,
// Estonia unless it says otherwise), whatever zone the computer is set to;
// a day of the books ("2026-12-28") is that day and never moves.
const inZone = (timeZone) => new Intl.DateTimeFormat('en-GB', { timeZone, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
let PART = inZone('Europe/Tallinn');
/** The zone the server counts its days in; every app says it before it shows a time. An unknown one is an error, not a guess. */
export function setZone(name) { if (name) PART = inZone(name); }
const parts = (iso) => Object.fromEntries(PART.formatToParts(new Date(iso)).map((p) => [p.type, p.value]));

/** "2026-12-28" (a day) or a moment → "28.12.2026" */
export function day(x) {
  if (!x) return '–';
  const only = /^(\d{4})-(\d{2})-(\d{2})$/.exec(x);
  if (only) return `${only[3]}.${only[2]}.${only[1]}`;
  const p = parts(x); return `${p.day}.${p.month}.${p.year}`;
}
/** A moment → "14:05" */
export function clock(iso) { if (!iso) return '–'; const p = parts(iso); return `${p.hour}:${p.minute}`; }
/** A moment → "28.12.2026 14:05" */
export const when = (iso) => (iso ? `${day(iso)} ${clock(iso)}` : '–');
/** A moment → the hour only when it was today, otherwise the day too. */
export const lately = (iso) => (day(iso) === day(new Date().toISOString()) ? clock(iso) : when(iso));
/** Today's date where the business is, "2026-12-28", as a date box takes it. */
export const today = (at = new Date()) => { const p = parts(at); return `${p.year}-${p.month}-${p.day}`; };
/** A moment → "2026-12-28T14:05" (with ``seconds`` ":30" too), as a date-time box takes it. */
export const inBox = (iso, seconds = false) => { if (!iso) return ''; const at = new Date(iso);
  return `${today(at)}T${clock(at)}${seconds ? `:${String(at.getUTCSeconds()).padStart(2, '0')}` : ''}`; };
/** "2026-12-28" → "esmaspäev, 28. detsember" */
export const longDay = (iso) => new Date(`${iso}T12:00Z`).toLocaleDateString('et-EE', { timeZone: 'UTC', weekday: 'long', day: 'numeric', month: 'long' });
/** "2026-12-28" → "E, 28.12", the head of a column of a week. */
export const shortDay = (iso) => new Date(`${iso}T12:00Z`).toLocaleDateString('et-EE', { weekday: 'short', day: 'numeric', month: 'numeric', timeZone: 'UTC' });
/** A browser in English writes the day of a date box as 12/28/2026, where 05/06 reads as another day. There the day is
 *  written as ours next to the name of the box; where the browser writes the day first, nothing is added. */
export function sayDays(root) {
  const order = new Intl.DateTimeFormat(undefined, { year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date());
  if (order.find((p) => p.type !== 'literal').type === 'day') return;
  const say = (box) => {
    const name = box.labels?.[0]; if (!name) return;
    const typed = box.value; const text = typed ? `${day(typed.slice(0, 10))}${typed.length > 10 ? ` ${typed.slice(11, 16)}` : ''}` : '';
    if ((name.dataset.day || '') !== text) { if (text) name.dataset.day = text; else delete name.dataset.day; }
  };
  const BOX = 'input[type=date], input[type=datetime-local]';
  const all = () => root.querySelectorAll(BOX).forEach(say);
  let due = false;
  new MutationObserver(() => { if (due) return; due = true; requestAnimationFrame(() => { due = false; all(); }); }).observe(root, { childList: true, subtree: true });
  for (const kind of ['input', 'change']) root.addEventListener(kind, (e) => { if (e.target.matches?.(BOX)) say(e.target); });
  all();
}
/** Every moment that a wall time of the business was: one as a rule, none in the hour the clocks skip, two in the hour
 *  they repeat. */
export function momentsOf(typed) {
  const full = typed.length === 16 ? `${typed}:00` : typed; const naive = Date.parse(`${full}Z`); const found = [];
  if (!Number.isFinite(naive)) return found;
  for (let offset = -720; offset <= 840; offset += 15) {          // every zone there is, also the half and quarter hours
    const at = new Date(naive - offset * 60000).toISOString();
    if (inBox(at, true) === full) found.push(at);
  }
  return found;
}
/** "2026-12-28T10:05" typed in a box is that moment where the business is; when it is not one moment, nobody guesses. */
export function typedMoment(typed) {
  const found = momentsOf(typed);
  if (found.length !== 1) throw Error('Sel ööl keerati kella: seda kellaaega ei olnud või oli see kaks korda. Vali aeg enne või pärast seda tundi.');
  return found[0];
}
