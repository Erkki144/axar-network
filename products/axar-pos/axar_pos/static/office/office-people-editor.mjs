// One shift, planned or worked, edited beside the page it belongs to. The buttons say what happens; the server decides if it may.
import { onEnter, wrong, wrongField } from './fill.mjs';
import { API, clock, clockText, dayOf, hours, instant, jobNamed, plusDays, readable, refusal, sameKey, shortDay, span, STATUS, tools, wall, weekday } from './office-people-kit.mjs';

export function createShiftEditor({ call, el, stateBox, button, field, errText, hold }) {
  const ui = tools(el);
  let panel = null; let clean = ''; let look = () => ''; let back = null;

  const isOpen = () => Boolean(panel?.isConnected);
  /** Closes the panel; with typed and unsaved work it stays and asks once more. */
  function close(sure = false) {
    if (!isOpen()) return true;
    if (!sure && look() !== clean) {
      const ask = panel.querySelector('.people-panel-msg');
      ask.replaceChildren(stateBox('warning', 'Vahetus on salvestamata.'), button('Loobu muudatustest', 'secondary-btn', 'people-work-drop', () => close(true)));
      ask.scrollIntoView({ block: 'nearest' }); return false;
    }
    panel.remove(); panel = null; if (back?.isConnected) back.focus({ preventScroll: true }); return true;
  }

  /** The page behind was drawn again: the panel moves to it with everything that is typed. */
  function move(host) { host.append(panel); }

  /** o: {host, data:{people, locations, positions, terms, planning}, kind, row, staff, day, place, week, usual, prefill, saved(result)} */
  function open(o) {
    if (!close()) return;
    back = document.activeElement;
    const { people, locations, positions, terms, planning } = o.data; const row = o.row || null;
    const kind = row?.kind || o.kind; const plan = kind === 'plan'; const start0 = row || o.prefill || null;
    const who = row ? people.find((p) => p.id === row.staff_id)?.display_name || row.staff_id : null;
    panel = el('aside', 'people-panel people-form-grid'); panel.id = 'people-panel'; panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-labelledby', 'people-edit-title');
    const title = el('h2', 'people-editor-title', row ? `${plan ? 'Muudad vahetust' : 'Muudad tööaega'} · ${who}` : plan ? 'Uus vahetus' : 'Lisa tegelik tööaeg');
    title.id = 'people-edit-title';
    const staff = row ? ui.select('people-work-staff', [[row.staff_id, who]], row.staff_id)
      : ui.select('people-work-staff', people.filter((p) => p.active).map((p) => [p.id, p.display_name]), o.staff || o.prefill?.staff_id);
    staff.disabled = Boolean(row);
    const place = ui.select('people-work-place', [['', 'Vali müügikoht'], ...locations.map((l) => [l.id, l.name])], '');
    const job = ui.input('people-work-job'); job.maxLength = 80; job.autocomplete = 'off';
    const chips = el('div', 'people-chips'); const newJob = el('div');
    const date = ui.input('people-work-date', 'date', start0 ? dayOf(start0.starts_at) : o.day);
    const mins = (n) => `${String(Math.floor(n / 60) % 24).padStart(2, '0')}:${String(n % 60).padStart(2, '0')}`;
    const from = ui.time('people-work-start', start0 ? clock(start0.starts_at) : mins(planning.default_start_minutes));
    const to = ui.time('people-work-end', start0 ? clock(start0.ends_at) : mins(planning.default_start_minutes + planning.default_duration_minutes));
    const length = el('p', 'people-length'); length.id = 'people-work-length'; length.setAttribute('aria-live', 'polite');
    const breaks = el('div', 'people-breaks'); const reason = ui.input('people-work-reason'); reason.maxLength = 300;
    const msg = el('div', 'people-panel-msg');

    if (start0) { place.value = String(start0.location_id); job.value = start0.position; }
    else if (o.usual) {
      const u = o.usual; place.value = String(u.location_id); job.value = positions.find((p) => p.id === u.position_id)?.name || u.position;
      from.value = clock(u.starts_at); to.value = clock(u.ends_at);
    } else {
      // Only what is already agreed is proposed: the one place and job of this person's pay terms, or the only place there is.
      if (o.place) place.value = String(o.place);
      const fits = terms.filter((t) => t.staff_id === staff.value && t.location_id != null && t.position !== '*'
        && (!o.place || t.location_id === Number(o.place)) && dayOf(t.effective_at) <= o.day
        && (!t.position_id || positions.some((p) => p.id === t.position_id && p.active)));
      const known = new Map(fits.map((t) => [`${t.location_id}:${t.position_id || t.position}`, t]));
      if (known.size === 1) {
        const [t] = known.values(); place.value = String(t.location_id);
        job.value = positions.find((p) => p.id === t.position_id)?.name || t.position;
      } else if (!place.value && locations.length === 1) place.value = String(locations[0].id);
    }

    /** Wall times of the shift as typed: an end that is not after the start belongs to the next day. */
    function times() {
      const a = clockText(from.value); if (!a) throw wrong('Sisesta algusaeg, näiteks 8 või 8:30.', from);
      if (!date.value) throw wrong('Vali kuupäev.', date);
      if (!plan && !to.value.trim()) return { a: `${date.value}T${a}`, b: '' };
      const b = clockText(to.value); if (!b) throw wrong('Sisesta lõpuaeg, näiteks 16 või 16:30.', to);
      if (a === b) throw wrong('Algus ja lõpp on samad.', to);
      return { a: `${date.value}T${a}`, b: `${b <= a ? plusDays(date.value, 1) : date.value}T${b}` };
    }
    // An unchanged time goes back exactly as it was recorded, seconds included.
    const same = (local, original) => (original && (local.length === 16 ? `${local}:00` : local) === wall(original) ? original : instant(local));
    const rows = () => [...breaks.children];
    function addBreak(value = null) {
      let a = value ? clock(value.start) : ''; let b = value?.end ? clock(value.end) : '';
      if (!value) {
        try {
          const t = times(); const middle = (Date.parse(`${t.a}Z`) + Date.parse(`${t.b || t.a}Z`)) / 2;
          a = new Date(middle).toISOString().slice(11, 16); b = new Date(middle + 1800000).toISOString().slice(11, 16);
        } catch { a = ''; b = ''; }
      }
      const line = el('div', 'people-break'); const n = Date.now() + breaks.children.length;
      const f = ui.time(`people-break-from-${n}`, a); const t = ui.time(`people-break-to-${n}`, b); const paid = ui.input(`people-break-paid-${n}`, 'checkbox');
      paid.checked = value?.paid || false; line.fields = { f, t, paid, original: value };
      line.append(field('Paus algab', f), field('Paus lõpeb', t), field('Tasustatud', paid), button('Eemalda paus', 'secondary-btn', null, () => { line.remove(); show(); }));
      breaks.append(line); show();
    }
    const breakTimes = (a) => rows().map(({ fields: x }) => {
      const s = clockText(x.f.value); const e = clockText(x.t.value);
      if (!s) throw wrong('Sisesta pausi algus.', x.f); if (!e) throw wrong('Sisesta pausi lõpp.', x.t);
      const d = a.slice(0, 10); const first = s < a.slice(11) ? plusDays(d, 1) : d;
      return { start: same(`${first}T${s}`, x.original?.start), end: same(`${e <= s ? plusDays(first, 1) : first}T${e}`, x.original?.end), paid: x.paid.checked };
    });
    function show() {
      try {
        const t = times();
        if (!t.b) { length.textContent = 'Töö on pooleli: lõpp jääb tühjaks.'; return; }
        const unpaid = breakTimes(t.a).filter((x) => !x.paid).reduce((n, x) => n + (Date.parse(x.end) - Date.parse(x.start)) / 1000, 0);
        length.textContent = `Tasustatud tööaeg ${hours((Date.parse(same(t.b, row?.ends_at)) - Date.parse(same(t.a, row?.starts_at))) / 1000 - unpaid)}${t.b.slice(0, 10) > t.a.slice(0, 10) ? ` · lõpeb järgmisel päeval, ${weekday(t.b.slice(0, 10))} ${shortDay(t.b.slice(0, 10))}` : ''}`;
      } catch (e) { length.textContent = e.message; }
    }
    function jobs() {
      chips.replaceChildren();
      const recent = [...new Set(terms.filter((t) => t.staff_id === staff.value && t.position !== '*').map((t) => t.position))];
      const order = positions.filter((p) => p.active).sort((x, y) => (recent.includes(y.name) - recent.includes(x.name)) || x.name.localeCompare(y.name, 'et-EE'));
      const typed = job.value.trim().toLocaleLowerCase('et-EE'); const known = typed && jobNamed(positions, job.value);
      for (const p of order.filter((x) => known || !typed || x.name.toLocaleLowerCase('et-EE').includes(typed)).slice(0, 6)) {
        const b = button(p.name, 'secondary-btn people-chip', null, () => { job.value = p.name; jobs(); });
        b.setAttribute('aria-pressed', String(known?.id === p.id)); chips.append(b);
      }
      create.hidden = !typed || Boolean(known);
    }
    const create = button('Lisa amet registrisse', 'secondary-btn', 'people-work-job-create', async () => {
      const name = job.value.trim(); if (!name) return;
      try {
        const { data } = await call(`${API}/positions`, { method: 'POST', body: { name, request_key: crypto.randomUUID() } });
        positions.push({ ...data, aliases: data.aliases || [] }); job.value = data.name; jobs(); newJob.replaceChildren(stateBox('ok', 'Amet lisatud.'));
      } catch (e) { newJob.replaceChildren(stateBox('error', refusal(e.message) || errText(e))); }
    });

    // The same shift on other days of the week: one save, each day checked on its own.
    const also = el('fieldset', 'people-also'); const boxes = [];
    if (plan && !row && o.week) {
      also.append(el('legend', null, 'Sama vahetus ka'));
      for (let n = 0; n < 7; n += 1) {
        const d = plusDays(o.week, n); const x = ui.input(`people-also-${n}`, 'checkbox'); x.dataset.day = d;
        const w = el('label', 'people-day-pick'); w.append(x, el('span', null, `${weekday(d)} ${shortDay(d)}`)); boxes.push([x, w]); also.append(w);
      }
    }
    const hideOwn = () => { for (const [x, w] of boxes) { w.hidden = x.dataset.day === date.value; if (w.hidden) x.checked = false; } };

    function read(status) {
      if (!place.value) throw wrong('Vali müügikoht.', place);
      if (!job.value.trim()) throw wrong('Vali amet.', job);
      const p = jobNamed(positions, job.value);
      if (!p) throw wrong('Amet puudub registrist. Lisa see eraldi nupuga või vali olemasolev amet.', job);
      if (!p.active && row?.position_id !== p.id) throw wrong('Amet on arhiveeritud. Vali aktiivne amet.', job);
      if (!reason.disabled && !reason.value.trim()) throw wrong('Lisa muudatuse põhjus.', reason);
      const base = { staff_id: staff.value, location_id: Number(place.value), position: p.name, position_id: p.id, kind, status,
        series_id: row?.series_id || null, expected_revision: row?.revision || 0, correction_note: reason.value.trim() };
      const own = date.value; const days = [own, ...boxes.filter(([x]) => x.checked).map(([x]) => x.dataset.day)];
      try {
        return days.map((d) => {
          date.value = d; const t = times();
          return { ...base, starts_at: same(t.a, row?.starts_at), ends_at: t.b ? same(t.b, row?.ends_at) : null, breaks: breakTimes(t.a) };
        });
      } finally { date.value = own; }
    }
    const saving = { value: false };
    const keys = sameKey();
    async function save(status) {
      if (saving.value) return;
      msg.replaceChildren();
      let items;
      try { items = read(status); } catch (e) { msg.replaceChildren(stateBox('error', e.message)); if (e.input) wrongField(e.input); return; }
      const id = keys.of(items); saving.value = true;
      await hold(async () => { try {
        if (items.length === 1) await call(`${API}/work`, { method: 'POST', body: { ...items[0], request_key: id } });
        else {
          const { data } = await call(`${API}/work-batch`, { method: 'POST', body: { items: items.map((x, n) => ({ ...x, request_key: `${id}-${n}` })) } });
          if (data.refused.length) {
            keys.done(); await o.saved({ status, count: data.saved.length, keep: true });
            msg.replaceChildren(stateBox('warning', `Salvestatud ${data.saved.length}, salvestamata ${data.refused.length}: ${data.refused.map((r) => `${readable(items[r.index].starts_at)} – ${refusal(r.reason) || r.reason}`).join(' ')}`));
            // What was refused is what is left to do: the saved days are not offered a second time.
            const left = data.refused.map((r) => dayOf(items[r.index].starts_at));
            date.value = left[0]; for (const [x] of boxes) x.checked = left.slice(1).includes(x.dataset.day);
            hideOwn(); show(); clean = ''; return;            // still unsaved: closing asks
          }
        }
        keys.done(); clean = look(); close(true); await o.saved({ status, count: items.length });
      } catch (e) { msg.replaceChildren(stateBox('error', refusal(e.message) || errText(e))); }
      }); saving.value = false;
    }

    reason.disabled = row?.status !== 'approved';
    const actions = el('div', 'people-panel-actions');
    if (plan) actions.append(button('Avalda töötajale', 'primary-btn', 'people-work-publish', () => save('approved')), button('Salvesta mustand', 'secondary-btn', 'people-work-save', () => save('draft')));
    else actions.append(button('Kinnita tööaeg', 'primary-btn', 'people-work-publish', () => save('approved')), button('Salvesta mustand', 'secondary-btn', 'people-work-save', () => save('draft')));
    if (row && row.status !== 'cancelled') {
      let asked = false;
      const cancel = button(plan ? 'Tühista vahetus' : 'Tühista tööaeg', 'secondary-btn people-danger', 'people-work-void', async () => {
        if (!asked) { asked = true; cancel.textContent = 'Vajuta uuesti, et tühistada'; return; }
        await save('cancelled');
      });
      actions.append(cancel);
    }
    const shut = button('Sulge', 'secondary-btn people-panel-close', 'people-work-cancel', () => close());
    const head = el('div', 'people-panel-head'); head.append(title, shut);
    panel.append(head);
    if (row) panel.append(el('p', 'muted', `${STATUS[row.status]} · versioon ${row.revision}`));
    panel.append(field('Töötaja', staff), field('Koht', place), field('Amet', job), chips, create, newJob, field('Kuupäev', date));
    const clocks = el('div', 'people-times'); clocks.append(field('Algus', from), field(plan ? 'Lõpp' : 'Lõpp (tühi = töö kestab)', to)); panel.append(clocks, length, breaks,
      button('Lisa paus', 'secondary-btn', 'people-break-add', () => addBreak()));
    if (boxes.length) panel.append(also);
    if (!reason.disabled) panel.append(field('Muudatuse põhjus', reason));
    panel.append(actions, msg);
    if (row) panel.append(history(row, o.data));
    panel.addEventListener('keydown', (e) => { if (e.key === 'Escape') { e.stopPropagation(); close(); } });
    for (const x of [date, from, to]) { x.addEventListener('input', show); x.addEventListener('change', () => { show(); hideOwn(); }); x.addEventListener('blur', show); }
    breaks.addEventListener('input', show); breaks.addEventListener('change', show);
    job.addEventListener('input', jobs); staff.addEventListener('change', jobs);
    onEnter(panel, () => save('draft'));            // Enter never publishes: that is a press of its own
    if (o.usual) length.before(el('p', 'people-usual', `Eeltäidetud tema vahetuse järgi ${weekday(dayOf(o.usual.starts_at))} ${shortDay(dayOf(o.usual.starts_at))}.`));
    for (const b of start0?.breaks || o.usual?.breaks || []) addBreak(b);
    o.host.append(panel); jobs(); hideOwn(); show();
    look = () => JSON.stringify([...panel.querySelectorAll('input, select')].map((x) => (x.type === 'checkbox' ? x.checked : x.value)));
    clean = look();
    // What is still empty is first; when everything is known, the time is what the person looks at.
    const first = !place.value ? place : !job.value ? job : from;
    first.focus({ preventScroll: true });
  }

  /** What the shift has been: opened on demand, every version with its reason. */
  function history(row, { locations }) {
    const box = el('div', 'people-history'); box.id = 'people-work-history';
    box.append(button('Ajalugu', 'secondary-btn', 'people-work-history-open', async () => {
      try {
        const { data } = await call(`${API}/work-history/${encodeURIComponent(row.series_id)}`);
        const list = el('ol', 'people-history-list'); list.id = 'people-work-history-table';
        for (const v of data) {
          const li = el('li'); const place = locations.find((l) => l.id === v.location_id)?.name || v.location_id;
          li.append(el('strong', null, `${STATUS[v.status]} · ${weekday(dayOf(v.starts_at))} ${shortDay(dayOf(v.starts_at))} ${span(v.starts_at, v.ends_at)}`),
            el('span', null, `${place} · ${v.position}`),
            el('span', 'muted', `v${v.revision} · salvestatud ${readable(v.created_at)}${v.correction_note ? ` · ${v.correction_note}` : ''}`));
          for (const b of v.breaks) li.append(el('span', 'muted', `Paus ${span(b.start, b.end)} ${b.paid ? 'tasustatud' : 'tasustamata'}`));
          list.append(li);
        }
        box.querySelector('ol')?.remove(); box.append(list);
      } catch (e) { box.append(stateBox('error', errText(e))); }
    }));
    return box;
  }
  return { open, close, isOpen, move };
}
