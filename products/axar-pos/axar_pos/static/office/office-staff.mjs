// AXAR ONE — office: staff, till PINs and register grants (#81).
//
// The PIN is the cashier's identity at the till; the DEVICE decides the
// register. Here the manager decides who may work on which till, and lets the
// server generate a unique PIN that is shown once and never stored in clear.
// Everything is decided and enforced by the server; this module only shows
// its answers and sends the manager's choices.
//
// Office access (#60 golden journey): the owner gives a manager their own
// office login (user name + password); the server returns the authenticator
// key ONCE. Without it a new company has only the owner in the office, and the
// four-eyes price approval could never be done in the browser.

import { createAccessEditor } from './office-people-access.mjs';
import { saveBar } from './save-bar.mjs';
import { createDrafts, enterSteps, wrongField } from './fill.mjs';

const ROLE_ET = { cashier: 'kassapidaja', waiter: 'teenindaja', kitchen: 'köök', manager: 'juhataja', owner: 'omanik' };
const TILL_ROLES = ['cashier', 'waiter', 'kitchen', 'manager'];
const OFFICE_ROLES = new Set(['manager', 'owner']);

export function createStaffOffice({ call, el, stateBox, announce, button, field, errText, canPolicy, asOwner }) {
  /** Being a manager is given and taken only by the owner (F213); the server refuses it to others. */
  const offered = () => (asOwner() ? TILL_ROLES : TILL_ROLES.filter((r) => r !== 'manager'));
  const st = { staff: [], registers: [], places: [], open: null, openAccess: null, shownPin: null, shownTotp: null, confirmOff: null, change: null, openPolicy:null, search:'' };
  const drafts = createDrafts(el);
  /** The reason beside the button; the field it is about is marked and gets the cursor. */
  const refuse = (msg, text, input) => { msg.replaceChildren(stateBox('error', text)); if (input) wrongField(input); };

  const locName = (id) => (id == null ? 'kõik kohad'
    : st.places.find((p) => p.id === id)?.name || `koht ${id}`);

  /** Registers at the locations where this person holds a role. */
  function eligible(s) {
    const locs = new Set(s.roles.map((r) => r.location_id));
    return st.registers.filter((r) => locs.has(null) || locs.has(r.location.id));
  }

  async function load() {
    // Button audit 13.12: places come from "Kohad ja kassad", so staff can be added to a
    // place before its first till exists (grants are added later under "Kassad").
    const [{ data: staff }, { data: registers }, { data: locs }] = await Promise.all([
      call('/api/v1/admin/staff'), call('/api/v1/admin/registers'), call('/api/v1/admin/locations')]);
    st.staff = staff; st.registers = registers; st.places = locs.locations;
  }

  /** Drawn anew after every change; the page stays where the person was (an open form may be far down the list). */
  async function render(body) {
    const at = window.scrollY; await draw(body); if (at) window.scrollTo(0, at);
  }
  async function draw(body) {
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
    const search=el('input');search.type='search';search.id='staff-search';search.placeholder='Otsi töötajat nime või rolli järgi';search.value=st.search;
    const paint=()=>{list.replaceChildren();const q=st.search.trim().toLocaleLowerCase('et-EE');for(const s of st.staff.filter(s=>!q||(s.display_name+' '+s.roles.map(r=>ROLE_ET[r.role]||r.role).join(' ')).toLocaleLowerCase('et-EE').includes(q)))list.append(row(s,body));};
    search.addEventListener('input',()=>{st.search=search.value;paint();});body.append(field('Otsi töötajat',search),list);paint();
  }

  /** A generated PIN is shown ONCE, to be handed over in person. */
  function pinOnce() {
    const box = el('div', 'state-box ok'); box.id = 'staff-pin-once';
    const pin = el('strong', 'pin-once'); pin.id = 'staff-pin-value'; pin.textContent = st.shownPin.pin;
    box.append(el('span', null, `Uus PIN töötajale ${st.shownPin.name}: `), pin,
      el('p', 'muted', 'Anna see töötajale isiklikult. Seda ei näidata enam kunagi ega salvestata loetaval kujul.'),
      ...(st.shownPin.replaced ? [el('p', 'muted', 'Vana PIN ei kehti ja sellega avatud kassad lukustuvad. Ühenduseta kassa lukustub, kui ühendus taastub.')] : []),
      ...(st.shownPin.access ? [el('p', 'muted', 'Vana kontori ligipääs enam ei kehti. Vajaduse korral annab omanik uue.')] : []),
      button('Peida', 'secondary-btn', 'staff-pin-hide', () => { st.shownPin = null; box.remove(); }));
    return box;
  }

  /** The authenticator key of a new office login is shown ONCE. */
  function totpOnce() {
    const box = el('div', 'state-box ok'); box.id = 'staff-totp-once';
    const key = el('strong', 'pin-once'); key.id = 'staff-totp-value';
    key.textContent = st.shownTotp.secret.replace(/(.{4})/g, '$1 ').trim();
    const uri = el('code', 'muted', st.shownTotp.uri); uri.id = 'staff-totp-uri';
    const more = el('details'); more.append(el('summary', null, 'Võtme link (kui rakendus seda toetab)'), uri);
    box.append(el('span', null, `Kontori ligipääs: ${st.shownTotp.name}, kasutajanimi ${st.shownTotp.login}. `
      + 'Lisa see võti tema autentimisrakendusse: '), key, more,
      el('p', 'muted', 'Võtit ei näidata enam kunagi. Parooli ütleb ta ise; sina seda ei näe.'),
      button('Peida', 'secondary-btn', 'staff-totp-hide', () => { st.shownTotp = null; box.remove(); }));
    return box;
  }

  function accessEditor(s, body, msg) {
    const box = el('fieldset', 'staff-access'); box.id = 'staff-access';
    box.append(el('legend', null, `Kontori ligipääs: ${s.display_name}`));
    const login = el('input'); login.id = 'staff-access-login'; login.maxLength = 64; login.autocomplete = 'off';
    login.value = s.login || '';
    const pw = el('input'); pw.id = 'staff-access-password'; pw.type = 'password'; pw.autocomplete = 'new-password';
    const pw2 = el('input'); pw2.id = 'staff-access-password2'; pw2.type = 'password'; pw2.autocomplete = 'new-password';
    const save = button('Salvesta ja näita võtit', 'primary-btn', 'staff-access-save', async () => {
      const l = login.value.trim();
      if (!/^[a-z0-9._-]{3,64}$/.test(l)) { refuse(msg, 'Kasutajanimi: 3–64 väiketähte, numbrit või . _ -', login); return; }
      if (pw.value.length < 12) { refuse(msg, 'Parool peab olema vähemalt 12 märki.', pw); return; }
      if (pw.value !== pw2.value) { refuse(msg, 'Paroolid ei ühti.', pw2); return; }
      try {
        const { data } = await call(`/api/v1/admin/staff/${s.id}/credentials`, { method: 'PUT',
          body: { login: l, password: pw.value } });
        pw.value = ''; pw2.value = '';
        st.openAccess = null; st.shownTotp = { name: s.display_name, login: l, secret: data.totp_secret, uri: data.otpauth_uri };
        announce(`${s.display_name}: kontori ligipääs antud`);
        await render(body);
      } catch (e) {
        const taken = /login is already used/.test(e.message);         // only the name is wrong: the password may stay
        if (!taken) { pw.value = ''; pw2.value = ''; }
        refuse(msg, errText(e), taken ? login : null);
      }
    });
    enterSteps([login, pw, pw2], save);
    box.append(el('p', 'muted', s.has_back_office_login
      ? 'Uus parool ja uus võti: vana võti ja avatud kontorisessioonid lõpevad kohe.'
      : 'Ainult omanik saab anda. Juhataja logib kontorisse oma kasutajanime, parooli ja autentimisrakenduse koodiga.'),
      field('Kasutajanimi', login), field('Parool (vähemalt 12 märki)', pw), field('Parool uuesti', pw2), save);
    return box;
  }

  function createForm(body) {
    const wrap = el('details', 'staff-create'); wrap.id = 'staff-create';
    wrap.append(el('summary', null, 'Lisa töötaja'));
    const name = el('input'); name.id = 'staff-new-name'; name.maxLength = 100;
    const role = el('select'); role.id = 'staff-new-role';
    for (const r of offered()) { const o = el('option', null, ROLE_ET[r]); o.value = r; role.append(o); }
    const loc = el('select'); loc.id = 'staff-new-location';
    for (const p of st.places) { const o = el('option', null, p.name); o.value = String(p.id); loc.append(o); }
    // #60: somebody for every location; the server allows it only to an owner or an all-locations manager.
    const all = el('option', null, 'Kõik kohad'); all.value = 'all'; loc.append(all);
    for (const [k, x] of Object.entries({ name, role, loc })) drafts.hold(x, `new/${k}`);
    wrap.open = drafts.has('new/');
    const msg = el('div'); msg.setAttribute('role', 'status');
    const save = button('Lisa ja genereeri PIN', 'primary-btn', 'staff-new-save', async () => {
      if (!name.value.trim()) { refuse(msg, 'Sisesta nimi.', name); return; }
      if (st.staff.some((s) => !s.active && s.display_name === name.value.trim())) {
        refuse(msg, `${name.value.trim()} on siin varem töötanud. Vajuta nimekirjas tema juures „Too tagasi tööle“. Kui see on teine inimene, lisa nimele täht või perekonnanimi.`, name);
        return;
      }
      try {
        const everywhere = loc.value === 'all';
        // #81 explicit grants: the new person may work on this location's tills (changeable under "Kassad").
        const regs = st.registers.filter((r) => (everywhere || r.location.id === Number(loc.value)) && r.active !== false)
          .map((r) => r.id);
        // Button audit 13.12: person, grants and a generated PIN in ONE server transaction -
        // a failure leaves nobody half-created.
        const { data: created } = await call('/api/v1/admin/staff', { method: 'POST', body: {
          display_name: name.value.trim(), roles: [{ role: role.value, location_id: everywhere ? null : Number(loc.value) }],
          register_ids: regs, generate_pin: true } });
        // The answer with the PIN was lost and this is the repeated one: the server never keeps a PIN, so a new one is made (F116).
        if (!created.pin) created.pin = (await call(`/api/v1/admin/staff/${created.id}/pin/generate`, { method: 'POST' })).data.pin;
        drafts.drop('new/'); st.shownPin = { name: created.display_name, pin: created.pin };
        announce(`Töötaja ${created.display_name} lisatud`);
        await render(body);
      } catch (e) { refuse(msg, errText(e), /with this name already/.test(e.message) ? name : null); }
    });
    enterSteps([name], save);
    wrap.append(field('Nimi', name), field('Roll', role), field('Koht', loc), el('p', 'muted', 'Uus PIN on 4-kohaline.'), save, drafts.mark('new/'), msg);
    return wrap;
  }

  // F112: a name with a typo, a promotion or a move to another place. It stays the same person: PIN and history.
  const formOf = (s) => `c${s.id}/`;
  function openChange(s) {
    drafts.drop(formOf(s));
    // What the person looked like when the form was opened: the server refuses a change based on an older picture.
    st.change = { id: s.id, version: s.version, next: s.roles.length,
      rows: s.roles.map((r, i) => ({ key: i, role: r.role, loc: r.location_id })) };
  }
  function closeChange(s) { drafts.drop(formOf(s)); st.change = null; }

  /** The tills after the change: kept where a role remains; at a place that is new, all its tills, as for a new person. */
  function tillsAfter(s, roles) {
    const at = (rows, loc) => rows.some((r) => r.location_id === null || r.location_id === loc);
    return st.registers.filter((r) => at(roles, r.location.id)
      && (s.register_ids.includes(r.id) || (!at(s.roles, r.location.id) && r.active !== false))).map((r) => r.id);
  }

  function changeEditor(s, body, msg) {
    const box = el('fieldset', 'staff-grants'); box.id = 'staff-change';
    box.append(el('legend', null, `Muuda: ${s.display_name}`));
    const name = el('input'); name.id = 'staff-change-name'; name.maxLength = 100; name.value = s.display_name;
    drafts.hold(name, `${formOf(s)}name`);
    box.append(field('Nimi', name));
    const read = [];
    for (const r of st.change.rows) {
      const line = el('div', 'staff-role'); line.dataset.role = String(r.key);
      const role = el('select'); role.className = 'staff-change-role';
      // The owner's role is shown when the person has it; it is not offered to others here, as when adding.
      const fixed = r.role === 'manager' && !asOwner();
      for (const k of fixed ? ['manager'] : r.role === 'owner' ? ['owner', ...TILL_ROLES] : offered()) { const o = el('option', null, ROLE_ET[k]); o.value = k; role.append(o); }
      role.value = r.role;
      const loc = el('select'); loc.className = 'staff-change-place';
      for (const p of st.places) { const o = el('option', null, p.name); o.value = String(p.id); loc.append(o); }
      const all = el('option', null, 'Kõik kohad'); all.value = 'all'; loc.append(all);
      loc.value = r.loc === null ? 'all' : String(r.loc);
      drafts.hold(role, `${formOf(s)}${r.key}/role`); drafts.hold(loc, `${formOf(s)}${r.key}/loc`);
      read.push(() => ({ role: role.value, location_id: loc.value === 'all' ? null : Number(loc.value) }));
      role.disabled = fixed; loc.disabled = fixed;
      line.append(field('Roll', role), field('Koht', loc));
      if (fixed) line.append(el('p', 'muted', 'Juhataja rolli ja kohta muudab ainult omanik.'));
      else if (st.change.rows.length > 1) {
        line.append(button('Eemalda roll', 'secondary-btn staff-role-remove', null, () => {
          st.change.rows = st.change.rows.filter((x) => x !== r); render(body);
        }));
      }
      box.append(line);
    }
    const more = button('Lisa roll', 'secondary-btn', 'staff-role-add', () => {
      st.change.rows.push({ key: st.change.next++, role: 'cashier', loc: st.places[0]?.id ?? null }); return render(body);
    });
    const save = button('Salvesta muudatused', 'primary-btn', 'staff-change-save', async () => {
      if (!name.value.trim()) { refuse(msg, 'Sisesta nimi.', name); return; }
      const roles = read.map((x) => x());
      try {
        const { data } = await call(`/api/v1/admin/staff/${s.id}`, { method: 'PUT', body: {
          display_name: name.value.trim(), roles, register_ids: tillsAfter(s, roles), version: st.change.version } });
        closeChange(s); announce(`${data.display_name}: muudatused salvestatud`);
        await render(body);
      } catch (e) { refuse(msg, errText(e), /with this name already/.test(e.message) ? name : null); }
    });
    enterSteps([name], save);
    const back = button('Loobu', 'secondary-btn', 'staff-change-cancel', () => { closeChange(s); render(body); });
    const acts = saveBar(save, more, back, drafts.mark(formOf(s)));
    box.append(el('p', 'muted', 'PIN jääb samaks. Uues kohas saab ta kõik sealsed kassad; täpsemalt saab valida nupu „Kassad“ alt. '
      + (asOwner() ? 'Kui annad juhataja rolli, tee talle ka uus PIN: vana võib teada see, kes selle andis. Kui juhataja roll kaob, lõpeb ka kontori ligipääs.' : '')), acts);
    return box;
  }

  function row(s, body) {
    const li = el('li', `recon-row ${s.active ? 'ok' : 'warning'}`); li.dataset.staff = s.id;
    const roles = s.roles.map((r) => `${ROLE_ET[r.role] || r.role} · ${locName(r.location_id)}`).join(', ');
    const pinState = !s.has_pin ? 'PIN puudub' : s.pin_indexed ? 'PIN korras' : 'PIN vajab uuendamist';
    const granted = s.register_ids.length
      ? s.register_ids.map((id) => st.registers.find((r) => r.id === id)?.name || `kassa ${id}`).join(', ')
      : 'mitte ühtegi – ei saa kassas töötada';
    const top = el('div', 'recon-top');
    top.append(el('strong', 'staff-name', s.display_name), el('small', null, roles || '—'));
    const office = s.has_back_office_login ? ` · Kontor: ${s.login}` : '';
    const info = el('p', 'muted staff-info', `${s.active ? '' : 'Deaktiveeritud · '}${pinState} · Kassad: ${granted}${office}`);
    li.append(top, info);
    const msg = el('div'); msg.setAttribute('role', 'status');
    if (!s.active) {
      // F124: the same person again, with the roles and tills shown above; the PIN is always a new one.
      const back = button('Too tagasi tööle', 'secondary-btn staff-return', null, async () => {
        try {
          const { data } = await call(`/api/v1/admin/staff/${s.id}/return`, { method: 'POST' });
          // The repeated answer comes without the PIN, as when adding a person (F116).
          if (!data.pin) data.pin = (await call(`/api/v1/admin/staff/${s.id}/pin/generate`, { method: 'POST' })).data.pin;
          st.shownPin = { name: data.display_name, pin: data.pin, access: s.has_back_office_login };
          announce(`${data.display_name} on tagasi tööl`);
          await render(body);
        } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
      });
      const acts = el('div', 'q-actions'); acts.append(s.may_set_pin === false ? el('p', 'muted staff-pin-whose', 'Juhataja saab tagasi tööle tuua ainult omanik.') : back);
      if(canPolicy?.())acts.append(button('Õiguste ajalugu','secondary-btn',null,()=>{st.openPolicy=st.openPolicy===s.id?null:s.id;render(body);}));
      li.append(acts);
      if(st.openPolicy===s.id&&canPolicy?.())li.append(createAccessEditor({call,el,stateBox,button,field,errText},s));
      li.append(msg);
      return li;
    }
    const gen = button(s.has_pin ? 'Genereeri uus PIN' : 'Genereeri PIN', 'secondary-btn staff-gen-pin', null, async () => {
      try {
        const { data } = await call(`/api/v1/admin/staff/${s.id}/pin/generate`, { method: 'POST' });
        st.shownPin = { name: s.display_name, pin: data.pin, replaced: s.has_pin };
        await render(body);
      } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    });
    const edit = button('Kassad', 'secondary-btn staff-edit-grants', null, () => {
      st.open = st.open === s.id ? null : s.id; render(body);
    });
    // Leaving staff: two explicit steps; the server ends their sessions and frees the PIN.
    const off = st.confirmOff === s.id
      ? button('Kinnita deaktiveerimine', 'primary-btn staff-deactivate-confirm', null, async () => {
        try {
          await call(`/api/v1/admin/staff/${s.id}/deactivate`, { method: 'POST' });
          st.confirmOff = null; announce(`${s.display_name} deaktiveeritud`); await render(body);
        } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
      })
      : button('Deaktiveeri', 'secondary-btn staff-deactivate', null, () => { st.confirmOff = s.id; render(body); });
    const changing = st.change?.id === s.id;
    const alter = button('Muuda', 'secondary-btn staff-change-open', null, async () => {
      if (changing) closeChange(s); else openChange(s);
      await render(body);
      body.querySelector('.staff-change')?.scrollIntoView({ block: 'center' });       // it opens under its row, perhaps below the window
    });
    const actions = el('div', 'q-actions'); actions.append(alter, ...(s.may_set_pin === false ? [] : [gen]), edit);
    if(canPolicy?.())actions.append(button('Õigused','secondary-btn staff-people-rights',null,()=>{st.openPolicy=st.openPolicy===s.id?null:s.id;render(body);}));
    if (s.roles.some((r) => OFFICE_ROLES.has(r.role))) {
      actions.append(button(s.has_back_office_login ? 'Uus kontori parool' : 'Anna kontori ligipääs',
        'secondary-btn staff-office-access', null, () => { st.openAccess = st.openAccess === s.id ? null : s.id; render(body); }));
    }
    if (s.may_set_pin !== false) actions.append(off);
    li.append(actions);
    if (s.may_set_pin === false) li.append(el('p', 'muted staff-pin-whose', s.roles.some((r) => r.role === 'owner') ? 'Omaniku andmeid muudab ainult omanik.' : 'Juhataja PIN-i muudab ainult omanik või juhataja ise, töölt lahkunuks märgib ta omanik.'));
    if (changing) li.append(changeEditor(s, body, msg));
    if (st.open === s.id) li.append(grantsEditor(s, body, msg));
    if (st.openAccess === s.id) li.append(accessEditor(s, body, msg));
    if(st.openPolicy===s.id&&canPolicy?.())li.append(createAccessEditor({call,el,stateBox,button,field,errText},s));
    li.append(msg);
    return li;
  }

  function grantsEditor(s, body, msg) {
    const box = el('fieldset', 'staff-grants'); box.id = 'staff-grants';
    box.append(el('legend', null, `Kassad, kus ${s.display_name} tohib töötada`));
    const regs = eligible(s);
    if (!regs.length) { box.append(el('p', 'muted', 'Tal pole rolli üheski kassaga kohas.')); return box; }
    const boxes = [];
    for (const r of regs) {
      const cb = el('input'); cb.type = 'checkbox'; cb.value = String(r.id); cb.dataset.register = r.code;
      cb.checked = s.register_ids.includes(r.id); drafts.hold(cb, `g${s.id}/${r.id}`);
      const l = el('label', 'staff-grant'); l.append(cb, el('span', null, `${r.location.name} · ${r.name}`));
      boxes.push(cb); box.append(l);
    }
    box.append(el('p', 'muted', 'Ainult märgitud kassad. Hiljem lisatud kassa tuleb siin eraldi märkida.'));
    const save = button('Salvesta kassad', 'primary-btn', 'staff-grants-save', async () => {
      const chosen = boxes.filter((b) => b.checked).map((b) => Number(b.value));
      if (!chosen.length) { msg.replaceChildren(stateBox('error', 'Vali vähemalt üks kassa (või deaktiveeri töötaja).')); return; }
      try {
        await call(`/api/v1/admin/staff/${s.id}/registers`, { method: 'PUT', body: { register_ids: chosen } });
        drafts.drop(`g${s.id}/`); st.open = null; announce('Kassad salvestatud'); await render(body);
      } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    });
    box.append(save, drafts.mark(`g${s.id}/`));
    return box;
  }

  return { render };
}
