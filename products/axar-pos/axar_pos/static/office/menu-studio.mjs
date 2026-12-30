// G2 #40 first slice. Layout only: prices, stock and product identity remain authoritative in the catalog.
import { when } from '../one/dates.mjs';
import { groupTones, TONE_WORDS } from '../ui-shared/menu-tones.mjs';
import { formatEuro } from '../one/format.mjs';
import { enterPresses } from './fill.mjs';
export function createMenuStudio({ call, el, stateBox, button, field, errText, openProduct = () => {} }) {
  const box = el('section', 'cat-box'); box.id = 'menu-studio';
  const header = el('div', 'section-label', 'Kassamenüü');
  const note = el('p', 'muted', 'Siin on kassa nupud. Hind, ladu ja aruannete rühm siit ei muutu. Kassasse jõuavad muudatused siis, kui vajutad „Avalda kassadesse“.');
  const screen = el('div'); const message = el('div'); message.setAttribute('role', 'status');
  const outlet = el('select'); outlet.id = 'menu-outlet';
  const choice = (select, items, selected) => {
    select.replaceChildren(...items.map(([v, name]) => { const o=el('option',null,name); o.value=String(v); return o; }));
    if (selected !== undefined) select.value=String(selected);
  };
  let model = null, loc = null, busy = false, epoch = 0;
  // What is on the screen: the chosen group and button, what stands open, and the layouts to go back to.
  let at = null, picked = null, open = null, more = false, past = [], unsaved = false, saving = null;
  function path() { return `/api/v1/catalog/menu/${loc}`; }
  function report(kind, text) { message.replaceChildren(stateBox(kind,text)); }
  async function load() {
    const turn=++epoch; busy=true; model=null; at=picked=open=null; past=[]; unsaved=false; saving=null; screen.replaceChildren(el('p','muted','Laadin…'));
    try { const r=await call(path()); if(turn!==epoch) return; model=r.data; model.ackPublishedRevision=model.published?.revision??null; busy=false; draw(); }
    catch(e) { if(turn===epoch) report('error',errText(e)); }
    finally { if(turn===epoch) busy=false; }
  }
  /** One change is seen at once and saved behind it. Quick presses do not wait for each other: while one save is on its
   * way the next ones gather, and the newest layout goes after it. Nothing here reaches a till before „Avalda“. */
  function edit(layout, { undo = false } = {}) {
    if (!model || busy) return;
    if (!undo) past.push(model.draft.layout);
    model.draft.layout = layout; unsaved = true; message.replaceChildren(); draw(); save();
  }
  function save() {
    if (saving) return saving;
    const turn = epoch;
    saving = (async () => {
      try {
        while (unsaved && turn === epoch) {
          const sent = model.draft.layout; unsaved = false;
          const menu = path(), r = await call(menu, { method: 'PUT', body: { expected_version: model.draft.version, layout: sent } });
          if (turn !== epoch) return false;
          model.draft.version = r.data.version;
          if (!unsaved) model.draft.layout = r.data.layout;
        }
        saving = null; state(); return true;
      } catch (e) {
        if (turn !== epoch) return false;
        unsaved = true; saving = null; state();
        const again = e.status === 409 ? button('Ava uus seis', 'secondary-btn', 'menu-reload', async () => { message.replaceChildren(); await load(); })
          : e.status >= 400 && e.status < 500 ? button('Võta viimane muudatus tagasi', 'secondary-btn', 'menu-back', undo)
            : button('Salvesta uuesti', 'secondary-btn', 'menu-again', () => { message.replaceChildren(); return save(); });
        message.replaceChildren(stateBox('error', errText(e)), again);
        return false;
      }
    })();
    const run = saving; state(); return run;
  }
  function undo() { if (past.length) edit(past.pop(), { undo: true }); }
  /** The line that says where the work stands, and the two buttons that depend on it. */
  function state() {
    const line = box.querySelector('#menu-version'); if (!line || !model) return;
    const { draft, published } = model;
    line.textContent = `Mustand ${draft.version} · ${published ? `avaldatud ${published.revision}` : 'veel avaldamata'}${saving && unsaved ? ' · salvestan…' : unsaved ? ' · salvestamata' : ''}`;
    const go = box.querySelector('#menu-publish'); go.disabled = !draft.layout.placements.length || (!unsaved && published?.revision === draft.version);
    box.querySelector('#menu-undo').disabled = !past.length;
  }
  function showAcks(host, current=model.ackPublishedRevision) {
    const rows=(model.device_acks||[]).map(d=>{
      const state=d.revoked?'Seade tühistatud':d.revision==null?'Kinnitus puudub':
        d.revision===current?'Avaldatud versioon kinnitatud':'Vanem versioon kinnitatud';
      const row=el('li',null,`${d.name} · ${state}`);
      if(d.revision!=null) row.append(el('span','muted',` · v${d.revision} · esmakinnitus ${when(d.received_at)}`));
      return row;
    });
    host.replaceChildren(el('li','muted',current==null?'Avaldatud versioon puudub':`Võrdluseks viimati loetud keskuse avaldatud v${current}`),...(rows.length?rows:[el('li','muted','Seotud kassaseadmeid pole.')]));
  }
  function reusePanel() {
    const host=el('section','cat-box'); host.id='menu-reuse';
    const source=el('select'); source.id='menu-reuse-source';
    choice(source,[['','— vali müügikoht —'],...Array.from(outlet.options)
      .filter(o=>Number(o.value)!==loc).map(o=>[o.value,o.textContent])]);
    const version=el('select'); version.id='menu-reuse-version';
    const mode=el('select'); mode.id='menu-reuse-mode';
    const basis=model.basis;
    const baseline=el('p','muted',basis?
      `Seotud alus: ${Array.from(outlet.options).find(o=>Number(o.value)===basis.location_id)?.textContent||'Müügikoht'} · v${basis.revision}`:
      'Seotud alusmenüüd ei ole.');
    function modes() {
      const current=mode.value||'copy';
      const options=[['copy','Ühekordne koopia (seos eemaldatakse)'],['link','Seo uue alusmenüüga (asenda mustand)']];
      if(basis&&Number(source.value)===basis.location_id)options.push(['rebase','Uuenda seotud alust, säilita kohalikud erandid']);
      choice(mode,options,options.some(x=>x[0]===current)?current:'copy');
    }
    modes();
    const result=el('div'); result.id='menu-reuse-preview';
    let generation=0, plan=null;
    const inspect=button('Võrdle menüüsid','secondary-btn','menu-reuse-inspect',async()=>{
      if(busy||!source.value||!version.value)return;
      const turn=++generation, target=loc, request={source_location_id:Number(source.value),source_revision:Number(version.value),mode:mode.value};
      plan=null; result.replaceChildren(el('p','muted','Laadin eelvaadet…'));
      try {
        const r=await call(path()+'/reuse/preview',{method:'POST',body:request});
        if(turn!==generation||!host.isConnected||target!==loc)return;
        plan=r.data; showPlan();
      } catch(e) {if(turn===generation&&host.isConnected)result.replaceChildren(stateBox('error',errText(e)));}
    });
    inspect.disabled=true;
    function clear() {++generation; plan=null; result.replaceChildren(); inspect.disabled=!version.value||!source.value;}
    source.addEventListener('change',async()=>{
      choice(version,[]); modes(); clear(); if(!source.value)return;
      const turn=generation, id=source.value;
      try {
        const r=await call(`/api/v1/catalog/menu/${id}`);
        if(turn!==generation||!host.isConnected)return;
        choice(version,(r.data.history||[]).map(x=>[x.revision,`Avaldatud v${x.revision}`]));
        inspect.disabled=!version.value;
        if(!version.value)result.append(el('p','muted','Selles kohas pole avaldatud menüüd.'));
      } catch(e) {if(turn===generation&&host.isConnected)result.replaceChildren(stateBox('error',errText(e)));}
    });
    version.addEventListener('change',clear); mode.addEventListener('change',clear);
    function treePreview(layout) {
      const tree=el('ul','group-list');
      function branch(parent, target) {
        for(const g of layout.groups.filter(x=>(x.parent_key??null)===parent)) {
          const row=el('li',null,g.label), children=el('ul');
          for(const p of layout.placements.filter(x=>x.group_key===g.key))children.append(el('li',null,`${p.label} · toode #${p.product_id}`));
          branch(g.key,children); row.append(children); target.append(row);
        }
      }
      branch(null,tree);
      if(!layout.groups.length)tree.append(el('li','muted','Tühi menüü'));
      return tree;
    }
    function showPlan() {
      const p=plan, statuses={available:'Müüdav',sold_out:'Otsas',no_offer:'Kinnitatud kohalik hind puudub',
        inactive:'Mitteaktiivne',hidden:'Kassas peidetud',missing:'Toode puudub'};
      const currencies=new Intl.NumberFormat('et-EE',{style:'currency',currency:'EUR'});
      const offers=el('ul'); offers.id='menu-reuse-offers';
      for(const row of p.offers)offers.append(el('li',null,`${row.name||'Toode #'+row.product_id} · ${statuses[row.status]}`+
        (row.price_cents==null?(row.open_price?' · vabahind':''):` · ${row.variants?'alates ':''}${currencies.format(row.price_cents/100)}`)));
      const apply=button(p.mode==='rebase'?'Uuenda mustandit ja säilita erandid':'Asenda sihtkoha mustand','secondary-btn','menu-reuse-apply',async()=>{
        if(busy||plan!==p)return;
        if((unsaved||saving)&&!(await save()))return;
        const turn=epoch, target=loc; busy=true; apply.disabled=true;
        try {
          await call(path()+'/reuse',{method:'POST',body:{source_location_id:p.source_location_id,
            source_revision:p.source_revision,mode:p.mode,expected_version:p.target.version,preview_hash:p.preview_hash}});
          if(turn===epoch&&target===loc) {
            await load();
            if(target===loc)report('ok','Mustand salvestatud. Avaldatud menüü ja kohalikud hinnad ei muutunud.');
          }
        } catch(e) {
          if(turn===epoch&&target===loc){result.append(stateBox('error',errText(e))); plan=null;}
        } finally {if(turn===epoch)busy=false;}
      });
      apply.disabled=!p.can_apply;
      const conflictList=el('ul'); conflictList.id='menu-reuse-conflicts';
      const describe=v=>v==null?'—':typeof v==='object'?JSON.stringify(v):String(v);
      for(const x of p.conflicts||[]) {
        const name=(p.target.layout[x.kind]||[]).find(y=>y.key===x.key)?.label||
          (p.source.layout[x.kind]||[]).find(y=>y.key===x.key)?.label||x.key;
        const fieldName={label:'nimetus',parent_key:'ülemrühm',group_key:'kuvamisrühm',
          product_id:'toode',row:'lisamine või eemaldamine',order:'järjekord'}[x.field]||x.field;
        conflictList.append(el('li',null,x.field==='structure'?
          'Ühendatud menüü struktuur on vastuoluline (nt eemaldatud ülemrühm või korduv nimi).':
          `${x.kind==='groups'?'Rühm':'Nupp'} ${name} · ${fieldName} · kohalik: ${describe(x.local)} · uus alus: ${describe(x.incoming)}`));
      }
      result.replaceChildren(el('h4',null,`Praegune sihtkoha mustand v${p.target.version}`),treePreview(p.target.layout),
        el('h4',null,`Kopeeritav allika v${p.source_revision}`),treePreview(p.source.layout));
      if(p.mode==='rebase'){
        result.append(el('h4',null,'Pakutav ühendatud mustand'),
          p.candidate?treePreview(p.candidate):el('p','muted','Vastuolud tuleb lahendada enne uuendamist.'),conflictList);
      }
      result.append(el('h4',null,'Sihtkoha hetke pakkumised'),offers,
        el('p','muted',p.mode==='rebase'?
          'Uuendad salvestatud mustandit. Kohalikud sõltumatud muudatused säilivad; vastuolusid ei kirjutata üle. Salvestamata väljad lähevad kaotsi. Avaldatud menüü ei muutu.':
          'Asendad kogu sihtkoha mustandi, sh salvestamata väljad. Avaldatud menüü ei muutu. Hilisemad allika muudatused ei kandu automaatselt üle.'),
        el('p','muted',p.can_apply?'Hinnata tooted tuleb enne avaldamist parandada.':'Lahenda vastuolud ning peidetud või mitteaktiivsed tooted enne jätkamist.'),apply);
    }
    host.append(el('h3',null,'Kasuta teise müügikoha avaldatud menüüd'),field('Allika müügikoht',source),
      baseline,field('Avaldatud allika versioon',version),field('Taaskasutuse viis',mode),inspect,result);
    return host;
  }
  const tones = () => [['', 'Nagu rühmal'], ...TONE_WORDS];
  const kidsOf = (layout, key) => layout.groups.filter((g) => (g.parent_key ?? null) === key);
  const pathOf = (layout, key) => { const names = []; for (let g = layout.groups.find((x) => x.key === key); g; g = layout.groups.find((x) => x.key === g.parent_key)) names.unshift(g.label); return names.join(' › '); };
  const inside = (layout, key) => [key, ...kidsOf(layout, key).flatMap((g) => inside(layout, g.key))];
  const labelFor = (p) => (p.short_name || p.name).slice(0, 100);
  /** Goods the till sells here that no button leads to. A variant is chosen under its base product's button. */
  const loose = (layout) => {
    const placed = new Set(layout.placements.map((x) => x.product_id)), sold = new Set(model.products.map((p) => p.id));
    return model.products.filter((p) => !placed.has(p.id) && !(p.variant_of_id && sold.has(p.variant_of_id)));
  };
  /** Each product under the group of the same name as its product group; a group is made where there is none. */
  function byProductGroups(layout, goods) {
    const groups = [...layout.groups], placements = [...layout.placements];
    const order = [...goods].sort((a, b) => (a.category_place ?? Infinity) - (b.category_place ?? Infinity) || (a.category === 'Muud') - (b.category === 'Muud')
      || a.category.localeCompare(b.category, 'et') || a.name.localeCompare(b.name, 'et') || a.id - b.id);
    for (const p of order) {
      const same = (g) => g.label.toLocaleLowerCase('et') === p.category.toLocaleLowerCase('et');
      let g = groups.find((x) => x.parent_key == null && same(x)) || groups.find(same);
      if (!g) groups.push(g = { key: crypto.randomUUID(), parent_key: null, label: p.category });
      placements.push({ key: crypto.randomUUID(), group_key: g.key, product_id: p.id, label: labelFor(p) });
    }
    return { groups, placements };
  }
  /** The same rows with one of them moved among those that stand beside it. */
  function moved(rows, key, step, beside) {
    const next = [...rows], here = next.findIndex((x) => x.key === key), line = next.filter(beside), other = line[line.findIndex((x) => x.key === key) + step];
    if (!other) return rows;
    const [row] = next.splice(here, 1); next.splice(next.indexOf(other) + (step > 0 ? 1 : 0), 0, row); return next;
  }

  function draw() {
    const layout = model.draft.layout, goods = new Map(model.products.map((p) => [p.id, p])), colour = groupTones(layout);
    if (!layout.groups.some((g) => g.key === at)) at = kidsOf(layout, null)[0]?.key ?? null;
    if (!layout.placements.some((p) => p.key === picked)) picked = null;
    const keep = document.activeElement?.id && box.contains(document.activeElement) ? document.activeElement.id : null;
    const typed = box.querySelector('#menu-group-label')?.value || '';
    const small = (text, id, work, cls = 'secondary-btn') => button(text, cls, id, work);

    const bar = el('div', 'menu-desk-bar');
    const status = el('p', null); status.id = 'menu-version'; status.setAttribute('role', 'status');
    const publish = button('Avalda kassadesse', 'primary-btn', 'menu-publish', async () => {
      if (busy) return; const turn = epoch;
      if (!(await (unsaved || saving ? save() : true)) || turn !== epoch) return;
      busy = true;
      try {
        const r = await call(`${path()}/publish`, { method: 'POST', body: { version: model.draft.version } }); if (turn !== epoch) return;
        model.published = r.data; model.ackPublishedRevision = r.data.revision;
        model.history = [{ revision: r.data.revision, published_at: r.data.published_at }, ...model.history.filter((x) => x.revision !== r.data.revision)].slice(0, 30);
        busy = false; draw(); report('ok', 'Avaldatud. Avatud kassad võtavad uued nupud ise, ilma internetita kassa siis, kui ühendus taastub.');
      } catch (e) { if (turn === epoch) report('error', errText(e)); } finally { if (turn === epoch) busy = false; }
    });
    bar.append(status, small('Võta tagasi', 'menu-undo', undo), publish);

    const missing = loose(layout), dead = layout.placements.filter((p) => !goods.has(p.product_id));
    const tell = el('div', 'menu-tell');
    if (!layout.groups.length && missing.length) tell.append(notice('Praegu paneb kassa nupud ise tooterühmade järgi. Siin saad teha oma paigutuse.',
      small('Alusta tooterühmadest', 'menu-start', () => edit(byProductGroups(layout, missing)), 'primary-btn')));
    else if (layout.groups.length && missing.length) tell.append(notice(`Nupp puudub: ${few(missing.map((p) => p.name))}. Kassas leiab need ainult otsinguga.`,
      small('Lisa oma rühma', 'menu-place-rest', () => edit(byProductGroups(layout, missing)))));
    if (dead.length) tell.append(notice(`Siin ei müüda: ${few(dead.map((p) => p.label))}. Nendega ei saa avaldada.`,
      small('Võta need nupud ära', 'menu-drop-dead', () => edit({ ...layout, placements: layout.placements.filter((p) => goods.has(p.product_id)) }))));

    // The till's own picture: groups in a row, the groups inside the chosen one under it, and the buttons.
    const desk = el('div', 'menu-desk'); desk.id = 'menu-tree';
    const root = (() => { let g = layout.groups.find((x) => x.key === at); while (g?.parent_key) g = layout.groups.find((x) => x.key === g.parent_key); return g?.key; })();
    const tab = (g, on, text = g.label) => {
      const b = small(text, null, () => { at = g.key; picked = open = null; draw(); }, `menu-tab${on ? ' active' : ''}`);
      b.dataset.menuGroup = g.key; b.dataset.tone = colour.get(g.key); b.setAttribute('aria-pressed', String(on));
      onto(b, () => { const p = layout.placements.find((x) => x.key === dragged); if (p && p.group_key !== g.key) toGroup(p, g.key); });
      return b;
    };
    const row = el('div', 'menu-tabs'); row.append(...kidsOf(layout, null).map((g) => tab(g, g.key === root)));
    const name = el('input'); name.id = 'menu-group-label'; name.maxLength = 100; name.placeholder = 'nt Hommik'; name.value = typed; name.setAttribute('aria-label', 'Uue rühma nimi');
    const add = small('+ Rühm', 'menu-add-group', () => {
      const label = name.value.trim(); if (!label) { report('error', 'Kirjuta rühma nimi.'); name.focus(); return; }
      if (kidsOf(layout, null).some((g) => g.label.toLocaleLowerCase('et') === label.toLocaleLowerCase('et'))) { report('error', `Rühm „${label}“ on juba olemas.`); name.focus(); return; }
      const key = crypto.randomUUID(); name.value = ''; at = key; picked = null; open = null;
      edit({ ...layout, groups: [...layout.groups, { key, parent_key: null, label }] });
    });
    enterPresses([name], add); const fresh = el('span', 'menu-new-group'); fresh.append(name, add); row.append(fresh); desk.append(row);
    const under = root ? inside(layout, root).filter((k) => k !== root) : [];
    if (under.length) {
      const sub = el('div', 'menu-tabs sub'); sub.append(tab(layout.groups.find((g) => g.key === root), at === root, 'Rühma enda nupud'),
        ...under.map((k) => layout.groups.find((g) => g.key === k)).map((g) => tab(g, g.key === at, pathOf(layout, g.key).split(' › ').slice(1).join(' › ')))); desk.append(sub);
    }
    const group = layout.groups.find((g) => g.key === at);
    if (group) {
      const head = el('div', 'menu-desk-head');
      head.append(el('strong', null, pathOf(layout, at)), small('Lisa tooteid', 'menu-add-products', () => { open = open === 'add' ? null : 'add'; picked = null; draw(); }),
        small('Muuda rühma', 'menu-edit-group', () => { open = open === 'group' ? null : 'group'; picked = null; draw(); }));
      desk.append(head);
      if (open === 'add') desk.append(picker(layout, group));
      if (open === 'group') desk.append(groupBox(layout, group));
      const grid = el('div', 'menu-tiles'); const mine = layout.placements.filter((p) => p.group_key === at);
      for (const p of mine) {
        const item = goods.get(p.product_id);
        const b = small('', null, () => { picked = picked === p.key ? null : p.key; open = null; draw(); }, `menu-tile${picked === p.key ? ' picked' : ''}${item ? '' : ' gone'}`);
        b.dataset.placement = p.key; b.dataset.tone = p.tone || colour.get(at); b.setAttribute('aria-pressed', String(picked === p.key));
        b.append(el('span', null, p.label), el('small', null, !item ? 'siin ei müüda' : item.open_price ? 'Vaba summa' : `${item.variants ? 'alates ' : ''}${formatEuro(item.price_cents)}`));
        b.draggable = true; b.addEventListener('dragstart', (e) => { dragged = p.key; e.dataTransfer.setData('text/plain', p.label); e.dataTransfer.effectAllowed = 'move'; });
        b.addEventListener('dragend', () => { dragged = null; });
        onto(b, () => {
          if (!dragged || dragged === p.key) return;
          const all = [...layout.placements], from = all.findIndex((x) => x.key === dragged), to = all.findIndex((x) => x.key === p.key);
          const [it] = all.splice(from, 1); all.splice(to, 0, it); edit({ ...layout, placements: all });      // it takes the place it was let go on
        });
        grid.append(b);
      }
      if (!mine.length) grid.append(el('p', 'muted', 'Selles rühmas pole veel nuppe.'));
      desk.append(grid);
      const one = layout.placements.find((p) => p.key === picked); if (one) desk.append(buttonBox(layout, one, goods.get(one.product_id)));
      else if (mine.length > 1) desk.append(el('p', 'muted', 'Vajuta nuppu, et seda muuta. Arvutis saad nuppu ka hiirega uude kohta või teise rühma lohistada.'));
    }
    screen.replaceChildren(bar, tell, desk, rest());
    state();
    if (keep) { const n = box.querySelector(`#${CSS.escape(keep)}`); if (n && n !== document.activeElement) n.focus({ preventScroll: true }); }
  }
  let dragged = null;
  function onto(node, drop) {
    node.addEventListener('dragover', (e) => { if (dragged) { e.preventDefault(); node.classList.add('over'); } });
    node.addEventListener('dragleave', () => node.classList.remove('over'));
    node.addEventListener('drop', (e) => { e.preventDefault(); node.classList.remove('over'); drop(); dragged = null; });
  }
  const few = (names) => (names.length > 4 ? `${names.slice(0, 4).join(', ')} ja veel ${names.length - 4}` : names.join(', '));
  function notice(text, act) { const n = el('div', 'menu-notice'); n.append(el('span', null, text), act); return n; }
  function toGroup(p, key) {
    const layout = model.draft.layout;
    if (layout.placements.some((x) => x.group_key === key && x.product_id === p.product_id)) { report('error', `„${p.label}“ on rühmas „${pathOf(layout, key)}“ juba olemas.`); return; }
    at = key; edit({ ...layout, placements: [...layout.placements.filter((x) => x.key !== p.key), { ...p, group_key: key }] });
  }

  function buttonBox(layout, p, item) {
    const host = el('div', 'menu-panel'); host.id = 'menu-button';
    const label = el('input'); label.id = 'menu-label'; label.maxLength = 100; label.value = p.label;
    const now = () => ({ ...p, label: label.value.trim() || p.label });               // what is typed goes along with every other press
    const put = (row) => { const next = { ...row }; if (!next.tone) delete next.tone; return { ...layout, placements: layout.placements.map((x) => (x.key === p.key ? next : x)) }; };
    const tone = el('select'); tone.id = 'menu-tone'; choice(tone, tones(), p.tone || ''); tone.addEventListener('change', () => edit(put({ ...now(), tone: tone.value })));
    const where = el('select'); where.id = 'menu-move'; choice(where, layout.groups.map((g) => [g.key, pathOf(layout, g.key)]), p.group_key);
    where.addEventListener('change', () => { toGroup(now(), where.value); if (where.isConnected) where.value = p.group_key; });
    const save_ = button('Salvesta tekst', 'secondary-btn', 'menu-label-save', () => { if (label.value.trim() && label.value.trim() !== p.label) edit(put(now())); else label.focus(); });
    enterPresses([label], save_);
    const step = (n) => () => { const l = put(now()); edit({ ...l, placements: moved(l.placements, p.key, n, (x) => x.group_key === p.group_key) }); };
    const line = layout.placements.filter((x) => x.group_key === p.group_key), place = line.findIndex((x) => x.key === p.key);
    const back = button('◀ Ettepoole', 'secondary-btn', 'menu-earlier', step(-1)), on = button('Tahapoole ▶', 'secondary-btn', 'menu-later', step(1));
    back.disabled = place === 0; on.disabled = place === line.length - 1;
    const fields = el('div', 'cat-form'); fields.append(field('Nupu tekst', label), field('Värv', tone), field('Rühm', where));
    const acts = el('div', 'menu-acts');
    acts.append(save_, back, on, button('Võta nupp ära', 'secondary-btn', 'menu-remove', () => { picked = null; edit({ ...layout, placements: layout.placements.filter((x) => x.key !== p.key) }); }));
    if (item) acts.append(button('Ava tootekaart', 'link-btn', 'menu-open-product', () => openProduct(p.product_id)));
    host.append(el('div', 'section-label', item ? `Nupp: ${item.name}` : `Nupp: ${p.label}`), fields, acts); return host;
  }

  function groupBox(layout, g) {
    const host = el('div', 'menu-panel'); host.id = 'menu-group';
    const label = el('input'); label.id = 'menu-group-name'; label.maxLength = 100; label.value = g.label;
    const tone = el('select'); tone.id = 'menu-group-tone'; choice(tone, [['', g.parent_key ? 'Nagu ülemrühmal' : 'Järgmine värv'], ...TONE_WORDS], g.tone || '');
    const below = new Set(inside(layout, g.key));
    const parent = el('select'); parent.id = 'menu-parent'; choice(parent, [['', 'Pearühm'], ...layout.groups.filter((x) => !below.has(x.key)).map((x) => [x.key, pathOf(layout, x.key)])], g.parent_key || '');
    const put = () => { const next = { ...g, label: label.value.trim() || g.label, parent_key: parent.value || null }; if (tone.value) next.tone = tone.value; else delete next.tone;
      return { ...layout, groups: layout.groups.map((x) => (x.key === g.key ? next : x)) }; };
    const twin = () => layout.groups.some((x) => x.key !== g.key && (x.parent_key ?? null) === (parent.value || null) && x.label.toLocaleLowerCase('et') === label.value.trim().toLocaleLowerCase('et'));
    const save_ = button('Salvesta rühm', 'secondary-btn', 'menu-group-save', () => { if (twin()) { report('error', `Rühm „${label.value.trim()}“ on seal juba olemas.`); label.focus(); return; } open = null; edit(put()); });
    enterPresses([label], save_);
    const step = (n) => () => edit({ ...layout, groups: moved(layout.groups, g.key, n, (x) => (x.parent_key ?? null) === (g.parent_key ?? null)) });
    const line = kidsOf(layout, g.parent_key ?? null), place = line.findIndex((x) => x.key === g.key), n = layout.placements.filter((p) => below.has(p.group_key)).length;
    const back = button('◀ Ettepoole', 'secondary-btn', 'menu-group-earlier', step(-1)), on = button('Tahapoole ▶', 'secondary-btn', 'menu-group-later', step(1));
    back.disabled = place === 0; on.disabled = place === line.length - 1;
    const fields = el('div', 'cat-form'); fields.append(field('Rühma nimi', label), field('Värv', tone), field('Asub', parent));
    const acts = el('div', 'menu-acts'); acts.append(save_, back, on, button(n ? `Kustuta rühm ja ${n === 1 ? 'selle nupp' : `${n} nuppu`}` : 'Kustuta rühm', 'secondary-btn', 'menu-group-remove', () => {
      at = g.parent_key; open = null; edit({ groups: layout.groups.filter((x) => !below.has(x.key)), placements: layout.placements.filter((p) => !below.has(p.group_key)) });
    }));
    host.append(el('div', 'section-label', `Rühm: ${g.label}`), fields, acts, el('p', 'muted', 'Tooted ise jäävad alles. Eksituse saad „Võta tagasi“ nupuga tagasi.')); return host;
  }

  /** Many at once: tick and add. The goods without any button stand first. */
  function picker(layout, group) {
    const host = el('div', 'menu-panel'); host.id = 'menu-picker'; const want = new Set(); const here = new Set(layout.placements.filter((p) => p.group_key === group.key).map((p) => p.product_id));
    const find = el('input'); find.type = 'search'; find.id = 'menu-find'; find.placeholder = 'nimi või tooterühm';
    const add = button('Lisa nupud', 'primary-btn', 'menu-add-product', () => {
      if (!want.size) { find.focus(); return; }
      open = null; edit({ ...layout, placements: [...layout.placements, ...[...want].map((id) => ({ key: crypto.randomUUID(), group_key: group.key, product_id: id, label: labelFor(model.products.find((p) => p.id === id)) }))] });
    });
    const says = () => { add.textContent = want.size > 1 ? `Lisa ${want.size} nuppu` : want.size ? 'Lisa 1 nupp' : 'Lisa nupud'; add.disabled = !want.size; };
    const without = new Set(loose(layout).map((p) => p.id)); const list = el('div', 'disc-picks');
    const rows = model.products.filter((p) => !here.has(p.id)).sort((a, b) => without.has(b.id) - without.has(a.id) || a.category.localeCompare(b.category, 'et') || a.name.localeCompare(b.name, 'et')).map((p) => {
      const l = el('label', 'cat-check'), i = el('input'); i.type = 'checkbox'; i.value = String(p.id); i.id = `menu-pick-${p.id}`;
      i.addEventListener('change', () => { if (i.checked) want.add(p.id); else want.delete(p.id); says(); });
      l.append(i, el('span', null, p.name), el('span', 'muted', p.category + (without.has(p.id) ? ' · nupp puudub' : ''))); return { l, i, text: `${p.name} ${p.category} ${p.sku}`.toLocaleLowerCase('et') };
    });
    list.append(...rows.map((x) => x.l)); if (!rows.length) list.append(el('p', 'muted', 'Kõik tooted on selles rühmas olemas.'));
    find.addEventListener('input', () => { const q = find.value.trim().toLocaleLowerCase('et'); for (const x of rows) x.l.hidden = !x.text.includes(q); });
    const all = button('Märgi kõik nähtavad', 'link-btn', 'menu-pick-all', () => { for (const x of rows) if (!x.l.hidden && !x.i.checked) { x.i.checked = true; want.add(Number(x.i.value)); } says(); });
    says(); host.append(field(`Tooted rühma „${group.label}“`, find), list, add, all); return host;
  }

  /** Seldom needed, so folded: what the tills have, earlier versions, another place's menu. */
  function rest() {
    const det = el('details', 'menu-more'); det.id = 'menu-more'; det.open = more; det.addEventListener('toggle', () => { more = det.open; });
    const preview = el('ul'); preview.id = 'menu-published';
    for (const g of model.published?.layout.groups || []) {
      const li = el('li', null, g.label); for (const p of model.published.layout.placements.filter((x) => x.group_key === g.key)) li.append(el('span', null, ` · ${p.label}`)); preview.append(li);
    }
    const older = el('select'); older.id = 'menu-history'; choice(older, (model.history || []).map((x) => [x.revision, `Versioon ${x.revision} · ${when(x.published_at)}`]));
    const restore = button('Võta see versioon mustandiks', 'secondary-btn', 'menu-restore', async () => {
      if (busy || !older.value) return; const turn = epoch;
      try { const r = await call(path() + `/versions/${older.value}`); if (turn === epoch) { edit(r.data.layout); report('ok', 'Vana versioon on mustandis. Kassasse jõuab see avaldamisega.'); } }
      catch (e) { if (turn === epoch) report('error', errText(e)); }
    }); restore.disabled = !(model.history || []).length;
    const acks = el('ul'); acks.id = 'menu-device-acks'; showAcks(acks);
    const refresh = button('Värskenda', 'secondary-btn', 'menu-acks-refresh', async () => {
      const turn = epoch;
      try { const r = await call(path()); if (turn === epoch) { model.device_acks = r.data.device_acks; model.ackPublishedRevision = r.data.published?.revision ?? null; showAcks(acks); } }   // against the newest publication, not the one on the screen
      catch (e) { if (turn === epoch) report('error', errText(e)); }
    });
    det.append(el('summary', null, 'Versioonid, seadmed ja teise koha menüü'), el('h3', null, 'Mis on kassades praegu'), preview, el('h3', null, 'Seadmed, mis on menüü kätte saanud'), acks, refresh,
      field('Varasem versioon', older), restore, reusePanel());
    return det;
  }
  outlet.addEventListener('change',()=>{loc=Number(outlet.value); load();});
  async function render(body) {
    const turn=++epoch; model=null; busy=true; screen.replaceChildren(el('p','muted','Laadin…')); message.replaceChildren(); outlet.replaceChildren();
    body.replaceChildren(box); box.replaceChildren(header,note,field('Müügikoht',outlet),message,screen);
    try { const r=await call('/api/v1/admin/locations'); if(turn!==epoch)return; const rows=r.data.locations; choice(outlet,rows.map(x=>[x.id,x.name]),loc);
      if(!outlet.value && rows.length)outlet.value=String(rows[0].id); loc=Number(outlet.value); if(loc) await load(); else report('error','Müügikohta ei ole.'); }
    catch(e) {if(turn===epoch)report('error',errText(e));}
  }
  return {render};
}
