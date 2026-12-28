import {markSafeDraft,markSafeCommitted,safeWrite} from '../ui-shared/safe-draft.mjs';
const states={action_required:'Vajab parandusmeedet',recheck_required:'Vajab järelmõõtmist',verify_required:'Ootab sõltumatut ülevaatust'};
const actions={isolated:'Eraldatud',service_stopped:'Teenindamine peatatud',process_adjusted:'Protsessi korrigeeritud',other:'Muu tegelik tegevus'};
const reqKey=()=>crypto.randomUUID?crypto.randomUUID():Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
function temp(raw){const m=String(raw).trim().match(/^(-?)([0-9]{1,3})(?:[.,]([0-9]))?$/);if(!m)throw Error('Sisesta tegelik temperatuur ühe kümnendkohaga.');return(m[1]?-1:1)*(Number(m[2])*10+Number(m[3]||0));}
function display(v,kind){return kind==='temperature'?(v/10).toLocaleString('et-EE')+' °C':kind==='check'?(v?'Jah':'Ei'):String(v);}
export async function showDeviationQueue({root,E,button,field,error,call,live,refresh,scope=root}){
  const {rows,truncated}=await call('/safe/deviations');if(!live())return;
  root.append(E('h2','Minu lahendamata kõrvalekalded (ka varasemad päevad)'));
  if(truncated)root.append(E('p','Nimekiri on piiratud; küsi teavet juhatajalt.','notice'));
  if(!rows.length)root.append(E('p','Sulle määratud lahendamata kõrvalekaldeid ei ole.','muted'));
  for(const row of rows){
    const c=E('section','','card'),msg=E('div');c.append(E('strong',row.location_name+' · '+row.field.label),
      E('p',row.business_day+' · Algne mõõtmine: '+display(row.original.value,row.field.kind)),E('p',states[row.state]||row.state,'muted'));
    for(const ev of row.events)c.append(E('p',ev.created_at+' · '+(ev.containment?actions[ev.containment]:ev.kind==='recheck'?'Järelmõõtmine: '+display(ev.value,row.field.kind):'Ülevaatus')+(ev.note?' · '+ev.note:''),'muted'));
    if(row.state==='verify_required'){root.append(c);continue;}
    const [nl,note]=field('Selgitus','safe-deviation-note-'+row.observation_id);note.maxLength=1000;note.required=row.state==='action_required';c.append(nl);
    const l=E('label','','field');let value;
    if(row.state==='action_required'||row.field.kind==='check'){
      l.append(E('span',row.state==='action_required'?'Tegelik parandusmeede':'Tegelik järelkontroll'));
      value=E('select');value.id='safe-deviation-value-'+row.observation_id;
      for(const [v,t] of [['','Vali'],...(row.state==='action_required'?Object.entries(actions):[['yes','Jah'],['no','Ei']])]){
        const o=E('option',t);o.value=v;value.append(o);}
    }else{
      l.append(E('span','Tegelik järelmõõtmine (°C)'));value=E('input');value.inputMode='decimal';value.id='safe-deviation-value-'+row.observation_id;
    }
    l.append(value);c.append(l);
    const group=JSON.stringify(['deviation',row.observation_id,row.sequence,row.state]);
    markSafeDraft(value,group,'value');markSafeDraft(note,group,'note');
    let key=null,last='';
    const b=button(row.state==='action_required'?'Salvesta parandusmeede':'Salvesta järelmõõtmine',async()=>{
      if(b.disabled)return;return safeWrite(scope,group,async()=>{
      try{
        if(!value.value.trim()||(row.state==='action_required'&&!note.value.trim()))throw Error('Täida tegelik toiming ja vajalik selgitus.');
        const payload={expected_sequence:row.sequence,note:note.value.trim(),...(row.state==='action_required'?{kind:'action',containment:value.value}:{kind:'recheck',...(row.field.kind==='temperature'?{temperature_tenths:temp(value.value)}:{check_value:value.value==='yes'})})};
        const raw=JSON.stringify(payload);if(raw!==last){last=raw;key=reqKey();}
        await call('/safe/deviations/'+row.observation_id,{...payload,request_key:key});markSafeCommitted(scope,group);
        if(live())await refresh();
      }catch(e){if(live())error(msg,e.status===409?'Kõrvalekalle muutus; värskenda ja vaata tõendid üle.':e.status?'Salvestus ei õnnestunud. Proovi sama sisendiga uuesti.':e.message);}
      });
    },'wide','safe-deviation-save-'+row.observation_id);
    c.append(b,msg);root.append(c);
  }
}
