// G2 #40 first slice. Layout only: prices, stock and product identity remain authoritative in the catalog.
export function createMenuStudio({ failBox, call, el, stateBox, button, field, errText }) {
  const box = el('section', 'cat-box'); box.id = 'menu-studio';
  const header = el('div', 'section-label', 'Kassamenüü');
  const note = el('p', 'muted', 'Sea kassa nupud nii, nagu müüa on mugav. Hind, ladu ja müügirühm ei muutu. Kassa näeb muudatusi pärast avaldamist.');
  const screen = el('div'); const message = el('div'); message.setAttribute('role', 'status');
  const outlet = el('select'); outlet.id = 'menu-outlet';
  const choice = (select, items, selected) => {
    select.replaceChildren(...items.map(([v, name]) => { const o=el('option',null,name); o.value=String(v); return o; }));
    if (selected !== undefined) select.value=String(selected);
  };
  let model = null, loc = null, busy = false, epoch = 0;
  let into = null, find_ = '';                     // the group products go to and what is looked for: kept from one press to the next
  let undo = [];                                   // the drafts of this visit, for „Võta tagasi“
  const unfolded = new Set();
  /** What is needed seldom stands folded under one line, and stays open once it was opened. */
  function fold(id, title, ...content) {
    const d=el('details','menu-fold'); d.id=id; d.open=unfolded.has(id); d.append(el('summary',null,title),...content);
    d.addEventListener('toggle',()=>{ d.open?unfolded.add(id):unfolded.delete(id); }); return d;
  }
  const onEnter=(input,go)=>input.addEventListener('keydown',ev=>{ if(ev.key==='Enter'){ev.preventDefault(); go.click();} });
  function path() { return `/api/v1/catalog/menu/${loc}`; }
  function report(kind, text) { message.replaceChildren(stateBox(kind,text)); }
  async function load() {
    const turn=++epoch; busy=true; model=null; screen.replaceChildren(el('p','muted','Laadin…'));
    try { const r=await call(path()); if(turn!==epoch) return; model=r.data; model.ackPublishedRevision=model.published?.revision??null; draw(); }
    catch(e) { if(turn===epoch) screen.replaceChildren(failBox(e,load)); }
    finally { if(turn===epoch) busy=false; }
  }
  // Each edit is a persisted draft, not a local-only form. An exact retry is safe.
  // ``focus``: the button that is pressed again and again (order) keeps the focus after the redraw.
  async function edit(layout, expected=model?.draft.version, focus=null, back=false) {
    if (busy || !model) return false; busy=true; const turn=epoch; const was=model.draft.layout;
    try {
      const r=await call(path(),{method:'PUT',body:{expected_version:expected,layout}});
      if(turn!==epoch) return false; model.draft=r.data; if(!back)undo=[...undo.slice(-29),was];
      const y=window.scrollY; screen.style.minHeight=`${screen.offsetHeight}px`; draw(); screen.style.minHeight=''; window.scrollTo(0,y);
      report('ok',back?'Viimane muudatus on tagasi võetud.':'Salvestatud. Kassas muutub alles siis, kui avaldad.');
      const again=focus&&screen.querySelector(`[data-focus="${focus}"]`); if(again)(again.disabled?again.parentElement.querySelector('button:not(:disabled)'):again)?.focus({preventScroll:true});
      return true;
    } catch(e) {
      if(turn===epoch&&e.status===409) {                       // somebody else arranges the same menu
        const typed=screen.querySelector('#menu-group-label')?.value||'';
        const look=button('Näita uut seisu','secondary-btn','menu-newer',async()=>{ undo=[]; message.replaceChildren(); await load(); const name=screen.querySelector('#menu-group-label'); if(name){name.value=typed; name.focus();} });
        message.replaceChildren(stateBox('error','Keegi teine muutis seda menüüd samal ajal. Sinu viimane muudatus jäi salvestamata.'),look);
        message.scrollIntoView({block:'center'});
      } else if(turn===epoch) report('error',errText(e));
    }
    finally { if(turn===epoch) busy=false; }
    return false;
  }
  function showAcks(host, current=model.ackPublishedRevision) {
    const rows=(model.device_acks||[]).map(d=>{
      const state=d.revoked?'Seade tühistatud':d.revision==null?'Kassa pole veel vastanud':
        d.revision===current?'Uusim menüü on kassas':'Kassas on veel vanem menüü';
      const row=el('li',null,`${d.name} · ${state}`);
      if(d.revision!=null) row.append(el('span','muted',` · v${d.revision} · kätte saadud ${new Date(d.received_at).toLocaleString('et-EE')}`));
      return row;
    });
    host.replaceChildren(el('li','muted',current==null?'Menüüd pole veel avaldatud':`Viimati avaldatud: ${current}`),...(rows.length?rows:[el('li','muted','Kassaseadmeid pole veel seotud.')]));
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
      `Aluseks on: ${Array.from(outlet.options).find(o=>Number(o.value)===basis.location_id)?.textContent||'Müügikoht'} · v${basis.revision}`:
      'See menüü ei toetu teise koha menüüle.');
    function modes() {
      const current=mode.value||'copy';
      const options=[['copy','Kopeeri siia, edasi elab omaette'],['link','Võta aluseks, uuendusi saab hiljem juurde tuua']];
      if(basis&&Number(source.value)===basis.location_id)options.push(['rebase','Too aluse uuendused, siinsed muudatused jäävad']);
      choice(mode,options,options.some(x=>x[0]===current)?current:'copy');
    }
    modes();
    const result=el('div'); result.id='menu-reuse-preview';
    let generation=0, plan=null;
    const inspect=button('Näita, mis muutub','secondary-btn','menu-reuse-inspect',async()=>{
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
          for(const p of layout.placements.filter(x=>x.group_key===g.key))children.append(el('li',null,nameOf(p)));
          branch(g.key,children); row.append(children); target.append(row);
        }
      }
      branch(null,tree);
      if(!layout.groups.length)tree.append(el('li','muted','Tühi menüü'));
      return tree;
    }
    /** The button's words, and the product's own name when it is another. */
    function nameOf(b) {
      const name=(plan?.offers.find(o=>o.product_id===b.product_id)||model.products.find(x=>x.id===b.product_id))?.name;
      return name&&name!==b.label?`${b.label} · ${name}`:b.label;
    }
    function showPlan() {
      const p=plan, statuses={available:'Müügil',sold_out:'Otsas',no_offer:'Hind puudub',
        inactive:'Ei müüda',hidden:'Kassas peidetud',missing:'Toode puudub'};
      const currencies=new Intl.NumberFormat('et-EE',{style:'currency',currency:'EUR'});
      const offers=el('ul'); offers.id='menu-reuse-offers';
      for(const row of p.offers)offers.append(el('li',null,`${row.name||'Toode #'+row.product_id} · ${statuses[row.status]}`+
        (row.price_cents==null?(row.open_price?' · vabahind':''):` · ${row.variants?'alates ':''}${currencies.format(row.price_cents/100)}`)));
      const apply=button(p.mode==='rebase'?'Too uuendused mustandisse':'Asenda siinne mustand','secondary-btn','menu-reuse-apply',async()=>{
        if(busy||plan!==p)return;
        const turn=epoch, target=loc; busy=true; apply.disabled=true;
        try {
          await call(path()+'/reuse',{method:'POST',body:{source_location_id:p.source_location_id,
            source_revision:p.source_revision,mode:p.mode,expected_version:p.target.version,preview_hash:p.preview_hash}});
          if(turn===epoch&&target===loc) {
            await load();
            if(target===loc)report('ok','Salvestatud. Kassas muutub alles siis, kui avaldad.');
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
      result.replaceChildren(el('h4',null,`Siinne mustand praegu`),treePreview(p.target.layout),
        el('h4',null,`Uus menüü (${p.source_revision})`),treePreview(p.source.layout));
      if(p.mode==='rebase'){
        result.append(el('h4',null,'Nii jääks menüü pärast'),
          p.candidate?treePreview(p.candidate):el('p','muted','Sama asja on muudetud mõlemas menüüs. Tee need enne ühesuguseks.'),conflictList);
      }
      result.append(el('h4',null,'Hinnad selles kohas'),offers,
        el('p','muted',p.mode==='rebase'?
          'Siinsed muudatused jäävad alles. Kassas ei muutu midagi enne, kui avaldad.':
          'Kogu siinne mustand asendatakse. Kassas ei muutu midagi enne, kui avaldad.'),
        el('p','muted',p.can_apply?'Tootele, millel siin hinda pole, pane hind enne avaldamist.':'Mõni toode on peidetud või müügist väljas, või on menüüdes vastuolu. Paranda see enne.'),apply);
    }
    host.append(field('Millise koha menüü',source),
      baseline,field('Versioon',version),field('Kuidas kasutada',mode),inspect,result);
    return host;
  }
  // ---------------------------------------------------------------- order: the arrays are the order on the till
  /** The next one before or after ``row`` that stands beside it, or null at the end. */
  function beside(list, row, same, step) {
    const near=list.filter(same); const other=near[near.indexOf(row)+step]; return other||null;
  }
  function swapped(list, a, b) { return list.map(x=>x===a?b:x===b?a:x); }
  function orderButtons(kind, row, list, same, name) {
    const box=el('span','menu-order');
    for(const [step,sign,words] of [[-1,'▲','ettepoole'],[1,'▼','tahapoole']]) {
      const other=beside(list,row,same,step); const id=`${row.key}:${step}`;
      const b=button(sign,'secondary-btn',null,()=>edit({...model.draft.layout,[kind]:swapped(list,row,other)},undefined,id));
      b.setAttribute('aria-label',`${name}: ${words}`); b.dataset.focus=id; b.disabled=!other; box.append(b);
    }
    return box;
  }
  // With a mouse the same is done by dragging: a button onto a button (before it) or onto a group (last in it),
  // a group onto a group (before it, beside it). Fingers and the keyboard use the arrows and „Muuda rühma“.
  let dragged=null;
  function draggable(node, what) {
    node.draggable=true;
    node.addEventListener('dragstart',(ev)=>{ev.stopPropagation(); dragged=what; ev.dataTransfer.effectAllowed='move'; ev.dataTransfer.setData('text/plain',what.row.label);});
    node.addEventListener('dragend',()=>{dragged=null; for(const x of screen.querySelectorAll('.menu-drop'))x.classList.remove('menu-drop');});
  }
  function dropTarget(node, plan) {
    node.addEventListener('dragover',(ev)=>{ if(!dragged||!plan(dragged))return; ev.preventDefault(); ev.stopPropagation(); node.classList.add('menu-drop'); });
    node.addEventListener('dragleave',()=>node.classList.remove('menu-drop'));
    node.addEventListener('drop',(ev)=>{ const next=dragged&&plan(dragged); if(!next)return; ev.preventDefault(); ev.stopPropagation(); dragged=null; edit(next); });
  }
  function placeBefore(layout, row, group, before) {
    if(row===before||layout.placements.some(x=>x!==row&&x.group_key===group&&x.product_id===row.product_id))return null;   // once in a group
    const rest=layout.placements.filter(x=>x!==row); const at=before?rest.indexOf(before):rest.length;
    return {...layout,placements:[...rest.slice(0,at),{...row,group_key:group},...rest.slice(at)]};
  }
  function groupBefore(layout, row, before) {
    for(let g=before;g;g=layout.groups.find(x=>x.key===g.parent_key))if(g===row)return null;      // never into itself
    const rest=layout.groups.filter(x=>x!==row); const at=rest.indexOf(before);
    return {...layout,groups:[...rest.slice(0,at),{...row,parent_key:before.parent_key??null},...rest.slice(at)]};
  }

  /** Many products at once: found by name, number or group, ticked, added in this order. */
  function manyPanel(layout, group) {
    const host=el('section'); host.id='menu-many';
    const find=el('input'); find.id='menu-find'; find.type='search'; find.placeholder='nimi, kood või müügirühm'; find.value=find_;
    const whereTo=el('p','muted'); const say=()=>{whereTo.textContent=`Tooted lähevad rühma „${group.selectedOptions[0]?.text||''}“.`;};
    const list=el('div','menu-pick'); list.id='menu-pick'; const picked=new Set();
    const add=button('Lisa valitud','primary-btn','menu-add-many',()=>{
      const rows=model.products.filter(p=>picked.has(p.id)).map(p=>({key:crypto.randomUUID(),group_key:group.value,product_id:p.id,label:(p.short_name||p.name).slice(0,100)}));
      if(rows.length)edit({...layout,placements:[...layout.placements,...rows]}).then(ok=>{if(ok)screen.querySelector('#menu-find')?.focus({preventScroll:true});});
    });
    const count=()=>{add.textContent=picked.size?`Lisa valitud (${picked.size})`:'Lisa valitud'; add.disabled=!picked.size;};
    function show() {
      const q=find.value.trim().toLocaleLowerCase('et');
      const there=new Set(layout.placements.filter(x=>x.group_key===group.value).map(x=>x.product_id));
      const found=model.products.filter(p=>p.variant_of_id==null&&!there.has(p.id)&&`${p.name} ${p.sku} ${p.category||''}`.toLocaleLowerCase('et').includes(q));
      list.replaceChildren(...found.slice(0,200).map(p=>{
        const l=el('label','cat-check'); const c=el('input'); c.type='checkbox'; c.checked=picked.has(p.id); c.value=String(p.id);
        c.addEventListener('change',()=>{c.checked?picked.add(p.id):picked.delete(p.id); count();});
        l.append(c,el('span',null,`${p.name} · ${p.category||'rühmata'}`)); return l;
      }));
      if(!found.length)list.append(el('p','muted',q?'Ei leitud.':'Kõik tooted on selles rühmas olemas.'));
      if(found.length>200)list.append(el('p','muted',`Näitan 200 / ${found.length}. Täpsusta otsingut.`));
    }
    find.addEventListener('input',()=>{find_=find.value; show();}); group.addEventListener('change',()=>{picked.clear(); count(); show(); say();});
    show(); count(); say();
    host.append(el('h3',null,'Lisa mitu toodet korraga'),whereTo,field('Otsi tooteid',find),list,add);
    return host;
  }
  /** A first draft from the sales groups the products already have: nobody builds a menu from nothing. */
  function fromGroups() {
    const groups=new Map(); const placements=[];
    for(const p of model.products.filter(x=>x.variant_of_id==null)) {
      const label=(p.category||'').trim()||'Muud'; const id=label.toLocaleLowerCase('et');
      if(!groups.has(id))groups.set(id,{key:crypto.randomUUID(),parent_key:null,label:label.slice(0,100)});
      placements.push({key:crypto.randomUUID(),group_key:groups.get(id).key,product_id:p.id,label:(p.short_name||p.name).slice(0,100)});
    }
    return {groups:[...groups.values()],placements};
  }
  function draw() {
    const d=model.draft, layout=d.layout;
    const status=el('p',null,`Mustand ${d.version} · ${model.published ? `avaldatud ${model.published.revision}` : 'veel avaldamata'}`); status.id='menu-version';
    const live=!!model.published&&JSON.stringify(model.published.layout)===JSON.stringify(layout);
    status.append(el('strong',`menu-state ${live?'live':'waiting'}`,live?' · kassas on see menüü':model.published?' · muudatused on avaldamata':''));
    const back=button('Võta tagasi','secondary-btn','menu-undo',async()=>{ const last=undo[undo.length-1]; if(!last)return; undo=undo.slice(0,-1); if(!await edit(last,undefined,null,true))undo=[...undo,last]; });
    back.disabled=!undo.length; back.title='Võtab viimase mustandi muudatuse tagasi';
    const tree=el('ul','group-list'); tree.id='menu-tree';
    function branch(parent, host) {
      for(const g of layout.groups.filter(x=>(x.parent_key??null)===parent)) {
        const li=el('li','menu-group'); li.dataset.menuGroup=g.key; draggable(li,{kind:'group',row:g});
        dropTarget(li,(d)=>d.kind==='group'?groupBefore(layout,d.row,g):placeBefore(layout,d.row,g.key,null));
        li.append(el('strong',null,g.label),orderButtons('groups',g,layout.groups,x=>(x.parent_key??null)===(g.parent_key??null),`Rühm ${g.label}`),button('Muuda rühma','secondary-btn',null,()=>{
          const shown=li.querySelector(':scope > .menu-edit'); if(shown){shown.remove(); return;}
          const rename=el('input'); rename.value=g.label; rename.maxLength=100;
          const move=el('select'); choice(move,[['','— ülemrühma pole —'],...layout.groups.filter(x=>x.key!==g.key).map(x=>[x.key,x.label])],g.parent_key||'');
          const save=button('Salvesta rühm','secondary-btn',null,()=>edit({...layout,groups:layout.groups.map(x=>x.key===g.key?{...x,label:rename.value,parent_key:move.value||null}:x)}));
          const form=el('div','menu-edit'); form.append(field('Rühma nimi',rename),field('Ülemrühm',move),save); li.querySelector(':scope > ul').before(form);
          onEnter(rename,save); rename.focus(); rename.select();
        }));
        const placements=el('ul');
        for(const p of layout.placements.filter(x=>x.group_key===g.key)) {
          const row=el('li','menu-tile'); row.dataset.menuPlacement=p.key; draggable(row,{kind:'placement',row:p});
          dropTarget(row,(d)=>d.kind==='placement'?placeBefore(layout,d.row,g.key,p):null);
          row.append(orderButtons('placements',p,layout.placements,x=>x.group_key===g.key,`Nupp ${p.label}`),el('span',null,p.label));
          const product=model.products.find(x=>x.id===p.product_id);
          row.append(el('span','muted',product ? (product.name===p.label ? ` · ${product.sku}` : ` · ${product.name} (${product.sku})`) : ' · praegu ei müüda'));
          row.append(button('Muuda nimetust','secondary-btn',null,()=>{
            const shown=row.querySelector('.menu-edit'); if(shown){shown.remove(); return;}
            const change=el('input'); change.value=p.label; change.maxLength=100;
            const send=button('Salvesta','secondary-btn',null,()=>edit({...layout,placements:layout.placements.map(x=>x.key===p.key?{...x,label:change.value}:x)}));
            const form=el('div','menu-edit'); form.append(field('Nupu tekst',change),send); row.append(form); onEnter(change,send); change.focus(); change.select();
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
    const start=[];
    if(!layout.groups.length&&model.products.length)start.push(el('p','muted','Menüü on tühi. Võta alguseks müügirühmad ja muuda neid siis nii, nagu kassas mugav on.'),
      button('Koosta menüü müügirühmadest','primary-btn','menu-from-groups',()=>edit(fromGroups())));
    const name=el('input'); name.id='menu-group-label'; name.maxLength=100;
    const parent=el('select'); parent.id='menu-parent'; choice(parent,[['','— ülemrühma pole —'],...layout.groups.map(x=>[x.key,x.label])]);
    const group=el('select'); group.id='menu-placement-group'; choice(group,layout.groups.map(x=>[x.key,x.label]));
    if(layout.groups.some(x=>x.key===into))group.value=into; group.addEventListener('change',()=>{into=group.value;});
    const product=el('select'); product.id='menu-product'; choice(product,model.products.map(x=>[x.id,`${x.name} (${x.sku})`]));
    const label=el('input'); label.id='menu-label'; label.maxLength=100;
    function defaultLabel() { label.value=model.products.find(x=>x.id===Number(product.value))?.short_name || model.products.find(x=>x.id===Number(product.value))?.name || ''; }
    defaultLabel(); product.addEventListener('change',defaultLabel);
    const addGroup=button('Lisa rühm','secondary-btn','menu-add-group',async()=>{
      const key=crypto.randomUUID(); const before=into; into=key;       // the next products go to the group just made
      if(await edit({...layout,groups:[...layout.groups,{key,parent_key:parent.value||null,label:name.value}]}))screen.querySelector('#menu-group-label')?.focus({preventScroll:true}); else into=before;
    });
    onEnter(name,addGroup);
    const addProduct=button('Lisa toode','secondary-btn','menu-add-product',()=>edit({...layout,placements:[...layout.placements,{key:crypto.randomUUID(),group_key:group.value,product_id:Number(product.value),label:label.value}]}));
    addProduct.disabled=!layout.groups.length||!model.products.length; onEnter(label,addProduct);
    const publish=button('Avalda kassasse','primary-btn','menu-publish',async()=>{
      if(busy) return; busy=true; const turn=epoch;
      try {const r=await call(path()+'/publish',{method:'POST',body:{version:d.version}}); if(turn!==epoch)return;
        model.published=r.data; model.ackPublishedRevision=r.data.revision; undo=[]; model.history=[{revision:r.data.revision,published_at:r.data.published_at},...model.history.filter(x=>x.revision!==r.data.revision)].slice(0,30); draw(); report('ok',`Avaldatud. Kassad saavad uue menüü kohe, võrguta kassa siis, kui ühendus on tagasi.`);
      } catch(e) { if(turn===epoch)report('error',errText(e)); } finally { if(turn===epoch)busy=false; }
    });
    publish.disabled=!d.version||!layout.placements.length||model.published?.revision===d.version;
    const preview=el('ul'); preview.id='menu-published';
    for(const g of model.published?.layout.groups||[]) {
      const row=el('li',null,g.label); for(const p of model.published.layout.placements.filter(x=>x.group_key===g.key)) row.append(el('span',null,` · ${p.label}`)); preview.append(row);
    }
    const older=el('select'); older.id='menu-history'; choice(older,(model.history||[]).map(x=>[x.revision,`${x.revision} · ${new Date(x.published_at).toLocaleString('et-EE')}`]));
    const restore=button('Võta see versioon uuesti ette','secondary-btn','menu-restore',async()=>{
      if(busy||!older.value)return; const turn=epoch, expected=model.draft.version; busy=true;
      try {const r=await call(path()+`/versions/${older.value}`); if(turn===epoch) {busy=false; await edit(r.data.layout,expected);}}
      catch(e) {if(turn===epoch)report('error',errText(e));} finally {if(turn===epoch)busy=false;}
    }); restore.disabled=!(model.history||[]).length;
    const acks=el('ul'); acks.id='menu-device-acks'; showAcks(acks);
    const refresh=button('Värskenda','secondary-btn','menu-acks-refresh',async()=>{
      if(busy)return; busy=true; const turn=epoch;
      try {const r=await call(path()); if(turn===epoch) {
        model.device_acks=r.data.device_acks; model.ackPublishedRevision=r.data.published?.revision??null;
        // A concurrent publication may have advanced; compare against the
        // latest authoritative publication, not the stale displayed draft.
        showAcks(acks);
      }} catch(e){if(turn===epoch)report('error',errText(e));}
      finally {if(turn===epoch)busy=false;}
    });
    // What is done every day comes first: the menu, adding to it, publishing. Versions, devices and copying stand below.
    const top=el('div','menu-top'); const acts=el('div','menu-top-acts'); acts.append(back,publish); top.append(status,acts);
    const group1=el('div','cat-form'); group1.append(field('Rühma nimi',name),field('Ülemrühm',parent),addGroup);
    const single=el('div','cat-form'); single.append(field('Rühm',group),field('Toode',product),field('Nupu tekst',label),addProduct);
    screen.replaceChildren(top,...start,
      ...(layout.groups.length?[el('p','muted','Järjekord on sama mis kassas. Muuda seda nooltega või lohista hiirega: nupp teise nupu ette või teise rühma, rühm teise rühma ette.')]:[]),
      tree,el('h3',null,'Lisa rühm'),group1,el('h3',null,'Lisa toode'),single,
      ...(layout.groups.length&&model.products.length?[manyPanel(layout,group)]:[]),
      fold('menu-fold-published','Avaldatud menüü ja varasemad versioonid',preview,field('Varasem versioon',older),restore),
      fold('menu-fold-devices','Milline menüü on kassades',acks,refresh),
      fold('menu-fold-reuse','Kasuta teise müügikoha menüüd',reusePanel()));
  }
  outlet.addEventListener('change',()=>{loc=Number(outlet.value); undo=[]; into=null; load();});
  async function render(body) {
    undo=[]; const turn=++epoch; model=null; busy=true; screen.replaceChildren(el('p','muted','Laadin…')); message.replaceChildren(); outlet.replaceChildren();
    body.replaceChildren(box); box.replaceChildren(header,note,field('Müügikoht',outlet),message,screen);
    try { const r=await call('/api/v1/admin/locations'); if(turn!==epoch)return; const rows=r.data.locations; choice(outlet,rows.map(x=>[x.id,x.name]),loc);
      if(!outlet.value && rows.length)outlet.value=String(rows[0].id); loc=Number(outlet.value); if(loc) await load(); else report('error','Müügikohta ei ole.'); }
    catch(e) {if(turn===epoch)screen.replaceChildren(failBox(e,()=>render(body)));}
  }
  return {render};
}
