// AXAR ONE — office: one month for the accountant. Read only; the server works out every amount.
//
// Order of the work: what is still open and may change the month, then the VAT, then the files to take along.
import { day, today as localDay } from '../one/dates.mjs';
import { formatEuro } from '../one/format.mjs';
import { officeLabel } from './office-navigation.mjs';
import { silentTill } from './silent-tills.mjs';

const MONTHS = ['Jaanuar', 'Veebruar', 'Märts', 'Aprill', 'Mai', 'Juuni', 'Juuli', 'August', 'September', 'Oktoober', 'November', 'Detsember'];
const nameOf = (m) => `${MONTHS[Number(m.slice(5)) - 1]} ${m.slice(0, 4)}`;
const move = (m, n) => { const d = new Date(`${m}-01T12:00:00Z`); d.setUTCMonth(d.getUTCMonth() + n); return d.toISOString().slice(0, 7); };
const many = (n, one, more) => `${n} ${n === 1 ? one : more}`;

export function createMonthOffice({ call, el, stateBox, announce, button, errText, openPurchases, go }) {
  let month = null; let asked = 0;                 // only the answer to the last question is shown

  async function render(body) {
    const now = localDay().slice(0, 7);
    month = month || move(now, -1);                // the accountant does the month that is over
    const mine = ++asked;
    const set = (m, id) => async () => { month = m; await render(body); body.querySelector(`#${id}:not(:disabled)`)?.focus({ preventScroll: true }); };
    const nav = el('div', 'month-nav');
    const name = el('h2', null, nameOf(month)); name.id = 'month-name'; name.setAttribute('aria-live', 'polite');
    const next = button('Järgmine ›', 'secondary-btn', 'month-next', set(move(month, 1), 'month-next')); next.disabled = month >= now;
    nav.append(button('‹ Eelmine', 'secondary-btn', 'month-before', set(move(month, -1), 'month-before')), name, next);
    const out = el('div'); out.id = 'month-out'; out.append(el('p', 'muted-p', 'Laadin…'));
    body.replaceChildren(el('div', 'section-label', officeLabel('month')), nav, out);
    try {
      const { data } = await call(`/api/v1/admin/accounting-month?month=${month}`);
      if (mine === asked) draw(out, data);
    } catch (e) {
      if (mine === asked) out.replaceChildren(stateBox('error', errText(e)), button('Proovi uuesti', 'secondary-btn', 'month-again', () => render(body)));
    }
  }

  function draw(out, d) {
    const title = (text) => el('h3', 'today-title', text);
    out.replaceChildren(waiting(d.open), title('Käibemaks'), figures(d), ...notes(d),
      title('Müük määrade kaupa'), d.sales.by_vat.length ? table('month-sales', ['Määr', 'Ilma käibemaksuta', 'Käibemaks', 'Kokku'],
        d.sales.by_vat.map((r) => [r.name, r.untaxed_cents, r.net_vat_cents, r.net_cents]),
        ['Kokku', d.sales.totals.net_cents, d.sales.totals.vat_cents, d.sales.totals.gross_cents]) : el('p', 'muted', 'Sel kuul müüki ei olnud.'),
      title('Laoostud määrade kaupa'), ...bought(d.purchases), title('Failid'), files(d));
  }

  /** What may still change the figures: every line leads to where it is settled. */
  function waiting(o) {
    const box = el('section'); box.id = 'month-open';
    const rows = [];
    const first = (list, say) => list.slice(0, 3).map(say).join('; ') + (list.length > 3 ? ` ja veel ${list.length - 3}` : '');
    const paper = (x) => `${x.supplier} ${x.no}, ${day(x.date)}`;
    if (o.drafts.length) rows.push(['drafts', `${many(o.drafts.length, 'ostudokument', 'ostudokumenti')} on kinnitamata`, first(o.drafts, paper), openPurchases]);
    if (o.notes_without_invoice.length) rows.push(['notes', `${many(o.notes_without_invoice.length, 'saatelehel', 'saatelehel')} pole veel arvet`, first(o.notes_without_invoice, paper), openPurchases]);
    if (o.shifts.length) rows.push(['shifts', `${many(o.shifts.length, 'kassavahetus', 'kassavahetust')} on sulgemata`, first(o.shifts, (x) => `${day(x.business_date)} ${x.place}, ${x.register}`), () => go('shifts', { day: o.shifts[0].business_date })]);
    if (o.unclosed_days.length) rows.push(['days', `${many(o.unclosed_days.length, 'päev', 'päeva')} on lõpetamata (Z)`, first(o.unclosed_days, (x) => `${day(x.business_date)} ${x.place}`), () => go('shifts', { day: o.unclosed_days[0].business_date })]);
    if (o.silent_tills.length) rows.push(['silent', `${many(o.silent_tills.length, 'kassa', 'kassat')} ei ole ühendust võtnud, müügid võivad puududa`, first(o.silent_tills, silentTill), () => go('devices')]);
    if (o.till_entries) rows.push(['entries', `${many(o.till_entries, 'kassa kirje', 'kassa kirjet')} vajab ülevaatamist`, 'Võrguühenduseta tehtud kirjed, mida ei ole veel müügi hulgas', () => go('quarantine')]);
    if (!o.month_over) box.append(stateBox('unconfirmed', 'Kuu on pooleli, summad veel muutuvad.'));
    if (!rows.length) { if (o.month_over) box.append(stateBox('ok', 'Midagi ei ole pooleli.')); return box; }
    const list = el('ul', 'cat-list');
    for (const [key, text, detail, open] of rows) {
      const b = button('', 'cat-open today-open', `month-open-${key}`, open); b.append(el('strong', null, text), el('small', null, detail));
      const li = el('li'); li.append(b); list.append(li);
    }
    box.append(el('h3', 'today-title', 'Enne kuu lõpetamist'), list);
    return box;
  }

  function figures(d) {
    const dl = el('dl', 'shift-figures'); dl.id = 'month-figures';
    const fig = (key, label, cents) => { const f = el('div', 'fig'); f.dataset.fig = key; f.append(el('dt', null, label), el('dd', null, formatEuro(cents))); dl.append(f); };
    fig('sales', 'Müügi käibemaks', d.sales.totals.vat_cents);
    fig('purchases', 'Laoostude käibemaks', d.purchases.totals.vat_cents);
    fig('difference', d.vat_complete ? 'Vahe' : 'Vahe teadaoleva järgi', d.vat_difference_cents);
    return dl;
  }

  function notes(d) {
    const out = [];
    const t = d.purchases.totals;
    if (!d.vat_complete) {
      const p = stateBox('unconfirmed', `${formatEuro(t.unknown_vat_net_cents)} ostudest on ilma teadaoleva määrata (transport või kreeditarve). Selle käibemaksu vaata paberilt.`);
      p.id = 'month-unknown'; out.push(p);
    }
    if (t.blocked_vat_cents) out.push(el('p', 'muted', `Mitte tagasi saadav käibemaks ${formatEuro(t.blocked_vat_cents)} ei ole ostude käibemaksu sees.`));
    out.push(el('p', 'muted', 'Ostud on kaubaarved arve kuupäeva järgi, käibemaks arvutatud ridadest. Muid arveid, nt rent ja elekter, siin ei ole. Deklaratsiooni koostab ja kontrollib raamatupidaja.'));
    return out;
  }

  function bought(p) {
    if (!p.papers.length) return [el('p', 'muted', 'Sel kuul kinnitatud ostuarveid ei ole.')];
    const t = p.totals;
    const rows = p.by_vat.map((r) => [r.blocked_vat_cents ? [r.name, `lisaks mitte tagasi saadav ${formatEuro(r.blocked_vat_cents)}`] : r.name, r.net_cents, r.vat_cents]);
    if (p.papers.some((x) => x.unknown_vat_net_cents)) rows.push(['Määr teadmata', t.unknown_vat_net_cents, null]);
    const out = [table('month-purchases', ['Määr', 'Ilma käibemaksuta', 'Käibemaks'], rows, ['Kokku', t.net_cents + t.unknown_vat_net_cents, t.vat_cents])];
    const papers = el('details'); papers.id = 'month-papers';
    papers.append(el('summary', null, `Arved ja kreeditarved (${p.papers.length})`),
      table('month-paper-list', ['Dokument', 'Ilma käibemaksuta', 'Käibemaks', 'Kokku'], p.papers.map((x) => [
        [x.no, `${x.supplier} · ${day(x.date)}${x.kind === 'credit' ? ' · kreeditarve' : ''}${x.unknown_vat_net_cents ? ` · määr teadmata ${formatEuro(x.unknown_vat_net_cents)}` : ''}`],
        x.net_cents + x.unknown_vat_net_cents, x.unknown_vat_net_cents ? null : x.vat_cents + x.blocked_vat_cents, x.gross_cents])));
    return [...out, papers];
  }

  /** A cell is an amount in cents, null when it is not known; the first is the name of the row. */
  function table(id, heads, rows, sum) {
    const tb = el('table', 'report-table vat-table'); tb.id = id;
    const line = (cells) => {
      const tr = el('tr');
      cells.forEach((x, i) => {
        const c = el(i ? 'td' : 'th', i ? 'num' : null, i ? (x === null ? 'vaata arvelt' : formatEuro(x)) : [x].flat()[0]);
        if (i) c.dataset.label = heads[i]; else { c.scope = 'row'; if (Array.isArray(x)) c.append(el('small', null, x[1])); }
        tr.append(c);
      });
      return tr;
    };
    const head = el('tr'); heads.forEach((x, i) => { const th = el('th', i ? 'num' : null, x); th.scope = 'col'; head.append(th); });
    const thead = el('thead'), body = el('tbody'); thead.append(head); body.append(...rows.map(line)); tb.append(thead, body);
    if (sum) { const foot = el('tfoot'); foot.append(line(sum)); tb.append(foot); }
    const wrap = el('div', 'report-scroll'); wrap.append(tb);
    return wrap;
  }

  function files(d) {
    const range = `date_from=${d.from}&date_to=${d.to}`;
    const bar = el('div', 'month-files'); bar.id = 'month-files';
    for (const [id, label, path, name] of [
      ['purchases', 'Ostuarved', `/api/v1/admin/accounting-month?month=${d.month}&format=csv`, 'ostuarved'],
      ['invoices', 'Müügiarved', `/api/v1/admin/sales?${range}&format=csv`, 'muugiarved'],
      ['vat', 'Müügi käibemaks', `/api/v1/admin/sales-report?${range}&format=csv&by=vat`, 'myyk-kaibemaks'],
    ]) bar.append(button(`${label} (CSV)`, 'secondary-btn', `month-csv-${id}`, () => download(path, `${name}-${d.month}.csv`)));
    return bar;
  }

  async function download(path, name) {
    try {
      const { data } = await call(path);
      const url = URL.createObjectURL(new Blob([data], { type: 'text/csv;charset=utf-8' }));
      const a = el('a'); a.href = url; a.download = name;
      document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(url);
      announce('CSV laaditud.');
    } catch (e) { announce(errText(e)); }
  }
  return { render };
}
