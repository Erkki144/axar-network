// AXAR ONE — first-run setup. One screen, one submit: the server creates the
// company, the first outlet with its default warehouse and tills, and the
// owner's office login (password + authenticator code). Works only on a fresh
// installation and only with the one-time setup code printed by the server.

const root = document.getElementById('setup-root');
const FIELD_ET = { setup_code: 'seadistuskood', company_name: 'ettevõtte nimi', location_name: 'müügikoht',
  register_names: 'kassad', owner_name: 'omaniku nimi', login: 'kasutajanimi', password: 'parool' };

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}
function field(label, input, hint) {
  const w = el('label', 'inv-field');
  w.append(el('span', null, label), input);
  if (hint) w.append(el('small', 'muted', hint));
  return w;
}
function input(id, attrs = {}) {
  const i = el('input'); i.id = id;
  for (const [k, v] of Object.entries(attrs)) i.setAttribute(k, v);
  return i;
}
function box(kind, text) { const b = el('div', `state-box ${kind}`, text); b.setAttribute('role', kind === 'error' ? 'alert' : 'status'); return b; }

async function call(path, body) {
  const res = await fetch(path, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {});
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg = data.error === 'setup_code_invalid' ? 'Seadistuskood on vale.'
      : data.error === 'weak_secret' ? 'Parool peab olema vähemalt 12 märki.'
      : data.error === 'setup_closed' ? 'See paigaldus on juba seadistatud. Logi sisse kontorisse.'
      : data.error === 'locked' ? 'Liiga palju katseid. Oota mõni minut.'
      : Array.isArray(data.detail) ? 'Kontrolli välju: ' + data.detail.map((d) => FIELD_ET[d.loc?.slice(-1)[0]] || d.loc?.slice(-1)[0]).join(', ')
      : data.message || `Viga ${res.status}`;
    throw new Error(msg);
  }
  return data;
}

function showDone(r) {
  root.replaceChildren(
    el('h1', null, 'Valmis'),
    box('ok', `Ettevõte „${r.company_name}“ on loodud koos esimese müügikoha ja kassadega.`),
    el('h2', 'section-label', '1. Lisa autentimisrakendusse (Google Authenticator, Microsoft Authenticator vms)'),
    el('p', null, 'Ava rakendus → Lisa konto → Sisesta võti käsitsi:'),
  );
  const key = el('strong', 'pin-once', r.totp_secret.replace(/(.{4})/g, '$1 ').trim()); key.id = 'setup-totp-secret';
  const uri = el('code', 'muted', r.otpauth_uri); uri.id = 'setup-otpauth';
  root.append(key, el('p', 'muted', 'Seda võtit ei näidata enam kunagi. Rakendus näitab iga 30 sekundi järel uut 6-kohalist koodi.'),
    el('details', null), el('h2', 'section-label', '2. Logi kontorisse'));
  root.querySelector('details').append(el('summary', null, 'Võtme link (kui rakendus seda toetab)'), uri);
  const facts = el('ul', 'trace-list'); facts.id = 'setup-facts';
  for (const t of [`Ettevõtte tunnus: ${r.tenant_id}`, `Kasutajanimi: ${r.login}`, 'Parool: see, mille just sisestasid',
    'Kood: autentimisrakendusest']) facts.append(el('li', null, t));
  const go = el('a', 'primary-btn', 'Ava kontor'); go.href = `/office/?tenant=${encodeURIComponent(r.tenant_id)}`; go.id = 'setup-open-office';
  root.append(facts, go,
    el('p', 'muted', 'Kontoris: lisa töötajad (server annab PIN-id), tooted ja hinnad ning seo kassaseade koodiga.'));
}

