// AXAR ONE — office: invoice log and invoice numbering (office sales screens).
//
// Every till sale is an immutable invoice: it carries the tenant-wide number
// (receipt_no), the gap-free per-register number and, when the register has a
// prefix, the printed label (e.g. K1-000123). A refund is a separate credit
// note (kreeditarve) that references the original invoice; a bill paid by bank
// transfer also carries a customer invoice number and reference number.
//
// This screen is read-only for invoices: the server decides scope (a location
// manager sees only their own places), status and totals. The only writes are
// the per-register series settings (prefix + next number, audited by the
// server) and the journal check, which recomputes the hash-chained log.
import { saveCsv } from './csv-file.mjs';
import { printPart } from './print.mjs';
import { day, today as localDay, when as stamp } from '../one/dates.mjs';
import { formatEuro } from '../one/format.mjs';

const STATUS = {
  paid: ['Kehtiv', 'ok'],
  partially_refunded: ['Osaliselt tagastatud', 'warning'],
  refunded: ['Täielikult tagastatud', 'fail'],
};
const PAYMENT_ET = { cash: 'Sularaha', card: 'Kaart', mixed: 'Segamakse', transfer: 'Ülekanne' };
const INV_ET = { issued: 'Tasumata', partially_paid: 'Osaliselt tasutud', paid: 'Tasutud', credited: 'Krediteeritud' };
const STOCK_KIND_ET = {
  sale_consumption: 'Müük', refund_restock: 'Tagastus lattu', refund_late_cost: 'Tagastuse hinnavahe',
};
const STOCK_UOM_ET = { kg: 'kg', l: 'l', pcs: 'tk' };
const stockQuantity = new Intl.NumberFormat('et-EE', { maximumFractionDigits: 6 });
const PREFIX_RE = /^[A-Z0-9]{1,8}$/;

