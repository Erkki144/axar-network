import { officeLabel } from './office-navigation.mjs';
// AXAR ONE — office: the discounts a till chooses from by name (discounts.py, owner 30.12).
//
// One form for a new one and for a change. A discount is never deleted, only taken out of use: bills and receipts keep
// its name. What a product takes at most stands on its own card and on its group's; here it is only listed.
import { createKeptForms, enterPresses, wrongField } from './fill.mjs';
import { saveBar } from './save-bar.mjs';
import { countBelow } from './group-tools.mjs';

const KINDS = [['PROMO', 'Kampaania'], ['REGULAR', 'Püsiklient'], ['STAFF', 'Töötaja'], ['COMPLAINT', 'Heastamine'], ['OTHER', 'Muu']];
const SAID = [
  [/there is already a discount (.+)/, (m) => `Soodustus „${m[1]}“ on juba olemas. Anna teine nimi.`],
  [/choose the products or groups/, () => 'Vali vähemalt üks rühm või toode.'],
];

export function createDiscountsOffice({ call, wholeCompany, el, stateBox, announce, button, field, errText: plainErr, openProduct }) {
  const st = { msg: null, open: null };
  const forms = createKeptForms(el); let page = null;             // page: where the view stands now; a form that waited outlives the old one
  const errText = (e) => { for (const [re, say] of SAID) { const m = re.exec(e.message || ''); if (m) return say(m); } return plainErr(e); };
  const size = (d) => `${d.up_to ? 'kuni ' : ''}${d.pct} %`;

  async function render(body) {
    page = body;
    if (!body.querySelector('#discounts')) body.replaceChildren(el('p', 'muted-p', 'Laadin…'));
    let got;
    try {
      got = (await Promise.all(['/api/v1/catalog/discounts', '/api/v1/catalog/groups', '/api/v1/catalog/products', '/api/v1/pricing/outlets'].map((x) => call(x)))).map((x) => x.data);
    } catch (e) {
      body.replaceChildren(el('div', 'section-label', officeLabel('discounts')), stateBox('error', errText(e)), button('Proovi uuesti', 'secondary-btn', 'discounts-refresh', () => render(body)));
      return;
    }
    if (!body.isConnected) return;
    const [rows, groups, goods, places] = got; const data = { rows, groups, goods, places };
    const box = el('div'); box.id = 'discounts';
    box.append(el('div', 'section-label', officeLabel('discounts')), el('p', 'muted', 'Kassas valitakse soodustus nime järgi. Kui palju soodustust toode üldse lubab, määrad toote või rühma kaardil.'));
    if (st.msg) { box.append(stateBox('ok', st.msg)); st.msg = null; }
    const may = wholeCompany();
    const open = rows.find((d) => d.id === st.open) || null;
    if (may) box.append(forms.form(open?.id ?? 'uus', () => form(data, open), () => render(page)));
    else box.append(el('p', 'muted', 'Soodustusi muudab omanik või kõigi kohtade juhataja.'));
    box.append(list(body, data, may), limits(data, may));
    body.replaceChildren(box);
  }

  const placeOf = (d, places) => (d.location_id == null ? 'kõik kohad' : places.find((x) => x.id === d.location_id)?.name || 'teine koht');
  function whatFor(d, { groups, goods }) {
    if (d.everything) return 'kõik tooted';
    const names = [...groups.filter((g) => d.group_ids.includes(g.id)).map((g) => g.name), ...goods.filter((p) => d.product_ids.includes(p.id)).map((p) => p.name)];
    return names.length > 4 ? `${names.slice(0, 4).join(', ')} ja veel ${names.length - 4}` : names.join(', ') || 'ühtegi müügil toodet';
  }

  function list(body, data, may) {
    const out = el('ul', 'disc-list'); out.id = 'discount-list';
    for (const d of [...data.rows].sort((a, b) => b.active - a.active)) {
      const li = el('li', d.active ? null : 'disc-off'); li.dataset.discount = d.name;
      const words = el('span', 'muted', [whatFor(d, data), placeOf(d, data.places), d.needs_manager ? 'juhataja kinnitab' : '', d.active ? '' : 'pole kasutusel'].filter(Boolean).join(' · '));
      const name = may ? button(d.name, 'link-btn row-link', null, async () => { st.open = d.id; await render(body); const n = body.querySelector('#disc-name'); n?.scrollIntoView({ block: 'center' }); n?.focus(); }) : el('strong', null, d.name);
      li.append(name, el('strong', 'num', size(d)), words); out.append(li);
    }
    if (!data.rows.length) out.append(el('li', 'muted', 'Nimega soodustusi veel pole. Kassas saab anda protsendi ja põhjusega soodustust.'));
    return out;
  }

  /** What the products take at most, as set on their own and on their groups' cards. */
  function limits({ groups, goods }, may) {
    const set = [...groups.filter((g) => g.active && g.discount_max_pct != null).map((g) => [g.name, g.discount_max_pct, null]),
      ...goods.filter((p) => p.discount_max_pct != null).map((p) => [p.name, p.discount_max_pct, p.id])];
    const box = el('section', 'disc-limits'); box.id = 'discount-limits';
    box.append(el('div', 'section-label', 'Toodete ja rühmade piirid'));
    if (!set.length) { box.append(el('p', 'muted', 'Piire pole: iga toode lubab iga soodustust.')); return box; }
    const ul = el('ul', 'disc-list');
    for (const [name, most, id] of set) {
      const li = el('li'); li.append(id && may ? button(name, 'link-btn row-link', null, () => openProduct(id)) : el('strong', null, name),
        el('strong', 'num', most === 0 ? 'soodustuseta' : most === 100 ? 'piiranguta' : `kuni ${most} %`), el('span', 'muted', id ? 'toode' : 'rühm')); ul.append(li);
    }
    box.append(ul); return box;
  }

  function form({ groups, goods, places }, d) {
    const wrap = el('section', 'cat-box'); wrap.id = 'discount-form';
    const pick = (id, options, value) => { const s = el('select'); s.id = id; for (const [v, t] of options) { const o = el('option', null, t); o.value = v; s.append(o); } s.value = value; return s; };
    const tick = (id, text, on) => { const l = el('label', 'cat-check'); const i = el('input'); i.type = 'checkbox'; i.id = id; i.checked = on; l.append(i, el('span', null, text)); return [i, l]; };
    const name = el('input'); name.id = 'disc-name'; name.maxLength = 40; name.autocomplete = 'off'; name.placeholder = 'nt Tudeng'; name.value = d?.name || '';
    const pct = el('input'); pct.id = 'disc-pct'; pct.inputMode = 'numeric'; pct.maxLength = 5; pct.autocomplete = 'off'; pct.placeholder = 'nt 10'; pct.value = d ? String(d.pct) : '';
    const kind = pick('disc-kind', KINDS, d?.reason_code || 'PROMO');
    const place = pick('disc-place', [['', 'Kõik kohad'], ...places.map((x) => [String(x.id), x.name])], d?.location_id == null ? '' : String(d.location_id));
    const what = pick('disc-what', [['all', 'Kõik tooted'], ['some', 'Ainult valitud']], d && !d.everything ? 'some' : 'all');
    const [upTo, upToL] = tick('disc-upto', 'Müüja valib protsendi, see on suurim lubatu', d?.up_to || false);
    const [asks, asksL] = tick('disc-manager', 'Iga kord kinnitab juhataja', d?.needs_manager || false);
    const [active, activeL] = tick('disc-active', 'Kasutusel', d?.active ?? true);
    const chosen = new Set(d ? [...d.group_ids.map((x) => `g${x}`), ...d.product_ids.map((x) => `p${x}`)] : []);
    const scope = el('div', 'disc-scope'); scope.id = 'disc-scope';
    const find = el('input'); find.type = 'search'; find.id = 'disc-find'; find.placeholder = 'otsi rühma või toodet'; 
    const picks = el('div', 'disc-picks'); picks.setAttribute('role', 'group'); picks.setAttribute('aria-label', 'Rühmad ja tooted');
    const count = el('p', 'muted'); count.setAttribute('role', 'status');
    const says = () => { count.textContent = chosen.size ? `Valitud ${chosen.size}. Rühmaga on kaasas selle alamrühmad ja sinna lisatavad tooted.` : 'Midagi pole veel valitud.'; };
    const all = [...groups.filter((g) => g.active || chosen.has(`g${g.id}`)).map((g) => [`g${g.id}`, g.name, `rühm, ${countBelow(groups, g.id, (x) => goods.filter((p) => p.group_id === x.id).length)} toodet`]),
      ...goods.filter((p) => p.kind !== 'extra').map((p) => [`p${p.id}`, p.name, ''])].map(([key, label, more]) => {
      const [i, l] = tick(`disc-pick-${key}`, label, chosen.has(key)); i.value = key;
      if (more) l.append(el('span', 'muted', more));
      i.addEventListener('change', () => { if (i.checked) chosen.add(key); else chosen.delete(key); says(); });
      return { l, key, text: label.toLocaleLowerCase('et') };
    });
    // The chosen ones first; the order does not move while the person ticks.
    picks.append(...all.sort((a, b) => chosen.has(b.key) - chosen.has(a.key)).map((x) => x.l));
    find.addEventListener('input', () => { const q = find.value.trim().toLocaleLowerCase('et'); for (const x of all) x.l.hidden = !x.text.includes(q); });
    scope.append(field('Rühmad ja tooted', find), picks, count); says();
    const show = () => { scope.hidden = what.value === 'all'; }; what.addEventListener('change', show); show();

    const msg = el('div'); msg.id = 'disc-msg'; msg.setAttribute('role', 'alert');
    const refuse = (text, input) => { msg.replaceChildren(stateBox('error', text)); if (input) wrongField(input); };
    const save = button(d ? 'Salvesta soodustus' : 'Lisa soodustus', 'primary-btn', 'disc-save', async () => {
      const n = pct.value.trim().replace(/\s*%$/, '');
      if (!name.value.trim()) { refuse('Kirjuta soodustuse nimi. Seda näeb müüja kassas ja klient tšekil.', name); return; }
      if (!/^\d{1,3}$/.test(n) || Number(n) < 1 || Number(n) > 100) { refuse('Protsent on täisarv 1 kuni 100.', pct); return; }
      const some = what.value === 'some';
      if (some && !chosen.size) { refuse('Vali vähemalt üks rühm või toode.', find); return; }
      const ids = (x) => (some ? [...chosen].filter((k) => k[0] === x).map((k) => Number(k.slice(1))) : []);
      const body_ = { name: name.value.trim(), pct: Number(n), up_to: upTo.checked, reason_code: kind.value, needs_manager: asks.checked,
        location_id: place.value ? Number(place.value) : null, everything: !some, active: active.checked, product_ids: ids('p'), group_ids: ids('g') };
      try {
        const { data } = d ? await call(`/api/v1/catalog/discounts/${d.id}`, { method: 'PUT', body: body_ }) : await call('/api/v1/catalog/discounts', { method: 'POST', body: body_ });
        forms.drop(d?.id ?? 'uus'); st.open = null; st.msg = `Soodustus „${data.name}“ ${size(data)} on salvestatud. ${data.active ? 'Kassas on see kohe valida.' : 'Kassas seda enam ei pakuta.'}`;
        announce(st.msg); await render(page);
      } catch (e) { refuse(errText(e)); }
    });
    enterPresses([name, pct], save);
    const fields = el('div', 'cat-form');
    fields.append(field('Nimi', name), field('Protsent', pct), field('Mille kohta', what), field('Müügikoht', place), field('Liik aruandes', kind));
    const flags = el('div', 'cat-flags'); flags.append(upToL, asksL); if (d) flags.append(activeL);
    const bar = saveBar(save); if (d) bar.append(button('Loobu', 'secondary-btn', 'disc-cancel', () => { forms.drop(d.id); st.open = null; return render(page); }));
    for (const e of ['input', 'change']) wrap.addEventListener(e, () => msg.replaceChildren());      // what it said is being put right
    wrap.append(el('div', 'section-label', d ? `Muuda: ${d.name}` : 'Uus soodustus'), fields, scope, flags, bar, msg);
    return forms.watch(d?.id ?? 'uus', wrap, () => JSON.stringify([name.value, pct.value, kind.value, place.value, what.value, upTo.checked, asks.checked, active.checked, [...chosen].sort()]));
  }
  return { render, unfinished: forms.any };
}
