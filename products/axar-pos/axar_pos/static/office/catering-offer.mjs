// The client's page of one exact saved version. The server leaves out costs, margin, stock and staff.
import { formatEuro } from '../one/format.mjs';
import { day, longDay } from '../one/dates.mjs';
import { SECTIONS } from './catering-result.mjs';

export async function renderOffer({ call, el, stateBox, button, errText }, body, draftId, back) {
  const box = el('div', 'catering-workspace'); box.id = 'catering-offer';
  const head = el('div', 'catering-bar print-hide');
  head.append(button('← Tagasi sündmusesse', 'secondary-btn', 'catering-offer-back', back));
  box.append(head); body.replaceChildren(box);
  let d;
  try { d = (await call(`/api/v1/inventory/catering/drafts/${encodeURIComponent(draftId)}/offer`)).data; }
  catch (e) { if (box.isConnected) box.append(stateBox('error', errText(e))); return; }
  if (!box.isConnected) return;
  const sheet = el('article', 'offer-sheet'); sheet.id = 'offer-sheet';
  sheet.append(el('p', 'offer-company', `${d.company} · ${d.place}`), el('h2', null, d.title),
    el('p', null, `${longDay(d.event_date)} ${d.event_date.slice(0, 4)} · ${d.guests} külalist`),
    el('p', 'muted', `Pakkumise kavand v${d.revision} · koostatud ${day(d.saved_at)}`));
  const menu = el('table', 'offer-menu'); menu.append(el('caption', 'sr-only', 'Menüü'));
  const names = Object.fromEntries(SECTIONS);
  const cell = (tag, cls, text) => el(tag, cls, text);
  const headRow = el('tr'); for (const [t, c] of [['Roog'], ['Kogus', 'num'], ['Hind', 'num line-price'], ['Summa', 'num line-price']]) { const th = cell('th', c, t); th.scope = 'col'; headRow.append(th); }
  const thead = el('thead'); thead.append(headRow); menu.append(thead);
  for (const s of d.sections) {
    const part = el('tbody'); const tr = el('tr', 'offer-section'); const th = cell('th', null, names[s.section]); th.colSpan = 4; th.scope = 'rowgroup'; tr.append(th); part.append(tr);
    for (const l of s.lines) {
      const row = el('tr');
      row.append(cell('td', null, l.name), cell('td', 'num', l.basis === 'per_guest' ? `${l.count} inimese kohta` : `${l.quantity} kokku`),
        cell('td', 'num line-price', formatEuro(l.unit_gross_cents)), cell('td', 'num line-price', formatEuro(l.gross_cents)));
      part.append(row);
    }
    menu.append(part);
  }
  const sums = el('dl', 'catering-figures offer-sums');
  for (const [label, value, cls] of [['Hind inimese kohta (KM-ga)', d.gross_per_guest_cents], ['Kokku KM-ta', d.net_cents],
    ...d.vat.map((v) => [`Käibemaks ${v.vat_rate_bp / 100} %`.replace('.', ','), v.vat_cents]), ['Kokku KM-ga', d.gross_cents, 'offer-total']]) {
    const row = el('div', cls); row.append(el('dt', null, label), el('dd', null, formatEuro(value))); sums.append(row);
  }
  sheet.append(menu, sums, el('p', 'muted', 'Allergeenide ja erimenüü info annab köök eraldi. See on kavand: broneering tekib alles kirjalikust kinnitusest.'));
  const prices = el('input'); prices.type = 'checkbox'; prices.id = 'offer-line-prices'; prices.checked = true;
  prices.addEventListener('change', () => sheet.classList.toggle('no-line-prices', !prices.checked));
  const tick = el('label', 'check-row'); tick.append(prices, el('span', null, 'Näita iga roa hinda'));
  head.append(tick, button('Prindi või salvesta PDF', 'primary-btn', 'catering-offer-print', () => window.print()));
  box.append(sheet);
}
