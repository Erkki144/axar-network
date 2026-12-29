// AXAR ONE — office: till devices (button audit G4).
//
// A till works only on an enrolled device; the DEVICE decides the register
// (#81). Here the manager creates a one-time enrolment code for a new device,
// sees every device with its register and when it was last used, and revokes
// a lost or replaced one (its open sessions end at once). The server decides
// and audits everything; this module only shows its answers.

import { createDrafts, enterSteps, wrongField } from './fill.mjs';

export function createDevicesOffice({ call, el, stateBox, announce, button, field, errText }) {
  const st = { devices: [], registers: [], code: null, confirm: null };
  const drafts = createDrafts(el);
  /** The reason beside the button; the field it is about is marked and gets the cursor. */
  const refuse = (msg, text, input) => { msg.replaceChildren(stateBox('error', text)); if (input) wrongField(input); };

  const when = (iso) => (iso ? new Date(iso).toLocaleString('et-EE', { dateStyle: 'short', timeStyle: 'short' }) : '—');
  const regOf = (id) => st.registers.find((r) => r.id === id);

  async function load() {
    const [{ data: devices }, { data: registers }] = await Promise.all([
      call('/api/v1/admin/devices'), call('/api/v1/admin/registers')]);
    st.devices = [...devices].sort((a, b) => Number(a.revoked) - Number(b.revoked) || a.name.localeCompare(b.name, 'et'));
    st.registers = registers;
  }

  async function render(body) {
    body.replaceChildren(el('p', 'muted-p', 'Laadin…'));
    try { await load(); } catch (e) { body.replaceChildren(stateBox('error', errText(e))); return; }
    body.replaceChildren(el('div', 'section-label', 'Kassaseadmed'),
      el('p', 'muted', 'Kassa töötab ainult seotud seadmes ja seade määrab kassa. Uus seade seotakse ühekordse koodiga; ' +
        'kadunud või välja vahetatud seade tühistatakse ja selle avatud sessioonid lõpevad kohe.'));
    if (st.code) body.append(codeOnce());
    body.append(createForm(body));
    if (!st.devices.length) { body.append(stateBox('none', 'Ühtegi seadet pole veel seotud.')); return; }
    const list = el('ul', 'recon-list'); list.id = 'device-list';
    for (const d of st.devices) list.append(row(d, body));
    body.append(list);
  }

  /** The enrolment code is shown ONCE; the server keeps only its hash. */
  function codeOnce() {
    const box = el('div', 'state-box ok'); box.id = 'device-code-once';
    const code = el('strong', 'pin-once'); code.id = 'device-code-value'; code.textContent = st.code.code;
    box.append(el('span', null, `Sidumiskood seadmele ${st.code.name}: `), code,
      el('p', 'muted', `Sisesta see uue seadme kassaekraanil. Kood kehtib ühe korra kuni ${when(st.code.expires_at)}.`),
      button('Peida', 'secondary-btn', 'device-code-hide', () => { st.code = null; box.remove(); }));
    return box;
  }

  function createForm(body) {
    const wrap = el('details', 'staff-create'); wrap.id = 'device-create';
    wrap.append(el('summary', null, 'Seo uus seade'));
    const name = el('input'); name.id = 'device-new-name'; name.maxLength = 100; name.placeholder = 'nt Kassa 2 tahvel';
    const reg = el('select'); reg.id = 'device-new-register';
    for (const r of st.registers.filter((x) => x.active !== false)) {
      const o = el('option', null, `${r.location.name} · ${r.name}`); o.value = String(r.id); reg.append(o);
    }
    drafts.hold(name, 'device/name'); drafts.hold(reg, 'device/register'); wrap.open = drafts.has('device/');
    const msg = el('div'); msg.setAttribute('role', 'status');
    const save = button('Loo sidumiskood', 'primary-btn', 'device-new-save', async () => {
      const r = regOf(Number(reg.value));
      if (!name.value.trim()) { refuse(msg, 'Sisesta seadme nimi.', name); return; }
      if (!r) { refuse(msg, st.registers.length ? 'Vali kassa.' : 'Lisa enne kassa: Kohad ja kassad.', reg); return; }
      try {
        const { data } = await call('/api/v1/admin/enrollment-codes', { method: 'POST', body: {
          location_id: r.location.id, register_id: r.id, device_name: name.value.trim() } });
        drafts.drop('device/'); st.code = { ...data, name: name.value.trim() };
        announce('Sidumiskood loodud');
        await render(body);
      } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    });
    enterSteps([name], save);
    wrap.append(field('Seadme nimi', name), field('Kassa', reg), save, drafts.mark('device/'), msg);
    return wrap;
  }

  function row(d, body) {
    const li = el('li', `recon-row ${d.revoked ? 'warning' : 'ok'}`); li.dataset.device = d.id;
    const r = regOf(d.register_id);
    const top = el('div', 'recon-top');
    top.append(el('strong', 'device-name', d.name),
      el('small', null, r ? `${r.location.name} · ${r.name}` : 'kassa määramata – ei saa müüa'));
    li.append(top, el('p', 'muted device-info',
      `${d.revoked ? 'Tühistatud · ' : ''}Seotud ${when(d.created_at)} · viimati kasutatud ${when(d.last_seen_at)}`));
    if (d.revoked) return li;
    const msg = el('div'); msg.setAttribute('role', 'status');
    const actions = el('div', 'q-actions');
    if (st.confirm === d.id) {
      // Second explicit step: revoking ends the till's sessions at once.
      actions.append(
        button('Kinnita tühistamine', 'primary-btn device-revoke-confirm', null, async () => {
          try {
            await call(`/api/v1/admin/devices/${d.id}/revoke`, { method: 'POST' });
            st.confirm = null; announce(`Seade ${d.name} tühistatud`); await render(body);
          } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
        }),
        button('Loobu', 'secondary-btn', null, () => { st.confirm = null; render(body); }));
    } else {
      actions.append(button('Tühista seade', 'secondary-btn device-revoke', null, () => { st.confirm = d.id; render(body); }));
    }
    if (st.confirm === d.id) {
      li.append(el('p', 'device-revoke-note', 'Pärast tühistamist ei võta keskserver sellelt seadmelt enam midagi vastu. Kui kassa veel töötab, lase tal enne saata kõik müügid ja tagastused. Selles kassas tehtud oste saab seejärel tagastada teises kassas.'));
    }
    li.append(actions, msg);
    return li;
  }

  return { render };
}
