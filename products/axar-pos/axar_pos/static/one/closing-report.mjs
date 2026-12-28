// X (interim shift) and Z (day closure) report view, shared by the till and
// the office. Display only: every figure comes from the server.
import { formatEuro } from './format.mjs';

const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const METHOD_ET = { cash: 'Sularaha', card: 'Kaart', transfer: 'Ülekanne' };
const stamp = (iso) => (iso ? new Date(iso).toLocaleString('et-EE', { dateStyle: 'short', timeStyle: 'short' }) : '—');
const day = (iso) => new Date(`${iso}T12:00:00`).toLocaleDateString('et-EE');

function table(caption, head, rows, foot) {
  const t = el('table', 'report-table');
  t.append(el('caption', null, caption));
  const th = el('tr'); head.forEach((h, i) => { const c = el('th', i ? 'num' : null, h); c.scope = 'col'; th.append(c); });
  const thead = el('thead'); thead.append(th); t.append(thead);
  const tb = el('tbody');
  for (const r of rows) {
    const tr = el('tr'); if (r.key) tr.dataset.row = r.key;
    r.cells.forEach((v, i) => tr.append(el(i ? 'td' : 'th', i ? 'num' : null, v)));
    if (tr.firstChild.tagName === 'TH') tr.firstChild.scope = 'row';
    tb.append(tr);
  }
  t.append(tb);
  if (foot) {
    const tf = el('tfoot'); const tr = el('tr');
    foot.forEach((v, i) => tr.append(el(i ? 'td' : 'th', i ? 'num' : null, v)));
    tf.append(tr); t.append(tf);
  }
  return t;
}

/** The report as a printable block. `meta` = { title, subtitle, footer }. */
export function reportView(r, meta) {
  const box = el('article', 'closing-report print-area'); box.id = 'closing-report';
  box.dataset.kind = r.kind;
  box.append(el('h3', 'report-title', meta.title));
  if (meta.subtitle) box.append(el('p', 'report-sub', meta.subtitle));

  const sales = [
    { key: 'count', cells: ['Müüke', String(r.sale_count)] },
    { key: 'gross', cells: ['Müük kokku (KM-ga)', formatEuro(r.gross_cents)] },
    { key: 'refunds', cells: [`Tagastused (${r.refund_count})`, formatEuro(-r.refund_cents)] },
    // #48: refunds a cashier made alone within the POS limit — shown so the manager sees them
    ...(r.refund_free_count ? [{ key: 'refunds-free', cells: [`sh ilma juhatajata, kassapiiris (${r.refund_free_count})`, formatEuro(-r.refund_free_cents)] }] : []),
    { key: 'net', cells: ['Neto käive', formatEuro(r.net_cents)] },
    { key: 'vat', cells: ['sh käibemaks', formatEuro(r.vat_cents)] },
  ];
  if (r.cash_rounding_cents) sales.push({ key: 'rounding', cells: ['Sularaha ümardus', formatEuro(r.cash_rounding_cents)] });
  box.append(table('Müük', ['', 'Summa'], sales));

  const methods = Object.keys(METHOD_ET).map((m) => ({ key: `m-${m}`,
    cells: [METHOD_ET[m], String(r.count_by_method[m] || 0), formatEuro(r.by_method[m] || 0), formatEuro(-(r.refund_by_method[m] || 0))] }));
  box.append(table('Makseviisid', ['', 'Arv', 'Laekunud', 'Tagastatud'], methods,
    ['Kokku', '', formatEuro(r.received_cents), formatEuro(-r.refunded_paid_cents)]));
  if (r.transfer_pending_cents) box.append(el('p', 'report-note', `Ülekanded veel laekumata: ${formatEuro(r.transfer_pending_cents)}`));

  if (r.vat_breakdown.length) {
    box.append(table('Käibemaks määrade kaupa', ['Määr', 'Neto', 'KM', 'Kokku'], r.vat_breakdown.map((v) => ({
      key: `vat-${v.vat_rate_bp}`, cells: [`${v.vat_rate_bp / 100}%`, formatEuro(v.net_cents), formatEuro(v.vat_cents), formatEuro(v.gross_cents)] }))));
  }
  box.append(el('p', 'report-note', r.first_receipt ? `Tšekid: ${r.first_receipt} – ${r.last_receipt}` : 'Tšekke ei väljastatud.'));

  if (r.kind === 'X') {
    const c = r.cash;
    const rows = [['Algsumma', c.opening_float_cents], ['Sularaha sisse', c.cash_in_cents], ['Sularaha välja', -c.cash_out_cents],
      ['Oodatud kassas', c.expected_cents]];
    if (c.counted_cents != null) rows.push(['Loetud', c.counted_cents], ['Vahe', c.variance_cents]);
    box.append(table('Sularaha kassas', ['', 'Summa'], rows.map(([k, v], i) => ({ key: `cash-${i}`, cells: [k, formatEuro(v)] }))));
  } else {
    box.append(table('Vahetused', ['Kassa', 'Müüke', 'Oodatud', 'Loetud', 'Vahe'], r.shifts.map((x) => ({
      // a shift of another day: its cash is counted in the Z of that day, so no sums here
      key: `shift-${x.drawer_id}`, cells: x.cash_day
        ? [`${x.register} #${x.drawer_id} (raha ${x.cash_day.split('-').reverse().join('.')} aruandes)`, String(x.sale_count), '—', '—', '—']
        : [`${x.register} #${x.drawer_id}`, String(x.sale_count), formatEuro(x.expected_cents),
        x.counted_cents == null ? '—' : formatEuro(x.counted_cents), x.variance_cents == null ? '—' : formatEuro(x.variance_cents)] })),
    ['Kokku', '', formatEuro(r.expected_cash_cents), formatEuro(r.counted_cents), formatEuro(r.variance_cents)]));
  }
  if (meta.footer) box.append(el('p', 'report-foot', meta.footer));
  return box;
}

export function xMeta(r) {
  return { title: 'X-aruanne (vahearuanne)',
    subtitle: `${r.location.name} · ${r.register.name} · vahetus #${r.drawer.id} · avas ${r.drawer.opened_by_name || r.drawer.opened_by} ${stamp(r.drawer.opened_at)}`,
    footer: `Koostatud ${stamp(r.generated_at)}. Vahearuanne ei sulge vahetust ega muuda midagi.` };
}

export function zMeta(z) {
  return { title: `Z-aruanne nr ${z.z_no} · ${day(z.business_date)}`,
    subtitle: `${z.report.location.name} · sulges ${z.created_by_name || z.created_by} ${stamp(z.created_at)}`,
    footer: `Kontrollsumma ${z.report_hash.slice(0, 16)}… Aruannet ei saa muuta; kooskõla kontroll (R15) arvutab selle uuesti.` };
}

export function previewMeta(p) {
  return { title: `Päeva ${day(p.business_date)} eelvaade (veel sulgemata)`, subtitle: p.location.name };
}

/** Print only the report: the page CSS hides everything but `.print-area`. */
export function printReport() {
  document.body.classList.add('printing-report');
  const done = () => { document.body.classList.remove('printing-report'); window.removeEventListener('afterprint', done); };
  window.addEventListener('afterprint', done);
  window.print();
  setTimeout(done, 1000);
}
