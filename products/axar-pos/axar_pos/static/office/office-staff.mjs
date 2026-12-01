// AXAR ONE — office: staff, till PINs and register grants (#81).
//
// The PIN is the cashier's identity at the till; the DEVICE decides the
// register. Here the manager decides who may work on which till, and lets the
// server generate a unique PIN that is shown once and never stored in clear.
// Everything is decided and enforced by the server; this module only shows
// its answers and sends the manager's choices.

const ROLE_ET = { cashier: 'kassapidaja', waiter: 'teenindaja', kitchen: 'köök', manager: 'juht', owner: 'omanik' };
const TILL_ROLES = ['cashier', 'waiter', 'kitchen', 'manager'];

export function createStaffOffice({ call, el, stateBox, announce, button, field, errText }) {
  const st = { staff: [], registers: [], open: null, shownPin: null };

  const locName = (id) => (id == null ? 'kõik asukohad'
    : st.registers.find((r) => r.location.id === id)?.location.name || `asukoht ${id}`);

  /** Registers at the locations where this person holds a role. */
  function eligible(s) {
    const locs = new Set(s.roles.map((r) => r.location_id));
    return st.registers.filter((r) => locs.has(null) || locs.has(r.location.id));
  }

  async function load() {
    const [{ data: staff }, { data: registers }] = await Promise.all([
      call('/api/v1/admin/staff'), call('/api/v1/admin/registers')]);
    st.staff = staff; st.registers = registers;
  }

  async function render(body) {
    body.replaceChildren(el('p', 'muted-p', 'Laadin…'));
    try { await load(); } catch (e) { body.replaceChildren(stateBox('error', errText(e))); return; }
    body.replaceChildren();
    const head = el('div', 'inv-head');
    head.append(el('div', 'section-label', 'Töötajad, PIN-id ja kassad'));
    body.append(head, el('p', 'muted',
      'Kassas sisestab töötaja ainult oma PIN-i. Kassa tuleb seadmest; siin otsustad, millistes kassades ta tohib töötada. ' +
      'Muudatus jõustub avatud kassasessioonile kohe järgmisel tegevusel.'));
    const legacy = st.staff.filter((s) => s.active && s.has_pin && !s.pin_indexed);
    if (legacy.length) {
      const warn = stateBox('unconfirmed',
        `${legacy.length} töötaja PIN on vanast süsteemist ja ainult-PIN sisselogimine ei leia seda veel: ` +
        `${legacy.map((s) => s.display_name).join(', ')}. Genereeri neile uus PIN.`);
      warn.id = 'staff-legacy-warning';
      body.append(warn);
    }
    if (st.shownPin) body.append(pinOnce());
    if (st.shownTotp) body.append(totpOnce());
    body.append(createForm(body));
    const list = el('ul', 'recon-list'); list.id = 'staff-list';
    for (const s of st.staff) list.append(row(s, body));
    body.append(list);
  }

  /** A generated PIN is shown ONCE, to be handed over in person. */
  function pinOnce() {
    const box = el('div', 'state-box ok'); box.id = 'staff-pin-once';
    const pin = el('strong', 'pin-once'); pin.id = 'staff-pin-value'; pin.textContent = st.shownPin.pin;
    box.append(el('span', null, `Uus PIN töötajale ${st.shownPin.name}: `), pin,
      el('p', 'muted', 'Anna see töötajale isiklikult. Seda ei näidata enam kunagi ega salvestata loetaval kujul.'),
      button('Peida', 'secondary-btn', 'staff-pin-hide', () => { st.shownPin = null; box.remove(); }));
    return box;
  }

  function createForm(body) {
    const wrap = el('details', 'staff-create'); wrap.id = 'staff-create';
    wrap.append(el('summary', null, 'Lisa töötaja'));
    const name = el('input'); name.id = 'staff-new-name'; name.maxLength = 100;
    const role = el('select'); role.id = 'staff-new-role';
    for (const r of TILL_ROLES) { const o = el('option', null, ROLE_ET[r]); o.value = r; role.append(o); }
    const loc = el('select'); loc.id = 'staff-new-location';
    const seen = new Map(st.registers.map((r) => [r.location.id, r.location.name]));
    for (const [id, n] of seen) { const o = el('option', null, n); o.value = String(id); loc.append(o); }
    // A tenant-wide role (e.g. the manager who approves prices for every outlet).
    const all = el('option', null, 'Kõik müügikohad'); all.value = 'all'; loc.append(all);
    const msg = el('div'); msg.setAttribute('role', 'status');
    const save = button('Lisa ja genereeri PIN', 'primary-btn', 'staff-new-save', async () => {
      if (!name.value.trim()) { msg.replaceChildren(stateBox('error', 'Sisesta nimi.')); return; }
      try {
        const { data: created } = await call('/api/v1/admin/staff', { method: 'POST', body: {
          display_name: name.value.trim(), roles: [{ role: role.value, location_id: loc.value === 'all' ? null : Number(loc.value) }] } });
        const { data } = await call(`/api/v1/admin/staff/${created.id}/pin/generate`, { method: 'POST' });
        st.shownPin = { name: created.display_name, pin: data.pin };
        announce(`Töötaja ${created.display_name} lisatud`);
        await render(body);
      } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    });
    wrap.append(field('Nimi', name), field('Roll', role), field('Asukoht', loc), save, msg);
    return wrap;
  }

  function row(s, body) {
    const li = el('li', `recon-row ${s.active ? 'ok' : 'warning'}`); li.dataset.staff = s.id;
    const roles = s.roles.map((r) => `${ROLE_ET[r.role] || r.role} · ${locName(r.location_id)}`).join(', ');
    const pinState = !s.has_pin ? 'PIN puudub' : s.pin_indexed ? 'PIN korras' : 'PIN vajab uuendamist';
    const granted = s.register_ids.length
      ? s.register_ids.map((id) => st.registers.find((r) => r.id === id)?.name || `kassa ${id}`).join(', ')
      : 'kõik oma asukoha kassad';
    const top = el('div', 'recon-top');
    top.append(el('strong', 'staff-name', s.display_name), el('small', null, roles || '—'));
    const info = el('p', 'muted staff-info', `${s.active ? '' : 'Deaktiveeritud · '}${pinState} · Kassad: ${granted}`);
    li.append(top, info);
    if (!s.active) return li;
    const msg = el('div'); msg.setAttribute('role', 'status');
    const gen = button(s.has_pin ? 'Genereeri uus PIN' : 'Genereeri PIN', 'secondary-btn staff-gen-pin', null, async () => {
      try {
        const { data } = await call(`/api/v1/admin/staff/${s.id}/pin/generate`, { method: 'POST' });
        st.shownPin = { name: s.display_name, pin: data.pin };
        await render(body);
      } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    });
    const edit = button('Kassad', 'secondary-btn staff-edit-grants', null, () => {
      st.open = st.open === s.id ? null : s.id; render(body);
    });
    const actions = el('div', 'q-actions'); actions.append(gen, edit);
    if (s.roles.some((r) => r.role === 'manager' || r.role === 'owner')) {
      actions.append(button(s.has_back_office_login ? 'Uus kontori parool' : 'Loo kontori sisselogimine',
        'secondary-btn staff-office-login', null, () => { st.creds = st.creds === s.id ? null : s.id; render(body); }));
    }
    li.append(actions);
    if (st.creds === s.id) li.append(credentialsForm(s, body, msg));
    if (st.open === s.id) li.append(grantsEditor(s, body, msg));
    li.append(msg);
    return li;
  }

  /** A manager's own office login (password + authenticator). Owner only;
   * the authenticator key is shown once and never stored in clear. */
  function credentialsForm(s, body, msg) {
    const box = el('fieldset', 'staff-grants'); box.id = 'staff-creds';
    box.append(el('legend', null, `Kontori sisselogimine: ${s.display_name}`));
    const login = el('input'); login.id = 'staff-creds-login'; login.value = s.login || '';
    const pw = el('input'); pw.id = 'staff-creds-password'; pw.type = 'password'; pw.autocomplete = 'new-password';
    const save = button('Salvesta', 'primary-btn', 'staff-creds-save', async () => {
      try {
        const { data } = await call(`/api/v1/admin/staff/${s.id}/credentials`, { method: 'PUT', body: {
          login: login.value.trim(), password: pw.value } });
        pw.value = ''; st.creds = null;
        st.shownTotp = { name: s.display_name, login: login.value.trim(), secret: data.totp_secret };
        await render(body);
      } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    });
    box.append(field('Kasutajanimi (väiketähed)', login), field('Parool (vähemalt 12 märki)', pw), save,
      el('p', 'muted', 'Juht lisab järgmisena näidatava võtme oma autentimisrakendusse. Vanad kontorisessioonid lõpevad.'));
    return box;
  }

  function totpOnce() {
    const b = el('div', 'state-box ok'); b.id = 'staff-totp-once';
    const key = el('strong', 'pin-once', st.shownTotp.secret.replace(/(.{4})/g, '$1 ').trim()); key.id = 'staff-totp-value';
    b.append(el('span', null, `${st.shownTotp.name} (kasutajanimi ${st.shownTotp.login}) — autentimisrakenduse võti: `), key,
      el('p', 'muted', 'Näidatakse ainult üks kord. Rakenduses: Lisa konto → Sisesta võti käsitsi.'),
      button('Peida', 'secondary-btn', 'staff-totp-hide', () => { st.shownTotp = null; b.remove(); }));
    return b;
  }

  function grantsEditor(s, body, msg) {
    const box = el('fieldset', 'staff-grants'); box.id = 'staff-grants';
    box.append(el('legend', null, `Kassad, kus ${s.display_name} tohib töötada`));
    const regs = eligible(s);
    if (!regs.length) { box.append(el('p', 'muted', 'Tal pole rolli üheski kassaga asukohas.')); return box; }
    const boxes = [];
    for (const r of regs) {
      const cb = el('input'); cb.type = 'checkbox'; cb.value = String(r.id); cb.dataset.register = r.code;
      cb.checked = !s.register_ids.length || s.register_ids.includes(r.id);
      const l = el('label', 'staff-grant'); l.append(cb, el('span', null, `${r.location.name} · ${r.name}`));
      boxes.push(cb); box.append(l);
    }
    box.append(el('p', 'muted', 'Kõik märgitud = kõik tema asukoha kassad, ka hiljem lisatavad.'));
    const save = button('Salvesta kassad', 'primary-btn', 'staff-grants-save', async () => {
      const chosen = boxes.filter((b) => b.checked).map((b) => Number(b.value));
      if (!chosen.length) { msg.replaceChildren(stateBox('error', 'Vali vähemalt üks kassa (või deaktiveeri töötaja).')); return; }
      const ids = chosen.length === boxes.length ? [] : chosen;
      try {
        await call(`/api/v1/admin/staff/${s.id}/registers`, { method: 'PUT', body: { register_ids: ids } });
        st.open = null; announce('Kassad salvestatud'); await render(body);
      } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    });
    box.append(save);
    return box;
  }

  return { render };
}
