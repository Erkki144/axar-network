export function clockReviewPanel({call,el,stateBox,button,field},day,staff,locations,jobs,afterSave) {
  const panel=el('section','inv-form people-form-grid');const head=el('h2','today-title','Kellast registreeritud tööaeg');head.id='people-section-clock';
  const content=el('div'),msg=el('div');let busy=false,key=null,last='',generation=0;
  panel.append(head,el('p','muted','Graafik on plaan; kellast tulnud sündmused on tegelik tõend. Kinnita iga pausi tasustamine ning loo üks mustand. Kinnita töötunnid tavapärases tööaja vaates.'),button('Laadi tööaja tõendid','secondary-btn','clock-review-refresh',load),msg,content);
  const names=new Map(staff.map(x=>[x.id,x.display_name])),places=new Map(locations.map(x=>[x.id,x.name]));
  const states={open:'Avatud tööaeg',held:'Vajab selgitust',explained:'Selgitatud',unreviewed:'Ülevaatamata',draft:'Tööaja mustand',approved:'Kinnitatud',inconsistent:'Vastuolu – vaja lahendada'};
  function select(options){const s=el('select');for(const [v,t] of options){const o=el('option',null,t);o.value=v;s.append(o);}return s;}
  async function load(){
    const g=++generation;msg.replaceChildren();
    try{const {data}=await call('/api/v1/admin/people/clock-review?day='+day);
      if(g!==generation||!panel.isConnected)return;content.replaceChildren();
      if(!data.length)content.append(el('p','muted','Kellast registreeritud tõendid puuduvad.'));
      for(const row of data){
        const c=el('section','inv-form');c.append(el('h3',null,(names.get(row.staff_id)||'Töötaja')+' · '+(places.get(row.location_id)||'Koht')),el('p','muted',states[row.status]||row.status),el('p',null,row.starts_at+' – '+(row.ends_at||'—')));
        if(row.planned_start)c.append(el('p','muted','Graafik: '+row.planned_start+' – '+row.planned_end));
        if(row.reason)c.append(el('p','muted','Tõend: '+row.reason));
        const note=el('input');note.type='text';note.maxLength=300;
        if(row.status==='unreviewed'){
          const classifications=(row.breaks||[]).map((b,i)=>{const s=select([['','Vali…'],['paid','Tasustatud'],['unpaid','Tasustamata']]);s.id='clock-break-'+row.source_id+'-'+i;c.append(field('Paus '+b.start+' – '+b.end,s));return s;});
          const job=select([['','Vali amet'],...jobs.filter(j=>j.active).map(j=>[j.id,j.name])]);job.id='clock-review-job-'+row.source_id;
          if(row.position_id)job.value=row.position_id;job.disabled=!!row.position_id;
          c.append(field('Amet',job),field('Selgitus (kohustuslik puuduva ameti puhul)',note),
            button('Loo tööaja mustand','primary-btn','clock-review-'+row.source_id,async()=>{
              if(classifications.some(s=>!s.value)||!job.value){msg.replaceChildren(stateBox('error','Määra amet ja kõigi pauside tasustamine.'));return;}
              await send({source_id:row.source_id,source_hash:row.source_hash,action:'attendance_draft',position_id:job.value,breaks_paid:classifications.map(s=>s.value==='paid'),note:note.value.trim()});}));
        }else if(row.status==='held'){
          c.append(field('Selgitus (ei loo töötunde)',note),button('Märgi selgitatuks','secondary-btn','clock-held-'+row.source_id,()=>send({source_id:row.source_id,source_hash:row.source_hash,action:'held_explained',note:note.value.trim()})));
        }
        content.append(c);
      }
    }catch(e){if(g===generation)msg.replaceChildren(stateBox('error','Tööaja tõendeid ei õnnestunud laadida.'));}
  }
  async function send(data){
    if(busy)return;busy=true;const encoded=JSON.stringify(data);if(last!==encoded){last=encoded;key=crypto.randomUUID();}
    try{await call('/api/v1/admin/people/clock-review',{method:'POST',body:{...data,request_key:key}});last='';key=null;await afterSave();}
    catch(e){msg.replaceChildren(stateBox('error','Ei saanud ülevaatust salvestada: '+e.message));}
    finally{busy=false;}
  }
  return panel;
}
