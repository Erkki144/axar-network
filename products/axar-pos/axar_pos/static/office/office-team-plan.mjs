// Scoped manager planner. The server verifies existing role, current policy,
// eligible worker and every date/overlap. This view never requests pay data.
export function teamPlanner({call,el,stateBox,button,field,errText},data,afterSave) {
  const panel=el('section','inv-form people-form-grid');panel.id='team-plan-editor';panel.hidden=true;
  const content=el('div'),msg=el('div');panel.append(content,msg);
  let generation=0,busy=false,last='',key=null;
  const locations=data.locations.filter(l=>data.location_permissions?.[l.id]?.plan_draft);
  const fmt=new Intl.DateTimeFormat('sv-SE',{timeZone:data.timezone,year:'numeric',month:'2-digit',
    day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
  const wall=x=>x?fmt.format(new Date(x)).replace(' ','T'):'';
  const norm=x=>x?.length===16?x+':00':x;
  function instant(value,original=null){
    value=norm(value);if(original&&value===wall(original))return original;
    if(!value)throw Error('Sisesta algus ja lõpp.');
    const naive=Date.parse(value+'Z'),found=[];
    for(let offset=-14*60;offset<=14*60;offset+=15){const at=new Date(naive-offset*60000);if(Number.isFinite(at.getTime())&&wall(at.toISOString())===value)found.push(at.toISOString());}
    if(found.length!==1)throw Error('Kellaaeg on ebaselge. Vali üheselt määratud aeg.');return found[0];
  }
  function select(id,options){const s=el('select');s.id=id;for(const [v,t] of options){const o=el('option',null,t);o.value=v;s.append(o);}return s;}
  function input(id,value=''){const i=el('input');i.id=id;i.type='datetime-local';i.step='1';i.value=value;return i;}
  function draw(row=null,initialPlace=''){
    const loc=select('team-plan-place',locations.map(l=>[l.id,l.name]));
    loc.value=String(row?.location_id||initialPlace||locations[0]?.id||'');loc.disabled=!!row;
    const person=select('team-plan-staff',[]),job=select('team-plan-job',(data.jobs||[]).map(j=>[j.id,j.name]));
    job.value=row?.position_id||'';
    const start=input('team-plan-start',row?wall(row.starts_at):data.day+'T09:00'), end=input('team-plan-end',row?wall(row.ends_at):data.day+'T17:00');
    const status=select('team-plan-status',[]),reason=el('input');reason.id='team-plan-note';reason.maxLength=300;
    function options(){
      person.replaceChildren();
      for(const e of data.employees.filter(e=>e.active&&e.assigned_location_ids.includes(Number(loc.value)))){const o=el('option',null,e.name);o.value=e.id;person.append(o);}
      if(row)person.value=row.staff_id;person.disabled=!!row;
      status.replaceChildren();
      for(const [v,t] of [['draft','Mustand'],...(data.location_permissions?.[loc.value]?.plan_publish?[['approved','Avalda töötajale'],...(row?[['cancelled','Tühista vahetus']]:[])]:[])]){const o=el('option',null,t);o.value=v;status.append(o);}
      if(row?.status==='approved'&&data.location_permissions?.[loc.value]?.plan_publish)status.value='approved';
    }
    loc.addEventListener('change',options);options();
    content.replaceChildren(el('h3',null,row?'Muuda graafiku vahetust':'Uus graafiku vahetus'),field('Koht',loc),field('Töötaja',person),field('Amet',job),field('Algus',start),field('Lõpp',end),field('Olek',status),field('Muutmise põhjus',reason));
    if(row?.breaks?.length)content.append(el('p','muted','Olemasolevad pausid säilivad. Pauside eraldi muutmine toimub omaniku tööajavaates.'));
    content.append(button('Salvesta vahetus','primary-btn','team-plan-save',async()=>{
      if(busy)return;msg.replaceChildren();
      let body;
      try{if(!person.value||!job.value)throw Error('Vali töötaja ja amet.');
        body={staff_id:person.value,location_id:Number(loc.value),position_id:job.value,position:(data.jobs||[]).find(j=>j.id===job.value)?.name,
          kind:'plan',status:status.value,starts_at:instant(start.value,row?.starts_at),ends_at:instant(end.value,row?.ends_at),
          series_id:row?.series_id||null,expected_revision:row?.revision||0,breaks:row?.breaks||[],correction_note:reason.value.trim()};
      }catch(e){msg.replaceChildren(stateBox('error',e.message));return;}
      const encoded=JSON.stringify(body);if(last!==encoded){last=encoded;key=crypto.randomUUID();}
      busy=true;try{await call('/api/v1/admin/people/team-plan',{method:'POST',body:{...body,request_key:key}});key=null;last='';await afterSave();}
      catch(e){msg.replaceChildren(stateBox('error',e.status===403?'Selle koha graafiku õigus või töötaja seos puudub. Värskenda vaadet.':errText(e)));}finally{busy=false;}
    }),button('Loobu','secondary-btn','team-plan-cancel',()=>{generation++;panel.hidden=true;content.replaceChildren();msg.replaceChildren();}));
    panel.hidden=false;panel.scrollIntoView({block:'start'});
  }
  async function edit(series){
    const g=++generation;msg.replaceChildren();try{const {data:row}=await call('/api/v1/admin/people/team-plan/'+encodeURIComponent(series));if(g===generation&&panel.isConnected)draw(row);}
    catch(e){if(g===generation){panel.hidden=false;msg.replaceChildren(stateBox('error',e.status===403?'Selle koha graafiku õigus või töötaja seos puudub. Värskenda vaadet.':errText(e)));}}
  }
  return {panel,available:locations.length>0,add:place=>draw(null,place),edit};
}
