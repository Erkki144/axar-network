// Manager's assigned-location clock review and approval; no payroll values.
export function teamClock({call,el,stateBox,button,field,errText},data,afterSave,{auto=false,onOpen=()=>{}}={}){
  const panel=el('section','inv-form people-form-grid');panel.id='team-clock-review';
  const content=el('div'),msg=el('div');let busy=false,key=null,last='',generation=0;
  panel.append(el('h3',null,'Tööaja tõendid ja kinnitused'),
    el('p','muted','Vaata oma lubatud koha kellast tulnud tõendid üle. Ülevaatus loob mustandi. Kinnitamine on eraldi õigus. Oma töötunde juhataja siin ei kinnita.'),
    button('Laadi tõendid','secondary-btn','team-clock-load',load),msg,content);
  const employees=new Map(data.employees.map(x=>[x.id,x.name])),places=new Map(data.locations.map(x=>[x.id,x.name]));
  const states={open:'Avatud',held:'Vajab selgitust',explained:'Selgitatud',unreviewed:'Ülevaatamata',draft:'Kinnitamise ootel',approved:'Kinnitatud',inconsistent:'Vajab omaniku lahendust'};
  function select(options){const s=el('select');for(const [v,t] of options){const o=el('option',null,t);o.value=v;s.append(o);}return s;}
  async function load(){
    onOpen();const g=++generation;
    try{const {data:rows}=await call('/api/v1/admin/people/team-clock?day='+data.day);
      if(g!==generation||!panel.isConnected)return;content.replaceChildren();msg.replaceChildren();
      if(!rows.length)content.append(el('p','muted','Lubatud kohtades pole kella tõendeid.'));
      for(const row of rows){
        const c=el('section','inv-form people-form-grid');
        c.append(el('h4',null,(employees.get(row.staff_id)||'Töötaja')+' · '+places.get(row.location_id)),
          el('p','muted',(row.position_name||'Amet täpsustamata')+' · '+(states[row.status]||row.status)),
          el('p',null,row.starts_at+' – '+(row.ends_at||'—')));
        if(row.planned_start)c.append(el('p','muted','Graafik: '+row.planned_start+' – '+row.planned_end));
        if(row.reason)c.append(el('p','muted',row.reason));
        const note=el('input');note.type='text';note.maxLength=300;
        if(row.can_review&&row.status==='unreviewed'){
          const pauses=(row.breaks||[]).map((b,i)=>{const s=select([['','Vali…'],['paid','Tasustatud'],['unpaid','Tasustamata']]);s.id='team-clock-pause-'+row.source_id+'-'+i;c.append(field('Paus '+b.start+' – '+b.end,s));return s;});
          const job=select([['','Vali amet'],...(data.jobs||[]).map(j=>[j.id,j.name])]);job.id='team-clock-job-'+row.source_id;
          job.value=row.position_id||'';job.disabled=!!row.position_id;
          c.append(field('Amet',job),field('Selgitus',note),button('Loo tööaja mustand','primary-btn','team-clock-review-'+row.source_id,()=>{
            if(!job.value||pauses.some(p=>!p.value)){msg.replaceChildren(stateBox('error','Määra amet ja kõik pausid.'));return;}
            return send('review',{source_id:row.source_id,source_hash:row.source_hash,action:'attendance_draft',position_id:job.value,breaks_paid:pauses.map(p=>p.value==='paid'),note:note.value.trim()});}));
        }else if(row.can_review&&row.status==='held')c.append(field('Selgitus (töötunde ei looda)',note),
          button('Märgi selgitatuks','secondary-btn','team-clock-held-'+row.source_id,()=>send('review',{source_id:row.source_id,source_hash:row.source_hash,action:'held_explained',note:note.value.trim()})));
        if(row.can_approve)c.append(field('Kinnituse märkus',note),button('Kinnita täpselt see tööaeg','primary-btn','team-clock-approve-'+row.source_id,()=>send('approve',{series_id:row.work_series_id,expected_revision:row.work_revision,note:note.value.trim()})));
        content.append(c);
      }
    }catch(e){if(g===generation)msg.replaceChildren(stateBox('error',e.status===403?'Selle koha tööaja õigus puudub. Värskenda vaadet.':errText(e)));}
  }
  async function send(action,body){
    if(busy)return;busy=true;const encoded=JSON.stringify([action,body]);if(last!==encoded){last=encoded;key=crypto.randomUUID();}
    try{await call('/api/v1/admin/people/team-clock/'+action,{method:'POST',body:{...body,request_key:key}});key=null;last='';await afterSave();}
    catch(e){msg.replaceChildren(stateBox('error',e.status===403?'Selle koha tööaja õigus puudub. Värskenda vaadet.':errText(e)));}
    finally{busy=false;}
  }
  if(auto)queueMicrotask(()=>{if(panel.isConnected){load();panel.scrollIntoView({block:'start'});}});
  return panel;
}
