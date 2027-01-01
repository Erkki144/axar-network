import { offerPill } from './catering-offer.mjs';
import { officeLabel } from './office-navigation.mjs';
// AXAR ONE — office: the first page. How today goes, what waits for a person, what is sold out.
//
// Read only: every number comes from the server and every row that waits opens the view where it is
// decided. Today is compared with the same weekday a week earlier up to the same time of day.
import { clock, day, longDay, shortDay } from '../one/dates.mjs';
import { formatEuro } from '../one/format.mjs';

const EVENT_DAYS = 7;                              // how far ahead the first page looks for catering
const EVENT_ROWS = 5;

export function createTodayOffice({ call, el, stateBox, button, errText, open, openStock, go, canSeePeople = () => false, session = () => null }) {
  const signed = (cents) => `${cents > 0 ? '+' : ''}${formatEuro(cents)}`;
  const many = (n, one, more) => `${n} ${n === 1 ? one : more}`;
  let asked = 0;                                   // only the answer to the last question is shown
  let near = null;                                 // the events on the page: the same rows stay when it is read again, so a press is not lost

  async function render(body) {
    const mine = ++asked;
    body.replaceChildren(el('div', 'section-label', officeLabel('today')), el('p', 'muted-p', 'Laadin…'));
    try {
      const { data } = await call('/api/v1/admin/today');
      if (mine === asked && body.isConnected) draw(body, data);
    } catch (e) {
      if (mine !== asked) return;
      body.replaceChildren(el('div', 'section-label', officeLabel('today')), stateBox('error', errText(e)),
        button('Proovi uuesti', 'secondary-btn', 'today-refresh', () => render(body)));
    }
  }

  /** Something changed elsewhere: the new numbers take the place of the old, without a blank moment. When the server does
   *  not answer the old ones stay, with the time they are from. */
  async function reread(body) {
    const mine = ++asked;
    try {
      const { data } = await call('/api/v1/admin/today');
      if (mine !== asked || !body.isConnected) return;
      const at = body.contains(document.activeElement) ? document.activeElement : null;
      const same = at && (at.id ? `#${at.id}` : at.dataset.waits ? `[data-waits="${at.dataset.waits}"]` : null);
      body.setAttribute('aria-live', 'off');                    // not read aloud after every sale
      draw(body, data);
      if (same) body.querySelector(same)?.focus({ preventScroll: true });
    } catch { /* the next change or the button asks again */ }
  }

  function draw(body, d) {
    const head = el('div', 'inv-head');
    head.append(el('div', 'section-label', `${officeLabel('today')} · ${longDay(d.business_date)}`),
      button('Värskenda', 'secondary-btn', 'today-refresh', () => render(body)));
    if (canSeePeople()) head.append(button('Päevakasum ja tööjõukulu','secondary-btn','today-people-costs',()=>open('people-costs','result')));
    body.replaceChildren(head, el('p', 'muted', `Seis kell ${clock(d.at)}. Müük koos käibemaksuga, tagastused maha arvatud.`),
      figures(d), el('h2', 'today-title', 'Ootab sind'), waiting(d.waiting));
    if (d.sold_out.length) body.append(el('h2', 'today-title', 'Otsas'), soldOut(d));
    if (d.places.length > 1) body.append(el('h2', 'today-title', 'Kohad'), places(d));
    if (near?.of !== session()) { near = { of: session(), box: el('section'), text: '' }; near.box.id = 'today-events'; }    // the next person at this computer never sees the last one's events
    body.append(near.box);                         // last: when it arrives, nothing above it moves
    loadEvents(near, d);
  }

  function figures(d) {
    const w = d.week_before; const t = d.totals;
    const dl = el('dl', 'shift-figures'); dl.id = 'today-figures';
    const fig = (key, label, text, opens) => { const f = el('div', 'fig'); f.dataset.fig = key; const dd = el('dd', null, opens ? null : text);
      if (opens) { const b = button(text, 'link-btn row-link', `today-fig-${key}`, opens); b.setAttribute('aria-label', `${label}: ${text}`); dd.append(b); }
      f.append(el('dt', null, label), dd); dl.append(f); };
    const sales = (on) => () => go('sales', { sales: { from: on, to: on } });
    fig('net', 'Müük täna', formatEuro(t.net_cents), sales(d.business_date));
    fig('count', 'Müüke', String(t.sale_count), () => go('invoices', { invoices: { from: d.business_date, to: d.business_date } }));
    if (t.refund_count) fig('refunds', 'Tagastusi', `${t.refund_count} (${formatEuro(-t.refunds_cents)})`, () => go('invoices', { invoices: { from: d.business_date, to: d.business_date } }));
    if (d.open_bills.count) fig('open_bills', 'Avatud arveid', `${d.open_bills.count} · ${formatEuro(d.open_bills.remaining_cents)}`, () => open('open-bills'));
    fig('same', `${day(w.business_date)} samaks ajaks`, formatEuro(w.same_time_cents));
    fig('change', 'Vahe', `${signed(w.change_cents)}${w.change_pct == null ? '' : ` (${w.change_pct > 0 ? '+' : w.change_pct < 0 ? '−' : ''}${Math.abs(w.change_pct)} %)`}`);
    fig('whole', `${day(w.business_date)} terve päev`, formatEuro(w.whole_day_cents), sales(w.business_date));
    return dl;
  }

  function waiting(w) {
    const rows = [];
    const row = (key, text, detail, go) => rows.push({ key, text, detail, go });
    const first = (list) => list.slice(0, 3).map((x) => `${day(x.business_date)} ${x.place}${x.register ? `, ${x.register}` : ''}`).join('; ')
      + (list.length > 3 ? ` ja veel ${list.length - 3}` : '');
    if (w.old_bills) row('old_bills', `${many(w.old_bills, 'arve', 'arvet')} on eelmisest päevast maksmata`, 'Külaline on lahkunud või makse jäi tegemata', () => open('open-bills'));
    if (w.old_shifts.length) row('old_shifts', `${many(w.old_shifts.length, 'vahetus', 'vahetust')} on eelmisest päevast sulgemata`, first(w.old_shifts), () => open('shifts', w.old_shifts[0].business_date));
    if (w.unclosed_days.length) row('unclosed_days', `${many(w.unclosed_days.length, 'päev', 'päeva')} on lõpetamata (Z)`, first(w.unclosed_days), () => open('shifts', w.unclosed_days[0].business_date));
    if (w.till_entries) row('till_entries', `${many(w.till_entries, 'kassa kirje', 'kassa kirjet')} vajab ülevaatamist`, 'Võrguühenduseta tehtud kirjed, mida server ei saanud ise vastu võtta', () => open('quarantine'));
    if (w.prices) row('prices', `${many(w.prices, 'hind', 'hinda')} ootab sinu kinnitust`, null, () => open('catalog'));
    if (w.own_prices) row('own_prices', `${many(w.own_prices, 'sinu pandud hind', 'sinu pandud hinda')} ootab teise inimese kinnitust`, null, () => open('catalog'));
    if (w.over_cost?.length) row('over_cost', `${w.over_cost.length} toote tooraine on üle piiri`, w.over_cost.slice(0, 3).join(', ') + (w.over_cost.length > 3 ? ` ja veel ${w.over_cost.length - 3}` : ''), () => open('margins'));
    if (w.to_order && canSeePeople()) row('rebalance', 'Enne ostu vaata sisemist varu', 'Täienda teistest ladudest, jättes nende kaitstud varu alles', () => open('intelligence', 'order_advice'));
    if (w.to_order) row('to_order', `${many(w.to_order, 'kaup', 'kaupa')} on alla miinimumi`, 'Ladu → Laoseis → Tellimine', () => openStock({ order: 'tellimine' }));
    if (!rows.length) { const ok = stateBox('ok', 'Midagi ei oota.'); ok.id = 'today-nothing'; return ok; }
    const list = el('ul', 'cat-list'); list.id = 'today-waiting';
    for (const r of rows) {
      const b = button('', 'cat-open today-open', null, r.go); b.dataset.waits = r.key;
      b.append(el('strong', null, r.text)); if (r.detail) b.append(el('small', null, r.detail));
      const li = el('li'); li.append(b); list.append(li);
    }
    return list;
  }

  /** Catering of the coming days: who has none sees nothing. It is asked apart, so the day's money never waits for it. */
  async function loadEvents(it, d) {
    const box = it.box; const mine = it.turn = (it.turn || 0) + 1;
    try {
      const { data } = await call('/api/v1/inventory/catering/drafts?when=upcoming&limit=50');
      if (mine !== it.turn || it !== near) return;
      const last = new Date(`${d.business_date}T12:00:00Z`); last.setUTCDate(last.getUTCDate() + EVENT_DAYS);
      const rows = data.filter((x) => x.event_date <= last.toISOString().slice(0, 10));
      const text = JSON.stringify([d.business_date, d.places.map((p) => p.name), rows]);
      if (text === it.text) return;
      const at = box.contains(document.activeElement) ? document.activeElement.id : null;
      drawEvents(box, d, rows); it.text = text;
      if (at) document.getElementById(at)?.focus({ preventScroll: true });
    } catch (e) {
      if (mine !== it.turn || it !== near || it.text) return;    // what was read before stays
      box.replaceChildren(el('h2', 'today-title', 'Lähemad sündmused'), stateBox('error', `Sündmusi ei saanud laadida: ${errText(e)}`),
        button('Proovi uuesti', 'secondary-btn', 'today-events-again', () => { box.replaceChildren(); loadEvents(it, d); }));
    }
  }

  function drawEvents(box, d, rows) {
    if (!rows.length) { box.replaceChildren(); return; }
    const list = el('ul', 'cat-list'); list.id = 'today-events-list';
    for (const x of rows.slice(0, EVENT_ROWS)) {
      const b = button('', 'cat-open today-event', `today-event-${x.draft_id}`, () => go('catering', { event: x.draft_id }));
      const place = d.places.length > 1 ? d.places.find((p) => p.location_id === x.location_id)?.name : null;
      const what = el('span'); what.append(el('strong', null, x.title), el('small', null, [`${x.guests} külalist`, x.offer?.client, place].filter(Boolean).join(' · ')));
      b.append(el('span', 'today-event-day', x.event_date === d.business_date ? 'Täna' : shortDay(x.event_date)), what,
        x.offer ? offerPill(el, x.offer) : el('span', 'muted', 'Pakkumist ei ole'));
      const li = el('li'); li.append(b); list.append(li);
    }
    box.replaceChildren(el('h2', 'today-title', 'Lähemad sündmused'), list);
    if (rows.length > EVENT_ROWS) box.append(button(`Kõik sündmused · veel ${rows.length - EVENT_ROWS}`, 'link-btn', 'today-events-all', () => open('catering')));
  }

  function soldOut(d) {
    const list = el('ul', 'today-list'); list.id = 'today-sold-out';
    for (const x of d.sold_out) {
      const at = day(x.since);
      const li = el('li'); li.append(button(x.product, 'link-btn row-link', `today-out-${x.product_id}-${x.location_id}`, () => go('catalog', { product: x.product_id })));
      li.append(`${d.places.length > 1 ? ` · ${x.place}` : ''} · alates ${at === day(d.business_date) ? '' : `${at} `}${clock(x.since)}`); list.append(li);
    }
    return list;
  }

  function places(d) {
    const box = el('div', 'report-scroll'); const tb = el('table', 'report-table'); tb.id = 'today-places';
    const hr = el('tr'); for (const [label, cls] of [['Koht'], ['Täna', 'num'], ['Nädal tagasi', 'num']]) { const th = el('th', cls, label); th.scope = 'col'; hr.append(th); }
    const thead = el('thead'); thead.append(hr); const rows = el('tbody');
    for (const p of d.places) {
      const tr = el('tr'); tr.dataset.place = String(p.location_id);
      const th = el('th'); th.scope = 'row';
      th.append(button(p.name, 'link-btn row-link', `today-place-${p.location_id}`, () => go('sales', { sales: { from: d.business_date, to: d.business_date, place: p.location_id } })));
      const tills = el('small'); tills.append(button(p.open_shifts ? `${many(p.open_shifts, 'kassa', 'kassat')} avatud` : 'kassad suletud', 'link-btn row-link', `today-tills-${p.location_id}`, () => go('shifts', { day: d.business_date })));
      th.append(tills);
      tr.append(th, el('td', 'num', formatEuro(p.net_cents)), el('td', 'num', formatEuro(p.same_time_cents)));
      rows.append(tr);
    }
    tb.append(thead, rows); box.append(tb);
    return box;
  }

  return { render, reread };
}
