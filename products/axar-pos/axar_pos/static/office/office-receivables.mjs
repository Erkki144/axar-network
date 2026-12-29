import { officeLabel } from './office-navigation.mjs';
// AXAR ONE — office: bank-transfer invoices and the bank statement (button audit G3).
//
// A bill paid "Ülekandega" at the till becomes an invoice with a reference
// number; it is paid when a bank statement line with that reference arrives.
// Until now the invoices and the statement import existed only as an API.
// Here the manager sees what is still owed (and what is overdue), pastes or
// loads a statement and sees what each line did. Matching, partial payments
// and surpluses are decided by the server; this module only shows its answers.
// SANDBOX: there is no bank connection, the statement is imported by hand.
import { day } from '../one/dates.mjs';
import { formatEuro } from '../one/format.mjs';
import { said } from './office-words.mjs';

const INVOICE_ET = { issued: 'Tasumata', partially_paid: 'Osaliselt tasutud', paid: 'Tasutud', credited: 'Krediteeritud' };
const LINE_ET = { matched: 'Tasus arve', partial: 'Osamakse', overpaid: 'Ülemakse – vaata üle',
  unmatched: 'Ei leidnud arvet – vaata üle', duplicate: 'Juba imporditud' };
const MAX_LINES = 1000;
const PAGE_SIZE = 200;
const REASONS = ['Raha tagastatud maksjale', 'Ei ole arve makse', 'Meie enda väljaminek'];

/** "12,30" / "-12.30" / "1 234,50" -> cents; anything else -> null. */
function cents(text) {
  const m = String(text ?? '').trim().replace(/\s/g, '').replace(',', '.').match(/^([-+]?)(\d{1,9})(?:\.(\d{1,2}))?$/);
  if (!m) return null;
  const v = Number.parseInt(m[2], 10) * 100 + Number.parseInt((m[3] || '').padEnd(2, '0'), 10);
  return m[1] === '-' ? -v : v;
}

/** "31.12.2026" or "2026-12-31" -> "2026-12-31"; anything else -> null. */
function isoDate(text) {
  const t = String(text ?? '').trim();
  let m = t.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!m) { m = t.match(/^(\d{1,2})\.(\d{1,2})\.(\d{4})$/); if (m) m = [m[0], m[3], m[2].padStart(2, '0'), m[1].padStart(2, '0')]; }
  if (!m) return null;
  const d = new Date(`${m[1]}-${m[2]}-${m[3]}T12:00:00Z`);
  return Number.isNaN(d.getTime()) || d.toISOString().slice(0, 10) !== `${m[1]}-${m[2]}-${m[3]}` ? null : `${m[1]}-${m[2]}-${m[3]}`;
}

/** Statement text -> bank lines, or the first problem with its line number. A header row is skipped. */
export function parseStatement(text) {
  const rows = String(text ?? '').split(/\r?\n/).map((r) => r.trim()).filter(Boolean);
  const lines = [];
  for (const [i, row] of rows.entries()) {
    const f = row.split(row.includes(';') ? ';' : row.includes('\t') ? '\t' : ',').map((x) => x.trim().replace(/^"(.*)"$/, '$1'));
    const date = isoDate(f[1]); const amount = cents(f[2]);
    if (i === 0 && date == null && amount == null) continue;                     // column titles
    if (f.length < 3 || !f[0]) return { error: `Rida ${i + 1}: vaja on vähemalt tehingu id, kuupäev ja summa.` };
    if (f[0].length > 64) return { error: `Rida ${i + 1}: tehingu id on liiga pikk.` };
    if (date == null) return { error: `Rida ${i + 1}: kuupäev „${f[1]}“ ei sobi (PP.KK.AAAA või AAAA-KK-PP).` };
    if (amount == null || amount === 0 || Math.abs(amount) > 100_000_000) return { error: `Rida ${i + 1}: summa „${f[2]}“ ei sobi.` };
    lines.push({ bank_tx_id: f[0], booked_date: date, amount_cents: amount,
      reference: (f[3] || '').slice(0, 35), payer: (f[4] || '').slice(0, 200) });
  }
  if (!lines.length) return { error: 'Väljavõttes pole ühtegi rida.' };
  if (lines.length > MAX_LINES) return { error: `Korraga kuni ${MAX_LINES} rida.` };
  return { lines };
}

