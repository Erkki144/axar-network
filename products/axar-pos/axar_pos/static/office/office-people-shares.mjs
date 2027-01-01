// What the working time was for: a shift is divided between events and places (#415 W1). The server counts the cost.
// The owner does it among working times; whoever runs a place beside the event, in hours only (``event``: the event it is opened from).
import { onEnter, wrong, wrongField } from './fill.mjs';
import { API, dayOf, eur, hours, hoursText, mondayOf, partSeconds, plusDays, refusal, sameKey, shortDay, span, tools, weekday } from './office-people-kit.mjs';

const KINDS = [['sales_place', 'Müügikoht'], ['production', 'Tootmine'], ['transport', 'Transport'], ['administration', 'Administratsioon']];
const KIND = Object.fromEntries(KINDS);
export const DOING = [['', 'Täpsustamata'], ['preparing', 'Ettevalmistus'], ['cooking', 'Köök'], ['packing', 'Pakkimine'], ['driving', 'Vedu'], ['serving', 'Teenindus'], ['cleaning', 'Koristus']];
const DID = Object.fromEntries(DOING);
const PERIODS = [['day', 'Päev'], ['week', 'Nädal'], ['month', 'Kuu']];
const keyOf = (x) => (x.kind === 'event' ? `event:${x.draft_id}` : `${x.kind}:${x.location_id}`);

/** First day and number of days of the period that holds this day. */
export function periodOf(day, period) {
  if (period === 'day') return [day, 1];
  if (period === 'week') return [mondayOf(day), 7];
  return [`${day.slice(0, 7)}-01`, new Date(Date.UTC(Number(day.slice(0, 4)), Number(day.slice(5, 7)), 0)).getUTCDate()];
}

