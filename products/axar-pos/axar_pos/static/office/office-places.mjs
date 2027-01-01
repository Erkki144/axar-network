import { officeLabel } from './office-navigation.mjs';
// AXAR ONE — office: places (outlets) and their tills (#27, first slice).
//
// A new company is set up in the browser, no SQL: the owner adds a place and its tills,
// renames them and switches a till off (never deleted: its receipts and journal stay;
// not while its drawer is open). Codes are permanent and unique in the company. A place's
// manager runs only their own place; adding a place is for the owner or a company-wide
// manager. A new till sells only after a device is enrolled on it (Seadmed) and staff are
// granted to it (Töötajad). The server validates and audits everything.

import { createDrafts, enterSteps, onEnter, wrongField } from './fill.mjs';

const CODE_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$/;

export function createPlacesOffice({ call, el, stateBox, announce, button, field, errText, go }) {
  const st = { locations: [], buildings: [], canAdd: false, edit: null, flash: null, next: null };
  const drafts = createDrafts(el);
  /** The reason beside the button; the field it is about is marked and gets the cursor. */
  const refuse = (msg, text, input) => { msg.replaceChildren(stateBox('error', text)); if (input) wrongField(input); };

  const why = (e) => (e?.status === 422 ? 'Kontrolli välju: kood ainult tähed, numbrid, - ja _ (kuni 32), nimi ei tohi olla tühi.' : errText(e));

  // devices and staff belong to the owner: the manager of one place has no such views (F117)
  const READY = () => (st.canAdd ? 'sellele on seotud seade (Seadmed) ja töötajatele antud luba (Töötajad)' : 'omanik on sellele sidunud seadme ja andnud töötajatele loa');

  async function load() {
    const { data } = await call('/api/v1/admin/locations');
    st.locations = data.locations; st.buildings = data.buildings; st.canAdd = data.can_add_location;
  }

  async function render(body) {
    body.replaceChildren(el('p', 'muted-p', 'Laadin…'));
    try { await load(); } catch (e) { body.replaceChildren(stateBox('error', errText(e))); return; }
    draw(body);
  }

  /** From what was read last: opening and closing a form asks nothing of the server and takes no time. */
  function draw(body) {
    body.replaceChildren(el('div', 'section-label', officeLabel('places')),
      el('p', 'muted', `${st.canAdd ? 'Lisa müügikohad ja nende kassad. Uus koht saab kohe oma lao.' : 'Siin on sinu koht ja selle kassad.'} ` +
        'Kood on püsiv (aruanded, import); nime saab muuta. Kassat ei kustutata, see lülitatakse välja – tšekid ja päevik jäävad alles. ' +
        `Uus kassa müüb, kui ${READY()}.`));
    if (st.canAdd) {
      const next = el('div', 'inv-head'); next.append(button('Seadmed', 'secondary-btn', 'places-devices', () => go('devices')),
        button('Töötajad', 'secondary-btn', 'places-staff', () => go('staff')));
      body.append(next);
    }
    if (st.flash) { body.append(stateBox('ok', st.flash)); st.flash = null; }
    if (st.canAdd) body.append(addPlaceForm(body));
    if (!st.locations.length) { body.append(stateBox('none', 'Ühtegi kohta pole veel lisatud.')); return; }
    if (st.canAdd && st.buildings.length) body.append(buildingList(body));
    for (const p of st.locations) body.append(placeBox(p, body));
    if (st.next) { body.querySelector(st.next)?.focus(); st.next = null; }
  }

  function input(cls, value, max, placeholder) {
    const i = el('input'); i.className = cls; i.value = value || ''; i.maxLength = max;
    if (placeholder) i.placeholder = placeholder; return i;
  }

  function checked(code, name, msg) {
    if (code && !CODE_RE.test(code.value.trim())) { refuse(msg, 'Kood: tähed, numbrid, - ja _ (kuni 32 märki), algab tähe või numbriga.', code); return false; }
    if (!name.value.trim()) { refuse(msg, 'Sisesta nimi.', name); return false; }
    return true;
  }

  /** The first free code of a kind: what the program can count, nobody has to think of. */
  function freeCode(used, make) { const taken = new Set(used.map((x) => x.toLowerCase())); let n = 1; while (taken.has(make(n).toLowerCase())) n += 1; return make(n); }

  function addPlaceForm(body) {
    const wrap = el('details', 'staff-create place-create'); wrap.id = 'place-create';
    wrap.append(el('summary', null, 'Lisa koht'));
    const code = drafts.hold(input('place-new-code', freeCode(st.locations.map((p) => p.code), (n) => `L${n}`), 32), 'place/code');
    const name = drafts.hold(input('place-new-name', '', 120, 'nt Sadama kohvik'), 'place/name');
    const msg = el('div'); msg.setAttribute('role', 'status'); wrap.open = drafts.has('place/');
    const save = button('Lisa koht', 'primary-btn', 'place-add', async () => {
      const c = code.value.trim(); const n = name.value.trim();
      if (!checked(code, name, msg)) return;
      try {
        await call('/api/v1/admin/locations', { method: 'POST', body: { code: c, name: n } });
        drafts.drop('place/'); st.flash = `Koht ${n} lisatud koos oma laoga. Lisa sellele kassad.`; announce(`Koht ${n} lisatud`); await render(body);
      } catch (e) { refuse(msg, why(e), e.status === 409 ? code : null); }
    });
    enterSteps([code, name], save);
    wrap.append(field('Kood', code), field('Nimi', name), save, drafts.mark('place/'), msg);
    return wrap;
  }

  function placeBox(p, body) {
    const box = el('section', 'kitchen-place place-box'); box.dataset.location = p.code;
    const msg = el('div'); msg.setAttribute('role', 'status');
    if (st.edit === `l${p.id}`) {
      const form = `l${p.id}/`; const name = drafts.hold(input('place-edit-name', p.name, 120), `${form}name`);
      const save = button('Salvesta', 'primary-btn place-save', null, async () => {
          const n = name.value.trim(); if (!checked(null, name, msg)) return;
          try {
            await call(`/api/v1/admin/locations/${p.id}`, { method: 'PUT', body: { name: n } });
            drafts.drop(form); st.edit = null; announce(`Koht ${n} salvestatud`); await render(body);
          } catch (e) { refuse(msg, why(e), name); }
        });
      enterSteps([name], save);
      box.append(field(`Koha ${p.code} nimi`, name), save,
        button('Loobu', 'secondary-btn', null, () => { drafts.drop(form); st.edit = null; draw(body); }), msg);
    } else {
      const top = el('div', 'recon-top');
      top.append(el('h3', 'place-name', p.name), el('small', null, `kood ${p.code}`),
        button('Muuda nime', 'secondary-btn place-edit', null, () => { st.edit = `l${p.id}`; st.next = '.place-edit-name'; draw(body); }));
      box.append(top, msg);
    }
    if (st.canAdd || p.building) box.append(buildingOf(p, body));
    const wh = (p.warehouses || []).find((w) => w.is_default);
    box.append(el('p', `muted place-warehouse${wh ? '' : ' warn'}`, wh
      ? `Ladu: ${wh.name} (${wh.code}) – müük võtab kaubad siit.`
      : 'Sellel kohal pole vaikeladu – laoarvestusega tooteid siin müüa ei saa. Lisa ladu: Ladu → Laod.'));
    const list = el('ul', 'recon-list register-list');
    for (const r of p.registers) list.append(registerRow(r, body));
    if (!p.registers.length) list.append(el('li', 'muted', 'Kassasid pole veel. Lisa esimene kassa.'));
    box.append(list, addRegisterForm(p, body));
    return box;
  }

  /** Places of one building can be read together in the sales report (#32). */
  function buildingOf(p, body) {
    const row = el('div', 'inv-head place-building'); const form = `h${p.id}/`;
    if (st.edit !== `h${p.id}`) {
      row.append(el('span', 'muted', p.building ? `Hoone: ${p.building}` : 'Hoonet pole määratud.'));
      if (st.canAdd) row.append(button(p.building ? 'Muuda hoonet' : 'Määra hoone', 'secondary-btn building-edit', null,
        () => { st.edit = `h${p.id}`; st.next = '.place-building-name'; draw(body); }));
      return row;
    }
    const msg = el('div'); msg.setAttribute('role', 'status');
    const name = drafts.hold(input('place-building-name', p.building, 120, 'nt Loomaaia peamaja'), `${form}name`);
    const known = el('datalist'); known.id = `buildings-${p.id}`; known.append(...st.buildings.map((b) => new Option('', b.name)));
    name.setAttribute('list', known.id);
    const save = button('Salvesta', 'primary-btn building-save', null, async () => {
      const n = name.value.trim() || null;
      try {
        const { data } = await call(`/api/v1/admin/locations/${p.id}/building`, { method: 'PUT', body: { building: n } });
        drafts.drop(form); st.edit = null; announce(data.building ? `${p.name}: hoone ${data.building}` : `${p.name}: hoonet pole`); await render(body);
      } catch (e) { refuse(msg, why(e), name); }
    });
    enterSteps([name], save);
    row.append(field('Hoone (tühi: hoonet pole)', name), known, save,
      button('Loobu', 'secondary-btn', null, () => { drafts.drop(form); st.edit = null; draw(body); }),
      el('p', 'muted', 'Sama hoone kohti saab müügiaruandes vaadata koos. Muudatus kehtib ka varasemate päevade koondile; koha enda müük ei muutu.'), msg);
    return row;
  }

  function buildingList(body) {
    const box = el('section', 'kitchen-place building-list'); box.id = 'building-list';
    const list = el('ul', 'recon-list');
    for (const b of st.buildings) {
      const li = el('li', 'recon-row ok one-line'); li.dataset.building = b.name;
      const msg = el('div'); msg.setAttribute('role', 'status');
      if (st.edit === `b${b.id}`) {
        const form = `b${b.id}/`; const name = drafts.hold(input('building-new-name', b.name, 120), `${form}name`);
        const save = button('Salvesta', 'primary-btn building-rename-save', null, async () => {
          if (!checked(null, name, msg)) return;
          try {
            const { data } = await call(`/api/v1/admin/buildings/${b.id}`, { method: 'PUT', body: { name: name.value.trim() } });
            drafts.drop(form); st.edit = null; announce(`Hoone ${data.name} salvestatud`); await render(body);
          } catch (e) { refuse(msg, why(e), name); }
        });
        enterSteps([name], save);
        li.append(field('Hoone nimi', name), save, button('Loobu', 'secondary-btn', null, () => { drafts.drop(form); st.edit = null; draw(body); }), msg);
      } else {
        const top = el('div', 'recon-top');
        top.append(el('strong', null, b.name), el('small', null, st.locations.filter((p) => b.location_ids.includes(p.id)).map((p) => p.name).join(', ')));
        li.append(top, button('Muuda nime', 'secondary-btn building-rename', null, () => { st.edit = `b${b.id}`; st.next = '.building-new-name'; draw(body); }));
      }
      list.append(li);
    }
    box.append(el('h3', null, 'Hooned'), list);
    return box;
  }

  function registerRow(r, body) {
    const li = el('li', `recon-row ${r.active ? 'ok' : 'warning'}`); li.dataset.register = r.code;
    const msg = el('div'); msg.setAttribute('role', 'status');
    if (st.edit === `r${r.id}`) {
      const form = `r${r.id}/`; const name = drafts.hold(input('register-edit-name', r.name, 120), `${form}name`);
      const save = button('Salvesta', 'primary-btn register-save', null, async () => {
          const n = name.value.trim(); if (!checked(null, name, msg)) return;
          try {
            await call(`/api/v1/admin/registers/${r.id}`, { method: 'PUT', body: { name: n } });
            drafts.drop(form); st.edit = null; announce(`Kassa ${n} salvestatud`); await render(body);
          } catch (e) { refuse(msg, why(e), name); }
        });
      enterSteps([name], save);
      li.append(field(`Kassa ${r.code} nimi`, name), save,
        button('Loobu', 'secondary-btn', null, () => { drafts.drop(form); st.edit = null; draw(body); }), msg);
      return li;
    }
    const top = el('div', 'recon-top');
    top.append(el('strong', 'register-name', r.name), el('small', null, `${r.code} · ${r.active ? 'töös' : 'välja lülitatud'}`));
    const actions = el('div', 'q-actions');
    actions.append(button('Muuda nime', 'secondary-btn register-edit', null, () => { st.edit = `r${r.id}`; st.next = '.register-edit-name'; draw(body); }),
      button(r.active ? 'Lülita välja' : 'Lülita sisse', 'secondary-btn register-toggle', null, async () => {
        try {
          await call(`/api/v1/admin/registers/${r.id}`, { method: 'PUT', body: { active: !r.active } });
          announce(`Kassa ${r.name} ${r.active ? 'välja lülitatud' : 'sisse lülitatud'}`); await render(body);
        } catch (e) { refuse(msg, why(e)); }
      }));
    li.classList.add('one-line'); li.append(top, actions, msg);
    return li;
  }

  function addRegisterForm(p, body) {
    const wrap = el('details', 'staff-create register-create');
    wrap.append(el('summary', null, 'Lisa kassa'));
    const form = `p${p.id}/till/`;
    const code = drafts.hold(input('register-new-code', freeCode(st.locations.flatMap((x) => x.registers.map((r) => r.code)), (n) => `${p.code.slice(0, 27)}K${n}`), 32), `${form}code`);
    const offered = freeCode(p.registers.map((r) => r.name), (n) => `Kassa ${n}`);
    const name = drafts.hold(input('register-new-name', offered, 120), `${form}name`);
    const msg = el('div'); msg.setAttribute('role', 'status'); wrap.open = drafts.has(form);
    const save = button('Lisa kassa', 'primary-btn register-add', null, async () => {
      const c = code.value.trim(); const n = name.value.trim();
      if (!checked(code, name, msg)) return;
      try {
        await call('/api/v1/admin/registers', { method: 'POST', body: { location_id: p.id, code: c, name: n } });
        drafts.drop(form); st.flash = `Kassa ${n} lisatud kohta ${p.name}. See müüb, kui ${READY()}.`;
        announce(`Kassa ${n} lisatud`); await render(body);
      } catch (e) { refuse(msg, why(e), e.status === 409 ? code : null); }
    });
    // the suggested name is looked at first; a name the person wrote stands already
    onEnter(wrap, (from) => { if (from === code && name.value === offered) { name.focus(); name.select(); } else save.click(); });
    wrap.append(field('Kood', code), field('Nimi', name), save, drafts.mark(form), msg);
    return wrap;
  }

  return { render };
}
