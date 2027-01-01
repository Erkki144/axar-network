import { officeLabel } from './office-navigation.mjs';
// AXAR ONE — office: several products at one price (combos.py, docs/KOMPLEKTID_K6.md, owner 30.12).
//
// One form for a new combo and for a change. Nothing reaches a till before another person approves it. A combo is never
// deleted, only taken off sale. The sums beside the form help to choose the price; the server checks them again.
import { centsToInput, formatEuro, parseEuroInput } from '../one/format.mjs';
import { createKeptForms, enterPresses, wrongField } from './fill.mjs';
import { saveBar } from './save-bar.mjs';

const DAYS = [['E', 'esmaspäev'], ['T', 'teisipäev'], ['K', 'kolmapäev'], ['N', 'neljapäev'], ['R', 'reede'], ['L', 'laupäev'], ['P', 'pühapäev']];
const EVERY_DAY = 127; const MOST_PARTS = 6; const SHOWN = 6;
const SAID = [
  [/there is already a combo (.+)/, (m) => `Komplekt „${m[1]}“ on juba olemas. Anna teine nimi.`],
  [/the combo needs a name/, () => 'Kirjuta komplekti nimi.'],
  [/a combo has 2 to (\d+) parts/, (m) => `Komplektis on 2 kuni ${m[1]} osa.`],
  [/each part needs a product/, () => 'Vali igale osale vähemalt üks toode.'],
  [/^(.+): not on sale/, (m) => `${m[1]} ei ole enam müügil. Vali teine toode.`],
  [/^(.+): has no price of its own/, (m) => `${m[1]} ei sobi komplekti: tal ei ole oma hinda.`],
  [/^(.+): choose one of its variants/, (m) => `${m[1]}: vali kindel variant.`],
  [/^(.+): takes no discount/, (m) => `${m[1]} ei luba soodustust, seepärast ei saa see olla komplektis.`],
  [/^(.+): a part of the combo is not sold there/, (m) => `${m[1]}: mõnda komplekti osa seal ei müüda.`],
  [/^(.+): the parts cost less than the combo/, (m) => `${m[1]}: osad maksavad eraldi vähem kui komplekt. Pane madalam hind.`],
  [/^product not found/, () => 'Mõnda valitud toodet enam ei ole. Ava vaade uuesti.'],
  [/location not found/, () => 'Seda müügikohta enam ei ole. Ava vaade uuesti.'],
  [/combo not found/, () => 'Seda komplekti enam ei ole. Ava vaade uuesti.'],
  [/combo proposal not found|this proposal is already decided/, () => 'See muudatus on vahepeal juba otsustatud.'],
  [/somebody else's proposal for this combo waits/, () => 'Selle komplekti kohta ootab teise inimese muudatus. Otsusta enne see.'],
  [/four eyes/, () => 'Komplekti kinnitab teine inimene kui see, kes selle esitas.'],
  [/a combo of every place is changed by/, () => 'Kõigi kohtade komplekti muudab omanik või kõigi kohtade juhataja.'],
  [/manager of a place sets the combos of the own place/, () => 'Komplekte saad teha ainult oma kohta.'],
];

export function createCombosOffice({ call, wholeCompany, mayApprove, el, stateBox, announce, button, field, errText: plainErr }) {
  const st = { msg: null, open: null };
  const forms = createKeptForms(el); let page = null;             // page: where the view stands now; a form that waited outlives the old one
  const errText = (e) => { for (const [re, say] of SAID) { const m = re.exec(e.message || ''); if (m) return say(m); } return plainErr(e); };

  async function render(body) {
    page = body;
    if (!body.querySelector('#combos')) body.replaceChildren(el('p', 'muted-p', 'Laadin…'));
    let rows, data;
    try {
      [{ data: rows }, { data }] = await Promise.all([call('/api/v1/catalog/combos'), call('/api/v1/catalog/combos/choices')]);
    } catch (e) {
      body.replaceChildren(el('div', 'section-label', officeLabel('combos')), stateBox('error', errText(e)), button('Proovi uuesti', 'secondary-btn', 'combos-refresh', () => render(body)));
      return;
    }
    if (!body.isConnected) return;
    const goods = new Map(data.goods.map((p) => [p.id, p]));
    const box = el('div'); box.id = 'combos';
    box.append(el('div', 'section-label', officeLabel('combos')), el('p', 'muted', 'Mitu toodet ühe hinnaga, näiteks supp ja kohv. Kassas on komplektil oma nupp. Uue komplekti ja iga muudatuse kinnitab teine inimene.'));
    if (st.msg) { box.append(stateBox('ok', st.msg)); st.msg = null; }
    const open = rows.find((c) => c.id === st.open) || null;
    // What waits for a decision stands first: it is why the other person came.
    const waits = rows.filter((c) => c.waits), all = list(body, rows, data, goods);
    if (waits.length) box.append(pending(body, waits, data, goods));
    const own = forms.form(open?.id ?? 'uus', () => form(data, goods, open), () => render(page));
    if (rows.length && !open) box.append(all, own); else box.append(own, all);
    body.replaceChildren(box);
  }

  const placeOf = (c, places) => (c.location_id == null ? 'kõik kohad' : places.find((x) => x.id === c.location_id)?.name || 'teine koht');
  const daysOf = (n) => (n === EVERY_DAY ? 'iga päev' : DAYS.filter((_, i) => n >> i & 1).map(([d]) => d).join(' '));
  const partsOf = (v, goods) => v.parts.map((p) => p.products.map((id) => goods.get(id)?.name || 'toode, mida enam ei müüda').join(' või ')).join(' + ');
  const mine = (c) => wholeCompany() || c.location_id != null;            // the list holds only the person's own places besides

  function pending(body, rows, data, goods) {
    const box = el('section', 'cat-box'); box.id = 'combo-pending';
    box.append(el('div', 'section-label', `Ootavad kinnitust (${rows.length})`));
    const msg = el('div'); msg.setAttribute('role', 'alert');
    const decide = async (v, what, said) => {
      try { await call(`/api/v1/catalog/combos/versions/${v.id}/${what}`, { method: 'POST', body: {} }); st.msg = said; announce(said); await render(body); }
      catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    };
    const ul = el('ul', 'disc-list');
    for (const c of rows) {
      const v = c.waits, li = el('li'); li.dataset.waits = v.name;
      const was = c.now && (c.now.price_cents !== v.price_cents ? `praegu ${formatEuro(c.now.price_cents)}` : 'muudatus');
      li.append(el('strong', null, v.name), el('strong', 'num', formatEuro(v.price_cents)),
        el('span', 'muted', [partsOf(v, goods), placeOf(c, data.places), daysOf(v.days), was, `esitas ${v.own ? 'sina' : v.by}`].filter(Boolean).join(' · ')));
      const acts = el('div', 'q-actions');
      if (v.own) acts.append(el('span', 'muted', 'Kinnitab teine inimene.'), button('Võta tagasi', 'secondary-btn', null, () => decide(v, 'reject', `Muudatus „${v.name}“ on tagasi võetud.`)));
      else {
        if (mayApprove()) acts.append(button('Kinnita', 'primary-btn', null, () => decide(v, 'approve', `Komplekt „${v.name}“ on kinnitatud. Kassad saavad selle kohe.`)));
        if (mine(c)) acts.append(button('Lükka tagasi', 'secondary-btn', null, () => decide(v, 'reject', `Muudatus „${v.name}“ on tagasi lükatud.`)));
      }
      li.append(acts); ul.append(li);
    }
    box.append(ul, msg); return box;
  }

  function list(body, rows, data, goods) {
    const now = rows.filter((c) => c.now).sort((a, b) => b.active - a.active);
    const box = el('section'); box.id = 'combo-list';
    if (!now.length) { if (!rows.length) box.append(el('p', 'muted', 'Komplekte veel pole.')); return box; }
    box.append(el('div', 'section-label', 'Komplektid kassas'));
    const msg = el('div'); msg.setAttribute('role', 'alert');
    const ul = el('ul', 'disc-list');
    for (const c of now) {
      const v = c.now, li = el('li', c.active ? null : 'disc-off'); li.dataset.combo = v.name;
      const name = mine(c) ? button(v.name, 'link-btn row-link', null, async () => { st.open = c.id; await render(body); const n = body.querySelector('#combo-name'); n?.scrollIntoView({ block: 'center' }); n?.focus(); }) : el('strong', null, v.name);
      li.append(name, el('strong', 'num', formatEuro(v.price_cents)), el('span', 'muted', [partsOf(v, goods), placeOf(c, data.places), daysOf(v.days), c.active ? '' : 'pole müügil'].filter(Boolean).join(' · ')));
      if (mine(c)) {
        const acts = el('div', 'q-actions');
        acts.append(button(c.active ? 'Võta müügilt' : 'Pane müüki', 'secondary-btn', null, async () => {
          try { await call(`/api/v1/catalog/combos/${c.id}/active`, { method: 'PUT', body: { active: !c.active } }); st.msg = `Komplekt „${v.name}“ on ${c.active ? 'müügilt võetud' : 'jälle müügil'}.`; announce(st.msg); await render(body); }
          catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
        }));
        li.append(acts);
      }
      ul.append(li);
    }
    box.append(ul, msg); return box;
  }

  function form(data, goods, c) {
    const v = c && (c.waits?.own ? c.waits : c.now);                      // the own waiting change is gone on with
    const wrap = el('section', 'cat-box'); wrap.id = 'combo-form';
    const name = el('input'); name.id = 'combo-name'; name.maxLength = 60; name.autocomplete = 'off'; name.placeholder = 'nt Lõunapakkumine'; name.value = v?.name || '';
    const price = el('input'); price.id = 'combo-price'; price.inputMode = 'decimal'; price.maxLength = 10; price.autocomplete = 'off'; price.placeholder = 'nt 7,90'; price.value = v ? centsToInput(v.price_cents) : '';
    const place = el('select'); place.id = 'combo-place'; place.disabled = Boolean(c);
    for (const [k, t] of [...(wholeCompany() ? [['', 'Kõik kohad']] : []), ...data.places.filter((x) => x.yours).map((x) => [String(x.id), x.name])]) { const o = el('option', null, t); o.value = k; place.append(o); }
    if (c) place.value = c.location_id == null ? '' : String(c.location_id);

    let on = v?.days ?? EVERY_DAY;
    const days = el('div', 'combo-days'); days.setAttribute('role', 'group'); days.setAttribute('aria-label', 'Müügipäevad');
    DAYS.forEach(([short, long], i) => {
      const b = button(short, 'menu-tab', null, () => { on ^= 1 << i; b.setAttribute('aria-pressed', String(Boolean(on >> i & 1))); b.classList.toggle('active', Boolean(on >> i & 1)); msg.replaceChildren(); });
      b.setAttribute('aria-label', long); b.setAttribute('aria-pressed', String(Boolean(on >> i & 1))); b.classList.toggle('active', Boolean(on >> i & 1)); days.append(b);
    });

    const parts = v ? v.parts.map((p) => ({ name: p.name, products: [...p.products] })) : [{ name: '', products: [] }, { name: '', products: [] }];
    const holder = el('div'); holder.id = 'combo-parts';
    const sum = el('p'); sum.id = 'combo-sum'; sum.setAttribute('role', 'status');
    const says = () => {
      const each = parts.map((p) => p.products.map((id) => goods.get(id)?.price_cents).filter((x) => x != null));
      const cents = parseEuroInput(price.value);
      if (!each.every((x) => x.length)) { sum.textContent = 'Vali igale osale toode. Mitu toodet ühes osas tähendab, et külaline valib neist ühe.'; return; }
      const least = each.reduce((n, x) => n + Math.min(...x), 0), most = each.reduce((n, x) => n + Math.max(...x), 0);
      const apart = `Eraldi ${least === most ? formatEuro(least) : `${formatEuro(least)} kuni ${formatEuro(most)}`}`;
      sum.textContent = !cents ? `${apart}.` : cents > least ? `${apart}. Komplekt on kallim kui osad eraldi: pane madalam hind.`
        : `${apart}. Klient võidab ${least === most ? formatEuro(least - cents) : `${formatEuro(least - cents)} kuni ${formatEuro(most - cents)}`}.`;
      sum.classList.toggle('combo-bad', Boolean(cents) && cents > least);
    };
    price.addEventListener('input', says);

    function drawPart(p, i, focus = false) {
      const box = el('fieldset', 'combo-pick'); box.append(el('legend', null, `${i + 1}. osa`));
      const chips = el('div', 'people-chips');
      for (const id of p.products) {
        const x = goods.get(id), text = x ? `${x.name}${x.price_cents != null ? ` ${formatEuro(x.price_cents)}` : ''}` : 'Toode, mida enam ei müüda';
        const b = button(`${text} ✕`, 'secondary-btn people-chip', null, () => { p.products.splice(p.products.indexOf(id), 1); draw(i); }); b.setAttribute('aria-label', `Eemalda: ${text}`);
        chips.append(b);
      }
      const find = el('input'); find.type = 'search'; find.id = `combo-find-${i}`; find.autocomplete = 'off'; find.placeholder = 'kirjuta toote nimi';
      const found = el('div', 'combo-found');
      const take = (id) => { p.products.push(id); draw(p.products.length === 1 && parts[i + 1] && !parts[i + 1].products.length ? i + 1 : i); };
      const search = () => {
        const q = find.value.trim().toLocaleLowerCase('et');
        const hits = q ? data.goods.filter((x) => !p.products.includes(x.id) && x.name.toLocaleLowerCase('et').includes(q))
          .sort((a, b) => b.name.toLocaleLowerCase('et').startsWith(q) - a.name.toLocaleLowerCase('et').startsWith(q)) : [];
        found.replaceChildren(...hits.slice(0, SHOWN).map((x) => button(`${x.name}${x.price_cents != null ? ` · ${formatEuro(x.price_cents)}` : ''}`, 'secondary-btn', null, () => take(x.id))));
        if (q && !hits.length) found.append(el('p', 'muted', 'Ei leidnud. Komplekti sobib müügil toode, millel on oma hind ja mis lubab soodustust.'));
        else if (hits.length > SHOWN) found.append(el('p', 'muted', `Ja veel ${hits.length - SHOWN}. Kirjuta täpsemalt.`));
      };
      find.addEventListener('input', search);
      find.addEventListener('keydown', (e) => { if (e.key !== 'Enter' || e.isComposing) return; e.preventDefault(); found.querySelector('button')?.click(); });
      if (p.products.length) box.append(chips);
      if (p.products.length > 1) {
        const called = el('input'); called.id = `combo-part-${i}`; called.maxLength = 40; called.autocomplete = 'off'; called.placeholder = 'nt Jook'; called.value = p.name;
        called.addEventListener('input', () => { p.name = called.value; });
        box.append(field('Mida külaline valib', called));
      }
      box.append(field(p.products.length ? 'Või hoopis' : 'Toode', find), found);
      if (parts.length > 2) box.append(button('Eemalda osa', 'text-btn', null, () => { parts.splice(i, 1); draw(Math.min(i, parts.length - 1)); }));
      if (focus) queueMicrotask(() => find.focus());
      return box;
    }
    function draw(at = -1) {
      holder.replaceChildren(...parts.map((p, i) => drawPart(p, i, i === at)));
      if (parts.length < MOST_PARTS) holder.append(button('Lisa osa', 'secondary-btn', 'combo-more', () => { parts.push({ name: '', products: [] }); draw(parts.length - 1); }));
      msg.replaceChildren(); says();
    }

    const msg = el('div'); msg.id = 'combo-msg'; msg.setAttribute('role', 'alert');
    const refuse = (text, input) => { msg.replaceChildren(stateBox('error', text)); if (input) wrongField(input); };
    const save = button('Saada kinnitamiseks', 'primary-btn', 'combo-save', async () => {
      const cents = parseEuroInput(price.value);
      if (!name.value.trim()) { refuse('Kirjuta komplekti nimi. Seda näeb müüja kassas ja klient tšekil.', name); return; }
      if (!cents) { refuse('Kirjuta komplekti hind, näiteks 7,90.', price); return; }
      const none = parts.findIndex((p) => !p.products.length);
      if (none >= 0) { refuse(`Vali ${none + 1}. osale toode.`, wrap.querySelector(`#combo-find-${none}`)); return; }
      if (!on) { refuse('Vali vähemalt üks müügipäev.'); return; }
      const sent = { name: name.value.trim(), price_cents: cents, days: on, parts: parts.map((p) => ({ name: p.products.length > 1 ? p.name.trim() : '', products: p.products })) };
      try {
        await (c ? call(`/api/v1/catalog/combos/${c.id}`, { method: 'PUT', body: sent })
          : call('/api/v1/catalog/combos', { method: 'POST', body: { ...sent, location_id: place.value ? Number(place.value) : null } }));
        forms.drop(c?.id ?? 'uus'); st.open = null; st.msg = `Komplekt „${sent.name}“ ${formatEuro(cents)} ootab teise inimese kinnitust.${c?.now ? ' Seni müüb kassa seda nagu varem.' : ''}`;
        announce(st.msg); await render(page);
      } catch (e) { refuse(errText(e)); }
    });
    enterPresses([name, price], save);
    const when = el('div', 'inv-field'); when.append(el('span', null, 'Müügipäevad'), days);
    const fields = el('div', 'cat-form'); fields.append(field('Nimi', name), field('Komplekti hind', price), field('Müügikoht', place), when);
    const bar = saveBar(save); if (c) bar.append(button('Loobu', 'secondary-btn', 'combo-cancel', () => { forms.drop(c.id); st.open = null; return render(page); }));
    for (const e of ['input', 'change']) wrap.addEventListener(e, () => msg.replaceChildren());
    draw();
    wrap.append(el('div', 'section-label', c ? `Muuda: ${v.name}` : 'Uus komplekt'), fields, holder, sum, msg, bar);
    return forms.watch(c?.id ?? 'uus', wrap, () => JSON.stringify([name.value, price.value, place.value, on, parts]));
  }
  return { render, unfinished: forms.any };
}