export function createInvoicesOffice({ call, el, stateBox, announce, button, field, errText }) {
  const st = {
    from: null, to: null, receipt: '', location: '', register: '', method: '', status: '', limit: 200,
    places: null, buildings: [], series: {}, data: null, expanded: null,
    seriesEdit: null, seriesMsg: null, journal: {}, busy: false,
  };
  const shift = (iso, days) => { const d = new Date(`${iso}T12:00:00Z`); d.setUTCDate(d.getUTCDate() + days); return d.toISOString().slice(0, 10); };
  const pct = (bp) => `${(bp / 100).toLocaleString('et-EE')} %`;

  let renderGeneration = 0;

  function flatRegisters(places = st.places) {
    return (places || []).flatMap((p) => (p.registers || []).map((r) => ({ ...r, place: p })));
  }

  /** The chosen place, or every place of the chosen building ('b' and its number). Nothing chosen: all. */
  const inChosen = (place) => !st.location || (st.location.startsWith('b')
    ? st.buildings.some((b) => `b${b.id}` === st.location && b.location_ids.includes(place.id))
    : String(place.id) === st.location);

  function query(extra = {}) {
    const p = new URLSearchParams();
    if (st.receipt) p.set('receipt', st.receipt);
    else { p.set('date_from', st.from); p.set('date_to', st.to); }
    if (st.location.startsWith('b')) p.set('building_id', st.location.slice(1));
    else if (st.location) p.set('location_id', st.location);
    if (st.register) p.set('register_id', st.register);
    if (st.method) p.set('payment_method', st.method);
    if (st.status) p.set('status', st.status);
    if (st.limit !== 200) p.set('limit', String(st.limit));
    for (const [k, v] of Object.entries(extra)) p.set(k, v);
    return p.toString();
  }

  async function render(body, openUnique = false) {
    if (!body.isConnected) return;
    const generation = ++renderGeneration;
    const current = () => generation === renderGeneration && body.isConnected;
    st.from = st.from || localDay(); st.to = st.to || st.from;
    let placesLoaded = false;
    body.replaceChildren(el('p', 'muted-p', 'Laadin…'));
    try {
      const { data: places } = await call('/api/v1/admin/locations?include_series=true');
      if (!current()) return;
      st.places = places.locations; st.buildings = places.buildings;
      if (st.location.startsWith('b') && !st.buildings.some((b) => `b${b.id}` === st.location)) st.location = '';   // the building is empty by now
      const chosen = flatRegisters().find((x) => String(x.id) === st.register);
      if (chosen && !inChosen(chosen.place)) st.register = '';                                                  // its place left the building
      placesLoaded = true;
      const sales = await call(`/api/v1/admin/sales?${query()}`);
      if (!current()) return;
      st.data = sales.data;
      const regs = flatRegisters();
      if (regs.some((r) => !r.series)) throw new Error('Kassade numbriseeriaid ei saanud laadida.');
      st.series = Object.fromEntries(regs.map((r) => [r.id, r.series]));
      if (openUnique === true && st.receipt && st.data.total === 1 && st.data.sales.length === 1) {
        st.expanded = st.data.sales[0].id;
      }
    } catch (e) {
      if (!current()) return;
      // Do not trap the operator on an error screen or present old totals as current.
      body.replaceChildren(el('div', 'section-label', 'Müügiarved'), tools(body, placesLoaded, false));
      body.append(stateBox('error', errText(e)),
        button('Proovi uuesti', 'primary-btn', 'invoices-retry', () => render(body)));
      return;
    }
    const d = st.data;
    body.replaceChildren(
      el('div', 'section-label', 'Müügiarved'),
      el('p', 'muted', 'Kõik kassaarved ühes logis: arve number, kassa, kassapidaja, makseviis, käibemaks, ' +
        'olek ja kreeditarved. Arvet ei muudeta – tagastus on uus kreeditarve, mis viitab algsele arvele.'),
      tools(body),
      summary(d),
    );
    if (st.receipt) body.append(el('p', 'muted', `Otsin kõigist päevadest numbri „${st.receipt}“ järgi.`));
    if (!d.sales.length) {
      body.append(stateBox('none', st.receipt ? `Arvet „${st.receipt}“ ei leitud.`
        : (st.from === st.to ? `${day(st.from)}: arveid pole.` : `${day(st.from)}–${day(st.to)}: arveid pole.`)));
    } else {
      body.append(invoiceList());
      if (d.has_more && st.limit < 500) {
        body.append(button('Näita rohkem', 'secondary-btn', 'invoices-more', () => {
          st.limit = Math.min(st.limit + 200, 500); render(body);
        }));
      } else if (d.has_more) {
        body.append(el('p', 'muted', 'Kuvatakse esimesed 500 arvet – kitsenda perioodi või laadi CSV.'));
      }
    }
    const others = otherCreditNotes();
    if (others) body.append(others);
    body.append(seriesSection(body));
  }

  /** Days, number and filters stand on as few rows as the screen allows. */
  function tools(body, filters = true, canExport = true) {
    const box = el('div', 'inv-tools'); box.append(dateRow(body), searchRow(body));
    if (filters) box.append(filterRow(body, canExport));
    return box;
  }

  function dateRow(body) {
    const from = el('input'); from.type = 'date'; from.id = 'invoices-from'; from.value = st.from;
    const to = el('input'); to.type = 'date'; to.id = 'invoices-to'; to.value = st.to;
    const set = (f, t) => { st.from = f; st.to = t; st.receipt = ''; st.expanded = null; st.limit = 200; render(body); };
    from.addEventListener('change', () => set(from.value, to.value < from.value ? from.value : to.value));
    to.addEventListener('change', () => set(from.value > to.value ? to.value : from.value, to.value));
    const today = localDay();
    const row = el('div', 'day-nav');
    row.append(field('Alates', from), field('Kuni', to),
      button('Täna', 'secondary-btn', 'invoices-today', () => set(today, today)),
      button('Eile', 'secondary-btn', 'invoices-yesterday', () => set(shift(today, -1), shift(today, -1))),
      button('7 päeva', 'secondary-btn', 'invoices-week', () => set(shift(today, -6), today)),
      button('See kuu', 'secondary-btn', 'invoices-month', () => set(`${today.slice(0, 8)}01`, today)));
    return row;
  }

  function searchRow(body) {
    const form = el('form', 'day-nav');
    const input = el('input'); input.id = 'invoices-search'; input.type = 'search'; input.maxLength = 32;
    input.placeholder = 'nt 123, K1-000123 või ülekandearve nr'; input.value = st.receipt;
    input.setAttribute('aria-label', 'Arve number');
    const go = el('button', 'secondary-btn', 'Otsi'); go.type = 'submit'; go.id = 'invoices-search-go';
    form.append(field('Arve number', input), go);
    if (st.receipt) {
      const clear = button('Tühista otsing', 'secondary-btn', 'invoices-search-clear', () => {
        st.receipt = ''; st.expanded = null; st.limit = 200; render(body);
      });
      clear.type = 'button'; form.append(clear);
    }
    form.addEventListener('submit', (ev) => {
      ev.preventDefault();
      st.receipt = input.value.trim().replace(/^#/, '');
      st.expanded = null; st.limit = 200;
      render(body, true);
    });
    return form;
  }

  function filterRow(body, canExport = true) {
    const regs = flatRegisters();
    const locSel = el('select'); locSel.id = 'invoices-location';
    locSel.append(new Option('Kõik müügikohad', ''));
    const places = st.places.map((p) => new Option(p.name, String(p.id)));
    const group = (label, options) => { const g = el('optgroup'); g.label = label; g.append(...options); return g; };
    locSel.append(...(st.buildings.length
      ? [group('Hoone kõik kohad koos', st.buildings.map((b) => new Option(b.name, `b${b.id}`))), group('Müügikohad', places)] : places));
    locSel.value = st.location;
    locSel.addEventListener('change', () => {
      st.location = locSel.value;
      const r = regs.find((x) => String(x.id) === st.register);
      if (r && !inChosen(r.place)) st.register = '';
      st.expanded = null; st.limit = 200; render(body);
    });
    const regSel = el('select'); regSel.id = 'invoices-register';
    regSel.append(new Option('Kõik kassad', ''));
    for (const r of regs.filter((r) => inChosen(r.place))) {
      regSel.append(new Option(`${r.place.code} · ${r.name}${r.active ? '' : ' (väljas)'}`, String(r.id)));
    }
    regSel.value = st.register;
    regSel.addEventListener('change', () => { st.register = regSel.value; st.expanded = null; st.limit = 200; render(body); });
    const methodSel = el('select'); methodSel.id = 'invoices-method';
    methodSel.append(new Option('Kõik makseviisid', ''));
    for (const [k, label] of Object.entries(PAYMENT_ET)) methodSel.append(new Option(label, k));
    methodSel.value = st.method;
    methodSel.addEventListener('change', () => { st.method = methodSel.value; st.expanded = null; st.limit = 200; render(body); });
    const statusSel = el('select'); statusSel.id = 'invoices-status';
    statusSel.append(new Option('Kõik olekud', ''));
    for (const [k, [label]] of Object.entries(STATUS)) statusSel.append(new Option(label, k));
    statusSel.value = st.status;
    statusSel.addEventListener('change', () => { st.status = statusSel.value; st.expanded = null; st.limit = 200; render(body); });
    const csv = button('Laadi CSV', 'secondary-btn', 'invoices-csv', async () => {
      try {
        const name = st.receipt ? 'arved-otsing.csv' : `arved-${st.from}-${st.to}.csv`;
        saveCsv(await call(`/api/v1/admin/sales?${query({ format: 'csv' })}`), name, announce,
          'CSV laaditud. See ei kinnita raamatupidamise vastuvõttu.');
      } catch (e) {
        announce(e.status === 413 ? 'CSV jaoks on liiga palju arveid. Kitsenda perioodi või filtreid.' : errText(e));
      }
    });
    const row = el('div', 'day-nav');
    row.append(field(st.buildings.length ? 'Hoone või müügikoht' : 'Müügikoht', locSel), field('Kassa', regSel), field('Makseviis', methodSel),
      field('Olek', statusSel));
    if (canExport) row.append(csv);
    if (st.location || st.register || st.method || st.status || st.receipt ||
        st.from !== localDay() || st.to !== localDay()) {
      row.append(button('Tühjenda filtrid', 'secondary-btn', 'invoices-reset', () => {
        st.from = localDay(); st.to = st.from; st.receipt = ''; st.location = ''; st.register = '';
        st.method = ''; st.status = ''; st.expanded = null; st.limit = 200;
        render(body);
      }));
    }
    return row;
  }

  function summary(d) {
    const t = d.totals;
    const dl = el('dl', 'shift-figures'); dl.id = 'invoices-summary';
    const add = (key, label, text) => { const w = el('div', 'fig'); w.dataset.fig = key;
      w.append(el('dt', null, label), el('dd', null, text)); dl.append(w); };
    add('count', 'Arveid', String(t.count));
    add('total', 'Müük', formatEuro(t.total_cents));
    add('vat', 'Käibemaks', formatEuro(t.vat_cents));
    add('refunded', 'Tagastatud', `${formatEuro(t.refunded_cents)} (${t.refund_count})`);
    return dl;
  }

  function invoiceList() {
    const list = el('ul', 'recon-list'); list.id = 'invoice-log';
    for (const x of st.data.sales) list.append(invoiceRow(x));
    return list;
  }

  /** Credit notes of the period whose invoice is not in the list (F76): they are in "Tagastatud" above. */
  function otherCreditNotes() {
    const listed = new Set(st.data.sales.map((x) => x.id));
    const notes = st.data.credit_notes.filter((r) => !listed.has(r.original.sale_id));
    if (!notes.length) return null;
    const box = el('section'); box.id = 'invoice-other-credits';
    box.append(el('div', 'section-label', 'Kreeditarved arvetele, mida selles loendis pole'));
    const list = el('ul', 'recon-list');
    for (const r of notes) {
      const li = el('li', 'recon-row warning'); li.dataset.refund = String(r.refund_no);
      const top = el('div', 'recon-top');
      top.append(el('strong', null, `Kreeditarve nr ${r.refund_label || r.refund_no}`), el('small', null,
        [stamp(r.created_at), formatEuro(r.total_cents), PAYMENT_ET[r.payment_method] || r.payment_method,
          `kassa ${r.register.name}`, `arve ${r.original.receipt_label || `#${r.original.receipt_no}`} (${day(r.original.business_date)})`,
          `põhjus: ${r.reason}`].join(' · ')));
      li.append(top); list.append(li);
    }
    box.append(list);
    return box;
  }

  function invoiceRow(x) {
    const [statusText, statusCls] = STATUS[x.status] || [x.status, 'warning'];
    const li = el('li', `recon-row ${statusCls}`); li.dataset.sale = x.id; li.dataset.receipt = String(x.receipt_no);
    const top = el('div', 'recon-top');
    const number = x.receipt_label ? `Arve ${x.receipt_label}` : `Arve #${x.receipt_no}`;
    top.append(el('strong', null, number), el('span', `recon-badge ${statusCls}`, statusText),
      el('small', null, `${stamp(x.created_at)} · üldnumber #${x.receipt_no} · ${x.location.name} · ` +
        `${x.register.name} · ${x.cashier_name} · ${PAYMENT_ET[x.payment_method] || x.payment_method}`));
    li.append(top);
    const sums = el('dl', 'shift-figures');
    const add = (key, label, value, extra = '') => { const w = el('div', 'fig'); w.dataset.fig = key;
      w.append(el('dt', null, label), el('dd', null, `${formatEuro(value)}${extra}`)); sums.append(w); };
    add('total', 'Kokku', x.total_cents);
    add('net', 'Neto', x.net_cents);
    add('vat', 'Käibemaks', x.vat_cents);
    if (x.refunds.length) add('refunded', 'Tagastatud', x.refunded_cents, ` (${x.refunds.length})`);
    li.append(sums);
    for (const inv of x.customer_invoices) {
      li.append(el('p', 'muted', `Ülekandearve nr ${inv.invoice_no} · viitenumber ${inv.reference_no} · ` +
        `${inv.customer_name} · ${INV_ET[inv.status] || inv.status} · võlgu ${formatEuro(inv.outstanding_cents)} · ` +
        `tähtaeg ${day(inv.due_date)}`));
    }
    const open = st.expanded === x.id;
    if (open) li.append(button('Prindi arve', 'secondary-btn', `invoice-print-${x.receipt_no}`, () => printPart(li, number)));
    li.append(button(open ? 'Peida detailid' : 'Ava arve', 'secondary-btn', `invoice-open-${x.receipt_no}`, () => {
      st.expanded = open ? null : x.id;
      const list = li.parentElement;
      for (const row of list.querySelectorAll(':scope > li')) {
        if (row === li || row.querySelector('.invoice-detail')) {
          const item = st.data.sales.find((sale) => String(sale.id) === row.dataset.sale);
          if (item) row.replaceWith(invoiceRow(item));
        }
      }
      document.getElementById(`invoice-open-${x.receipt_no}`)?.focus({ preventScroll: true });
    }));
    if (open) li.append(detail(x));
    return li;
  }

  function detail(x) {
    const box = el('div', 'invoice-detail'); box.dataset.detail = x.id;
    const lines = el('ul', 'trace-list');
    for (const ln of x.lines) {
      lines.append(el('li', null, `${ln.quantity} × ${ln.name} · ${formatEuro(ln.unit_price_cents)} / tk · ` +
        `${formatEuro(ln.gross_cents)} (KM ${pct(ln.vat_rate_bp)}, ${formatEuro(ln.vat_cents)})`));
    }
    box.append(el('div', 'section-label', 'Read'), lines);
    if (x.refunds.length) {
      box.append(el('div', 'section-label', 'Kreeditarved (tagastused)'));
      const rl = el('ul', 'recon-list'); rl.id = `invoice-refunds-${x.receipt_no}`;
      for (const r of x.refunds) {
        const li = el('li', 'recon-row warning'); li.dataset.refund = String(r.refund_no);
        const parts = [`Kreeditarve nr ${r.refund_label || r.refund_no}`, stamp(r.created_at), formatEuro(r.total_cents),
          PAYMENT_ET[r.payment_method] || r.payment_method, `kassa ${r.register.name}`,
          `põhjus: ${r.reason}`, `kinnitas ${r.approved_by_name}`];
        const top = el('div', 'recon-top');
        top.append(el('strong', null, `Kreeditarve nr ${r.refund_label || r.refund_no}`), el('small', null, parts.slice(1).join(' · ')));
        li.append(top); rl.append(li);
      }
      box.append(rl);
    }
    const pre = el('pre', 'recon-detail'); pre.id = `invoice-receipt-${x.receipt_no}`;
    pre.hidden = true;
    const btn = button('Näita tšekki', 'secondary-btn', `invoice-receipt-btn-${x.receipt_no}`, async () => {
      if (!pre.hidden && !pre.dataset.failed) {
        pre.hidden = true; btn.textContent = 'Näita tšekki'; btn.setAttribute('aria-expanded', 'false'); return;
      }
      pre.hidden = false; delete pre.dataset.failed;
      btn.setAttribute('aria-expanded', 'true'); btn.textContent = 'Peida tšekk';
      if (pre.dataset.ready) return;
      btn.disabled = true; pre.textContent = 'Laadin…';
      try {
        pre.textContent = (await call(`/api/v1/sales/${x.id}/receipt.txt`)).data;
        pre.dataset.ready = '1';
      } catch (e) {
        pre.textContent = `Tšekki ei saanud laadida: ${errText(e)}`; pre.dataset.failed = '1';
        btn.textContent = 'Proovi uuesti';
      } finally { btn.disabled = false; }
    });
    btn.setAttribute('aria-controls', pre.id); btn.setAttribute('aria-expanded', 'false');
    box.append(btn, pre, stockDetail(x));
    return box;
  }

  function stockDetail(sale) {
    const wrap = el('div', 'invoice-stock');
    const panel = el('div'); panel.id = `invoice-stock-${sale.receipt_no}`; panel.hidden = true;
    const PENDING_MS = 1000, PENDING_TRIES = 30;
    let seq = 0;
    const toggle = button('Näita laokandeid', 'secondary-btn', `invoice-stock-btn-${sale.receipt_no}`, async () => {
      if (!panel.hidden && panel.dataset.ready) {
        panel.hidden = true;
        delete panel.dataset.ready;
        toggle.setAttribute('aria-expanded', 'false');
        toggle.textContent = 'Näita laokandeid';
        return;
      }
      panel.hidden = false;
      toggle.disabled = true;
      toggle.setAttribute('aria-expanded', 'true');
      panel.replaceChildren(el('p', 'muted', 'Laadin laokandeid…'));
      await load(PENDING_TRIES);
    });
    // The workers finish about a second after the sale: an open panel that says
    // "ootel" asks again by itself (F60), for a limited time, then the button stays.
    async function load(tries, quiet = false) {
      const mine = ++seq;
      try {
        const { data } = await call(`/api/v1/admin/trace/sales/${encodeURIComponent(sale.id)}`);
        if (mine !== seq) return;
        panel.replaceChildren();
        const moves = data.stock_movements;
        if (!moves.length) {
          const verifiedZero = data.stock_cost_evidence?.length &&
            data.stock_cost_evidence.every(e => e.status === 'verified_movements' && e.cogs_cents === 0);
          panel.append(el('p', 'muted', verifiedZero
            ? 'Laokandeid ei olnud vaja.' : 'Selle arve laokandeid pole veel registris näha.'));
        } else {
          const list = el('ul', 'trace-list');
          for (const m of moves) {
            const qty = `${stockQuantity.format(m.qty_micro / 1_000_000)} ${STOCK_UOM_ET[m.uom] || 'ühikut'}`;
            const name = m.item_name || `Kaup #${m.item_id}`;
            const warehouse = m.warehouse_name || `Ladu #${m.warehouse_id}`;
            const source = m.kind === 'sale_consumption'
              ? (Number.isInteger(m.sale_line_no) && Number.isInteger(m.recipe_component_no)
                ? `Müügirida ${m.sale_line_no} · ${m.recipe_component_no === 0 ? 'otseladukaup' : `koostisosa ${m.recipe_component_no}`} · `
                : 'Algne müügirida vajab kontrolli · ')
              : '';
            list.append(el('li', null, `${source}${STOCK_KIND_ET[m.kind] || m.kind} · ${name} · ${warehouse} · ${qty} · ` +
              `laoväärtuse muutus ${formatEuro(m.value_cents)} · müüdud kauba kulu ${formatEuro(m.cogs_cents)}`));
          }
          panel.append(list);
        }
        if (data.stock_cost_evidence?.length) {
          const proof = el('div', 'invoice-stock-proof');
          proof.append(el('div', 'section-label', 'Kaubakulu kontroll'));
          for (const e of data.stock_cost_evidence) {
            const kind = e.type === 'pos.sale.completed' ? 'Müük' : 'Tagastus';
            const label = e.status === 'verified_movements'
              ? `Kontrollitud laokanded: ${formatEuro(e.cogs_cents)}`
              : e.status === 'pending' ? 'Laotöötlus ootel' : 'Kaubakulu vajab kontrolli';
            proof.append(el('p', null, `${kind} · ${label}`));
          }
          proof.append(el('p', 'muted', 'Laokannete kontroll, mitte raamatupidamise vastuvõtukinnitus.'));
          panel.append(proof);
        }
        if (data.late_cost?.shares.length) panel.append(lateCostDetail(data.late_cost));
        // An empty but proven stock plan is final; pending/held data can be refreshed.
        const checked = data.stock_cost_evidence?.length &&
          data.stock_cost_evidence.every(e => e.status === 'verified_movements');
        if (checked) panel.dataset.ready = '1';
        toggle.textContent = checked ? 'Peida laokanded' : 'Värskenda laokandeid';
        if (data.stock_cost_evidence?.some(e => e.status === 'pending')) again(tries - 1);
      } catch (e) {
        if (mine !== seq) return;
        if (quiet) { again(tries - 1); return; }   // keep what is on the screen
        panel.replaceChildren(stateBox('error', e.status === 403
          ? 'Laokannete vaatamiseks on vaja ettevõtteülest kontoriõigust.' : errText(e)));
        toggle.textContent = 'Proovi uuesti';
      } finally { if (mine === seq) toggle.disabled = false; }
    }
    function again(tries) {
      const mine = seq;
      if (tries > 0) setTimeout(() => { if (mine === seq && panel.isConnected && !panel.hidden) load(tries, true); }, PENDING_MS);
    }
    toggle.setAttribute('aria-controls', panel.id);
    toggle.setAttribute('aria-expanded', 'false');
    wrap.append(toggle, panel);
    return wrap;
  }

  function lateCostDetail(cost) {
    const box = el('section', 'invoice-late-cost');
    box.setAttribute('aria-label', 'Omahinna muutused');
    box.append(el('div', 'section-label', 'Omahinna muutused'),
      el('p', 'muted', 'Seis pärast kõiki seotud kandeid. Algset müüki ega suletud päeva aruannet ei muudeta.'),
      el('p', null, `Algne kaubakulu ${formatEuro(cost.original_cogs_cents)} · ` +
        `Hilisem ostuhinna vahe ${formatEuro(cost.invoice_delta_cents)} · ` +
        `Tagastuste mõju ${formatEuro(cost.refund_cogs_cents)} · ` +
        `Kaubakulu praegu ${formatEuro(cost.current_cogs_cents)}`));
    const list = el('ul', 'trace-list');
    for (const share of cost.shares) {
      const title = share.refund_id ? 'Tagastusega tühistatud hinnavahe' : 'Selle müügi osa hinnavahest';
      const text = `${stamp(share.posted_at)} · Ostuarve ${share.document_no}` +
        (share.supplier_name ? ` (${share.supplier_name})` : '') +
        ` · ${share.item_name || 'Kaup #' + share.item_id} · ${title}: ${formatEuro(share.amount_cents)}`;
      const row = el('li', null, text);
      row.dataset.document = share.document_id;
      row.dataset.kind = share.refund_id ? 'refund' : 'invoice';
      list.append(row);
    }
    box.append(list);
    return box;
  }

  function seriesSection(body) {
    const wrap = el('section'); wrap.id = 'invoice-series';
    wrap.append(el('div', 'section-label', 'Arve numbrid kassade kaupa'),
      el('p', 'muted', 'Iga kassa number on lünkadeta ja kordub ainult ühe korra. Prefiksiga seeria trükitakse ' +
        'tšekile (nt K1-000123); ilma prefiksita kehtib üldnumber. Muudatus logitakse ja jõustub järgmisel müügil; ' +
        'numbreid ei kasutata uuesti.'));
    const regs = flatRegisters();
    if (!regs.length) { wrap.append(stateBox('none', 'Kassasid pole veel lisatud.')); return wrap; }
    const list = el('ul', 'recon-list'); list.id = 'series-list';
    for (const r of regs) list.append(seriesRow(r, body));
    wrap.append(list);
    return wrap;
  }

  function seriesRow(r, body) {
    const s = st.series[r.id] || { prefix: null, last_number: 0, next_number: 1, next_label: null };
    const li = el('li', `recon-row ${r.active ? 'ok' : 'warning'}`); li.dataset.register = r.code;
    const top = el('div', 'recon-top');
    top.append(el('strong', null, `${r.name} (${r.code})`),
      el('small', null, `${r.place.name} · ${r.active ? 'töös' : 'välja lülitatud'}`));
    li.append(top);
    const next = s.prefix ? `${s.prefix}-${String(s.next_number).padStart(6, '0')}` : `kassanumber ${s.next_number}`;
    li.append(el('p', 'muted', s.prefix
      ? `Seeria: ${s.prefix} · järgmine ${next} · viimane väljastatud ${s.last_number}`
      : `Seeria väljas · tšekil on üldnumber · järgmine ${next} · viimane väljastatud ${s.last_number}`));
    const msg = el('div'); msg.setAttribute('role', 'status');
    const acts = el('div', 'q-actions');
    if (st.seriesEdit === r.id) {
      const prefix = el('input'); prefix.id = `series-prefix-${r.code}`; prefix.maxLength = 8;
      prefix.value = s.prefix || ''; prefix.placeholder = 'nt K1 (tühi = väljas)';
      const num = el('input'); num.id = `series-next-${r.code}`; num.type = 'number'; num.min = '1';
      num.max = '99999999'; num.inputMode = 'numeric'; num.value = String(s.next_number);
      const save = button('Salvesta', 'primary-btn', `series-save-${r.code}`, async () => {
        const p = prefix.value.trim().toUpperCase();
        const n = Number(num.value);
        if (p && !PREFIX_RE.test(p)) {
          msg.replaceChildren(stateBox('error', 'Prefiks: 1–8 tähte või numbrit (A–Z, 0–9) või jäta tühjaks.')); return;
        }
        if (!Number.isInteger(n) || n < 1 || n > 99_999_999) {
          msg.replaceChildren(stateBox('error', 'Järgmine number peab olema täisarv 1–99 999 999.')); return;
        }
        try {
          await call(`/api/v1/admin/registers/${r.id}/receipt-series`, { method: 'PUT',
            body: { prefix: p || null, next_number: n } });
          st.seriesEdit = null; announce(`Kassa ${r.name} seeria salvestatud`);
          await render(body);
        } catch (e) {
          if (e instanceof Error && e.status === 409) {
            msg.replaceChildren(stateBox('error', 'Järgmine number peab olema suurem kui viimane väljastatud number – ' +
              'numbreid ei kasutata uuesti.'));
          } else if (e instanceof Error && e.status === 422) {
            msg.replaceChildren(stateBox('error', 'Kontrolli välju: prefiks A–Z/0–9 (kuni 8) ja number alates 1.'));
          } else if (e instanceof Error && e.status === 403) {
            msg.replaceChildren(stateBox('error', 'Seda seeriat saab muuta ainult selle koha juhataja või omanik.'));
          } else { msg.replaceChildren(stateBox('error', errText(e))); }
        }
      });
      const cancel = button('Loobu', 'secondary-btn', `series-cancel-${r.code}`, () => {
        st.seriesEdit = null; st.seriesMsg = null; render(body);
      });
      acts.append(field('Prefiks', prefix), field('Järgmine number', num), save, cancel);
      li.append(acts, msg);
      return li;
    }
    acts.append(button('Muuda seeriat', 'secondary-btn', `series-edit-${r.code}`, () => {
      st.seriesEdit = r.id; st.seriesMsg = null; render(body);
    }), button('Kontrolli päevikut', 'secondary-btn', `series-journal-${r.code}`, async () => {
      try {
        const { data } = await call(`/api/v1/admin/registers/${r.id}/journal/verify`);
        st.journal[r.id] = data;
        announce(data.ok ? `Päevik korras (${data.entries} kirjet)` : 'Päevikus on probleeme');
        render(body);
      } catch (e) { st.journal[r.id] = { ok: false, entries: 0, problems: [errText(e)] }; render(body); }
    }));
    li.append(acts, msg);
    const j = st.journal[r.id];
    if (j) {
      li.append(j.ok
        ? stateBox('ok', `Päevik korras: ${j.entries} kirjet, ahel terve.`)
        : stateBox('error', `Päevik on katki: ${(j.problems || []).join('; ') || 'tundmatu viga'}`));
    }
    return li;
  }

  /** Look for one number from every day, as if it was typed into this view's own search. */
  function find(body, number) { st.receipt = number.replace(/^#/, ''); st.expanded = null; st.limit = 200; return render(body, true); }

  /** Another view asks for these days (and one till): the filters left here before give way. */
  function look({ from, to = from, register = '' }) {
    Object.assign(st, { from, to, register: String(register), receipt: '', location: '', method: '', status: '', expanded: null, limit: 200 });
  }

  return { render, find, look };
}
