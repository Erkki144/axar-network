// AXAR ONE — office: places (outlets) and their tills (#27, first slice).
//
// A new company is set up in the browser, no SQL: the owner adds a place and its tills,
// renames them and switches a till off (never deleted: its receipts and journal stay;
// not while its drawer is open). Codes are permanent and unique in the company. A place's
// manager runs only their own place; adding a place is for the owner or a company-wide
// manager. A new till sells only after a device is enrolled on it (Seadmed) and staff are
// granted to it (Töötajad). The server validates and audits everything.

const CODE_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$/;

export function createPlacesOffice({ call, el, stateBox, announce, button, field, errText }) {
  const st = { locations: [], canAdd: false, edit: null, flash: null };

  const why = (e, what) => {
    if (e && e.status === 409 && /drawer/.test(e.message || '')) return 'Selle kassa sahtel on avatud. Sulge enne sahtel.';
    if (e && e.status === 409) return `Sellise koodiga ${what} on juba olemas. Kood peab olema ettevõttes ainulaadne.`;
    if (e && e.status === 422) return 'Kontrolli välju: kood ainult tähed, numbrid, - ja _ (kuni 32), nimi ei tohi olla tühi.';
    if (e && e.status === 403) return 'Seda kohta ei saa sina muuta. Uue koha lisab omanik või kõigi kohtade juht.';
    return errText(e);
  };

  async function load() {
    const { data } = await call('/api/v1/admin/locations');
    st.locations = data.locations; st.canAdd = data.can_add_location;
  }

  async function render(body) {
    body.replaceChildren(el('p', 'muted-p', 'Laadin…'));
    try { await load(); } catch (e) { body.replaceChildren(stateBox('error', errText(e))); return; }
    body.replaceChildren(el('div', 'section-label', 'Kohad ja kassad'),
      el('p', 'muted', 'Lisa müügikohad ja nende kassad. Kood on püsiv (aruanded, import); nime saab muuta. ' +
        'Kassat ei kustutata, see lülitatakse välja – tšekid ja päevik jäävad alles. Uus koht saab kohe oma lao. Uus kassa müüb, kui sellele on ' +
        'seotud seade (Seadmed) ja töötajatele antud luba (Töötajad).'));
    if (st.flash) { body.append(stateBox('ok', st.flash)); st.flash = null; }
    if (st.canAdd) body.append(addPlaceForm(body));
    if (!st.locations.length) { body.append(stateBox('ok', 'Ühtegi kohta pole veel lisatud.')); return; }
    for (const p of st.locations) body.append(placeBox(p, body));
  }

  function input(cls, value, max, placeholder) {
    const i = el('input'); i.className = cls; i.value = value || ''; i.maxLength = max;
    if (placeholder) i.placeholder = placeholder; return i;
  }

  function checked(code, name, msg) {
    if (code !== null && !CODE_RE.test(code)) { msg.replaceChildren(stateBox('error', 'Kood: tähed, numbrid, - ja _ (kuni 32 märki), algab tähe või numbriga.')); return false; }
    if (!name) { msg.replaceChildren(stateBox('error', 'Sisesta nimi.')); return false; }
    return true;
  }

  function addPlaceForm(body) {
    const wrap = el('details', 'staff-create place-create'); wrap.id = 'place-create';
    wrap.append(el('summary', null, 'Lisa koht'));
    const code = input('place-new-code', '', 32, 'nt L2'); const name = input('place-new-name', '', 120, 'nt Sadama kohvik');
    const msg = el('div'); msg.setAttribute('role', 'status');
    wrap.append(field('Kood', code), field('Nimi', name), button('Lisa koht', 'primary-btn', 'place-add', async () => {
      const c = code.value.trim(); const n = name.value.trim();
      if (!checked(c, n, msg)) return;
      try {
        await call('/api/v1/admin/locations', { method: 'POST', body: { code: c, name: n } });
        st.flash = `Koht ${n} lisatud koos oma laoga. Lisa sellele kassad.`; announce(`Koht ${n} lisatud`); await render(body);
      } catch (e) { msg.replaceChildren(stateBox('error', why(e, 'koht'))); }
    }), msg);
    return wrap;
  }

  function placeBox(p, body) {
    const box = el('section', 'kitchen-place place-box'); box.dataset.location = p.code;
    const msg = el('div'); msg.setAttribute('role', 'status');
    if (st.edit === `l${p.id}`) {
      const name = input('place-edit-name', p.name, 120);
      box.append(field(`Koha ${p.code} nimi`, name),
        button('Salvesta', 'primary-btn place-save', null, async () => {
          const n = name.value.trim(); if (!checked(null, n, msg)) return;
          try {
            await call(`/api/v1/admin/locations/${p.id}`, { method: 'PUT', body: { name: n } });
            st.edit = null; announce(`Koht ${n} salvestatud`); await render(body);
          } catch (e) { msg.replaceChildren(stateBox('error', why(e, 'koht'))); }
        }),
        button('Loobu', 'secondary-btn', null, () => { st.edit = null; render(body); }), msg);
    } else {
      const top = el('div', 'recon-top');
      top.append(el('h3', 'place-name', p.name), el('small', null, `kood ${p.code}`),
        button('Muuda nime', 'secondary-btn place-edit', null, () => { st.edit = `l${p.id}`; render(body); }));
      box.append(top, msg);
    }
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

  function registerRow(r, body) {
    const li = el('li', `recon-row ${r.active ? 'ok' : 'warning'}`); li.dataset.register = r.code;
    const msg = el('div'); msg.setAttribute('role', 'status');
    if (st.edit === `r${r.id}`) {
      const name = input('register-edit-name', r.name, 120);
      li.append(field(`Kassa ${r.code} nimi`, name),
        button('Salvesta', 'primary-btn register-save', null, async () => {
          const n = name.value.trim(); if (!checked(null, n, msg)) return;
          try {
            await call(`/api/v1/admin/registers/${r.id}`, { method: 'PUT', body: { name: n } });
            st.edit = null; announce(`Kassa ${n} salvestatud`); await render(body);
          } catch (e) { msg.replaceChildren(stateBox('error', why(e, 'kassa'))); }
        }),
        button('Loobu', 'secondary-btn', null, () => { st.edit = null; render(body); }), msg);
      return li;
    }
    const top = el('div', 'recon-top');
    top.append(el('strong', 'register-name', r.name), el('small', null, `${r.code} · ${r.active ? 'töös' : 'välja lülitatud'}`));
    const actions = el('div', 'q-actions');
    actions.append(button('Muuda nime', 'secondary-btn register-edit', null, () => { st.edit = `r${r.id}`; render(body); }),
      button(r.active ? 'Lülita välja' : 'Lülita sisse', 'secondary-btn register-toggle', null, async () => {
        try {
          await call(`/api/v1/admin/registers/${r.id}`, { method: 'PUT', body: { active: !r.active } });
          announce(`Kassa ${r.name} ${r.active ? 'välja lülitatud' : 'sisse lülitatud'}`); await render(body);
        } catch (e) { msg.replaceChildren(stateBox('error', why(e, 'kassa'))); }
      }));
    li.append(top, actions, msg);
    return li;
  }

  function addRegisterForm(p, body) {
    const wrap = el('details', 'staff-create register-create');
    wrap.append(el('summary', null, 'Lisa kassa'));
    const code = input('register-new-code', '', 32, `nt ${p.code}K${p.registers.length + 1}`);
    const name = input('register-new-name', '', 120, `nt Kassa ${p.registers.length + 1}`);
    const msg = el('div'); msg.setAttribute('role', 'status');
    wrap.append(field('Kood', code), field('Nimi', name), button('Lisa kassa', 'primary-btn register-add', null, async () => {
      const c = code.value.trim(); const n = name.value.trim();
      if (!checked(c, n, msg)) return;
      try {
        await call('/api/v1/admin/registers', { method: 'POST', body: { location_id: p.id, code: c, name: n } });
        st.flash = `Kassa ${n} lisatud kohta ${p.name}. Seo sellele seade (Seadmed) ja anna töötajatele luba (Töötajad).`;
        announce(`Kassa ${n} lisatud`); await render(body);
      } catch (e) { msg.replaceChildren(stateBox('error', why(e, 'kassa'))); }
    }), msg);
    return wrap;
  }

  return { render };
}
