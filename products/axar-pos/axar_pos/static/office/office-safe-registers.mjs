// Exact reviewed daily plan and actual online entries; owner view only.
import {newKey} from './inventory.mjs';
import {deviationOffice} from './office-safe-deviations.mjs';
import {markSafeDraft,markSafeCommitted,safeReadFailed,safeWrite} from '../ui-shared/safe-draft.mjs';
const API='/api/v1/admin/safe';
const states={pending:'Ootel',overdue:'Tähtaja ületanud',missing:'Puudub',scheduled:'Plaanis',pass:'Piirides',deviation:'Kõrvalekalle · lahendamata',recorded:'Märge salvestatud'};
function tenths(raw){
  const m=String(raw).trim().match(/^(-?)([0-9]{1,3})(?:[.,]([0-9]))?$/);
  if(!m)throw Error('Sisesta temperatuur ühe kümnendkoha täpsusega.');
  return (m[1]?-1:1)*(Number(m[2])*10+Number(m[3]||0));
}
function actualClock(minutes,cutoff){
  const total=(minutes+cutoff*60)%1440;
  return String(Math.floor(total/60)).padStart(2,'0')+':'+String(total%60).padStart(2,'0');
}
function dueMinute(value,cutoff){
  if(!/^\d{2}:\d{2}$/.test(value))throw Error('Vali kontrolli tähtaeg.');
  const [h,m]=value.split(':').map(Number);return (h*60+m-cutoff*60+1440)%1440;
}
export function safeRegisters({call,el,stateBox,button,field,errText}){
  const input=(id,type='text',value='')=>{const x=el('input');x.id=id;x.type=type;x.value=value;return x;};
  const select=(id,options,value='')=>{const x=el('select');x.id=id;for(const [v,label] of options){const o=el('option',null,label);o.value=v;x.append(o);}x.value=value;return x;};
  function showValue(obs,f){
    if(!obs||!('value' in obs))return '';
    if(f.kind==='temperature')return (obs.value/10).toLocaleString('et-EE')+' °C';
    if(f.kind==='check')return obs.value?'Jah':'Ei';
    return String(obs.value);
  }
  const deviation=deviationOffice({call,el,stateBox,button,field,errText});
  async function renderDaily(target,live,location=null,day=null,onRecorded=()=>{},scope=target){
    if(!target.children.length)target.append(el('h3',null,'Igapäevased kontrollregistrid'),el('p','muted','Laadin…'));
    try{
      const path=API+'/daily?'+new URLSearchParams({...location?{location_id:String(location)}:{},...day?{day}:{}});
      const {data}=await call(path);if(!live()||!target.isConnected)return;
      const date=input('safe-daily-date','date',data.business_day);
      date.addEventListener('change',()=>safeWrite(scope,null,()=>renderDaily(target,live,location,date.value,onRecorded,scope)));
      target.replaceChildren(el('h3',null,'Igapäevased kontrollregistrid'),field('Äripäev',date),
        button('Värskenda','secondary-btn','safe-daily-refresh',()=>safeWrite(scope,null,()=>renderDaily(target,live,location,date.value,onRecorded,scope))),
        el('p','muted','Mõõtmine salvestatakse serveri tegeliku aja järgi. Kõrvalekalle jääb lahendamata kuni eraldi järelkontrollini.'));
      if(!data.plans.length)target.append(el('p','muted','Selleks päevaks pole avaldatud ühtegi plaani.'));
      for(const plan of data.plans){
        const section=el('section');section.append(el('h4',null,plan.location_name+' · '+plan.title));
        for(const f of plan.fields){
          const box=el('div','inv-form people-form-grid');box.append(el('strong',null,f.label),
            el('p','muted',f.deviation?.state==='reviewed_closed'?'Kõrvalekalle · üle vaadatud':states[f.state]||f.state),el('p','muted','Tähtaeg '+actualClock(f.due_minute,data.cutoff_hour)+' · '+f.limit_text));
          if(f.source_anchor)box.append(el('p','muted','Allikas · vorm v'+f.source_anchor.source_revision+' · lk '+f.source_anchor.page+', rida '+f.source_anchor.line));
          if(f.observation){if(f.deviation){const h=el('div');box.append(button('Kõrvalekalde ajalugu','secondary-btn',null,()=>deviation.history(h,f.observation.id,live)),h);}box.append(el('p',null,showValue(f.observation,f)));if(f.observation.note)box.append(el('p','muted',f.observation.note));}
          else if(f.state==='pending'||f.state==='overdue'){
            const value=f.kind==='check'?select('safe-measure-'+plan.id+'-'+f.field_index,[['','Vali tegelik vastus'],['yes','Jah'],['no','Ei']]):
              input('safe-measure-'+plan.id+'-'+f.field_index,'text');
            if(f.kind==='temperature')value.inputMode='decimal';
            const note=input('safe-measure-note-'+plan.id+'-'+f.field_index),msg=el('div');
            const group=JSON.stringify(['daily',data.business_day,plan.id,plan.hash,f.field_index]);
            markSafeDraft(value,group,'value');markSafeDraft(note,group,'note');
            let key=null,last='';
            box.append(field('Tegelik '+(f.kind==='temperature'?'temperatuur (°C)':f.kind==='check'?'vastus':'märge'),value),field('Märkus',note),
              button('Salvesta mõõtmine','primary-btn','safe-record-'+plan.id+'-'+f.field_index,async()=>safeWrite(scope,group,async()=>{
                try{
                  if(!value.value.trim())throw Error('Sisesta tegelik mõõtmine.');
                  const payload={publication_id:plan.id,expected_hash:plan.hash,expected_business_day:data.business_day,field_index:f.field_index,note:note.value,
                    ...(f.kind==='temperature'?{temperature_tenths:tenths(value.value)}:f.kind==='check'?{check_value:value.value==='yes'}:{text_value:value.value})};
                  const raw=JSON.stringify(payload);if(raw!==last){last=raw;key=newKey();}
                  await call(API+'/observations',{method:'POST',body:{...payload,request_key:key}});
                  markSafeCommitted(scope,group);
                  if(live()){await renderDaily(target,live,location,date.value,onRecorded,scope);await onRecorded();}
                }catch(e){if(live())msg.replaceChildren(stateBox('error',errText(e)));}
              })),msg);
          }
          section.append(box);
        }
        target.append(section);
      }
    }catch(e){if(live()){
      if(e.status===401||e.status===403)target.replaceChildren(stateBox('error',errText(e)));
      else safeReadFailed(target,'safe-daily-retry',()=>safeWrite(scope,null,async()=>{await renderDaily(target,live,location,day,onRecorded,scope);await onRecorded();}));
    }}
  }
  async function publication(target,draft,document,staff,live,refresh,scope=target){
    if(draft.generation_status!=='user_reviewed_draft'||!draft.fields.length){
      target.replaceChildren(el('p','muted','Avaldamiseks salvesta esmalt kontrollitud väljade mustand. Sagedus peab olema „iga päev”; teised sagedused on veel arendamisel.'));return;
    }
    const {data}=await call(API+'/daily?location_id='+document.location_id);
    if(!live()||!target.isConnected)return;
    target.replaceChildren(el('h4',null,'Avalda täpselt see kontrollitud päevaplaan'),
      el('p','muted','Avaldamine ei tõenda ametlikku kinnitust. Sisesta iga välja tegelik nõue, vastutaja ja kellaaeg. Praegu on toetatud üks kord päevas. Uus versioon jõustub valitud äripäeval, varasemad mõõtmised säilivad.'));
    const day=input('safe-effective-day','date',data.business_day),reason=input('safe-review-note','text'),
      confirm=input('safe-reviewed','checkbox'),msg=el('div');
    target.append(field('Jõustub äripäeval',day),field('Ülevaatuse kirjeldus',reason),field('Kontrollisin allikat, sagedust ja kõiki piire',confirm));
    const entries=[];
    const eligible=staff.filter(st=>st.active&&(!st.roles.some(r=>r.role==='manager')||st.roles.some(r=>r.role==='owner'))&&st.roles.some(r=>r.role!=='ended'&&(r.location_id==null||r.location_id===document.location_id)));
    for(let i=0;i<draft.fields.length;i++){
      const f=draft.fields[i],row=el('div','inv-form people-form-grid');
      const who=select('safe-assignee-'+i,[['','Vali vastutaja'],...eligible.map(st=>[st.id,st.display_name])]);
      const due=input('safe-due-'+i,'time'),min=input('safe-min-'+i,'text'),max=input('safe-max-'+i,'text'),
        expected=select('safe-expected-'+i,[['','Vali eeldatav vastus'],['yes','Jah'],['no','Ei']]);
      min.inputMode=max.inputMode='decimal';
      row.append(el('strong',null,f.label),el('p','muted',f.frequency+' · '+f.limit_text),field('Vastutav töötaja',who),field('Tähtaeg (kohalik kellaaeg)',due));
      if(f.kind==='temperature')row.append(field('Alumine piir °C (kui rakendub)',min),field('Ülemine piir °C (kui rakendub)',max));
      if(f.kind==='check')row.append(field('Eeldatav vastus',expected));
      target.append(row);
      entries.push(()=>{
        if(!who.value)throw Error('Vali igale väljale vastutaja.');
        if(f.kind==='check'&&!expected.value)throw Error('Vali kontrolli eeldatav vastus.');
        return {field_index:i,assigned_staff_id:who.value,due_minute:dueMinute(due.value,data.cutoff_hour),
          ...f.kind==='temperature'?{min_tenths:min.value.trim()?tenths(min.value):null,max_tenths:max.value.trim()?tenths(max.value):null}:{},
          ...f.kind==='check'?{expected_check:expected.value==='yes'}:{}};
      });
    }
    let key=null,last='';
    target.append(button('Avalda päevaplaan','primary-btn','safe-publish',async()=>safeWrite(scope,null,async()=>{
      try{
        const payload={document_id:document.id,expected_revision:draft.revision,expected_hash:draft.hash,effective_day:day.value,
          acknowledged:confirm.checked,review_note:reason.value,rules:entries.map(x=>x())};
        const raw=JSON.stringify(payload);if(raw!==last){last=raw;key=newKey();}
        await call(API+'/publications',{method:'POST',body:{...payload,request_key:key}});
        if(live()){msg.replaceChildren(stateBox('ok','Päevaplaan avaldatud.'));await refresh();}
      }catch(e){if(live())msg.replaceChildren(stateBox('error',errText(e)));}
    })),msg);
  }
  return {renderDaily,publication};
}