export function createReceivablesOffice({ call, el, stateBox, announce, button, field, errText, openInvoice }) {
  const st = { invoices: [], lines: [], totals: null, result: null, showPaid: false, draft: '', moreLines: false, onlyReview: false };
  const keys = new Map();   // the same choice sent again after a lost answer is the same request
  const invoicePath = () => `/api/v1/receivables/invoices?view=${st.showPaid ? 'all' : 'open'}&limit=${PAGE_SIZE}`;
  const linePath = (onlyReview = st.onlyReview) => `/api/v1/receivables/bank-transactions?view=${onlyReview ? 'review' : 'all'}&limit=${PAGE_SIZE}`;

  async function render(body) {
    const loading = el('p', 'muted-p', 'Laadin…');
    body.replaceChildren(loading);
    try {
      const [{ data: invoices }, { data: lines }, { data: totals }] = await Promise.all([
        call(invoicePath()), call(linePath()), call('/api/v1/receivables/summary')]);
      if (!body.contains(loading)) return; // a newer render or another Office tab owns the body
      st.invoices = invoices; st.lines = lines; st.totals = totals; st.moreLines = lines.length === PAGE_SIZE;
    } catch (e) {
      if (body.contains(loading)) body.replaceChildren(stateBox('error', errText(e)));
      return;
    }
    body.replaceChildren(el('div', 'section-label', officeLabel('receivables')),
      el('p', 'muted', 'Kassas „Ülekandega“ tasutud arve on laekumata, kuni pangaväljavõttes tuleb sama viitenumbriga makse. ' +
        'Osamakse jätab ülejäänu võlgu; ülemakset ega viiteta makset ei arvestata vaikselt – need jäävad üle vaatamiseks.'));
    body.append(summary(), button('Värskenda', 'secondary-btn', 'receivables-refresh', () => render(body)), invoiceList(body), importBox(body));
    if (st.result) body.append(resultBox());
    body.append(lineList(body));
  }

  function summary() {
    const t = st.totals;
    const dl = el('dl', 'shift-figures'); dl.id = 'receivables-summary';
    const add = (key, label, text) => { const w = el('div', 'fig'); w.dataset.fig = key; w.append(el('dt', null, label), el('dd', null, text)); dl.append(w); };
    add('open', 'Laekumata', `${formatEuro(t.open_cents)} (${t.open_count})`);
    add('late', 'Tähtaeg möödas', `${formatEuro(t.overdue_cents)} (${t.overdue_count})`);
    add('review', 'Pangaread üle vaadata', String(t.bank_review_count));
    return dl;
  }

  function invoiceList(body) {
    const wrap = el('div');
    const shown = st.invoices;
    const total = st.totals.open_count + (st.showPaid ? st.totals.closed_count : 0);
    if (!st.totals.open_count && !st.totals.closed_count && !shown.length) {
      wrap.append(stateBox('none', 'Ülekandega arveid pole veel.')); return wrap;
    }
    if (!shown.length) wrap.append(stateBox(total ? 'unconfirmed' : 'ok',
      total ? 'Arvete nimekiri muutus. Värskenda vaadet.' : 'Kõik ülekandega arved on tasutud.'));
    const list = el('ul', 'recon-list'); list.id = 'invoice-list';
    for (const i of shown) {
      const late = i.outstanding_cents > 0 && i.due_date < st.totals.today;
      const li = el('li', `recon-row ${i.status === 'paid' || i.status === 'credited' ? 'ok' : late ? 'fail' : 'warning'}`); li.dataset.invoice = i.invoice_no;
      const top = el('div', 'recon-top');
      top.append(el('strong', null, `${i.invoice_no} · ${i.customer_name}`),
        el('small', null, `viitenumber ${i.reference_no} · tähtaeg ${day(i.due_date)}${late ? ' – möödas' : ''} · ${INVOICE_ET[i.status] || i.status}`));
      const dl = el('dl', 'shift-figures');
      for (const [k, label, v] of [['amount', 'Summa', i.amount_cents], ['paid', 'Laekunud', i.paid_cents],
        ...(i.credited_cents ? [['credited', 'Krediteeritud', i.credited_cents]] : []), ['due', 'Võlgu', i.outstanding_cents]]) {
        const w = el('div', 'fig'); w.dataset.fig = k; w.append(el('dt', null, label), el('dd', null, formatEuro(v))); dl.append(w);
      }
      li.append(top, dl, button('Ava arve', 'secondary-btn', null, () => openInvoice(String(i.reference_no))));
      list.append(li);
    }
    if (shown.length) wrap.append(list);
    if (shown.length && shown.length < total) {
      wrap.append(el('p', 'muted', `Kuvatud ${shown.length} / ${total} arvet`));
      const failed = el('div');
      const more = button('Näita vanemaid arveid', 'secondary-btn', 'invoice-more', async () => {
        more.disabled = true; failed.replaceChildren();
        try {
          const { data } = await call(`${invoicePath()}&before=${shown.at(-1).invoice_no}`);
          if (!body.contains(wrap)) return;
          if (!data.length) { await render(body); return; }
          st.invoices = [...shown, ...data];
          wrap.replaceWith(invoiceList(body));
        } catch (e) { if (body.contains(wrap)) { failed.replaceChildren(stateBox('error', errText(e))); more.disabled = false; } }
      });
      wrap.append(more, failed);
    }
    const paid = st.totals.closed_count;
    if (paid || st.showPaid) wrap.append(button(st.showPaid ? 'Peida tasutud arved' : `Näita ka tasutud arveid (${paid})`, 'secondary-btn', 'invoice-show-paid',
      () => { st.showPaid = !st.showPaid; render(body); }));
    return wrap;
  }

  function importBox(body) {
    const box = el('details', 'staff-create'); box.id = 'bank-import';
    box.open = true;                                   // the tab's main action: never hidden behind a click
    box.append(el('summary', null, 'Impordi pangaväljavõte'));
    const text = el('textarea'); text.id = 'bank-statement'; text.rows = 6; text.value = st.draft;
    text.placeholder = 'tehingu id; kuupäev; summa; viitenumber; maksja\nTX-1001; 11.12.2026; 85,00; 1234561; OÜ Klient';
    text.addEventListener('input', () => { st.draft = text.value; });
    const file = el('input'); file.type = 'file'; file.id = 'bank-statement-file'; file.accept = '.csv,.txt,text/csv,text/plain';
    file.addEventListener('change', async () => {
      const f = file.files?.[0]; if (!f) return;
      if (f.size > 1_000_000) { msg.replaceChildren(stateBox('error', 'Fail on liiga suur (kuni 1 MB).')); return; }
      text.value = await f.text(); st.draft = text.value; msg.replaceChildren();
    });
    const msg = el('div'); msg.setAttribute('role', 'status'); msg.id = 'bank-import-msg';
    const go = button('Impordi', 'primary-btn', 'bank-import-save', async () => {
      const parsed = parseStatement(text.value);
      if (parsed.error) { msg.replaceChildren(stateBox('error', parsed.error)); return; }
      go.disabled = true;
      try {
        const { data } = await call('/api/v1/receivables/bank-import', { method: 'POST', body: { lines: parsed.lines } });
        st.result = data; st.draft = '';
        announce(`Väljavõte imporditud: ${data.length} rida.`);
        await render(body);
      } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); go.disabled = false; }
    });
    box.append(el('p', 'muted', 'Liivakast: päris pangaühendust pole. Kleebi väljavõte või laadi CSV-fail – üks makse reale, ' +
      'väljad semikooloniga: tehingu id; kuupäev; summa; viitenumber; maksja. Sama tehingut ei arvestata kaks korda.'),
    field('Väljavõte', text), field('või fail', file), go, msg);
    return box;
  }

  function resultBox() {
    const count = (s) => st.result.filter((r) => r.status === s).length;
    const parts = Object.keys(LINE_ET).map((s) => [s, count(s)]).filter(([, n]) => n).map(([s, n]) => `${LINE_ET[s].split(' – ')[0].toLowerCase()} ${n}`);
    const review = count('overpaid') + count('unmatched');
    const box = stateBox(review ? 'unconfirmed' : 'ok', `Imporditud ${st.result.length} rida: ${parts.join(', ')}.` +
      (review ? ' Üle vaadata: vt allpool.' : ''));
    box.id = 'bank-import-result';
    return box;
  }

  // A bank line nobody's invoice took: put its money on an invoice, or say why there is none (F106).
  function decide(body, line, li, opener) {
    const box = el('div', 'staff-create'); box.dataset.decide = line.bank_tx_id;
    const msg = el('div'); msg.setAttribute('role', 'status');
    const left = line.unallocated_cents;
    let busy = false;
    const send = async (choice, done) => {
      if (busy) return;
      busy = true; msg.replaceChildren();
      const what = { version: line.version, ...choice };
      const id = JSON.stringify([line.id, what]);
      if (!keys.has(id)) keys.set(id, crypto.randomUUID());
      try {
        await call(`/api/v1/receivables/bank-transactions/${line.id}/decisions`, { method: 'POST',
          headers: { 'Idempotency-Key': keys.get(id) }, body: what });
        announce(done);
        if (body.contains(box)) await render(body);
      } catch (e) {
        busy = false;
        if (body.contains(box)) msg.replaceChildren(stateBox('error', said(e) || errText(e)));
      }
    };
    if (left > 0) {
      const list = el('ul', 'recon-list');
      const find = el('input'); find.type = 'search'; find.maxLength = 100; find.placeholder = 'arve number, viitenumber või klient';
      let asked = 0; let timer = 0;
      const load = async () => {
        const mine = ++asked;                          // only the newest question may fill the list
        try {
          const { data } = await call(`/api/v1/receivables/bank-transactions/${line.id}/invoices?q=${encodeURIComponent(find.value.trim())}`);
          if (mine !== asked) return;
          list.replaceChildren(...data.map((i) => {
            const fits = Math.min(left, i.outstanding_cents);
            const row = el('li', 'recon-row'); row.dataset.candidate = i.invoice_no;
            const top = el('div', 'recon-top');
            top.append(el('strong', null, `${i.invoice_no} · ${i.customer_name}`),
              el('small', null, `võlgu ${formatEuro(i.outstanding_cents)} · tähtaeg ${day(i.due_date)}` +
                (left > fits ? ` · pangareale jääb üle ${formatEuro(left - fits)}` : '') +
                (i.outstanding_cents > fits ? ` · arvel jääb võlgu ${formatEuro(i.outstanding_cents - fits)}` : '')));
            row.append(top, button(`Kanna ${formatEuro(fits)} arvele ${i.invoice_no}`, 'secondary-btn', null,
              () => send({ invoice_id: i.id, amount_cents: fits }, `${formatEuro(fits)} kantud arvele ${i.invoice_no}.`)));
            return row;
          }));
          if (mine === 1) li.scrollIntoView({ block: 'nearest' });       // the invoices make the form longer than the window
          if (!data.length) list.append(el('li', 'muted', find.value.trim() ? 'Sellist tasumata arvet ei leitud.' : 'Tasumata arveid ei ole.'));
        } catch (e) { if (mine === asked) list.replaceChildren(el('li', null, said(e) || errText(e))); }
      };
      find.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(load, 250); });
      box.append(el('p', 'muted', `Arvele kandmata ${formatEuro(left)}. Kõige tõenäolisem arve on esimene.`), field('Otsi tasumata arvet', find), list);
      load();
    }
    const why = el('input'); why.maxLength = 200; why.placeholder = 'miks seda arvele ei kanta';
    const close = () => {
      if (why.value.trim().length < 3) { msg.replaceChildren(stateBox('error', 'Kirjuta põhjus.')); why.focus(); return; }
      send({ note: why.value.trim() }, 'Pangarida on üle vaadatud.');
    };
    const quick = el('div', 'recon-top');
    for (const r of REASONS) quick.append(button(r, 'secondary-btn', null, () => { why.value = r; why.focus(); }));
    why.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); close(); } });
    box.append(el('p', 'muted', 'Kui raha ei ole ühegi arve eest, märgi rida üle vaadatuks. See ei liiguta raha.'),
      quick, field('Põhjus', why), button('Märgi üle vaadatuks', 'secondary-btn', null, close), msg);
    opener.hidden = true;
    li.append(box);
    box.querySelector('input').focus();
  }

  function lineList(body) {
    const wrap = el('div');
    const list = el('ul', 'recon-list'); list.id = 'bank-line-list';
    // Replacement can detach the old rows and a just-opened decision.
    // Keep filters/paging independent, but never act on disappearing rows.
    let pending = 0;
    const restore = new Set();
    function lockRows() {
      pending++;
      list.inert = true;
      list.setAttribute('aria-busy', 'true');
      for (const control of list.querySelectorAll('button,input,textarea,select')) {
        if (!control.disabled) { restore.add(control); control.disabled = true; }
      }
      return () => {
        if (--pending) return;
        for (const control of restore) if (list.contains(control)) control.disabled = false;
        restore.clear(); list.inert = false; list.removeAttribute('aria-busy');
      };
    }
    wrap.append(el('div', 'section-label', 'Pangaread'));
    if (!st.lines.length && !st.onlyReview) { wrap.append(stateBox('none', 'Ühtegi pangarida pole veel imporditud.')); return wrap; }
    if (st.totals.bank_review_count || st.onlyReview) {
      // The count covers every line ever imported, so the lines behind it are one press away, however old.
      const said = el('div');
      const only = button(st.onlyReview ? 'Näita kõiki pangaridu' : `Näita ainult üle vaadatavaid (${st.totals.bank_review_count})`,
        'secondary-btn', 'bank-line-review', async () => {
          only.disabled = true; said.replaceChildren();
          const releaseRows = lockRows();
          const next = !st.onlyReview;                 // takes effect with its own list, never before it
          try {
            const { data } = await call(linePath(next));
            if (!body.contains(wrap)) return;
            st.onlyReview = next; st.lines = data; st.moreLines = data.length === PAGE_SIZE;
            wrap.replaceWith(lineList(body));
          } catch (e) {
            if (!body.contains(wrap)) return;
            said.replaceChildren(stateBox('error', errText(e))); only.disabled = false;
          } finally { releaseRows(); }
        });
      wrap.append(only, said);
    }
    for (const l of st.lines) {
      const review = l.needs_review;
      const li = el('li', `recon-row ${review ? 'fail' : 'ok'}`); li.dataset.bankTx = l.bank_tx_id; li.dataset.status = l.status;
      const top = el('div', 'recon-top');
      top.append(el('strong', null, `${formatEuro(l.amount_cents)} · ${l.payer || 'maksja teadmata'}`),
        el('small', null, `${day(l.booked_date)} · ${l.bank_tx_id} · viide ${l.reference || '—'} · ${review ? LINE_ET[l.status] : (LINE_ET[l.status] || l.status).split(' – ')[0]}` +
          (l.invoice_no ? ` · arve ${l.invoice_no}` : '') +
          (l.unallocated_cents && l.amount_cents > 0 ? ` · arvele mitte kantud ${formatEuro(l.unallocated_cents)}` : '')));
      li.append(top);
      for (const d of l.decisions) {
        li.append(el('p', 'muted', d.kind === 'invoice' ? `${formatEuro(d.amount_cents)} kantud arvele ${d.invoice_no} · ${day(d.created_at)}`
          : `Üle vaadatud: ${d.note} · ${day(d.created_at)}`));
      }
      if (review) { const open = button('Lahenda', 'secondary-btn', null, () => { decide(body, l, li, open); li.scrollIntoView({ block: 'nearest' }); }); li.append(open); }
      list.append(li);
    }
    if (st.onlyReview && !st.lines.length) wrap.append(stateBox('ok', 'Kõik pangaread on üle vaadatud.'));
    wrap.append(list);
    if (st.moreLines) {
      const failed = el('div');
      const more = button('Näita vanemaid pangaridu', 'secondary-btn', 'bank-line-more', async () => {
        more.disabled = true; failed.replaceChildren();
        const releaseRows = lockRows();
        try {
          const { data } = await call(`${linePath()}&before=${st.lines.at(-1).id}`);
          if (!body.contains(wrap)) return;
          st.lines = [...st.lines, ...data]; st.moreLines = data.length === PAGE_SIZE;
          wrap.replaceWith(lineList(body));
        } catch (e) { if (body.contains(wrap)) { failed.replaceChildren(stateBox('error', errText(e))); more.disabled = false; } }
        finally { releaseRows(); }
      });
      wrap.append(more, failed);
    }
    return wrap;
  }

  return { render };
}
