// The offer of one event: who it is for, until when, on what terms; one or more saved events side by side; what became of it.
// The server works out every sum and keeps every version. The client's sheet never shows our costs, margin or stock.
import { centsToInput, formatEuro, parseEuroInput } from '../one/format.mjs';
import { day, longDay, when } from '../one/dates.mjs';
import { SECTIONS, displayScaledInteger } from './catering-result.mjs';
import { allergen } from '../ui-shared/allergen-words.mjs';
import { printPart } from './print.mjs';
import { pictureBox, pictureStore } from '../ui-shared/pictures.mjs';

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
/** How far an event's offer is, as a coloured word. */
export function offerPill(el, o) {
  const pill = el('span', 'offer-state', offerWords(o));
  pill.dataset.state = o.expired ? 'expired' : o.state === 'accepted' && !o.chosen ? 'declined' : o.state;
  return pill;
}
export const offerWords = (o) => (o.state === 'accepted' && !o.chosen ? 'Klient valis teise variandi' : o.expired ? `${STATES[o.state]}, aegunud` : STATES[o.state]);
const service = (key) => SERVICE.find(([k]) => k === (key || ''))[1];
const hours = (s) => [s.starts, s.ends].filter(Boolean).join('–');

export function renderOffer(ui, body, { draftId, today, back, backText = '← Menüü ja hind' }) {
  const { call, el, stateBox, button, field, errText } = ui;
  const box = el('div', 'catering-workspace'); box.id = 'catering-offer'; body.replaceChildren(box);
  const photos = pictureStore(async (id, small) => (await call(`/api/v1/inventory/dish-pictures/${id}?small=${small}`, { binary: true })).data);
  let dirty = false, sure = false;
  const said = el('div', 'dialog-error'); said.id = 'offer-msg'; said.setAttribute('role', 'alert');
  const goBack = (go) => () => {
    if (dirty && !sure) { sure = true; said.textContent = 'Pakkumine on salvestamata. Lahkumiseks vajuta veel kord.'; return; }
    dirty = false; go();
  };
  const fail = (e, again) => { if (box.isConnected) box.replaceChildren(stateBox('error', errText(e)), button('Proovi uuesti', 'secondary-btn', null, again), button(backText, 'secondary-btn', null, back)); };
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
  // The few things that differ every time stand open. What is the same as last time is one line that says what it holds.
  // Beside it the client's own page, drawn from what is typed; its sums come from the server.
  function form(start, offer = null) {
    dirty = false; sure = false; said.textContent = '';
    const was = offer?.request; const on = start.draft.event_date;
    const text = (id, label, value, more = {}) => { const i = el('input'); i.id = id; i.type = 'text'; i.value = value ?? ''; i.maxLength = 200; Object.assign(i, more); return [i, field(label, i)]; };
    const pick = (id, all, value) => { const s = el('select'); if (id) s.id = id; for (const [v, t] of all) s.append(new Option(t, v)); s.value = value ?? ''; return s; };
    const area = (id, value, hint) => { const t = el('textarea'); t.id = id; t.maxLength = 4000; t.value = value || ''; t.placeholder = hint; return t; };
    const part = (title, ...inside) => { const c = el('section', 'offer-part'); c.append(el('h2', 'today-title', title), ...inside); return c; };
    const grid = (...inside) => { const g = el('div', 'offer-two'); g.append(...inside); return g; };
    /** A closed line: its name and, beside it, what it holds now. */
    const folds = [];
    const fold = (id, title, holds, ...inside) => {
      const d = el('details', 'offer-fold'); d.id = id; const now = el('span', 'offer-holds'); const head = el('summary', null, title); head.append(now);
      const show = () => { const [words, lack] = holds(); now.textContent = words; now.classList.toggle('lack', Boolean(lack)); }; folds.push(show); d.append(head, ...inside); return d;
    };

    const client = {}, seller = {}; const inputs = (into, id, rows, from) => rows.map(([k, label, more]) => { const [i, f] = text(`${id}-${k}`, label, from?.[k], more); into[k] = i; return f; });
    const [whoF, ...reach] = inputs(client, 'offer-client', [['name', 'Kellele', { maxLength: 160, autocomplete: 'off', placeholder: 'Ettevõtte või inimese nimi' }], ['contact', 'Kontaktisik'],
      ['phone', 'Telefon', { type: 'tel' }], ['email', 'E-post', { type: 'email' }]], was?.client);
    const invoice = inputs(client, 'offer-client', [['reg_code', 'Registrikood'], ['address', 'Aadress']], was?.client);
    // A client of an earlier offer is typed once: choosing the name brings the rest.
    const known = el('datalist'); known.id = 'offer-clients'; for (const c of start.clients) known.append(new Option([c.contact, c.phone, c.email].filter(Boolean).join(' · '), c.name));
    client.name.setAttribute('list', known.id); let brought = null;
    client.name.addEventListener('input', () => {
      const c = start.clients.find((x) => x.name === client.name.value); const rest = Object.keys(client).filter((k) => k !== 'name');
      const mine = rest.some((k) => client[k].value.trim() && client[k].value !== (brought?.[k] ?? '')); if (mine) return;      // what the person typed is never written over
      for (const k of rest) client[k].value = c?.[k] || ''; brought = c || null;
    });
    const us = inputs(seller, 'offer-seller', [['name', 'Müüja nimi', { maxLength: 160 }], ['reg_code', 'Registrikood'], ['vat_no', 'KMKR number'],
      ['address', 'Aadress'], ['phone', 'Telefon', { type: 'tel' }], ['email', 'E-post', { type: 'email' }], ['bank_account', 'Arvelduskonto']], was?.seller || start.seller);
    const [starts, startsF] = text('offer-starts', 'Algus', was?.starts, { type: 'time' }); const [ends, endsF] = text('offer-ends', 'Lõpp', was?.ends, { type: 'time' });
    const [venue, venueF] = text('offer-venue', 'Toimumiskoht', was?.venue); const kind = pick('offer-service', SERVICE, was?.service);
    const [until, untilF] = text('offer-until', 'Kehtib kuni', was && was.valid_until >= today ? was.valid_until : least(plus(today, 14), on), { type: 'date', min: today, max: on });

    // ---- the events side by side
    const kept = new Map((was?.options || []).map((o) => [o.draft_id, o])); const choices = [];
    const optionRow = (d, fixed) => {
      const tick = el('input'); tick.type = 'checkbox'; tick.checked = fixed || kept.has(d.draft_id); tick.disabled = fixed; tick.dataset.option = d.draft_id;
      const l = el('label', 'check-row'); l.append(tick, el('span', null, `${d.title} · ${d.guests} külalist · ${formatEuro(d.gross_per_guest_cents)} inimene`)); choices.push({ d, tick }); return l;
    };
    const options = el('div'); options.id = 'offer-options'; options.append(optionRow(start.draft, true), ...start.same_day.map((d) => optionRow(d, false)));
    const chosenNow = () => choices.filter((c) => c.tick.checked);

    // ---- extra fees, prices with VAT as everywhere in the office
    const fees = el('div'); fees.id = 'offer-fees'; const feeRows = [];
    const addFee = (from = null, focus = false) => {
      if (feeRows.length >= 10) { said.textContent = 'Kuni 10 lisatasu.'; return; }
      const row = el('div', 'offer-fee'); const [name, nameF] = text(null, 'Lisatasu', from?.name, { maxLength: 160 });
      const [sum, sumF] = text(null, 'Summa KM-ga', from?.gross_cents ? centsToInput(from.gross_cents) : '', { inputMode: 'decimal', placeholder: '0,00' });
      const tax = pick(null, TAX.map(([k]) => [k, `KM ${pct(start.rates[k])}`]).filter(([k], i, all) => all.findIndex((x) => x[1] === all[i][1]) === i || k === from?.tax_category), from?.tax_category || 'standard');
      const model = { name, sum, tax }; const label = field('Käibemaks', tax);
      const off = button('✕', 'secondary-btn catering-off', null, () => { feeRows.splice(feeRows.indexOf(model), 1); row.remove(); dirty = true; draw(); }); off.setAttribute('aria-label', 'Eemalda lisatasu');
      row.append(nameF, sumF, label, off); feeRows.push(model); fees.append(row); if (focus) (from?.name ? sum : name).focus();
    };
    (was?.fees || []).forEach((f) => addFee(f));
    const quick = el('div', 'offer-quick'); quick.setAttribute('role', 'group'); quick.setAttribute('aria-label', 'Lisa tasu');
    for (const [words, name, id] of [['+ Teenindus', 'Teenindus'], ['+ Transport', 'Transport'], ['+ Nõud ja inventar', 'Nõud ja inventar'], ['+ Muu tasu', '', 'offer-fee-add']])
      quick.append(button(words, 'secondary-btn', id || null, () => { addFee(name ? { name } : null, true); dirty = true; }));

    const [advance, advanceF] = text('offer-advance', 'Ettemaks %', String((was?.advance_bp ?? start.advance_bp) / 100).replace('.', ','), { inputMode: 'decimal' });
    const [advanceDay, advanceDayF] = text('offer-advance-until', 'Ettemaks kuni', was?.advance_until && was.advance_until >= today ? was.advance_until : least(plus(today, 7), on), { type: 'date', min: today, max: on });
    const [balance, balanceF] = text('offer-balance', 'Arve tähtaeg, päeva', String(was?.balance_days ?? start.balance_days), { type: 'number', min: 0, max: 90 });
    const intro = area('offer-intro', was?.intro ?? start.intro, 'Tere! Tänan päringu eest…'); const terms = area('offer-terms', was?.terms ?? start.terms, 'Tühistamine, külaliste arvu muutmine, lisatunnid…');
    const [reason, reasonF] = text('offer-reason', 'Miks kinnitatud pakkumist muudetakse', '', { placeholder: 'Näiteks: külalisi 96' });
    const accepted = offer?.versions.some((v) => v.state === 'accepted'); reasonF.hidden = !accepted;
    const shareNow = () => { const v = advance.value.trim(); const bp = /^\d{1,3}(?:[.,]\d{1,2})?$/.test(v) ? Math.round(Number(v.replace(',', '.')) * 100) : v ? null : 0; return bp > 10000 ? null : bp; };
    const values = (from) => Object.fromEntries(Object.entries(from).map(([k, i]) => [k, i.value.trim()]));
    const feesNow = () => feeRows.map((f) => ({ f, name: f.name.value.trim(), cents: parseEuroInput(f.sum.value) })).filter((x) => x.name || x.f.sum.value.trim());

    const firm = fold('offer-us', 'Meie andmed', () => { const lack = [['reg_code', 'registrikood'], ['address', 'aadress'], ['bank_account', 'arvelduskonto']].filter(([k]) => !seller[k].value.trim()).map(([, w]) => w);
      return lack.length ? [`lisa ${lack.join(', ')}`, true] : [seller.name.value]; }, grid(...us), el('p', 'muted', 'Jäävad järgmise pakkumise jaoks meelde.'));
    const paying = fold('offer-pay', 'Kehtivus ja maksmine', () => { const bp = shareNow(); return [[until.value ? `kehtib ${day(until.value)}` : 'kehtivus puudub', bp ? `ettemaks ${pct(bp)}` : 'ettemaksuta', `arve ${balance.value || '?'} päeva`].join(' · '), !until.value || bp === null]; },
      grid(untilF, balanceF, advanceF, advanceDayF));
    const words = fold('offer-words', 'Tekst ja tingimused', () => { const line = (terms.value.trim() || intro.value.trim()).split('\n')[0]; return [line || 'ei ole lisatud']; }, field('Sissejuhatus', intro), field('Tingimused', terms),
      el('p', 'muted', 'Tingimused on sinu enda tekst: programm neid juriidiliselt ei kontrolli.'));
    const bill = fold('offer-invoice', 'Kliendi registrikood ja aadress', () => [[client.reg_code.value.trim(), client.address.value.trim()].filter(Boolean).join(' · ') || 'vajadusel'], grid(...invoice));

    const send = sender(`${P}/offers`); const wrong = (input, why) => { const e = Error(why); e.input = input; return e; };
    const save = button(offer ? 'Salvesta uus versioon' : 'Salvesta pakkumine', 'primary-btn', 'offer-save', async () => {
      said.textContent = ''; sure = false;
      try {
        if (!client.name.value.trim()) throw wrong(client.name, 'Kirjuta kliendi nimi.');
        if (!seller.name.value.trim()) throw wrong(seller.name, 'Kirjuta müüja nimi.');
        const chosen = chosenNow(); if (chosen.length > 3) throw Error('Ühte pakkumisse mahub kuni kolm varianti.');
        const extra = feesNow().map(({ f, name, cents }) => {
          if (!name) throw wrong(f.name, 'Kirjuta, mille eest lisatasu on.');
          if (!cents || cents < 1 || cents > 100000000) throw wrong(f.sum, `${name}: kontrolli summat.`);
          return { name, gross_cents: cents, tax_category: f.tax.value };
        });
        const share = shareNow(); if (share === null) throw wrong(advance, 'Ettemaks on 0–100 %.');
        const later = /^\d{1,2}$/.test(balance.value) && Number(balance.value) <= 90 ? Number(balance.value) : null; if (later === null) throw wrong(balance, 'Arve tähtaeg on 0–90 päeva.');
        if (!until.value) throw wrong(until, 'Vali, mis päevani pakkumine kehtib.');
        if (accepted && !reason.value.trim()) throw wrong(reason, 'Klient on eelmise versiooni kinnitanud. Kirjuta muutmise põhjus.');
        const d = await send({ offer_id: offer?.offer_id ?? null, expected_revision: offer?.latest_revision ?? 0,
          options: chosen.map(({ d: x }) => ({ draft_id: x.draft_id, revision: x.revision })), client: values(client), seller: values(seller),
          valid_until: until.value, starts: starts.value || null, ends: ends.value || null, venue: venue.value.trim(), service: kind.value || null,
          intro: intro.value.trim(), terms: terms.value.trim(), fees: extra, advance_bp: share, advance_until: share ? advanceDay.value || null : null,
          balance_days: later, change_reason: reason.value.trim() });
        dirty = false; box.parentElement?.parentElement?.querySelector(':scope > .inv-kept')?.remove(); sheet(d, `Pakkumine ${d.number} v${d.revision} salvestatud.`);
      } catch (e) { said.textContent = e.message; const shut = e.input?.closest('details'); if (shut) shut.open = true; e.input?.focus(); }
    });

    // ---- the client's page beside it
    const look = el('div', 'offer-look'); look.id = 'offer-look'; look.setAttribute('aria-label', 'Nii näeb klient'); const total = el('strong', 'offer-now'); total.id = 'offer-now'; let sums = null, asked = '', turn = 0, timer = 0;
    function draw() {
      const bp = shareNow() ?? 0; advanceDayF.hidden = !bp; for (const f of folds) f();
      const asks = { options: chosenNow().slice(0, 3).map(({ d: x }) => ({ draft_id: x.draft_id, revision: x.revision })), advance_bp: bp,
        fees: feesNow().filter((x) => x.name && x.cents > 0 && x.cents <= 100000000).map((x) => ({ name: x.name, gross_cents: x.cents, tax_category: x.f.tax.value })) };
      if (JSON.stringify(asks) !== asked) { asked = JSON.stringify(asks); clearTimeout(timer); timer = setTimeout(() => count(asks), sums ? 250 : 0); look.setAttribute('aria-busy', 'true'); }
      paint();
    }
    async function count(asks) {
      const mine = ++turn;
      try { const { data } = await call(`${P}/offers/look`, { method: 'POST', body: asks }); if (mine !== turn) return; sums = data; look.removeAttribute('aria-busy'); paint(); }
      catch (e) { if (mine !== turn) return; asked = ''; sums = null; total.textContent = ''; look.replaceChildren(stateBox('error', errText(e)), button('Proovi uuesti', 'secondary-btn', null, draw)); }
    }
    function paint() {
      if (!sums) return;
      const s = { ...sums, client: { ...values(client), name: client.name.value.trim() || 'Kliendi nimi' }, seller: values(seller), valid_until: until.value || on, starts: starts.value, ends: ends.value,
        venue: venue.value.trim(), service: kind.value || null, intro: intro.value.trim(), terms: terms.value.trim(), advance_bp: shareNow() ?? 0, advance_until: advanceDay.value || on, balance_days: Number(balance.value) || 0 };
      const paper = clientSheet({ sheet: s, number: offer?.number || '', revision: null }, (i) => (s.options.length > 1 ? `Variant ${LETTER[i]}` : 'Menüü')); paper.id = 'offer-draft'; look.replaceChildren(paper);
      total.textContent = s.options.map((o, i) => `${s.options.length > 1 ? `${LETTER[i]} ` : 'Kokku '}${formatEuro(o.gross_cents)}`).join(' · ');
    }

    const head = el('div', 'catering-bar'); head.append(button(offer ? '← Pakkumine' : backText, 'secondary-btn', 'catering-offer-back', goBack(offer ? () => sheet(offer) : back)),
      el('h1', 'section-label', offer ? `Muuda pakkumist ${offer.number}` : `Pakkumine · ${start.draft.title}`));
    const f = el('div', 'offer-form'); f.id = 'offer-form';
    f.append(part('Klient', whoF, known, grid(...reach.slice(0, 2)), reach[2], bill),
      part('Sündmus', el('p', 'muted', `${longDay(on)} ${on.slice(0, 4)} · ${start.draft.guests} külalist`), grid(startsF, endsF, field('Teenindus', kind), venueF)));
    if (start.same_day.length) f.append(part('Variandid', el('p', 'muted', 'Kuni kolm kõrvuti, klient valib ühe.'), options));
    f.append(part('Lisatasud', fees, quick), part('Tavaliselt sama', paying, words, firm,
      ...(start.same_day.length ? [] : [el('p', 'muted', 'Teine variant: ava „Menüü ja hind“ ja vajuta „Tee koopia“ samaks päevaks.')])));
    f.addEventListener('input', () => { dirty = true; sure = false; said.textContent = ''; draw(); }); f.addEventListener('change', draw);
    const foot = el('div', 'offer-foot'); const see = button('Vaata lehte', 'secondary-btn offer-see', 'offer-see', () => look.scrollIntoView({ block: 'start' }));
    foot.append(reasonF, said, total, see, save); const left = el('div', 'offer-left'); left.append(f, foot);
    const page = el('div', 'offer-page'); page.append(left, look);
    box.replaceChildren(head, page); draw(); if (!offer) client.name.focus({ preventScroll: true });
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
    const paper = clientSheet(d, optionName); const acts = el('div', 'offer-acts'); const more = el('div', 'offer-more'); const ask = el('div', 'offer-mark-form');
    const prices = el('input'); prices.type = 'checkbox'; prices.id = 'offer-line-prices'; prices.checked = true; prices.addEventListener('change', () => paper.classList.toggle('no-line-prices', !prices.checked));
    const tick = el('label', 'check-row'); tick.append(prices, el('span', null, 'Näita iga roa hinda'));
    head.append(button(backText, 'secondary-btn', 'catering-offer-back', back), el('h1', 'section-label', `Pakkumine ${d.number} · v${d.revision}`), mark);
    // One step is the next one; the rest is there, but quieter.
    const waits = d.state === 'sent' && !expired;
    acts.append(button('Prindi või salvesta PDF', latest && waits ? 'secondary-btn' : 'primary-btn', 'catering-offer-print', () => printPart(paper, paper.dataset.name)));
    if (latest) {
      if (d.state === 'draft') acts.append(button('Märgi saadetuks', 'secondary-btn', 'offer-sent', () => answer('sent')));
      if (open1) acts[waits ? 'prepend' : 'append'](button('Klient kinnitas', waits ? 'primary-btn' : 'secondary-btn', 'offer-accept', () => answer('accepted')));
      if (open1) more.append(button('Klient loobus', 'secondary-btn', 'offer-decline', () => answer('declined')));
      more.prepend(button('Muuda', 'secondary-btn', 'offer-change', () => change(d)));
      const chosen = d.marks[0]?.kind === 'accepted' ? d.marks[0].draft_id : null;
      s.options.forEach((o, i) => { if (!chosen || o.draft_id === chosen) more.append(button(many ? `Köögileht ${LETTER[i]}` : 'Köögileht', 'secondary-btn', `offer-kitchen-${i}`, () => kitchen(d, o.draft_id))); });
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
    const ours = el('details', 'offer-fold'); ours.id = 'offer-history'; ours.append(el('summary', null, 'Ainult meile: tulemus, versioonid ja märkmed'));
    d.internal.options.forEach((o, i) => ours.append(el('p', null, `${optionName(i)}: ${o.result_cents == null ? 'tulemust ei saa arvestada, kulud on puudu' : `eeldatav tulemus koos lisatasudega ${formatEuro(o.result_cents)}`}`)));
    for (const m of d.marks) ours.append(el('p', null, [`v${m.revision}`, STATES[m.kind], day(m.on_date), m.person, m.note, `märkis ${m.by}`].filter(Boolean).join(' · ')));
    for (const v of d.versions) {
      const row = el('p'); const name = `v${v.revision} · ${when(v.created_at)} · ${v.by} · ${STATES[v.state]}${v.change_reason ? ` · ${v.change_reason}` : ''}`;
      row.append(v.revision === d.revision ? el('strong', null, name) : button(name, 'row-link', `offer-version-${v.revision}`, () => show(d.offer_id, v.revision))); ours.append(row);
    }
    const side = el('aside', 'offer-side'); side.setAttribute('aria-label', 'Järgmine samm'); side.append(acts, ask, more, tick, ours);
    const page = el('div', 'offer-page offer-done'); page.append(paper, side); box.replaceChildren(head, notes, page);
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
  /** Up to four dishes as they look, the one with the most portions first. A picture that does not come leaves no hole. */
  function gallery(s) {
    const seen = new Map(); for (const o of s.options) for (const sec of o.sections) for (const l of sec.lines) if (l.picture && !seen.has(l.picture)) seen.set(l.picture, l.name);
    const all = [...seen].slice(0, 4); if (!all.length) return null;
    const g = el('div', 'offer-photos'); const count = () => { g.dataset.count = String(g.children.length); if (!g.children.length) g.remove(); };
    for (const [id, name] of all) {
      const f = el('figure'); const shown = pictureBox(() => photos(id, false), name); f.append(shown, el('figcaption', null, name)); g.append(f);
      shown.ready.then(() => { if (shown.classList.contains('lost')) { f.remove(); count(); } });
    }
    count(); return g;
  }
  /** The client's page: what it is about first, then how it looks, what is served, what it costs and how to say yes. */
  function clientSheet(d, optionName) {
    const s = d.sheet; const many = s.options.length > 1; const first = s.options[0];
    const paper = el('article', 'offer-sheet offer-client paper'); paper.classList.toggle('offer-many', many); paper.id = 'offer-sheet'; paper.dataset.name = `Pakkumine ${d.number} v${d.revision} ${s.client.name}`;
    const cover = el('header', 'offer-cover'); const top = el('div', 'offer-top');
    top.append(el('p', 'offer-company', s.seller.name), el('p', null, [`Pakkumine ${d.number}`.trim(), d.revision > 1 ? `versioon ${d.revision}` : ''].filter(Boolean).join(' · ')));
    cover.append(top, el('h2', null, many ? 'Teie sündmuse pakkumine' : first.title), el('p', 'offer-for', [s.client.name, s.client.contact].filter(Boolean).join(' · ')));
    const facts = el('dl', 'offer-facts');
    for (const [label, value] of [['Kuupäev', `${longDay(s.event_date)} ${s.event_date.slice(0, 4)}`], ['Kell', hours(s)], ['Seltskond', many ? '' : `${first.guests} külalist`], ['Koht', s.venue], ['Teenindus', s.service ? service(s.service) : '']])
      if (value) { const r = el('div'); r.append(el('dt', null, label), el('dd', null, value)); facts.append(r); }
    cover.append(facts); paper.append(cover);
    const body = el('div', 'offer-body'); paper.append(body); const looks = gallery(s);
    if (s.intro) body.append(el('p', 'offer-words offer-intro', s.intro)); if (looks) body.append(looks);
    if (many) {
      const c = el('div', 'offer-choices');
      s.options.forEach((o, i) => { const x = el('div', 'offer-choice'); x.append(el('p', 'offer-letter', optionName(i)), el('h3', null, o.title), el('strong', 'offer-big', formatEuro(o.menu_gross_per_guest_cents)),
        el('p', null, 'menüü inimese kohta'), el('p', 'offer-choice-sum', `${o.guests} külalist · kokku ${formatEuro(o.gross_cents)}`)); c.append(x); });
      body.append(c);
    }
    s.options.forEach((o, i) => {
      const part = el('section', 'offer-option'); part.dataset.option = o.draft_id; part.append(el('h3', null, many ? `${optionName(i)} · ${o.title}` : 'Menüü')); if (many) part.append(el('p', 'offer-under', `${o.guests} külalist`));
      const t = table('', [['Roog'], ['Summa', 'num line-price']], []); t.tBodies[0].remove(); const ask = [];
      const group = (words) => { const tb = el('tbody'); const h = el('tr', 'offer-section'); const th = el('th', null, words); th.colSpan = 2; th.scope = 'rowgroup'; h.append(th); tb.append(h); t.append(tb); return tb; };
      for (const sec of o.sections) {
        const tb = group(names[sec.section]);
        for (const l of sec.lines) {
          const tr = el('tr'); const name = el('td'); const much = el('span', 'offer-much', l.basis === 'per_guest' ? `${l.count} inimese kohta` : `${l.quantity} portsjonit kokku`); much.append(el('span', 'line-price', ` · ${formatEuro(l.unit_gross_cents)}`));
          name.append(el('strong', 'offer-dish', l.name), much);
          // Nothing known at all is said once below by name; anything known stands beside its dish.
          if (l.allergens.known || l.allergens.contains.length) name.append(el('span', 'offer-marks', `Allergeenid: ${marksOf(l.allergens)}`)); if (!l.allergens.known) ask.push(l.name);
          tr.append(name, el('td', 'num line-price', formatEuro(l.gross_cents))); tb.append(tr);
        }
      }
      if (s.fees.length) { const tb = group('Lisatasud'); for (const f of s.fees) { const tr = el('tr'); const n = el('td'); n.append(el('strong', 'offer-dish', f.name)); tr.append(n, el('td', 'num', formatEuro(f.gross_cents))); tb.append(tr); } }
      part.append(t); if (ask.length) part.append(el('p', 'offer-marks', `Allergeenid täpsustab köök enne kinnitamist: ${[...new Set(ask)].join(', ')}.`));
      const price = el('div', 'offer-price'); const big = el('div', 'offer-price-first');
      big.append(el('p', null, 'Kokku KM-ga'), el('strong', 'offer-big', formatEuro(o.gross_cents)), el('p', null, `Menüü ${formatEuro(o.menu_gross_per_guest_cents)} inimese kohta`));
      price.append(big, figures([['Kokku KM-ta', formatEuro(o.net_cents)], ...o.vat.map((v) => [`Käibemaks ${pct(v.vat_rate_bp)}`, formatEuro(v.vat_cents)]),
        ...(s.advance_bp ? [[`Ettemaks ${pct(s.advance_bp)}, tasuda kuni ${day(s.advance_until)}`, formatEuro(o.advance_cents)]] : []),
        [`${s.advance_bp ? 'Ülejäänu' : 'Tasuda'} ${s.balance_days ? `${s.balance_days} päeva jooksul pärast sündmust` : 'sündmuse päeval'}`, formatEuro(o.balance_cents)]]));
      part.append(price); body.append(part);
    });
    if (s.terms) { const x = el('section', 'offer-terms'); x.append(el('h3', null, 'Tingimused'), el('p', 'offer-words', s.terms)); body.append(x); }
    body.append(el('p', 'offer-marks', 'Köögis võib toit kokku puutuda ka teiste allergeenidega. Erimenüü soovidest andke teada enne kinnitamist.'));
    const yes = el('section', 'offer-yes'); const how = [s.seller.email && `kirjutage ${s.seller.email}`, s.seller.phone && `helistage ${s.seller.phone}`].filter(Boolean).join(' või ');
    yes.append(el('h3', null, `Pakkumine kehtib kuni ${day(s.valid_until)}`), el('p', null, how ? `Kinnitamiseks ${how}.` : 'Kinnitamiseks allkirjastage pakkumine või vastake sellele.'));
    const parties = el('div', 'offer-parties'); parties.append(party('Klient', s.client), party('Müüja', s.seller));
    const signs = el('div', 'paper-signs'); signs.append(el('p', null, `Klient: ${s.client.name}${many ? ' · valitud variant: ____' : ''}`), el('p', null, `Müüja: ${s.seller.name}`));
    const end = el('div', 'offer-end'); end.append(yes, parties, signs); body.append(end); return paper;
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
  open(); return { unsaved: () => dirty, resumed: () => {} };
}
