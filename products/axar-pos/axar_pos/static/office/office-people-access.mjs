// Owner's editable PEOPLE rights; permissions and role scope are separate.
// Server remains authoritative: this UI cannot give a login or broaden role scope.
import { accessTemplatePanel } from "./office-people-access-templates.mjs";
const labels={team_view:'Meeskonna vaade',plan_draft:'Graafiku koostamine/muutmine',plan_publish:'Graafiku avaldamine/tühistamine',attendance_review:'Tööaja tõendite ülevaatus',attendance_approve:'Ülevaadatud tööaja kinnitamine'};
const modes=[['inherit','Rolli vaikimisi'],['allow','Lubatud'],['deny','Keelatud']];
const keys=Object.keys(labels);
export function createAccessEditor({call,el,stateBox,button,field,errText},staff) {
  const box=el('fieldset','staff-access');box.id='staff-people-access';
  const content=el('div'),msg=el('div');box.append(el('legend',null,'Õigused · '+staff.display_name),el('p','muted','Amet, sisselogimine ja kassad määratakse eraldi. Siin määrad PEOPLE toimingud inimese juba lubatud müügikohtades. Palga, lepingute ja omaniku õigusi see ei muuda.'),content,msg);
  let current=null,busy=false,key=null,last='';
  function dropdown(value){
    const select=el('select');for(const [v,t] of modes){const o=el('option',null,t);o.value=v;select.append(o);}select.value=value;return select;
  }
  async function load(){
    try{const {data}=await call('/api/v1/admin/staff/'+encodeURIComponent(staff.id)+'/people-access');if(!box.isConnected)return;current=data;draw();}
    catch(e){if(box.isConnected)msg.replaceChildren(stateBox('error',errText(e)));}
  }
  function draw(){
    content.replaceChildren();if(current.needs_review)content.append(stateBox('warning','Roll või töötaja olek muutus. Varasemad delegeeritud õigused on peatatud, kuni omanik nad uuesti üle vaatab.'));
    if(!current.editable)content.append(el('p','muted','Selle inimese PEOPLE õigused tulenevad olemasolevast rollist. Omaniku ligipääsu siin ei piirata; töötaja oma vaade on eraldi.'));
    const rows=[];
    for(const l of current.locations){
      const section=el('section','inv-form people-form-grid');section.append(el('h3',null,l.name));
      const inputs={};
      const preview=el('p','muted');
      for(const k of keys){const i=dropdown(l.rules[k]);i.id='people-right-'+l.location_id+'-'+k;i.disabled=!current.editable;inputs[k]=i;section.append(field(labels[k],i));}
      function effective(){
        let view=inputs.team_view.value==='deny'?false:inputs.team_view.value==='allow'||!current.needs_review;
        if(inputs.team_view.value==='inherit'&&current.editable)view=true; // newly saved inheritance is the ordinary manager default
        const draft=view&&inputs.plan_draft.value==='allow',publish=draft&&inputs.plan_publish.value==='allow';
        const chosen={team_view:view,plan_draft:draft,plan_publish:publish,attendance_review:view&&inputs.attendance_review.value==='allow',attendance_approve:view&&inputs.attendance_approve.value==='allow'};
        preview.textContent='Kehtivad praegu: '+keys.map(k=>labels[k]+': '+(l.effective[k]?'jah':'ei')).join(' · ');
        if(current.editable)preview.textContent+=' | Pärast salvestust: '+keys.map(k=>labels[k]+': '+(chosen[k]?'jah':'ei')).join(' · ');
      }
      for(const i of Object.values(inputs))i.addEventListener('change',effective);effective();section.append(preview);content.append(section);rows.push({l,inputs,effective});
    }
    if(!rows.length)content.append(el('p','muted','PEOPLE juhataja õiguste jaoks määra esmalt töötajale sobiv kontoriroll ja asukohad.'));
    if(current.editable&&rows.length){
      const presets=el('div','q-actions');for(const [label,vals] of [['Ainult vaatab',['allow','deny','deny','deny','deny']],['Koostab graafikut',['allow','allow','deny','deny','deny']],['Koostab ja avaldab',['allow','allow','allow','deny','deny']],['Tööaja ülevaataja',['allow','deny','deny','allow','deny']],['Tööaja kinnitaja',['allow','deny','deny','deny','allow']]]){
        presets.append(button(label,'secondary-btn',null,()=>{for(const r of rows){keys.forEach((k,i)=>r.inputs[k].value=vals[i]);r.effective();}}));}
      content.prepend(el('p','muted','Kiirvalik rakendab eelistuse kõigile lubatud kohtadele; täpsusta vajadusel iga koht eraldi.'),presets);
      const templates=accessTemplatePanel({call,el,stateBox,button,field,errText},labels,current.locations,(values,place)=>{
        for(const r of rows.filter(r=>place==='all'||String(r.l.location_id)===place)){
          for(const k of keys)r.inputs[k].value=values[k]||'inherit';r.effective();
        }
      });
      content.append(templates);
      const reason=el('input');reason.id='people-right-reason';reason.maxLength=300;
      content.append(field('Õiguste muutmise põhjus',reason),button('Salvesta õigused','primary-btn','people-right-save',async()=>{
        if(busy)return;if(reason.value.trim().length<3){msg.replaceChildren(stateBox('error','Lisa muutmise põhjus.'));return;}
        const rules=rows.map(r=>({location_id:r.l.location_id,...Object.fromEntries(keys.map(k=>[k,r.inputs[k].value]))}));
        const body={expected_revision:current.revision,expected_staff_version:current.staff_version,rules,note:reason.value.trim()};
        const encoded=JSON.stringify(body);if(encoded!==last){last=encoded;key=crypto.randomUUID();}
        busy=true;
        try{const {data}=await call('/api/v1/admin/staff/'+encodeURIComponent(staff.id)+'/people-access',{method:'PUT',body:{...body,request_key:key}});current=data;last='';key=null;draw();msg.replaceChildren(stateBox('ok','Õigused salvestatud. Kehtivad õigused on näha ülal.'));}
        catch(e){msg.replaceChildren(stateBox('error',errText(e)));}finally{busy=false;}
      }));
    }
    if(current.role_baseline?.length){
      const inherited=el('details');inherited.append(el('summary',null,'Olemasoleva rolli põhiõigused (muud moodulid)'));
      const gates={'catalog.read':'Tooted: lugemine',sale:'Müük','sales.read':'Müügiarved: lugemine',drawer:'Kassasahtel','refund.request':'Tagastuse taotlus',reports:'Aruanded',orders:'Tellimused','kitchen.read':'Köök: vaatamine','kitchen.update':'Köök: muutmine',admin:'Kontor',inventory:'Ladu',receivables:'Nõuded','catalog.write':'Tootekaart: muutmine','pricing.approve':'Hinna kinnitamise alus','ai.review':'AI ettepanekud: ülevaatus'};
      inherited.append(el('p','muted','Need on senise rolli baastaseme õigused, mitte siin muudetavad õigused. Kassaseadme, ettevõtte, asukoha ja konkreetse tegevuse lisakontrollid jäävad kehtima.'));
      for(const row of current.role_baseline)inherited.append(el('h3',null,row.name),el('p','muted',row.role_gates.map(k=>gates[k]||k).join(' · ')));
      content.append(inherited);
    }
    if(current.history.length){
      const details=el('details');details.append(el('summary',null,'Õiguste ajalugu'));
      for(const r of current.history){const section=el('section');section.append(el('strong',null,'Versioon '+r.revision+(r.invalidated?' · peatatud':'')),el('p','muted',r.created_at+' · '+(r.actor_name||'')+' · '+r.note));
        for(const v of r.rules){const name=current.locations.find(l=>l.location_id===v.location_id)?.name||'Koht '+v.location_id;section.append(el('p','muted',name+' · '+keys.map(k=>labels[k]+': '+(modes.find(x=>x[0]===v[k])?.[1]||'—')).join(' · ')));}
        details.append(section);
      }content.append(details);
    }
  }
  queueMicrotask(load);return box;
}
