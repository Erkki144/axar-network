// AXAR ONE — office: what others change reaches an open view.
//
// The server tells only THAT something changed (ids, never data). A view that is only read is read again by itself.
// Where a person types, nothing moves under the hands: a button in the top bar offers the new data, and asks once
// more when something typed would be lost. What this person saved here is not news to them.
const TOUCHES = {
  'open-bills': /^(pos|order)\./,
  today: /^(pos|order|drawer|stock|pricing)\.|^catalog\.availability\./,
  sales: /^pos\./,
  invoices: /^(pos|order\.closed)/,
  receivables: /^pos\./,
  shifts: /^(pos|drawer)\./,
  losses: /^(pos|order|stock)\./,
  catalog: /^(catalog|pricing)\./,
  margins: /^(catalog|pricing|stock)\./,
  menu: /^catalog\./,
  labels: /^(catalog|pricing)\.|^stock\.(item|recipe)/,
  combos: /^catalog\.(combo|product)\.|^pricing\./,
  discounts: /^catalog\.(discount|group|product)\./,
  'team-board': /^people\./,
  'people-costs': /^people\./,
};
const EVERY_MS = 5000;                               // a busy till sells every few seconds; the reports are not free

/** ``ui()`` = the office now on screen: ``tab()``, ``reread()`` (true when the view could do it quietly), ``redraw()``. */
import { press } from './once.mjs';
export function createLive({ button, root, ui, onScreen }) {
  let typed = false; let sure = false; let timer = null; let last = 0; let due = false;
  const label = () => { button.textContent = sure ? 'Sisestus kaob. Värskenda ikka' : 'Uued andmed · Värskenda'; };
  const clear = () => { button.hidden = true; typed = false; sure = false; label(); };
  const quiet = () => {
    if (document.hidden) { due = true; return; }
    due = false; clearTimeout(timer);
    timer = setTimeout(async () => {
      last = Date.now();
      if (onScreen()) await ui().reread();
    }, Math.max(200, last + EVERY_MS - Date.now()));
  };
  document.addEventListener('visibilitychange', () => { if (due && !document.hidden) quiet(); });
  root.addEventListener('input', (e) => { if (e.target.type !== 'search') typed = true; });
  press(button, 'click', async () => {
    if (typed && !ui().keeps?.() && !sure) { sure = true; label(); return; }
    const y = window.scrollY; clear();
    await ui().redraw();
    window.scrollTo(0, y);
  });
  return {
    clear,
    saved: () => { typed = false; },
    stop: () => { clearTimeout(timer); due = false; clear(); },
    /** ``mine``: this very session did it. */
    heard(type, mine = false) {
      if (!onScreen()) return;
      const office = ui();
      if (type !== 'hello' && !TOUCHES[office.tab()]?.test(type)) return;
      if (office.reads()) quiet();
      else if (!mine && type !== 'hello') button.hidden = false;
    },
  };
}
