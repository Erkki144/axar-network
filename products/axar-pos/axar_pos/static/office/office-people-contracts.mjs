// Owner's private contract preparation. Never show a review ack as a signature.
const API='/api/v1/admin/people/contracts';
const STATUS={draft:'Mustand',review:'Töötajale üle vaatamiseks',withdrawn:'Tagasi võetud'};
const KIND={employment:'Tööleping',amendment:'Lepingu lisa',termination:'Lõpetamise dokument'};
export function contractPanel({call,el,stateBox,button,field},staff,terms) {
  const panel=el('section','inv-form people-form-grid');
  const content=el('div'), head=el('h2','today-title','Lepingud');head.id='people-section-contracts';
  panel.append(head,el('p','muted','Privaatne dokumendi ettevalmistamine. Lugemiskinnitus ei ole digiallkiri; palka ega tööõigusi automaatselt ei muudeta.'),content);
  const input=(id,type='text')=>{const x=el('input');x.type=type;x.id=id;return x;};
  const select=(id,options)=>{const s=el('select');s.id=id;for(const [v,t] of options){const o=el('option',null,t);o.value=v;s.append(o);}return s;};
  let generation=0, busy=false, requestKey=null, last='', rows=[], selected=null;
  const person=select('contract-staff',staff.map(s=>[s.id,s.display_name]));
  const details=el('div'), error=el('div');
  function fail(e){error.replaceChildren(stateBox('error',e?.status===409?'Dokumendi versioon muutus. Värskenda enne uut katset.':'Tegevus ebaõnnestus. Kontrolli ligipääsu ja sisestatud andmeid.'));}
  async function send(path,data) {
    if(busy)return null;busy=true;person.disabled=true;panel.setAttribute('aria-busy','true');error.replaceChildren();
    const encoded=JSON.stringify(data);if(last!==encoded){last=encoded;requestKey=crypto.randomUUID();}
    try{const {data:r}=await call(API+path,{method:'POST',body:{...data,request_key:requestKey}});last='';requestKey=null;return r;}
    catch(e){fail(e);return null;}finally{busy=false;person.disabled=false;panel.removeAttribute('aria-busy');}
  }
  async function refresh() {
    const mine=++generation;selected=null;details.replaceChildren();error.replaceChildren();
    if(!person.value)return;
    try{const {data}=await call(API+'?staff_id='+encodeURIComponent(person.value));
      if(mine!==generation||!panel.isConnected)return;rows=data;
      const list=el('div');for(const r of rows){const b=button(KIND[r.kind]+' · '+STATUS[r.state]+' · v'+r.revision,'secondary-btn',null,()=>open(r.series_id));list.append(b);}
      details.replaceChildren(list,button('Uus dokument','primary-btn','contract-new',()=>editor(null)));
    }catch(e){if(mine===generation)fail(e);}
  }
  async function open(id,revision=null) {
    const mine=++generation;error.replaceChildren();
    try{const {data:doc}=await call(API+'/'+encodeURIComponent(id)+(revision===null?'':'?revision='+revision));if(mine!==generation||!panel.isConnected)return;selected=doc;editor(doc,revision!==null);}
    catch(e){if(mine===generation)fail(e);}
  }
  function editor(doc,historical=false) {
    const d=doc?.document, form=el('div','inv-form people-form-grid');
    const editable=!historical&&(!doc||doc.state==='draft');
    const title=input('contract-title'), start=input('contract-start','date'), end=input('contract-end','date');
    const kind=select('contract-kind',Object.entries(KIND)), parent=select('contract-parent',[['','—'],...rows.filter(x=>x.kind==='employment'&&x.state==='review').map(x=>[x.series_id,'Tööleping · v'+x.revision+' · '+x.created_at.slice(0,10)])]);
    const term=select('contract-term',[['','Ei seo palgatingimust'],...terms.filter(t=>t.staff_id===person.value).map(t=>[t.id,(t.gross_cents/100).toLocaleString('et-EE')+' € · '+(t.kind==='hourly'?'tunnitasu':'kuutasu')+' · '+t.effective_at.slice(0,10)])]);
    const note=el('textarea');note.id='contract-terms';note.rows=7;
    title.value=d?.title||'';start.value=d?.effective_from||'';end.value=d?.effective_until||'';kind.value=doc?.kind||'employment';parent.value=d?.parent_series_id||'';term.value=d?.pay_term?.id||'';note.value=d?.terms||'';
    for(const x of [title,start,end,kind,parent,term,note])x.disabled=!editable;
    if(doc){kind.disabled=true;parent.disabled=true;}
    form.append(el('h3',null,doc?'Dokument v'+doc.revision+' · '+STATUS[doc.state]:'Uue dokumendi mustand'));
    if(doc)form.append(el('p','muted',doc.acknowledged_at?'Töötaja on lugemise kinnitanud. Allkiri kontrollimata.':'Digiallkiri kontrollimata.'));
    form.append(field('Dokumendi liik',kind),field('Seotud tööleping (lisa või lõpetamine)',parent),field('Pealkiri',title),field('Jõustumise kuupäev',start),field('Lõpp (kui kohaldub)',end),field('Seotud palgatingimus',term),field('Lepingu tekst',note));
    if(editable)form.append(button('Salvesta mustand','primary-btn','contract-save',async()=>{
      if(!start.value||!title.value.trim()||!note.value.trim()){error.replaceChildren(stateBox('error','Täida pealkiri, jõustumise kuupäev ja tekst.'));return;}
      const generationAtSave=generation;
      const r=await send('',{staff_id:person.value,series_id:doc?.series_id||null,expected_revision:doc?.revision||0,kind:kind.value,parent_series_id:kind.value==='employment'?null:parent.value||null,pay_term_id:term.value||null,effective_from:start.value,effective_until:end.value||null,title:title.value,terms:note.value});
      if(r&&generationAtSave===generation)await open(r.series_id);}));
    if(!historical&&doc?.state==='draft')form.append(button('Lukusta ja avalda töötajale','secondary-btn','contract-review',async()=>{
      if(title.value!==d.title||start.value!==d.effective_from||end.value!==(d.effective_until||'')||note.value!==d.terms||term.value!==(d.pay_term?.id||'')){error.replaceChildren(stateBox('warning','Salvesta muudatused enne avaldamist.'));return;}
      const g=generation,r=await send('/transition',{series_id:doc.series_id,expected_revision:doc.revision,expected_hash:doc.content_hash,action:'review'});if(r&&g===generation)await open(r.series_id);}));
    if(!historical&&doc&&doc.state!=='withdrawn')form.append(button('Võta dokument tagasi','secondary-btn','contract-withdraw',async()=>{const g=generation,r=await send('/transition',{series_id:doc.series_id,expected_revision:doc.revision,expected_hash:doc.content_hash,action:'withdraw'});if(r&&g===generation)await refresh();}));
    if(doc)form.append(button(historical?'Ava viimane versioon':'Vaata versiooniajalugu','secondary-btn','contract-history',async()=>{
      if(historical){await open(doc.series_id);return;}
      const g=++generation;
      try{const {data:versions}=await call(API+'/'+encodeURIComponent(doc.series_id)+'/history');if(g!==generation||!panel.isConnected)return;
        details.replaceChildren(el('h3',null,'Dokumendi versiooniajalugu'));
        for(const v of versions)details.append(button('v'+v.revision+' · '+STATUS[v.state]+' · '+v.created_at.slice(0,10),'secondary-btn',null,()=>open(v.series_id,v.revision)));
        details.append(button('Ava viimane versioon','secondary-btn',null,()=>open(doc.series_id)));
      }catch(e){if(g===generation)fail(e);}
    }));
    form.append(button('Tagasi dokumentide nimekirja','secondary-btn','contract-list',refresh));details.replaceChildren(form);
  }
  person.addEventListener('change',()=>{if(!busy)refresh();});
  content.append(field('Töötaja',person),button('Ava lepinguregister','secondary-btn','contract-open',refresh),error,details);
  return panel;
}
