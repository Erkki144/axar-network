import {showDeviationQueue} from './people-safe-deviations.mjs';
import {markSafeDraft,markSafeCommitted,safeWrite} from '../ui-shared/safe-draft.mjs';
// Employee sees only current assigned daily SAFE fields; never source documents.
const labels={pending:'Ootel',overdue:'Tähtaja ületanud',missing:'Puudub',scheduled:'Plaanis',pass:'Piirides',deviation:'Kõrvalekalle · lahendamata',recorded:'Märge salvestatud'};
const key=()=>crypto.randomUUID?crypto.randomUUID():Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
function temp(raw){
  const m=String(raw).trim().match(/^(-?)([0-9]{1,3})(?:[.,]([0-9]))?$/);
  if(!m)throw Error('Sisesta temperatuur ühe kümnendkoha täpsusega.');
  return (m[1]?-1:1)*(Number(m[2])*10+Number(m[3]||0));
}
function deadline(minute,cutoff){
  const m=(minute+cutoff*60)%1440;return String(Math.floor(m/60)).padStart(2,'0')+':'+String(m%60).padStart(2,'0');
}
export async function showSafe({root,E,button,field,error,call,live,refresh,scope=root}){
  const data=await call('/safe/daily');if(!live())return;
  const heading=E('h2','Minu enesekontroll');heading.dataset.safeOperational='true';
  root.append(heading,E('p','Äripäev '+data.business_day+' · sisesta ainult tegelikud mõõtmised. Kõrvalekalle jääb järelkontrolli ootele.','muted'));
  if(!data.plans.length)root.append(E('p','Sulle ei ole täna määratud enesekontrolli ülesandeid.','muted'));
  for(const plan of data.plans){
    root.append(E('h3',plan.location_name+' · '+plan.title));
    for(const f of plan.fields){
      const card=E('section','','card'),msg=E('div');card.append(E('strong',f.label),E('p','Tähtaeg '+deadline(f.due_minute,data.cutoff_hour)+' · '+f.limit_text),E('p',f.deviation?.state==='reviewed_closed'?'Kõrvalekalle · üle vaadatud':labels[f.state]||f.state,'muted'));
      if(f.observation&&'value' in f.observation){
        const v=f.kind==='temperature'?(f.observation.value/10).toLocaleString('et-EE')+' °C':f.kind==='check'?(f.observation.value?'Jah':'Ei'):String(f.observation.value);
        card.append(E('p',v));if(f.observation.note)card.append(E('p',f.observation.note,'muted'));
      }else if(!f.observation&&(f.state==='pending'||f.state==='overdue')){
        let value;
        if(f.kind==='check'){
          const l=E('label','','field');l.append(E('span','Tegelik vastus'));value=E('select');value.id='safe-actual-'+plan.id+'-'+f.field_index;
          for(const [v,t] of [['','Vali vastus'],['yes','Jah'],['no','Ei']]){const opt=E('option',t);opt.value=v;value.append(opt);}
          l.append(value);card.append(l);
        }else{
          const [l,v]=field(f.kind==='temperature'?'Tegelik temperatuur (°C)':'Tegelik märge','safe-actual-'+plan.id+'-'+f.field_index);
          value=v;if(f.kind==='temperature')value.inputMode='decimal';card.append(l);
        }
        const [nl,note]=field('Märkus (vajadusel)','safe-note-'+plan.id+'-'+f.field_index);note.required=false;note.maxLength=1000;card.append(nl);
        const group=JSON.stringify(['daily',data.business_day,plan.id,plan.hash,f.field_index]);
        markSafeDraft(value,group,'value');markSafeDraft(note,group,'note');
        let req=null,last='';
        const save=button('Salvesta tegelik mõõtmine',async()=>{
          if(save.disabled)return;return safeWrite(scope,group,async()=>{
          try{
            if(!value.value.trim())throw Error('Sisesta mõõdetud väärtus.');
            const payload={publication_id:plan.id,expected_hash:plan.hash,expected_business_day:data.business_day,field_index:f.field_index,note:note.value,
              ...(f.kind==='temperature'?{temperature_tenths:temp(value.value)}:f.kind==='check'?{check_value:value.value==='yes'}:{text_value:value.value})};
            const raw=JSON.stringify(payload);if(raw!==last){last=raw;req=key();}
            await call('/safe/observations',{...payload,request_key:req});markSafeCommitted(scope,group);if(live())await refresh();
          }catch(e){if(live())error(msg,e.status===409?'Mõõtmine või plaan muutus. Värskenda; algne tõend säilib.':e.status===403?'Ligipääs pole enam lubatud.':e.status?'Salvestus ebaõnnestus. Proovi sama sisendiga uuesti.':e.message);}
          });
        },'wide','safe-save-'+plan.id+'-'+f.field_index);
        card.append(save,msg);
      }
      root.append(card);
    }
  }
  await showDeviationQueue({root,E,button,field,error,call,live,refresh,scope});
}