export function createSharesView({ call, el, stateBox, button, field, errText, hold, event: of = () => null }) {
  const ui = tools(el); let panel = null; let clean = ''; let look = () => ''; let back = null; let period = of() === null ? 'week' : 'day'; let note = null;

  const isOpen = () => Boolean(panel?.isConnected);
  const move = (host) => host.append(panel);
  /** Closes the panel; with typed and unsaved work it stays and asks once more. */
  function close(sure = false) {
    if (!isOpen()) return true;
    if (!sure && look() !== clean) {
      const ask = panel.querySelector('.people-panel-msg');
      ask.replaceChildren(stateBox('warning', 'Jaotus on salvestamata.'), button('Loobu muudatustest', 'secondary-btn', 'people-share-drop', () => close(true)));
      ask.scrollIntoView({ block: 'nearest' }); return false;
    }
    panel.remove(); panel = null; if (back?.isConnected) back.focus({ preventScroll: true }); return true;
  }

  function open(host, data, row, refresh) {
    if (!close()) return;
    back = document.activeElement; const { events, places } = data; const day = dayOf(row.starts_at); const total = row.paid_seconds;
    // The nearest event first: it is what the shift was most likely for.
    const far = (e) => (e.draft_id === of() ? -1 : Math.abs(Date.parse(e.event_date) - Date.parse(day))); const near = [...events].sort((a, b) => far(a) - far(b));
    const title = (e) => `${e.title} · ${shortDay(e.event_date)}`;
    panel = el('aside', 'people-panel people-form-grid'); panel.id = 'people-share-panel'; panel.setAttribute('role', 'dialog'); panel.setAttribute('aria-labelledby', 'people-share-title');
    const name = el('h2', 'people-editor-title', `Milleks töö kulus · ${row.staff}`); name.id = 'people-share-title';
    const head = el('div', 'people-panel-head'); head.append(name, button('Sulge', 'secondary-btn people-panel-close', 'people-share-close', () => close()));
    const parts = el('div', 'people-breaks'); parts.id = 'people-share-parts'; const left = el('p', 'people-length'); left.id = 'people-share-left'; left.setAttribute('aria-live', 'polite');
    const msg = el('div', 'people-panel-msg'); const reason = ui.input('people-share-note', 'text', ''); reason.maxLength = 300; let made = 0;

    function part(value) {
      made += 1; const n = made; const line = el('div', 'people-break people-share-part');
      const what = el('select'); what.id = `people-share-what-${n}`; const none = el('option', null, 'Vali…'); none.value = ''; what.append(none);
      const group = (text, options) => { if (!options.length) return; const g = el('optgroup'); g.label = text; for (const [v, t] of options) { const o = el('option', null, t); o.value = v; g.append(o); } what.append(g); };
      group('Sündmused', near.map((e) => [`event:${e.draft_id}`, title(e)]));
      for (const [kind, text] of KINDS) group(text, places.map((p) => [`${kind}:${p.location_id}`, kind === 'sales_place' ? p.name : `${text} · ${p.name}`]));
      what.value = value.what || '';
      const time = ui.input(`people-share-hours-${n}`, 'text', value.seconds > 0 ? hoursText(value.seconds) : ''); time.inputMode = 'decimal'; time.autocomplete = 'off'; time.placeholder = 'nt 2,5 või 2:30'; time.maxLength = 8;
      const doing = ui.select(`people-share-doing-${n}`, DOING, value.activity || '');
      // The clock counts seconds: hours that nobody rewrote go back exactly as they were.
      const given = time.value; line.share = { what, time, doing, seconds: () => (time.value === given && value.seconds > 0 ? value.seconds : partSeconds(time.value)) };
      const gone = button('✕', 'secondary-btn', `people-share-remove-${n}`, () => { line.remove(); show(); add.focus(); }); gone.setAttribute('aria-label', 'Eemalda see osa'); gone.title = 'Eemalda see osa';
      line.append(field('Mille jaoks', what), field('Tunde', time), field('Töö', doing), gone);
      parts.append(line); show(); return line.share;
    }
    const all = () => [...parts.children].map((x) => x.share);
    const rest = () => total - all().reduce((n, x) => n + (x.seconds() || 0), 0);
    function show() {
      const n = rest(); left.classList.toggle('people-over', n < 0);
      left.textContent = n < 0 ? `Osad on kokku ${hours(-n)} pikemad kui vahetus (${hours(total)}).` : n >= 60 ? `Vahetuses ${hours(total)} · jaotamata ${hours(n)}` : `Kogu vahetus ${hours(total)} on jaotatud.`;
    }
    const add = button('Lisa osa', 'secondary-btn', 'people-share-add', () => part({ seconds: Math.max(0, rest()) }).what.focus());
    function read() {
      const seen = new Set();
      const shares = all().map((x) => {
        if (!x.what.value) throw wrong('Vali, mille jaoks see aeg kulus.', x.what);
        const seconds = x.seconds(); if (!seconds) throw wrong('Sisesta tunnid, näiteks 2,5 või 2:30.', x.time);
        const same = `${x.what.value} ${x.doing.value}`; if (seen.has(same)) throw wrong('Sama töö on kirjas kaks korda. Pane tunnid kokku ühele reale.', x.what); seen.add(same);
        const at = x.what.value.indexOf(':'); const kind = x.what.value.slice(0, at); const id = x.what.value.slice(at + 1);
        return { kind, ...(kind === 'event' ? { draft_id: id } : { location_id: Number(id) }), activity: x.doing.value, seconds };
      });
      if (rest() < 0) throw wrong('Osad on kokku pikemad kui vahetus.', all().at(-1).time);
      return { series_id: row.series_id, work_revision: row.work_revision, expected_revision: row.share_revision, shares, note: reason.value.trim() };
    }
    const keys = sameKey();
    async function save() {
      msg.replaceChildren(); let body;
      try { body = read(); } catch (e) { msg.replaceChildren(stateBox('error', e.message)); if (e.input) wrongField(e.input); return; }
      await hold(async () => {
        try {
          await call(`${API}/work-shares`, { method: 'POST', body: { ...body, request_key: keys.of(body) } });
          keys.done(); clean = look(); close(true); note = stateBox('ok', `${row.staff}: jaotus salvestatud.`); await refresh();
        } catch (e) {
          msg.replaceChildren(stateBox('error', refusal(e.message) || errText(e)));
          if (e.message?.includes('work changed')) msg.append(button('Ava uus seis', 'secondary-btn', 'people-share-again', () => { close(true); return refresh(); }));
        }
      });
    }
    // One press for the usual case: the whole shift was for one event.
    const quick = el('div', 'people-chips');
    for (const e of near.filter((x) => far(x) <= 2 * 86400000).slice(0, 4)) quick.append(button(`Kogu vahetus: ${title(e)}`, 'secondary-btn people-chip', null, () => { parts.replaceChildren(); part({ what: `event:${e.draft_id}`, seconds: total }); }));
    const actions = el('div', 'people-panel-actions'); actions.append(left, button('Salvesta jaotus', 'primary-btn', 'people-share-save', save));
    panel.append(head, el('p', 'muted', `${weekday(day)} ${shortDay(day)} ${span(row.starts_at, row.ends_at)} · ${row.place} · ${row.position}`), quick, parts, add, field('Märkus (valikuline)', reason), actions, msg);
    panel.addEventListener('keydown', (e) => { if (e.key === 'Escape') { e.stopPropagation(); close(); } });
    parts.addEventListener('input', show); onEnter(panel, save); host.append(panel);
    const own = near.filter((e) => e.draft_id === of()); if (!own.length) own.push(...near.filter((e) => e.event_date === day));
    if (row.shares.length) for (const x of row.shares) part({ ...x, what: keyOf(x) });
    else part({ seconds: total, what: own.length === 1 ? `event:${own[0].draft_id}` : '' });
    show(); look = () => JSON.stringify([...panel.querySelectorAll('input, select')].map((x) => x.value)); clean = look();
    const first = all()[0]; (first.what.value ? first.time : first.what).focus({ preventScroll: true });
  }

  async function render(box, { day, refresh, alive }) {
    const beside = of() !== null; const [first, days] = periodOf(day, period);
    const { data } = await call(beside ? `${API}/work-hours?date_from=${first}&days=${days}` : `${API}/work-costs?date_from=${first}&days=${days}`);
    if (!alive()) return;
    const pick = ui.select('people-share-period', PERIODS, period); pick.addEventListener('change', () => { if (!close()) { pick.value = period; return; } period = pick.value; hold(refresh); });
    const bar = el('div', 'people-bar'); bar.append(field('Periood', pick));
    const said = el('div'); if (note) { said.append(note); note = null; }
    const whole = beside ? data.shifts.reduce((n, r) => n + (r.paid_seconds || 0), 0) : data.carriers.reduce((n, c) => n + c.paid_seconds, 0); const event = (id) => data.events.find((e) => e.draft_id === id);
    const place = (id) => data.places.find((p) => p.location_id === id)?.name || '';
    const label = (x) => (x.kind === 'unallocated' ? 'Jaotamata' : x.kind === 'elsewhere' ? 'Mujal' : x.kind === 'event' ? event(x.draft_id)?.title || 'Sündmus' : `${KIND[x.kind]} · ${place(x.location_id)}`);
    box.append(ui.heading('Milleks tööaeg kulus', 'share'), el('p', 'muted', `${shortDay(first)}${days > 1 ? `–${shortDay(plusDays(first, days - 1))}` : ''} · ${hours(whole)}. ${beside ? 'Vahetuse pikkust jaotus ei muuda.' : 'Tööaega ja palka jaotus ei muuda.'}`), bar, said);
    if (!data.shifts.length) { box.append(el('p', 'muted', 'Sellel ajal ei ole registreeritud tööaega.')); return; }
    const cost = (c) => (c.employer_cost_cents == null ? 'Puudub palgatingimus' : c.status === 'estimate' ? `${eur(c.employer_cost_cents)} (hinnang)` : eur(c.employer_cost_cents));
    if (!beside) box.append(ui.table(['Mille jaoks', 'Tunnid', 'Tööandja kulu', 'Osa ajast'], data.carriers.map((c) => [el('strong', null, label(c)), hours(c.paid_seconds), cost(c), whole ? `${Math.round((c.paid_seconds / whole) * 100)}%` : '—']), 'people-share-costs'));
    const rows = [...data.shifts].sort((a, b) => b.to_review - a.to_review).map((r) => {
      const who = el('div', 'people-who'); who.append(el('strong', null, r.staff), el('span', 'muted', `${r.place} · ${r.position}`));
      const when = dayOf(r.starts_at); const what = el('div', 'people-share-said');
      if (r.to_review) what.append(el('span', 'people-over', 'Vahetust lühendati. Vaata jaotus üle.'));
      for (const x of r.shares) what.append(el('span', null, `${label(x)}${x.activity ? ` (${DID[x.activity].toLocaleLowerCase('et-EE')})` : ''} ${hours(x.seconds)}`));
      if (r.left_seconds >= 60 && !r.to_review) what.append(el('span', 'muted', `Jaotamata ${hours(r.left_seconds)}`));
      const act = r.locked ? el('span', 'muted', 'Osa on mujal: muudab omanik') : r.ends_at && r.paid_seconds ? button(r.shares.length ? 'Muuda' : 'Jaga', r.to_review ? 'primary-btn' : 'secondary-btn', `people-share-${r.series_id}`, () => open(box, data, r, refresh)) : el('span', 'muted', r.ends_at ? '' : 'Töö kestab');
      act.dataset.shift = r.series_id;
      if (act.matches('button')) act.setAttribute('aria-label', `${act.textContent}: ${r.staff}, ${weekday(when)} ${shortDay(when)}`);
      return [who, `${weekday(when)} ${shortDay(when)} ${span(r.starts_at, r.ends_at).replace(/(\d\d:\d\d):\d\d/g, '$1')}`, r.paid_seconds == null ? '—' : hours(r.paid_seconds), what, act];
    });
    box.append(el('h3', 'today-title', 'Vahetused'), ui.table(['Töötaja', 'Vahetus', 'Tunnid', 'Jaotus', ''], rows, 'people-share-shifts'));
  }
  /** The arrows beside the day go by the period that is looked at. */
  const step = (day, n) => (period === 'day' ? plusDays(day, n) : period === 'week' ? plusDays(mondayOf(day), 7 * n) : periodOf(plusDays(periodOf(day, period)[0], n < 0 ? -1 : 31), period)[0]);
  return { render, close, isOpen, move, step, unsaved: () => isOpen() && look() !== clean };
}
