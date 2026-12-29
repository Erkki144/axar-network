// G2 #40 first slice. Layout only: prices, stock and product identity remain authoritative in the catalog.
import { when } from '../one/dates.mjs';
export function createMenuStudio({ call, el, stateBox, button, field, errText }) {
  const box = el('section', 'cat-box'); box.id = 'menu-studio';
  const header = el('div', 'section-label', 'Kassamenüü eraldi kuvamisrühmad');
  const note = el('p', 'muted', 'Siin saad ühe toote panna eri menüürühmadesse. Hind, ladu ja müügirühm ei muutu. Avaldatud versioon kuvatakse kassas ning jõuab seotud offline-kassasse allkirjastatud sünkroniseerimisega. Avaldamine ja seadme kinnitus on eraldi. Kinnitus näitab seadme salvestatud versiooni, mitte avatud ekraani ega ühenduse hetkeseisu.');
  const screen = el('div'); const message = el('div'); message.setAttribute('role', 'status');
  const outlet = el('select'); outlet.id = 'menu-outlet';
  const choice = (select, items, selected) => {
    select.replaceChildren(...items.map(([v, name]) => { const o=el('option',null,name); o.value=String(v); return o; }));
    if (selected !== undefined) select.value=String(selected);
  };
  let model = null, loc = null, busy = false, epoch = 0;
  function path() { return `/api/v1/catalog/menu/${loc}`; }
  function report(kind, text) { message.replaceChildren(stateBox(kind,text)); }
  async function load() {
    const turn=++epoch; busy=true; model=null; screen.replaceChildren(el('p','muted','Laadin…'));
    try { const r=await call(path()); if(turn!==epoch) return; model=r.data; model.ackPublishedRevision=model.published?.revision??null; draw(); }
    catch(e) { if(turn===epoch) report('error',errText(e)); }
    finally { if(turn===epoch) busy=false; }
  }
  // Each edit is a persisted draft, not a local-only form. An exact retry is safe.
  async function edit(layout, expected=model?.draft.version) {
    if (busy || !model) return; busy=true; const turn=epoch;
    try {
      const r=await call(path(),{method:'PUT',body:{expected_version:expected,layout}});
      if(turn!==epoch) return; model.draft=r.data; draw(); report('ok','Mustand salvestatud. Avaldatud menüü ei muutunud.');
    } catch(e) { if(turn===epoch) report('error',errText(e)); }
    finally { if(turn===epoch) busy=false; }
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
  function draw() {
    const d=model.draft, layout=d.layout;
    const status=el('p',null,`Mustand ${d.version} · ${model.published ? `avaldatud ${model.published.revision}` : 'veel avaldamata'}`); status.id='menu-version';
    const tree=el('ul','group-list'); tree.id='menu-tree';
    function branch(parent, host) {
      for(const g of layout.groups.filter(x=>(x.parent_key??null)===parent)) {
        const li=el('li'); li.dataset.menuGroup=g.key;
        li.append(el('strong',null,g.label),button('Muuda rühma','secondary-btn',null,()=>{
          const rename=el('input'); rename.value=g.label; rename.maxLength=100;
          const move=el('select'); choice(move,[['','— juurrühm —'],...layout.groups.filter(x=>x.key!==g.key).map(x=>[x.key,x.label])],g.parent_key||'');
          li.append(field('Rühma nimi',rename),field('Ülemrühm',move),button('Salvesta rühm','secondary-btn',null,()=>edit({...layout,groups:layout.groups.map(x=>x.key===g.key?{...x,label:rename.value,parent_key:move.value||null}:x)})));
          rename.focus();
        }));
        const placements=el('ul');
        for(const p of layout.placements.filter(x=>x.group_key===g.key)) {
          const row=el('li'); row.append(el('span',null,p.label));
          const product=model.products.find(x=>x.id===p.product_id);
          row.append(el('span','muted',product ? ` · ${product.name} (${product.sku})` : ' · pole praegu müüdav'));
          row.append(button('Muuda nimetust','secondary-btn',null,()=>{
            const change=el('input'); change.value=p.label; change.maxLength=100;
            const send=button('Salvesta','secondary-btn',null,()=>edit({...layout,placements:layout.placements.map(x=>x.key===p.key?{...x,label:change.value}:x)}));
            row.append(field('Nupu tekst',change),send); change.focus();
          }),button('Eemalda nupp','secondary-btn',null,()=>edit({...layout,placements:layout.placements.filter(x=>x.key!==p.key)})));
          placements.append(row);
        }
        li.append(placements);
        const children=el('ul'); branch(g.key,children); li.append(children);
        if(!layout.placements.some(x=>x.group_key===g.key) && !layout.groups.some(x=>x.parent_key===g.key))
          li.append(button('Eemalda tühi rühm','secondary-btn',null,()=>edit({...layout,groups:layout.groups.filter(x=>x.key!==g.key)})));
        host.append(li);
      }
    }
    branch(null,tree);
    const name=el('input'); name.id='menu-group-label'; name.maxLength=100;
    const parent=el('select'); parent.id='menu-parent'; choice(parent,[['','— juurrühm —'],...layout.groups.map(x=>[x.key,x.label])]);
    const group=el('select'); group.id='menu-placement-group'; choice(group,layout.groups.map(x=>[x.key,x.label]));
    const product=el('select'); product.id='menu-product'; choice(product,model.products.map(x=>[x.id,`${x.name} (${x.sku})`]));
    const label=el('input'); label.id='menu-label'; label.maxLength=100;
    function defaultLabel() { label.value=model.products.find(x=>x.id===Number(product.value))?.short_name || model.products.find(x=>x.id===Number(product.value))?.name || ''; }
    defaultLabel(); product.addEventListener('change',defaultLabel);
    const addGroup=button('Lisa menüürühm','secondary-btn','menu-add-group',()=>edit({...layout,groups:[...layout.groups,{key:crypto.randomUUID(),parent_key:parent.value||null,label:name.value}]}));
    const addProduct=button('Lisa toode rühma','secondary-btn','menu-add-product',()=>edit({...layout,placements:[...layout.placements,{key:crypto.randomUUID(),group_key:group.value,product_id:Number(product.value),label:label.value}]}));
    addProduct.disabled=!layout.groups.length||!model.products.length;
    const publish=button('Avalda see menüüversioon','primary-btn','menu-publish',async()=>{
      if(busy) return; busy=true; const turn=epoch;
      try {const r=await call(path()+'/publish',{method:'POST',body:{version:d.version}}); if(turn!==epoch)return;
        model.published=r.data; model.ackPublishedRevision=r.data.revision; model.history=[{revision:r.data.revision,published_at:r.data.published_at},...model.history.filter(x=>x.revision!==r.data.revision)].slice(0,30); draw(); report('ok',`Menüü konfiguratsioon ${r.data.revision} avaldatud.`);
      } catch(e) { if(turn===epoch)report('error',errText(e)); } finally { if(turn===epoch)busy=false; }
    });
    publish.disabled=!d.version||!layout.placements.length||model.published?.revision===d.version;
    const preview=el('ul'); preview.id='menu-published';
    for(const g of model.published?.layout.groups||[]) {
      const row=el('li',null,g.label); for(const p of model.published.layout.placements.filter(x=>x.group_key===g.key)) row.append(el('span',null,` · ${p.label}`)); preview.append(row);
    }
    const older=el('select'); older.id='menu-history'; choice(older,(model.history||[]).map(x=>[x.revision,`Versioon ${x.revision}`]));
    const restore=button('Taasta valitud versioon mustandiks','secondary-btn','menu-restore',async()=>{
      if(busy||!older.value)return; const turn=epoch, expected=model.draft.version; busy=true;
      try {const r=await call(path()+`/versions/${older.value}`); if(turn===epoch) {busy=false; await edit(r.data.layout,expected);}}
      catch(e) {if(turn===epoch)report('error',errText(e));} finally {if(turn===epoch)busy=false;}
    }); restore.disabled=!(model.history||[]).length;
    const acks=el('ul'); acks.id='menu-device-acks'; showAcks(acks);
    const refresh=button('Värskenda seadmekinnitusi','secondary-btn','menu-acks-refresh',async()=>{
      if(busy)return; busy=true; const turn=epoch;
      try {const r=await call(path()); if(turn===epoch) {
        model.device_acks=r.data.device_acks; model.ackPublishedRevision=r.data.published?.revision??null;
        // A concurrent publication may have advanced; compare against the
        // latest authoritative publication, not the stale displayed draft.
        showAcks(acks);
      }} catch(e){if(turn===epoch)report('error',errText(e));}
      finally {if(turn===epoch)busy=false;}
    });
    screen.replaceChildren(status,el('h3',null,'Seadmete viimati kinnitatud menüü'),acks,refresh,tree,field('Menüürühma nimi',name),field('Ülemrühm',parent),addGroup,
      field('Kuvamisrühm',group),field('Toode',product),field('Nupu tekst',label),addProduct,publish,el('h3',null,'Avaldatud konfiguratsioon'),preview,field('Varasem versioon',older),restore,reusePanel());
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
