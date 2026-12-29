import { officeLabel } from './office-navigation.mjs';
// C1 — internal menu estimate and immutable draft revisions; never a booking or financial/stock write.
import { centsToInput, formatEuro, parseEuroInput } from '../one/format.mjs';

const COSTS = [['labour', 'Tööjõukulu'], ['transport', 'Transport'], ['rental', 'Rent ja inventar'],
  ['packaging', 'Pakendid'], ['other', 'Muud kulud'], ['overhead', 'Üldkulud']];
const UNITS = { pcs: 'tk', kg: 'kg', l: 'l' };
/** Format approved integer micro-units/basis points without losing a decimal digit. */
export function displayScaledInteger(value, digits) {
  if (!Number.isSafeInteger(value) || !Number.isInteger(digits) || digits<0 || digits>6) return '—';
  const n=BigInt(value), abs=n<0n?-n:n, scale=10n**BigInt(digits);
  const fraction=(abs%scale).toString().padStart(digits,'0').replace(/0+$/,'');
  return (n<0n?'−':'')+(abs/scale).toLocaleString('et-EE')+(fraction?','+fraction:'');
}
const qty = (micro, unit) => `${displayScaledInteger(micro,6)} ${UNITS[unit] || unit}`;

export function createCateringOffice({ call, el, stateBox, button, field, errText }) {
  async function render(body) {
    body.replaceChildren(el('div', 'section-label', officeLabel('catering')), el('p', 'muted', 'Laadin tooteid ja ladusid…'));
    let offers, warehouses, meta, drafts;
    try {
      const [o,w,m,d] = await Promise.all([call('/api/v1/inventory/offers'), call('/api/v1/inventory/warehouses'), call('/api/v1/inventory/catering/meta'),call('/api/v1/inventory/catering/drafts')]);
      offers = o.data; warehouses = w.data.filter(x => x.can_receive); meta=m.data; drafts=d.data;
    } catch (e) {
      if (body.isConnected) body.replaceChildren(stateBox('error', errText(e)),
        button('Proovi uuesti', 'secondary-btn', 'catering-retry', () => render(body)));
      return;
    }
    if (!body.isConnected) return;
    const box = el('div', 'catering-workspace'); box.id = 'catering';
    const rows = [], costInputs = new Map(), result = el('div', 'catering-result'); result.id = 'catering-result';
    const msg = el('div'); msg.setAttribute('role','status');
    let revision = 0, pending = false, draftId=null, draftRevision=0, estimateData=null, pendingSave=null, dirty=false;
    const draftStatus=el('div','muted');draftStatus.id='catering-draft-status';
    const work=el('div','catering-workspace');
    const library=el('div','catering-grid');
    const draftMsg=el('div');draftMsg.setAttribute('role','status');
    let save, calculate;
    let historyGeneration=0;
    const historyPanel=el('section','catering-workspace');historyPanel.id='catering-history';historyPanel.hidden=true;historyPanel.setAttribute('aria-labelledby','catering-history-heading');
    const historyList=el('div','catering-grid');historyList.id='catering-history-list';
    const historyResult=el('div','catering-result');historyResult.id='catering-history-result';
    const historyMsg=el('p','muted');historyMsg.setAttribute('role','status');
    let historyOpen;
    function closeHistory(){historyGeneration++;historyPanel.hidden=true;historyList.replaceChildren();historyResult.replaceChildren();historyMsg.textContent='';}
    const invalidate = () => {
      revision++;dirty=true;estimateData=null;draftMsg.dataset.confirm='';if(save)save.disabled=true;
      result.replaceChildren(stateBox('empty', 'Arvuta menüü, et näha uuendatud ülevaadet.'));
    };
    const input = (id, value, type='text') => { const i = el('input'); i.id=id; i.type=type; i.value=value; return i; };
    const select = (id, values) => {
      const s = el('select'); s.id = id;
      for (const [v,t] of values) { const opt = el('option',null,t); opt.value=v; s.append(opt); }
      return s;
    };
    const watch = (node) => { node.addEventListener('input',invalidate); node.addEventListener('change',invalidate); return node; };
    const title = input('catering-title',''); title.maxLength=160;title.placeholder='Sündmuse nimi';
    title.addEventListener('input',()=>{dirty=true;draftMsg.dataset.confirm=''; if(save)save.disabled=!estimateData||!title.value.trim();});
    const guests = watch(input('catering-guests','80','number')); guests.min='1'; guests.max='10000';
    const day = watch(input('catering-day',meta.today,'date'));day.min=meta.today;
    const warehouse = watch(select('catering-warehouse', warehouses.map(w=>[w.id,w.name+' · '+w.code])));
    const menu = el('div','catering-lines'); menu.id='catering-lines';
    const search = input('catering-search',''); search.placeholder='Otsi toodet nimetuse või koodi järgi';
    const matches = el('div','catering-matches'); matches.id='catering-matches';
    function totalRows() {
      const filtered = offers.filter(p => (p.name+' '+p.sku).toLocaleLowerCase('et-EE').includes(search.value.trim().toLocaleLowerCase('et-EE')));
      matches.replaceChildren();
      for (const p of filtered.slice(0,40)) {
        const b=button(p.name+' · '+p.sku,'secondary-btn',null,()=>addLine(p));
        b.dataset.productId=p.id; matches.append(b);
      }
      if (!filtered.length) matches.append(el('p','muted','Toodet ei leitud.'));
      if (filtered.length>40) matches.append(el('p','muted',`${filtered.length} vastet. Täpsusta otsingut.`));
    }
    function addLine(p, saved=null) {
      if (rows.length >= 100) { msg.textContent='Ühes menüüs kuni 100 rida.'; return; }
      const row = el('div','catering-line');
      const count = watch(input(null,'1','number')); count.min='1'; count.max='10000';
      const basis = watch(select(null,[['per_guest','inimese kohta'],['fixed','kokku']]));
      const price = watch(input(null,'')); price.inputMode='decimal';price.placeholder='Hinnakirjast';
      if(saved){count.value=String(saved.count);basis.value=saved.basis;price.value=saved.proposed_unit_gross_cents==null?'':centsToInput(saved.proposed_unit_gross_cents);}
      const model={p,count,basis,price,row}; rows.push(model);
      row.append(el('strong',null,p.name),field('Kogus',count),field('Arvestus',basis),
        field('Pakutav ühikuhind KM-ga',price),button('Eemalda','secondary-btn',null,()=>{
          rows.splice(rows.indexOf(model),1);row.remove();invalidate();
        }));
      menu.append(row); invalidate();
    }
    search.addEventListener('input',totalRows);totalRows();
    const settings = el('div','catering-grid');
    settings.append(field('Sündmuse nimi',title),field('Sündmuse kuupäev',day),field('Külalisi',guests),field('Tootmise / kasumi lähteladu',warehouse));
    const costs = el('div','catering-grid');
    for (const [k,label] of COSTS) {
      const i=watch(input('catering-cost-'+k,'')); i.inputMode='decimal'; i.placeholder='Teadmata';
      costInputs.set(k,i); costs.append(field(label+' (€ KM-ta)',i));
    }
    const zero=button('Märgi täitmata kulud teadlikult nulliks','secondary-btn','catering-zero-costs',()=>{
      for (const i of costInputs.values()) if (!i.value.trim()) i.value='0';invalidate();
    });
    function buildRequest() {
      const integer = (i) => /^\d+$/.test(i.value) && Number.isSafeInteger(Number(i.value)) && Number(i.value)>0 && Number(i.value)<=10000 ? Number(i.value) : null;
      const guestCount=integer(guests);
      if (!guestCount || !warehouse.value || !day.value || !rows.length) throw Error('Vali kuupäev, ladu, külaliste arv ja vähemalt üks menüürida.');
      const lines=rows.map(({p,count,basis,price})=>{
        const n=integer(count),c=price.value.trim()?parseEuroInput(price.value):null;
        if(!n || (price.value.trim() && (c===null||c>100000000)))throw Error(p.name+': kontrolli kogust ja hinda.');
        return {product_id:p.id,count:n,basis:basis.value,proposed_unit_gross_cents:c};
      });
      const costs={};
      for(const [k,i] of costInputs) {
        const value=i.value.trim()?parseEuroInput(i.value):null;
        if(i.value.trim()&&(value===null||value>100000000))throw Error('Kontrolli kulude summasid.');
        costs[k]=value;
      }
      return {warehouse_id:Number(warehouse.value),event_date:day.value,guests:guestCount,lines,costs};
    }
    calculate=button('Arvuta menüü','primary-btn','catering-calculate',async()=>{
      if(pending)return;
      msg.textContent='';
      let request;
      try{request=buildRequest();}catch(e){msg.textContent=e.message;return;}
      const version=revision;pending=true;estimateData=null;save.disabled=true;calculate.disabled=true;
      result.replaceChildren(el('p','muted','Arvutan…'));
      try{
        const {data}=await call('/api/v1/inventory/catering/preview',{method:'POST',body:request});
        if(body.isConnected&&revision===version){estimateData=data;showResult(data);save.disabled=!title.value.trim();}
      }catch(e){if(body.isConnected&&revision===version)result.replaceChildren(stateBox('error',e.code==='variant_required'?'Vali konkreetne tootevariant otsingust.':errText(e)));}
      finally{pending=false;calculate.disabled=false;}
    });
    const draftSelect=select('catering-draft-select',[]);
    const query=input('catering-draft-search','');query.placeholder='Otsi salvestatud sündmust';
    function draftOptions(data,wanted=draftId) {
      draftSelect.replaceChildren();
      for(const [v,t] of [['','Vali salvestatud mustand'],...data.map(d=>[d.draft_id,`${d.title} · ${d.event_date} · v${d.revision}`])]){
        const opt=el('option',null,t);opt.value=v;draftSelect.append(opt);
      }
      draftSelect.value=wanted||'';
    }
    draftOptions(drafts);
    draftSelect.addEventListener('change',()=>{draftMsg.dataset.confirm='';});
    async function refreshList() {
      const {data}=await call('/api/v1/inventory/catering/drafts?q='+encodeURIComponent(query.value.trim()));
      if(body.isConnected)draftOptions(data);
    }
    const searchDraft=button('Otsi','secondary-btn','catering-draft-find',async()=>{
      try{await refreshList();draftMsg.textContent='';}catch(e){draftMsg.textContent=errText(e);}
    });
    function clearRows(){rows.splice(0);menu.replaceChildren();}
    function setIdentity(id,version,name){
      closeHistory();draftId=id;draftRevision=version;title.value=name;warehouse.disabled=!!id;
      if(historyOpen)historyOpen.disabled=!id;
      draftStatus.textContent=id?`Salvestatud mustand · v${version} · arvutused ei ole kliendi kinnitus`:'Uus sisemine mustand';
    }
    function canDiscard(action){
      if(!dirty&&!pending&&!pendingSave)return true;
      if(pending||pendingSave){draftMsg.textContent='Oota või lõpeta salvestamise kordus enne teise mustandi avamist.';return false;}
      // Make loss of edits explicit with a contextual second press, not automatic navigation.
      if(draftMsg.dataset.confirm===action) {draftMsg.dataset.confirm='';return true;}
      draftMsg.textContent='Salvestamata muudatused kaovad. Kinnitamiseks vajuta sama nuppu uuesti.';
      draftMsg.dataset.confirm=action;return false;
    }
    const open=button('Ava valitud','secondary-btn','catering-draft-open',async()=>{
      const target=draftSelect.value;
      if(!target||!canDiscard('open:'+target))return;
      closeHistory();pending=true;lockSaving(true);save.disabled=true;
      try{
        const {data:d}=await call('/api/v1/inventory/catering/drafts/'+encodeURIComponent(target));
        if(!body.isConnected)return;
        clearRows();setIdentity(d.draft_id,d.revision,d.title);
        warehouse.value=String(d.warehouse_id);guests.value=String(d.request.guests);day.value=d.event_date;
        for(const [k,i] of costInputs){const n=d.request.costs[k];i.value=n==null?'':centsToInput(n);}
        for(const l of d.request.lines){
          const p=offers.find(x=>x.id===l.product_id)||{id:l.product_id,name:d.estimate.menu.find(x=>x.product_id===l.product_id)?.name||'Toode pole hetkel valitav'};
          addLine(p,l);
        }
        dirty=false;estimateData=null;save.disabled=true;showResult(d.estimate);
        result.prepend(stateBox('empty',`Salvestatud ajalooline hinnang v${d.revision}. Uue versiooni jaoks arvuta uuesti.`));
        draftMsg.textContent='';draftMsg.dataset.confirm='';
      }catch(e){draftMsg.textContent=errText(e);}
      finally{pending=false;lockSaving(false);save.disabled=!estimateData||!title.value.trim();}
    });
    const newDraft=button('Uus mustand','secondary-btn','catering-draft-new',()=>{
      if(!canDiscard('new'))return;
      clearRows();setIdentity(null,0,'');guests.value='80';day.value=meta.today;
      if(warehouses.length)warehouse.value=String(warehouses[0].id);
      for(const i of costInputs.values())i.value='';
      invalidate();dirty=false;draftSelect.value='';draftMsg.textContent='';draftMsg.dataset.confirm='';
    });
    function lockSaving(locked){work.inert=locked;library.inert=locked;}
    save=button('Salvesta mustand','primary-btn','catering-draft-save',async()=>{
      if(pending)return;
      if(!pendingSave){
        if(!estimateData||!title.value.trim()){msg.textContent='Sisesta sündmuse nimi ja arvuta menüü.';return;}
        let req;
        try{req=buildRequest();}catch(e){msg.textContent=e.message;return;}
        pendingSave={draft_id:draftId,expected_revision:draftRevision,request_key:crypto.randomUUID(),
                     title:title.value,preview:req,estimate_hash:estimateData.estimate_hash};
      }
      pending=true;save.disabled=true;lockSaving(true);
      try{
        const {data:d}=await call('/api/v1/inventory/catering/drafts',{method:'POST',body:pendingSave});
        if(!body.isConnected)return;
        setIdentity(d.draft_id,d.revision,d.title);pendingSave=null;dirty=false;estimateData=null;
        showResult(d.estimate);result.prepend(stateBox('ok',`Sisemine mustand v${d.revision} salvestatud.`));
        msg.textContent='';save.textContent='Salvesta mustand';lockSaving(false);
        try{await refreshList();}catch(e){draftMsg.textContent='Mustand salvestatud; loendi värskendamine ebaõnnestus.';}
      }catch(e){
        if(!body.isConnected)return;
        if(!e.status||e.status>=500){
          msg.textContent='Salvestuse vastus jäi saamata. Proovi sama salvestust uuesti.';
          save.textContent='Proovi salvestamist uuesti';save.disabled=false;
        }else{
          pendingSave=null;lockSaving(false);msg.textContent=errText(e);
          if(e.status===409){invalidate();save.disabled=true;msg.textContent='Mustand või arvutus muutus. Ava kehtiv mustand või arvuta uuesti.';}
          else save.disabled=!estimateData;
        }
      }finally{pending=false;}
    });save.disabled=true;
    // Exact saved versions are independent of the editor. A slow read for a closed or
    // switched event cannot replace the current event or its unsaved result.
    const historyNumber=input('catering-history-revision','1','number');historyNumber.min='1';historyNumber.step='1';
    const historyClose=button('Sulge ajalugu','secondary-btn','catering-history-close',()=>{closeHistory();historyOpen.focus();});
    const historyLoad=button('Vaata versiooni','secondary-btn','catering-history-load',()=>{
      const n=Number(historyNumber.value);
      if(!/^\d+$/.test(historyNumber.value)||!Number.isSafeInteger(n)||n<1||n>2147483647){historyMsg.textContent='Sisesta kehtiv versiooninumber.';return;}
      viewHistory(n);
    });
    const dateTime=(x)=>new Date(x).toLocaleString('et-EE',{timeZone:meta.timezone});
    const stillHistory=(id,generation)=>body.isConnected&&!historyPanel.hidden&&draftId===id&&historyGeneration===generation;
    async function viewHistory(n){
      if(historyPanel.hidden||!draftId)return;
      const id=draftId,generation=++historyGeneration;
      historyMsg.textContent='Laadin versiooni v'+n+'…';historyNumber.value=String(n);historyResult.replaceChildren();
      for(const b of historyList.querySelectorAll('button[data-revision]'))b.setAttribute('aria-pressed','false');
      try{
        const {data:d}=await call('/api/v1/inventory/catering/drafts/'+encodeURIComponent(id)+'?revision='+n);
        if(!stillHistory(id,generation))return;
        if(d.draft_id!==id||d.revision!==n)throw Error('Versioon ei vasta valikule.');
        showResult(d.estimate,historyResult);
        const expenses=el('div','catering-grid');
        for(const [k,label] of COSTS){const n=d.request.costs[k];expenses.append(el('span',null,label+': '+formatEuro(n)));}
        historyResult.prepend(el('h3',null,d.title+' · v'+d.revision),stateBox('empty','Ainult vaatamiseks · salvestatud hinnang'),
          el('p','muted','Sündmuse kuupäev: '+d.event_date+' · külalisi: '+d.guests),
          el('p','muted','Salvestas kasutaja '+d.created_by+' · '+dateTime(d.created_at)+' ('+meta.timezone+')'));
        historyResult.append(el('h3',null,'Salvestatud muude kulude sisendid (KM-ta)'),expenses);
        for(const b of historyList.querySelectorAll('button[data-revision]'))b.setAttribute('aria-pressed',String(b.dataset.revision===String(n)));
        historyMsg.textContent='Kuvatud v'+n+' · ainult vaatamiseks.';
      }catch(e){if(stillHistory(id,generation))historyMsg.textContent='Versiooni ei õnnestunud avada. '+errText(e);}
    }
    async function openHistory(){
      if(!draftId)return;
      const id=draftId,generation=++historyGeneration;
      historyPanel.hidden=false;historyList.replaceChildren();historyResult.replaceChildren();historyMsg.textContent='Laadin ajalugu…';
      historyNumber.value=String(draftRevision);historyLoad.disabled=true;historyClose.focus();
      try{
        const {data:versions}=await call('/api/v1/inventory/catering/drafts/'+encodeURIComponent(id)+'/history?limit=100');
        if(!stillHistory(id,generation))return;
        if(!versions.length||versions.some(v=>v.draft_id!==id))throw Error('Ajaloo andmed puuduvad.');
        for(const v of versions){
          const b=button('v'+v.revision+(v===versions[0]?' · viimane salvestatud':'')+' · '+v.title+' · '+v.guests+' külalist · '+dateTime(v.created_at),
            'secondary-btn',null,()=>viewHistory(v.revision));b.dataset.revision=String(v.revision);b.setAttribute('aria-pressed','false');historyList.append(b);
        }
        historyMsg.textContent=versions.length===100?'Kuvatud 100 viimast versiooni; vanema avamiseks sisesta versiooninumber.':'Vali versioon või sisesta selle number.';
      }catch(e){if(stillHistory(id,generation))historyMsg.textContent='Ajalugu ei õnnestunud laadida. '+errText(e);}
      finally{if(stillHistory(id,generation))historyLoad.disabled=false;}
    }
    historyOpen=button('Versiooniajalugu','secondary-btn','catering-history-open',openHistory);historyOpen.disabled=!draftId;
    const historyHeading=el('h2','today-title','Salvestatud versioonid');historyHeading.id='catering-history-heading';
    historyPanel.append(historyHeading,el('p','muted','Ajalugu ei muuda avatud mustandit ega arvuta tänaseid hindu.'),
      historyClose,historyList,field('Versiooninumber',historyNumber),historyLoad,historyMsg,historyResult);
    library.append(field('Otsi mustandit',query),searchDraft,field('Sündmused',draftSelect),open,newDraft,historyOpen);
    function showResult(d,target=result) {
      const summary=el('div','catering-grid catering-summary');
      for(const [label,value] of [['Müük KM-ta',d.net_cents],['Käibemaks',d.vat_cents],['Hind kokku',d.gross_cents],
        ['Hind inimese kohta KM-ga',d.gross_per_guest_cents],['Arvestuslik kaubakulu',d.food_cost_cents],
        ['Kõik sisestatud kulud',d.total_cost_cents],['Eeldatav tulemus',d.estimated_result_cents]]) {
        const card=el('div','catering-metric');card.append(el('span','muted',label),el('strong',null,formatEuro(value)));summary.append(card);
      }
      const margin=el('div','catering-metric');margin.append(el('span','muted','Eeldatav marginaal'),el('strong',null,
        d.margin_out_of_range?'Väljaspool kuvapiiri':d.margin_bp==null?'—':displayScaledInteger(d.margin_bp,2)+' %'));summary.append(margin);
      const table=el('div','catering-review');
      for (const l of d.menu) {
        const item=el('div','catering-review-row');item.append(el('strong',null,l.name),el('span',null,`${l.quantity} portsjonit · ${formatEuro(l.gross_cents)}`),
          el('small','muted',l.price_source==='manual_estimate'?'Käsitsi pakutud hind':l.price_source==='none'?'Hind puudub':'Hinnakirjast'),
          el('small','muted', l.source_missing?'Retsept või laoseos puudub':l.components.map(c=>c.recipe_version?'retsept v'+c.recipe_version:'laokaup').filter((x,i,a)=>a.indexOf(x)===i).join(', ')));
        table.append(item);
      }
      const goods=el('div','catering-review');
      for (const g of d.goods) {
        const item=el('div','catering-review-row');item.append(el('strong',null,g.name),el('span',null,`Vaja ${qty(g.required_micro,g.uom)} · laos ${qty(g.on_hand_micro,g.uom)}`),
          el('strong',g.shortage_micro?'catering-shortage':null,g.shortage_micro?`Puudu ${qty(g.shortage_micro,g.uom)}`:'Kogus olemas'),
          el('small','muted',`Hinnanguline kulu ${formatEuro(g.estimated_cost_cents)}`),
          el('small','muted',g.direct_allergen_mark==null?'Kauba allergeenimärge kontrollimata':
            g.direct_allergen_mark?'Kaubakaardi allergeenimärge: '+g.direct_allergen_mark:'Kaubakaardil allergeene märkimata'));goods.append(item);
      }
      target.replaceChildren(el('h2','today-title','Menüü ülevaade'),summary);
      const named = { ...Object.fromEntries(COSTS), stock_source:'toote retsept/laoseos',ingredient_cost:'tooraine omahind',inactive_ingredient:'kasutuseta tooraine'};
      if(d.missing_costs.length||d.net_cents===null)target.append(stateBox('error',
        'Täielikku kasumit ei saa arvestada. Puudub: '+[...d.missing_costs.map(k=>named[k]||k),...(d.net_cents===null?['müügihind']:[])].join(', ')+'.'));
      target.append(el('p','muted','Laoseisu ja omahinna arvutamise hetk: '+new Date(d.priced_at).toLocaleString('et-EE',{timeZone:meta.timezone})+' ('+meta.timezone+').'));
      target.append(el('p','muted','Hinnakirja hetk: '+new Date(d.price_at).toLocaleString('et-EE',{timeZone:meta.timezone})+' ('+meta.timezone+'); tulevase päeva korral esialgu keskpäev.'));
      target.append(el('h3',null,'Menüüread'),table,el('h3',null,'Kaup ja kogused'),goods,
        el('p','muted','Hinnang arvutamise hetkel fikseeritud laoseisu ja laoväärtuste ning valitud päeva retsepti alusel. Valmistooteid käsitletakse laokaubana. Ei kontrolli veel köögivõimsust, kõiki allergeeniseoseid ega teisi broneeringuid; ei reserveeri kaupa.'));
    }
    work.append(settings,el('h2','today-title','Lisa menüüsse'),field('Tooteotsing',search),matches,
      menu,el('h2','today-title','Töö ja muud kulud'),costs,zero,calculate);
    box.append(el('div','section-label',officeLabel('catering')),
      stateBox('empty','SISEMINE KALKULATSIOON · ei ole kliendipakkumine, arve ega laokanne.'),
      library,draftMsg,draftStatus,historyPanel,work,save,msg,result);
    if(!warehouses.length) box.append(stateBox('empty','Oma asukohas pole ladu seadistatud.'));
    setIdentity(null,0,'');invalidate();dirty=false;body.replaceChildren(box);
  }
  return {render};
}
