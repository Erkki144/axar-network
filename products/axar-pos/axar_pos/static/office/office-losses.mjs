// AXAR ONE — office: losses of a period (button audit G9).
//
// Two kinds of loss are recorded at the till with a reason and an approver:
// returned goods written off (refund line "Kanna maha") and items voided after
// the kitchen already had them. Until now neither could be seen afterwards in
// one place. Here the manager picks a period and sees both, per product and
// line by line. Read only; the server decides scope (a location manager sees
// only their own places) and business days.
import { formatEuro } from '../one/format.mjs';

const VOID_ET = { CUSTOMER_CHANGED: 'Klient loobus', KITCHEN_ERROR: 'Köök tegi vea', WRONG_ITEM: 'Vale toode', OTHER: 'Muu põhjus' };

export function createLossesOffice({ call, el, stateBox, button, field, errText, pick, failBox }) {
  const localDay = (d = new Date()) => new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Tallinn' }).format(d);
  const shift = (iso, days) => { const d = new Date(`${iso}T12:00:00Z`); d.setUTCDate(d.getUTCDate() + days); return d.toISOString().slice(0, 10); };
  const st = { from: null, to: null };
  let asked = 0;                                   // only the answer to the last question is shown
  const day = (iso) => new Date(`${iso}T12:00:00Z`).toLocaleDateString('et-EE');

  async function render(body) {
    st.to = st.to || localDay(); st.from = st.from || st.to;
    const from = el('input'); from.type = 'date'; from.id = 'losses-from'; from.value = st.from;
    const to = el('input'); to.type = 'date'; to.id = 'losses-to'; to.value = st.to;
    const set = (f, t) => { st.from = f; st.to = t; render(body); };
    from.addEventListener('change', () => set(from.value, to.value < from.value ? from.value : to.value));
    to.addEventListener('change', () => set(from.value > to.value ? to.value : from.value, to.value));
    const today = localDay();
    const quick = el('div', 'day-nav');
    quick.append(field('Alates', from), field('Kuni', to),
      button('Täna', 'secondary-btn', 'losses-today', () => set(today, today)),
      button('Eile', 'secondary-btn', 'losses-yesterday', () => set(shift(today, -1), shift(today, -1))),
      button('7 päeva', 'secondary-btn', 'losses-week', () => set(shift(today, -6), today)),
      button('See kuu', 'secondary-btn', 'losses-month', () => set(`${today.slice(0, 8)}01`, today)));
    body.replaceChildren(el('div', 'section-label', 'Kaod'),
      el('p', 'muted', 'Maha kantud tagastused (kaup ei läinud lattu tagasi) ja köögile saadetud, hiljem tühistatud road – ' +
        'põhjuse, kassapidaja ja kinnitanud juhiga. Tühistusel hinda ei salvestata, seepärast on see kogusena.'),
      quick, el('p', 'muted-p', 'Laadin…'));
    let rep; const mine = ++asked;
    try {
      await pick.load();
      const places = pick.box(() => render(body)); if (places && mine === asked) quick.after(places);
      ({ data: rep } = await call(`/api/v1/admin/losses?date_from=${encodeURIComponent(st.from)}&date_to=${encodeURIComponent(st.to)}${pick.query().map(([k, v]) => `&${k}=${v}`).join('')}`));
    } catch (e) { if (mine !== asked) return; body.lastChild.replaceWith(failBox(e, () => render(body))); return; }
    if (mine !== asked) return;
    body.lastChild.remove();
    body.append(totals(rep));
    if (!rep.waste.length && !rep.voids.length) {
      body.append(stateBox('ok', rep.from === rep.to ? `${day(rep.from)}: kadusid pole.` : `${day(rep.from)}–${day(rep.to)}: kadusid pole.`));
      return;
    }
    body.append(...(rep.by_place.length > 1 ? [byPlace(rep)] : []), byProduct(rep), wasteList(rep), voidList(rep));
  }

  function totals(rep) {
    const dl = el('dl', 'shift-figures'); dl.id = 'losses-totals';
    const add = (key, label, text) => { const w = el('div', 'fig'); w.dataset.fig = key; w.append(el('dt', null, label), el('dd', null, text)); dl.append(w); };
    add('waste', 'Maha kantud tagastused', `${formatEuro(rep.totals.waste_cents)} (${rep.totals.waste_qty} tk)`);
    add('voids', 'Tühistused pärast kööki', `${rep.totals.void_qty} tk (${rep.totals.voids} korda)`);
    return dl;
  }

  /** Each place on its own; all of them together are in the figures above. */
  function byPlace(rep) {
    const wrap = el('div', 'report-scroll'); const tb = el('table', 'report-table'); tb.id = 'losses-places';
    const line = (tag, cells) => { const tr = el('tr'); cells.forEach((c, i) => { const x = el(i ? tag : 'th', i ? 'num' : null, c); if (!i || tag === 'th') x.scope = tag === 'th' ? 'col' : 'row'; tr.append(x); }); return tr; };
    const head = el('thead'); head.append(line('th', ['Müügikoht', 'Maha kantud', 'Tühistatud']));
    const rows = el('tbody');
    for (const p of rep.by_place) rows.append(line('td', [p.name, `${formatEuro(p.waste_cents)} (${p.waste_qty} tk)`, `${p.void_qty} tk`]));
    tb.append(head, rows); wrap.append(tb);
    return wrap;
  }

  function byProduct(rep) {
    const wrap = el('div');
    wrap.append(el('div', 'section-label', 'Tootekaupa'));
    const list = el('ul', 'recon-list'); list.id = 'losses-products';
    for (const p of rep.by_product) {
      const li = el('li', 'recon-row warning'); li.dataset.product = p.name;
      const parts = [];
      if (p.waste_qty) parts.push(`maha kantud ${p.waste_qty} tk (${formatEuro(p.waste_cents)})`);
      if (p.void_qty) parts.push(`tühistatud ${p.void_qty} tk`);
      const top = el('div', 'recon-top'); top.append(el('strong', null, p.name), el('small', null, parts.join(' · ')));
      li.append(top); list.append(li);
    }
    wrap.append(list);
    return wrap;
  }

  function wasteList(rep) {
    const wrap = el('div');
    wrap.append(el('div', 'section-label', `Maha kantud tagastused (${rep.waste.length})`));
    if (!rep.waste.length) { wrap.append(stateBox('ok', 'Mahakandmisi pole.')); return wrap; }
    const list = el('ul', 'recon-list'); list.id = 'losses-waste';
    for (const w of rep.waste) {
      const li = el('li', 'recon-row fail'); li.dataset.refund = String(w.refund_no);
      const top = el('div', 'recon-top');
      top.append(el('strong', null, `${w.name} × ${w.quantity} · ${formatEuro(w.gross_cents)}`),
        el('small', null, `${day(w.business_date)} · tagastus nr ${w.refund_label || w.refund_no} · ${w.location} · ${w.register} · ` +
          `põhjus: ${w.reason}${w.refund_reason ? ` (tagastus: ${w.refund_reason})` : ''} · ` +
          `kassas ${w.cashier || '—'}, kinnitas ${w.approved_by || '—'}`));
      li.append(top); list.append(li);
    }
    wrap.append(list);
    return wrap;
  }

  function voidList(rep) {
    const wrap = el('div');
    wrap.append(el('div', 'section-label', `Tühistused pärast kööki (${rep.voids.length})`));
    if (!rep.voids.length) { wrap.append(stateBox('ok', 'Tühistusi pole.')); return wrap; }
    const list = el('ul', 'recon-list'); list.id = 'losses-voids';
    for (const v of rep.voids) {
      const li = el('li', 'recon-row warning'); li.dataset.void = v.name;
      const time = new Date(v.at).toLocaleTimeString('et-EE', { hour: '2-digit', minute: '2-digit' });
      const top = el('div', 'recon-top');
      top.append(el('strong', null, `${v.name} × ${v.quantity}`),
        el('small', null, `${day(v.business_date)} ${time} · ${v.location}${v.table ? ` · ${v.table}` : ''} · ` +
          `${VOID_ET[v.reason_code] || v.reason_code}${v.reason_text ? `: ${v.reason_text}` : ''} · ` +
          `tühistas ${v.voided_by || '—'}${v.approved_by ? `, kinnitas ${v.approved_by}` : ''}`));
      li.append(top); list.append(li);
    }
    wrap.append(list);
    return wrap;
  }

  return { render };
}
