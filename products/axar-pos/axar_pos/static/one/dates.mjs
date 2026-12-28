// AXAR ONE — one way to write a day and a time, for the till and the office.
//
// 28.12.2026 · 14:05 · 28.12.2026 14:05. A time is always the time in Estonia, whatever zone the computer is set to;
// a day of the books ("2026-12-28") is that day and never moves.
const TZ = 'Europe/Tallinn';
const PART = new Intl.DateTimeFormat('en-GB', { timeZone: TZ, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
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
/** Today's date in Estonia, "2026-12-28", as a date box takes it. */
export const today = (at = new Date()) => { const p = parts(at); return `${p.year}-${p.month}-${p.day}`; };
/** "2026-12-28T10:05" typed in a box is that moment in Estonia. */
export function typedMoment(typed) {
  const asUtc = Date.parse(`${typed}Z`);
  const shown = (ms) => { const p = parts(ms); return Date.parse(`${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}Z`); };
  let at = asUtc - (shown(asUtc) - asUtc); at = asUtc - (shown(at) - at);          // twice: the clocks change between
  return new Date(at).toISOString();
}