function showForm() {
  const code = input('setup-code', { autocomplete: 'off', inputmode: 'text' });
  const company = input('setup-company', { maxlength: '100', autocomplete: 'organization' });
  const loc = input('setup-location', { maxlength: '100' });
  const tills = input('setup-tills', { maxlength: '200' }); tills.value = 'Kassa 1';
  const owner = input('setup-owner', { maxlength: '100', autocomplete: 'name' });
  const login = input('setup-login', { maxlength: '64', autocomplete: 'username' });
  const pw = input('setup-password', { type: 'password', autocomplete: 'new-password' });
  const pw2 = input('setup-password2', { type: 'password', autocomplete: 'new-password' });
  const msg = el('div'); msg.id = 'setup-msg';
  const go = el('button', 'primary-btn', 'Loo ettevõte'); go.type = 'button'; go.id = 'setup-submit';
  /** Every problem is said in words, next to the button AND shown on screen:
   * the message is scrolled into view and the wrong field gets the focus. */
  const fail = (text, input) => {
    msg.replaceChildren(box('error', text));
    document.querySelectorAll('[aria-invalid]').forEach((x) => x.removeAttribute('aria-invalid'));
    if (input) { input.setAttribute('aria-invalid', 'true'); input.focus(); }
    msg.scrollIntoView({ block: 'center', behavior: 'smooth' });
  };
  go.addEventListener('click', async () => {
    msg.replaceChildren();
    const names = tills.value.split(',').map((x) => x.trim()).filter(Boolean);
    const checks = [
      [code.value.trim().length >= 4, 'Sisesta seadistuskood (näed seda AXAR ONE mustas aknas).', code],
      [company.value.trim().length >= 2, 'Sisesta ettevõtte nimi (vähemalt 2 märki).', company],
      [loc.value.trim().length >= 2, 'Sisesta müügikoha nimi (vähemalt 2 märki).', loc],
      [names.length >= 1, 'Sisesta vähemalt üks kassa, näiteks „Kassa 1“.', tills],
      [owner.value.trim().length >= 2, 'Sisesta omaniku nimi (vähemalt 2 märki).', owner],
      [/^[a-z0-9._-]{3,64}$/.test(login.value.trim()),
        'Kasutajanimi: 3–64 märki, ainult väiketähed (ilma täpitähtedeta), numbrid või . _ -', login],
      [pw.value.length >= 12, `Parool peab olema vähemalt 12 märki (praegu ${pw.value.length}).`, pw],
      [pw.value === pw2.value, 'Paroolid ei ühti.', pw2],
    ];
    const bad = checks.find(([ok]) => !ok);
    if (bad) { fail(bad[1], bad[2]); return; }
    go.disabled = true; go.textContent = 'Loon ettevõtet…';
    try {
      const r = await call('/api/v1/setup', { setup_code: code.value.trim(), company_name: company.value.trim(),
        location_name: loc.value.trim(), register_names: names,
        owner_name: owner.value.trim(), login: login.value.trim(), password: pw.value });
      pw.value = ''; pw2.value = '';
      showDone(r);
      window.scrollTo(0, 0);
    } catch (e) {
      go.disabled = false; go.textContent = 'Loo ettevõte';
      fail(e.message, /kood/i.test(e.message) ? code : null);
    }
  });
  const form = el('div', 'office-login');
  form.append(
    el('h1', null, 'Esmane seadistus'),
    el('p', 'muted', 'Seda tehakse üks kord. Pärast seda toimub kõik kontoris ja kassas.'),
    field('Seadistuskood', code, 'Näed seda serveri käivitamise aknas („AXAR ONE first-run setup …“).'),
    field('Ettevõtte nimi', company),
    field('Esimene müügikoht', loc, 'Näiteks „Kesklinna kohvik“.'),
    field('Kassad selles müügikohas', tills, 'Komaga eraldatud, näiteks „Kassa 1, Kassa 2“.'),
    field('Omaniku nimi', owner),
    field('Omaniku kasutajanimi kontoris', login, 'Väiketähed, näiteks „mari“.'),
    field('Parool (vähemalt 12 märki)', pw),
    field('Parool uuesti', pw2),
    msg, go);
  root.replaceChildren(form);
  code.focus();
}

(async () => {
  try {
    const st = await call('/api/v1/setup');
    if (st.needed) showForm();
    else if (!st.available) root.replaceChildren(box('error', 'Seadistus pole selles režiimis saadaval (demo või serveri võti puudub).'));
    else {
      root.replaceChildren(box('ok', 'See paigaldus on juba seadistatud.'));
      const a = el('a', 'primary-btn', 'Ava kontor'); a.href = '/office/'; root.append(a);
    }
  } catch (e) { root.replaceChildren(box('error', `Serveriga ei saanud ühendust: ${e.message}`)); }
})();
