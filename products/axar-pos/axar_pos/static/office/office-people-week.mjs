// The week: who works when and where, what it costs, and the two presses that make a week (copy, publish).
import { API, clock, cutOff, dayOf, eur, hours, inParts, instant, meet, plusDays, readable, refusal, shortDay, span, tools, wall, weekday, weekNumber } from './office-people-kit.mjs';

export function createWeekView({ call, el, stateBox, button, field, errText, editor, hold }) {
  const ui = tools(el); const st = { search: '', place: '', phoneDay: null, note: null, bulk: null };

  /** base: {people, staff, locations, positions, terms, planning}; go(day) draws another week. */
  async function render(box, { base, monday, today, go, refresh, show, alive }) {
    const { people, staff, locations } = base;
    const [{ data: work }, { data: published }, { data: sum }] = await Promise.all([
      call(`${API}/work?business_date=${monday}&days=7&calendar=true`), call(`${API}/portal-status`), call(`${API}/week?monday=${monday}`)]);
    if (!alive()) return;
    const days = Array.from({ length: 7 }, (_, n) => plusDays(monday, n));
    if (!days.includes(st.phoneDay)) st.phoneDay = days.includes(today) ? today : monday;
    const plans = work.filter((r) => r.kind === 'plan' && r.status !== 'cancelled');
    const seen = new Map(published.map((r) => [r.series_id, r]));
    const name = (id) => staff.find((p) => p.id === id)?.display_name || id;
    const placeName = (id) => locations.find((l) => l.id === id)?.name || id;
    const here = (r) => !st.place || String(r.location_id) === st.place;
    const own = (r) => days.includes(dayOf(r.starts_at));

    const head = ui.heading('Nädalagraafik', 'week');
    const nav = el('div', 'people-bar');
    const label = el('strong', 'people-week-label', `${shortDay(monday)} – ${shortDay(days[6])}`); label.append(el('span', 'muted', ` nädal ${weekNumber(monday)}`));
    const prev = button('‹', 'secondary-btn', 'people-week-prev', () => go(plusDays(monday, -7))); prev.setAttribute('aria-label', 'Eelmine nädal');
    const next = button('›', 'secondary-btn', 'people-week-next', () => go(plusDays(monday, 7))); next.setAttribute('aria-label', 'Järgmine nädal');
    const place = ui.select('people-week-place', [['', 'Kõik müügikohad'], ...locations.map((l) => [l.id, l.name])], st.place);
    const search = ui.input('people-week-search', 'search', st.search); search.placeholder = 'Nimi';
    const drafts = () => plans.filter((r) => r.status === 'draft' && own(r) && here(r));
    const publish = button('', 'primary-btn', 'people-week-publish', () => ask('publish'));
    const copy = button('Kopeeri eelmine nädal', 'secondary-btn', 'people-week-copy', () => ask('copy'));
    const act = el('div', 'people-bar-act'); act.append(copy, publish);
    nav.append(prev, button('Täna', 'secondary-btn', 'people-week-today', () => { st.phoneDay = today; return go(today); }), next, label,
      field('Koht', place), field('Töötaja', search), act);
    const bulk = el('div', 'people-bulk'); bulk.id = 'people-week-bulk'; bulk.setAttribute('aria-live', 'polite');
    const picks = el('div', 'people-day-tabs'); const grid = el('div');
    box.append(head); if (st.note) { box.append(st.note); st.note = null; }
    box.append(nav, bulk, picks, grid);

    // ---- many shifts in one press; what happens is said first, what was refused is named after
    async function ask(what) {
      if (!editor.close()) return;
      bulk.replaceChildren(el('p', 'muted', 'Vaatan nädalat üle…'));
      let items = []; let words = ''; const skipped = [];
      if (what === 'publish') {
        items = drafts().map((r) => ({ ...only(r), status: 'approved', series_id: r.series_id, expected_revision: r.revision }));
        words = `Avaldan ${items.length} vahetust, ${new Set(items.map((x) => x.staff_id)).size} töötajat. Pärast seda näevad nad neid oma telefonis.`;
      } else {
        const from = plusDays(monday, -7); let old;
        try { old = (await call(`${API}/work?business_date=${from}&days=7&calendar=true`)).data; }
        catch (e) { bulk.replaceChildren(stateBox('error', errText(e))); return; }
        for (const r of old.filter((x) => x.kind === 'plan' && x.status !== 'cancelled' && here(x) && dayOf(x.starts_at) >= from && dayOf(x.starts_at) < monday)) {
          const why = !people.some((p) => p.id === r.staff_id) ? 'töötaja ei ole enam aktiivne'
            : r.position_id && !base.positions.some((p) => p.id === r.position_id && p.active) ? 'amet on arhiveeritud' : null;
          const move = (iso) => { const w = wall(iso); return instant(`${plusDays(w.slice(0, 10), 7)}${w.slice(10)}`); };
          try {
            if (why) throw Error(why);
            items.push({ ...only(r), status: 'draft', starts_at: move(r.starts_at), ends_at: move(r.ends_at),
              breaks: r.breaks.map((b) => ({ ...b, start: move(b.start), end: move(b.end) })) });
          } catch (e) { skipped.push(`${name(r.staff_id)} ${readable(r.starts_at)}: ${e.message}`); }
        }
        // Who already works at that hour is left as they are: the week can be copied into a week that is half made.
        const had = items.length; items = items.filter((x) => !plans.some((r) => r.staff_id === x.staff_id && meet(r.starts_at, r.ends_at, x.starts_at, x.ends_at)));
        if (had && !items.length) { bulk.replaceChildren(stateBox('warning', 'Eelmise nädala vahetused on selles nädalas juba olemas.')); return; }
        words = `Kopeerin nädalast ${shortDay(from)} – ${shortDay(plusDays(from, 6))} ${items.length} vahetust mustanditeks.${had > items.length ? ` ${had - items.length} jääb vahele, sest töötajal on samal ajal juba vahetus.` : ''} Avaldamine jääb sinu teha.`;
      }
      if (!items.length) { bulk.replaceChildren(stateBox('warning', what === 'copy' ? 'Eelmises nädalas ei ole vahetusi, mida kopeerida.' : 'Avaldamata mustandeid ei ole.'), ...lines(skipped)); return; }
      const id = crypto.randomUUID(); items = items.map((x, n) => ({ ...x, request_key: `${id}-${n}` }));
      const box2 = el('div', 'people-ask'); const progress = el('p', 'muted'); progress.id = 'people-bulk-progress';
      const go2 = button(what === 'copy' ? `Kopeeri ${items.length} vahetust` : `Avalda ${items.length} vahetust`, 'primary-btn', 'people-bulk-go', () => hold(async () => {
        box2.querySelector('.pay-state')?.remove(); progress.textContent = '';
        try {
          const data = await inParts(async (part) => (await call(`${API}/work-batch`, { method: 'POST', body: { items: part } })).data, items, (text) => { progress.textContent = text; });
          const verb = what === 'copy' ? 'Kopeeritud' : 'Avaldatud'; const all = [...skipped, ...data.refused.map((r) => `${name(items[r.index].staff_id)} ${readable(items[r.index].starts_at)}: ${refusal(r.reason) || r.reason}`)];
          const note = el('div', 'people-result-note'); note.id = 'people-bulk-result';
          note.append(stateBox(all.length ? 'warning' : 'ok', `${verb} ${data.saved} vahetust.${data.refused.length ? ` Tagasi lükatud ${data.refused.length}.` : ''}${skipped.length ? ` Vahele jäi ${skipped.length}.` : ''}`), ...lines(all));
          st.note = note; await refresh();
        } catch (e) { progress.textContent = ''; box2.append(stateBox('error', cutOff(e, items.length, errText(e)))); }
      }));
      box2.append(el('p', null, st.place ? `${words} Ainult koht: ${placeName(Number(st.place))}.` : words), ...lines(skipped),
        go2, button('Loobu', 'secondary-btn', 'people-bulk-cancel', () => bulk.replaceChildren()), progress);
      bulk.replaceChildren(box2); go2.focus({ preventScroll: true });
    }
    const lines = (texts) => { if (!texts.length) return []; const ul = el('ul', 'people-left-out'); for (const t of texts) ul.append(el('li', null, t)); return [ul]; };
    const only = (r) => ({ staff_id: r.staff_id, location_id: r.location_id, position: r.position, position_id: r.position_id, kind: 'plan',
      starts_at: r.starts_at, ends_at: r.ends_at, breaks: r.breaks });

    // ---- the grid
    const open = (extra) => editor.open({ host: box, data: base, kind: 'plan', week: monday, place: st.place, saved: async () => {
      const ok = el('p', 'people-saved', 'Salvestatud.'); ok.setAttribute('role', 'status'); st.note = ok; await refresh(); }, ...extra });
    /** What this person did last is what they most likely do next: the nearest earlier shift of the week, else the first one. */
    function usual(id, d) {
      const own1 = plans.filter((r) => r.staff_id === id && own(r) && here(r) && base.positions.some((p) => p.id === r.position_id && p.active))
        .sort((a, b) => a.starts_at.localeCompare(b.starts_at));
      return own1.filter((r) => dayOf(r.starts_at) < d).at(-1) || own1[0] || null;
    }
    function tile(r, d, late, after) {
      const state = seen.get(r.series_id); const other = !here(r); const before = dayOf(r.starts_at) < d;
      const times = `${before ? '00:00' : clock(r.starts_at)}–${dayOf(r.ends_at) > d ? '24:00' : clock(r.ends_at)}`;
      const [cls, words] = r.status === 'draft' ? ['draft', state ? 'Muudetud, avaldamata' : 'Mustand'] : state?.acknowledged_at ? ['seen', 'Töötaja kinnitas'] : ['out', 'Avaldatud'];
      const what = `${placeName(r.location_id)} · ${r.position}`;
      const b = button('', `secondary-btn people-shift people-shift-${cls}${other ? ' people-shift-other' : ''}`, null, () => open({ row: r }));
      b.append(el('strong', null, times), el('span', 'people-what', r.position), el('span', 'people-where', placeName(r.location_id)));
      const notes = [other && 'Teises kohas', before && '(jätkub)', (late || after) && !before && 'puhkeaeg alla 11 h', after && !before && `eelmine vahetus ${readable(after.starts_at).split(' ')[0]} ${span(after.starts_at, after.ends_at)} ${placeName(after.location_id)}`].filter(Boolean);
      // On a computer the sign beside the time says the state (the line under the week explains it); a note keeps its words.
      const small = el('small'); small.append(el('span', 'people-state', words));
      if (notes.length) small.append(el('span', 'people-note', ` · ${notes.join(' · ')}`));
      b.append(small); b.title = `${what} · ${times} · ${[words, ...notes].join(' · ')}`;
      b.setAttribute('aria-label', `${other ? 'Teises kohas: ' : ''}${what} · ${times}${before ? ' (jätkub)' : ''} · ${words}${late || after ? ' · puhkeaeg alla 11 tunni' : ''}`);
      return b;
    }
    const over = (r, d) => dayOf(r.starts_at) <= d && wall(r.ends_at) > `${d}T00:00:00`;
    function draw() {
      const n = drafts().length; publish.textContent = n ? `Avalda nädal (${n})` : 'Kõik avaldatud'; publish.disabled = !n;
      picks.replaceChildren(...days.map((d) => {
        const b = button('', 'secondary-btn', null, () => { st.phoneDay = d; draw(); });
        b.append(el('span', null, `${weekday(d)} `), el('span', null, shortDay(d)));
        b.setAttribute('aria-pressed', String(d === st.phoneDay)); b.dataset.day = d; return b;
      }));
      const wrap = el('div', `people-week-scroll${st.place ? ' people-one-place' : ''}`); const t = el('table', 'people-week'); t.id = 'people-week';
      const on = (cell, d) => { cell.classList.toggle('on', d === st.phoneDay); cell.classList.toggle('today', d === today); return cell; };
      const top = el('tr'); const corner = el('th', null, 'Töötaja'); corner.scope = 'col'; top.append(corner);
      for (const d of days) { const th = on(el('th', null, `${weekday(d)} ${shortDay(d)}`), d); th.scope = 'col'; top.append(th); }
      const thead = el('thead'); thead.append(top); const body = el('tbody');
      const wanted = st.search.trim().toLocaleLowerCase('et-EE');
      for (const p of people.filter((x) => x.display_name.toLocaleLowerCase('et-EE').includes(wanted))) {
        const info = sum.people.find((x) => x.staff_id === p.id); const tr = el('tr'); const who = el('th', 'people-name', p.display_name); who.scope = 'row';
        who.append(el('span', 'muted', info ? hours(info.paid_seconds) : '0 h')); if (info?.over_week) who.append(el('span', 'people-warn', 'üle 48 h nädalas'));
        tr.append(who);
        for (const d of days) {
          const td = on(el('td'), d); const cell = el('div', 'people-week-cell');
          const mine = plans.filter((r) => r.staff_id === p.id && over(r, d)).sort((a, b) => a.starts_at.localeCompare(b.starts_at));
          for (const r of mine) {
            cell.append(tile(r, d, info?.short_rest.includes(r.series_id), info?.rest_after[r.series_id])); const old = seen.get(r.series_id);
            if (r.status === 'draft' && old?.status === 'approved') cell.append(el('small', 'people-still', `Töötaja näeb veel: ${weekday(dayOf(old.starts_at))} ${span(old.starts_at, old.ends_at)} ${placeName(old.location_id)}`));
          }
          const add = button('+ vahetus', 'secondary-btn people-add', null, () => open({ staff: p.id, day: d, usual: usual(p.id, d) })); add.title = `${p.display_name}, ${weekday(d)} ${shortDay(d)}`;
          cell.append(add); td.append(cell); tr.append(td);
        }
        body.append(tr);
      }
      // Hours, cost and last week's sales of the same place or of all places; an unknown part makes the sum unknown.
      const of = (day) => day.places.filter((x) => !st.place || String(x.location_id) === st.place);
      const add = (rows, k) => (rows.some((x) => x[k] == null) ? null : rows.reduce((a, x) => a + x[k], 0));
      const known = (rows, k) => { const some = rows.filter((x) => x[k] != null); return some.length ? some.reduce((a, x) => a + x[k], 0) : null; };
      const all = sum.days.flatMap(of); const foot = el('tfoot');
      const share = (rows) => { const c = add(rows, 'cost_cents'); const s = known(rows, 'sales_before_cents'); return c == null || !s || s < 0 ? '—' : `${(c / s * 100).toLocaleString('et-EE', { maximumFractionDigits: 0 })}%`; };
      for (const [text, value, id] of [['Tunnid', (x) => hours(add(x, 'paid_seconds')), 'hours'], ['Tööjõukulu', (x) => eur(add(x, 'cost_cents')), 'cost'],
        ['Müük nädal varem', (x) => (known(x, 'sales_before_cents') == null ? '—' : eur(known(x, 'sales_before_cents'))), 'sales'], ['Kulu müügist', share, 'share']]) {
        const tr = el('tr'); tr.id = `people-week-${id}`; const th = el('th', null, text); th.scope = 'row'; th.append(el('strong', null, value(all))); tr.append(th);
        for (const [n2, d] of sum.days.entries()) tr.append(on(el('td', null, value(of(d))), days[n2]));
        foot.append(tr);
      }
      t.append(thead, body, foot); wrap.append(t);
      const unpaid = people.filter((p) => plans.some((r) => r.staff_id === p.id && own(r) && here(r)) && !base.terms.some((x) => x.staff_id === p.id));
      const lack = el('div', 'people-lacks');
      if (unpaid.length) {
        const line = el('div', 'people-lack'); line.append(el('span', null, `Tööjõukulu ei saa arvutada, palgatingimus puudub: ${unpaid.map((p) => p.display_name).join(', ')}.`),
          button('Lisa palk', 'secondary-btn', 'people-week-pay', () => show('pay')));
        lack.append(line);
      }
      const key = el('p', 'muted people-key'); for (const [cls, text] of [['draft', 'mustand'], ['out', 'avaldatud'], ['seen', 'töötaja kinnitas']]) key.append(el('span', `people-key-${cls}`, text));
      grid.replaceChildren(key, wrap, ...(unpaid.length ? [lack] : []), el('p', 'muted people-foot', 'Tunnid ja kulu sisaldavad ka mustandeid. Müük on käibemaksuta. Puhkeaja ja 48 tunni märge palub üle vaadata, see ei keela.'));
    }
    search.addEventListener('input', () => { st.search = search.value; draw(); });
    place.addEventListener('change', () => { st.place = place.value; bulk.replaceChildren(); draw(); });
    draw();
  }
  return { render };
}
