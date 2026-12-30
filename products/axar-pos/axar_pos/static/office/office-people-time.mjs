// The day's working time: plan and actual side by side, one line per shift, what needs a person first.
import { wrongField } from './fill.mjs';
import { API, cutOff, hours, inParts, meet, readable, refusal, sameKey, span, STATUS, tools } from './office-people-kit.mjs';

const FITS = 10;          // minutes: a start and an end this near to the plan go together in one press
const minutes = (a, b) => Math.round((Date.parse(a) - Date.parse(b)) / 60000);
const signed = (n) => (n === 0 ? '0 min' : `${n > 0 ? '+' : '−'}${Math.abs(n)} min`);

export function createTimeView({ call, el, stateBox, button, field, errText, editor, canClock, hold }) {
  const ui = tools(el); let note = null; const keys = new Map();
  const keyOf = (id, data) => { if (!keys.has(id)) keys.set(id, sameKey()); return keys.get(id).of(data); };

  async function render(box, { base, day, refresh, alive }) {
    const { staff, locations, positions } = base; const watched = Boolean(canClock?.());
    const [{ data: work }, { data: seen }, { data: punches }] = await Promise.all([
      call(`${API}/work?business_date=${day}`), call(`${API}/portal-status`),
      watched ? call(`${API}/clock-review?day=${day}`) : { data: [] }]);
    if (!alive()) return;
    const name = (id) => staff.find((p) => p.id === id)?.display_name || id;
    const place = (id) => locations.find((l) => l.id === id)?.name || id;
    const plans = work.filter((r) => r.kind === 'plan'); const actual = work.filter((r) => r.kind === 'attendance'); const now = new Date().toISOString();
    const overlap = (p, r) => p.staff_id === r.staff_id && p.status !== 'cancelled' && meet(p.starts_at, p.ends_at || now, r.starts_at, r.ends_at || now);
    const used = new Set();
    const planOf = (r) => { const p = plans.find((x) => !used.has(x.series_id) && (x.id === r.plan_revision_id || overlap(x, r))); if (p) used.add(p.series_id); return p || null; };
    const lines = [];
    for (const c of punches) {
      const done = actual.find((r) => r.series_id === c.work_series_id) || null; if (done) used.add(done.series_id);
      lines.push({ clock: c, work: done, plan: c.status === 'held' || c.status === 'explained' ? null : planOf(c) });
    }
    for (const r of actual) if (!used.has(r.series_id)) lines.push({ work: r, plan: r.status === 'cancelled' ? null : planOf(r) });
    for (const p of plans) if (!used.has(p.series_id)) lines.push({ plan: p });
    const need = (x) => (x.clock && ['unreviewed', 'held', 'inconsistent'].includes(x.clock.status) ? 0 : x.work?.status === 'draft' ? 1 : !x.work && !x.clock ? 2 : x.clock?.status === 'open' ? 3 : 4);
    const who = (x) => name((x.clock || x.work || x.plan).staff_id);
    lines.sort((a, b) => need(a) - need(b) || who(a).localeCompare(who(b), 'et-EE'));

    const reopen = async (text, kind = 'ok') => { note = stateBox(kind, text); await refresh(); };
    const open = (o) => editor.open({ host: box, data: base, day, saved: () => reopen('Salvestatud.'), ...o });
    async function approveClock(items) {
      const said = box.querySelector('#people-time-note'); said.replaceChildren();
      const data = await inParts(async (part) => (await call(`${API}/clock-approve`, { method: 'POST', body: { items: part } })).data, items, (text) => said.replaceChildren(el('p', 'muted', text)));
      const why = data.refused.map((r) => { const c = punches.find((x) => x.source_id === items[r.index].source_id); return `${name(c.staff_id)}: ${refusal(r.reason) || r.reason}`; });
      await reopen(`Kinnitatud ${data.saved}.${why.length ? ` Kinnitamata ${why.length}: ${why.join(' ')}` : ''}`, why.length ? 'warning' : 'ok');
    }
    const clockItem = (c, more = {}) => { const data = { source_id: c.source_id, source_hash: c.source_hash, action: 'attendance_draft', breaks_paid: [], ...more }; return { ...data, request_key: keyOf(c.source_id, data) }; };
    const fits = lines.filter(({ clock: c, plan: p }) => c?.status === 'unreviewed' && p && c.position_id && c.location_id === p.location_id && !(c.breaks || []).length
      && Math.abs(minutes(c.starts_at, p.starts_at)) <= FITS && Math.abs(minutes(c.ends_at, p.ends_at)) <= FITS);

    function act(x) {
      const cell = el('div', 'people-act'); const c = x.clock; const w = x.work; const msg = el('div'); let wrongOne = null;
      const tryIt = async (work) => { msg.replaceChildren(); await hold(async () => { try { await work(); } catch (e) { msg.replaceChildren(stateBox('error', refusal(e.message) || errText(e))); } }); if (wrongOne) { wrongField(wrongOne); wrongOne = null; } };
      if (c?.status === 'unreviewed') {
        const pauses = (c.breaks || []).map((b, n) => { const s = ui.select(`clock-break-${c.source_id}-${n}`, [['', 'Vali…'], ['paid', 'Tasustatud'], ['unpaid', 'Tasustamata']]); cell.append(field(`Paus ${span(b.start, b.end)}`, s)); return s; });
        let job = null; let why = null;
        if (!c.position_id) {
          job = ui.select(`clock-review-job-${c.source_id}`, [['', 'Vali amet'], ...positions.filter((p) => p.active).map((p) => [p.id, p.name])]);
          why = ui.input(`clock-note-${c.source_id}`); why.maxLength = 300; cell.append(field('Amet', job), field('Selgitus', why));
        }
        cell.append(button('Kinnita', 'primary-btn', `clock-review-${c.source_id}`, () => tryIt(async () => {
          const empty = [...pauses, job, why].find((f) => f && !f.value.trim());
          if (empty) { wrongOne = empty; throw Error(empty === job ? 'Vali amet.' : empty === why ? 'Kellal ametit ei valitud. Lisa selgitus.' : 'Määra iga pausi kohta, kas see on tasustatud.'); }
          await approveClock([clockItem(c, { breaks_paid: pauses.map((s) => s.value === 'paid'), ...(job ? { position_id: job.value, note: why.value.trim() } : {}) })]);
        })));
      } else if (c?.status === 'held') {
        const why = ui.input(`clock-note-${c.source_id}`); why.maxLength = 300;
        cell.append(field('Selgitus (töötunde ei loo)', why), button('Märgi selgitatuks', 'secondary-btn', `clock-held-${c.source_id}`, () => tryIt(async () => {
          if (why.value.trim().length < 3) { wrongOne = why; throw Error('Lisa selgitus.'); }
          const data = { source_id: c.source_id, source_hash: c.source_hash, action: 'held_explained', note: why.value.trim() };
          await call(`${API}/clock-review`, { method: 'POST', body: { ...data, request_key: keyOf(c.source_id, data) } }); await reopen('Selgitus salvestatud.');
        })));
      }
      if (w?.status === 'draft' && w.ends_at) cell.append(button('Kinnita', 'primary-btn', null, () => tryIt(async () => {
        const data = { staff_id: w.staff_id, location_id: w.location_id, position: w.position, position_id: w.position_id, kind: 'attendance', status: 'approved',
          starts_at: w.starts_at, ends_at: w.ends_at, breaks: w.breaks, series_id: w.series_id, expected_revision: w.revision };
        await call(`${API}/work`, { method: 'POST', body: { ...data, request_key: keyOf(w.series_id, data) } }); await reopen('Tööaeg kinnitatud.');
      })));
      if (w && w.status !== 'cancelled') cell.append(button('Muuda', 'secondary-btn', null, () => open({ row: w })));
      if (!w && !c && x.plan) {
        const p = x.plan;
        if (p.status !== 'cancelled' && p.starts_at < now) cell.append(button('Lisa tööaeg', p.ends_at < now ? 'primary-btn' : 'secondary-btn', null, () => open({ kind: 'attendance', prefill: { ...p, ends_at: p.ends_at < now ? p.ends_at : null } })));
        if (p.status !== 'cancelled') cell.append(button('Muuda plaani', 'secondary-btn', null, () => open({ row: p })));
      }
      cell.append(msg); return cell;
    }
    function state(x) {
      const c = x.clock; const w = x.work;
      if (c?.status === 'open') return 'Tööl · kellast';
      if (c?.status === 'unreviewed') return 'Ootab kinnitust';
      if (c?.status === 'held') return 'Vajab selgitust';
      if (c?.status === 'explained') return 'Selgitatud';
      if (c?.status === 'inconsistent') return 'Vastuolu: kinnitatud aeg erineb kellast';
      if (w) return w.ends_at ? (w.status === 'draft' ? 'Mustand' : STATUS[w.status]) : 'Tööl';
      const p = x.plan; const s = seen.find((r) => r.series_id === p.series_id);
      if (p.status === 'cancelled') return s?.acknowledged_at ? 'Tühistamine kinnitatud' : 'Tühistatud';
      const told = p.status === 'draft' ? 'Mustand' : s?.acknowledged_at ? 'Töötaja kinnitas' : 'Avaldatud';
      return p.starts_at > now ? `Tulekul · ${told}` : `Tööaeg registreerimata · ${told}`;
    }
    // The clock counts seconds; a person reads minutes. The exact time is there when it is asked for.
    const brief = (r) => { const exact = span(r.starts_at, r.ends_at); const t = el('span', 'people-span', exact.replace(/(\d\d:\d\d):\d\d/g, '$1')); t.title = exact; return t; };
    const rows = lines.map((x) => {
      const c = x.clock; const real = x.work || (c && c.status !== 'held' && c.status !== 'explained' ? c : null); const main = real || c || x.plan; const p = x.plan;
      const person = el('div', 'people-who'); person.append(el('strong', null, name(main.staff_id)), el('span', 'muted', `${place(main.location_id)} · ${main.position || main.position_name || 'amet valimata'}`));
      const did = el('div'); did.append(real ? brief(real) : c ? readable(c.starts_at) : '—');
      if (c?.reason) { const odd = el('span', 'muted', ' kella vajutus ei sobinud järjekorda'); odd.title = c.reason; did.append(odd); }
      let gap = '—';
      if (p && real) {
        const a = minutes(real.starts_at, p.starts_at); const b = real.ends_at ? minutes(real.ends_at, p.ends_at) : 0;
        if (!a && !b) gap = 'Klapib';
        else { gap = el('div', 'people-gap'); gap.append(el('span', null, `algus ${signed(a)}`)); if (real.ends_at) gap.append(el('span', null, `lõpp ${signed(b)}`)); }
      }
      return [person, p ? brief(p) : 'Plaanita', did, gap, state(x), act(x)];
    });
    const waits = lines.filter((x) => need(x) < 2).length;
    // a published shift that is over and has no time at all: nobody is paid for it until somebody says what happened
    const missing = lines.filter((x) => !x.work && !x.clock && x.plan && x.plan.status === 'approved' && x.plan.ends_at < now).length;
    const ok = actual.filter((r) => r.status === 'approved' && r.ends_at);
    const paid = ok.reduce((n, r) => n + (Date.parse(r.ends_at) - Date.parse(r.starts_at)) / 1000 - r.breaks.filter((b) => !b.paid).reduce((m, b) => m + (Date.parse(b.end) - Date.parse(b.start)) / 1000, 0), 0);
    const head = ui.heading('Tegelik tööaeg', 'work'); const bar = el('div', 'people-bar'); bar.id = 'people-section-clock';
    if (fits.length) bar.append(button(`Kinnita kõik plaaniga klappivad (${fits.length})`, 'primary-btn', 'people-time-approve-all', () => hold(async () => {
      try { await approveClock(fits.map((x) => clockItem(x.clock))); } catch (e) { box.querySelector('#people-time-note').replaceChildren(stateBox('error', cutOff(e, fits.length, errText(e)))); }
    })));
    bar.append(button('Lisa tööaeg käsitsi', 'secondary-btn', 'people-time-add', () => open({ kind: 'attendance' })));
    const said = el('div'); said.id = 'people-time-note'; if (note) { said.append(note); note = null; }
    box.append(head, el('p', 'muted', `Ootab sind ${waits}${missing ? ` · tööaeg registreerimata ${missing}` : ''} · kinnitatud ${ok.length} vahetust, ${hours(paid)}.${fits.length ? ` Klapib: algus ja lõpp kuni ${FITS} minutit plaanist, pausideta. Kinnitatakse kella aeg, mitte plaan.` : ''}`), bar, said,
      rows.length ? ui.table(['Töötaja', 'Plaan', 'Tegelik', 'Vahe plaaniga', 'Seis', ''], rows, 'people-work')
        : el('p', 'muted', 'Sellel päeval ei ole vahetusi ega registreeritud tööaega.'));
    if (!watched) box.append(el('p', 'muted', 'Kella vajutused on näha päris sisselogimisega kontoris.'));
  }
  return { render };
}
