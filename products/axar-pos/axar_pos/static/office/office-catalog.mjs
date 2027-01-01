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
import { codesOf, createKeptForms, enterPresses, scanCodes, wrongField } from './fill.mjs';
import { typedMoment, when } from '../one/dates.mjs';
import { saveBar } from './save-bar.mjs';
import { createProductLook } from './product-look.mjs';
import { createTimePrices } from './office-time-prices.mjs';
import { makeList } from './lists.mjs';
import { countBelow, groupMover, groupTree } from './group-tools.mjs';
import { centsToInput, formatEuro, parseEuroInput } from '../one/format.mjs';

const STATUS_ET = { draft: 'Ootab kinnitust', approved: 'Kinnitatud', rejected: 'Tagasi lükatud', withdrawn: 'Tagasi võetud' };
const MANY = 500;                                  // the server approves so many at once
const TAX_ET = { standard: 'Tavamäär', reduced: 'Vähendatud määr', zero: '0 %' };
// The most a product may be put down at the till (owner 30.12); an empty one follows the group.
const MOST_OFF = [['0', 'Ei ole lubatud'], ...[5, 10, 15, 20, 25, 30, 50].map((x) => [String(x), `Kuni ${x} %`]), ['100', 'Piiranguta']];
const offText = (n) => (n === 0 ? 'ei ole lubatud' : n === 100 ? 'piiranguta' : `kuni ${n} %`);
const offOptions = (now, above) => [['', above], ...MOST_OFF, ...(now != null && !MOST_OFF.some(([v]) => v === String(now)) ? [[String(now), `Kuni ${now} %`]] : [])];
const COURSES = [['1', 'Kohe'], ['2', '2. käik, nt pearoog'], ['3', '3. käik, nt magustoit']];
const STATION_OPTIONS = [['kitchen', 'Köök'], ['bar', 'Baar'], ['none', 'Ei kuhugi (valmis toode, nt pudelijook)']];

