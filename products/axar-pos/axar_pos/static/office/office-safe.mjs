// AXAR SAFE document preparation. An uploaded file is a source, not a verified
// authority decision, a published HACCP plan, or a completed measurement.
import {newKey} from './inventory.mjs';
import {safeRegisters} from './office-safe-registers.mjs';
import {deviationOffice} from './office-safe-deviations.mjs';
import {safeWrite} from '../ui-shared/safe-draft.mjs';
const API='/api/v1/admin/safe/documents',LIMIT=8*1024*1024;
const labels={temperature:'Temperatuur',check:'Kontroll',text:'Tekst / märge'};
const draftStates={suggestions_only:'Tuvastatud ettepanekud',manual_fields_needed:'Vajab käsitsi välju',too_many_candidates:'Liiga palju ettepanekuid; vajab jaotamist',user_reviewed_draft:'Üle vaadatud mustand',page_selection_unreviewed:'Valitud allikaread · ülevaatus vajalik'};
export function createSafeOffice({call,el,stateBox,button,field,errText}) {
  let seq=0, selected=null;const registers=safeRegisters({call,el,stateBox,button,field,errText});const deviations=deviationOffice({call,el,stateBox,button,field,errText});
  const input=(id,type='text',value='')=>{const e=el('input');e.type=type;e.id=id;e.value=value;return e;};
  const text=(id,value='')=>{const e=el('textarea');e.id=id;e.value=value;e.rows=5;e.maxLength=64000;return e;};
  const options=(id,rows,value)=>{const e=el('select');e.id=id;for(const [v,label] of rows){const o=el('option',null,label);o.value=v;e.append(o);}if(value!=null)e.value=String(value);return e;};
  function bytes64(data){let str='';for(let i=0;i<data.length;i+=0x8000)str+=String.fromCharCode(...data.subarray(i,i+0x8000));return btoa(str);}
  async function render(body) {
    const mine=++seq,live=()=>mine===seq&&body.isConnected;
    body.replaceChildren(el('div','section-label','Enesekontroll · dokumendid ja vormimustandid'),el('p','muted','Laadin…'));
    try{
      const [{data:places},{data:docs},{data:staff}]=await Promise.all([call('/api/v1/admin/locations'),call(API),call('/api/v1/admin/staff')]);
      if(!live())return;
      const title=el('h2','today-title','Enesekontrolli dokumendid');
      const place=options('safe-location',places.locations.map(l=>[l.id,l.name]),selected?.document.location_id);
      const name=input('safe-title'),ref=input('safe-reference'),file=input('safe-file','file');file.accept='.pdf,.png,.jpg,.jpeg,.txt,.asice,.bdoc,.docx,.xlsx';name.maxLength=200;ref.maxLength=200;
      const transcript=text('safe-transcription'),msg=el('div');msg.setAttribute('aria-live','polite');
      const form=el('div','inv-form people-form-grid');
      const list=el('div');list.id='safe-documents';const panel=el('section');panel.id='safe-draft';const daily=el('section');daily.id='safe-daily';const queue=el('section');queue.id='safe-deviation-queue';
      daily.dataset.safeOperational='true';queue.dataset.safeOperational='true';
      const refreshDaily=()=>registers.renderDaily(daily,live,null,daily.querySelector('#safe-daily-date')?.value||null,refreshQueue,body);
      const refreshQueue=()=>deviations.render(queue,live,refreshDaily,body);
      const notice=el('p','muted','Lisa ametkonnaga seotud originaaldokument. Viide on sinu sisestatud teave, mitte AXARi kontrollitud ametlik kinnitus. PDF-i tekst loetakse kohapeal, kui lugeja on olemas. Skanni, Wordi, Exceli või allkirjakonteineri korral kleebi kontrollitav ärakiri; konteinerit ei avata ega allkirju kontrollita automaatselt. Kõik väljad jäävad mustandiks.');
      body.replaceChildren(title,notice,form,msg,el('h3',null,'Dokumendiregister'),list,panel,daily,queue);
      let uploadKey=null,lastUpload='';
      form.append(field('Müügikoht',place),field('Dokumendi nimetus',name),field('Ametkonna või kinnituse viide (kui olemas)',ref),
        field('Originaalfail (kuni 8 MB: PDF, pilt, TXT, DOCX, XLSX, ASiC-E)',file),field('Kontrollitav tekst (vajadusel)',transcript),
        button('Salvesta originaal ja loo vormimustand','primary-btn','safe-upload',async()=>{
          try{
            const f=file.files[0];if(!f||!name.value.trim()||!place.value)throw Error('Vali koht, nimetus ja dokument.');
            if(f.size<1||f.size>LIMIT)throw Error('Fail peab olema kuni 8 MB.');
            const data=new Uint8Array(await f.arrayBuffer());
            const media=data[0]===137&&data[1]===80&&data[2]===78&&data[3]===71?'image/png':
              data[0]===255&&data[1]===216&&data[2]===255?'image/jpeg':
              String.fromCharCode(...data.slice(0,5))==='%PDF-'?'application/pdf':
              f.name.toLowerCase().endsWith('.txt')?'text/plain':
              data[0]===80&&data[1]===75&&data[2]===3&&data[3]===4?
                (/\.(asice|bdoc)$/i.test(f.name)?'application/vnd.etsi.asic-e+zip':
                 /\.docx$/i.test(f.name)?'application/vnd.openxmlformats-officedocument.wordprocessingml.document':
                 /\.xlsx$/i.test(f.name)?'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet':null):null;
            if(!media)throw Error('Toetatud on PDF, PNG, JPEG, UTF-8 TXT, DOCX, XLSX ja ASiC-E.');
            const payload={location_id:Number(place.value),title:name.value.trim(),authority_reference:ref.value.trim(),filename:f.name,media_type:media,content_b64:bytes64(data),transcription:transcript.value};
            const canon=JSON.stringify(payload);if(canon!==lastUpload){lastUpload=canon;uploadKey=newKey();}
            const {data:result}=await call(API,{method:'POST',body:{...payload,request_key:uploadKey}});
            if(!live())return;
            selected=result;await render(body);
            if(body.isConnected)body.querySelector('#safe-draft')?.scrollIntoView({block:'start'});
          }catch(e){if(live())msg.replaceChildren(stateBox('error',errText(e)));}
        }));
      const lookup=input('safe-find','search');lookup.placeholder='Otsi viimase 100 dokumendi seast nime või viite järgi';
      const found=el('div');list.append(lookup,found);
      function showList(){
        found.replaceChildren();const q=lookup.value.toLocaleLowerCase('et');
        for(const d of docs.filter(d=>[d.title,d.authority_reference,d.filename].some(x=>x.toLocaleLowerCase('et').includes(q)))){
          found.append(button(d.title+' · '+(places.locations.find(l=>l.id===d.location_id)?.name||d.location_id),
            'secondary-btn',null,async()=>{
              try{const result=(await call(API+'/'+encodeURIComponent(d.id))).data;if(live()){selected=result;showDraft();}}
              catch(e){if(live())msg.replaceChildren(stateBox('error',errText(e)));}
            }));
        }
        if(!docs.length)found.append(el('p','muted','Dokumente veel ei ole.'));
      }
      lookup.addEventListener('input',showList);showList();
      function showDraft(){
        panel.replaceChildren();
        if(!selected)return;
        const {document:d,draft:r}=selected;
        // A pending selection is only UI state, scoped to this immutable
        // original and revalidated against each returned page-text digest.
        let pendingPage=null;
        let capturePage=()=>null;
        if(selected.pendingPage?.document===d.id&&selected.pendingPage?.source===d.sha256)pendingPage=selected.pendingPage;
        panel.append(el('h3',null,d.title+' · vormimustand v'+r.revision),
          el('p','muted','Originaal '+d.filename+' · SHA-256 '+d.sha256.slice(0,12)+'… · ametkonna viide: '+(d.authority_reference||'puudub')),
          stateBox('warning','Mustand. Ükski kontroll ei ole veel avaldatud ega ametlikult kinnitatud. Kontrolli allikateksti ja kõiki välju.'),
          el('p','muted','1. Originaal: salvestatud · 2. '+(r.page_scope?'Valitud '+r.page_scope.anchors.length+' allikarida':r.fields.length+' väljaettepanekut')+' · 3. Ülevaatus: '+(r.generation_status==='user_reviewed_draft'?'kasutaja salvestatud':'vajalik')+' · 4. Avaldamine: eraldi kinnitamine'),
          button('Laadi originaal alla','secondary-btn','safe-download',async()=>{
            try{const raw=(await call(API+'/'+d.id+'/original',{binary:true})).data;if(!live())return;
              const href=URL.createObjectURL(raw),a=el('a');a.href=href;a.download=d.filename;a.click();setTimeout(()=>URL.revokeObjectURL(href),2000);
            }catch(e){if(live())msg.replaceChildren(stateBox('error',errText(e)));}
          }));
        if(d.media_type==='application/pdf'){
          const box=el('section');box.id='safe-page-review';let request=0;
          let activeChoices=[],activeStart=null;const navigationMsg=el('div');
          let discardPending=null;
          capturePage=()=>{const anchors=activeChoices.filter(x=>x.check.checked).map(x=>x.anchor);return anchors.length?{document:d.id,source:d.sha256,start:activeStart,anchors}:pendingPage;};
          const pageStates={text_unverified:'Kontrollimata tekst',manual_transcription_needed:'Vajab käsitsi ärakirja',page_too_large:'Lehekülg on liiga mahukas',reader_unavailable:'PDF-lugeja puudub',budget_exhausted:'Ajalimiit täitus',extraction_failed:'Lugemine ebaõnnestus'};
          async function load(start){
            // Never silently throw away checked candidate lines when changing
            // page windows. A saved draft may reopen its same exact source.
            if(activeChoices.some(x=>x.check.checked)){
              navigationMsg.replaceChildren(stateBox('warning','Lisa valitud väljad mustandisse või tühjenda valik enne lehekülje vahetamist.'));return;
            }
            if(pendingPage&&pendingPage.start!==start){
              msg.replaceChildren(stateBox('warning','Jätka esmalt salvestamata leheküljevalikuga.'));return;
            }
            const mine=++request;activeChoices=[];activeStart=null;
            box.replaceChildren(el('p','muted','Loen dokumenti…'));
            try{
              const result=(await call(API+'/'+encodeURIComponent(d.id)+'/pages?start='+start+'&count=8')).data;
              if(!live()||!box.isConnected||mine!==request)return;
              if(result.source_sha256!==d.sha256)throw Error('Allika räsi ei vasta originaalile.');
              box.replaceChildren(el('h4',null,'Originaali lehekülgede ülevaatus'),
                el('p','muted','Kontrollimata allikatekst. Vali ainult vajalikud väljad. Valik loob mustandi, mitte kinnitatud kontrolli ega mõõtmist.'));
              if(!result.pages.length){box.append(stateBox('warning','Lehekülgi ei saanud lugeda. Kasuta kontrollitud ärakirja.'),button('Proovi uuesti','secondary-btn',null,()=>load(start)));return;}
              const first=result.pages[0].page,last=result.pages.at(-1).page;
              box.append(el('p',null,'Leheküljed '+first+'–'+last+' / '+result.page_count+' · kontrollimata väljavõte'));
              if(result.status!=='window_unverified')box.append(stateBox('warning','Mõni lehekülg või väli vajab käsitsi kontrolli. Väljavõte ei ole täielik.'));
              const choices=[],already=new Set((r.page_scope?.anchors||[]).map(a=>a.page+':'+a.line));
              const waiting=pendingPage?.anchors||[],restored=new Set();
              for(const p of result.pages){
                const section=el('section');section.append(el('h5',null,'Lehekülg '+p.page),el('p','muted',pageStates[p.status]||'Kontrollimata'));
                if(p.text){
                  const src=el('textarea');src.value=p.text;src.readOnly=true;src.rows=6;src.setAttribute('aria-label','Lehekülg '+p.page+' allikatekst');section.append(src);
                  for(const c of p.candidates){
                    const line=p.page+':'+c.source_line,check=input('safe-select-'+p.page+'-'+c.source_line,'checkbox');
                    check.disabled=already.has(line);check.checked=already.has(line);
                    section.append(field('Lk '+p.page+', rida '+c.source_line+': '+c.label+' · võimalik '+labels[c.kind].toLowerCase(),check));
                    if(!already.has(line)){
                      const anchor={page:p.page,line:c.source_line,page_text_sha256:p.text_sha256};
                      if(waiting.some(a=>a.page===anchor.page&&a.line===anchor.line&&a.page_text_sha256===anchor.page_text_sha256)){
                        check.checked=true;restored.add(line);
                      }
                      choices.push({check,anchor});
                    }
                  }
                  if(p.candidate_status==='too_many_candidates')section.append(stateBox('warning','Liiga palju ettepanekuid; kontrolli lehekülge käsitsi.'));
                }
                box.append(section);
              }
              activeChoices=choices;activeStart=start;
              if(waiting.length!==restored.size)navigationMsg.replaceChildren(stateBox('warning','Mõni salvestamata valik ei vasta enam samale allikareale. Kontrolli lehekülgi uuesti.'));
              else navigationMsg.replaceChildren();
              pendingPage=null;selected.pendingPage=null;discardPending?.remove();box.append(navigationMsg);
              if(choices.length){
                const replace=input('safe-start-pages','checkbox'),selectionMsg=el('div');let selectionKey=null,lastSelection='';
                if(!r.page_scope)box.append(field('Alusta leheküljevalikust uut mustandiversiooni; eelmine säilib ajaloos',replace));
                box.append(button('Lisa valitud väljad mustandisse','primary-btn','safe-page-select',()=>safeWrite(body,null,async()=>{
                  try{
                    if(entries.length!==r.fields.length||entries.some((e,i)=>Object.entries(e.read()).some(([k,v])=>v!==r.fields[i]?.[k]))||src.value!==r.source_text|| (r.page_scope&&(reviewed.checked||reviewNote.value!==(r.page_scope.review_note||''))))
                      throw Error('Salvesta esmalt olemasoleva mustandi muudatused.');
                    const chosen=choices.filter(x=>x.check.checked).map(x=>x.anchor);
                    if(!chosen.length)throw Error('Vali vähemalt üks uus allikarida.');
                    if(!r.page_scope&&!replace.checked)throw Error('Kinnita uue mustandiversiooni alustamine.');
                    const payload={expected_revision:r.revision,expected_hash:r.hash,source_sha256:d.sha256,start_page:start,count:8,replace_existing:!r.page_scope,selected:chosen};
                    const canon=JSON.stringify(payload);if(canon!==lastSelection){lastSelection=canon;selectionKey=newKey();}
                    const {data:draft}=await call(API+'/'+d.id+'/page-selection',{method:'POST',body:{...payload,request_key:selectionKey}});
                    if(!live()||!box.isConnected)return;
                    selected={document:d,draft,pageStart:result.next_page??start};showDraft();msg.replaceChildren(stateBox('ok','Valitud allikaread lisatud; kontrolli välju ja allika ulatust.'));
                  }catch(e){if(live()&&box.isConnected)selectionMsg.replaceChildren(stateBox('error',errText(e)));}
                })),button('Tühjenda leheküljevalik','secondary-btn','safe-page-clear',()=>{for(const c of choices)c.check.checked=false;navigationMsg.replaceChildren();selectionMsg.replaceChildren();}),selectionMsg);
              }
              if(start>1)box.append(button('Eelmised leheküljed','secondary-btn','safe-page-prev',()=>load(Math.max(1,start-8))));
              if(result.next_page!=null)box.append(button('Järgmised leheküljed','secondary-btn','safe-page-next',()=>load(result.next_page)));
            }catch(e){if(live()&&box.isConnected&&mine===request)box.replaceChildren(stateBox('error',errText(e)),button('Proovi uuesti','secondary-btn',null,()=>load(start)));}
          }
          panel.append(button('Vaata PDF-i lehekülgi','secondary-btn','safe-page-open',()=>load(1)));
          const resume=pendingPage?.start??selected.pageStart;
          if(resume>1||pendingPage)panel.append(button('Jätka leheküljelt '+resume,'secondary-btn','safe-page-resume',()=>load(resume)));
          if(pendingPage){
            // A reader may fail repeatedly. Allow dismissal without waiting
            // for a successful read; this never changes persisted evidence.
            discardPending=button('Tühjenda salvestamata leheküljevalik','secondary-btn','safe-page-discard-pending',()=>{
              pendingPage=null;selected.pendingPage=null;discardPending.remove();
              msg.replaceChildren(stateBox('ok','Salvestamata valik tühjendatud; originaal ja mustand on muutmata.'));
            });panel.append(discardPending);
          }
          panel.append(box);
        }
        const past=el('div');past.id='safe-history-list';
        panel.append(button('Vormimustandite ajalugu','secondary-btn','safe-history',async()=>{
          try{const items=(await call(API+'/'+d.id+'/history')).data;if(!live()||!past.isConnected)return;
            past.replaceChildren(...items.map(v=>el('p',null,'v'+v.revision+' · '+v.fields.length+' välja · '+(draftStates[v.generation_status]||'Mustand')+' · '+v.hash.slice(0,12)+'…')));
          }catch(e){if(live())msg.replaceChildren(stateBox('error',errText(e)));}
        }),past);
        const src=text('safe-source-text',r.source_text),srcStatus=el('p','muted',r.extraction_origin==='transcription_needed'?'Tekst ei ole loetav. Lisa kontrollitav ärakiri.':'Tekst on kontrollimata väljavõte. Võrdle originaaliga.');
        let key=null,last='';
        async function save(fields,transcription=null,review=null){
          try{
            if(r.page_scope&&review?.page_reviewed===false&&review.page_review_note!==''&&review.page_review_note!==(r.page_scope.review_note||''))
              throw Error('Ülevaatuse põhjenduse salvestamiseks kinnita allika ülevaatus või tühjenda uus põhjendus.');
            const pendingSelection=capturePage();
            const payload={expected_revision:r.revision,fields,transcription,...review},canon=JSON.stringify(payload);
            if(canon!==last){last=canon;key=newKey();}
            const {data:draft}=await call(API+'/'+d.id+'/draft',{method:'POST',body:{...payload,request_key:key}});
            if(!live())return;
            selected={document:d,draft,pageStart:pendingSelection?.start??selected?.pageStart,pendingPage:pendingSelection};showDraft();msg.replaceChildren(stateBox('ok','Vormimustand salvestatud.'));
          }catch(e){if(live())msg.replaceChildren(stateBox('error',errText(e)));}
        }
        panel.append(srcStatus,el('p','muted',draftStates[r.generation_status]||'Mustand'),field('Allikatekst · võrreldav originaaliga',src));
        if(r.page_scope){
          src.readOnly=true;
          panel.append(el('p','muted','Valitud allikaread: '+r.page_scope.anchors.length+' · lehekülgedelt '+[...new Set(r.page_scope.anchors.map(a=>a.page))].join(', ')+' / '+r.page_scope.page_count+'. Valimata lehekülgede sisu ei ole automaatselt kinnitatud.'));
        }else panel.append(button('Loo väljad muudetud tekstist','secondary-btn','safe-regenerate',
            ()=>{if(src.value.trim()===r.source_text){msg.replaceChildren(stateBox('warning','Allikatekst ei ole muutunud.'));return;}return safeWrite(body,null,()=>save([],src.value));}));
        const rows=el('div');rows.id='safe-fields';panel.append(el('h4',null,'Täidetavate väljade mustand'),rows);
        const entries=[];
        function add(c){
          const card=el('div','inv-form people-form-grid'),line=input('', 'number',c.source_line||1),label=input('','text',c.label||'');
          line.min=1;line.max=Math.max(1,r.source_text.split('\n').length);label.maxLength=200;
          const kind=options('',Object.entries(labels),c.kind||'text'),unit=input('','text',c.unit||''),
            freq=input('','text',c.frequency||''),limit=input('','text',c.limit_text||'');
          for(const [e,max] of [[unit,20],[freq,200],[limit,200]])e.maxLength=max;
          const evidence=el('p','muted');function update(){const a=r.page_scope?.anchors.find(a=>a.source_line===Number(line.value));evidence.textContent=(a?'Originaal lk '+a.page+', rida '+a.line:'Allika rida '+line.value)+': '+(r.source_text.split('\n')[Number(line.value)-1]||'puudub');}
          line.addEventListener('input',update);update();
          const item={card,read:()=>({source_line:Number(line.value),label:label.value,kind:kind.value,unit:unit.value,frequency:freq.value,limit_text:limit.value})};
          card.append(field('Allika rea number',line),evidence,field('Välja nimetus',label),field('Välja tüüp',kind),field('Ühik',unit),field('Sagedus (kontrolli plaanist)',freq),field('Piir / tingimus (kontrolli plaanist)',limit),
            button('Eemalda mustandist','secondary-btn',null,()=>{entries.splice(entries.indexOf(item),1);card.remove();}));
          entries.push(item);rows.append(card);
        }
        for(const c of r.fields)add(c);
        if(!r.fields.length)rows.append(el('p','muted','Automaatseid välju pole. Lisa väljad allikale viidates või täienda allikateksti.'));
        const reviewed=input('safe-page-reviewed','checkbox'),reviewNote=text('safe-page-review-note',r.page_scope?.review_note||'');reviewNote.maxLength=1000;
        if(r.page_scope)panel.append(field('Kontrollisin allika nõudeid, ka valimata või käsitsi loetud lehekülgi; see ei ole ametkonna allkiri',reviewed),field('Ülevaatuse ulatus, valimata osade ja võimalike lugemisvigade põhjendus',reviewNote));
        panel.append(button('Lisa väli','secondary-btn','safe-add-field',()=>add({kind:'text'})),button('Salvesta vormimustandi uus versioon','primary-btn','safe-save-draft',()=>safeWrite(body,null,()=>save(entries.map(e=>e.read()),null,r.page_scope?{page_reviewed:reviewed.checked,page_review_note:reviewNote.value}:null))));
        // Preview is an unsubmitted example only; do not generate observations.
        const preview=el('section');preview.id='safe-preview';preview.append(el('h4',null,'Tühja registri eelvaade (ei salvesta mõõtmisi)'));
        for(const c of r.fields){const value=input('',c.kind==='temperature'?'number':c.kind==='check'?'checkbox':'text');value.disabled=true;preview.append(field(c.label+(c.unit?' ('+c.unit+')':''),value));}
        panel.append(preview);const publication=el('section');publication.id='safe-publication';panel.append(publication);
        registers.publication(publication,r,d,staff,live,refreshDaily,body).catch(e=>{if(live()&&publication.isConnected)publication.replaceChildren(stateBox('error',errText(e)));});
      }
      showDraft();await refreshDaily();await refreshQueue();
    }catch(e){if(live())body.replaceChildren(stateBox('error',errText(e)),button('Proovi uuesti','secondary-btn',null,()=>render(body)));}
  }
  return {render};
}
