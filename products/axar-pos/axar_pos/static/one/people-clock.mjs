// Clock evidence is separate from the cash drawer, and online only.
// The server picks the worker, location, instant and effective plan/pay source.
const storageOf=scope=>'axar.one.clock.pending:'+scope;
/** A press of this person whose answer never came: it is worked time that may be missing. */
export function clockUnsure(scope){try{return !!scope&&!!sessionStorage.getItem(storageOf(scope));}catch{return false;}}
export function clockPanel({api,el,stateBox,staffScope}) {
  const panel=el('section','manager-actions');panel.id='people-clock';
  const content=el('div');panel.append(el('h2','section-label','Minu tööaeg'),content);
  let busy=false,memoryPending=null;
  const scope=staffScope(),storage=storageOf(scope);
  const pending=()=>{try{return JSON.parse(sessionStorage.getItem(storage)||'null')||memoryPending;}catch{return memoryPending;}};
  const keep=value=>{memoryPending=value;try{if(value)sessionStorage.setItem(storage,JSON.stringify(value));else sessionStorage.removeItem(storage);}catch{}};
  const labels={start:'Alusta tööd',break_start:'Alusta pausi',break_end:'Lõpeta paus',end:'Lõpeta töö'};
  const states={off:'Tööaeg ei ole alustatud',working:'Tööl',break:'Pausil',elsewhere:'Tööaeg avatud teises kohas'};
  function btn(label,id,fn){const b=el('button','secondary-btn',label);b.type='button';b.id=id;b.addEventListener('click',fn);return b;}
  async function send(body){
    if(busy||staffScope()!==scope||!panel.isConnected)return;
    busy=true;keep(body);
    try{const {data}=await api('/api/v1/people/punches',{method:'POST',body});
      keep(null);if(!panel.isConnected||staffScope()!==scope)return;
      await refresh(data.state==='held'?'Registreeritud, kuid vajab juhataja ülevaatust.':'Tööaja sündmus salvestatud.');
    }catch(e){if(!panel.isConnected)return;
      // Never reuse a new key after unknown outcome. A definitive 4xx refuses
      // the request (apart from auth, which may have lost the earlier response).
      if([400,403,404,409,422].includes(e.status))keep(null);
      content.replaceChildren(stateBox('error',pending()?'Vastus jäi saamata. Proovi sama toimingut uuesti.':'Tööaja toimingut ei kinnitatud.'),btn('Proovi uuesti','clock-refresh',refresh));
    }finally{busy=false;}
  }
  async function refresh(message=''){
    if(!panel.isConnected||staffScope()!==scope)return;
    try{const {data:d}=await api('/api/v1/people/punches');if(!panel.isConnected||staffScope()!==scope)return;
      content.replaceChildren(el('strong',null,states[d.status]||'Kontrolli tööaega'));
      if(typeof message==='string'&&message)content.append(el('p','muted-p',message));
      const prev=pending();if(prev){content.append(el('p','muted-p','Eelmise toimingu vastus on kontrollimata.'),btn('Korda sama toimingut','clock-retry',()=>send(prev)));return;}
      if(d.status==='off'){
        const s=el('select');s.id='clock-job';s.setAttribute('aria-label','Amet või graafik');
        for(const [v,t] of [['','Amet veel täpsustamata'],...d.plans.map(p=>['plan:'+p.id,p.name+' · graafik']),...d.jobs.map(j=>['job:'+j.id,j.name])]){
          const o=el('option',null,t);o.value=v;s.append(o);}
        if(d.plans.length===1)s.value='plan:'+d.plans[0].id;
        content.append(s,btn(labels.start,'clock-start',()=>{const v=s.value;send({request_key:crypto.randomUUID(),kind:'start',...(v.startsWith('plan:')?{plan_revision_id:v.slice(5)}:v.startsWith('job:')?{position_id:v.slice(4)}:{})});}));
      }else if(d.status==='working'||d.status==='break'){
        for(const k of (d.status==='working'?['break_start','end']:['break_end','end']))content.append(btn(labels[k],'clock-'+k,()=>send({request_key:crypto.randomUUID(),kind:k})));
      }
      content.append(el('p','muted-p','Tööaeg vajab eraldi kinnitamist. See ei ava ega sulge rahasahtlit.'));
    }catch(e){if(panel.isConnected)content.replaceChildren(stateBox('warning','Tööaja serveri kinnitus puudub. Võrguühenduseta toimingut ei arvestata.'),btn('Värskenda','clock-refresh',refresh));}
  }
  queueMicrotask(()=>refresh());return panel;
}
