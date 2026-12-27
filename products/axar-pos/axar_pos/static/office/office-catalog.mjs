// AXAR ONE — office: products and prices (P1-1a, docs/discovery/catalog.md §8).
//
// - Prices are never "saved": a manager PROPOSES a price; a SECOND person
//   approves it (four eyes, enforced by the server). Only approved prices reach
//   the tills, from their valid-from moment; past sales never change.
// - An outlet's price list overrides the base price; "ei müüda" on a list
//   means the product is not sold at those outlets.
// - Deactivating a product never changes stock.
// This module only shows server answers and sends the manager's choices.
import { createFileBox } from './file-box.mjs';
import { codesOf, enterPresses, scanCodes, wrongField } from './fill.mjs';
import { centsToInput, formatEuro, parseEuroInput } from '../one/format.mjs';

const STATUS_ET = { draft: 'Ootab kinnitust', approved: 'Kinnitatud', rejected: 'Tagasi lükatud', withdrawn: 'Tagasi võetud' };
const MANY = 500;                                  // the server approves so many at once
const TAX_ET = { standard: 'Tavamäär', reduced: 'Vähendatud määr', zero: '0 %' };
const STATION_OPTIONS = [['kitchen', 'Köök'], ['bar', 'Baar'], ['none', 'Ei kuhugi (valmis toode, nt pudelijook)']];

// The server's refusals a person can meet here, in their own words.
const SAID = [
  [/product number (.+) is already used/, (m) => `Tootenumber ${m[1]} on juba kasutusel.`],
  [/a product with this name exists already: (.+)/, (m) => `Sama nimega toode on juba olemas (${m[1]}). Kui see on teine toode, kirjuta ise tootenumber.`],
  [/a barcode is already used by product (.+)/, (m) => `See triipkood on juba tootel ${m[1]}.`],
  [/must be digits only/, () => 'Triipkoodis võivad olla ainult numbrid.'],
  [/someone else changed this product/, () => 'Keegi muutis seda toodet vahepeal. Ava toode nimekirjast uuesti.'],
  [/already has a variant with this name/, () => 'Sellel tootel on sama nimega variant juba olemas.'],
  [/too many extras/, () => 'Ühel tootel saab olla kuni 30 lisandit.'],
  [/only a product with one price of its own can be an extra/, () => 'Lisandiks sobib müügil olev toode, millel on üks oma hind (mitte vaba summa ega variantidega toode).'],
  [/already a group (.+) here/, (m) => `Rühm „${m[1]}“ on siin juba olemas.`],
  [/still has (\d+) active products/, (m) => `Rühmas on veel ${m[1]} toodet. Vii need enne teise rühma.`],
  [/^price list (.+) already exists/, (m) => `Hinnakiri „${m[1]}“ on juba olemas.`],
  [/cannot be moved under itself/, () => 'Rühma ei saa panna iseenda alla.'],
  [/still has active subgroups/, () => 'Rühmas on kasutusel alamrühmi. Tõsta või arhiveeri need enne.'],
  [/the product group is archived/, () => 'Rühm või selle ülemrühm on arhiveeritud. Vali aktiivne rühm.'],
];

