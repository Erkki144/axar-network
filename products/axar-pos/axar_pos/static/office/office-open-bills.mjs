// AXAR ONE — office: the bills that are open now, in every place, with what each still owes. Read only.
import { clock, day } from '../one/dates.mjs';
import { formatEuro } from '../one/format.mjs';
import { officeLabel } from './office-navigation.mjs';
import { tools } from './office-people-kit.mjs';

const STATE = { ready: 'valmis, viimata', kitchen: 'köögis' };

export function createOpenBillsOffice({ call, el, stateBox, button, field, errText }) {
  const ui = tools(el); let place = ''; let asked = 0; const opened = new Set();
  const ago = (iso) => { const m = Math.max(0, Math.floor((Date.now() - Date.parse(iso)) / 60000)); return m < 60 ? `${m} min` : m < 2880 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${Math.floor(m / 1440)} päeva`; };
  const sum = (n) => (n == null ? 'Hind puudub' : formatEuro(n));

  async function render(body) {
    body.replaceChildren(el('div', 'section-label', officeLabel('open-bills')), el('p', 'muted-p', 'Laadin…'));
    await read(body);
  }
  /** The new list takes the place of the old one, without a blank moment. */
  async function read(body) {
    const mine = ++asked;
    try {
      const { data } = await call('/api/v1/admin/open-bills');
      if (mine === asked && body.isConnected) draw(body, data);
    } catch (e) {
      if (mine !== asked || !body.isConnected) return;
      body.replaceChildren(el('div', 'section-label', officeLabel('open-bills')), stateBox('error', errText(e)), button('Proovi uuesti', 'secondary-btn', 'open-bills-again', () => render(body)));
    }
  }

  function draw(body, data) {
    const at = body.contains(document.activeElement) && document.activeElement.id ? document.activeElement.id : null;
    const places = [...new Map(data.bills.map((b) => [String(b.location_id), b.place])).entries()].sort((a, b) => a[1].localeCompare(b[1], 'et'));
    if (!places.some(([id]) => id === place)) place = '';
    const shown = data.bills.filter((b) => !place || String(b.location_id) === place);
    const head = el('div', 'inv-head'); head.append(el('div', 'section-label', officeLabel('open-bills')), button('Värskenda', 'secondary-btn', 'open-bills-refresh', () => read(body)));
    body.replaceChildren(head);
    if (!data.count) { const ok = stateBox('ok', 'Ühtegi avatud arvet ei ole.'); ok.id = 'open-bills-none'; body.append(ok); return; }
    const owed = shown.reduce((n, b) => n + (b.remaining_cents ?? 0), 0); const unknown = shown.filter((b) => b.remaining_cents == null).length;
    const line = el('p'); line.id = 'open-bills-sum';
    line.append(el('strong', null, `${shown.length} ${shown.length === 1 ? 'arve' : 'arvet'} · maksta ${formatEuro(owed)}`), unknown ? ` · ${unknown} arve summat ei saa arvutada, sest tootel puudub hind` : '', el('span', 'muted', ` · seis kell ${clock(new Date().toISOString())}`));
    body.append(line);
    if (places.length > 1) {
      const pick = ui.select('open-bills-place', [['', 'Kõik müügikohad'], ...places], place); pick.addEventListener('change', () => { place = pick.value; draw(body, data); });
      const bar = el('div', 'people-bar'); bar.append(field('Müügikoht', pick)); body.append(bar);
    }
    const rows = shown.map((b) => {
      const who = el('div', 'people-who');
      who.append(el('strong', null, b.table), el('span', 'muted', [b.guest_bill ? 'külalise oma arve' : '', b.guests ? `${b.guests} külalist` : '', places.length > 1 ? b.place : ''].filter(Boolean).join(' · ')));
      const when = el('div', 'people-who'); when.append(el('span', b.old ? 'open-bill-old' : null, b.old ? `Avatud ${day(b.business_date)}` : ago(b.opened_at)), el('span', 'muted', [b.old ? '' : `kell ${clock(b.opened_at)}`, b.opened_by].filter(Boolean).join(' · ')));
      const goods = el('details', 'open-bill-goods'); const top = el('summary', null, `${b.item_count} tk${STATE[b.state] ? ` · ${STATE[b.state]}` : ''}`); goods.open = opened.has(b.order_id);
      goods.addEventListener('toggle', () => { if (goods.open) opened.add(b.order_id); else opened.delete(b.order_id); });
      const list = el('ul'); for (const x of b.lines) list.append(el('li', null, `${x.quantity} × ${x.name || 'toode'}`)); goods.append(top, list);
      const paid = el('div', 'people-who'); paid.append(el('span', null, b.paid_cents ? sum(b.paid_cents) : '—')); if (b.waiting_cents) paid.append(el('span', 'muted', `ootel ${sum(b.waiting_cents)}`));
      return [who, when, goods, sum(b.total_cents), paid, el('strong', null, sum(b.remaining_cents))];
    });
    const table = ui.table(['Laud', 'Avatud', 'Tellimus', 'Kokku', 'Tasutud', 'Maksta'], rows, 'open-bills-list'); table.classList.add('open-bills');
    for (const i of [3, 4, 5]) for (const tr of table.querySelectorAll('tr')) tr.cells[i].classList.add('people-number');
    body.append(table, el('p', 'muted', `Arve makstakse, tõstetakse või tühistatakse kassas.${data.old ? ' Eelmisest päevast jäänud arve näitab enamasti, et külaline on lahkunud või makse jäi tegemata.' : ''}`));
    if (at) body.querySelector(`#${CSS.escape(at)}`)?.focus({ preventScroll: true });
  }
  return { render, reread: read };
}
