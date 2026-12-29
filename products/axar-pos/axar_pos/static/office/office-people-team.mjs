import { officeLabel } from './office-navigation.mjs';
// Operational team board only. No private HR, payroll or grant changes.
import { teamClock } from './office-team-clock.mjs';
import { teamPlanner } from './office-team-plan.mjs';
export function createPeopleTeamOffice({call,el,stateBox,button,field,errText,openCosts,canPlan}) {
  let day=null,place='',search='',group='places',generation=0,clockOpen=false;
  const text={published:'Avaldatud',draft:'Mustand',approved:'Kinnitatud',observed_working:'Tööl · registreeritud',
    observed_break:'Pausil · registreeritud',open:'Avatud',recorded_open:'Avatud käsikande järgi',unreviewed:'Kontrollimata',
    held:'Vajab selgitust',inconsistent:'Vastuolu',upcoming:'Tulekul',not_recorded:'Tööle tulek registreerimata',
    ended_unrecorded:'Lõppenud plaan · tööaeg registreerimata',observed:'Tööaja tõend olemas',different_job:'Tööaja amet erineb plaanist'};
  async function render(body) {
    const mine=++generation;body.replaceChildren(el('p','muted','Laadin meeskonda…'));
    try {
      const {data}=await call('/api/v1/admin/people/team-board'+(day?'?day='+day:''));
      if(mine!==generation||!body.isConnected)return;day=data.day;
      const title=el('h2','today-title',officeLabel('team-board'));const controls=el('div','inv-form people-form-grid');
      const date=el('input');date.type='date';date.id='team-date';date.value=day;
      date.addEventListener('change',()=>{day=date.value||day;render(body);});
      const filter=el('select');filter.id='team-location';for(const [v,t] of [['','Kõik lubatud müügikohad'],...data.locations.map(x=>[String(x.id),x.name])]){const o=el('option',null,t);o.value=v;filter.append(o);}filter.value=place;
      const query=el('input');query.id='team-search';query.type='search';query.value=search;query.placeholder='Töötaja või amet';
      const view=el('select');view.id='team-group';for(const [v,t] of [['places','Müügikohad ja ametid'],['employees','Kõik töötajad']]){const o=el('option',null,t);o.value=v;view.append(o);}view.value=group;
      const list=el('div');list.id='team-results';
      const planner=teamPlanner({call,el,stateBox,button,field,errText},data,()=>render(body));
      controls.append(field('Kuupäev',date),field('Müügikoht',filter),field('Otsi',query),field('Vaade',view),button('Värskenda','secondary-btn','team-refresh',()=>render(body)));
      if(openCosts&&canPlan?.())controls.append(button('Graafik ja tööaeg','secondary-btn','team-planning',()=>openCosts()));
      else if(planner.available)controls.append(button('Uus vahetus','primary-btn','team-plan-new',()=>planner.add(place)));
      body.replaceChildren(title,el('p','muted','Seis '+new Intl.DateTimeFormat('et-EE',{timeZone:data.timezone,hour:'2-digit',minute:'2-digit'}).format(new Date(data.as_of))+' · ainult kinnitatud serveriandmed. Registreerimata ei tähenda puuduvat töötajat.'),controls,planner.panel,list);
      if(!canPlan?.()&&Object.values(data.location_permissions||{}).some(p=>p.attendance_review||p.attendance_approve))body.append(teamClock({call,el,stateBox,button,field,errText},data,()=>render(body),{auto:clockOpen,onOpen:()=>{clockOpen=true;}}));
      if(!data.locations.length){list.append(stateBox('warning','Sulle ei ole praegu määratud ühtegi nähtavat müügikohta.'));return;}
      const employees=new Map(data.employees.map(x=>[x.id,x]));
      const names=new Map(data.locations.map(x=>[x.id,x.name]));
      const time=iso=>iso?new Intl.DateTimeFormat('et-EE',{timeZone:data.timezone,hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(iso)):'—';
      function card(r){
        const c=el('div','card');c.append(el('strong',null,employees.get(r.staff_id)?.name||''),el('p',null,(r.job||'Amet täpsustamata')+' · '+names.get(r.location_id)),el('p','muted',(r.kind==='plan'?'Plaan':r.kind==='clock'?'Kellast':'Tööaeg')+' '+time(r.start)+'–'+time(r.end)+' · '+(text[r.status]||r.status)));
        if(r.coverage)c.append(el('p',r.coverage==='not_recorded'?'notice':'muted',text[r.coverage]||r.coverage));
        if(r.plan_start)c.append(el('p','muted','Seotud graafik '+time(r.plan_start)+'–'+time(r.plan_end)));
        if(r.series_id&&canPlan?.())c.append(button('Ava vahetus','secondary-btn',null,()=>openCosts(r.series_id,day)));
        else if(r.kind==='plan'&&data.location_permissions?.[r.location_id]?.plan_draft&&employees.get(r.staff_id)?.assigned_location_ids.includes(r.location_id))c.append(button('Muuda vahetust','secondary-btn',null,()=>planner.edit(r.series_id)));
        return c;
      }
      function paint(){
        const q=search.trim().toLocaleLowerCase('et-EE');
        const rows=data.rows.filter(r=>(!place||String(r.location_id)===place)&&(!q||((employees.get(r.staff_id)?.name||'')+' '+(r.job||'')).toLocaleLowerCase('et-EE').includes(q)));
        list.replaceChildren();
        if(group==='employees'){
          const visible=data.employees.filter(e=>(!place||e.assigned_location_ids.includes(Number(place))||rows.some(r=>r.staff_id===e.id))&&(!q||e.name.toLocaleLowerCase('et-EE').includes(q)||rows.some(r=>r.staff_id===e.id)));
          for(const e of visible){const section=el('section','inv-form');section.append(el('h3',null,e.name));const own=rows.filter(r=>r.staff_id===e.id);section.append(...(own.length?own.map(card):[el('p','muted','Valitud päeval pole planeeritud ega registreeritud tööd.') ]));list.append(section);}
        }else for(const loc of data.locations.filter(x=>!place||String(x.id)===place)){
          const section=el('section','inv-form');section.append(el('h3',null,loc.name));
          const mine=rows.filter(r=>r.location_id===loc.id);const jobs=[...new Set(mine.map(r=>r.job||'Amet täpsustamata'))];
          const at=new Date(data.as_of);
          const isNow=r=>new Date(r.start)<=at&&(!r.end||new Date(r.end)>at);
          const planned=new Set(mine.filter(r=>r.kind==='plan'&&r.status==='published'&&isNow(r)).map(r=>r.staff_id)).size;
          const present=new Set(mine.filter(r=>['observed_working','observed_break','recorded_open'].includes(r.status)&&isNow(r)).map(r=>r.staff_id)).size;
          section.append(el('p','muted','Hetkel plaanis: '+planned+' · registreeritud: '+present));
          for(const job of jobs){section.append(el('h4',null,job));for(const r of mine.filter(r=>(r.job||'Amet täpsustamata')===job))section.append(card(r));}
          const without=data.employees.filter(e=>e.assigned_location_ids.includes(loc.id)&&!mine.some(r=>r.staff_id===e.id)&&(!q||e.name.toLocaleLowerCase('et-EE').includes(q)));
          if(without.length){section.append(el('h4',null,'Kohta määratud, vahetus puudub'));for(const e of without)section.append(el('p','muted',e.name));}
          if(!mine.length&&!without.length)section.append(el('p','muted','Plaan või tööaja tõend puudub.'));list.append(section);
        }
        if(!list.children.length)list.append(el('p','muted','Ühtegi sobivat töötajat ei leitud.'));
      }
      filter.addEventListener('change',()=>{place=filter.value;paint();});query.addEventListener('input',()=>{search=query.value;paint();});view.addEventListener('change',()=>{group=view.value;paint();});paint();
    }catch(e){if(mine===generation)body.replaceChildren(stateBox('error',errText(e)),button('Proovi uuesti','secondary-btn',null,()=>render(body)));}
  }
  return {render};
}
