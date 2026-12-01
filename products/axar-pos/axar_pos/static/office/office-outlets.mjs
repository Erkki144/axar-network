// AXAR ONE — office: outlets, tills and till devices.
//
// The office decides which physical device is which till. "Seo uus seade"
// creates a one-time code (15 min); on the till computer the code is typed
// once at /one/ and the device is bound to exactly that till for good (until
// revoked here). Cashiers never choose a till.

export function createOutletsOffice({ call, el, stateBox, announce, button, field, errText }) {
  const st = { outlets: [], devices: [], code: null };

  async function load() {
    const [{ data: outlets }, { data: devices }] = await Promise.all([
      call('/api/v1/admin/locations'), call('/api/v1/admin/devices')]);
    st.outlets = outlets; st.devices = devices.filter((d) => !d.revoked);
  }

  async function render(body) {
    body.replaceChildren(el('p', 'muted-p', 'Laadin…'));
    try { await load(); } catch (e) { body.replaceChildren(stateBox('error', errText(e))); return; }
    body.replaceChildren(el('div', 'section-label', 'Müügikohad, kassad ja kassaseadmed'),
      el('p', 'muted', 'Iga kassaseade seotakse siin ühe kassaga. Kassapidaja ei vali kassat kunagi ise.'));
    if (st.code) body.append(codeBox());
    const list = el('div', 'outlet-list'); list.id = 'outlet-list';
    for (const o of st.outlets) list.append(outletCard(o, body));
    body.append(list, newOutletForm(body));
  }

  function codeBox() {
    const c = st.code;
    const b = el('div', 'state-box ok'); b.id = 'enroll-code-box';
    const code = el('strong', 'pin-once', c.code); code.id = 'enroll-code-value';
    b.append(el('span', null, `Sidumiskood kassale ${c.till}: `), code,
      el('p', null, 'Ava kassa arvutis või tahvlis aadress /one/ ja sisesta see kood. Kood kehtib 15 minutit ja ühe korra.'),
      button('Peida', 'secondary-btn', 'enroll-code-hide', () => { st.code = null; b.remove(); }));
    return b;
  }

  function outletCard(o, body) {
    const card = el('section', 'recon-row ok outlet-card'); card.dataset.location = o.code;
    card.append(el('strong', 'outlet-name', o.name));
    const tills = el('ul', 'trace-list');
    for (const r of o.registers) {
      const li = el('li', 'till-row'); li.dataset.register = r.code;
      const devs = st.devices.filter((d) => d.register_id === r.id);
      li.append(el('span', 'till-name', r.name), el('small', 'muted',
        devs.length ? ` · seade: ${devs.map((d) => d.name + (d.last_seen_at ? '' : ' (pole veel kasutatud)')).join(', ')}`
          : ' · seadet pole seotud'));
      const msg = el('div'); msg.setAttribute('role', 'status');
      li.append(button('Seo uus seade', 'secondary-btn enroll-new', null, async () => {
        try {
          const { data } = await call('/api/v1/admin/enrollment-codes', { method: 'POST', body: {
            location_id: o.id, register_id: r.id, device_name: r.name } });
          st.code = { code: data.code, till: r.name };
          announce('Sidumiskood loodud'); await render(body);
        } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
      }));
      for (const d of devs) {
        li.append(button(`Tühista seade „${d.name}“`, 'secondary-btn device-revoke', null, async () => {
          if (!confirm(`Tühistan seadme „${d.name}“? Selle kassa sessioonid lõpevad kohe.`)) return;
          try { await call(`/api/v1/admin/devices/${d.id}/revoke`, { method: 'POST' }); await render(body); }
          catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
        }));
      }
      li.append(msg);
      tills.append(li);
    }
    if (!o.registers.length) tills.append(el('li', 'muted', 'Kassasid pole veel.'));
    const name = el('input'); name.className = 'till-new-name'; name.placeholder = 'Uue kassa nimi, nt Kassa 2';
    const msg = el('div'); msg.setAttribute('role', 'status');
    const add = button('Lisa kassa', 'secondary-btn till-add', null, async () => {
      if (!name.value.trim()) { msg.replaceChildren(stateBox('error', 'Sisesta kassa nimi.')); return; }
      try {
        await call(`/api/v1/admin/locations/${o.id}/registers`, { method: 'POST', body: { name: name.value.trim() } });
        announce('Kassa lisatud'); await render(body);
      } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    });
    const row = el('div', 'q-actions'); row.append(name, add);
    card.append(tills, row, msg);
    return card;
  }

  function newOutletForm(body) {
    const wrap = el('details', 'staff-create'); wrap.id = 'outlet-create';
    wrap.append(el('summary', null, 'Lisa müügikoht'));
    const name = el('input'); name.id = 'outlet-new-name'; name.maxLength = 100;
    const msg = el('div'); msg.setAttribute('role', 'status');
    const save = button('Lisa müügikoht', 'primary-btn', 'outlet-new-save', async () => {
      if (!name.value.trim()) { msg.replaceChildren(stateBox('error', 'Sisesta nimi.')); return; }
      try {
        await call('/api/v1/admin/locations', { method: 'POST', body: { name: name.value.trim() } });
        announce('Müügikoht lisatud'); await render(body);
      } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    });
    wrap.append(el('p', 'muted', 'Müügikohaga luuakse kohe ka selle ladu. Lisa seejärel kassad.'), field('Nimi', name), save, msg);
    return wrap;
  }

  return { render };
}
