// CATERING (#408): the list of events, the menu and cost of one event, the client's page of a saved version.
// An internal estimate until somebody confirms it: no booking, invoice, stock or money is written here.
import { formatEuro } from '../one/format.mjs';
import { shortDay, day as dayText } from '../one/dates.mjs';
import { createEditor } from './catering-editor.mjs';
import { offerWords, renderOffer } from './catering-offer.mjs';
import { missingWords } from './catering-result.mjs';

export { displayScaledInteger } from './catering-result.mjs';
const P = '/api/v1/inventory/catering', OFFER = '/pakkumine';

export function createCateringOffice(ui) {
  const { call, el, stateBox, button, field, errText } = ui;
  let when = 'upcoming', asked = '';
  let now = null;                                          // what is being written: { page, work, at } where work knows if it is unsaved
  // Where the person is: null the list, 'uus' a new event, a number an event, number/pakkumine its offer. It stands in the
  // address too, so Back on a phone goes one step back and a reload stays.
  let place = null, made = null;                           // made: the event the last new one became
  const go = (to, instead = false) => { place = to; if (now) now.at = to; ui.opened(to, instead); };
  const saved = (id) => { if (place === 'uus') { made = id; go(id, true); } };

  /** ``open``: where to go straight to (see place). */
  async function render(body, open = place) {
    // Looking at another view does not lose what was typed: the same page comes back, with what it had.
    if (now?.work.unsaved()) {
      const { page, work } = now; const bar = el('div', 'inv-kept'); bar.id = 'catering-kept'; bar.setAttribute('role', 'status');
      bar.append(el('span', null, 'Sinu pooleli töö on alles. See ei ole veel salvestatud.'),
        button('Loobu ja ava sündmused', 'secondary-btn', 'catering-start-over', () => { now = null; return render(body, null); }));
      body.replaceChildren(bar, page); work.resumed(); return;
    }
    now = null;
    body.replaceChildren(el('div', 'section-label', 'Catering · sündmused'), el('p', 'muted', 'Laadin sündmusi…'));
    let base;
    try {
      const [offers, warehouses, meta, menus] = await Promise.all([call('/api/v1/inventory/offers'), call('/api/v1/inventory/warehouses'),
        call(`${P}/meta`), call(`${P}/menus`)]);
      base = { offers: offers.data, warehouses: warehouses.data.filter((x) => x.can_receive), meta: meta.data, menus: menus.data };
    } catch (e) {
      if (body.isConnected) body.replaceChildren(stateBox('error', errText(e)), button('Proovi uuesti', 'secondary-btn', 'catering-retry', () => render(body, open)));
      return;
    }
    if (body.isConnected) { if (open) edit(body, base, open === 'uus' ? {} : open.endsWith(OFFER) ? { offer: open.slice(0, -OFFER.length) } : { id: open }); else await list(body, base); }
  }

  function edit(body, base, start) {
    if (!start.id && !start.offer) made = null;
    now = null; go(start.offer ? start.offer + OFFER : start.id || 'uus');
    const page = el('div'); body.replaceChildren(page);
    const leave = (id = null) => { const at = page.parentElement; now = null; if (at) render(at, id); };          // the page may stand in a newer body by now
    const offer = (id) => {
      page.parentElement?.querySelector(':scope > .inv-kept')?.remove();
      go(id + OFFER);
      now = { page, at: place, work: renderOffer(ui, page, { draftId: id, today: base.meta.today, back: () => leave(start.offer ? null : id), backText: start.offer ? '← Sündmused' : '← Menüü ja hind' }) };
    };
    if (start.offer) { offer(start.offer); return null; }
    const editor = createEditor(ui, base, { back: () => leave(), offer, saved, copied: () => { made = null; go('uus'); } });
    now = { page, at: place, work: editor }; return editor.show(page, start);
  }

  async function list(body, base) {
    go(null);
    const box = el('div', 'catering-workspace'); box.id = 'catering';
    const add = button('+ Uus sündmus', 'primary-btn', 'catering-draft-new', () => edit(body, base, {}));
    const head = el('div', 'catering-bar'); head.append(el('h1', 'section-label', 'Catering · sündmused'), add);
    const find = el('input'); find.id = 'catering-draft-search'; find.type = 'search'; find.placeholder = 'Sündmuse nimi'; find.value = asked;
    const turns = el('div', 'catering-turn'); turns.setAttribute('role', 'group'); turns.setAttribute('aria-label', 'Millised sündmused');
    for (const [k, label] of [['upcoming', 'Tulevased'], ['past', 'Möödunud']]) {
      const b = button(label, `category-btn${when === k ? ' active' : ''}`, `catering-when-${k}`, () => {
        when = k; for (const x of turns.children) { const on = x.id === `catering-when-${k}`; x.classList.toggle('active', on); x.setAttribute('aria-pressed', String(on)); }
        return load();
      });
      b.setAttribute('aria-pressed', String(when === k)); turns.append(b);
    }
    const bar = el('div', 'catering-bar'); bar.append(turns, field('Otsi', find));
    const rows = el('div', 'catering-events'); rows.id = 'catering-events'; rows.setAttribute('aria-live', 'polite');
    box.append(head, bar, rows, menuList(body, base)); body.replaceChildren(box);
    if (!base.warehouses.length) { add.disabled = true; box.prepend(stateBox('error', 'Sinu kohas ei ole ladu seadistatud. Lisa see enne: Ladu → Seaded.')); }
    let turn = 0, timer = 0;
    find.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(load, 250); });
    async function load() {
      const mine = ++turn; asked = find.value.trim();
      try {
        const { data } = await call(`${P}/drafts?when=${when}&q=${encodeURIComponent(asked)}`);
        if (mine !== turn || !rows.isConnected) return;
        rows.replaceChildren(...data.map((d) => eventRow(d, () => edit(body, base, { id: d.draft_id }), () => edit(body, base, { offer: d.draft_id }))));
        if (!data.length) rows.append(stateBox('empty', asked ? 'Sellise nimega sündmust ei leitud.'
          : when === 'past' ? 'Möödunud sündmusi ei ole.' : 'Tulevasi sündmusi ei ole. Alusta nupust „Uus sündmus“.'));
      } catch (e) { if (mine === turn && rows.isConnected) rows.replaceChildren(stateBox('error', errText(e)), button('Proovi uuesti', 'secondary-btn', null, load)); }
    }
    await load();
  }

  /** One event: when, what and for whom, what it is worth, how far its offer is, and the way straight to that offer. */
  function eventRow(d, open, openOffer) {
    const row = el('article', 'catering-event event-row'); row.dataset.draft = d.draft_id;
    const on = el('span', 'event-date'); on.title = dayText(d.event_date); const [weekday, date] = shortDay(d.event_date).split(', '); on.append(el('strong', null, date), el('small', null, weekday));
    const name = button(d.title, 'row-link', null, open); name.dataset.open = d.draft_id;
    const priced = d.net_cents != null; const full = priced && !d.missing_costs.length;
    const what = el('div', 'event-what'); what.append(name, el('span', 'muted', [d.offer?.client, `${d.guests} külalist`].filter(Boolean).join(' · ')));
    const worth = el('div', 'event-worth'); worth.append(el('strong', 'num', priced ? formatEuro(d.gross_cents) : 'Hind puudub'));
    if (priced) worth.append(el('span', 'muted num', `${formatEuro(d.gross_per_guest_cents)} inimene`));
    const ours = el('span', full ? 'event-ours num' : 'event-ours muted', full ? `Tulemus ${formatEuro(d.estimated_result_cents)}` : 'Tulemus arvutamata');
    if (!full) ours.title = `Puudub: ${missingWords(d.missing_costs, priced)}`;
    const stands = el('div', 'event-offer'); const o = d.offer;
    if (o) {
      const pill = el('span', 'offer-state', offerWords(o)); pill.dataset.state = o.expired ? 'expired' : o.state === 'accepted' && !o.chosen ? 'declined' : o.state;
      stands.append(pill, el('small', 'muted', o.state === 'sent' && !o.expired ? `${o.number} · kehtib ${shortDay(o.valid_until)}` : o.number));
    }
    if (o || priced) { const go = button(o ? 'Ava pakkumine' : 'Tee pakkumine', 'secondary-btn', null, openOffer); go.dataset.offer = d.draft_id; go.setAttribute('aria-label', `${go.textContent}: ${d.title}`); row.append(on, what, worth, ours, stands, go); }
    else row.append(on, what, worth, ours, stands, el('span'));
    return row;
  }

  /** The saved menus: what is in each, and one press to an event with it. */
  function menuList(body, base) {
    const box = el('details', 'offer-fold catering-card catering-menus'); box.id = 'catering-menus';
    box.append(el('summary', null, `Menüümallid (${base.menus.length})`));
    if (!base.menus.length) box.append(el('p', 'muted', 'Malle ei ole veel. Pane sündmuses menüü kokku ja vajuta „Salvesta menüü mallina“.'));
    for (const m of base.menus) box.append(menuRow(m, body, base));
    return box;
  }

  const SHOWN = 6;                                         // so many dishes are named in the list; the rest are counted
  function menuRow(m, body, base) {
    const row = el('article', 'saved-menu'); row.dataset.menu = m.menu_id;
    const sold = m.lines.filter((l) => l.sold).map((l) => l.name); const gone = m.lines.filter((l) => !l.sold).map((l) => l.name);
    const what = el('div', 'event-what');
    what.append(el('strong', null, m.name), el('span', null, sold.slice(0, SHOWN).join(' · ') + (sold.length > SHOWN ? ` ja veel ${sold.length - SHOWN}` : '')));
    if (gone.length) what.append(el('span', 'saved-menu-gone', `Enam ei müüda: ${gone.join(', ')}`));
    if (m.location_name || base.meta.places.length > 1) what.append(el('span', 'muted', m.location_name || 'Kogu ettevõte'));
    const acts = el('div', 'saved-menu-acts'); const said = el('span', 'dialog-error'); said.setAttribute('role', 'alert');
    const start = button('Alusta sündmust', 'secondary-btn', null, () => edit(body, base, { menu: m })); start.setAttribute('aria-label', `Alusta sündmust menüüga: ${m.name}`);
    start.disabled = !sold.length || !base.warehouses.length;
    acts.append(start);
    if (m.may_change) {
      const key = crypto.randomUUID();
      const keep = button('Jäta alles', 'secondary-btn', null, () => { ask(false); off.focus(); });
      const sure = button('Eemalda mall', 'secondary-btn', null, async () => {
        said.textContent = '';
        try {
          await call(`${P}/menus`, { method: 'POST', body: { menu_id: m.menu_id, expected_revision: m.revision, request_key: key, location_id: m.location_id,
            name: m.name, active: false, lines: m.lines.map(({ name: _n, sold: _s, ...ln }) => ln) } });
          await render(body, null); body.querySelector('#catering-menus').open = true;
        } catch (e) { said.textContent = errText(e); }
      });
      const off = button('Eemalda…', 'secondary-btn', null, () => { ask(true); keep.focus(); }); off.setAttribute('aria-label', `Eemalda mall: ${m.name}`);
      const ask = (on) => { start.hidden = off.hidden = on; sure.hidden = keep.hidden = !on; said.textContent = ''; };
      acts.append(off, keep, sure); ask(false);
    }
    row.append(what, acts, said); return row;
  }
  return { render, unfinished: () => Boolean(now?.work.unsaved()),
    show: (to) => { place = to === 'uus' && made ? made : to; }, openId: () => (now?.work.unsaved() ? now.at : place) };
}
