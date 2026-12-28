import {newKey} from './inventory.mjs';
import {markSafeDraft,markSafeCommitted,safeReadFailed,safeWrite} from '../ui-shared/safe-draft.mjs';
const API='/api/v1/admin/safe/deviations';
const states={action_required:'Vajab parandusmeedet',recheck_required:'Vajab järelmõõtmist',verify_required:'Vajab sõltumatut ülevaatust',reviewed_closed:'Üle vaadatud ja suletud'};
const actions={isolated:'Eraldatud (tegelik toiming)',service_stopped:'Teenindamine peatatud',process_adjusted:'Protsessi korrigeeritud',other:'Muu tegelik tegevus'};
const type={action:'Parandusmeede',recheck:'Järelmõõtmine',verify:'Sõltumatu ülevaatus'};
function temp(raw){const m=String(raw).trim().match(/^(-?)([0-9]{1,3})(?:[.,]([0-9]))?$/);if(!m)throw Error('Sisesta tegelik temperatuur ühe kümnendkohaga.');return(m[1]?-1:1)*(Number(m[2])*10+Number(m[3]||0));}
function display(v,kind){return kind==='temperature'?(v/10).toLocaleString('et-EE')+' °C':kind==='check'?(v?'Jah':'Ei'):String(v);}
export function deviationOffice({call,el,stateBox,button,field,errText}){
  const fieldInput=(id)=>{const x=el('input');x.id=id;return x;};
  const select=(id,options)=>{const x=el('select');x.id=id;for(const [v,t] of options){const o=el('option',null,t);o.value=v;x.append(o);}return x;};
  function eventHistory(target,row){
    target.replaceChildren(el('strong',null,states[row.state]||row.state));
    for(const ev of row.events){
      const detail=type[ev.kind]+' · '+ev.created_at+(ev.containment?' · '+actions[ev.containment]:'')+
        ('value' in ev?' · '+display(ev.value,row.field.kind)+ ' · '+(ev.outcome==='pass'?'piirides':'kõrvalekalle'):'');
      target.append(el('p',null,detail),el('p','muted',ev.note||''));
    }
  }
  async function render(target,live,afterSave=()=>{},scope=target){
    if(!target.children.length)target.append(el('h3',null,'Lahendamata kõrvalekalded (ka varasemad päevad)'),el('p','muted','Laadin…'));
    try{
      const {data}=await call(API);if(!live()||!target.isConnected)return;
      target.replaceChildren(el('h3',null,'Lahendamata kõrvalekalded (ka varasemad päevad)'),button('Värskenda','secondary-btn','safe-deviations-refresh',()=>safeWrite(scope,null,()=>render(target,live,afterSave,scope))));
      if(data.truncated)target.append(stateBox('warning','Nimekiri on piiratud; kõik kõrvalekalded ei pruugi korraga nähtavad olla.'));
      if(!data.rows.length)target.append(el('p','muted','Lahendamata kõrvalekaldeid ei ole.'));
      for(const row of data.rows){
        const card=el('section','inv-form people-form-grid'),history=el('div'),msg=el('div');
        card.append(el('h4',null,row.location_name+' · '+row.field.label),el('p','muted',row.business_day+' · Algne mõõtmine: '+display(row.original.value,row.field.kind)),history);
        eventHistory(history,row);
        const note=fieldInput('safe-dev-note-'+row.observation_id);note.maxLength=1000;
        const group=JSON.stringify(['deviation',row.observation_id,row.sequence,row.state]);
        markSafeDraft(note,group,'note');
        let key=null,last='';
        async function send(payload){return safeWrite(scope,group,async()=>{
          try{const b={...payload,expected_sequence:row.sequence,note:note.value.trim()},raw=JSON.stringify(b);if(raw!==last){last=raw;key=newKey();}
            await call(API+'/'+row.observation_id,{method:'POST',body:{...b,request_key:key}});
            markSafeCommitted(scope,group);
            if(live()){await render(target,live,afterSave,scope);await afterSave();}
          }catch(e){if(live())msg.replaceChildren(stateBox('error',errText(e)));}
        });}
        if(row.state==='action_required'){
          const action=select('safe-dev-action-'+row.observation_id,[['','Vali tegelik tegevus'],...Object.entries(actions)]);
          markSafeDraft(action,group,'value');
          card.append(field('Tegelik parandusmeede',action),field('Kirjelda mida tehti',note),button('Salvesta parandusmeede','primary-btn','safe-dev-action-save-'+row.observation_id,()=>send({kind:'action',containment:action.value||null})),msg);
        }else if(row.state==='recheck_required'){
          const value=row.field.kind==='check'?select('safe-dev-recheck-'+row.observation_id,[['','Vali tegelik vastus'],['yes','Jah'],['no','Ei']]):fieldInput('safe-dev-recheck-'+row.observation_id);
          markSafeDraft(value,group,'value');
          if(row.field.kind==='temperature')value.inputMode='decimal';
          card.append(field('Tegelik järelmõõtmine',value),field('Märkus',note),button('Salvesta järelmõõtmine','primary-btn','safe-dev-recheck-save-'+row.observation_id,()=>{
            try{if(!value.value.trim())throw Error('Sisesta tegelik järelmõõtmine.');return send({kind:'recheck',...(row.field.kind==='temperature'?{temperature_tenths:temp(value.value)}:{check_value:value.value==='yes'})});}
            catch(e){msg.replaceChildren(stateBox('error',errText(e)));}
          }),msg);
        }else if(row.can_verify){
          card.append(field('Sõltumatu ülevaatuse selgitus',note),el('p','muted','Sulgemine ei vabasta automaatselt kaupa ega anna toiduohutuse ametlikku kinnitust.'),button('Kinnita sõltumatu ülevaatus','primary-btn','safe-dev-verify-'+row.observation_id,()=>send({kind:'verify'})),msg);
        }else card.append(stateBox('warning','Sõltumatu ülevaatuse peab tegema teine volitatud inimene.'));
        target.append(card);
      }
    }catch(e){if(live()){
      if(e.status===401||e.status===403)target.replaceChildren(stateBox('error',errText(e)));
      else safeReadFailed(target,'safe-deviations-retry',()=>safeWrite(scope,null,async()=>{await render(target,live,afterSave,scope);await afterSave();}));
    }}
  }
  async function history(target,id,live){
    try{const {data}=await call(API+'/'+id);if(live()&&target.isConnected)eventHistory(target,data);}
    catch(e){if(live())target.replaceChildren(stateBox('error',errText(e)));}
  }
  return{render,history};
}
