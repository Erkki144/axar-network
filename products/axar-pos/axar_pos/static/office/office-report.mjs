// AXAR ONE — office: daily report (Z-style summary of one business day).
// Every number comes from the server (/api/v1/reports/daily); this screen
// only lays it out. Tenant-wide: owner or tenant-wide manager.
import { formatEuro } from '../one/format.mjs';

export function createReportOffice({ call, el, stateBox, button, field, errText }) {
  const st = { date: null };

  async function render(body) {
    const date = el('input'); date.type = 'date'; date.id = 'report-date';
    if (st.date) date.value = st.date;
    const out = el('div'); out.id = 'report-out';
    const go = button('Näita', 'primary-btn', 'report-run', async () => { st.date = date.value || null; await draw(out); });
    body.replaceChildren(el('div', 'section-label', 'Päeva aruanne'),
      el('p', 'muted', 'Müügid, tagastused, käibemaks ja sularaha ühe tööpäeva kohta, kõigi kassade kaupa. Kõik summad arvutab server.'),
      field('Kuupäev (tühi = täna)', date), go, out);
    await draw(out);
  }

  async function draw(out) {
    out.replaceChildren(el('p', 'muted-p', 'Laadin…'));
    let rep, regs;
    try {
      const q = st.date ? `?business_date=${encodeURIComponent(st.date)}` : '';
      [{ data: rep }, { data: regs }] = await Promise.all([call(`/api/v1/reports/daily${q}`), call('/api/v1/admin/registers')]);
    } catch (e) { out.replaceChildren(stateBox('error', errText(e))); return; }
    const name = (id) => regs.find((r) => r.id === id)?.name || `kassa ${id}`;
    const rows = [
      ['Tööpäev', rep.business_date],
      ['Müüke', String(rep.sale_count)],
      ['Müügid kokku', formatEuro(rep.total_cents)],
      ['Tagastusi', `${rep.refund_count} · ${formatEuro(rep.refund_total_cents)}`],
      ['Neto käive', formatEuro(rep.net_total_cents)],
      ['Käibemaks (neto)', formatEuro(rep.net_vat_cents)],
      ['Sularaha sisse', formatEuro(rep.cash_collected_cents)],
      ['Sularaha tagastustele', formatEuro(rep.cash_refunded_cents)],
      ['Sularaha neto', formatEuro(rep.net_cash_cents)],
    ];
    const t = el('table', 'report-table'); t.id = 'report-summary';
    for (const [k, v] of rows) { const tr = el('tr'); tr.append(el('th', null, k), el('td', null, v)); t.append(tr); }
    const byReg = el('table', 'report-table'); byReg.id = 'report-by-register';
    const head = el('tr'); for (const h of ['Kassa', 'Müüke', 'Kokku', 'Sularaha', 'Tagastusi']) head.append(el('th', null, h));
    byReg.append(head);
    for (const r of rep.by_register) {
      const tr = el('tr');
      tr.append(el('td', null, name(r.register_id)), el('td', null, String(r.sale_count)), el('td', null, formatEuro(r.total_cents)),
        el('td', null, formatEuro(r.cash_collected_cents)), el('td', null, String(r.refund_count || 0)));
      byReg.append(tr);
    }
    const vat = el('table', 'report-table'); vat.id = 'report-vat';
    const vh = el('tr'); for (const h of ['KM määr', 'Neto', 'KM', 'Kokku']) vh.append(el('th', null, h)); vat.append(vh);
    for (const v of rep.vat_breakdown) {
      const tr = el('tr');
      tr.append(el('td', null, `${v.vat_rate_bp / 100}%`), el('td', null, formatEuro(v.net_cents)),
        el('td', null, formatEuro(v.vat_cents)), el('td', null, formatEuro(v.gross_cents)));
      vat.append(tr);
    }
    out.replaceChildren(t, el('div', 'section-label', 'Kassade kaupa'),
      rep.by_register.length ? byReg : el('p', 'muted', 'Sel päeval müüke ei olnud.'),
      el('div', 'section-label', 'Käibemaks määrade kaupa'), rep.vat_breakdown.length ? vat : el('p', 'muted', '—'));
  }

  return { render };
}