export function createCatalogOffice({ wholeCompany, call, stockPanel, el, stateBox, announce, button, field, errText: plainErr }) {
  const st = { q: '', product: null, groups: [], lists: [], approved: null, card: null, group: null, notice: null };
  const errText = (e) => {
    for (const [re, say] of SAID) { const m = re.exec(e.message || ''); if (m) return say(m); }
    return plainErr(e);
  };
  const file = createFileBox({ el, stateBox, announce, button, field, errText }, {
    id: 'cat-file', title: 'Tooted ja hinnad failist', what: 'toodet', column: 'Toode', noNumber: 'tootenumber puudub', said: 'Tooted loetud sisse',
    help: 'Laadi tooted alla, muuda tabelis ja vali fail siin. Enne sisselugemist näed kõiki muudatusi. Tühi lahter jätab olemasoleva toote välja muutmata. Hinnad on põhihinnad koos käibemaksuga ja vajavad teise inimese kinnitust.',
    download: ['Laadi tooted alla (CSV)', 'tooted.csv', () => call('/api/v1/catalog/export')],
    look: (body) => call('/api/v1/catalog/import/preview', { method: 'POST', body }),
    load: (body) => call('/api/v1/catalog/import', { method: 'POST', body }),
    after: (r) => (r.prices ? ` Teise inimese kinnitust ootab ${r.prices} hinda.` : ''),
  });

  const listFile = createFileBox({ el, stateBox, announce, button, field, errText }, {
    id: 'cat-listfile', title: 'Müügikohtade hinnad failist', what: 'toote hinnad', column: 'Toode', noNumber: 'tootenumber puudub', said: 'Hinnad loetud sisse',
    help: 'Laadi hinnad alla: iga hinnakiri on omas veerus. Kirjuta lahtrisse hind koos käibemaksuga või „ei müüda“; tühi lahter jääb nagu on. Enne sisselugemist näed kõiki muudatusi. Hinnad vajavad teise inimese kinnitust.',
    download: ['Laadi hinnakirjad alla (CSV)', 'hinnakirjad.csv', () => call('/api/v1/pricing/lists/export')],
    look: (body) => call('/api/v1/pricing/lists/import/preview', { method: 'POST', body }),
    load: (body) => call('/api/v1/pricing/lists/import', { method: 'POST', body }),
    after: (r) => (r.prices ? ` Teise inimese kinnitust ootab ${r.prices} hinda.` : ''),
  });

  const priceText = (c) => (c == null ? 'ei müüda' : formatEuro(c));
  const when = (iso) => new Date(iso).toLocaleString('et-EE');
  function select(id, options, value) {
    const s = el('select'); if (id) s.id = id;
    for (const [v, label] of options) { const o = el('option', null, label); o.value = v; s.append(o); }
    s.value = value; return s;
  }

  // ---------------------------------------------------------------- groups as a tree

  const byId = (id) => st.groups.find((g) => g.id === id) || null;
  /** Depth first, each with its depth and its path ("Joogid › Kuumad"): two groups may share a name. */
  function tree() {
    const out = [];
    const walk = (pid, depth, path) => {
      for (const g of st.groups.filter((x) => (x.parent_id ?? null) === pid)) {
        const text = path ? `${path} › ${g.name}` : g.name;
        out.push({ g, depth, text }); walk(g.id, depth + 1, text);
      }
    };
    walk(null, 0, ''); return out;
  }
  const pathOf = (id) => tree().find((x) => x.g.id === id)?.text || '';
  /** Groups to choose from: those in use, and the present one even when it is not. */
  const groupOptions = (current = null) => [['', '— rühmata —'],
    ...tree().filter((x) => x.g.active || x.g.id === current).map((x) => [String(x.g.id), x.text])];
  function options(node, list, value) {
    node.replaceChildren(...list.map(([v, label]) => { const o = el('option', null, label); o.value = v; return o; }));
    node.value = value; if (node.selectedIndex < 0) node.value = '';
  }
  const taxText = (k) => (k !== 'zero' && st.rates?.[k] != null ? `${TAX_ET[k]} (${String(st.rates[k] / 100).replace('.', ',')} %)` : TAX_ET[k]);
  const taxOptions = () => Object.keys(TAX_ET).map((k) => [k, taxText(k)]);
  const stationText = (v) => (v === 'none' ? 'Ei kuhugi' : STATION_OPTIONS.find(([k]) => k === v)?.[1]);
  /** What the group gives a new product, in words: "Vähendatud määr · Baar". */
  const givenText = (f) => [f?.tax && taxText(f.tax), f?.station && stationText(f.station)].filter(Boolean).join(' · ');

  let drawn = 0; let page = null;                    // the newest redraw wins; ``page`` is where it goes
  async function render(body) {
    const turn = ++drawn; page = body;
    // A redraw leaves the page in place until the new one is ready: somebody may be typing the next product.
    if (!newForm?.box.isConnected) body.replaceChildren(el('p', 'muted-p', 'Laadin…'));
    try {
      const [groups, lists, pending, outlets, rates] = await Promise.all([
        call('/api/v1/catalog/groups'), call('/api/v1/pricing/lists'),
        call('/api/v1/pricing/prices/pending'), call('/api/v1/pricing/outlets'),
        call('/api/v1/catalog/tax-rates')]);
      st.rates = rates.data;
      if (turn !== drawn) return;
      st.groups = groups.data; st.lists = lists.data;
      const at = document.activeElement;
      if (!wholeCompany()) {                                               // F117: no form that is refused in the end
        body.replaceChildren(el('p', 'muted', 'Tooted, hinnad ja tooterühmad kehtivad kõigis kohtades. Neid muudab omanik või kõigi kohtade juht; siin saad neid vaadata ja sättida, mida müük laost võtab.'),
          productsBox(body));
        if (st.product) await openProduct(body, st.product, { keep: true });
        return;
      }
      body.replaceChildren(pendingBox(body, pending.data), productsBox(body), newProduct(),
        file.box(() => render(body)), groupsBox(body), listsBox(body, outlets.data),
        ...(st.lists.length ? [listFile.box(() => render(body))] : []));
      if (newForm.box.contains(at)) at.focus({ preventScroll: true });     // the same fields, put back: the cursor too
      if (st.product) await openProduct(body, st.product, { keep: true });
    } catch (e) { if (turn === drawn) body.replaceChildren(stateBox('error', errText(e))); }
  }

  // ------------------------------------------------------- approvals (four eyes)

  function pendingBox(body, rows) {
    const box = el('section', 'cat-box'); box.id = 'cat-pending';
    box.append(el('div', 'section-label', `Kinnitamist ootavad hinnad (${rows.length})`),
      el('p', 'muted', 'Hinna kinnitab alati teine inimene kui see, kes selle esitas. Kinnitatud hind kehtib kassades alates kehtivuse algusest; varasemad müügid ei muutu.'));
    if (st.approved) { box.append(stateBox(...st.approved)); st.approved = null; }
    if (!rows.length) { box.append(stateBox('ok', 'Kinnitamist ootavaid hindu pole.')); return box; }
    const list = el('ul', 'recon-list');
    // Several at once: only somebody else's proposals, and only one per price (else it is not clear which one stays).
    const priceOf = (v) => `${v.product_id}/${v.price_list_id}`;
    const picks = [];
    const many = el('div', 'q-actions'); const manyOut = el('div'); manyOut.setAttribute('role', 'status');
    const chosen = () => picks.filter((x) => x.checked).map((x) => x.value);
    const approveMany = button('', 'primary-btn', 'cat-approve-many', async () => {
      const ids = chosen();
      try {
        await call('/api/v1/pricing/prices/approve', { method: 'POST', body: { version_ids: ids } });
        st.approved = ['ok', `Kinnitatud ${ids.length} hinda. Kassad saavad need kohe või kehtivuse algusest.`];
        announce('Hinnad kinnitati'); await render(body);
      } catch (e) {
        if (e.status !== 409) { manyOut.replaceChildren(stateBox('error', fourEyes(e))); return; }
        st.approved = ['error', 'Mõni valitud hindadest on vahepeal juba otsustatud. Ühtegi hinda ei kinnitatud; vali uuesti.'];
        await render(body);
      }
    });
    const all = el('input'); all.type = 'checkbox'; all.id = 'cat-pick-all';
    const count = () => {
      const n = chosen().length;
      approveMany.textContent = `Kinnita valitud (${n})`; approveMany.disabled = !n;
      all.checked = n > 0 && n === Math.min(picks.length, MANY);
    };
    all.addEventListener('change', () => { picks.forEach((x, i) => { x.checked = all.checked && i < MANY; }); count(); });
    const byProduct = new Map();
    for (const v of rows) byProduct.set(priceOf(v), (byProduct.get(priceOf(v)) || 0) + 1);
    for (const v of rows) {
      const li = el('li', 'recon-row warning'); li.dataset.version = v.id;
      const top = el('div', 'recon-top');
      const title = el('strong', null, `${v.product_name} · ${v.price_list_name}: ${priceText(v.price_cents)}`);
      if (!v.own && byProduct.get(priceOf(v)) === 1) {
        const pick = el('input', 'cat-pick'); pick.type = 'checkbox'; pick.value = v.id;
        pick.addEventListener('change', count); picks.push(pick);
        const l = el('label', 'cat-check'); l.append(pick, title); top.append(l);
      } else top.append(title);
      top.append(el('small', null, `${v.current_cents == null ? '' : `praegu ${priceText(v.current_cents)} · `}esitas ${v.created_by_name || v.created_by} · ${when(v.created_at)} · kehtib alates ${when(v.valid_from)}`));
      li.append(top);
      if (v.reason) li.append(el('p', 'muted', `Põhjus: ${v.reason}`));
      const out = el('div'); out.setAttribute('role', 'status');
      const note = el('input', 'q-note'); note.placeholder = 'märkus (valikuline)';
      const preview = button('Eelvaade', 'secondary-btn cat-preview', null, async () => {
        try {
          const { data } = await call(`/api/v1/pricing/prices/${v.id}/preview`);
          const ul = el('ul', 'trace-list');
          for (const o of data.outlets) {
            ul.append(el('li', null, `${o.outlet}: ${priceText(o.before_cents)} → ${priceText(o.after_cents)}${o.affected ? '' : ' (ei muutu)'}`));
          }
          if (data.open_orders) ul.append(el('li', null, `Avatud arveid selle tootega: ${data.open_orders}`));
          out.replaceChildren(ul);
        } catch (e) { out.replaceChildren(stateBox('error', errText(e))); }
      });
      const approve = button('Kinnita', 'primary-btn cat-approve', null, async () => {
        try {
          await call(`/api/v1/pricing/prices/${v.id}/approve`, { method: 'POST', body: { note: note.value.trim() || null } });
          announce('Hind kinnitati'); await render(body);
        } catch (e) { out.replaceChildren(stateBox('error', fourEyes(e))); }
      });
      const reject = button('Lükka tagasi', 'secondary-btn cat-reject', null, async () => {
        try {
          await call(`/api/v1/pricing/prices/${v.id}/reject`, { method: 'POST', body: { note: note.value.trim() || null } });
          await render(body);
        } catch (e) { out.replaceChildren(stateBox('error', fourEyes(e))); }
      });
      const withdraw = button('Võta tagasi', 'secondary-btn cat-withdraw', null, async () => {
        try {
          await call(`/api/v1/pricing/prices/${v.id}/withdraw`, { method: 'POST', body: { note: null } });
          await render(body);
        } catch (e) { out.replaceChildren(stateBox('error', errText(e))); }
      });
      const actions = el('div', 'q-actions'); actions.append(preview, approve, note, reject, withdraw);
      li.append(actions, out); list.append(li);
    }
    if (picks.length > 1) {
      const l = el('label', 'cat-check'); l.append(all, el('span', null, picks.length > MANY ? `Vali esimesed ${MANY}` : 'Vali kõik'));
      many.append(l, approveMany); box.append(many, manyOut); count();
    }
    box.append(list);
    return box;
  }

  function fourEyes(e) {
    return /four eyes/i.test(e.message || '') ? 'Enda esitatud hinda ei saa kinnitada: selle kinnitab teine inimene.' : errText(e);
  }

  // --------------------------------------------------------------- products

  function productsBox(body) {
    const box = el('section', 'cat-box'); box.id = 'cat-products';
    const q = el('input'); q.id = 'cat-search'; q.placeholder = 'otsi nime või tootenumbri järgi'; q.value = st.q;
    const out = el('div'); out.id = 'cat-product-list';
    const card = el('div'); card.id = 'cat-card';
    const search = async () => {
      st.q = q.value.trim();
      try {
        const { data } = await call(`/api/v1/catalog/products?include_inactive=true${st.q ? `&q=${encodeURIComponent(st.q)}` : ''}`);
        const ul = el('ul', 'trace-list cat-list');
        for (const p of data) {
          const li = el('li');
          li.append(button(`${p.sku} · ${p.name}${p.active ? '' : ' (ei müüda)'}`, 'link-btn cat-open', null, async () => {
            await openProduct(body, p.id); card.scrollIntoView({ block: 'start' });      // the list may be long
          }));
          li.append(el('small', 'muted cat-stock-mode', stockText(p)));
          ul.append(li);
        }
        out.replaceChildren(data.length ? ul : el('p', 'muted-p', 'Tooteid ei leitud.'));
      } catch (e) { out.replaceChildren(stateBox('error', errText(e))); }
    };
    q.addEventListener('input', () => { clearTimeout(st.t); st.t = setTimeout(search, 250); });
    const head = el('div', 'cat-head');
    head.append(field('Otsing', q));
    if (wholeCompany()) head.append(button('+ Uus toode', 'secondary-btn', 'cat-to-new', () => {
      body.querySelector('#cat-new').scrollIntoView({ block: 'start' }); body.querySelector('#new-name').focus({ preventScroll: true });
    }));
    box.append(el('div', 'section-label', 'Tooted'), head, card, out);
    search();
    return box;
  }

  /** ``keep``: the card is only redrawn (a price was proposed, a group added): what the person has typed on it
   *  and not saved yet stays. Opening a product from the list shows it as the server has it. */
  async function openProduct(body, id, { keep = false } = {}) {
    const typed = keep && st.card?.id === id ? st.card.fields.filter((f) => f.now() !== f.was).map((f) => [f.key, f.now()]) : [];
    st.product = id;
    const card = body.querySelector('#cat-card');
    card.replaceChildren(el('p', 'muted-p', 'Laadin tootekaarti…'));
    let p;
    try { p = (await call(`/api/v1/catalog/products/${id}`)).data; } catch (e) { card.replaceChildren(stateBox('error', errText(e))); return; }
    const name = el('input'); name.id = 'card-name'; name.value = p.name;
    const short = el('input'); short.id = 'card-short'; short.value = p.short_name || '';
    const group = select('card-group', groupOptions(p.group_id), p.group_id ? String(p.group_id) : '');
    const tax = select('card-tax', taxOptions(), p.tax_category);
    const hidden = el('input'); hidden.type = 'checkbox'; hidden.id = 'card-hidden'; hidden.checked = p.hidden_at_till;
    const active = el('input'); active.type = 'checkbox'; active.id = 'card-active'; active.checked = p.active;
    const codes = el('input'); codes.id = 'card-barcodes'; codes.value = p.barcodes.join(', '); scanCodes(codes);
    const station = select('card-station', STATION_OPTIONS, p.prep_station || 'none');
    const fields = Object.entries({ name, short, group, tax, station, codes, hidden, active }).map(([key, node]) => {
      const now = () => (node.type === 'checkbox' ? node.checked : node.value);
      return { key, node, now, was: now() };
    });
    for (const [key, value] of typed) {
      const { node } = fields.find((f) => f.key === key);
      if (node.type === 'checkbox') node.checked = value; else node.value = value;
    }
    st.card = { id, fields };
    // Another group on an existing product changes nothing else by itself; its values are one press away.
    const hint = el('div'); hint.id = 'card-group-hint'; hint.setAttribute('role', 'status');
    const offer = () => {
      const f = byId(Number(group.value))?.for_new;
      const differs = f && ((f.tax && f.tax !== tax.value) || (f.station && f.station !== station.value));
      hint.replaceChildren(...(differs && Number(group.value) !== p.group_id ? [
        el('p', 'muted', `Selle rühma uutel toodetel on ${givenText(f)}. Sellel tootel jääb nii, nagu on.`),
        button('Võta rühma väärtused', 'secondary-btn', 'card-take-group', () => {
          if (f.tax) tax.value = f.tax; if (f.station) station.value = f.station; offer();
        })] : []));
    };
    for (const node of [group, tax, station]) node.addEventListener('change', offer);
    offer();
    const msg = el('div'); msg.id = 'card-msg'; msg.setAttribute('role', 'status');
    const save = button('Salvesta tootekaart', 'primary-btn', 'card-save', async () => {
      if (!name.value.trim()) { msg.replaceChildren(stateBox('error', 'Tootel peab olema nimi.')); wrongField(name); return; }
      if (!active.checked && p.active) {
        try {
          const { data } = await call(`/api/v1/catalog/products/${p.id}/impact`);
          if (data.open_orders && !window.confirm(`Toode on ${data.open_orders} avatud arvel. Kas lõpetada selle müük? Laoseis ei muutu.`)) return;
        } catch { /* the save below reports errors */ }
      }
      try {
        await call(`/api/v1/catalog/products/${p.id}`, { method: 'PUT', body: {
          version: p.version, name: name.value.trim(), short_name: short.value.trim() || null,
          group_id: group.value ? Number(group.value) : null, tax_category: tax.value,
          hidden_at_till: hidden.checked, active: active.checked, prep_station: station.value,
          barcodes: codesOf(codes) } });
        announce('Tootekaart salvestati'); await openProduct(body, p.id);
      } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    });
    const head = el('div', 'section-label', `Tootekaart: ${p.sku} · ${p.name}${p.kind === 'open_price' ? ' · vaba summa' : ''}`);
    const flags = el('div', 'cat-flags');
    const lab = (input, text) => { const l = el('label', 'cat-check'); l.append(input, el('span', null, text)); return l; };
    flags.append(lab(active, 'Aktiivne'), lab(hidden, 'Peida kassast'));
    enterPresses([name, short], save);
    const form = el('div', 'cat-form');
    form.append(field('Nimi', name), field('Lühinimi (kassa nupul)', short), field('Rühm', group), field('Käibemaks', tax),
      field('Valmistatakse (kuhu tellimus läheb)', station), field('Triipkoodid', codes));
    const said = st.notice ? [stateBox('ok', st.notice)] : []; st.notice = null;
    if (!wholeCompany()) {                                                 // words, not fields that cannot be filled
      const seen = el('table', 'cat-table'); seen.id = 'card-seen';
      for (const [k, v] of [['Lühinimi (kassa nupul)', p.short_name], ['Rühm', pathOf(p.group_id)], ['Käibemaks', taxText(p.tax_category)],
        ['Valmistatakse', stationText(p.prep_station || 'none')], ['Triipkoodid', p.barcodes.join(', ')],
        ['Kassas', !p.active ? 'pole müügil' : p.hidden_at_till ? 'peidetud' : 'müügil']]) {
        const tr = el('tr'); tr.append(el('td', null, k), el('td', null, v || '—')); seen.append(tr);
      }
      card.replaceChildren(head, seen, pricesSeen(p), stockBox(p));
      return;
    }
    const where = menuUsageBox(p);
    card.replaceChildren(head, ...said, form, hint, flags, save, msg, stockBox(p), where.box, pricesBox(body, p), variantsBox(body, p), extrasBox(body, p));
    where.load();
  }

  // Server answers only; current offer and menu configuration are different facts.
  // Refresh only this box: unsaved product/price/recipe fields stay as typed.
  function menuUsageBox(p) {
    const box = el('section', 'cat-stock'); box.id = 'cat-menu-usage';
    const out = el('div'); out.id = 'cat-menu-usage-result'; out.setAttribute('role', 'status');
    let epoch = 0;
    async function load() {
      const current = ++epoch;
      out.replaceChildren(el('p', 'muted', 'Laadin müügikohti…'));
      try {
        const { data } = await call(`/api/v1/catalog/products/${p.id}/menu-placements`);
        if (epoch !== current || !box.isConnected) return;
        const table = el('table', 'cat-table');
        const head = el('tr');
        for (const h of ['Müügikoht', 'Kassas', 'Mustandis', 'Hind praegu']) head.append(el('th', null, h));
        table.append(head);
        const placements = (items) => {
          const ul = el('ul', 'trace-list');
          for (const item of items) ul.append(el('li', null, `${item.group_path.join(' › ')} › ${item.label}`));
          return ul;
        };
        for (const row of data.locations) {
          const tr = el('tr'); tr.dataset.location = row.location_code;
          const pub = el('td', 'menu-usage-published', row.published_revision == null ? 'Avaldamata' : `Versioon ${row.published_revision}`);
          pub.append(row.published_placements.length ? placements(row.published_placements) : el('p', 'muted', 'Oma nuppu pole'));
          const draft = el('td', 'menu-usage-draft', row.draft_version ? `Versioon ${row.draft_version}` : 'Mustand puudub');
          draft.append(row.draft_placements.length ? placements(row.draft_placements) : el('p', 'muted', 'Oma nuppu pole'));
          const offer = row.offer;
          const status = { available: 'Müügil', sold_out: 'Otsas', no_offer: 'Hind puudub',
            inactive: 'Ei müüda', hidden: 'Kassas peidetud' }[offer.status] || 'Teadmata';
          const price = offer.open_price ? ' · vaba summa' : offer.price_cents == null ? '' :
            ` · ${offer.variants ? 'alates ' : ''}${formatEuro(offer.price_cents)}`;
          tr.append(el('td', null, row.location_name), pub, draft, el('td', 'menu-usage-offer', status + price));
          table.append(tr);
        }
        out.replaceChildren(data.locations.length ? table : el('p', 'muted', 'Müügikohti pole.'));
      } catch (e) {
        if (epoch === current && box.isConnected) out.replaceChildren(stateBox('error', errText(e)));
      }
    }
    box.append(el('div', 'section-label', 'Kus müüakse?'),
      el('p', 'muted', 'Kus sel tootel on kassas oma nupp ja mis hinnaga seda müüakse. Variandid on põhitoote nupu all.'),
      button('Värskenda', 'link-btn', 'cat-menu-refresh', load), out);
    return {box, load};
  }

  const stockText = (p) => (p.stock_mode === 'recipe' ? 'retsept' : p.stock_mode === 'item' ? 'laokaup' : p.variant_of_id ? 'ladu nagu põhitootel' : 'laoga sidumata');

  // Owner 25.12: what a sale takes from stock is set here too, not only in the stock area. The editors are the
  // stock area's own. A change there moves the product's version by one: this card then follows it, so what the
  // person has typed above stays and can be saved; anything more means somebody else changed the product.
  function stockBox(p) {
    const box = el('section', 'cat-stock'); box.id = 'cat-stock';
    stockPanel(box, p, (version) => { if (version === p.version + 1) p.version = version; });
    return box;
  }

  // Paid extras ("+ Kaerapiim 0,50"): the till offers them with this product, nobody has to choose one.
  function extrasBox(body, p) {
    const box = el('div', 'cat-variants'); box.id = 'cat-extras';
    if (p.kind !== 'standard') return box;
    box.append(el('div', 'section-label', 'Lisandid (kassas soovi korral)'),
      el('p', 'muted', 'Nt kaerapiim +0,50 € või lisajuust +1,00 €. Kassapidaja lisab need toote reale, köök näeb neid toote all ja tšekil on igal lisandil oma rida. Lisandil on oma hind (kinnitab teine inimene), käibemaks ja ladu.'));
    const mine = p.extras.filter((x) => !x.from_base);
    const msg = el('div'); msg.id = 'extra-msg'; msg.setAttribute('role', 'status');
    const done = async (work, said) => {
      try { await work(); announce(said); await openProduct(body, p.id, { keep: true }); document.querySelector('#extra-msg')?.append(stateBox('ok', said)); }
      catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    };
    const save = (ids, said) => done(() => call(`/api/v1/catalog/products/${p.id}/extras`, { method: 'PUT', body: { extra_ids: ids } }), said);
    const ul = el('ul', 'trace-list extra-admin-list');
    for (const x of p.extras) {
      const li = el('li'); li.dataset.extra = x.name;
      li.append(button(`${x.name} · ${x.base_price_cents == null ? 'hind ootab kinnitust' : `+${formatEuro(x.base_price_cents)}`}${x.active ? '' : ' (ei müüda)'}`, 'link-btn', null, () => openProduct(body, x.id)));
      if (x.from_base) li.append(el('span', 'muted', ' põhitootelt'));
      else {
        const off = button('Eemalda', 'link-btn extra-off', null, () => save(mine.filter((y) => y !== x).map((y) => y.id), `Lisand „${x.name}“ eemaldatud sellelt tootelt.`));
        off.setAttribute('aria-label', `Eemalda lisand: ${x.name}`); li.append(' ', off);
      }
      ul.append(li);
    }
    if (!p.extras.length) ul.append(el('li', 'muted', 'Lisandeid pole.'));
    const name = el('input'); name.id = 'extra-name'; name.maxLength = 60; name.placeholder = 'nt Kaerapiim'; name.setAttribute('list', 'extra-known'); name.autocomplete = 'off';
    const price = el('input'); price.id = 'extra-price'; price.placeholder = '0,50'; price.inputMode = 'decimal';
    // An extra that exists already is only offered here too: one oat milk for every coffee, with one price and one stock.
    const known = el('datalist'); known.id = 'extra-known';
    const found = new Map();
    let seq = 0;
    const look = async () => {
      const n = ++seq, q = name.value.trim();
      if (q.length < 2) return;
      try {
        const { data } = await call(`/api/v1/catalog/products?q=${encodeURIComponent(q)}`);
        if (n !== seq) return;
        found.clear();
        for (const x of data) if (x.id !== p.id && x.kind === 'standard') found.set(x.name.toLocaleLowerCase('et'), x);
        known.replaceChildren(...[...found.values()].slice(0, 20).map((x) => { const o = el('option'); o.value = x.name; return o; }));
      } catch { /* the list only helps; adding still answers */ }
    };
    name.addEventListener('input', look);
    const add = button('Lisa lisand', 'primary-btn', 'extra-add', async () => {
      const text = name.value.trim();
      if (!text) { msg.replaceChildren(stateBox('error', 'Sisesta lisandi nimi.')); wrongField(name); return; }
      await look();
      const old = found.get(text.toLocaleLowerCase('et'));
      if (old) {
        if (p.extras.some((x) => x.id === old.id)) { msg.replaceChildren(stateBox('error', 'See lisand on tootel juba olemas.')); return; }
        await save([...mine.map((x) => x.id), old.id], `Lisand „${old.name}“ lisatud. Hind on sama mis tootel „${old.name}“.`);
        return;
      }
      const cents = parseEuroInput(price.value);
      if (cents === null) { msg.replaceChildren(stateBox('error', price.value.trim() ? `Vigane hind: ${price.value}` : 'Uuel lisandil peab olema hind.')); wrongField(price); return; }
      await done(() => call(`/api/v1/catalog/products/${p.id}/extras`, { method: 'POST', body: { name: text, base_price_cents: cents } }),
        `Lisand „${text}“ lisatud. Hind ${priceText(cents)} hakkab kehtima pärast teise inimese kinnitust.`);
    });
    enterPresses([name, price], add);
    const form = el('div', 'cat-form'); form.append(field('Lisandi nimi (uus või olemasolev)', name), field('Hind (€), ainult uuel', price));
    box.append(ul, form, known, add, msg);
    return box;
  }

  // Owner 08.12: forced choices ("kaerapiim", "medium") are variants – products of their own
  // with their own price (four eyes). The till asks which one; the base is not sold by itself.
  function variantsBox(body, p) {
    const box = el('div', 'cat-variants'); box.id = 'cat-variants';
    if (p.variant_of_id) {
      box.append(el('p', 'muted', `See on variant „${p.variant_label}“. Kassas valitakse see põhitoote nupu alt.`),
        button('Ava põhitoode', 'link-btn', 'variant-base', () => openProduct(body, p.variant_of_id)));
      return box;
    }
    if (p.kind !== 'standard') return box;
    box.append(el('div', 'section-label', 'Variandid (kohustuslik valik kassas)'),
      el('p', 'muted', 'Nt piim, suurus või küpsusaste. Igal variandil on oma hind (kinnitab teine inimene), käibemaks ja köök tulevad põhitootelt. Kui mõnel variandil on kinnitatud hind, küsib kassa „milline?“ ja põhitoodet eraldi ei müüda.'));
    const ul = el('ul', 'trace-list variant-admin-list');
    for (const v of p.variants) {
      const li = el('li'); li.dataset.variant = v.variant_label;
      li.append(button(`${v.variant_label} · ${v.sku}${v.active ? '' : ' (ei müüda)'}`, 'link-btn variant-open', null, () => openProduct(body, v.id)));
      ul.append(li);
    }
    if (!p.variants.length) ul.append(el('li', 'muted', 'Variante pole – toodet müüakse nii nagu on.'));
    const label = el('input'); label.id = 'variant-label'; label.maxLength = 60; label.placeholder = 'nt kaerapiim';
    const price = el('input'); price.id = 'variant-price'; price.placeholder = '0,00'; price.inputMode = 'decimal';
    const msg = el('div'); msg.id = 'variant-msg'; msg.setAttribute('role', 'status');
    const add = button('Lisa variant', 'primary-btn', 'variant-add', async () => {
      const cents = parseEuroInput(price.value);
      if (!label.value.trim()) { msg.replaceChildren(stateBox('error', 'Sisesta variandi nimi.')); wrongField(label); return; }
      if (cents === null) { msg.replaceChildren(stateBox('error', price.value.trim() ? `Vigane hind: ${price.value}` : 'Sisesta variandi hind.')); wrongField(price); return; }
      try {
        await call(`/api/v1/catalog/products/${p.id}/variants`, { method: 'POST', body: { label: label.value.trim(), base_price_cents: cents } });
        announce('Variant lisatud, hind ootab kinnitust');
        await openProduct(body, p.id, { keep: true });
        document.querySelector('#variant-label')?.focus();                 // the next one: small, medium, large
        document.querySelector('#cat-variants')?.append(stateBox('ok', `Variant „${label.value.trim()}“ lisatud. Hind ${priceText(cents)} hakkab kehtima pärast teise inimese kinnitust.`));
      } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    });
    enterPresses([label, price], add);
    const form = el('div', 'cat-form'); form.append(field('Variandi nimi', label), field('Hind (€)', price));
    box.append(ul, form, add, msg);
    return box;
  }

  function pricesSeen(p) {
    const box = el('div', 'cat-prices'); box.id = 'cat-prices';
    const table = el('table', 'cat-table');
    const thead = el('tr'); for (const h of ['Hinnakiri', 'Kehtiv hind']) thead.append(el('th', null, h));
    table.append(thead);
    for (const row of p.prices) {
      const tr = el('tr');
      tr.append(el('td', null, row.name), el('td', null, row.price_list_id == null || row.override ? priceText(row.price_cents) : 'põhihind'));
      table.append(tr);
    }
    box.append(el('div', 'section-label', 'Hinnad'), table);
    return box;
  }

  function pricesBox(body, p) {
    const box = el('div', 'cat-prices'); box.id = 'cat-prices';
    box.append(el('div', 'section-label', 'Hinnad'),
      el('p', 'muted', 'Uus hind on ettepanek: see hakkab kehtima alles siis, kui teine inimene selle kinnitab.'));
    const table = el('table', 'cat-table');
    const thead = el('tr'); for (const h of ['Hinnakiri', 'Kehtiv hind', 'Uus hind', '']) thead.append(el('th', null, h));
    table.append(thead);
    for (const row of p.prices) {
      const tr = el('tr'); tr.dataset.list = row.price_list_id == null ? 'base' : String(row.price_list_id);
      const cur = row.price_list_id == null ? priceText(row.price_cents) : row.override ? priceText(row.price_cents) : 'põhihind';
      const input = el('input', 'cat-new-price'); input.placeholder = row.price_list_id == null ? '0,00' : 'põhihind'; input.inputMode = 'decimal';
      input.setAttribute('aria-label', `${row.name}: uus hind`);
      if (row.price_cents != null) input.value = centsToInput(row.price_cents);
      const notSold = el('input'); notSold.type = 'checkbox'; notSold.className = 'cat-not-sold';
      notSold.checked = !!row.override && row.price_cents == null; input.disabled = notSold.checked;
      notSold.addEventListener('change', () => { input.disabled = notSold.checked; });
      const td = el('td');
      if (row.price_list_id != null) { const l = el('label', 'cat-check'); l.append(notSold, el('span', null, 'ei müüda')); td.append(l); }
      tr.append(el('td', null, row.name), el('td', null, cur), el('td'), td);
      tr.children[2].append(input);
      table.append(tr);
    }
    const reason = el('input'); reason.id = 'price-reason'; reason.placeholder = 'nt tarnija hind tõusis';
    const from = el('input'); from.id = 'price-from'; from.type = 'datetime-local';
    const msg = el('div'); msg.id = 'price-msg'; msg.setAttribute('role', 'status');
    const submit = button('Esita hinnamuudatus kinnitamiseks', 'primary-btn', 'price-submit', async () => {
      const proposals = [];
      for (const tr of table.querySelectorAll('tr[data-list]')) {
        const row = p.prices.find((r) => (r.price_list_id == null ? 'base' : String(r.price_list_id)) === tr.dataset.list);
        const notSold = tr.querySelector('.cat-not-sold')?.checked;
        const raw = tr.querySelector('.cat-new-price').value;
        const cents = notSold ? null : parseEuroInput(raw);
        if (!notSold && cents === null) { if (raw.trim()) { msg.replaceChildren(stateBox('error', `Vigane hind: ${raw}`)); wrongField(tr.querySelector('.cat-new-price')); return; } continue; }
        if (!notSold && cents === row.price_cents) continue;            // unchanged
        if (notSold && row.override && row.price_cents == null) continue;
        proposals.push({ product_id: p.id, price_list_id: row.price_list_id, price_cents: cents });
      }
      if (!proposals.length) { msg.replaceChildren(stateBox('error', 'Ühtegi hinda ei muudetud.')); return; }
      const valid = from.value ? new Date(from.value).toISOString() : null;
      try {
        for (const x of proposals) {
          await call('/api/v1/pricing/prices', { method: 'POST', body: { ...x, valid_from: valid, reason: reason.value.trim() || null } });
        }
        msg.replaceChildren(stateBox('ok', `Esitatud ${proposals.length} hinda. Need kehtivad pärast teise inimese kinnitust.`));
        announce('Hinnamuudatus esitati kinnitamiseks');
        await render(body);
      } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    });
    enterPresses([...table.querySelectorAll('.cat-new-price'), reason], submit);
    const form = el('div', 'cat-form'); form.append(field('Põhjus (valikuline)', reason), field('Kehtib alates (tühi = kinnitamise hetkest)', from));
    box.append(table, form, submit, msg);
    if (p.history.length) {
      const det = el('details'); det.append(el('summary', null, `Hinnaajalugu (${p.history.length})`));
      const ul = el('ul', 'trace-list');
      for (const h of p.history) {
        const list = h.price_list_id == null ? 'Põhihind' : (st.lists.find((l) => l.id === h.price_list_id)?.name || h.price_list_id);
        ul.append(el('li', null, `${list}: ${priceText(h.price_cents)} · ${STATUS_ET[h.status]} · alates ${when(h.valid_from)} · esitas ${h.created_by}${h.decided_by ? `, otsustas ${h.decided_by}` : ''}`));
      }
      det.append(ul); box.append(det);
    }
    return box;
  }

  // The form is made once and kept: a price approved or a group added meanwhile redraws the page, never what is typed.
  let newForm = null;
  function newProduct() {
    newForm ??= newProductBox();             // outlives the page it was made on: it draws on ``page``, not on ``body``
    newForm.groups(); return newForm.box;
  }

  function newProductBox() {
    const box = el('section', 'cat-box'); box.id = 'cat-new';
    const name = el('input'); name.id = 'new-name'; name.maxLength = 200; name.autocomplete = 'off';
    const price = el('input'); price.id = 'new-price'; price.placeholder = '0,00'; price.inputMode = 'decimal'; price.autocomplete = 'off';
    const group = select('new-group', [], '');
    const newGroup = el('input'); newGroup.id = 'new-group-name'; newGroup.maxLength = 100; newGroup.placeholder = 'nt Pudelijoogid';
    const newGroupField = field('Uue rühma nimi', newGroup); newGroupField.hidden = true;
    const tax = select('new-tax', taxOptions(), 'standard');
    const station = select('new-station', STATION_OPTIONS, 'kitchen');
    const codes = el('input'); codes.id = 'new-barcodes'; scanCodes(codes);
    const sku = el('input'); sku.id = 'new-sku'; sku.maxLength = 64; sku.placeholder = 'tühi = järgmine vaba number'; sku.autocomplete = 'off';
    // "Vaba summa": the cashier types the amount at the till (within the POS settings limit)
    const open = el('input'); open.type = 'checkbox'; open.id = 'new-open-price';
    open.addEventListener('change', () => { price.disabled = open.checked; if (open.checked) price.value = ''; });
    const openLab = el('label', 'cat-check'); openLab.append(open, el('span', null, 'Vaba summa – kassapidaja sisestab hinna'));
    const from = el('p', 'muted'); from.id = 'new-from-group'; from.setAttribute('role', 'status');
    const msg = el('div'); msg.id = 'new-msg'; msg.setAttribute('role', 'status');

    // The group fills the VAT class and the station, except where the person has already chosen one.
    const chosen = new Set();
    tax.addEventListener('change', () => { chosen.add('tax'); fill(); });
    station.addEventListener('change', () => { chosen.add('station'); fill(); });
    function fill() {
      newGroupField.hidden = group.value !== 'new';
      const f = byId(Number(group.value))?.for_new;
      if (!chosen.has('tax')) tax.value = f?.tax || 'standard';
      if (!chosen.has('station')) station.value = f?.station || 'kitchen';
      const took = [!chosen.has('tax') && f?.tax && 'käibemaks', !chosen.has('station') && f?.station && 'valmistamise koht'].filter(Boolean);
      from.textContent = took.length ? `Rühmalt „${byId(Number(group.value)).name}“: ${took.join(' ja ')}. Soovi korral muuda.` : '';
    }
    group.addEventListener('change', () => { fill(); if (group.value === 'new') newGroup.focus(); });
    const groups = () => { options(group, [...groupOptions(), ['new', '+ Uus rühm…']], group.value); fill(); };

    const refuse = (text, input) => { msg.replaceChildren(stateBox('error', text)); if (input) wrongField(input); };
    let adding = false;                                                 // two buttons, one product
    async function add(next) {
      if (adding) return;
      adding = true;
      try { await send(next); } finally { adding = false; }
    }
    async function send(next) {
      const cents = open.checked ? 0 : parseEuroInput(price.value);
      if (!name.value.trim()) return refuse('Sisesta toote nimi.', name);
      if (cents === null) return refuse(price.value.trim() ? `Vigane hind: ${price.value}. Kirjuta näiteks 6,50.` : 'Sisesta hind.', price);
      if (group.value === 'new' && !newGroup.value.trim()) return refuse('Sisesta uue rühma nimi.', newGroup);
      try {
        if (group.value === 'new') {
          const { data: g } = await call('/api/v1/catalog/groups', { method: 'POST', body: { name: newGroup.value.trim(), parent_id: null } });
          st.groups = (await call('/api/v1/catalog/groups')).data;      // if the product is refused below, the group is there to choose
          groups(); group.value = String(g.id); newGroup.value = ''; newGroupField.hidden = true;
        }
        const { data } = await call('/api/v1/catalog/products', { method: 'POST', body: {
          sku: sku.value.trim() || null, name: name.value.trim(), base_price_cents: cents, barcodes: codesOf(codes),
          group_id: group.value ? Number(group.value) : null, tax_category: tax.value, prep_station: station.value,
          ...(open.checked ? { kind: 'open_price' } : {}) } });
        const p = data.product;
        const text = open.checked
          ? `Toode ${p.sku} · ${p.name} lisati vaba summaga: kassas saab seda kohe müüa, summa sisestab kassapidaja.`
          : `Toode ${p.sku} · ${p.name} lisati. Hind ${formatEuro(cents)} ootab teise inimese kinnitust; enne seda kassas seda ei müüda.`;
        // The next product usually belongs to the same group; its own values start over.
        for (const x of [name, price, codes, sku]) x.value = '';
        open.checked = false; price.disabled = false;
        announce('Toode lisati');
        if (next) {
          msg.replaceChildren(stateBox('ok', text)); name.focus(); render(page);
        } else {
          msg.replaceChildren(); chosen.clear(); st.product = p.id; st.notice = text;
          document.activeElement?.blur();
          render(page).then(() => { if (!box.contains(document.activeElement)) page.querySelector('#cat-card')?.scrollIntoView({ block: 'start' }); });
        }                                       // not awaited: the product is saved, the next one may be added at once
      } catch (e) {
        const text = errText(e);
        refuse(text, /tootenumber/i.test(text) ? sku : /riipkood/.test(text) ? codes : /^Rühm/.test(text) ? newGroup : null);
      }
      return undefined;
    }
    const go = button('Lisa toode', 'primary-btn', 'new-submit', () => add(false));
    const again = button('Lisa ja alusta järgmist', 'secondary-btn', 'new-submit-next', () => add(true));
    enterPresses([name, price, sku, newGroup], go);
    const form = el('div', 'cat-form');
    form.append(field('Nimi', name), field('Põhihind (KM-ga)', price), field('Rühm', group), newGroupField,
      field('Käibemaks', tax), field('Valmistatakse', station), field('Triipkoodid (võib jätta tühjaks)', codes), field('Tootenumber', sku));
    const actions = el('div', 'q-actions'); actions.append(go, again);
    box.append(el('div', 'section-label', 'Uus toode'), form, from, openLab, actions, msg);
    return { box, groups };
  }

  function groupsBox(body) {
    const box = el('section', 'cat-box'); box.id = 'cat-groups';
    box.append(el('div', 'section-label', 'Tooterühmad'),
      el('p', 'muted', 'Rühmale saab anda käibemaksu ja valmistamise koha. Uus toode saab need rühmalt; olemasolevaid tooteid rühma muutmine ei muuda.'));
    const ul = el('ul', 'trace-list cat-list group-list');
    for (const { g, depth } of tree()) {
      const li = el('li'); li.dataset.group = g.name; li.dataset.depth = String(Math.min(depth, 4));
      li.append(button(`${g.name} (${g.product_count})${g.active ? '' : ' · pole kasutusel'}`, 'link-btn cat-open', null, () => {
        st.group = st.group === g.id ? null : g.id; box.replaceWith(groupsBox(body));
        body.querySelector('#gedit-name')?.focus();
      }));
      li.append(el('small', 'muted cat-stock-mode', givenText(g.for_new) || 'vaikeväärtusi pole'));
      if (st.group === g.id) li.append(groupForm(body, g));
      ul.append(li);
    }
    if (!st.groups.length) ul.append(el('li', 'muted', 'Rühmi veel pole.'));
    const det = el('details', 'new-item'); det.id = 'group-new'; det.open = !st.groups.length || !!st.groupNew;
    det.addEventListener('toggle', () => { st.groupNew = det.open; });
    det.append(el('summary', null, 'Uus rühm'), groupForm(body, null));
    box.append(ul, det);
    return box;
  }

  /** One form for a new group and for an existing one. */
  function groupForm(body, g) {
    const pre = g ? 'gedit' : 'group';
    const wrap = el('div'); wrap.id = `${pre}-form`;
    const name = el('input'); name.id = `${pre}-name`; name.maxLength = 100; name.value = g?.name || ''; name.autocomplete = 'off';
    const under = new Set(g ? [g.id] : []);                              // a group is never put under itself
    const places = tree().filter((x) => {
      if (under.has(x.g.id) || under.has(x.g.parent_id)) { under.add(x.g.id); return false; }
      return x.g.active || x.g.id === g?.parent_id;
    });
    const parent = select(`${pre}-parent`, [['', '— ülemine tase —'], ...places.map((x) => [String(x.g.id), x.text])],
      g?.parent_id ? String(g.parent_id) : '');
    const tax = select(`${pre}-tax`, [], ''); const station = select(`${pre}-station`, [], '');
    // "as above" says what that is: the person sees what a new product gets without counting levels
    const above = () => {
      const f = byId(Number(parent.value))?.for_new;
      const first = (v) => ['', v ? `Nagu ülemrühmal: ${v}` : 'Määramata'];
      options(tax, [first(f?.tax && taxText(f.tax)), ...taxOptions()], tax.dataset.set ? tax.value : g?.default_tax || '');
      options(station, [first(f?.station && stationText(f.station)), ...STATION_OPTIONS], station.dataset.set ? station.value : g?.default_station || '');
    };
    for (const s of [tax, station]) s.addEventListener('change', () => { s.dataset.set = '1'; });
    parent.addEventListener('change', above); above();
    const active = el('input'); active.type = 'checkbox'; active.id = `${pre}-active`; active.checked = g?.active ?? true;
    const msg = el('div'); msg.id = `${pre}-msg`; msg.setAttribute('role', 'status');
    const values = () => ({ name: name.value.trim(), parent_id: parent.value ? Number(parent.value) : null,
      default_tax: tax.value || null, default_station: station.value || null });
    const go = button(g ? 'Salvesta rühm' : 'Lisa rühm', 'secondary-btn', `${pre}-submit`, async () => {
      if (!name.value.trim()) { msg.replaceChildren(stateBox('error', 'Sisesta rühma nimi.')); wrongField(name); return; }
      try {
        if (g) {
          await call(`/api/v1/catalog/groups/${g.id}`, { method: 'PUT', body: { ...values(), sort: g.sort, active: active.checked } });
          st.group = null; announce(`Rühm ${name.value.trim()} salvestati`); await render(body);
        } else {
          await call('/api/v1/catalog/groups', { method: 'POST', body: values() });
          st.groupNew = true; announce(`Rühm ${name.value.trim()} lisati`); await render(body);
          body.querySelector('#group-name')?.focus();
        }
      } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    });
    enterPresses([name], go);
    const form = el('div', 'cat-form');
    form.append(field('Nimi', name), field('Ülemrühm', parent), field('Uue toote käibemaks', tax), field('Uus toode valmistatakse', station));
    wrap.append(form);
    if (g) { const l = el('label', 'cat-check'); l.append(active, el('span', null, 'Kasutusel')); wrap.append(l); }
    wrap.append(go, msg);
    return wrap;
  }

  function listsBox(body, outlets) {
    const box = el('section', 'cat-box'); box.id = 'cat-lists';
    box.append(el('div', 'section-label', 'Hinnakirjad ja müügikohad'),
      el('p', 'muted', 'Müügikoht kasutab oma hinnakirja hindu; kui seal tootele hinda pole, kehtib põhihind. Hinnakirja vahetus mõjutab ainult kinnitatud hindu.'));
    const name = el('input'); name.id = 'list-name';
    const msg = el('div'); msg.setAttribute('role', 'status');
    const add = button('Lisa hinnakiri', 'secondary-btn', 'list-submit', async () => {
      if (!name.value.trim()) { msg.replaceChildren(stateBox('error', 'Sisesta hinnakirja nimi.')); wrongField(name); return; }
      try { await call('/api/v1/pricing/lists', { method: 'POST', body: { name: name.value.trim() } }); await render(body); }
      catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    });
    const table = el('table', 'cat-table');
    for (const o of outlets) {
      const tr = el('tr'); tr.dataset.outlet = String(o.id);
      const s = select(null, [['', 'Põhihinnad'], ...st.lists.map((l) => [String(l.id), l.name])], o.price_list_id ? String(o.price_list_id) : '');
      s.className = 'outlet-list';
      s.setAttribute('aria-label', `${o.name}: hinnakiri`);
      s.addEventListener('change', async () => {
        try {
          await call(`/api/v1/pricing/outlets/${o.id}`, { method: 'PUT', body: { price_list_id: s.value ? Number(s.value) : null } });
          announce(`${o.name}: hinnakiri muudetud`);
        } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); s.value = o.price_list_id ? String(o.price_list_id) : ''; }
      });
      const td = el('td'); td.append(s);
      tr.append(el('td', null, o.name), td);
      table.append(tr);
    }
    enterPresses([name], add);
    box.append(table, field('Uue hinnakirja nimi', name), add, msg);
    return box;
  }

  /** The product whose card the next render opens. */
  function show(id) { st.product = id; st.card = null; }

  return { render, show };
}
