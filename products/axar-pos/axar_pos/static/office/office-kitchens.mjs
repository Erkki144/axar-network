// AXAR ONE — office: kitchens, printers and routes (owner 08.12).
//
// "From which till to which kitchen printer": every place (location) has its kitchens
// (Grill, Jäätis, Baar …) each with the printer its tickets print on. Routes say which
// kitchen makes a till's kitchen items and its bar items; the place default covers table
// bills and tills without their own route. A line without any route is shown on every
// kitchen screen of the place, so nothing is ever lost. The server validates and audits.

import { createDrafts, enterSteps, wrongField } from './fill.mjs';

const STATIONS = [['kitchen', 'Köögitooted'], ['bar', 'Baaritooted']];

export function createKitchensOffice({ call, el, stateBox, announce, button, field, errText }) {
  const st = { kitchens: [], routes: [], places: [], edit: null, next: null, saved: null };
  const drafts = createDrafts(el);
  /** The reason beside the button; the field it is about is marked and gets the cursor. */
  const refuse = (msg, text, input) => { msg.replaceChildren(stateBox('error', text)); if (input) wrongField(input); };

  // Button audit 13.12: every place from "Kohad ja kassad", also one without tills yet
  // (its kitchens and timer can be set up first); routes list only the place's working tills.
  async function load() {
    const [{ data: k }, { data: locs }] = await Promise.all([call('/api/v1/admin/kitchens'), call('/api/v1/admin/locations')]);
    st.kitchens = k.kitchens; st.routes = k.routes; st.timers = k.timers || [];
    st.places = locs.locations.map((p) => ({ ...p, registers: p.registers.filter((r) => r.active) }));
  }

  const places = () => st.places;

  async function render(body) {
    body.replaceChildren(el('p', 'muted-p', 'Laadin…'));
    try { await load(); } catch (e) { body.replaceChildren(stateBox('error', errText(e))); return; }
    draw(body);
  }

  /** From what was read last: opening and closing a form asks nothing of the server and takes no time. */
  function draw(body) {
    body.replaceChildren(el('div', 'section-label', 'Köögid ja printerid'),
      el('p', 'muted', 'Määra iga müügikoha köögid ja nende printerid ning see, millisest kassast lähevad köögi- ja ' +
        'baaritooted millisesse kööki. Tellimus jääb kliendile üheks numbriks; iga köök näeb ja prindib ainult oma ridu. ' +
        'Rida, millele marsruuti pole, näevad kõik selle koha köögid.'));
    for (const p of places()) body.append(placeBox(p, body));
    st.saved = null;
    if (st.next) { body.querySelector(st.next)?.focus(); st.next = null; }
  }

  function placeBox(p, body) {
    const box = el('section', 'kitchen-place'); box.dataset.location = String(p.id);
    const mine = st.kitchens.filter((k) => k.location_id === p.id);
    box.append(el('h3', null, p.name));
    const list = el('ul', 'recon-list kitchen-list');
    for (const k of mine) list.append(kitchenRow(k, body));
    if (!mine.length) list.append(el('li', 'muted', 'Köökide pole veel lisatud – kõik piletid näeb iga köögiekraan.'));
    box.append(list, addForm(p, body));
    if (mine.some((k) => k.active)) box.append(routeTable(p, mine.filter((k) => k.active), body));
    box.append(timerForm(p, body));
    return box;
  }

  // Owner 08.12: when a ticket turns yellow / red on this place's kitchen screens.
  function timerForm(p, body) {
    const cur = st.timers.find((x) => x.location_id === p.id) || { warn_min: 8, late_min: 15 };
    const wrap = el('div', 'kitchen-timers');
    wrap.append(el('div', 'section-label', 'Köögiekraani taimer'));
    const mk = (v, cls) => { const i = el('input'); i.type = 'number'; i.min = '1'; i.max = '240'; i.step = '1'; i.value = String(v); i.className = cls; i.inputMode = 'numeric'; return i; };
    const form = `p${p.id}/timer/`;
    const warn = drafts.hold(mk(cur.warn_min, 'timer-warn'), `${form}warn`); const late = drafts.hold(mk(cur.late_min, 'timer-late'), `${form}late`);
    const msg = el('div'); msg.setAttribute('role', 'status');
    if (st.saved?.form === form) msg.append(stateBox('ok', st.saved.text));
    const save = button('Salvesta taimer', 'primary-btn timer-save', null, async () => {
        const w = Number(warn.value); const l = Number(late.value);
        if (!Number.isInteger(w) || !Number.isInteger(l) || w < 1 || l > 240 || w >= l) {
          refuse(msg, 'Kollane peab olema vähemalt 1 minut ja väiksem kui punane (kuni 240).', !Number.isInteger(l) || l < 2 || l > 240 ? late : warn); return;
        }
        try {
          await call('/api/v1/admin/kitchen-timers', { method: 'PUT', body: { location_id: p.id, warn_min: w, late_min: l } });
          drafts.drop(form); st.saved = { form, text: `Taimer salvestatud: kollane ${w} min, punane ${l} min.` };
          announce('Taimer salvestatud'); await render(body);
        } catch (e) { refuse(msg, errText(e)); }
      });
    enterSteps([warn, late], save);
    const row = el('div', 'day-nav timer-row'); row.append(field('Kollane pärast (min)', warn), field('Punane pärast (min)', late), save);
    wrap.append(row, drafts.mark(form), msg);
    return wrap;
  }

  function kitchenRow(k, body) {
    const li = el('li', `recon-row ${k.active ? 'ok' : 'warning'}`); li.dataset.kitchen = k.name;
    const msg = el('div'); msg.setAttribute('role', 'status');
    if (st.edit === k.id) {
      const name = el('input'); name.value = k.name; name.maxLength = 60; name.className = 'kitchen-edit-name';
      const pr = el('input'); pr.value = k.printer_name || ''; pr.maxLength = 60; pr.className = 'kitchen-edit-printer';
      const form = `k${k.id}/`; drafts.hold(name, `${form}name`); drafts.hold(pr, `${form}printer`);
      const save = button('Salvesta', 'primary-btn kitchen-save', null, async () => {
          if (!name.value.trim()) { refuse(msg, 'Sisesta köögi nimi.', name); return; }
          try {
            await call(`/api/v1/admin/kitchens/${k.id}`, { method: 'PUT', body: { name: name.value.trim(), printer_name: pr.value.trim() || null } });
            drafts.drop(form); st.edit = null; announce(`Köök ${name.value.trim()} salvestatud`); await render(body);
          } catch (e) { refuse(msg, errText(e), e.status === 409 ? name : null); }
        });
      enterSteps([name, pr], save);
      li.append(field('Nimi', name), field('Printer', pr), save,
        button('Loobu', 'secondary-btn', null, () => { drafts.drop(form); st.edit = null; draw(body); }), msg);
      return li;
    }
    const top = el('div', 'recon-top');
    top.append(el('strong', null, k.name), el('small', null, k.active ? (k.printer_name ? `Printer: ${k.printer_name}` : 'printer määramata') : 'välja lülitatud'));
    const actions = el('div', 'q-actions');
    actions.append(button('Muuda', 'secondary-btn kitchen-edit', null, () => { st.edit = k.id; st.next = '.kitchen-edit-name'; draw(body); }),
      button(k.active ? 'Lülita välja' : 'Lülita sisse', 'secondary-btn kitchen-toggle', null, async () => {
        try {
          await call(`/api/v1/admin/kitchens/${k.id}`, { method: 'PUT', body: { active: !k.active } });
          announce(`Köök ${k.name} ${k.active ? 'välja lülitatud' : 'sisse lülitatud'}`); await render(body);
        } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
      }));
    li.append(top, actions, msg);
    return li;
  }

  function addForm(p, body) {
    const wrap = el('details', 'staff-create kitchen-create');
    wrap.append(el('summary', null, 'Lisa köök või baar'));
    const name = el('input'); name.maxLength = 60; name.placeholder = 'nt Grill'; name.className = 'kitchen-new-name';
    const pr = el('input'); pr.maxLength = 60; pr.placeholder = 'nt Grilli printer'; pr.className = 'kitchen-new-printer';
    const form = `p${p.id}/kitchen/`; drafts.hold(name, `${form}name`); drafts.hold(pr, `${form}printer`);
    const msg = el('div'); msg.setAttribute('role', 'status'); wrap.open = drafts.has(form);
    const save = button('Lisa', 'primary-btn kitchen-add', null, async () => {
      if (!name.value.trim()) { refuse(msg, 'Sisesta köögi nimi.', name); return; }
      try {
        await call('/api/v1/admin/kitchens', { method: 'POST', body: { location_id: p.id, name: name.value.trim(), printer_name: pr.value.trim() || null } });
        drafts.drop(form); announce(`Köök ${name.value.trim()} lisatud`); await render(body);
      } catch (e) { refuse(msg, errText(e), e.status === 409 ? name : null); }
    });
    enterSteps([name, pr], save);
    wrap.append(field('Nimi', name), field('Printer', pr), save, drafts.mark(form), msg);
    return wrap;
  }

  function routeTable(p, kitchens, body) {
    const wrap = el('div', 'kitchen-routes'); const form = `p${p.id}/routes/`;
    wrap.append(el('div', 'section-label', 'Kuhu tellimused lähevad'));
    const table = el('table', 'report-table route-table');
    const head = el('tr'); head.append(el('th', null, 'Kassa'), ...STATIONS.map(([, l]) => el('th', null, l)));
    table.append(head);
    const rows = [{ id: null, name: 'Vaikimisi (lauad ja teised kassad)' }, ...p.registers];
    const selects = [];
    for (const r of rows) {
      const tr = el('tr'); tr.dataset.register = r.id === null ? 'default' : r.code;
      tr.append(el('td', null, r.name));
      for (const [stn] of STATIONS) {
        const sel = el('select'); sel.dataset.station = stn; sel.className = 'route-select';
        const none = el('option', null, '— kõik köögid —'); none.value = ''; sel.append(none);
        for (const k of kitchens) { const o = el('option', null, k.name); o.value = String(k.id); sel.append(o); }
        const cur = st.routes.find((x) => x.location_id === p.id && x.register_id === r.id && x.station === stn);
        sel.value = cur && kitchens.some((k) => k.id === cur.kitchen_id) ? String(cur.kitchen_id) : '';
        drafts.hold(sel, `${form}${r.id}-${stn}`);
        selects.push({ sel, register_id: r.id, station: stn });
        const td = el('td'); td.append(sel); tr.append(td);
      }
      table.append(tr);
    }
    const msg = el('div'); msg.setAttribute('role', 'status');
    if (st.saved?.form === form) msg.append(stateBox('ok', st.saved.text));
    wrap.append(table, button('Salvesta marsruudid', 'primary-btn route-save', null, async () => {
      const routes = selects.filter((x) => x.sel.value).map((x) => ({ register_id: x.register_id, station: x.station, kitchen_id: Number(x.sel.value) }));
      try {
        await call('/api/v1/admin/kitchen-routes', { method: 'PUT', body: { location_id: p.id, routes } });
        drafts.drop(form); st.saved = { form, text: 'Marsruudid salvestatud. Uued tellimused lähevad nii; varasemad piletid jäävad, kuhu nad läksid.' };
        announce('Marsruudid salvestatud'); await render(body);
      } catch (e) { refuse(msg, errText(e)); }
    }), drafts.mark(form), msg);
    return wrap;
  }

  return { render };
}
