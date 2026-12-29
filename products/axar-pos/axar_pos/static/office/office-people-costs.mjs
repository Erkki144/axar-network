import { officeLabel } from './office-navigation.mjs';
// PEOPLE owner view. No payroll payment, rates are explicit management inputs.
import { clockReviewPanel } from './office-people-clock-review.mjs';
import { formatEuro, parseEuroInput } from '../one/format.mjs';
import { contractPanel } from './office-people-contracts.mjs';

const API = '/api/v1/admin/people';
const ZONE = 'Europe/Tallinn';
const format = new Intl.DateTimeFormat('sv-SE', { timeZone: ZONE, year:'numeric', month:'2-digit',
  day:'2-digit', hour:'2-digit', minute:'2-digit', hourCycle:'h23' });
const wall = iso => iso ? format.format(new Date(iso)).replace(' ', 'T') : '';
const exactFormat=new Intl.DateTimeFormat('sv-SE',{timeZone:ZONE,year:'numeric',month:'2-digit',
  day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
const localNorm=v=>v?.length===16?v+':00':v;
const wallExact=iso=>iso?exactFormat.format(new Date(iso)).replace(' ','T'):'';
const displayWall=iso=>wallExact(iso).replace(/:00$/,'');
// Match actual instants to the entered local wall time, never silently assume
// a missing/ambiguous DST hour. User can enter a different or split time.
function instant(value) {
  if (!value) return null;
  value=localNorm(value);
  const naive = Date.parse(value + 'Z');
  if (!Number.isFinite(naive)) throw Error('Vigane kuupäev või kellaaeg.');
  const found = [];
  for (let offset=-14*60; offset<=14*60; offset+=15) {
    const dt = new Date(naive - offset*60000);
    if (wallExact(dt.toISOString()) === value) found.push(dt.toISOString());
  }
  if (found.length !== 1) throw Error('See kellaaeg on ajamuutuse tõttu ebaselge või puudub. Jaga vahetus üheselt määratud osadeks.');
  return found[0];
}
function exactOrOriginal(value,original) {
  if(original&&localNorm(value)===wallExact(original))return original;
  return instant(value);
}
function money(value, signed=false) {
  const x = String(value).trim(); const neg = signed && x.startsWith('-');
  const cents = parseEuroInput(neg ? x.slice(1) : x);
  if (cents === null) throw Error('Sisesta summa eurodes, kuni kaks komakohta.');
  return neg ? -cents : cents;
}
const statusText = {draft:'Mustand', approved:'Kinnitatud', cancelled:'Tühistatud',
  missing:'Puudub', estimated:'Hinnang', estimate:'Hinnang', confirmed:'Kinnitatud sisend',
  confirmed_input:'Kinnitatud sisend', observed_working:'Tööl · kellast', observed_break:'Pausil · kellast', incomplete:'Puudulik', working:'Tööl', on_break:'Pausil', working_elsewhere:'Teises kohas/ametis', not_recorded:'Tööle tulek registreerimata'};
const eur = n => n == null ? 'Puudub' : formatEuro(n);
const plusDays=(day,n)=>{const d=new Date(day+'T00:00:00Z');d.setUTCDate(d.getUTCDate()+n);return d.toISOString().slice(0,10);};
const weekStart=day=>{const d=new Date(day+'T00:00:00Z');return plusDays(day,-((d.getUTCDay()+6)%7));};
const hrs = n => n == null ? 'Puudub' : (n/3600).toLocaleString('et-EE',{maximumFractionDigits:2})+' h';

export function createPeopleCostsOffice({call,el,stateBox,button,field,errText,canClock,canContracts}) {
  let day = null, weekDay = null, generation=0;
  let afterSave = null, rosterSearch='', rosterLocation='',pendingOpen=null;
  const pendingWrites=new WeakSet();
  const input=(id,type='text',value='')=>{const x=el('input');x.id=id;x.type=type;if(type==='datetime-local')x.step='1';x.value=value;return x;};
  const select=(id,options,value)=>{const x=el('select');x.id=id;for(const [v,t] of options){const o=el('option',null,t);o.value=String(v);x.append(o);}if(value!=null)x.value=String(value);return x;};
  const names=(people,id)=>people.find(x=>String(x.id)===String(id))?.display_name || id;
  const placeName=(locations,id)=>locations.find(x=>String(x.id)===String(id))?.name || id;
  const title=(t)=>el('h2','today-title',t);
  function table(headers, data, id) {
    const box=el('div','report-scroll people-report-scroll'), t=el('table','report-table people-table');t.id=id;
    const h=el('tr');for(const v of headers){const th=el('th',null,v);th.scope='col';h.append(th);}
    const head=el('thead');head.append(h);const body=el('tbody');
    for(const values of data){const tr=el('tr');for(const [i,v] of values.entries()){const td=el('td');td.dataset.label=headers[i]||'';if(v instanceof Node)td.append(v);else {td.textContent=String(v??'');if (typeof v==='string' && (v.includes('€')||v.endsWith(' h')||v.endsWith('%'))) td.classList.add('people-number');}tr.append(td);}body.append(tr);}
    t.append(head,body);box.append(t);return box;
  }
  function saveForm(form,label,id,read,path,body,section) {
    const msg=el('div');let last='',key=null,busy=false;
    const translate=e=>{
      const pairs=[
        ['one person cannot work overlapping locations/jobs','Sellel töötajal on samal ajal juba teine vahetus. Muuda kellaaega või olemasolevat vahetust.'],
        ['split work at the effective pay change','Palgatingimus muutub vahetuse sees. Jaga vahetus kaheks.'],
        ['reason required to correct approved work','Kinnitatud tööaja muutmiseks lisa paranduse põhjus.'],
        ['shift end must follow start','Vahetuse lõpp peab olema algusest hilisem.'],
        ['actual work cannot be in the future','Tegelikku tööaega ei saa tulevikku sisestada. Kasuta graafikut.'],
        ['work changed; refresh before saving','Vahetust muudeti vahepeal. Värskenda andmeid ja vaata muudatus üle.'],
        ['result evidence changed; refresh and review the new amount','Päeva andmed muutusid. Värskenda ja kontrolli uus summa enne kinnitamist.'],
        ['finish open attendance before closing the result','Lõpeta registreeritud avatud tööaeg enne päeva kinnitamist.'],
        ['actual attendance exists; cannot declare no work','Töötunnid on juba registreeritud. Nulltööaega ei saa kinnitada.'],
        ['late work conflicts with no-work declaration','Registreeriti hilinenud tööaeg. Võta nulltööaja kinnitus tagasi ja kontrolli tulemust.']
      ];
      return pairs.find(([from])=>e.message?.includes(from))?.[1]||errText(e);
    };
    const b=button(label,'primary-btn',id,async()=>{
      if(busy||pendingWrites.has(body))return;let data;
      try{data=read();}catch(e){msg.replaceChildren(stateBox('error',e.message));return;}
      const encoded=JSON.stringify(data);
      if(encoded!==last){last=encoded;key=crypto.randomUUID();}
      // A successful write refreshes this whole view. Until it has finished,
      // do not let the next form be edited and then replaced by that refresh.
      // Preserve controls that were already disabled for business reasons.
      busy=true;pendingWrites.add(body);body.setAttribute('aria-busy','true');
      const controls=[...body.querySelectorAll('button,input,select,textarea')].filter(c=>!c.disabled);
      controls.forEach(c=>{c.disabled=true;});
      const saving=el('p','muted','Salvestan…');saving.setAttribute('role','status');msg.replaceChildren(saving);
      try{await call(API+path,{method:'POST',body:{...data,request_key:key}});key=null;last='';
        if(body.isConnected){afterSave=typeof section==='function'?section():section;await render(body);}}
      catch(e){if(body.isConnected)msg.replaceChildren(stateBox('error',translate(e)));}
      finally{busy=false;pendingWrites.delete(body);body.removeAttribute('aria-busy');controls.forEach(c=>{if(c.isConnected)c.disabled=false;});}
    });
    b.type='button';form.append(b,msg);return b;
  }
  async function render(body) {
    const mine=++generation;
    body.replaceChildren(el('div','section-label',officeLabel('people-costs')),el('p','muted','Laadin…'));
    try {
      if(!day){const {data}=await call('/api/v1/admin/today');day=data.business_date;}
      const q='?business_date='+encodeURIComponent(day), monday=weekStart(weekDay||day);
      const [{data:staff},{data:places},{data:terms},{data:work},{data:costs},{data:result},{data:week},{data:recurring},{data:pubStatus},{data:authConfig},{data:sharedCosts},{data:positions},{data:planning}]=await Promise.all([
        call('/api/v1/admin/staff'),call('/api/v1/admin/locations'),call(API+'/terms'),
        call(API+'/work'+q),call(API+'/day-costs'+q),call(API+'/day-result'+q),
        call(API+'/work?business_date='+monday+'&days=7&calendar=true'),call(API+'/recurring-costs'),call(API+'/portal-status'),call('/api/v1/auth/config'),call(API+'/shared-costs?period='+day.slice(0,7)+'-01'),call(API+'/positions'),call(API+'/planning-settings')]);
      if(mine!==generation||!body.isConnected)return;
      const locations=places.locations, people=staff.filter(x=>x.active);
      const date=input('people-date','date',day);date.addEventListener('change',()=>{day=date.value||day;weekDay=day;render(body);});
      const head=el('div','inv-head'); head.append(el('div','section-label',officeLabel('people-costs')),field('Äripäev',date),
        button('Värskenda','secondary-btn','people-refresh',()=>render(body)));
      const quick=el('nav','people-quick');quick.setAttribute('aria-label',officeLabel('people-costs')+' – vaated');
      for(const [label,anchor] of [['Ülevaade','result'],['Nädalagraafik','week'],['Tegelik tööaeg','work'],['Palgatingimused','pay'],['Töötaja ligipääs','portal'],['Kulud','cost'],['Jagatud kulud','shared'],['Päevakinnitus','close'],['Seadistused','settings']]){
        quick.append(button(label,'secondary-btn','people-nav-'+anchor,()=>body.querySelector('#people-section-'+anchor)?.scrollIntoView({block:'start'})));
      }
      if(canClock?.())quick.append(button('Kella ülevaatus','secondary-btn','people-nav-clock',()=>body.querySelector('#people-section-clock')?.scrollIntoView({block:'start'})));
      if(canContracts?.())quick.append(button('Lepingud','secondary-btn','people-nav-contracts',()=>body.querySelector('#people-section-contracts')?.scrollIntoView({block:'start'})));
      const resultHead=title('Müügikoha päevatulemus'); resultHead.id='people-section-result';
      body.replaceChildren(head,quick,el('p','muted','Juhtimisarvestus, mitte lõplik palgaarvestus. Müük käibemaksuta; kulu puudumisel kasumit ei oletata.'),resultHead);
      if(canClock?.())body.insertBefore(clockReviewPanel({call,el,stateBox,button,field},day,staff,locations,positions,()=>{afterSave='work';return render(body);}),resultHead);
      if(canContracts?.() && staff.length)body.insertBefore(contractPanel({call,el,stateBox,button,field},staff,terms),resultHead);
      const totals=el('dl','shift-figures people-summary');
      const incomplete=result.places.filter(r=>r.operating_result_cents==null).length;
      const unallocated=Object.values(result.shared_unallocated||{}).reduce((a,b)=>a+b,0);
      const unallocatedExists=(result.shared_cost_sources||[]).some(v=>v.unallocated_cents!==0);
      function total(key){return result.places.every(r=>r[key]!=null)?result.places.reduce((sum,r)=>sum+r[key],0):null;}
      for(const [label,value] of [['Netomüük',eur(total('net_revenue_cents'))],['Tööjõukulu',eur(total('labour_cents'))],
          ['Päevatulemus',incomplete?incomplete+' koha andmed puuduvad':unallocatedExists?'Jaotus puudulik':eur(total('operating_result_cents'))],['Jaotamata jagatud kulu',eur(unallocated)]]){
        const box=el('div','fig');box.append(el('dt',null,label),el('dd',null,value));totals.append(box);}
      body.append(totals,table(['Koht','Müük KM-ta','Kaubakulu','Tööjõukulu','Rent','Muud kulud','Laokadu','Tulemus','Seis'],result.places.map(r=>[
        r.name,eur(r.net_revenue_cents),eur(r.cogs_cents),eur(r.labour_cents),
        eur(r.rent_cents)+(r.rent_source==='recurring'?' · hinnang':''),eur(r.other_cents),eur(r.stock_loss_cents),
        eur(r.operating_result_cents),r.clock_pending_count?'Kella tõendid üle vaatamata':r.zero_work_conflict?'Tööaja vastuolu':r.last_close&&r.last_close.snapshot.review_hash===r.review_hash?
          (r.last_close.status==='confirmed'?'Kinnitatud':'Kinnitatud hinnang'):r.last_close?'Muudetud pärast kinnitamist':statusText[r.status]||r.status]),'people-result'));
      if(result.shared_cost_sources?.length) body.append(title('Jagatud kulud päevaks'),
        table(['Koht','Jagatud rent','Jagatud muud kulud'],result.places.map(r=>[r.name,eur(r.shared_rent_cents),eur(r.shared_other_cents)]),'people-shared-day'),
        el('p','muted',unallocatedExists?'Osa kulust ei ole veel müügikohtadele määratud. Koha tulemus ei sisalda jaotamata osa.':'Jagatud kulud lisanduvad üks kord oma koha otsestele kuludele.'));
      body.append(title('Kes praegu tööl'),
        result.staffing.length?table(['Koht','Töötaja','Amet','Alates','Seis'],result.staffing.map(r=>[
          r.place,r.name,r.position,wall(r.starts_at),(r.plan_publication==='draft'?'Avaldamata mustand · ':r.plan_publication==='published'?'Avaldatud · ':'')+(statusText[r.status]||r.status)]),'people-live-staff'):
          el('p','muted','Hetkel registreeritud töölolijad või pooleliolevad plaanitud vahetused puuduvad; see ei tõesta, et kedagi pole tööl.'));
      body.append(title('Tööjõu koormus: tegelik vs plaan'),
        table(['Koht','Töötanud inimesi','Tegelik tööaeg','Plaan tänaseks (k.a mustandid)','Plaan samaks ajaks','Plaanikulu','Müük/töötund','Tööjõu %'],result.places.map(r=>[
        r.name,r.staff_count??'Puudub',hrs(r.paid_seconds),hrs(r.planned_paid_seconds),hrs(r.planned_to_now_seconds),eur(r.planned_labour_cents),
        eur(r.sales_per_labour_hour_cents),r.labour_share_bp==null?'Puudub':(r.labour_share_bp/100).toLocaleString('et-EE')+'%']),'people-labour'));
      if(result.places.some(r=>r.missing.length))body.append(el('p','muted','Puuduvad andmed tähendavad, et tulemus ei ole veel arvutatav. Positiivne või negatiivne tulemus on hinnang, kuni kulud on kinnitatud.'));

      if(!people.length){body.append(stateBox('warning','Töötajaid pole registris. Kulude arvestus ja nulltööaja ülevaatus on siiski võimalik.'));
        for(const id of ['pay','portal','work','week']){const b=body.querySelector('#people-nav-'+id);if(b)b.disabled=true;}
      }

      const settingsHead=title('PEOPLE seadistused');settingsHead.id='people-section-settings';body.append(settingsHead);
      const jf=el('div','inv-form people-form-grid people-settings-form'),newJob=input('people-position-name');
      body.append(el('p','muted','Amet kirjeldab tööd. See ei anna kassa ega kontori õigusi. Nime muutmisel jääb ajalooline tööaeg alles.'));
      jf.append(field('Uus ametinimetus',newJob));
      saveForm(jf,'Lisa amet','people-position-create',()=>({name:newJob.value.trim()}),'/positions',body,'settings');
      body.append(jf);
      const amend=el('div','inv-form people-form-grid people-settings-form'),currentName=input('people-position-edit-name'),activeJob=el('input'),jobMsg=el('div');
      activeJob.type='checkbox';activeJob.id='people-position-active';amend.hidden=true;
      let editingJob=null;
      const saveJob=button('Salvesta ameti muudatus','primary-btn','people-position-save',async()=>{
        if(!editingJob)return;saveJob.disabled=true;
        try{await call(API+'/positions/'+editingJob.id,{method:'PUT',body:{name:currentName.value.trim(),active:activeJob.checked,expected_revision:editingJob.revision}});
          afterSave='settings';await render(body);}catch(e){jobMsg.replaceChildren(stateBox('error',errText(e)));}finally{saveJob.disabled=false;}
      });
      amend.append(field('Ameti uus nimi',currentName),field('Aktiivne (lubatud uutele vahetustele)',activeJob),saveJob,button('Loobu','secondary-btn','people-position-cancel',()=>{editingJob=null;amend.hidden=true;jobMsg.replaceChildren();}),jobMsg);
      body.append(table(['Amet','Varasemad nimed','Olek',''],positions.map(p=>[p.name,p.aliases.join(', ')||'—',p.active?'Aktiivne':'Arhiveeritud',
        button('Muuda','secondary-btn',null,()=>{editingJob=p;currentName.value=p.name;activeJob.checked=p.active;amend.hidden=false;currentName.focus();})]),'people-positions'),amend);
      const config=el('div','inv-form people-form-grid people-settings-form'),fmtMinute=n=>String(Math.floor(n/60)).padStart(2,'0')+':'+String(n%60).padStart(2,'0'),
        defaultStart=input('people-default-start','text',fmtMinute(planning.default_start_minutes)),
        defaultDuration=input('people-default-duration','number',String(planning.default_duration_minutes/60)),configMsg=el('div');
      defaultStart.placeholder='HH:MM';defaultStart.maxLength=5;defaultDuration.min='0.25';defaultDuration.max='24';defaultDuration.step='0.25';
      const saveDefaults=button('Salvesta vaikeseaded','primary-btn','people-default-save',async()=>{
        const raw=defaultStart.value.trim(),[h,m]=raw.split(':').map(Number),mins=Number(defaultDuration.value)*60;
        if(!/^(?:[01]?[0-9]|2[0-3]):[0-5][0-9]$/.test(raw)||!Number.isInteger(mins)||mins<1||mins>1440){configMsg.replaceChildren(stateBox('error','Kontrolli algusaega ja kestust.'));return;}
        saveDefaults.disabled=true;try{await call(API+'/planning-settings',{method:'PUT',body:{default_start_minutes:h*60+m,default_duration_minutes:mins,expected_revision:planning.revision}});
          afterSave='settings';await render(body);}catch(e){configMsg.replaceChildren(stateBox('error',errText(e)));}finally{saveDefaults.disabled=false;}
      });
      config.append(field('Uue vahetuse vaikealgus (24 h)',defaultStart),field('Vahetuse vaikekestus tundides',defaultDuration),saveDefaults,configMsg);
      body.append(title('Graafiku vaikeseaded'),el('p','muted','Praegu: '+fmtMinute(planning.default_start_minutes)+' · '+(planning.default_duration_minutes/60).toLocaleString('et-EE')+' h. Vaikeseaded täidavad ainult uusi mustandeid.'),config);
      function defaultWindow(d){const first=new Date(d+'T00:00Z');first.setUTCMinutes(planning.default_start_minutes);
        const end=new Date(first.getTime()+planning.default_duration_minutes*60000);return [first.toISOString().slice(0,16),end.toISOString().slice(0,16)];}
      const nameKey=name=>name.trim().normalize('NFC').toLocaleLowerCase('et-EE');
      const knownPosition=name=>positions.find(p=>[p.name,...(p.aliases||[])].some(n=>nameKey(n)===nameKey(name)));
      const jobList=el('datalist');jobList.id='people-known-jobs';
      function updateJobOptions(){jobList.replaceChildren();for(const p of positions.filter(p=>p.active).sort((a,b)=>a.name.localeCompare(b.name,'et-EE'))){
        const o=el('option');o.value=p.name;jobList.append(o);}}
      updateJobOptions();body.append(jobList);
      function jobField(label,box,buttonId){
        const wrap=el('div','people-job-field'),msg=el('div');box.setAttribute('list',jobList.id);
        const create=button('Lisa amet registrisse','secondary-btn',buttonId,async()=>{
          const name=box.value.trim();if(!name||name==='*'||knownPosition(name))return;
          create.disabled=true;try{const {data}=await call(API+'/positions',{method:'POST',body:{name,request_key:crypto.randomUUID()}});
            positions.push({...data,aliases:[]});updateJobOptions();box.value=data.name;sync();msg.replaceChildren(stateBox('ok','Amet lisatud. Jätka sisestamist.'));
          }catch(e){msg.replaceChildren(stateBox('error',errText(e)));}finally{create.disabled=false;}
        });
        function sync(){const name=box.value.trim();create.hidden=!name||name==='*'||!!knownPosition(name);}
        box.addEventListener('input',sync);wrap.append(field(label,box),create,msg);sync();return wrap;
      }
      function selectedJob(name,previous){
        const p=knownPosition(name);
        if(!p)throw Error('Amet puudub registrist. Lisa see eraldi nupuga või vali olemasolev amet.');
        if(!p.active&&previous?.position_id!==p.id)throw Error('Amet on arhiveeritud. Vali aktiivne amet.');
        return p.id;
      }
      if(!locations.length){body.append(stateBox('warning','Lisa müügikoht olemasolevasse registrisse, et graafikut ja kulusid hallata.'));return;}
      const peopleOpts=people.map(s=>[s.id,s.display_name]), locOpts=locations.map(l=>[l.id,l.name]);
      if(people.length){
      const pubs=new Map(pubStatus.map(r=>[r.series_id,r]));
      const portalHead=title('Töötaja isiklik ligipääs');portalHead.id='people-section-portal';body.append(portalHead);
      const portalBox=el('div','inv-form people-form-grid');
      body.append(portalBox);
      portalBox.append(el('p','muted','Töötaja näeb telefonis ainult oma avaldatud graafikut ja registreeritud tööaega. Kutse ei anna kontori ega kassa õigusi.'));
      if(authConfig.mode==='server'){
        const ps=select('people-invite-staff',peopleOpts),email=input('people-invite-email','email'),inviteResult=el('div');
        portalBox.append(field('Töötaja',ps),field('Isiklik e-post',email),inviteResult);
        const generate=button('Loo 24 h kutse','primary-btn','people-invite-create',async()=>{
          if(!email.value.trim()||!email.checkValidity()){inviteResult.replaceChildren(stateBox('error','Sisesta kehtiv e-posti aadress.'));return;}
          generate.disabled=true;inviteResult.replaceChildren();
          try{const {data}=await call(API+'/portal-invites',{method:'POST',body:{staff_id:ps.value,email:email.value.trim()}});
            const link=location.origin+'/people/#'+new URLSearchParams({tenant:data.tenant_id,email:data.email,code:data.code});
            const linkField=input('people-invite-link','text',link);linkField.readOnly=true;
            inviteResult.append(el('p','muted','Ühekordne kutse on valmis. Jaga ainult selle töötajaga; AXAR ei saada e-kirja automaatselt.'),field('Kutse link',linkField),
              button('Kopeeri kutse','secondary-btn','people-invite-copy',async()=>{try{await navigator.clipboard.writeText(link);}catch{linkField.select();}}));
          }catch(e){inviteResult.replaceChildren(stateBox('error',errText(e)));}finally{generate.disabled=false;}
        });portalBox.append(generate);
      }else portalBox.append(el('p','muted','Kutse loomine on lubatud ainult päris turvalise kontori sisselogimisega, mitte demorežiimis.'));
      const planState=r=>{if(r.kind!=='plan')return statusText[r.status];const p=pubs.get(r.series_id);
        if(r.status==='draft')return p?'Mustand; vana avaldatud v'+p.revision:'Mustand';
        if(r.status==='cancelled')return p?.acknowledged_at?'Tühistamine kinnitatud':'Tühistatud';
        return p?.acknowledged_at?'Töötaja kinnitas':'Avaldatud · kinnitamata';};
      // Pay agreement and effective date.
      const payHead=title('Palgatingimused');payHead.id='people-section-pay';body.append(payHead);
      const tf=el('div','inv-form people-form-grid'), person=select('people-term-staff',peopleOpts), loc=select('people-term-place',[['','Kogu ettevõte'],...locOpts]),
        pos=input('people-term-job','text','*'), kind=select('people-term-kind',[['hourly','Tunnipalk'],['monthly','Kuupalk']]),
        effective=input('people-term-effective','datetime-local',day+'T00:00'), amount=input('people-term-gross'),
        burden=input('people-term-burden'), minutes=input('people-term-month-minutes','number');minutes.min='0.25';minutes.step='0.25';
      tf.append(field('Töötaja',person),field('Koht (kuupalk: kogu ettevõte)',loc),jobField('Amet (* = baastingimus)',pos,'people-term-job-create'),
        field('Tasuliik',kind),field('Kehtib alates — Eesti aeg',effective),field('Bruto €/h või €/kuu',amount),
        field('Tööandja kogukulu % brutost (valikuline)',burden),field('Kuupalga arvestuslikud töötunnid kuus (nt 160)',minutes));
      const updateTerm=()=>{minutes.disabled=kind.value!=='monthly';if(kind.value==='monthly'){loc.value='';pos.value='*';}loc.disabled=kind.value==='monthly';};
      kind.addEventListener('change',()=>{updateTerm();pos.dispatchEvent(new Event('input'));});loc.addEventListener('change',()=>{pos.value=loc.value?'': '*';pos.dispatchEvent(new Event('input'));});updateTerm();
      saveForm(tf,'Salvesta uus palgatingimus','people-term-save',()=>({staff_id:person.value,location_id:loc.value?Number(loc.value):null,
        position:pos.value.trim()||'*',position_id:loc.value?selectedJob(pos.value,null):null,kind:kind.value,effective_at:instant(effective.value),gross_cents:money(amount.value),
        employer_cost_bp:burden.value.trim()?money(burden.value):null,
        monthly_paid_minutes:kind.value==='monthly'?Number(minutes.value)*60:null}),'/terms',body,'pay');
      body.append(tf,table(['Töötaja','Koht','Amet','Alates','Tasu','Tööandja kulu %'],terms.map(r=>[
        names(staff,r.staff_id),r.location_id?placeName(locations,r.location_id):'Kogu ettevõte',r.position,wall(r.effective_at),
        eur(r.gross_cents)+(r.kind==='hourly'?'/h':'/kuu'),r.employer_cost_bp==null?'Puudub':String(r.employer_cost_bp/100)]),'people-terms'));
      // Separately recorded planned work and actual attendance.
      const workHead=title('Töögraafik ja tegelik tööaeg');workHead.id='people-section-work';body.append(workHead);
      const wf=el('div','inv-form people-form-grid'), wp=select('people-work-staff',peopleOpts), wl=select('people-work-place',[['','Vali müügikoht'],...locOpts]), job=input('people-work-job'),
        wk=select('people-work-kind',[['plan','Graafik'],['attendance','Tegelik töö']]),
        ws=select('people-work-status',[['draft','Mustand'],['approved','Kinnita'],['cancelled','Tühista']]),
        wstart=input('people-work-start','datetime-local',defaultWindow(day)[0]), wend=input('people-work-end','datetime-local',defaultWindow(day)[1]),
        reason=input('people-work-reason'), breaks=el('div');let edited=null, fromWeek=false;const breakOriginals=new WeakMap();
      const editorTitle=el('p','people-editor-title','Uus vahetus');editorTitle.id='people-edit-title';
      function addBreak(start='',end='',paid=false,original=null) {const a=input('','datetime-local',start),b=input('','datetime-local',end),r=el('div','inv-form'),c=el('input');
        c.type='checkbox';c.checked=paid;
        r.append(field('Paus algab',a),field('Paus lõpeb',b),field('Tasustatud paus',c),button('Eemalda paus','secondary-btn',null,()=>r.remove()));
        r.dataset.break='1';if(original)breakOriginals.set(r,original);breaks.append(r);}
      const updateWorkLabels=()=>{ws.options[1].textContent=wk.value==='plan'?'Avalda töötajale':'Kinnita tööaeg';ws.options[2].textContent=wk.value==='plan'?'Tühista vahetus':'Tühista tööaeg';};
      wk.addEventListener('change',updateWorkLabels);updateWorkLabels();
      wf.append(editorTitle,field('Töötaja',wp),field('Koht',wl),jobField('Amet',job,'people-work-job-create'),field('Liik',wk),field('Olek',ws),
        field('Algus — Eesti aeg',wstart),field('Lõpp (tegelik avatud töö võib olla tühi)',wend),breaks,
        button('Lisa paus','secondary-btn','people-break-add',()=>addBreak()),field('Paranduse põhjus',reason));
      saveForm(wf,'Salvesta vahetus','people-work-save',()=>{if(!wl.value||!job.value.trim())throw Error('Vali müügikoht ja sisesta amet.');return {staff_id:wp.value,location_id:Number(wl.value),position:job.value.trim(),position_id:selectedJob(job.value,edited),
        kind:wk.value,status:ws.value,starts_at:exactOrOriginal(wstart.value,edited?.starts_at),ends_at:exactOrOriginal(wend.value,edited?.ends_at),
        breaks:[...breaks.children].map(r=>{const [a,b,c]=r.querySelectorAll('input'),original=breakOriginals.get(r);return {start:exactOrOriginal(a.value,original?.start),end:exactOrOriginal(b.value,original?.end),paid:c.checked};}),
        series_id:edited?.series_id||null,expected_revision:edited?.revision||0,correction_note:reason.value.trim()};},'/work',body,()=>fromWeek?'week':'work');
      body.append(wf);
      function resetEditor(personId=peopleOpts[0][0],d=day,kind='plan') {
        edited=null;fromWeek=false;wp.disabled=false;wk.disabled=false;wp.value=personId;wk.value=kind;ws.value='draft';
        [wstart.value,wend.value]=defaultWindow(d);wl.value='';job.value='';reason.value='';breaks.replaceChildren();
        editorTitle.textContent='Uus vahetus';cancelEdit.hidden=true;updateWorkLabels();job.dispatchEvent(new Event('input'));
      }
      const cancelEdit=button('Loobu muutmisest','secondary-btn','people-work-cancel',()=>resetEditor());cancelEdit.hidden=true;wf.append(cancelEdit);

      const editWork=r=>{edited=r;fromWeek=false;editorTitle.textContent='Muudad vahetust · '+names(staff,r.staff_id);cancelEdit.hidden=false;wp.value=r.staff_id;wp.disabled=true;wk.value=r.kind;wk.disabled=true;updateWorkLabels();wl.value=String(r.location_id);job.value=r.position;job.dispatchEvent(new Event('input'));
        ws.value=r.status;wstart.value=wallExact(r.starts_at);wend.value=wallExact(r.ends_at);reason.value='';breaks.replaceChildren();
        r.breaks.forEach(b=>addBreak(wallExact(b.start),wallExact(b.end),b.paid,b));wf.scrollIntoView({block:'start'});};
      const history=el('section','inv-form');history.id='people-work-history';history.hidden=true;
      let historyGeneration=0;
      async function showHistory(r){
        const g=++historyGeneration;history.hidden=false;history.replaceChildren(el('p','muted','Laadin versiooniajalugu…'));
        try{const {data:versions}=await call(API+'/work-history/'+encodeURIComponent(r.series_id));
          if(g!==historyGeneration||!history.isConnected)return;
          history.replaceChildren(title('Vahetuse versiooniajalugu · '+names(staff,r.staff_id)),
            table(['Versioon','Olek','Koht / amet','Algus','Lõpp','Pausid','Muutmise põhjus','Salvestatud'],versions.map(v=>[
              v.revision,statusText[v.status]||v.status,placeName(locations,v.location_id)+' · '+v.position,
              displayWall(v.starts_at),displayWall(v.ends_at)||'—',v.breaks.map(b=>displayWall(b.start)+'–'+displayWall(b.end)+' '+(b.paid?'tasustatud':'tasustamata')).join('; '),
              v.correction_note,displayWall(v.created_at)]),'people-work-history-table'),
            button('Sulge ajalugu','secondary-btn','people-work-history-close',()=>{historyGeneration++;history.hidden=true;history.replaceChildren();}));
          history.scrollIntoView({block:'start'});
        }catch(e){if(g===historyGeneration)history.replaceChildren(stateBox('error',errText(e)));}
      }
      const workActions=r=>{const box=el('div');if(r.status!=='cancelled')box.append(button('Muuda','secondary-btn',null,()=>editWork(r)));
        box.append(button('Ajalugu','secondary-btn',null,()=>showHistory(r)));return box;};
      body.append(table(['Töötaja','Koht','Amet','Liik','Algus','Lõpp','Olek',''],work.map(r=>[
        names(staff,r.staff_id),placeName(locations,r.location_id),r.position,r.kind==='plan'?'Graafik':'Tegelik',
        displayWall(r.starts_at),displayWall(r.ends_at)||'Tööl',planState(r),
        workActions(r)]),'people-work'),history);
      if(pendingOpen){const target=work.find(r=>r.series_id===pendingOpen);pendingOpen=null;if(target&&target.status!=='cancelled')queueMicrotask(()=>editWork(target));}
      const weekHead=title('Nädalagraafik');weekHead.id='people-section-week';body.append(weekHead);
      const nav=el('div','inv-head');
      nav.append(button('Eelmine nädal','secondary-btn','people-week-prev',()=>{weekDay=plusDays(monday,-7);render(body).then(()=>body.querySelector('#people-section-week')?.scrollIntoView({block:'start'}));}),
        el('span',null,monday+' – '+plusDays(monday,6)),
        button('Järgmine nädal','secondary-btn','people-week-next',()=>{weekDay=plusDays(monday,7);render(body).then(()=>body.querySelector('#people-section-week')?.scrollIntoView({block:'start'}));}));
      body.append(nav);
      const filter=el('div','people-roster-filter'), workerSearch=input('people-week-search','search',rosterSearch),
        rosterPlace=select('people-week-place',[['','Kõik müügikohad'],...locOpts],rosterLocation);
      workerSearch.placeholder='Otsi töötajat nime järgi';
      filter.append(field('Töötaja otsing',workerSearch),field('Planeeri müügikohale',rosterPlace),
        el('p','muted','Teistes kohtades olevad vahetused jäävad nähtavaks, et vältida kattuvusi.'));
      body.append(filter);
      const days=Array.from({length:7},(_,i)=>plusDays(monday,i));
      function newPlan(personId,d) {
        resetEditor(personId,d);fromWeek=true;
        if(rosterLocation)wl.value=rosterLocation;
        const assigned=terms.filter(t=>t.staff_id===personId&&t.location_id!=null&&t.position!=='*'&&
          (!rosterLocation||String(t.location_id)===rosterLocation)&&(!t.position_id||positions.some(p=>p.id===t.position_id&&p.active))&&wall(t.effective_at).slice(0,10)<=d);
        const distinct=new Map(assigned.map(t=>[String(t.location_id)+':'+(t.position_id||t.position.toLocaleLowerCase('et-EE')),t]));
        if(distinct.size===1){const chosen=[...distinct.values()][0];wl.value=String(chosen.location_id);job.value=positions.find(p=>p.id===chosen.position_id&&p.active)?.name||chosen.position;}
        job.dispatchEvent(new Event('input'));wf.scrollIntoView({block:'start'});job.focus();
      }
      const grid=el('div');body.append(grid);
      function drawWeek(){grid.replaceChildren(table(['Töötaja',...days.map(d=>new Date(d+'T12:00Z').toLocaleDateString('et-EE',{weekday:'short',day:'numeric',month:'numeric',timeZone:'UTC'}))],
        people.filter(person=>person.display_name.toLocaleLowerCase('et-EE').includes(rosterSearch.trim().toLocaleLowerCase('et-EE'))).map(person=>[person.display_name,...days.map(d=>{
          const cell=el('div','people-week-cell');
          for(const r of week.filter(r=>r.staff_id===person.id&&r.kind==='plan'&&r.status!=='cancelled'&&wall(r.starts_at)<plusDays(d,1)+'T00:00'&&wall(r.ends_at)>d+'T00:00')){
            const a=wall(r.starts_at),b=wall(r.ends_at),continues=a.slice(0,10)<d;
            const times=(continues?'00:00':a.slice(11))+'–'+(b.slice(0,10)>d?'24:00':b.slice(11));
            const otherPlace=rosterLocation&&String(r.location_id)!==rosterLocation;
            const label=placeName(locations,r.location_id)+' · '+r.position;
            const full=(otherPlace?'Teises kohas: ':'')+label+' · '+times+(continues?' (jätkub)':'');
            const tile=button(full,'secondary-btn people-shift-tile'+(otherPlace?' people-shift-other':''),null,()=>{editWork(r);fromWeek=true;});
            tile.title=full;tile.setAttribute('aria-label',full);
            tile.replaceChildren(el('strong','people-shift-hours',times),el('span','people-shift-job',label));
            if(otherPlace)tile.append(el('span','people-shift-badge','Teises kohas:'));
            if(continues)tile.append(el('span','people-shift-badge','(jätkub)'));
            tile.append(el('span','people-shift-badge',planState(r)));
            cell.append(tile);
          }
          for(const p of pubStatus.filter(p=>p.staff_id===person.id&&p.status==='approved'&&
            p.latest_status==='draft'&&p.latest_revision>p.revision&&
            wall(p.starts_at)<plusDays(d,1)+'T00:00'&&wall(p.ends_at)>d+'T00:00')){
            cell.append(el('div','people-shift-published','Töötaja näeb: '+placeName(locations,p.location_id)+' · '+p.position+' · '+wall(p.starts_at).slice(11)+'–'+wall(p.ends_at).slice(11)));
          }
          cell.append(button('+ vahetus','secondary-btn',null,()=>newPlan(person.id,d)));return cell;
        })]),'people-week'));}
      workerSearch.addEventListener('input',()=>{rosterSearch=workerSearch.value;drawWeek();});
      rosterPlace.addEventListener('change',()=>{rosterLocation=rosterPlace.value;drawWeek();});
      drawWeek();
      }
      const costHead=title('Oma koha püsikulud (kuus)');costHead.id='people-section-cost';body.append(costHead);
      const rf=el('div','inv-form people-form-grid'),rl=select('people-rec-place',locOpts),rc=select('people-rec-cat',[['rent','Rent'],['other','Muud püsikulud']]),
        rd=input('people-rec-from','date',day.slice(0,7)+'-01'),ra=input('people-rec-amount'),rn=input('people-rec-note'),
        active=el('input');active.id='people-rec-active';active.type='checkbox';active.checked=true;
      rf.append(field('Koht',rl),field('Kulukategooria',rc),field('Kehtib alates',rd),field('Kuu netokulu eurodes',ra),
        field('Allikas või leping',rn),field('Aktiivne',active),
        el('p','muted','Jaotus kalendripäevade järgi täpselt sentides. Kinnitatud päevakulu asendab hinnangu, ei lisandu sellele.'));
      saveForm(rf,'Salvesta püsikulu','people-rec-save',()=>({location_id:Number(rl.value),category:rc.value,
        effective_from:rd.value,monthly_cents:money(ra.value),active:active.checked,note:rn.value.trim()}),'/recurring-costs',body,'cost');
      body.append(rf,table(['Koht','Kulu','Kuus','Alates','Olek'],recurring.map(r=>[placeName(locations,r.location_id),r.category==='rent'?'Rent':'Muud',
        eur(r.monthly_cents),r.effective_from,r.active?'Aktiivne':'Lõppenud']),'people-recurring'));
      body.append(title('Oma koha päevakulud (jagatud kulud eraldi)'));
      const ef=el('div','inv-form people-form-grid'), ep=select('people-exp-place',locOpts), ec=select('people-exp-cat',[['rent','Rent'],['other','Muud tegevuskulud']]),
        ea=input('people-exp-amount'), es=select('people-exp-status',[['estimated','Hinnang'],['confirmed','Kinnitatud sisend']]),
        en=input('people-exp-note');let er=null;
      function updateCost(){er=costs.find(x=>x.location_id===Number(ep.value)&&x.category===ec.value);ea.value=er?String(er.amount_cents/100).replace('.',','):'';es.value=er?.status||'estimated';en.value='';}
      ep.addEventListener('change',updateCost);ec.addEventListener('change',updateCost);updateCost();
      ef.append(field('Koht',ep),field('Kulukategooria',ec),field('Otsene päevakulu eurodes (KM-ta, jagatud kulu ja laokadu eraldi)',ea),
        field('Olek',es),field('Allikas või paranduse põhjus',en));
      saveForm(ef,'Salvesta päevakulu','people-exp-save',()=>({location_id:Number(ep.value),business_date:day,category:ec.value,
        amount_cents:money(ea.value,true),status:es.value,note:en.value.trim(),expected_revision:er?.revision||0}),'/day-costs',body,'cost');
      body.append(ef,table(['Koht','Kulu','Summa','Olek','Märkus'],costs.map(r=>[placeName(locations,r.location_id),
        r.category==='rent'?'Rent':'Muud kulud',eur(r.amount_cents),statusText[r.status],r.note]),'people-expenses'));
      const sharedHead=title('Jagatud kulud · '+day.slice(0,7));sharedHead.id='people-section-shared';body.append(sharedHead);
      const sf=el('div','inv-form people-form-grid'), existing=select('people-shared-existing',[['','Uus kulukogum'],...sharedCosts.map(r=>[r.pool_key,r.name])]),
        pool=input('people-shared-key'),sn=input('people-shared-name'),sc=select('people-shared-cat',[['rent','Rent'],['other','Muud kulud']]),
        sa=input('people-shared-accrual'),sp=input('people-shared-payment'),ss=select('people-shared-status',[['estimated','Hinnang'],['confirmed','Kinnitatud kulu']]),
        source=input('people-shared-source'),note=input('people-shared-note'),weightBox=el('div','people-shared-weights'), remaining=el('p','notice');
      let prior=null;const weights=locations.map(l=>[l, input('people-shared-weight-'+l.id,'number')]);
      function calcWeight(){try{const sum=weights.reduce((t,[l,w])=>t+(w.value?money(w.value):0),0);remaining.textContent=sum>10000?'Jaotus ületab 100%':('Jaotamata: '+((10000-sum)/100).toLocaleString('et-EE')+'%');}catch{remaining.textContent='Kontrolli protsente.';}}
      for(const [l,w] of weights){w.min='0';w.max='100';w.step='0.01';w.addEventListener('input',calcWeight);weightBox.append(field(l.name+' %',w));}
      function statusChanged(){source.disabled=ss.value!=='confirmed';if(source.disabled)source.value='';}
      ss.addEventListener('change',statusChanged);
      function loadPool(){prior=sharedCosts.find(r=>r.pool_key===existing.value)||null;
        pool.value=prior?.pool_key||'';pool.disabled=!!prior;sn.value=prior?.name||'';sc.value=prior?.category||'rent';sc.disabled=!!prior;
        sa.value=prior?String(prior.accrual_cents/100):'';sp.value=prior?.payment_due_cents!=null?String(prior.payment_due_cents/100):'';
        ss.value=prior?.status||'estimated';source.value='';note.value='';for(const [l,w] of weights)w.value=prior?.weights[String(l.id)]?String(prior.weights[String(l.id)]/100):'';
        statusChanged();calcWeight();
      }
      existing.addEventListener('change',loadPool);loadPool();
      sf.append(field('Olemasolev kulukogum',existing),field('Lepingu või kulukogumi kood',pool),field('Nimi',sn),field('Kulukategooria',sc),
        field('Kuu kuluks arvestatav summa €',sa),field('Kuu planeeritud maksetähtaja summa € (valikuline)',sp),
        field('Olek',ss),field('Tegelik dokumendi rea viide (ainulaadne)',source),field('Märkus või paranduse põhjus',note),
        el('p','muted','Maksmise aeg ja kulu arvestus on erinevad. Määra jaotus kogu kulukogumile; puuduolev protsent jääb nähtavale jaotamata kuluna.'),weightBox,remaining);
      saveForm(sf,'Salvesta jagatud kulu','people-shared-save',()=>({pool_key:pool.value.trim(),name:sn.value.trim(),period_start:day.slice(0,7)+'-01',category:sc.value,
        expected_revision:prior?.revision||0,accrual_cents:money(sa.value,true),payment_due_cents:sp.value.trim()?money(sp.value,true):null,
        status:ss.value,source_ref:source.value.trim()||null,note:note.value.trim(),
        weights:weights.filter(([l,w])=>w.value&&money(w.value)>0).map(([l,w])=>({location_id:Number(l.id),weight_bp:money(w.value)}))}),'/shared-costs',body,'shared');
      body.append(sf,table(['Kulukogum','Kuu kulu','Makseplaan','Jaotus kuus','Olek','Versioon'],sharedCosts.map(r=>[r.name,eur(r.accrual_cents),eur(r.payment_due_cents),
        Object.entries(r.allocated_cents).map(([k,v])=>(k==='unallocated'?'Jaotamata':placeName(locations,k))+': '+eur(v)).join(' · '),
        statusText[r.status],String(r.revision)]),'people-shared-costs'));
      const closeHead=title('Päevatulemuse kinnitamine');closeHead.id='people-section-close';body.append(closeHead);
      for(const row of result.places) {
        const panel=el('div','state-box');panel.append(el('strong',null,row.name));
        if(row.last_close) panel.append(el('p',null,'Salvestatud '+eur(row.last_close.snapshot.operating_result_cents)+' · vahe praegusega '+eur(row.change_since_close_cents)));
        const zero=row.zero_work_review, activeZero=zero?.status==='declared';
        if(row.zero_work_verified)panel.append(el('p','people-saved','Tööaeg 0 h – eraldi kinnitatud: '+zero.reason));
        if(row.zero_work_conflict)panel.append(stateBox('warning','Hiljem lisandus tegelik tööaeg. Võta varasem nulltööaja kinnitus tagasi enne päeva kinnitamist.'));
        if(activeZero||(!row.work_revision_ids.length&&day<=result.current_business_date)){
          const zf=el('div','inv-form people-form-grid'), why=input('people-zero-reason-'+row.location_id);
          zf.append(field(activeZero?'Tagasivõtmise põhjus':'Miks sel päeval töötajaid ei olnud?',why));
          const noCost=el('input');noCost.type='checkbox';noCost.id='people-zero-confirm-'+row.location_id;
          if(!activeZero)zf.append(field('Kinnitan, et sellele kohale ei kuulu päeva tööjõukulu (sh kuupalga ja puudumiste jaotus)',noCost),
            el('p','muted','Suletud koht võib ikkagi kanda palgakulu. Kui see pole teada, jäta kulu puuduvaks.'));

          saveForm(zf,activeZero?'Võta nulltööaja kinnitus tagasi':'Kinnita, et tööd ei olnud',
            'people-zero-save-'+row.location_id,()=>{if(why.value.trim().length<3)throw Error('Lisa põhjus.');if(!activeZero&&!noCost.checked)throw Error('Kinnita eraldi, et kohale ei kuulu tööjõukulu.');return{
            location_id:row.location_id,business_date:day,status:activeZero?'withdrawn':'declared',
            expected_revision:zero?.revision||0,no_allocated_labour:!activeZero&&noCost.checked,reason:why.value.trim()};},'/zero-work',body,'close');
          panel.append(zf);
        }
        if(!row.pos_day_closed||row.operating_result_cents==null||row.open_attendance_count||row.zero_work_conflict){
          panel.append(el('p','muted',row.open_attendance_count?'Enne kinnitamist lõpeta avatud tööaeg.':'Enne kinnitamist sulge kassapäev ja täida puuduvad kulud.'));body.append(panel);continue;
        }
        panel.append(el('p',null,'Kinnitatav päevatulemus: '+eur(row.operating_result_cents)));
        const att=el('input');att.type='checkbox';const exp=el('input');exp.type='checkbox';
        const provisional=el('input');provisional.type='checkbox';const why=input('','text','');
        panel.append(field('Tegelik tööaeg üle kontrollitud',att),field('Kõik kulud üle kontrollitud',exp),
          field('Luba hinnanguline päevakinnitus',provisional),field('Paranduse põhjus',why));
        saveForm(panel,'Kinnita päevatulemus',null,()=>({location_id:row.location_id,business_date:day,
          expected_revision:row.last_close?.revision||0,expected_evidence_hash:row.review_hash,allow_provisional:provisional.checked,
          confirm_attendance_complete:att.checked,confirm_expenses_complete:exp.checked,reason:why.value.trim()}),'/day-result/close',body,'close');
        body.append(panel);
      }
      if(afterSave) {
        const target=body.querySelector('#people-section-'+afterSave);
        if(target){const notice=el('p','people-saved','Salvestatud.');notice.setAttribute('role','status');target.after(notice);target.scrollIntoView({block:'start'});}
        afterSave=null;
      }
    }catch(e){if(mine===generation)body.replaceChildren(stateBox('error',errText(e)),button('Proovi uuesti','secondary-btn',null,()=>render(body)));}
  }
  return {render,openWork:(body,series,d)=>{day=d||day;weekDay=day;pendingOpen=series;return render(body);}};
}
