// The offer of one event: who it is for, until when, on what terms; one or more saved events side by side; what became of it.
// The server works out every sum and keeps every version. The client's sheet never shows our costs, margin or stock.
import { centsToInput, formatEuro, parseEuroInput } from '../one/format.mjs';
import { day, longDay, when } from '../one/dates.mjs';
import { SECTIONS, displayScaledInteger } from './catering-result.mjs';
import { allergen } from '../ui-shared/allergen-words.mjs';
import { printPart } from './print.mjs';

const P = '/api/v1/inventory/catering';
const SERVICE = [['', 'Täpsustamisel'], ['buffet', 'Rootsi laud'], ['plated', 'Lauda serveeritud'], ['coffee', 'Kohvipaus'],
  ['standing', 'Püstijalavastuvõtt'], ['delivery', 'Kohaletoomine'], ['other', 'Muu']];
const TAX = [['standard', 'Tavamäär'], ['reduced', 'Vähendatud määr'], ['zero', '0 %']];
const STATES = { draft: 'Saatmata', sent: 'Saadetud', accepted: 'Klient kinnitas', declined: 'Klient loobus' };
const LETTER = 'ABC';
const names = Object.fromEntries(SECTIONS);
const plus = (iso, n) => { const d = new Date(`${iso}T00:00:00Z`); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); };
const least = (a, b) => (a < b ? a : b);
const pct = (bp) => `${displayScaledInteger(bp, 2)} %`;
export const offerWords = (o) => (o.state === 'accepted' && !o.chosen ? 'Klient valis teise variandi' : o.expired ? `${STATES[o.state]}, aegunud` : STATES[o.state]);
const service = (key) => SERVICE.find(([k]) => k === (key || ''))[1];
const hours = (s) => [s.starts, s.ends].filter(Boolean).join('–');