// The server's refusals a person can meet here, in their own words.
const SAID = [
  [/product number (.+) is already used/, (m) => `Tootenumber ${m[1]} on juba kasutusel.`],
  [/a product with this name exists already: (.+)/, (m) => `Sama nimega toode on juba olemas (${m[1]}). Kui see on teine toode, kirjuta ise tootenumber.`],
  [/a barcode is already used by product (.+)/, (m) => `See triipkood on juba tootel ${m[1]}.`],
  [/must be digits only/, () => 'Triipkoodis võivad olla ainult numbrid.'],
  [/someone else changed this product/, () => 'Keegi muutis seda toodet vahepeal. Ava toode nimekirjast uuesti.'],
  [/already has a variant with this name/, () => 'Sellel tootel on sama nimega variant juba olemas.'],
  [/already has an extra with this name/, () => 'Sellel tootel on sama nimega lisand juba olemas.'],
  [/an extra has no extras of its own/, () => 'Lisandil endal lisandeid ei ole.'],
  [/extra name is required/, () => 'Sisesta lisandi nimi, kuni 60 märki.'],
  [/this product cannot be an extra/, () => 'Seda toodet ei saa lisandiks panna: sellel on variandid, hind küsitakse kassas või see on sama toode.'],
  [/extra link .+ not found/, () => 'See lisand on juba eemaldatud. Ava toode uuesti.'],
  [/already a group (.+) here/, (m) => `Rühm „${m[1]}“ on siin juba olemas.`],
  [/still has (\d+) active products/, (m) => `Rühmas on veel ${m[1]} toodet. Vii need enne teise rühma.`],
  [/^price list (.+) already exists/, (m) => `Hinnakiri „${m[1]}“ on juba olemas.`],
  [/cannot be moved under itself/, () => 'Rühma ei saa panna iseenda alla.'],
  [/the groups changed meanwhile/, () => 'Rühmad on vahepeal muutunud. Ava vaade uuesti ja proovi siis.'],
  [/still has active subgroups/, () => 'Rühmas on kasutusel alamrühmi. Tõsta või arhiveeri need enne.'],
  [/another person's proposal for this price waits/, () => 'Sellele hinnale on teine inimene juba ettepaneku teinud. Kinnita või lükka see enne tagasi.'],
  [/proposes prices of the own place only/, () => 'Pakkuda saad ainult oma koha hinda. Ava toode uuesti.'],
  [/has got a price list meanwhile/, () => 'Koht sai vahepeal oma hinnakirja. Ava toode uuesti.'],
  [/prices of the shared list wait/, () => 'Ühise hinnakirja hinnad ootavad kinnitust. Otsusta need enne.'],
  [/the product group is archived/, () => 'Rühm või selle ülemrühm on arhiveeritud. Vali aktiivne rühm.'],
];

export function createCatalogOffice({ wholeCompany, call, stockPanel, el, stateBox, announce, button, field, errText: plainErr, opened = () => {}, openStock = () => {}, openLabels = () => {} }) {
  const st = { q: '', product: null, groups: [], lists: [], approved: null, card: null, group: null, notice: null, sel: 'all', old: [], said: null };
  const errText = (e) => {
    for (const [re, say] of SAID) { const m = re.exec(e.message || ''); if (m) return say(m); }
    return plainErr(e);
  };
  const hoursUi = createTimePrices({ wholeCompany, call, el, stateBox, announce, button, field, errText: (e) => errText(e) });
  const look = createProductLook({ call, el, stateBox, announce, button, field, errText: (e) => errText(e), wholeCompany, openStock });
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

  const placed = (v) => (v.places?.length ? v.places.join(' + ') : v.price_list_name);          // a price is for a place
  const priceText = (c) => (c == null ? 'ei müüda' : formatEuro(c));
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
  /** The course of a group: its own word or the nearest group's above it. */
  const courseOf = (g) => { const seen = new Set(); let x = g; while (x && !x.course && !seen.has(x.id)) { seen.add(x.id); x = byId(x.parent_id); } return x?.course || 1; };
  /** What a group says of discounts: its own word or the nearest group's above it. */
  const offOf = (g) => { const seen = new Set(); let x = g; while (x && x.discount_max_pct == null && !seen.has(x.id)) { seen.add(x.id); x = byId(x.parent_id); } return x?.discount_max_pct ?? 100; };
  const courseText = (n) => (n > 1 ? `${n}. käik` : 'kohe');
  const givenText = (f) => [f?.tax && taxText(f.tax), f?.station && stationText(f.station)].filter(Boolean).join(' · ');

  const forms = createKeptForms(el);                 // a group being written waits for the person
  let drawn = 0; let page = null;                    // the newest redraw wins; ``page`` is where it goes
  async function render(body) {
    const turn = ++drawn; page = body;
    // A redraw leaves the page in place until the new one is ready: somebody may be typing the next product.
    if (!newForm?.box.isConnected) body.replaceChildren(el('p', 'muted-p', 'Laadin…'));
    try {
      const [groups, lists, pending, outlets, rates, old] = await Promise.all([
        call('/api/v1/catalog/groups'), call('/api/v1/pricing/lists'),
        call('/api/v1/pricing/prices/pending'), call('/api/v1/pricing/outlets'),
        call('/api/v1/catalog/tax-rates'), call('/api/v1/catalog/old-headings')]);
      st.rates = rates.data;
      const timed = await hoursUi.pending();
      if (turn !== drawn) return;
      st.groups = groups.data; st.old = old.data; st.lists = lists.data;
      const at = document.activeElement;
      if (!wholeCompany()) {                                               // F117: no form that is refused in the end
        body.replaceChildren(el('p', 'muted', 'Tooted, hinnad ja tooterühmad kehtivad kõigis kohtades. Neid muudab omanik või kõigi kohtade juhataja. Siin saad neid vaadata, pakkuda oma koha hinda ja sättida, mida müük laost võtab.'),
          timed, ...(pending.data.some((v) => v.own) ? [pendingBox(body, pending.data.filter((v) => v.own))] : []), productsBox(body));
        if (st.product) await openProduct(body, st.product, { keep: true });
        return;
      }
      body.replaceChildren(timed, ...(pending.data.length || st.approved ? [pendingBox(body, pending.data), productsBox(body)] : [productsBox(body), pendingBox(body, [])]), newProduct(),
        file.box(() => render(body)), listsBox(body, outlets.data),
        ...(st.lists.length ? [listFile.box(() => render(body))] : []));
      if (newForm.box.contains(at)) at.focus({ preventScroll: true });     // the same fields, put back: the cursor too
      if (st.product) await openProduct(body, st.product, { keep: true });
    } catch (e) { if (turn === drawn) body.replaceChildren(stateBox('error', errText(e))); }
  }

  // ------------------------------------------------------- approvals (four eyes)

  function pendingBox(body, rows) {
    const box = el('section', 'cat-box'); box.id = 'cat-pending';
    if (!rows.length && !st.approved) { box.append(el('p', 'muted', 'Kinnitamist ootavaid hindu pole.')); return box; }
    box.append(el('div', 'section-label', `Kinnitamist ootavad hinnad (${rows.length})`),
      el('p', 'muted', 'Hinna kinnitab alati teine inimene kui see, kes selle esitas. Kinnitatud hind kehtib kassades alates kehtivuse algusest; varasemad müügid ei muutu.'));
    if (st.approved) { box.append(stateBox(...st.approved)); if (st.approved[0] === 'ok') box.append(button('Prindi hinnasildid', 'secondary-btn', 'cat-to-labels', () => openLabels())); st.approved = null; }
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
      const title = el('strong', null, `${v.product_name} · ${placed(v)}: ${v.follows_base ? 'tagasi põhihinnale' : priceText(v.price_cents)}`);
      if (!v.own && byProduct.get(priceOf(v)) === 1) {
        const pick = el('input', 'cat-pick'); pick.type = 'checkbox'; pick.value = v.id;
        pick.addEventListener('change', count); picks.push(pick);
        const l = el('label', 'cat-check'); l.append(pick, title); top.append(l);
      } else top.append(title);
      top.append(el('small', null, `${(v.current_cents ?? v.base_cents) == null ? '' : `praegu ${priceText(v.current_cents ?? v.base_cents)} · `}esitas ${v.created_by_name || v.created_by} · ${when(v.created_at)} · kehtib alates ${when(v.valid_from)}`));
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
          st.approved = ['ok', 'Hind on kinnitatud. Kassad saavad selle kohe või kehtivuse algusest.'];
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
      const actions = el('div', 'q-actions'); actions.append(...(wholeCompany() ? [preview, approve, note, reject, withdraw] : [preview, withdraw]));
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

  /** The groups beside the products, like the goods in stock: a press on a group shows what is in it and below it. */
  function productsBox(body) {
    const box = el('section', 'cat-box'); box.id = 'cat-products';
    const g = typeof st.sel === 'number' ? byId(st.sel) : null; if (!g && st.sel !== 'none') st.sel = 'all';
    const mayAct = wholeCompany(); const q = el('input'); q.id = 'cat-search'; q.type = 'search'; q.placeholder = 'otsi nime või tootenumbri järgi'; q.value = st.q;
    const out = el('div'); out.id = 'cat-product-list';
    const card = el('div'); card.id = 'cat-card';
    const places = new Map(tree().map((x, n) => [x.g.id, n])); let turn = 0;
    const search = async () => {
      st.q = q.value.trim(); const mine = ++turn;
      const within = g ? `&group_id=${g.id}` : st.sel === 'none' ? '&ungrouped=true' : '';
      try {
        const { data } = await call(`/api/v1/catalog/products?include_inactive=true${within}${st.q ? `&q=${encodeURIComponent(st.q)}` : ''}`);
        if (mine !== turn) return;                       // a later search has been asked
        const table = el('table', 'sales-table stock-rows cat-products'); const th = el('thead'); const hr = el('tr'); const tb = el('tbody');
        const quick = mayAct && st.quick; if (quick) table.classList.add('quick');
        const cols = quick ? ['Toode', 'Hind', 'Käibemaks', 'Valmistatakse', 'Soodustus kassas', 'Kassas'] : ['Toode', 'Hind', 'Käibemaks', 'Valmistatakse', 'Ladu']; for (const h of cols) hr.append(el('th', h === 'Hind' ? 'num' : null, h)); th.append(hr);
        for (const p of data) {
          const tr = el('tr'); tr.dataset.product = String(p.id); tr.dataset.group = p.active ? p.group || 'Rühmata' : 'Kasutusest väljas'; const name = el('td');
          if (p.active && places.has(p.group_id)) tr.dataset.groupAt = String(places.get(p.group_id));
          if (mayAct) {
            const pick = el('input', 'item-pick'); pick.type = 'checkbox'; pick.value = String(p.id); pick.setAttribute('aria-label', `Vali ${p.name}`);
            const l = el('label', 'grp-pick'); l.append(pick); name.append(l);
          }
          name.append(button(`${p.sku} · ${p.name}${p.kind === 'extra' ? ' · lisand' : ''}${p.active ? '' : ' (mitteaktiivne)'}`, 'link-btn cat-open', null, async () => {
            await openProduct(body, p.id); card.scrollIntoView({ block: 'start' });
          }));
          if (quick) tr.append(name, el('td', 'num', p.price_cents == null ? '–' : formatEuro(p.price_cents)), ...quickCells(p));
          else tr.append(name, el('td', 'num', p.price_cents == null ? '–' : formatEuro(p.price_cents)), el('td', null, TAX_ET[p.tax_category] || p.tax_category),
            el('td', null, (STATION_OPTIONS.find(([k]) => k === p.prep_station)?.[1] || '–').replace(/ \(.*/, '')), el('td', 'cat-stock-mode', stockText(p)));
          [...tr.cells].forEach((c, n) => { c.dataset.label = cols[n]; }); tb.append(tr);
        }
        table.append(th, tb); table.dataset.noDraft = ''; table.dataset.tree = '1'; if (data.length > 1) makeList(table);
        const mover = mayAct && groupMover({ el, field, stateBox, errText, table, one: 'toode', many: 'toodet', path: (id) => (id == null ? 'rühmata' : pathOf(id)),
          targets: tree().filter((x) => x.g.active).map((x) => [x.g.id, x.text]),
          keeps: 'Muutub ainult rühm. Hind, käibemaks ja valmistamise koht jäävad samaks.',
          send: async (ids, group, preview) => (await call('/api/v1/catalog/products/regroup', { method: 'POST', body: { product_ids: ids, group_id: group, preview } })).data.changes,
          done: async (ok) => { st.said = ok; announce(ok); await render(body); } });
        out.replaceChildren(...(data.length ? [...(mover ? [mover] : []), table] : [el('p', 'muted-p', st.q ? 'Tooteid ei leitud.' : 'Selles rühmas tooteid pole.')]),
          ...(data.length >= 500 ? [el('p', 'muted', 'Näitan 500 esimest toodet. Ülejäänud leiad otsinguga või rühma järgi.')] : []));
        st.steps?.();                                    // the open card's arrows follow the list as it is shown
      } catch (e) { if (mine === turn) out.replaceChildren(stateBox('error', errText(e))); }
    };
    q.addEventListener('input', () => { clearTimeout(st.t); st.t = setTimeout(search, 250); });
    const head = el('div', 'cat-head');
    head.append(field('Otsing', q));
    if (mayAct) {
      const sheet = button('Muuda nimekirjas', 'secondary-btn', 'cat-quick', async () => { st.quick = !st.quick; sheet.setAttribute('aria-pressed', String(st.quick)); sheet.textContent = st.quick ? 'Valmis' : 'Muuda nimekirjas'; await search(); });
      sheet.setAttribute('aria-pressed', String(!!st.quick)); if (st.quick) sheet.textContent = 'Valmis'; head.append(sheet);
    }
    if (mayAct) head.append(button(g ? '+ Uus toode siia' : '+ Uus toode', 'secondary-btn', 'cat-to-new', () => {
      if (g?.active) newForm.start(g.id);
      body.querySelector('#cat-new').scrollIntoView({ block: 'start' }); body.querySelector('#new-name').focus({ preventScroll: true });
    }));
    const pane = el('div', 'grp-pane'); const msg = el('div'); msg.id = 'cat-group-msg'; msg.setAttribute('role', 'status');
    if (st.said) { msg.append(stateBox('ok', st.said)); st.said = null; }
    pane.append(el('div', 'section-label', g ? pathOf(g.id) : st.sel === 'none' ? 'Rühmata tooted' : 'Kõik tooted'));
    if (g) pane.append(...groupHead(body, g, msg, mayAct));
    pane.append(...(st.sel === 'all' && mayAct && st.old.length ? [oldHeadings(body, msg)] : []), msg, head, card, out);
    const left = el('div', 'grp-left');
    left.append(groupTree(el, { id: 'cat-tree', label: 'Tooterühmad', chosen: st.sel, open: (key) => { st.sel = key; st.group = null; redraw(body); }, rows: [
      { key: 'all', label: 'Kõik tooted' },
      ...tree().map(({ g: x, depth }) => ({ key: x.id, depth, quiet: !x.active, label: `${x.name}${x.active ? '' : ' – arhiivis'}`, count: countBelow(st.groups, x.id, (y) => y.product_count) })),
      { key: 'none', label: 'Rühmata' }] }));
    if (mayAct) {
      const det = el('details', 'new-item'); det.id = 'group-new'; det.open = !!st.groupNew;
      det.addEventListener('toggle', () => { st.groupNew = det.open; if (det.open) det.querySelector('#group-submit').scrollIntoView({ block: 'nearest' }); });
      det.append(el('summary', null, 'Uus rühm'), forms.form('uus', () => groupForm(null), () => render(page))); left.append(det);
    }
    const wrap = el('div', 'grp-wrap'); wrap.append(left, pane); box.append(wrap);
    search();
    return box;
  }

  /** The cells of one product when the list is a sheet: a choice is saved at once, a refused one goes back. */
  function quickCells(p) {
    let now = p; let turn = Promise.resolve();
    const cell = (key, name, list, value, send) => {
      const td = el('td'), s = select(null, list, value), said = el('small', 'quick-at'); said.setAttribute('role', 'status');
      s.setAttribute('aria-label', `${p.name}: ${name}`); s.dataset.quick = key; let was = value;
      s.addEventListener('change', () => {
        const want = s.value; said.className = 'quick-at'; said.textContent = 'salvestan…';
        turn = turn.then(async () => {                                   // two choices on one row: one after the other
          try {
            now = (await call(`/api/v1/catalog/products/${p.id}`, { method: 'PUT', body: { version: now.version, ...send(want) } })).data;
            was = want; said.textContent = 'salvestatud'; announce(`${p.name}: ${name} salvestatud`);
          } catch (e) { if (s.value === want) s.value = was; said.className = 'quick-at bad'; said.textContent = errText(e); }
        });
      });
      td.append(s, said); return td;
    };
    const group = byId(p.group_id);
    return [cell('tax', 'käibemaks', taxOptions().map(([v, t]) => [v, t.match(/\(([^)]+)\)/)?.[1] || t]), p.tax_category, (v) => ({ tax_category: v })),
      cell('station', 'valmistatakse', STATION_OPTIONS.map(([v, t]) => [v, t.replace(/ \(.*/, '')]), p.prep_station || 'none', (v) => ({ prep_station: v })),
      cell('discount', 'soodustus kassas', offOptions(p.discount_max_pct, p.variant_of_id ? 'Põhitootelt' : `Rühmalt: ${offText(offOf(group))}`), p.discount_max_pct == null ? '' : String(p.discount_max_pct), (v) => ({ discount_max_pct: v === '' ? null : Number(v) })),
      cell('shown', 'kassas', [['on', 'Müügil'], ['hidden', 'Peidetud'], ...(p.active ? [] : [['off', 'Pole müügil']])], !p.active ? 'off' : p.hidden_at_till ? 'hidden' : 'on', (v) => (v === 'off' ? {} : { active: true, hidden_at_till: v === 'hidden' }))];
  }

  /** Another group is drawn at once from what is known: a button of the group that was left can not be pressed.
   *  A new group half typed and an open product card stay. */
  function redraw(body) {
    body.querySelector('#cat-products').replaceWith(productsBox(body));
    if (st.product) openProduct(body, st.product, { keep: true });
  }

  /** Back to the register: where the person was in it, with the same search and group. */
  function closeCard(body, id) {
    if (st.card?.fields.some((f) => f.now() !== f.was) && !window.confirm('Tootekaardil on salvestamata muudatusi. Kas jätad need salvestamata?')) return false;
    st.product = null; st.card = null; opened(null);
    body.querySelector('#cat-products').classList.remove('card-open'); body.querySelector('#cat-card').replaceChildren();
    const row = body.querySelector(`tr[data-product="${id}"]`); row?.scrollIntoView({ block: 'center' }); row?.querySelector('.cat-open')?.focus({ preventScroll: true });
    return true;
  }

  /** The chosen group: what a new product gets from it, its place at the till, and its correction. */
  function groupHead(body, g, msg, mayAct) {
    const about = el('p', 'muted', givenText(g.for_new) ? `Uus toode saab siit: ${givenText(g.for_new)}. Olemasolevaid tooteid see ei muuda.` : 'Uuele tootele see rühm käibemaksu ega valmistamise kohta ette ei anna.');
    if (courseOf(g) > 1) about.append(` Laua arvel ootab: ${courseText(courseOf(g))}.`);
    if (offOf(g) < 100) about.append(` Soodustus kassas: ${offText(offOf(g))}.`);
    about.id = 'group-gives';
    if (!mayAct) return [about];
    const beside = st.groups.filter((x) => (x.parent_id ?? null) === (g.parent_id ?? null));
    const shown = beside.filter((x) => x.active); const at = shown.indexOf(g);
    const shift = (by) => async () => {
      const other = shown[at + by]; const ids = beside.map((x) => (x === g ? other.id : x === other ? g.id : x.id));
      try {
        await call('/api/v1/catalog/groups/order', { method: 'POST', body: { parent_id: g.parent_id ?? null, ids } });
        st.said = `${g.name} on nüüd ${at + by + 1}. kohal, ka kassas.`; announce(st.said); await render(body);
        page.querySelector(by < 0 ? '#group-up:enabled, #group-down' : '#group-down:enabled, #group-up')?.focus();
      } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    };
    const acts = el('div', 'q-actions');
    const edit = button('Muuda rühma', 'secondary-btn', 'group-edit', () => { st.group = st.group === g.id ? null : g.id; redraw(body); body.querySelector('#gedit-name')?.focus(); });
    edit.setAttribute('aria-expanded', String(st.group === g.id));
    const up = button('↑ Ettepoole', 'secondary-btn', 'group-up', shift(-1)); const down = button('↓ Tahapoole', 'secondary-btn', 'group-down', shift(1));
    up.disabled = at < 1; down.disabled = at < 0 || at >= shown.length - 1;
    acts.append(edit, ...(shown.length > 1 ? [up, down] : []));
    return [about, acts, ...(st.group === g.id ? [forms.form(g.id, () => groupForm(g), () => render(page))] : [])];
  }

  /** Headings the till took from an older version: words on products, which cannot be ordered, renamed or filled. */
  function oldHeadings(body, msg) {
    const box = el('div', 'inv-came'); box.id = 'cat-old';
    const names = st.old.map((h) => `${h.name} (${h.product_count})`).join(', ');
    box.append(el('p', null, `Kassas on pealkirjad, mis pole veel rühmad: ${names}. Rühmana saab neid järjestada, ümber nimetada ja tooteid sinna tõsta. Kassas jääb kõik samaks.`),
      button('Tee neist rühmad', 'primary-btn', 'cat-adopt', async () => {
        try {
          const { data } = await call('/api/v1/catalog/old-headings/adopt', { method: 'POST', body: {} });
          st.said = `Rühmad tehtud: ${data.map((x) => x.name).join(', ')}.`; announce(st.said); await render(body);
        } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
      }));
    return box;
  }

  // A block that loads later may grow above the chosen part: it stays in sight until the person moves on by themselves.
  let aim = null;
  for (const kind of ['wheel', 'touchmove', 'pointerdown', 'keydown']) window.addEventListener(kind, () => { aim = null; }, { passive: true, capture: true });
  /** ``keep``: the card is only redrawn (a price was proposed, a group added): what the person has typed on it
   *  and not saved yet stays. Opening a product from the list shows it as the server has it. */
  async function openProduct(body, id, { keep = false } = {}) {
    opened(id);
    const typed = keep && st.card?.id === id ? st.card.fields.filter((f) => f.now() !== f.was).map((f) => [f.key, f.now()]) : [];
    st.product = id;
    const card = body.querySelector('#cat-card'); body.querySelector('#cat-products').classList.add('card-open');
    if (!card.querySelector('#card-save, #card-seen') || !keep) card.replaceChildren(el('p', 'muted-p', 'Laadin tootekaarti…'));
    let p; let seen; let seenErr;
    try {
      [p, seen] = await Promise.all([call(`/api/v1/catalog/products/${id}`).then((r) => r.data), look.load(id).catch((e) => { seenErr = e; return null; })]);
      if (st.product !== id || !card.isConnected) return;              // another one was opened meanwhile
    } catch (e) { card.replaceChildren(stateBox('error', errText(e))); return; }
    const name = el('input'); name.id = 'card-name'; name.value = p.name;
    const short = el('input'); short.id = 'card-short'; short.value = p.short_name || '';
    const group = select('card-group', groupOptions(p.group_id), p.group_id ? String(p.group_id) : '');
    const tax = select('card-tax', taxOptions(), p.tax_category);
    const hidden = el('input'); hidden.type = 'checkbox'; hidden.id = 'card-hidden'; hidden.checked = p.hidden_at_till;
    const active = el('input'); active.type = 'checkbox'; active.id = 'card-active'; active.checked = p.active;
    const codes = el('input'); codes.id = 'card-barcodes'; codes.value = p.barcodes.join(', '); scanCodes(codes);
    const station = select('card-station', STATION_OPTIONS, p.prep_station || 'none');
    const off = select('card-discount', [], '');
    const offAbove = () => options(off, offOptions(p.discount_max_pct, p.variant_of_id ? 'Nagu põhitootel' : `Nagu rühmal: ${offText(offOf(byId(Number(group.value))))}`), off.dataset.set ? off.value : p.discount_max_pct == null ? '' : String(p.discount_max_pct));
    off.addEventListener('change', () => { off.dataset.set = '1'; }); group.addEventListener('change', offAbove); offAbove();
    const fields = Object.entries({ name, short, group, tax, station, codes, hidden, active, off }).map(([key, node]) => {
      const now = () => (node.type === 'checkbox' ? node.checked : node.value);
      return { key, node, now, was: now() };
    });
    for (const [key, value] of typed) {
      const { node } = fields.find((f) => f.key === key);
      if (node.type === 'checkbox') node.checked = value; else node.value = value;
      if (node === group) offAbove(); if (node === off) off.dataset.set = '1';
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
          if (data.open_orders && !window.confirm(`Toode on ${data.open_orders} avatud arvel. Deaktiveerida? Laoseis ei muutu.`)) return;
        } catch { /* the save below reports errors */ }
      }
      try {
        await call(`/api/v1/catalog/products/${p.id}`, { method: 'PUT', body: {
          version: p.version, name: name.value.trim(), short_name: short.value.trim() || null,
          group_id: group.value ? Number(group.value) : null, tax_category: tax.value,
          hidden_at_till: hidden.checked, active: active.checked, prep_station: station.value,
          discount_max_pct: off.value === '' ? null : Number(off.value), barcodes: codesOf(codes) } });
        announce('Tootekaart salvestati'); await openProduct(body, p.id);
      } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    });
    const title = el('h2', 'card-title', `${p.sku} · ${p.name}${p.kind === 'open_price' ? ' · vaba summa' : p.kind === 'extra' ? ' · lisand' : ''}`);
    const flags = el('div', 'cat-flags');
    const lab = (input, text) => { const l = el('label', 'cat-check'); l.append(input, el('span', null, text)); return l; };
    flags.append(lab(active, 'Müügil'), lab(hidden, 'Peida kassast'));
    enterPresses([name, short], save);
    const form = el('div', 'cat-form');
    form.append(field('Nimi', name), field('Lühinimi (kassa nupul)', short), field('Rühm', group), field('Käibemaks', tax),
      field('Valmistatakse (kuhu tellimus läheb)', station), field('Triipkoodid', codes));
    const said = st.notice ? [stateBox('ok', st.notice)] : []; st.notice = null;
    // --- the page of one product: its name and figures on top, then blocks; a press on a block's name goes to it
    // The neighbours are those of the list on the page, in its order: that is what the person came from.
    const beside = (by) => { const all = [...body.querySelectorAll('#cat-product-list tr[data-product]')].filter((x) => !x.hidden); const n = all.findIndex((x) => x.dataset.product === String(p.id)); return n < 0 ? null : Number(all[n + by]?.dataset.product) || null; };
    const step = (by) => { const b = button(by < 0 ? '‹' : '›', 'secondary-btn card-step', by < 0 ? 'card-prev' : 'card-next', () => {
      const to = beside(by); if (to && closeCard(body, p.id)) openProduct(body, to); });
      b.setAttribute('aria-label', by < 0 ? 'Eelmine toode' : 'Järgmine toode'); return b; };
    const arrows = [step(-1), step(1)]; st.steps = () => arrows.forEach((b, n) => { b.disabled = !beside(n ? 1 : -1); }); st.steps();
    const head = el('header', 'card-head'), right = el('div', 'q-actions');
    const state = !p.active ? 'pole müügil' : p.hidden_at_till ? 'kassast peidetud' : 'müügil';
    title.append(el('small', p.active && !p.hidden_at_till ? 'card-state' : 'card-state off', state));
    right.append(...arrows, ...(wholeCompany() ? [save, button('+ Uus toode', 'secondary-btn', 'card-to-new', () => { if (closeCard(body, p.id)) body.querySelector('#cat-to-new').click(); })] : []));
    head.append(button('← Tooted', 'secondary-btn', 'card-back', () => closeCard(body, p.id)), title, right);

    const parts = el('div', 'card-parts'), nav = el('nav', 'card-nav'); nav.setAttribute('aria-label', 'Tootekaardi osad');
    aim = null;
    new ResizeObserver(() => aim?.scrollIntoView({ block: 'start' })).observe(parts);
    const part = (key, name, wide, ...nodes) => {
      const kids = nodes.filter((x) => x && x.childNodes.length); if (!kids.length) return;
      const box = el('section', wide ? 'card-part wide' : 'card-part'); box.id = `card-part-${key}`; box.append(...kids); parts.append(box);
      nav.append(button(name, 'list-mode', null, () => { aim = box; box.scrollIntoView({ block: 'start' }); box.querySelector('input:not([type=checkbox]), select, button, summary')?.focus({ preventScroll: true }); }));
    };
    const shown = { facts: el('div'), discounts: el('div'), stock: el('div') };
    const limit = field('Kõige rohkem kassas', off);
    const draw = (d, e, flash, where) => {
      if (!d) { shown.facts.replaceChildren(stateBox('error', `Hinna, lao ja müügi kokkuvõtet ei saanud laadida: ${errText(e)}`)); if (!shown.discounts.childNodes.length) shown.discounts.replaceChildren(el('div', 'section-label', 'Soodustused'), ...(wholeCompany() ? [limit] : [])); return; }
      shown.facts.replaceChildren(look.facts(p, d));
      shown.discounts.replaceChildren(look.discountsBox(p, d, wholeCompany() ? limit : el('p', null, `Kõige rohkem kassas: ${offText(p.discount_max_now)}.`), (f) => again(f, 'discounts')));
      shown.stock.replaceChildren(look.stockRows(p, d, (f) => again(f, 'stock')));
      if (flash) shown[where].querySelector('[role=status]')?.replaceChildren(flash);
    };
    // After a press in one block only the figures are read again: everything typed on the card stays.
    const again = async (flash, where) => { try { const d = await look.load(p.id); if (card.contains(head)) draw(d, null, flash, where); } catch (e) { draw(null, e); } };
    draw(seen, seenErr);

    const general = el('div'); const where = menuUsageBox(p);
    general.append(el('div', 'section-label', 'Üldine'));
    if (wholeCompany()) general.append(form, hint, flags);
    else {                                                                 // words, not fields that cannot be filled
      const words = el('table', 'cat-table'); words.id = 'card-seen';
      for (const [k, v] of [['Lühinimi (kassa nupul)', p.short_name], ['Rühm', pathOf(p.group_id)], ['Käibemaks', taxText(p.tax_category)],
        ['Valmistatakse', stationText(p.prep_station || 'none')], ['Triipkoodid', p.barcodes.join(', ')]]) {
        const tr = el('tr'); tr.append(el('td', null, k), el('td', null, v || '—')); words.append(tr);
      }
      general.append(words);
    }
    part('general', 'Üldine', false, general);
    part('discounts', 'Soodustused', false, shown.discounts);
    part('prices', 'Hinnad', true, wholeCompany() || p.places.some((x) => x.yours) ? pricesBox(body, p) : pricesSeen(p), hoursUi.card(p));
    part('stock', 'Laoseis', true, shown.stock);
    part('takes', p.stock_mode === 'recipe' ? 'Retsept' : 'Mida müük võtab', true, stockBox(p, () => again()));
    part('places', 'Müügikohad ja nupud', true, where.box);
    if (wholeCompany()) { part('variants', 'Variandid', false, variantsBox(body, p)); part('extras', 'Lisandid', false, extrasBox(body, p)); }
    const top = el('div', 'card-top'); top.append(head, nav);              // stays in sight: what is open, its saving and its blocks
    card.replaceChildren(top, ...said, msg, shown.facts, parts);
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
        for (const h of ['Müügikoht', 'Avaldatud menüü', 'Mustand', 'Hetke pakkumine']) head.append(el('th', null, h));
        table.append(head);
        const placements = (items) => {
          const ul = el('ul', 'trace-list');
          for (const item of items) ul.append(el('li', null, `${item.group_path.join(' › ')} › ${item.label}`));
          return ul;
        };
        for (const row of data.locations) {
          const tr = el('tr'); tr.dataset.location = row.location_code;
          const pub = el('td', 'menu-usage-published', row.published_revision == null ? 'Avaldamata' : `Versioon ${row.published_revision}`);
          pub.append(row.published_placements.length ? placements(row.published_placements) : el('p', 'muted', 'Otsest nuppu pole'));
          const draft = el('td', 'menu-usage-draft', row.draft_version ? `Versioon ${row.draft_version}` : 'Mustand puudub');
          draft.append(row.draft_placements.length ? placements(row.draft_placements) : el('p', 'muted', 'Otsest nuppu pole'));
          const offer = row.offer;
          const status = { available: 'Kataloogis olemas', sold_out: 'Otsas', no_offer: 'Kinnitatud pakkumine puudub',
            inactive: 'Mitteaktiivne', hidden: 'Kassast peidetud' }[offer.status] || 'Teadmata';
          const price = offer.open_price ? ' · vaba summa' : offer.price_cents == null ? '' :
            ` · ${offer.variants ? 'alates ' : ''}${formatEuro(offer.price_cents)}`;
          tr.append(el('td', null, row.location_name), pub, draft, el('td', 'menu-usage-offer', status + price));
          table.append(tr);
        }
        out.replaceChildren(data.locations.length ? table : el('p', 'muted', 'Nähtavaid müügikohti pole.'));
      } catch (e) {
        if (epoch === current && box.isConnected) out.replaceChildren(stateBox('error', errText(e)));
      }
    }
    box.append(el('div', 'section-label', 'Kus müüakse?'),
      el('p', 'muted', 'Otsesed menüünupud ja keskserveri kehtiv pakkumine. Avaldamine ei tõenda kassa või offline-seadme uuendamist. Variant võib olla põhitoote valiku all.'),
      button('Värskenda müügikohti', 'link-btn', 'cat-menu-refresh', load), out);
    return {box, load};
  }

  const stockText = (p) => (p.stock_mode === 'recipe' ? 'retsept' : p.stock_mode === 'item' ? 'laokaup' : p.variant_of_id ? 'ladu nagu põhitootel' : 'laoga sidumata');

  // Owner 25.12: what a sale takes from stock is set here too, not only in the stock area. The editors are the
  // stock area's own. A change there moves the product's version by one: this card then follows it, so what the
  // person has typed above stays and can be saved; anything more means somebody else changed the product.
  function stockBox(p, changed) {
    const box = el('section', 'cat-stock'); box.id = 'cat-stock';
    stockPanel(box, p, (version) => { if (version === p.version + 1) p.version = version; changed(); });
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
      li.append(button(`${v.variant_label} · ${v.sku}${v.active ? '' : ' (mitteaktiivne)'}`, 'link-btn variant-open', null, () => openProduct(body, v.id)));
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
    box.append(ul, form, saveBar(add), msg);
    return box;
  }

  // Owner 29.12: paid extras. The till shows „+ Lisand“ on the line of the dish. One place to type: the name of an extra
  // that exists already offers that one, any other name makes a new one with its own price (four eyes).
  function extrasBox(body, p) {
    const box = el('div', 'cat-variants'); box.id = 'cat-extras';
    if (!['standard', 'extra'].includes(p.kind)) return box;
    const list = (rows, name, none) => {
      const ul = el('ul', 'trace-list extra-admin-list');
      for (const x of rows) {
        const li = el('li'); li.dataset.extra = name(x);
        const off = button('Eemalda', 'link-btn extra-remove', null, async () => {
          if (x.group_id && !window.confirm(`„${x.name}“ kaob kõigilt rühma „${x.where}“ toodetelt. Eemaldada?`)) return;
          try {
            await call(`/api/v1/catalog/extras/${x.link_id}/remove`, { method: 'POST' });
            announce('Lisand eemaldatud'); await openProduct(body, p.id, { keep: true });
          } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
        });
        off.setAttribute('aria-label', `Eemalda: ${name(x)}`);
        li.append(...(p.kind === 'extra' ? [el('span', null, name(x))] : [button(x.name, 'link-btn extra-open', null, () => openProduct(body, x.id)),
          el('span', 'muted', ` · ${x.price_cents == null ? 'hind ootab kinnitust' : priceText(x.price_cents)}${x.active ? '' : ' (mitteaktiivne)'}${x.product_id === p.id ? '' : ` · ${x.group_id ? 'rühm' : 'põhitoode'} „${x.where}“`} `)]), off);
        ul.append(li);
      }
      if (!rows.length) ul.append(el('li', 'muted', none));
      return ul;
    };
    const msg = el('div'); msg.id = 'extra-msg'; msg.setAttribute('role', 'status');
    if (p.kind === 'extra') {
      box.append(el('div', 'section-label', 'Millega seda lisandit pakutakse'),
        el('p', 'muted', 'Lisandil ei ole kassas oma nuppu: see lisatakse toote reale.'),
        list(p.extras.offered_with, (x) => (x.group_id ? `Rühm „${x.where}“` : x.where), 'Mitte ühegagi. Lisa see toote kaardil kastis „Lisandid“.'), msg);
      return box;
    }
    box.append(el('div', 'section-label', 'Lisandid (vabatahtlik valik kassas)'),
      el('p', 'muted', 'Nt peekon, lisajuust või topeltespresso. Kassas on toote real nupp „+ Lisand“. Uue lisandi hinna kinnitab teine inimene, käibemaks tuleb tootelt.'),
      list(p.extras.with_it, (x) => x.name, 'Lisandeid pole.'));
    const name = el('input'); name.id = 'extra-name'; name.maxLength = 60; name.placeholder = 'nt lisajuust'; name.autocomplete = 'off';
    const known = el('datalist'); known.id = 'extra-known'; name.setAttribute('list', known.id);
    const price = el('input'); price.id = 'extra-price'; price.placeholder = '0,00'; price.inputMode = 'decimal';
    const up = []; for (let g = byId(p.group_id); g && !up.includes(g); g = byId(g.parent_id)) up.push(g);
    const where = select('extra-where', [['', 'Ainult see toode'], ...up.map((g) => [String(g.id), `Kogu rühm „${pathOf(g.id)}“`])], '');
    const priceField = field('Hind (€)', price), hint = el('p', 'muted'); hint.id = 'extra-hint'; hint.setAttribute('role', 'status');
    let goods = null;
    const same = () => (goods || []).find((x) => x.name.toLocaleLowerCase('et') === name.value.trim().toLocaleLowerCase('et')) || null;
    const look = () => {
      const x = same(); priceField.hidden = Boolean(x);
      hint.textContent = x ? `Selline toode on juba olemas (${x.sku}). Lisandina müüakse seda tema enda hinnaga.` : '';
    };
    const load = async () => {
      if (goods) return;
      const { data } = await call('/api/v1/catalog/products');
      goods = data.filter((x) => x.id !== p.id && ['standard', 'extra'].includes(x.kind));
      known.replaceChildren(...goods.filter((x) => x.kind === 'extra').map((x) => Object.assign(el('option'), { value: x.name })));
      look();
    };
    name.addEventListener('focus', () => { load().catch(() => {}); });     // without the list the server still says what is wrong
    name.addEventListener('input', look);
    const add = button('Lisa lisand', 'primary-btn', 'extra-add', async () => {
      const said = name.value.trim();
      if (!said) { msg.replaceChildren(stateBox('error', 'Sisesta lisandi nimi.')); wrongField(name); return; }
      try { await load(); } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); return; }
      const x = same(), cents = parseEuroInput(price.value);
      if (!x && cents === null) { msg.replaceChildren(stateBox('error', price.value.trim() ? `Vigane hind: ${price.value}` : 'Sisesta lisandi hind.')); wrongField(price); return; }
      try {
        await call(`/api/v1/catalog/products/${p.id}/extras`, { method: 'POST', body: {
          ...(x ? { extra_id: x.id } : { name: said, price_cents: cents }), ...(where.value ? { group_id: Number(where.value) } : {}) } });
        announce('Lisand lisatud');
        await openProduct(body, p.id, { keep: true });
        document.querySelector('#extra-name')?.focus();
        document.querySelector('#cat-extras')?.append(stateBox('ok', x ? `Lisand „${x.name}“ lisatud.`
          : `Lisand „${said}“ lisatud. Hind ${priceText(cents)} hakkab kehtima pärast teise inimese kinnitust.`));
      } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    });
    enterPresses([name, price], add);
    const form = el('div', 'cat-form'); form.append(field('Lisandi nimi', name), priceField, field('Millega pakutakse', where));
    box.append(form, known, hint, saveBar(add), msg);
    return box;
  }

  /** One row: the places that share these prices. A place with its own price list or none stands alone. */
  const placeNames = (row) => row.places.map((x) => x.name).join(' + ') || `Hinnakiri „${row.list_name}“ (ükski koht ei kasuta)`;
  const placeHead = (row) => {
    const td = el('td', null, placeNames(row));
    if (row.places.length > 1) td.append(el('small', 'cat-shared', `ühine hinnakiri „${row.list_name}“`));
    return td;
  };
  function placeNow(row) {
    const td = el('td', 'price-now');
    td.append(el('strong', null, priceText(row.price_cents)));
    td.append(el('small', null, row.price_cents == null && !row.own ? 'hind kinnitamata' : row.own ? 'oma hind' : 'põhihind'));
    if (row.next) td.append(el('small', 'price-next', `alates ${when(row.next.valid_from)}: ${row.next.follows_base ? 'põhihind' : priceText(row.next.price_cents)}`));
    for (const t of row.late_tills) td.append(el('small', 'price-late', `${t.name}: uus hind pole veel kohal, viimati ühenduses ${when(t.goods_at)}`));
    return td;
  }

  function pricesSeen(p) {
    const box = el('div', 'cat-prices'); box.id = 'cat-prices';
    const table = el('table', 'cat-table place-prices');
    const thead = el('tr'); for (const h of ['Müügikoht', 'Praegu']) thead.append(el('th', null, h));
    table.append(thead);
    const first = el('tr'); first.append(el('td', null, 'Põhihind'), el('td', null, priceText(p.prices[0].price_cents))); table.append(first);
    for (const row of p.places) { const tr = el('tr'); tr.append(placeHead(row), placeNow(row)); table.append(tr); }
    box.append(el('div', 'section-label', 'Hinnad müügikohtades'), table);
    return box;
  }

  function pricesBox(body, p) {
    const box = el('div', 'cat-prices'); box.id = 'cat-prices';
    box.append(el('div', 'section-label', 'Hinnad müügikohtades'),
      el('p', 'muted', wholeCompany() ? 'Põhihind kehtib igas kohas, millel ei ole oma hinda. Kirjuta hind ainult sinna, kus see muutub. Uus hind hakkab kehtima, kui teine inimene on selle kinnitanud.'
        : 'Pakkuda saad oma koha hinda. See hakkab kehtima, kui omanik või kõigi kohtade juhataja on selle kinnitanud.'));
    const table = el('table', 'cat-table place-prices');
    const thead = el('tr'); for (const h of ['Müügikoht', 'Praegu', 'Edaspidi', 'Uus hind (€)']) thead.append(el('th', null, h));
    table.append(thead);
    const msg = el('div'); msg.id = 'price-msg'; msg.setAttribute('role', 'status');
    const rows = [];
    const LABELS = ['Müügikoht', 'Praegu', 'Edaspidi', 'Uus hind (€)'];
    const add = (key, name, head, now, target, cents, own, mine = true) => {
      const tr = el('tr'); tr.dataset.list = key;
      if (!mine) {                                       // seen, not changed: another place, or a price that reaches further
        tr.classList.add('price-seen'); const none = el('td'); none.colSpan = 2; tr.append(head, now, none); table.append(tr);
        [head, now].forEach((c, i) => { c.dataset.label = LABELS[i]; }); return;
      }
      const input = el('input', 'cat-new-price'); input.inputMode = 'decimal'; input.autocomplete = 'off';
      input.setAttribute('aria-label', `${name}: uus hind`); input.placeholder = cents == null ? '0,00' : centsToInput(cents);
      const what = el('td');
      let mode = null;
      if (target) {
        mode = select(null, [['base', 'Põhihind'], ['own', 'Oma hind'], ['none', 'Ei müüda siin']], !own ? 'base' : cents == null ? 'none' : 'own');
        mode.className = 'price-mode'; mode.setAttribute('aria-label', `${name}: mis hinnaga edaspidi`);
        mode.dataset.was = mode.value;
        // The two fields never contradict each other: a price typed is an own price, another choice empties the field.
        mode.addEventListener('change', () => { if (mode.value === 'own') input.focus(); else input.value = ''; });
        input.addEventListener('input', () => { if (input.value.trim()) mode.value = 'own'; });
        what.append(mode);
        if (target.row.places.length > 1) {
          for (const x of target.row.places) {
            head.append(button(`${x.name}: oma hinnad`, 'secondary-btn price-apart', null, async () => {
              try {
                await call(`/api/v1/pricing/outlets/${x.id}/own-list`, { method: 'POST', body: {} });
                announce(`${x.name}: oma hinnakiri tehtud, hinnad jäid samaks`); await render(body);
              } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
            }));
          }
        }
      }
      const td = el('td'); td.append(input);
      tr.append(head, now, what, td); table.append(tr);
      [...tr.cells].forEach((c, i) => { c.dataset.label = LABELS[i]; });
      if (!target) tr.classList.add('price-base');
      rows.push({ name, input, mode, target, cents, own });
    };
    const base = p.prices[0].price_cents;
    add('base', 'Põhihind', el('td', null, 'Põhihind'), el('td', null, base == null ? 'kinnitamata' : priceText(base)), null, base, true, wholeCompany());
    const only = wholeCompany() && p.places.length === 1 && p.places[0].places.length === 1 && p.places[0].price_list_id == null;
    for (const row of only ? [] : [...p.places].sort((x, y) => Number(y.yours) - Number(x.yours))) {        // one place: the base price is its price
      add(row.price_list_id == null ? row.key : String(row.price_list_id), placeNames(row), placeHead(row), placeNow(row),
        { row, id: row.price_list_id == null ? { location_id: row.places[0].id } : { price_list_id: row.price_list_id } }, row.price_cents, row.own, row.yours);
    }
    const reason = el('input'); reason.id = 'price-reason'; reason.placeholder = 'nt tarnija hind tõusis';
    const from = el('input'); from.id = 'price-from'; from.type = 'datetime-local';
    const submit = button('Esita hinnamuudatus kinnitamiseks', 'primary-btn', 'price-submit', async () => {
      const prices = [];
      const bad = (text, x) => { msg.replaceChildren(stateBox('error', text)); wrongField(x); };
      for (const r of rows) {
        const typed = r.input.value.trim();
        const cents = typed ? parseEuroInput(typed) : null;
        if (typed && cents === null) return bad(`${r.name}: vigane hind ${typed}. Kirjuta näiteks 6,50.`, r.input);
        if (!r.target) { if (typed && cents !== r.cents) prices.push({ price_cents: cents }); continue; }
        if (r.mode.value === 'own') {
          if (!typed && r.mode.dataset.was !== 'own') return bad(`${r.name}: kirjuta oma hind.`, r.input);
          if (typed && !(r.own && cents === r.cents)) prices.push({ ...r.target.id, price_cents: cents });
        } else if (r.mode.value !== r.mode.dataset.was) {
          prices.push({ ...r.target.id, price_cents: null, follows_base: r.mode.value === 'base' });
        }
      }
      if (!prices.length) { msg.replaceChildren(stateBox('error', 'Ühtegi hinda ei muudetud.')); return undefined; }
      try {
        const valid = from.value ? typedMoment(from.value) : null;
        await call(`/api/v1/pricing/products/${p.id}/prices`, { method: 'POST', body: { prices, valid_from: valid, reason: reason.value.trim() || null } });
        announce('Hinnamuudatus esitati kinnitamiseks');
        await render(body);
        body.querySelector('#price-msg')?.replaceChildren(stateBox('ok', `Esitatud ${prices.length} ${prices.length === 1 ? 'hind' : 'hinda'}. Kassas hakkab see kehtima pärast teise inimese kinnitust.`));
      } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
      return undefined;
    });
    enterPresses([...table.querySelectorAll('.cat-new-price'), reason], submit);
    const form = el('div', 'cat-form'); form.append(field('Põhjus (valikuline)', reason), field('Kehtib alates (tühi = kinnitamise hetkest)', from));
    box.append(table, form, saveBar(submit), msg);
    if (p.history.length) {
      const det = el('details'); det.append(el('summary', null, `Hinnaajalugu (${p.history.length})`));
      const ul = el('ul', 'trace-list');
      for (const h of p.history) {
        const list = h.price_list_id == null ? 'Põhihind' : (st.lists.find((l) => l.id === h.price_list_id)?.name || h.price_list_id);
        ul.append(el('li', null, `${list}: ${h.follows_base ? 'põhihind' : priceText(h.price_cents)} · ${STATUS_ET[h.status]} · alates ${when(h.valid_from)} · esitas ${h.created_by}${h.decided_by ? `, otsustas ${h.decided_by}` : ''}`));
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
    /** The next product goes to the group the person is looking at. */
    const start = (id) => { group.value = String(id); fill(); };
    return { box, groups, start };
  }

  function groupForm(g) {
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
    const tax = select(`${pre}-tax`, [], ''); const station = select(`${pre}-station`, [], ''); const course = select(`${pre}-course`, [], ''); const off = select(`${pre}-discount`, [], '');
    // "as above" says what that is: the person sees what a new product gets without counting levels
    const above = () => {
      const f = byId(Number(parent.value))?.for_new;
      const first = (v) => ['', v ? `Nagu ülemrühmal: ${v}` : 'Määramata'];
      options(tax, [first(f?.tax && taxText(f.tax)), ...taxOptions()], tax.dataset.set ? tax.value : g?.default_tax || '');
      options(station, [first(f?.station && stationText(f.station)), ...STATION_OPTIONS], station.dataset.set ? station.value : g?.default_station || '');
      options(course, [['', f ? `Nagu ülemrühmal: ${courseText(courseOf(byId(Number(parent.value))))}` : 'Kohe'], ...COURSES, ...(g?.course > 3 ? [[String(g.course), `${g.course}. käik`]] : [])],
        course.dataset.set ? course.value : g?.course ? String(g.course) : '');
      options(off, offOptions(g?.discount_max_pct, parent.value ? `Nagu ülemrühmal: ${offText(offOf(byId(Number(parent.value))))}` : 'Piiranguta'), off.dataset.set ? off.value : g?.discount_max_pct == null ? '' : String(g.discount_max_pct));
    };
    for (const s of [tax, station, course, off]) s.addEventListener('change', () => { s.dataset.set = '1'; });
    parent.addEventListener('change', above); above();
    const active = el('input'); active.type = 'checkbox'; active.id = `${pre}-active`; active.checked = g?.active ?? true;
    const msg = el('div'); msg.id = `${pre}-msg`; msg.setAttribute('role', 'status');
    const values = () => ({ name: name.value.trim(), parent_id: parent.value ? Number(parent.value) : null,
      default_tax: tax.value || null, default_station: station.value || null, course: course.value ? Number(course.value) : null,
      discount_max_pct: off.value === '' ? null : Number(off.value) });
    const go = button(g ? 'Salvesta rühm' : 'Lisa rühm', 'secondary-btn', `${pre}-submit`, async () => {
      if (!name.value.trim()) { msg.replaceChildren(stateBox('error', 'Sisesta rühma nimi.')); wrongField(name); return; }
      try {
        if (g) {
          await call(`/api/v1/catalog/groups/${g.id}`, { method: 'PUT', body: { ...values(), sort: g.sort, active: active.checked } });
          forms.drop(g.id); st.group = null; announce(`Rühm ${name.value.trim()} salvestati`); await render(page);
        } else {
          await call('/api/v1/catalog/groups', { method: 'POST', body: values() });
          forms.drop('uus'); st.groupNew = true; announce(`Rühm ${name.value.trim()} lisati`); await render(page);
          page.querySelector('#group-name')?.focus();
        }
      } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    });
    enterPresses([name], go);
    const form = el('div', 'cat-form');
    form.append(field('Nimi', name), field('Ülemrühm', parent), field('Uue toote käibemaks', tax), field('Uus toode valmistatakse', station), field('Laua arvel läheb kööki', course), field('Soodustus kassas', off));
    wrap.append(form);
    if (g) { const l = el('label', 'cat-check'); l.append(active, el('span', null, 'Kasutusel')); wrap.append(l); }
    wrap.append(saveBar(go), msg);
    return forms.watch(g?.id ?? 'uus', wrap, () => JSON.stringify([name.value, parent.value, tax.value, station.value, course.value, off.value, active.checked]));
  }

  function listsBox(body, outlets) {
    const box = el('section', 'cat-box'); box.id = 'cat-lists';
    box.append(el('div', 'section-label', 'Hinnakirjad ja müügipunktid'),
      el('p', 'muted', 'Müügipunkt kasutab oma hinnakirja hindu; kui seal tootele hinda pole, kehtib põhihind. Hinnakirja vahetus mõjutab ainult kinnitatud hindu.'));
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
    box.append(table, field('Uue hinnakirja nimi', name), saveBar(add), msg);
    return box;
  }

  /** The product whose card the next render opens. */
  /** No product: the list alone. What was typed on a card and not saved waits there for its product. */
  function show(id) { if (id != null && st.card?.id !== id) st.card = null; st.product = id; }
  const openId = () => st.product ?? null;
  /** A press in the menu: the list, unless the open card holds something typed and not saved. */
  function toList() { if (!st.card?.fields.some((f) => f.now() !== f.was)) show(null); }

  return { render, unfinished: forms.any, show, toList, openId };
}
