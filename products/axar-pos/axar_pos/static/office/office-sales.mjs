import { officeLabel } from './office-navigation.mjs';
// AXAR ONE — office: sales of a period by product, hour, person and place.
//
// Read only. Every amount comes from the server and matches the day closing (Z)
// and the invoice log; this screen adds nothing up. The comparison is the same
// weekdays earlier (a Monday against a Monday).
import { clock, day, today as localDay, when } from '../one/dates.mjs';
import { formatEuro } from '../one/format.mjs';
import { saveCsv } from './csv-file.mjs';
import { silentNote } from './silent-tills.mjs';

const SPLITS = [['product', 'Toode'], ['group', 'Müügirühm'], ['hour', 'Tund'], ['person', 'Inimene'], ['place', 'Müügikoht'], ['dining', 'Kohapeal või kaasa'], ['discount', 'Soodustused'], ['vat', 'Käibemaks'], ['payment', 'Makseviis']];

export function createSalesOffice({ call, el, stateBox, announce, button, field, errText, openProduct, openPerson, canOpenPerson = () => false }) {
  const shift = (iso, days) => { const d = new Date(`${iso}T12:00:00Z`); d.setUTCDate(d.getUTCDate() + days); return d.toISOString().slice(0, 10); };
  const span = (r) => (r.from === r.to ? day(r.from) : `${day(r.from)}–${day(r.to)}`);
  const st = { from: null, to: null, place: '', split: 'product', places: null, buildings: [] };
  let again = () => {};                            // draws this view anew with the present choices
  let asked = 0;                                   // only the answer to the last question is shown
  let drawing = false, missed = false;             // news during a load waits for its answer: it must not leave „Laadin…“ on the screen

  const query = (extra = {}) => new URLSearchParams({ date_from: st.from, date_to: st.to,
    ...(st.place.startsWith('b') ? { building_id: st.place.slice(1) } : st.place ? { location_id: st.place } : {}), ...extra });

  async function render(body) {
    again = () => render(body);
    const mine = ++asked; drawing = true; missed = false;
    st.to = st.to || localDay(); st.from = st.from || st.to;
    const today = localDay();
    const set = (f, t) => { st.from = f; st.to = t; render(body); };
    const from = el('input'); from.type = 'date'; from.id = 'sales-from'; from.value = st.from;
    const to = el('input'); to.type = 'date'; to.id = 'sales-to'; to.value = st.to;
    from.addEventListener('change', () => { if (from.value) set(from.value, to.value < from.value ? from.value : to.value); });
    to.addEventListener('change', () => { if (to.value) set(from.value > to.value ? to.value : from.value, to.value); });
    const nav = el('div', 'day-nav');
    nav.append(field('Alates', from), field('Kuni', to),
      button('Täna', 'secondary-btn', 'sales-today', () => set(today, today)),
      button('Eile', 'secondary-btn', 'sales-yesterday', () => set(shift(today, -1), shift(today, -1))),
      button('7 päeva', 'secondary-btn', 'sales-week', () => set(shift(today, -6), today)),
      button('See kuu', 'secondary-btn', 'sales-month', () => set(`${today.slice(0, 8)}01`, today)),
      button('Eelmine kuu', 'secondary-btn', 'sales-last-month', () => { const end = shift(`${today.slice(0, 8)}01`, -1); set(`${end.slice(0, 8)}01`, end); }));
    const out = el('div'); out.id = 'sales-out'; out.append(el('p', 'muted-p', 'Laadin…'));
    body.replaceChildren(el('div', 'section-label', officeLabel('sales')),
      el('p', 'muted', 'Müük koos käibemaksuga, tagastused maha arvatud. Tagastus kuulub päeva, mil raha tagasi anti.'), nav, out);
    try {
      const known = (await call('/api/v1/admin/locations')).data;           // asked each time: a place may have got a building meanwhile
      if (mine !== asked) return;
      st.places = known.locations; st.buildings = known.buildings;
      if (st.place.startsWith('b') && !st.buildings.some((b) => `b${b.id}` === st.place)) st.place = '';
      const { data } = await call(`/api/v1/admin/sales-report?${query()}`);
      if (mine === asked) draw(body, nav, out, data);
    } catch (e) { if (mine === asked) out.replaceChildren(stateBox('error', errText(e))); }
    if (mine === asked) { drawing = false; if (missed) { missed = false; await reread(body); } }
  }

  /** Something was sold meanwhile: the same period again, the chosen dates, place and split stay as they are. */
  async function reread(body) {
    const nav = body.querySelector('.day-nav'); const out = body.querySelector('#sales-out');
    if (!nav || !out) return;
    if (drawing) { missed = true; return; }
    if (!st.places) return;
    const mine = ++asked;
    try {
      const { data } = await call(`/api/v1/admin/sales-report?${query()}`);
      if (mine !== asked || !out.isConnected) return;
      const at = out.contains(document.activeElement) ? document.activeElement.id : null;
      body.setAttribute('aria-live', 'off');                    // not read aloud after every sale
      draw(body, nav, out, data);
      if (at) document.getElementById(at)?.focus({ preventScroll: true });
    } catch { /* the old numbers stay, with the time they are from */ }
  }

  function draw(body, nav, out, rep) {
    if (st.places.length > 1 && !nav.querySelector('#sales-place')) {
      const place = el('select'); place.id = 'sales-place';
      const places = st.places.map((p) => new Option(p.name, String(p.id)));
      const set = (label, options) => { const g = el('optgroup'); g.label = label; g.append(...options); return g; };
      place.append(new Option('Kõik kohad', ''), ...(st.buildings.length
        ? [set('Hoone kõik kohad koos', st.buildings.map((b) => new Option(b.name, `b${b.id}`))), set('Müügikohad', places)] : places));
      place.value = st.place;
      place.addEventListener('change', () => { st.place = place.value; render(body); });
      nav.append(field(st.buildings.length ? 'Hoone või müügikoht' : 'Müügikoht', place));
    }
    const t = rep.totals;
    const quiet = silentNote(stateBox, rep.silent_tills, 'sales-silent');
    if (!t.sale_count && !t.refund_count) { out.replaceChildren(...quiet, stateBox('none', `${span(rep)}: müüki pole.`), compared(rep)); return; }
    const dl = el('dl', 'shift-figures'); dl.id = 'sales-totals';
    const fig = (key, label, text) => { const w = el('div', 'fig'); w.dataset.fig = key; w.append(el('dt', null, label), el('dd', null, text)); dl.append(w); };
    fig('net', 'Müük kokku', formatEuro(t.net_cents));
    fig('vat', 'sh käibemaks', formatEuro(t.net_vat_cents));
    fig('count', 'Müüke', String(t.sale_count));
    if (t.average_sale_cents != null) fig('average', 'Keskmine müük', formatEuro(t.average_sale_cents));
    const g = rep.guests;
    if (g.counted_tables) { fig('guests', 'Külalisi laudades', String(g.guests)); fig('per-guest', 'Müük külalise kohta', formatEuro(g.per_guest_cents)); }
    if (t.refund_count) fig('refunds', 'Tagastusi', `${t.refund_count} (${formatEuro(-t.refunds_cents)})`);
    if (rep.discounts.totals.net_cents) fig('discounts', 'Soodustusi antud', formatEuro(rep.discounts.totals.net_cents));
    const splits = el('div', 'day-nav'); splits.setAttribute('role', 'group'); splits.setAttribute('aria-label', 'Jaotus');
    const holder = el('div', 'report-scroll');
    const show = (key) => {
      st.split = key;
      for (const b of splits.querySelectorAll('[aria-pressed]')) {
        const on = b.id === `sales-by-${key}`;
        b.setAttribute('aria-pressed', String(on)); b.classList.toggle('active', on);
      }
      holder.replaceChildren(...(key === "group" ? [el("p","muted","Müügihetke rühmatee; tagastus järgib algset müüki. Kassaseadme kirje põhineb selle salvestatud rühmateel. Hilisem tõend võib täiendada rühmajaotust, mitte muuta tšekki ega rahasummat. Puuduvat rühma ei oletata.")] : []),
        ...(key === 'dining' ? [el('p', 'muted', 'Kaasa on ainult see letimüük, millele kassas nii märgiti. Lauaarved ja kõik muu müük on „Kohapeal“ all.')] : []), ...(key === 'discount' ? discounts(rep.discounts) : key === 'vat' ? vat(rep) : key === 'payment' ? payments(rep) : [table(rep, key)]));
    };
    for (const [key, label] of SPLITS) {
      const b = button(label, 'category-btn', `sales-by-${key}`, () => show(key));
      b.setAttribute('aria-pressed', 'false'); splits.append(b);
    }
    const at = el('p', 'muted', `Seis kell ${clock(new Date().toISOString())}.`); at.id = 'sales-at';
    const now = el('div', 'sales-now'); now.append(at, button('Laadi CSV', 'secondary-btn', 'sales-csv', download));
    const some = el('p', 'muted', `Külalised on loetud ${g.counted_tables} lauas ${g.tables}-st. Müük külalise kohta on arvutatud ainult nende järgi.`);
    some.id = 'sales-guests-some';
    out.replaceChildren(...quiet, dl, ...(g.counted_tables && g.counted_tables < g.tables ? [some] : []), compared(rep), now, splits, holder);
    show(st.split);
  }

  function compared(rep) {
    const p = rep.previous; const c = p.change_cents;
    const text = !p.totals.sale_count && !p.totals.refund_count ? `Võrdlus: ${span(p)} müüki polnud.`
      : `Võrdlus samade nädalapäevadega ${span(p)}: ${formatEuro(p.totals.net_cents)}, vahe ${c > 0 ? '+' : ''}${formatEuro(c)}` +
        `${p.change_pct == null ? '' : ` (${c > 0 ? '+' : c < 0 ? '−' : ''}${Math.abs(p.change_pct)} %)`}.` +
        `${rep.complete ? '' : ' Tänane päev on veel pooleli.'}`;
    const e = el('p', 'muted', text); e.id = 'sales-compare';
    return e;
  }

  /** For the accountant: the sales by the VAT rate printed on the receipts. */
  function vat(rep) {
    const t = rep.totals, starts = rep.day_starts_hour;
    const tb = el('table', 'report-table vat-table'); tb.id = 'sales-table';
    const heads = ['Määr', 'Ilma käibemaksuta', 'Käibemaks', 'Kokku'];
    const line = (tag, cells) => { const tr = el('tr'); cells.forEach((x, i) => { const c = el(i && tag === 'td' ? 'td' : 'th', i ? 'num' : null, x); if (tag === 'th') c.scope = 'col'; else if (!i) c.scope = 'row'; else c.dataset.label = heads[i]; tr.append(c); }); return tr; };
    const thead = el('thead'), body = el('tbody'), foot = el('tfoot'); thead.append(line('th', heads));
    for (const r of rep.by_vat) {
      const tr = line('td', [r.name, formatEuro(r.untaxed_cents), formatEuro(r.net_vat_cents), formatEuro(r.net_cents)]); tr.dataset.row = r.name;
      if (r.refunds_cents) tr.firstChild.append(el('small', null, `tagastused maha ${formatEuro(r.refunds_cents)}`));
      body.append(tr);
    }
    foot.append(line('td', ['Kokku', formatEuro(t.net_cents - t.net_vat_cents), formatEuro(t.net_vat_cents), formatEuro(t.net_cents)]));
    tb.append(thead, body, foot);
    return [el('p', 'muted', `Ainult müük. Ostude käibemaksu siin ei ole. ${starts ? `Müük enne kella ${String(starts).padStart(2, '0')}.00 kuulub eelmisesse päeva, ka kuu vahetusel. ` : ''}Deklaratsiooni kontrollib raamatupidaja.`), tb];
  }

  /** By how it was paid: the same sums as in the day closing. The rounding of cash is its own row, so the rows add up to the sales. */
  function payments(rep) {
    const t = rep.totals, off = rep.payment_rounding;
    const tb = el('table', 'report-table'); tb.id = 'sales-table';
    const line = (tag, cells) => { const tr = el('tr'); cells.forEach((x, i) => { const c = el(i && tag === 'td' ? 'td' : 'th', i ? 'num' : null, x); if (tag === 'th') c.scope = 'col'; else if (!i) c.scope = 'row'; tr.append(c); }); return tr; };
    const thead = el('thead'), body = el('tbody'), foot = el('tfoot'); thead.append(line('th', ['Makseviis', 'Müüke', 'Summa']));
    for (const r of rep.by_payment) {
      const tr = line('td', [r.name, String(r.sale_count), formatEuro(r.net_cents)]); tr.dataset.row = r.method;
      if (r.refund_count) tr.firstChild.append(el('small', null, `tagastusi ${r.refund_count}, ${formatEuro(r.refunds_cents)}`));
      if (r.unpaid_cents) tr.firstChild.append(el('small', null, `praegu laekumata ${formatEuro(r.unpaid_cents)}`));
      body.append(tr);
    }
    if (off.net_cents) { const tr = line('td', ['Sularaha ümardus', '', formatEuro(-off.net_cents)]); tr.dataset.row = 'rounding'; body.append(tr); }
    foot.append(line('td', ['Müük kokku', String(t.sale_count), formatEuro(t.net_cents)]));
    tb.append(thead, body, foot);
    return [el('p', 'muted', 'Mitmes osas makstud müük on iga oma makseviisi juures, seepärast võib ridade müükide arv olla suurem kui kokku. Arvega müük on müük ka enne, kui raha on laekunud.'), tb];
  }

  /** What was given away: by the discount, then by who gave it. It is not a part of the sales, so the sales are not split by it. */
  function discounts({ totals: t, by_discount: kinds, by_person: people }) {
    if (!kinds.length) return [stateBox('none', 'Soodustusi ei antud.')];
    const said = el('p', null, `Antud ${formatEuro(t.net_cents)}, müüke ${t.sale_count}${t.share_bp == null ? '' : `. See on ${(t.share_bp / 100).toLocaleString('et-EE', { maximumFractionDigits: 1 })} % täishinnast`}.`);
    said.id = 'sales-given';
    const one = (id, title, rows, open) => {
      const tb = el('table', 'report-table'); tb.id = id;
      const head = el('tr');
      for (const [label, cls] of [[title], ['Müüke', 'num'], ['Antud', 'num']]) { const th = el('th', cls, label); th.scope = 'col'; head.append(th); }
      const thead = el('thead'), body = el('tbody'); thead.append(head);
      for (const r of rows) {
        const tr = el('tr'); tr.dataset.row = r.name; const go = open?.(r);
        const th = el('th', null, go ? null : r.name); th.scope = 'row';
        if (go) th.append(button(r.name, 'link-btn row-link', `sales-gave-${r.staff_id}`, go));
        if (r.returned_cents) th.append(el('small', null, `tagastustega tagasi ${formatEuro(r.returned_cents)}`));
        tr.append(th, el('td', 'num', String(r.sale_count)), el('td', 'num', formatEuro(r.net_cents))); body.append(tr);
      }
      tb.append(thead, body);
      return tb;
    };
    return [said, el('p', 'muted', 'Hind kellaaja järgi on hind, mitte soodustus, ja siin seda ei ole. „Käsitsi“ tähendab, et protsent valiti kassas.'),
      one('sales-table', 'Soodustus', kinds),
      one('sales-givers', 'Kes müüs', people, (r) => (r.staff_id && canOpenPerson() ? () => openPerson(r.staff_id) : null))];
  }

  function table(rep, key) {
    const rows = rep[`by_${key}`];
    const quantity = key === 'product' || key === 'group';
    const tb = el('table', 'report-table'); tb.id = 'sales-table';
    const head = el('tr');
    for (const [label, cls] of [[SPLITS.find(([k]) => k === key)[1]], [quantity ? 'Kogus' : 'Müüke', 'num'], ['Müük', 'num']]) {
      const th = el('th', cls, label); th.scope = 'col'; head.append(th);
    }
    const thead = el('thead'); thead.append(head);
    const body = el('tbody');
    const most = Math.max(1, ...rows.map((r) => r.net_cents));
    for (const r of rows) {
      const name = key === 'hour' ? `${String(r.hour).padStart(2, '0')}:00–${String((r.hour + 1) % 24).padStart(2, '0')}:00` : r.name;
      const tr = el('tr'); tr.dataset.row = name;
      const opens = key === 'product' ? () => openProduct(r.product_id)
        : key === 'place' ? () => { st.place = String(r.location_id); st.split = 'product'; again(); }
          : key === 'person' && r.staff_id && canOpenPerson() ? () => openPerson(r.staff_id) : null;
      const th = el('th', null, opens ? null : name); th.scope = 'row';
      if (opens) th.append(button(name, 'link-btn row-link', `sales-open-${r.product_id ?? r.location_id ?? r.staff_id}`, opens));
      if (key === 'group') { th.style.overflowWrap = 'anywhere'; th.style.maxWidth = 'min(65vw, 40rem)'; }
      if (key === 'group' && r.path?.length && rows.filter(x=>x.name===r.name).length>1)
        th.append(el('small',null,`Rühma ID-ahel: ${r.path.map(part=>part[0]).join(' › ')}`));
      if (key === "group" && r.late_evidence)
        th.append(el("small", null, "Hilisem rühmatõend: müük " + formatEuro(r.late_sales_cents) + ", tagastused " + formatEuro(r.late_refunds_cents) + (r.last_evidence_at ? " · " + when(r.last_evidence_at) : "")));
      if (r.refunds_cents) {
        th.append(el('small', null, quantity
          ? `tagastatud ${r.refunded_qty} tk, ${formatEuro(r.refunds_cents)}` : `tagastusi ${r.refund_count}, ${formatEuro(r.refunds_cents)}`));
      }
      const bar = el('progress'); bar.max = most; bar.value = Math.max(0, r.net_cents); bar.setAttribute('aria-hidden', 'true');
      th.append(bar);
      tr.append(th, el('td', 'num', quantity ? `${r.qty} tk` : String(r.sale_count)), el('td', 'num', formatEuro(r.net_cents)));
      body.append(tr);
    }
    tb.append(thead, body);
    return tb;
  }

  async function download() {
    const split = st.split; const name = `myyk-${split}-${st.from}-${st.to}.csv`;
    try {
      saveCsv(await call(`/api/v1/admin/sales-report?${query({ format: 'csv', by: split })}`), name, announce);
    } catch (e) { announce(errText(e)); }
  }

  /** Another view asks for these days and this place: what was chosen here before gives way. */
  function look({ from, to = from, place = '' }) { st.from = from; st.to = to; st.place = String(place ?? ''); }

  return { reread, render, look };
}