export function renderOffer(ui, body, { draftId, today, back }) {
  const { call, el, stateBox, button, field, errText } = ui;
  const box = el('div', 'catering-workspace'); box.id = 'catering-offer'; body.replaceChildren(box);
  let dirty = false, sure = false;
  const said = el('div', 'dialog-error'); said.id = 'offer-msg'; said.setAttribute('role', 'alert');
  const goBack = (go) => () => {
    if (dirty && !sure) { sure = true; said.textContent = 'Pakkumine on salvestamata. Lahkumiseks vajuta veel kord.'; return; }
    dirty = false; go();
  };
  const fail = (e, again) => { if (box.isConnected) box.replaceChildren(stateBox('error', errText(e)), button('Proovi uuesti', 'secondary-btn', null, again), button('← Tagasi sündmusesse', 'secondary-btn', null, back)); };
  const loading = () => box.replaceChildren(el('p', 'muted', 'Laadin pakkumist…'));

  /** A save whose answer was lost is asked again with the same key; anything changed is a new request. */
  function sender(path) {
    let was = null;
    return async (what) => {
      const text = JSON.stringify(what); if (was?.text !== text) was = { text, key: crypto.randomUUID() };
      try { const { data } = await call(path, { method: 'POST', body: { ...what, request_key: was.key } }); was = null; return data; }
      catch (e) { throw Error(!e.status || e.status >= 500 ? 'Vastus jäi saamata. Vajuta uuesti: topelt midagi ei teki.' : errText(e)); }
    };
  }

  async function open() {
    loading();
    try {
      const { data } = await call(`${P}/drafts/${encodeURIComponent(draftId)}/offer-start`);
      if (!box.isConnected) return;
      if (data.offer) await show(data.offer.offer_id); else form(data);
    } catch (e) { fail(e, open); }
  }
  async function change(offer) {
    loading();
    try {
      const { data } = await call(`${P}/drafts/${encodeURIComponent(offer.request.options[0].draft_id)}/offer-start`);
      if (box.isConnected) form(data, offer);
    } catch (e) { fail(e, () => change(offer)); }
  }

  // ------------------------------------------------------------ the form
  function form(start, offer = null) {
    dirty = false; sure = false; said.textContent = '';
    const was = offer?.request; const on = start.draft.event_date;
    const text = (id, label, value, more = {}) => { const i = el('input'); i.id = id; i.type = 'text'; i.value = value ?? ''; i.maxLength = 200; Object.assign(i, more); return [i, field(label, i)]; };
    const pick = (id, all, value) => { const s = el('select'); if (id) s.id = id; for (const [v, t] of all) s.append(new Option(t, v)); s.value = value ?? ''; return s; };
    const area = (id, value, hint) => { const t = el('textarea'); t.id = id; t.maxLength = 4000; t.value = value || ''; t.placeholder = hint; return t; };
    const card = (title, ...inside) => { const c = el('section', 'catering-card'); c.append(el('h2', 'today-title', title), ...inside); return c; };
    const grid = (...inside) => { const g = el('div', 'catering-grid'); g.append(...inside); return g; };

    const client = {}, seller = {}; const inputs = (into, id, rows, from) => rows.map(([k, label, more]) => { const [i, f] = text(`${id}-${k}`, label, from?.[k], more); into[k] = i; return f; });
    const who = inputs(client, 'offer-client', [['name', 'Klient (ettevõte või inimene)', { maxLength: 160 }], ['contact', 'Kontaktisik'],
      ['phone', 'Telefon', { type: 'tel' }], ['email', 'E-post', { type: 'email' }], ['reg_code', 'Registrikood'], ['address', 'Aadress']], was?.client);
    const us = inputs(seller, 'offer-seller', [['name', 'Müüja nimi', { maxLength: 160 }], ['reg_code', 'Registrikood'], ['vat_no', 'KMKR number'],
      ['address', 'Aadress'], ['phone', 'Telefon', { type: 'tel' }], ['email', 'E-post', { type: 'email' }], ['bank_account', 'Arvelduskonto']], was?.seller || start.seller);
    const [starts, startsF] = text('offer-starts', 'Algus', was?.starts, { type: 'time' }); const [ends, endsF] = text('offer-ends', 'Lõpp', was?.ends, { type: 'time' });
    const [venue, venueF] = text('offer-venue', 'Toimumiskoht', was?.venue); const kind = pick('offer-service', SERVICE, was?.service);
    const [until, untilF] = text('offer-until', 'Pakkumine kehtib kuni', was && was.valid_until >= today ? was.valid_until : least(plus(today, 14), on), { type: 'date', min: today, max: on });

    // ---- the events side by side
    const kept = new Map((was?.options || []).map((o) => [o.draft_id, o])); const choices = [];
    const optionRow = (d, fixed) => {
      const tick = el('input'); tick.type = 'checkbox'; tick.checked = fixed || kept.has(d.draft_id); tick.disabled = fixed; tick.dataset.option = d.draft_id;
      const l = el('label', 'check-row'); l.append(tick, el('span', null, `${d.title} · ${d.guests} külalist · ${formatEuro(d.gross_per_guest_cents)} inimene`)); choices.push({ d, tick }); return l;
    };
    const options = el('div'); options.id = 'offer-options'; options.append(optionRow(start.draft, true), ...start.same_day.map((d) => optionRow(d, false)));
    options.append(el('p', 'muted', start.same_day.length ? 'Kuni kolm varianti kõrvuti. Klient valib ühe.' : 'Mitme variandi jaoks tee sündmusest koopia („Tee koopia“) samaks päevaks. Siis saab need siin kõrvuti panna.'));

    // ---- extra fees, prices with VAT as everywhere in the office
    const fees = el('div'); fees.id = 'offer-fees'; const feeRows = [];
    const addFee = (from = null, focus = false) => {
      if (feeRows.length >= 10) { said.textContent = 'Kuni 10 lisatasu.'; return; }
      const row = el('div', 'offer-fee'); const [name, nameF] = text(null, 'Lisatasu', from?.name, { maxLength: 160, placeholder: 'Teenindus, transport, nõud…' });
      const [sum, sumF] = text(null, 'Summa KM-ga', from ? centsToInput(from.gross_cents) : '', { inputMode: 'decimal' });
      const tax = pick(null, TAX.map(([k, t]) => [k, k === 'zero' ? t : `${t} (${pct(start.rates[k])})`]), from?.tax_category || 'standard'); const model = { name, sum, tax };
      const off = button('✕', 'secondary-btn catering-off', null, () => { feeRows.splice(feeRows.indexOf(model), 1); row.remove(); dirty = true; }); off.setAttribute('aria-label', 'Eemalda lisatasu');
      row.append(nameF, sumF, field('Käibemaks', tax), off); feeRows.push(model); fees.append(row); if (focus) name.focus();
    };
    (was?.fees || []).forEach((f) => addFee(f));

    const [advance, advanceF] = text('offer-advance', 'Ettemaks %', String((was?.advance_bp ?? start.advance_bp) / 100).replace('.', ','), { inputMode: 'decimal' });
    const [advanceDay, advanceDayF] = text('offer-advance-until', 'Ettemaks tasuda kuni', was?.advance_until && was.advance_until >= today ? was.advance_until : least(plus(today, 7), on), { type: 'date', min: today, max: on });
    const [balance, balanceF] = text('offer-balance', 'Ülejäänu: päevi pärast sündmust', String(was?.balance_days ?? start.balance_days), { type: 'number', min: 0, max: 90 });
    const showAdvance = () => { advanceDayF.hidden = !/[1-9]/.test(advance.value); }; advance.addEventListener('input', showAdvance); showAdvance();
    const intro = area('offer-intro', was?.intro ?? start.intro, 'Tere! Tänan päringu eest…'); const terms = area('offer-terms', was?.terms ?? start.terms, 'Tühistamine, külaliste arvu muutmine, lisatunnid…');
    const [reason, reasonF] = text('offer-reason', 'Miks kinnitatud pakkumist muudetakse', '', { placeholder: 'Näiteks: külalisi 96' });
    const accepted = offer?.versions.some((v) => v.state === 'accepted'); reasonF.hidden = !accepted;
    const sellerBox = el('details', 'catering-part offer-wide'); sellerBox.open = !(was?.seller || start.seller).address;
    sellerBox.append(el('summary', null, 'Müüja andmed pakkumisel'), grid(...us), el('p', 'muted', 'Jäävad järgmise pakkumise jaoks meelde.'));

    const send = sender(`${P}/offers`); const wrong = (input, words) => { const e = Error(words); e.input = input; return e; };
    const save = button(offer ? 'Salvesta uus versioon' : 'Koosta pakkumine', 'primary-btn', 'offer-save', async () => {
      said.textContent = ''; sure = false;
      try {
        const values = (from) => Object.fromEntries(Object.entries(from).map(([k, i]) => [k, i.value.trim()]));
        if (!client.name.value.trim()) throw wrong(client.name, 'Kirjuta kliendi nimi.');
        if (!seller.name.value.trim()) { sellerBox.open = true; throw wrong(seller.name, 'Kirjuta müüja nimi.'); }
        const chosen = choices.filter((c) => c.tick.checked); if (chosen.length > 3) throw Error('Ühte pakkumisse mahub kuni kolm varianti.');
        const share = /^\d{1,3}(?:[.,]\d{1,2})?$/.test(advance.value.trim()) ? Math.round(Number(advance.value.trim().replace(',', '.')) * 100) : advance.value.trim() ? null : 0;
        if (share === null || share > 10000) throw wrong(advance, 'Ettemaks on 0–100 %.');
        const later = /^\d{1,2}$/.test(balance.value) && Number(balance.value) <= 90 ? Number(balance.value) : null; if (later === null) throw wrong(balance, 'Ülejäänu tähtaeg on 0–90 päeva.');
        if (!until.value) throw wrong(until, 'Vali, mis päevani pakkumine kehtib.');
        const extra = feeRows.filter((f) => f.name.value.trim() || f.sum.value.trim()).map((f) => {
          const c = parseEuroInput(f.sum.value); if (!f.name.value.trim()) throw wrong(f.name, 'Kirjuta, mille eest lisatasu on.');
          if (!c || c < 1 || c > 100000000) throw wrong(f.sum, `${f.name.value.trim()}: kontrolli summat.`);
          return { name: f.name.value.trim(), gross_cents: c, tax_category: f.tax.value };
        });
        if (accepted && !reason.value.trim()) throw wrong(reason, 'Klient on eelmise versiooni kinnitanud. Kirjuta muutmise põhjus.');
        const d = await send({ offer_id: offer?.offer_id ?? null, expected_revision: offer?.latest_revision ?? 0,
          options: chosen.map(({ d: x }) => ({ draft_id: x.draft_id, revision: x.revision })), client: values(client), seller: values(seller),
          valid_until: until.value, starts: starts.value || null, ends: ends.value || null, venue: venue.value.trim(), service: kind.value || null,
          intro: intro.value.trim(), terms: terms.value.trim(), fees: extra, advance_bp: share, advance_until: share ? advanceDay.value || null : null,
          balance_days: later, change_reason: reason.value.trim() });
        if (box.isConnected) { dirty = false; sheet(d, `Pakkumine ${d.number} v${d.revision} salvestatud.`); }
      } catch (e) { said.textContent = e.message; e.input?.focus(); }
    });
    const head = el('div', 'catering-bar'); head.append(button(offer ? '← Pakkumine' : '← Tagasi sündmusesse', 'secondary-btn', 'catering-offer-back', goBack(offer ? () => sheet(offer) : back)),
      el('h1', 'section-label', offer ? `Muuda pakkumist ${offer.number}` : `Pakkumine · ${start.draft.title}`));
    const f = el('div', 'offer-form'); f.id = 'offer-form';
    f.append(card('Klient', grid(...who)), card('Sündmus', el('p', 'muted', `${longDay(on)} ${on.slice(0, 4)} · ${start.draft.guests} külalist`), grid(startsF, endsF, field('Teenindus', kind)), venueF),
      card('Variandid', options), card('Lisatasud', fees, button('+ Lisatasu', 'secondary-btn', 'offer-fee-add', () => { addFee(null, true); dirty = true; })),
      card('Kehtivus ja maksmine', grid(untilF, advanceF, advanceDayF, balanceF)),
      card('Tekst kliendile', field('Sissejuhatus', intro), field('Tingimused', terms), el('p', 'muted', 'Tingimused on sinu enda tekst: programm neid juriidiliselt ei kontrolli.')), sellerBox);
    f.addEventListener('input', () => { dirty = true; sure = false; said.textContent = ''; });
    const foot = el('div', 'catering-bar save-bar'); foot.append(reasonF, save);
    box.replaceChildren(head, f, said, foot); if (!offer) client.name.focus({ preventScroll: true });
  }

  // ------------------------------------------------------------ one saved version
  async function show(id, revision = null) {
    loading();
    try { const { data } = await call(`${P}/offers/${encodeURIComponent(id)}${revision ? `?revision=${revision}` : ''}`); if (box.isConnected) sheet(data); }
    catch (e) { fail(e, () => show(id, revision)); }
  }

  function sheet(d, done = '') {
    dirty = false; said.textContent = ''; const s = d.sheet; const latest = d.revision === d.latest_revision; const open1 = d.state === 'draft' || d.state === 'sent';
    const expired = open1 && s.valid_until < today; const many = s.options.length > 1; const optionName = (i) => (many ? `Variant ${LETTER[i]}` : 'Menüü');
    const head = el('div', 'catering-bar'); const mark = el('span', 'offer-state', expired ? `${STATES[d.state]}, aegunud` : STATES[d.state]); mark.id = 'offer-state'; mark.dataset.state = expired ? 'expired' : d.state;
    const paper = clientSheet(d, optionName); const acts = el('div', 'catering-bar'); const ask = el('div', 'offer-mark-form');
    const prices = el('input'); prices.type = 'checkbox'; prices.id = 'offer-line-prices'; prices.checked = true; prices.addEventListener('change', () => paper.classList.toggle('no-line-prices', !prices.checked));
    const tick = el('label', 'check-row'); tick.append(prices, el('span', null, 'Näita iga roa hinda'));
    head.append(button('← Tagasi sündmusesse', 'secondary-btn', 'catering-offer-back', back), el('h1', 'section-label', `Pakkumine ${d.number} · v${d.revision}`), mark);
    acts.append(button('Prindi või salvesta PDF', 'primary-btn', 'catering-offer-print', () => printPart(paper, paper.dataset.name)), tick);
    if (latest) {
      acts.append(button('Muuda', 'secondary-btn', 'offer-change', () => change(d)));
      if (d.state === 'draft') acts.append(button('Märgi saadetuks', 'secondary-btn', 'offer-sent', () => answer('sent')));
      if (open1) acts.append(button('Klient kinnitas', 'secondary-btn', 'offer-accept', () => answer('accepted')), button('Klient loobus', 'secondary-btn', 'offer-decline', () => answer('declined')));
      const chosen = d.marks[0]?.kind === 'accepted' ? d.marks[0].draft_id : null;
      s.options.forEach((o, i) => { if (!chosen || o.draft_id === chosen) acts.append(button(many ? `Köögileht ${LETTER[i]}` : 'Köögileht', 'secondary-btn', `offer-kitchen-${i}`, () => kitchen(d, o.draft_id))); });
    } else acts.append(button('Ava viimane versioon', 'secondary-btn', 'offer-latest', () => show(d.offer_id)));

    const post = sender(`${P}/offers/${encodeURIComponent(d.offer_id)}/marks`);
    function answer(kind) {
      const at = el('input'); at.type = 'date'; at.id = 'offer-mark-day'; at.max = today; at.value = today; const person = el('input'); person.id = 'offer-mark-person'; person.maxLength = 200; person.value = s.client.contact;
      const note = el('input'); note.id = 'offer-mark-note'; note.maxLength = 200; note.placeholder = kind === 'accepted' ? 'Näiteks: kinnitus e-kirjaga' : ''; const which = el('select'); which.id = 'offer-mark-option';
      if (many) which.append(new Option('Vali variant…', '')); s.options.forEach((o, i) => which.append(new Option(`${many ? `${LETTER[i]} · ` : ''}${o.title}`, o.draft_id)));
      const bad = el('div', 'dialog-error'); bad.setAttribute('role', 'alert'); const g = el('div', 'catering-grid');
      if (kind === 'accepted') g.append(...(many ? [field('Milline variant', which)] : []), field('Kes kinnitas', person));
      g.append(field(kind === 'sent' ? 'Millal saadeti' : 'Millal vastas', at), field('Märkus', note));
      const go = button({ sent: 'Salvesta: saadetud', accepted: 'Salvesta kinnitus', declined: 'Salvesta: loobus' }[kind], 'primary-btn', 'offer-mark-save', async () => {
        bad.textContent = '';
        if (kind === 'accepted' && !which.value) { bad.textContent = 'Vali, millise variandi klient kinnitas.'; which.focus(); return; }
        if (kind === 'accepted' && !person.value.trim()) { bad.textContent = 'Kirjuta, kes kinnitas.'; person.focus(); return; }
        try {
          const now = await post({ revision: d.revision, kind, on_date: at.value, draft_id: kind === 'accepted' ? which.value : null, person: kind === 'accepted' ? person.value.trim() : '', note: note.value.trim() });
          if (box.isConnected) sheet(now, 'Märgitud.');
        } catch (e) { bad.textContent = e.message; }
      });
      ask.replaceChildren(el('p', 'muted', kind === 'sent' ? 'Programm ise kirja ei saada. Salvesta PDF, saada see ja märgi siia.' : kind === 'accepted' ? 'Kinnitatud versiooni enam üle ei kirjutata. Kaupa ega aega see ise ei broneeri.' : ''), g, bad, go, button('Loobu', 'secondary-btn', null, () => ask.replaceChildren()));
      (kind === 'accepted' && many ? which : at).focus();
    }

    const notes = el('div'); if (done) notes.append(stateBox('ok', done));
    if (latest && d.internal.newer.length) notes.append(stateBox('warning', 'Sündmust on pärast seda pakkumist muudetud. Uute andmete jaoks vajuta „Muuda“ ja salvesta uus versioon.'));
    if (d.internal.allergens_changed.length) notes.append(stateBox('error', `Allergeenid on pärast seda pakkumist muutunud: ${d.internal.allergens_changed.join(', ')}. Teata kliendile ja salvesta uus versioon.`));
    const ours = el('details', 'catering-part'); ours.id = 'offer-history'; ours.append(el('summary', null, 'Ainult meile: tulemus, versioonid ja märkmed'));
    d.internal.options.forEach((o, i) => ours.append(el('p', null, `${optionName(i)}: ${o.result_cents == null ? 'tulemust ei saa arvestada, kulud on puudu' : `eeldatav tulemus koos lisatasudega ${formatEuro(o.result_cents)}`}`)));
    for (const m of d.marks) ours.append(el('p', null, [`v${m.revision}`, STATES[m.kind], day(m.on_date), m.person, m.note, `märkis ${m.by}`].filter(Boolean).join(' · ')));
    for (const v of d.versions) {
      const row = el('p'); const name = `v${v.revision} · ${when(v.created_at)} · ${v.by} · ${STATES[v.state]}${v.change_reason ? ` · ${v.change_reason}` : ''}`;
      row.append(v.revision === d.revision ? el('strong', null, name) : button(name, 'row-link', `offer-version-${v.revision}`, () => show(d.offer_id, v.revision))); ours.append(row);
    }
    box.replaceChildren(head, notes, acts, ask, paper, ours);
  }

  // ------------------------------------------------------------ the paper
  const marksOf = (a) => (a.known ? a.contains.map((c) => allergen(c)).join(', ') || 'allergeene ei ole' : `${a.contains.map((c) => allergen(c)).join(', ')}${a.contains.length ? '; ' : ''}täpsustab köök`);
  const table = (cls, heads, rows) => {
    const t = el('table', `offer-menu ${cls}`); const h = el('tr'); for (const [words, c] of heads) { const th = el('th', c, words); th.scope = 'col'; h.append(th); }
    const th = el('thead'); th.append(h); const tb = el('tbody'); for (const r of rows) { const tr = el('tr'); r.forEach((x, i) => { const td = el('td', heads[i][1]); td.append(x); tr.append(td); }); tb.append(tr); }
    t.append(th, tb); return t;
  };
  const figures = (rows, cls = '') => { const dl = el('dl', `catering-figures offer-sums ${cls}`); for (const [label, value, c] of rows) { const r = el('div', c); r.append(el('dt', null, label), el('dd', null, value)); dl.append(r); } return dl; };
  function party(title, p) {
    const x = el('div'); x.append(el('h3', null, title), el('p', null, p.name));
    for (const [k, label] of [['contact', ''], ['reg_code', 'Reg-kood '], ['vat_no', 'KMKR '], ['address', ''], ['phone', ''], ['email', ''], ['bank_account', 'Konto ']]) if (p[k]) x.append(el('p', null, `${label}${p[k]}`));
    return x;
  }
  function clientSheet(d, optionName) {
    const s = d.sheet; const paper = el('article', 'offer-sheet paper'); paper.id = 'offer-sheet'; paper.dataset.name = `Pakkumine ${d.number} v${d.revision} ${s.client.name}`;
    const top = el('div', 'offer-top'); const left = el('div'); const right = el('div'); const many = s.options.length > 1;
    left.append(el('p', 'offer-company', s.seller.name), el('h2', null, `Pakkumine ${d.number}`)); right.append(el('p', null, `Versioon ${d.revision} · ${day(d.created_at)}`), el('p', null, `Kehtib kuni ${day(s.valid_until)}`)); top.append(left, right);
    const parties = el('div', 'offer-parties'); parties.append(party('Klient', s.client), party('Müüja', s.seller));
    const facts = [`${longDay(s.event_date)} ${s.event_date.slice(0, 4)}`, hours(s), many ? '' : `${s.options[0].guests} külalist`, s.venue, s.service ? service(s.service) : ''].filter(Boolean).join(' · ');
    paper.append(top, parties, el('h3', null, many ? 'Sündmus' : s.options[0].title), el('p', null, facts)); if (s.intro) paper.append(el('p', 'offer-words', s.intro));
    if (many) paper.append(table('offer-compare', [['Variant'], ['Külalisi', 'num'], ['Menüü inimesele', 'num'], ['Kokku KM-ga', 'num']],
      s.options.map((o, i) => [`${optionName(i)} · ${o.title}`, String(o.guests), formatEuro(o.menu_gross_per_guest_cents), formatEuro(o.gross_cents)])));
    s.options.forEach((o, i) => {
      const part = el('section', 'offer-option'); part.dataset.option = o.draft_id; part.append(el('h3', null, many ? `${optionName(i)} · ${o.title}` : 'Menüü')); if (many) part.append(el('p', null, `${o.guests} külalist`));
      const t = table('', [['Roog'], ['Kogus', 'num'], ['Hind', 'num line-price'], ['Summa', 'num line-price']], []); t.tBodies[0].remove();
      for (const sec of o.sections) {
        const tb = el('tbody'); const h = el('tr', 'offer-section'); const th = el('th', null, names[sec.section]); th.colSpan = 4; th.scope = 'rowgroup'; h.append(th); tb.append(h);
        for (const l of sec.lines) {
          const tr = el('tr'); const name = el('td', null, l.name); name.append(el('div', 'offer-marks', `Allergeenid: ${marksOf(l.allergens)}`));
          tr.append(name, el('td', 'num', l.basis === 'per_guest' ? `${l.count} inimese kohta` : `${l.quantity} kokku`), el('td', 'num line-price', formatEuro(l.unit_gross_cents)), el('td', 'num line-price', formatEuro(l.gross_cents))); tb.append(tr);
        }
        t.append(tb);
      }
      if (s.fees.length) { const tb = el('tbody'); const h = el('tr', 'offer-section'); const th = el('th', null, 'Lisatasud'); th.colSpan = 4; h.append(th); tb.append(h);
        for (const f of s.fees) { const tr = el('tr'); const n = el('td', null, f.name); n.colSpan = 3; tr.append(n, el('td', 'num', formatEuro(f.gross_cents))); tb.append(tr); } t.append(tb); }
      part.append(t, figures([['Menüü inimese kohta (KM-ga)', formatEuro(o.menu_gross_per_guest_cents)], ['Kokku KM-ta', formatEuro(o.net_cents)],
        ...o.vat.map((v) => [`Käibemaks ${pct(v.vat_rate_bp)}`, formatEuro(v.vat_cents)]), ['Kokku KM-ga', formatEuro(o.gross_cents), 'offer-total'],
        ...(s.advance_bp ? [[`Ettemaks ${pct(s.advance_bp)}, tasuda kuni ${day(s.advance_until)}`, formatEuro(o.advance_cents)]] : []),
        [`${s.advance_bp ? 'Ülejäänu' : 'Tasuda'} ${s.balance_days ? `${s.balance_days} päeva jooksul pärast sündmust` : 'sündmuse päeval'}`, formatEuro(o.balance_cents)]]));
      paper.append(part);
    });
    if (s.terms) paper.append(el('h3', null, 'Tingimused'), el('p', 'offer-words', s.terms));
    paper.append(el('p', 'muted', 'Köögis võib toit kokku puutuda ka teiste allergeenidega. Erimenüü soovidest anna teada enne kinnitamist.'));
    const signs = el('div', 'paper-signs'); signs.append(el('p', null, `Müüja: ${s.seller.name}`), el('p', null, `Klient: ${s.client.name}${many ? ' · valitud variant: ____' : ''}`)); paper.append(signs); return paper;
  }

  async function kitchen(d, id) {
    loading(); let k;
    try { k = (await call(`${P}/offers/${encodeURIComponent(d.offer_id)}/kitchen?draft_id=${encodeURIComponent(id)}`)).data; } catch (e) { fail(e, () => kitchen(d, id)); return; }
    if (!box.isConnected) return;
    const paper = el('article', 'offer-sheet paper'); paper.id = 'kitchen-sheet'; paper.dataset.name = `Köögileht ${k.number} ${k.title}`;
    paper.append(el('p', 'offer-company', `Köögi- ja pakkimisleht · ${k.place}`), el('h2', null, k.title), el('p', null, [`${longDay(k.event_date)} ${k.event_date.slice(0, 4)}`, hours(k), `${k.guests} külalist`].filter(Boolean).join(' · ')),
      el('p', null, [k.venue, k.service ? service(k.service) : '', k.client, k.contact, k.phone].filter(Boolean).join(' · ')),
      el(k.confirmed ? 'p' : 'strong', null, k.confirmed ? `Klient kinnitas · ${k.number} v${k.revision}` : `KLIENT EI OLE KINNITANUD · ${k.number} v${k.revision}`));
    for (const sec of k.sections) paper.append(el('h3', null, names[sec.section]), table('', [['Roog'], ['Portsjoneid', 'num'], ['Allergeenid'], ['Valmis', 'kitchen-ready'], ['Pakitud', 'kitchen-ready']],
      sec.lines.map((l) => [l.name, String(l.quantity), l.allergens.known ? marksOf(l.allergens) : `KONTROLLIMATA${l.allergens.contains.length ? `, vähemalt: ${l.allergens.contains.map((c) => allergen(c)).join(', ')}` : ''}`, el('span', 'kitchen-tick'), el('span', 'kitchen-tick')])));
    if (k.goods.length) paper.append(el('h3', null, 'Kaup laost'), table('', [['Kaup'], ['Vaja', 'num'], ['Võetud', 'kitchen-ready']], k.goods.map((g) => [g.name, `${displayScaledInteger(g.required_micro, 6)} ${{ pcs: 'tk' }[g.uom] || g.uom}`, el('span', 'kitchen-tick')])));
    paper.append(el('p', 'muted', `Prinditud seis: ${when(new Date().toISOString())}`));
    const head = el('div', 'catering-bar'); head.append(button('← Pakkumine', 'secondary-btn', 'kitchen-back', () => show(d.offer_id)), button('Prindi', 'primary-btn', 'kitchen-print', () => printPart(paper, paper.dataset.name))); box.replaceChildren(head, paper);
  }
  return open();
}
