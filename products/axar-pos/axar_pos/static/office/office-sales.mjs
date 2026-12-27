// AXAR ONE — office: sales of a period by product, group, profit, payment method, hour, person and place.
//
// Read only. Every amount comes from the server and matches the day closing (Z)
// and the invoice log; this screen adds nothing up. The comparison is the same
// weekdays earlier (a Monday against a Monday).
import { formatEuro } from '../one/format.mjs';

const SPLITS = [['product', 'Toode'], ['group', 'Tooterühm'], ['profit', 'Kasum'], ['method', 'Makseviis'], ['hour', 'Tund'], ['person', 'Inimene'], ['place', 'Müügikoht'], ['register', 'Kassa']];
// What tells two rows of a split apart, the same as on the server.
const ROW = { product: 'product_id', group: 'group_key', profit: 'product_id', method: 'method', hour: 'hour', person: 'staff_id' };
const hourText = (h) => `${String(h).padStart(2, '0')}:00–${String((h + 1) % 24).padStart(2, '0')}:00`;
const METHOD_ET = { cash: 'Sularaha', card: 'Kaart', transfer: 'Ülekanne' };

const LONG_MS = 60000;                              // three months of ten places side by side take a while

export function createSalesOffice({ call, el, stateBox, announce, button, field, errText, pick, failBox }) {
  const localDay = (d = new Date()) => new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Tallinn' }).format(d);
  const shift = (iso, days) => { const d = new Date(`${iso}T12:00:00Z`); d.setUTCDate(d.getUTCDate() + days); return d.toISOString().slice(0, 10); };
  const day = (iso) => new Date(`${iso}T12:00:00Z`).toLocaleDateString('et-EE');
  const span = (r) => (r.from === r.to ? day(r.from) : `${day(r.from)}–${day(r.to)}`);
  const st = { from: null, to: null, separate: false, split: 'product' };
  let asked = 0;                                   // only the answer to the last question is shown

  const query = (extra = {}) => new URLSearchParams([['date_from', st.from], ['date_to', st.to],
    ...pick.query(), ...(st.separate && pick.several() ? [['separate', 'true']] : []), ...Object.entries(extra)]);

  async function render(body) {
    const mine = ++asked;
    st.to = st.to || localDay(); st.from = st.from || st.to;
    const today = localDay();
    const set = (f, t, id = null) => { st.from = f; st.to = t; return pick.steady(() => render(body), id); };
    const month = `${today.slice(0, 8)}01`; const before = shift(month, -1);
    const period = (label, id, f, t) => {
      const on = st.from === f && st.to === t; const b = button(label, `secondary-btn${on ? ' period-on' : ''}`, id, () => set(f, t, id));
      b.setAttribute('aria-pressed', String(on)); return b;
    };
    const from = el('input'); from.type = 'date'; from.id = 'sales-from'; from.value = st.from;
    const to = el('input'); to.type = 'date'; to.id = 'sales-to'; to.value = st.to;
    from.addEventListener('change', () => { if (from.value) set(from.value, to.value < from.value ? from.value : to.value); });
    to.addEventListener('change', () => { if (to.value) set(from.value > to.value ? to.value : from.value, to.value); });
    const nav = el('div', 'day-nav');
    nav.append(field('Alates', from), field('Kuni', to),
      period('Täna', 'sales-today', today, today), period('Eile', 'sales-yesterday', shift(today, -1), shift(today, -1)),
      period('7 päeva', 'sales-week', shift(today, -6), today), period('See kuu', 'sales-month', month, today),
      period('Eelmine kuu', 'sales-last-month', `${before.slice(0, 8)}01`, before));
    const out = el('div'); out.id = 'sales-out'; out.append(el('p', 'muted-p', 'Laadin…'));
    body.replaceChildren(el('div', 'section-label', 'Müük'),
      el('p', 'muted', 'Müük koos käibemaksuga, tagastused maha arvatud. Tagastus kuulub päeva, mil raha tagasi anti.'), nav, ...(pick.loaded() ? [placesBox(body)] : []), out);
    try {
      await pick.load();
      const { data } = await call(`/api/v1/admin/sales-report?${query()}`, { timeout: LONG_MS });
      if (mine === asked) draw(body, nav, out, data);
    } catch (e) { if (mine === asked) out.replaceChildren(failBox(e, () => render(body))); }
  }

  /** Which places; and whether they are added up or stand side by side. */
  function placesBox(body) {
    const box = pick.box(() => render(body)) || el('div'); box.id = 'place-pick';
    if (pick.several()) {
      const how = pick.group('Vaade');
      how.append(pick.choice('Koos', 'sales-together', !st.separate, () => { st.separate = false; }, () => render(body)),
        pick.choice('Eraldi', 'sales-separate', st.separate, () => { st.separate = true; }, () => render(body)));
      box.append(how);
    }
    return box;
  }

  function draw(body, nav, out, rep) {
    if (!body.querySelector('#place-pick')) out.before(placesBox(body));
    const t = rep.totals;
    if (!t.sale_count && !t.refund_count) { out.replaceChildren(stateBox('ok', `${span(rep)}: müüki pole.`), compared(rep)); return; }
    const dl = el('dl', 'shift-figures'); dl.id = 'sales-totals';
    const fig = (key, label, text) => { const w = el('div', 'fig'); w.dataset.fig = key; w.append(el('dt', null, label), el('dd', null, text)); dl.append(w); };
    fig('net', 'Müük kokku', formatEuro(t.net_cents));
    fig('vat', 'sh käibemaks', formatEuro(t.net_vat_cents));
    fig('count', 'Müüke', String(t.sale_count));
    if (t.average_sale_cents != null) fig('average', 'Keskmine müük', formatEuro(t.average_sale_cents));
    if (t.refund_count) fig('refunds', 'Tagastusi', `${t.refund_count} (${formatEuro(-t.refunds_cents)})`);
    const splits = el('div', 'day-nav'); splits.setAttribute('role', 'group'); splits.setAttribute('aria-label', 'Jaotus');
    const holder = el('div', 'report-scroll');
    const show = (key) => {
      st.split = key;
      for (const b of splits.querySelectorAll('[aria-pressed]')) {
        const on = b.id === `sales-by-${key}`;
        b.setAttribute('aria-pressed', String(on)); b.classList.toggle('active', on);
      }
      holder.replaceChildren(...(key === 'profit' ? profitWords(rep) : key === 'method' ? [methodWords(rep)] : key === 'group' ? [groupWords()] : []), table(rep, key));
    };
    for (const [key, label] of SPLITS) {
      const b = button(label, 'category-btn', `sales-by-${key}`, () => show(key));
      b.setAttribute('aria-pressed', 'false'); splits.append(b);
    }
    splits.append(button('Laadi CSV', 'secondary-btn', 'sales-csv', download));
    out.replaceChildren(dl, compared(rep), splits, holder);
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

  function profitWords(rep) {
    const p = rep.profit;
    const dl = el('dl', 'shift-figures'); dl.id = 'sales-profit';
    const fig = (key, label, text, cls) => { const w = el('div', `fig${cls ? ` ${cls}` : ''}`); w.dataset.fig = key; w.append(el('dt', null, label), el('dd', null, text)); dl.append(w); };
    fig('costed', 'Müük km-ta', formatEuro(p.costed_net_cents));
    fig('cost', 'Kauba omahind', formatEuro(p.cost_cents));
    fig('profit', 'Kasum enne muid kulusid', `${formatEuro(p.profit_cents)}${p.margin_pct == null ? '' : ` (${pct(p.margin_pct)})`}`);
    if (p.uncosted_net_cents) fig('uncosted', 'Omahind puudub, müük km-ta', formatEuro(p.uncosted_net_cents), 'fig-bad');
    if (p.later_cost_cents) fig('later', 'Hilinenud arvete hinnavahe', formatEuro(p.later_cost_cents));
    return [dl, el('p', 'muted', 'Kasum = müük käibemaksuta miinus kauba omahind; palk, rent ja muud kulud ei ole maha arvatud. Müük, mille omahinda ei tea, ei ole kasumi sees: '
      + 'seo toode laokauba või retseptiga ja kinnita ostuarve. Äsja tehtud müügi omahind lisandub hetke pärast.')];
  }
  const pct = (n) => `${n < 0 ? '−' : ''}${Math.abs(n)} %`;
  const methodWords = (rep) => el('p', 'muted', `Päriselt liikunud raha. Sularaha on ümardatud 5 sendini, seepärast võib summa müügist erineda.${rep.by_method.some((r) => r.method === 'transfer') ? ' Ülekande all on ka arved, mille raha pole veel laekunud.' : ''}`);

  const groupWords = () => el('p', 'muted', 'Müügihetke rühmatee; tagastus järgib algset müüki. Kassaseadme kirje põhineb selle salvestatud rühmateel. Hilisem tõend võib täiendada rühmajaotust, mitte muuta tšekki ega rahasummat. Puuduvat rühma ei oletata.');

  /** Each chosen place in its own column, all of them together in the last one. */
  function beside(rep, key) {
    const amount = key === 'profit' ? 'profit_cents' : 'net_cents'; const id = ROW[key];
    const known = (r) => r && (key !== 'profit' || r.costed_net_cents !== 0 || r.cost_cents !== 0);
    const each = rep.separate.map((p) => new Map(p[`by_${key}`].map((r) => [r[id], r])));
    const tb = el('table', 'report-table report-beside'); tb.id = 'sales-table';
    const line = (tag, name, cells) => { const tr = el('tr'); const th = el('th', null, name); th.scope = tag === 'th' ? 'col' : 'row'; tr.append(th, ...cells.map((c) => { const x = el(tag, 'num', c); if (tag === 'th') x.scope = 'col'; return x; })); return tr; };
    const thead = el('thead'); thead.append(line('th', SPLITS.find(([k]) => k === key)[1], [...rep.separate.map((p) => p.name), 'Kokku']));
    const body = el('tbody');
    for (const r of rep[`by_${key}`]) {
      const name = key === 'hour' ? hourText(r.hour) : key === 'method' ? METHOD_ET[r.method] : r.name;
      const tr = line('td', name, [...each.map((m) => m.get(r[id])), r].map((x) => (known(x) ? formatEuro(x[amount]) : '—')));
      tr.dataset.row = name; body.append(tr);
    }
    const all = (p) => formatEuro(key === 'profit' ? p.profit.profit_cents : key === 'method' ? p.money_cents : p.totals.net_cents);
    const foot = el('tfoot'); foot.append(line('td', 'Kokku', [...rep.separate, rep].map(all)));
    tb.append(thead, body, foot);
    return tb;
  }

  function table(rep, key) {
    if (rep.separate && ROW[key]) return beside(rep, key);
    if (key === 'profit' || key === 'method') return wide(rep, key);
    const rows = rep[`by_${key}`]; const goods = key === 'product' || key === 'group';
    const tb = el('table', 'report-table'); tb.id = 'sales-table';
    const head = el('tr');
    for (const [label, cls] of [[SPLITS.find(([k]) => k === key)[1]], [goods ? 'Kogus' : 'Müüke', 'num'], ['Müük', 'num']]) {
      const th = el('th', cls, label); th.scope = 'col'; head.append(th);
    }
    const thead = el('thead'); thead.append(head);
    const body = el('tbody');
    const most = Math.max(1, ...rows.map((r) => r.net_cents));
    for (const r of rows) {
      const name = key === 'hour' ? hourText(r.hour) : r.name;
      const tr = el('tr'); tr.dataset.row = name;
      const th = el('th', null, name); th.scope = 'row';
      if (key === 'group') { th.style.overflowWrap = 'anywhere'; th.style.maxWidth = 'min(65vw, 40rem)'; }
      if (key === 'group' && r.path?.length && rows.filter(x=>x.name===r.name).length>1)
        th.append(el('small',null,`Rühma ID-ahel: ${r.path.map(part=>part[0]).join(' › ')}`));
      if (key === "group" && r.late_evidence)
        th.append(el("small", null, "Hilisem rühmatõend: müük " + formatEuro(r.late_sales_cents) + ", tagastused " + formatEuro(r.late_refunds_cents) + (r.last_evidence_at ? " · " + new Date(r.last_evidence_at).toLocaleString("et-EE", {timeZone:"Europe/Tallinn"}) : "")));
      if (r.refunds_cents) {
        th.append(el('small', null, goods
          ? `tagastatud ${r.refunded_qty} tk, ${formatEuro(r.refunds_cents)}` : `tagastusi ${r.refund_count}, ${formatEuro(r.refunds_cents)}`));
      }
      const bar = el('progress'); bar.max = most; bar.value = Math.max(0, r.net_cents); bar.setAttribute('aria-hidden', 'true');
      th.append(bar);
      tr.append(th, el('td', 'num', goods ? `${r.qty} tk` : String(r.sale_count)), el('td', 'num', formatEuro(r.net_cents)));
      body.append(tr);
    }
    tb.append(thead, body);
    return tb;
  }

  /** Three amounts a row: goods and what they left, or the money of one payment method. */
  function wide(rep, key) {
    const tb = el('table', 'report-table'); tb.id = 'sales-table';
    const head = el('tr');
    for (const [label, cls] of (key === 'profit' ? [['Toode'], ['Omahind', 'num'], ['Kasum', 'num']] : [['Makseviis'], ['Müüke', 'num'], ['Raha', 'num']])) {
      const th = el('th', cls, label); th.scope = 'col'; head.append(th);
    }
    const thead = el('thead'); thead.append(head); const body = el('tbody');
    for (const r of rep[`by_${key}`]) {
      const name = key === 'profit' ? r.name : METHOD_ET[r.method];
      const tr = el('tr'); tr.dataset.row = name; const th = el('th', null, name); th.scope = 'row';
      if (key === 'method') {
        if (r.refund_count) th.append(el('small', null, `laekus ${formatEuro(r.received_cents)}, tagasi ${formatEuro(r.refunded_cents)}`));
        tr.append(th, el('td', 'num', String(r.sale_count)), el('td', 'num', formatEuro(r.net_cents)));
      } else {
        const known = r.costed_net_cents !== 0 || r.cost_cents !== 0;
        if (known) th.append(el('small', null, `müük km-ta ${formatEuro(r.costed_net_cents)}${r.margin_pct == null ? '' : `, kate ${pct(r.margin_pct)}`}`));
        if (r.uncosted_net_cents) th.append(el('small', 'no-cost', `omahind puudub: müük km-ta ${formatEuro(r.uncosted_net_cents)}`));
        tr.append(th, el('td', 'num', known ? formatEuro(r.cost_cents) : '—'), el('td', 'num', known ? formatEuro(r.profit_cents) : '—'));
      }
      body.append(tr);
    }
    tb.append(thead, body);
    return tb;
  }

  async function download() {
    const split = st.split; const name = `myyk-${split}-${st.from}-${st.to}.csv`;
    try {
      const { data } = await call(`/api/v1/admin/sales-report?${query({ format: 'csv', by: split })}`, { timeout: LONG_MS });
      const url = URL.createObjectURL(new Blob([data], { type: 'text/csv;charset=utf-8' }));
      const a = el('a'); a.href = url; a.download = name;
      document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(url);
      announce('CSV laaditud.');
    } catch (e) { announce(errText(e)); }
  }

  /** The next render shows this one day. */
  function show(day) { st.from = day; st.to = day; }

  return { render, show };
}
