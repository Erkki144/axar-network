import { officeLabel } from './office-navigation.mjs';
// PEOPLE for the owner: one question per view (docs/discovery/people-office.md). No payroll payment, rates are explicit management inputs.
import { contractPanel } from './office-people-contracts.mjs';
import { createShiftEditor } from './office-people-editor.mjs';
import { API, eur, fullDay, hours, instant, jobNamed, mondayOf, money, plusDays, readable, refusal, shortDay, STATUS, tools, weekday } from './office-people-kit.mjs';
import { createTimeView } from './office-people-time.mjs';
import { createSharesView } from './office-people-shares.mjs';
import { createWeekView } from './office-people-week.mjs';

const VIEWS=[['week','Graafik'],['work','Tööaeg'],['share','Milleks kulus'],['pay','Palk ja lepingud'],['result','Päevatulemus'],['cost','Kulud'],['settings','Seadistused']];
// Every section has one view; other pages open a section, not a place on a long page.
const HOME={week:'week',work:'work',share:'share',clock:'work',pay:'pay',portal:'pay',contracts:'pay',result:'result',close:'result',cost:'cost',shared:'cost',settings:'settings'};
const LACKS={revenue:['müük ei ole tõendatud',null],cogs:['kaubakulu ei ole tõendatud',null],labour:['tööjõukulu','work'],rent:['rent','cost'],other:['muud kulud','cost']};

export function createPeopleCostsOffice({call,el,stateBox,button,field,errText,canClock,canContracts}) {
  const {input,select,table,heading,more}=tools(el);
  let root=null;const writing=new WeakSet();
  /** One write or one new page at a time (F170). Both draw the view again: until that is done nothing else can be
   * edited and then lost under it. What was disabled for its own reason stays disabled, a refusal gives the page back as it was. */
  async function hold(work) {
    const body=root;if(!body||writing.has(body))return;
    const at=document.activeElement;writing.add(body);body.setAttribute('aria-busy','true');
    const controls=[...body.querySelectorAll('button,input,select,textarea')].filter(c=>!c.disabled);
    for(const c of controls)c.disabled=true;
    try{await work();}
    finally{writing.delete(body);body.removeAttribute('aria-busy');for(const c of controls)if(c.isConnected)c.disabled=false;
      const same=at?.isConnected?at:at?.id?body.querySelector('#'+CSS.escape(at.id)):null;     // the keyboard goes on from where it was
      if(same&&body.contains(same)&&document.activeElement===document.body)same.focus({preventScroll:true});}
  }
  const editor=createShiftEditor({call,el,stateBox,button,field,errText,hold});
  const weekView=createWeekView({call,el,stateBox,button,field,errText,editor,hold});
  const timeView=createTimeView({call,el,stateBox,button,field,errText,editor,canClock,hold});
  const sharesView=createSharesView({call,el,stateBox,button,field,errText,hold});
  // Only one panel is open at a time, and none is left with unsaved work without a word.
  const leave=()=>editor.close()&&sharesView.close();
  let day=null,weekDay=null,view='week',generation=0,afterSave=null,pendingOpen=null,target=null;
  const placeName=(locations,id)=>locations.find(x=>String(x.id)===String(id))?.name || id;
  const names=(people,id)=>people.find(x=>String(x.id)===String(id))?.display_name || id;
  // The person may have opened another page while the answer was on its way: then nothing is drawn.
  const saved=section=>{if(!root?.isConnected)return undefined;afterSave=section;return render(root);};
  function saveForm(form,label,id,read,path,section) {
    const msg=el('div');let last='',key=null;
    const translate=e=>refusal(e.message)||errText(e);
    const b=button(label,'primary-btn',id,async()=>{
      let data;
      try{data=read();}catch(e){msg.replaceChildren(stateBox('error',e.message));return;}
      const encoded=JSON.stringify(data);
      if(encoded!==last){last=encoded;key=crypto.randomUUID();}
      await hold(async()=>{
        const saving=el('p','muted','Salvestan…');saving.setAttribute('role','status');msg.replaceChildren(saving);
        try{await call(API+path,{method:'POST',body:{...data,request_key:key}});key=null;last='';await saved(section);}
        catch(e){msg.replaceChildren(stateBox('error',translate(e)));}
      });
    });
    b.type='button';form.append(b,msg);return b;
  }

  const DRAW={week:drawWeek,work:drawTime,share:drawShares,pay:drawPay,result:drawResult,cost:drawCost,settings:drawSettings};

  /** Draws the view that is chosen. A page already shown stays until the new one is ready, so nothing jumps under the hand. */
  async function render(body) {
    const mine=++generation;const fresh=root!==body||!body.querySelector('.people-views');root=body;
    const alive=()=>mine===generation&&body.isConnected;
    if(fresh)body.replaceChildren(el('div','section-label',officeLabel('people-costs')),el('p','muted','Laadin…'));
    try {
      const today=(await call('/api/v1/admin/today')).data.business_date;day=day||today;weekDay=weekDay||day;
      const [{data:staff},{data:places},{data:terms},{data:positions},{data:planning}]=await Promise.all([
        call('/api/v1/admin/staff'),call('/api/v1/admin/locations'),call(API+'/terms'),call(API+'/positions'),call(API+'/planning-settings')]);
      if(!alive())return;
      const base={staff,people:staff.filter(x=>x.active),locations:places.locations,terms,positions,planning};
      const box=el('div','people-view');box.dataset.view=view;const at=window.scrollY;const wasView=body.querySelector('.people-view')?.dataset.view;
      const shown=await DRAW[view](box,base,alive,today);
      if(shown===false||!alive())return;
      // A form that was open stays open: several costs or pay terms are entered one after another.
      if(wasView===view)for(const s of body.querySelectorAll('.people-more[open] > summary')){const again=box.querySelector('#'+s.id);if(again)again.parentElement.open=true;}
      const kept=[editor,sharesView].find(p=>p.isOpen());body.replaceChildren(header(body),box);if(kept)kept.move(box);
      if(!base.people.length)box.prepend(stateBox('warning','Töötajaid pole registris. Lisa nad vaates „Töötajad“. Kulusid ja nulltööaega saab siiski kirja panna.'));
      if(afterSave){const h=box.querySelector('#people-section-'+afterSave);if(h){const n=el('p','people-saved','Salvestatud.');n.setAttribute('role','status');h.after(n);}afterSave=null;}
      if(target){const h=box.querySelector('#people-section-'+target);
        if(h){h.tabIndex=-1;h.focus({preventScroll:true});h.scrollIntoView({block:'start'});}
        else if(target==='contracts'&&canContracts?.())box.prepend(stateBox('warning','Lepingu loomiseks lisa kõigepealt töötaja.'));
        target=null;}
      else if(wasView===view)window.scrollTo(window.scrollX,at);
      if(pendingOpen){const p=pendingOpen;pendingOpen=null;p(box,base);}
    }catch(e){if(alive())body.replaceChildren(el('div','section-label',officeLabel('people-costs')),stateBox('error',errText(e)),button('Proovi uuesti','secondary-btn','people-retry',()=>render(body)));}
  }
  /** Opens a section in its own view: 'week', 'work', 'clock', 'pay', 'portal', 'contracts', 'result', 'close', 'cost', 'shared', 'settings'. */
  function show(section) {
    if(!leave())return undefined;
    view=HOME[section]||'week';target=section===view?null:section;return root?.isConnected?hold(()=>render(root)):undefined;
  }
  function header(body) {
    const head=el('div','people-head');const nav=el('nav','people-views');nav.setAttribute('aria-label',`${officeLabel('people-costs')}: vaated`);
    for(const [id,label] of VIEWS){const b=button(label,'people-view-btn','people-nav-'+id,()=>show(id));if(id===view)b.setAttribute('aria-current','page');nav.append(b);}
    head.append(nav);requestAnimationFrame(()=>{const b=nav.querySelector('[aria-current]');if(b)nav.scrollLeft=b.offsetLeft-(nav.clientWidth-b.offsetWidth)/2;});
    if(view!=='week'&&view!=='settings') {
      const date=input('people-date','date',day);const go=d=>{if(!leave()){date.value=day;return undefined;}day=d;weekDay=d;return hold(()=>render(body));};
      date.addEventListener('change',()=>{if(date.value)go(date.value);});
      const step=n=>view==='share'?sharesView.step(day,n):plusDays(day,n);
      const back=button('‹','secondary-btn','people-day-prev',()=>go(step(-1))),next=button('›','secondary-btn','people-day-next',()=>go(step(1)));
      back.setAttribute('aria-label',view==='share'?'Eelmine periood':'Eelmine päev');next.setAttribute('aria-label',view==='share'?'Järgmine periood':'Järgmine päev');
      const bar=el('div','people-bar people-day-bar');bar.append(back,field('Äripäev',date),next,el('strong','people-week-label',weekday(day)+' '+shortDay(day)),
        button('Värskenda','secondary-btn','people-refresh',()=>hold(()=>render(body))));
      if(view==='pay')for(const [id,label,on] of [['portal','Telefoniligipääs',true],['contracts','Lepingud',canContracts?.()]])
        if(on)bar.append(button(label,'secondary-btn','people-nav-'+id,()=>root.querySelector('#people-section-'+id)?.scrollIntoView({block:'start'})));
      if(view==='cost')bar.append(button('Jagatud kulud','secondary-btn','people-nav-shared',()=>root.querySelector('#people-section-shared')?.scrollIntoView({block:'start'})));
      if(view==='result')bar.append(button('Kinnita päev','secondary-btn','people-nav-close',()=>root.querySelector('#people-section-close')?.scrollIntoView({block:'start'})));
      head.append(bar);
    }
    return head;
  }
  const noPlaces=(box,locations)=>{if(locations.length)return false;box.append(stateBox('warning','Lisa müügikoht vaates „Müügikohad ja kassad“, et graafikut ja kulusid hallata.'));return true;};

  async function drawWeek(box,base,alive,today) {
    if(noPlaces(box,base.locations)){box.prepend(heading('Nädalagraafik','week'));return true;}
    await weekView.render(box,{base,monday:mondayOf(weekDay),today,alive,show,refresh:()=>render(root),
      go:d=>{if(!leave())return undefined;weekDay=d;return hold(()=>render(root));}});
    return true;
  }
  async function drawTime(box,base,alive) {
    if(noPlaces(box,base.locations)){box.prepend(heading('Tegelik tööaeg','work'));return true;}
    await timeView.render(box,{base,day,alive,refresh:()=>render(root)});return true;
  }

  async function drawShares(box,base,alive) {
    if(noPlaces(box,base.locations)){box.prepend(heading('Milleks tööaeg kulus','share'));return true;}
    await sharesView.render(box,{day,alive,refresh:()=>render(root)});return true;
  }

  function jobTools(box,positions) {
      const jobList=el('datalist');jobList.id='people-known-jobs';
      function updateJobOptions(){jobList.replaceChildren();for(const p of positions.filter(p=>p.active).sort((a,b)=>a.name.localeCompare(b.name,'et-EE'))){
        const o=el('option');o.value=p.name;jobList.append(o);}}
      updateJobOptions();box.append(jobList);
      function jobField(label,box,buttonId){
        const wrap=el('div','people-job-field'),msg=el('div');box.setAttribute('list',jobList.id);
        const create=button('Lisa amet registrisse','secondary-btn',buttonId,async()=>{
          const name=box.value.trim();if(!name||name==='*'||jobNamed(positions,name))return;
          create.disabled=true;try{const {data}=await call(API+'/positions',{method:'POST',body:{name,request_key:crypto.randomUUID()}});
            positions.push({...data,aliases:[]});updateJobOptions();box.value=data.name;sync();msg.replaceChildren(stateBox('ok','Amet lisatud. Jätka sisestamist.'));
          }catch(e){msg.replaceChildren(stateBox('error',errText(e)));}finally{create.disabled=false;}
        });
        function sync(){const name=box.value.trim();create.hidden=!name||name==='*'||!!jobNamed(positions,name);}
        box.addEventListener('input',sync);wrap.append(field(label,box),create,msg);sync();return wrap;
      }
      function selectedJob(name,previous){
        const p=jobNamed(positions,name);
        if(!p)throw Error('Amet puudub registrist. Lisa see eraldi nupuga või vali olemasolev amet.');
        if(!p.active&&previous?.position_id!==p.id)throw Error('Amet on arhiveeritud. Vali aktiivne amet.');
        return p.id;
      }
    return {jobField,selectedJob};
  }

  // ---------------------------------------------------------------- pay, phone access, contracts
  async function drawPay(box,{staff,people,locations,terms,positions},alive) {
    const {data:authConfig}=await call('/api/v1/auth/config');if(!alive())return false;
    const peopleOpts=people.map(s=>[s.id,s.display_name]), locOpts=locations.map(l=>[l.id,l.name]);
    box.append(heading('Palgatingimused','pay'));
    if(people.length) {
      const {jobField,selectedJob}=jobTools(box,positions);
      // What holds now, one line per person: a missing agreement is what makes a day's cost unknown.
      const now=new Date().toISOString();const latest=(id,base)=>{const m=new Map();
        for(const t of terms.filter(t=>t.staff_id===id&&(t.location_id==null)===base&&t.effective_at<=now).sort((a,b)=>a.effective_at.localeCompare(b.effective_at)))m.set(t.location_id+':'+(t.position_id||t.position),t);return [...m.values()];};
      const pay=t=>eur(t.gross_cents)+(t.kind==='hourly'?'/h':'/kuu');
      const lacking=people.filter(p=>!latest(p.id,true).length&&!latest(p.id,false).length);
      if(lacking.length)box.append(stateBox('warning','Palgatingimus puudub: '+lacking.map(p=>p.display_name).join(', ')+'. Nende töö kulu ei saa arvutada.'));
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
        monthly_paid_minutes:kind.value==='monthly'?Number(minutes.value)*60:null}),'/terms','pay');
      const all=table(['Töötaja','Koht','Amet','Alates','Tasu','Tööandja kulu %'],terms.map(r=>[
        names(staff,r.staff_id),r.location_id?placeName(locations,r.location_id):'Kogu ettevõte',r.position,readable(r.effective_at),
        eur(r.gross_cents)+(r.kind==='hourly'?'/h':'/kuu'),r.employer_cost_bp==null?'Puudub':String(r.employer_cost_bp/100)]),'people-terms');
      const form=more('people-open-term','Uus palgatingimus',tf);
      box.append(table(['Töötaja','Põhipalk','Koha ja ameti palk','Tööandja kulu',''],people.map(p=>{const [b]=latest(p.id,true).slice(-1),own=latest(p.id,false);
        return [p.display_name,b?pay(b):'Puudub',own.map(t=>placeName(locations,t.location_id)+' · '+t.position+' '+pay(t)).join('; ')||'—',b?.employer_cost_bp?(b.employer_cost_bp/100).toLocaleString('et-EE')+'%':'Puudub',
          button('Muuda palka','secondary-btn',null,()=>{form.open=true;person.value=p.id;loc.value='';pos.value='*';kind.value=b?.kind||'hourly';amount.value='';burden.value=b?.employer_cost_bp?String(b.employer_cost_bp/100):'';
            minutes.value=b?.monthly_paid_minutes?String(b.monthly_paid_minutes/60):'';updateTerm();form.scrollIntoView({block:'start'});amount.focus({preventScroll:true});})];}),'people-pay'),
        form,more('people-open-terms','Kõik palgatingimused ('+terms.length+')',all));
      const portalHead=heading('Töötaja ligipääs telefonis','portal');box.append(portalHead);
      const portalBox=el('div','inv-form people-form-grid');
      box.append(portalBox);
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
      if(canContracts?.()&&staff.length)box.append(contractPanel({call,el,stateBox,button,field},staff,terms));
    }
    return true;
  }

  // ---------------------------------------------------------------- the day's result
  async function drawResult(box,{positions},alive) {
    const {data:result}=await call(API+'/day-result?business_date='+encodeURIComponent(day));if(!alive())return false;
    box.append(heading('Müügikoha päevatulemus','result'));
      const totals=el('dl','shift-figures people-summary');
      const incomplete=result.places.filter(r=>r.operating_result_cents==null).length;
      const unallocated=Object.values(result.shared_unallocated||{}).reduce((a,b)=>a+b,0);
      const unallocatedExists=(result.shared_cost_sources||[]).some(v=>v.unallocated_cents!==0);
      function total(key){return result.places.every(r=>r[key]!=null)?result.places.reduce((sum,r)=>sum+r[key],0):null;}
      for(const [label,value] of [['Netomüük',eur(total('net_revenue_cents'))],['Tööjõukulu',eur(total('labour_cents'))],
          ['Päevatulemus',incomplete?incomplete+' koha andmed puuduvad':unallocatedExists?'Jaotus puudulik':eur(total('operating_result_cents'))],['Jaotamata jagatud kulu',eur(unallocated)]]){
        const box=el('div','fig');box.append(el('dt',null,label),el('dd',null,value));totals.append(box);}
      const events=result.places.some(r=>r.event_goods_cents);              // most days have none: no empty column then
      box.append(totals,table(['Koht','Müük KM-ta','Kaubakulu','Tööjõukulu','Rent','Muud kulud',...(events?['Sündmuste kaup']:[]),'Laokadu','Tulemus','Seis'],result.places.map(r=>[
        r.name,eur(r.net_revenue_cents),eur(r.cogs_cents),eur(r.labour_cents),
        eur(r.rent_cents)+(r.rent_source==='recurring'?' · hinnang':''),eur(r.other_cents),...(events?[eur(r.event_goods_cents)]:[]),eur(r.stock_loss_cents),
        eur(r.operating_result_cents),r.clock_pending_count?'Kella tõendid üle vaatamata':r.zero_work_conflict?'Tööaja vastuolu':r.last_close&&r.last_close.snapshot.review_hash===r.review_hash?
          (r.last_close.status==='confirmed'?'Kinnitatud':'Kinnitatud hinnang'):r.last_close?'Muudetud pärast kinnitamist':STATUS[r.status]||r.status]),'people-result'));
      if(result.shared_cost_sources?.length) box.append(heading('Jagatud kulud päevaks'),
        table(['Koht','Jagatud rent','Jagatud muud kulud'],result.places.map(r=>[r.name,eur(r.shared_rent_cents),eur(r.shared_other_cents)]),'people-shared-day'),
        el('p','muted',unallocatedExists?'Osa kulust ei ole veel müügikohtadele määratud. Koha tulemus ei sisalda jaotamata osa.':'Jagatud kulud lisanduvad üks kord oma koha otsestele kuludele.'));
      box.append(heading('Kes praegu tööl'),
        result.staffing.length?table(['Koht','Töötaja','Amet','Alates','Seis'],result.staffing.map(r=>[
          r.place,r.name,r.position,readable(r.starts_at),(r.plan_publication==='draft'?'Avaldamata mustand · ':r.plan_publication==='published'?'Avaldatud · ':'')+(STATUS[r.status]||r.status)]),'people-live-staff'):
          el('p','muted','Hetkel registreeritud töölolijad või pooleliolevad plaanitud vahetused puuduvad; see ei tõesta, et kedagi pole tööl.'));
      box.append(heading('Tööjõu koormus: tegelik vs plaan'),
        table(['Koht','Töötanud inimesi','Tegelik tööaeg','Plaan tänaseks (k.a mustandid)','Plaan samaks ajaks','Plaanikulu','Müük/töötund','Tööjõu %'],result.places.map(r=>[
        r.name,r.staff_count??'Puudub',hours(r.paid_seconds),hours(r.planned_paid_seconds),hours(r.planned_to_now_seconds),eur(r.planned_labour_cents),
        eur(r.sales_per_labour_hour_cents),r.labour_share_bp==null?'Puudub':(r.labour_share_bp/100).toLocaleString('et-EE')+'%']),'people-labour'));
      const lacks=result.places.filter(r=>r.missing.length);
      if(lacks.length){const list=el('div','people-lacks');list.id='people-lacks';list.append(el('strong',null,'Tulemuse jaoks on puudu'));
        for(const r of lacks){const line=el('div','people-lack');line.append(el('span',null,r.name+': '+r.missing.map(k=>LACKS[k]?.[0]||k).join(', ')));
          for(const to of new Set(r.missing.map(k=>LACKS[k]?.[1]).filter(Boolean)))line.append(button(to==='work'?'Ava tööaeg':'Ava kulud','secondary-btn',null,()=>show(to)));list.append(line);}
        totals.after(list);}
      if(lacks.length)box.append(el('p','muted','Puuduvad andmed tähendavad, et tulemus ei ole veel arvutatav. Positiivne või negatiivne tulemus on hinnang, kuni kulud on kinnitatud.'));
    const closeHead=heading('Päevatulemuse kinnitamine','close');box.append(closeHead);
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
            expected_revision:zero?.revision||0,no_allocated_labour:!activeZero&&noCost.checked,reason:why.value.trim()};},'/zero-work','close');
          panel.append(zf);
        }
        if(!row.pos_day_closed||row.operating_result_cents==null||row.open_attendance_count||row.zero_work_conflict){
          panel.append(el('p','muted',row.open_attendance_count?'Enne kinnitamist lõpeta avatud tööaeg.':'Enne kinnitamist sulge kassapäev ja täida puuduvad kulud.'));box.append(panel);continue;
        }
        panel.append(el('p',null,'Kinnitatav päevatulemus: '+eur(row.operating_result_cents)));
        const att=el('input');att.type='checkbox';const exp=el('input');exp.type='checkbox';
        const provisional=el('input');provisional.type='checkbox';const why=input('','text','');
        panel.append(field('Tegelik tööaeg üle kontrollitud',att),field('Kõik kulud üle kontrollitud',exp),
          field('Luba hinnanguline päevakinnitus',provisional),field('Paranduse põhjus',why));
        saveForm(panel,'Kinnita päevatulemus',null,()=>({location_id:row.location_id,business_date:day,
          expected_revision:row.last_close?.revision||0,expected_evidence_hash:row.review_hash,allow_provisional:provisional.checked,
          confirm_attendance_complete:att.checked,confirm_expenses_complete:exp.checked,reason:why.value.trim()}),'/day-result/close','close');
        box.append(panel);
      }
    box.append(el('p','muted','Juhtimisarvestus, mitte lõplik palgaarvestus. Müük käibemaksuta; kulu puudumisel kasumit ei oletata.'));
    return true;
  }

  // ---------------------------------------------------------------- costs
  async function drawCost(box,{locations},alive) {
    const [{data:costs},{data:recurring},{data:sharedCosts}]=await Promise.all([call(API+'/day-costs?business_date='+encodeURIComponent(day)),
      call(API+'/recurring-costs'),call(API+'/shared-costs?period='+day.slice(0,7)+'-01')]);if(!alive())return false;
    const locOpts=locations.map(l=>[l.id,l.name]);
    box.append(heading('Päevakulud · '+weekday(day)+' '+shortDay(day),'cost'));
    if(noPlaces(box,locations))return true;
      const ef=el('div','inv-form people-form-grid'), ep=select('people-exp-place',locOpts), ec=select('people-exp-cat',[['rent','Rent'],['other','Muud tegevuskulud']]),
        ea=input('people-exp-amount'), es=select('people-exp-status',[['estimated','Hinnang'],['confirmed','Kinnitatud sisend']]),
        en=input('people-exp-note');let er=null;
      function updateCost(){er=costs.find(x=>x.location_id===Number(ep.value)&&x.category===ec.value);ea.value=er?String(er.amount_cents/100).replace('.',','):'';es.value=er?.status||'estimated';en.value='';}
      ep.addEventListener('change',updateCost);ec.addEventListener('change',updateCost);updateCost();
      ef.append(field('Koht',ep),field('Kulukategooria',ec),field('Otsene päevakulu eurodes (KM-ta, jagatud kulu ja laokadu eraldi)',ea),
        field('Olek',es),field('Allikas või paranduse põhjus',en));
      saveForm(ef,'Salvesta päevakulu','people-exp-save',()=>({location_id:Number(ep.value),business_date:day,category:ec.value,
        amount_cents:money(ea.value,true),status:es.value,note:en.value.trim(),expected_revision:er?.revision||0}),'/day-costs','cost');
      box.append(more('people-open-exp','Lisa või muuda päevakulu',ef),table(['Koht','Kulu','Summa','Olek','Märkus'],costs.map(r=>[placeName(locations,r.location_id),
        r.category==='rent'?'Rent':'Muud kulud',eur(r.amount_cents),STATUS[r.status],r.note]),'people-expenses'));
      box.append(heading('Oma koha püsikulud (kuus)'));
      const rf=el('div','inv-form people-form-grid'),rl=select('people-rec-place',locOpts),rc=select('people-rec-cat',[['rent','Rent'],['other','Muud püsikulud']]),
        rd=input('people-rec-from','date',day.slice(0,7)+'-01'),ra=input('people-rec-amount'),rn=input('people-rec-note'),
        active=el('input');active.id='people-rec-active';active.type='checkbox';active.checked=true;
      rf.append(field('Koht',rl),field('Kulukategooria',rc),field('Kehtib alates',rd),field('Kuu netokulu eurodes',ra),
        field('Allikas või leping',rn),field('Aktiivne',active),
        el('p','muted','Jaotus kalendripäevade järgi täpselt sentides. Kinnitatud päevakulu asendab hinnangu, ei lisandu sellele.'));
      saveForm(rf,'Salvesta püsikulu','people-rec-save',()=>({location_id:Number(rl.value),category:rc.value,
        effective_from:rd.value,monthly_cents:money(ra.value),active:active.checked,note:rn.value.trim()}),'/recurring-costs','cost');
      box.append(more('people-open-rec','Lisa või muuda püsikulu',rf),table(['Koht','Kulu','Kuus','Alates','Olek'],recurring.map(r=>[placeName(locations,r.location_id),r.category==='rent'?'Rent':'Muud',
        eur(r.monthly_cents),fullDay(r.effective_from),r.active?'Aktiivne':'Lõppenud']),'people-recurring'));
      box.append(heading('Jagatud kulud · '+day.slice(5,7)+'.'+day.slice(0,4),'shared'));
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
        weights:weights.filter(([l,w])=>w.value&&money(w.value)>0).map(([l,w])=>({location_id:Number(l.id),weight_bp:money(w.value)}))}),'/shared-costs','shared');
      box.append(more('people-open-shared','Lisa või muuda jagatud kulu',sf),table(['Kulukogum','Kuu kulu','Makseplaan','Jaotus kuus','Olek','Versioon'],sharedCosts.map(r=>[r.name,eur(r.accrual_cents),eur(r.payment_due_cents),
        Object.entries(r.allocated_cents).map(([k,v])=>(k==='unallocated'?'Jaotamata':placeName(locations,k))+': '+eur(v)).join(' · '),
        STATUS[r.status],String(r.revision)]),'people-shared-costs'));
    return true;
  }

  // ---------------------------------------------------------------- settings
  async function drawSettings(box,{positions,planning}) {
    box.append(heading('Ametid','settings'));
      const jf=el('div','inv-form people-form-grid people-settings-form'),newJob=input('people-position-name');
      box.append(el('p','muted','Amet kirjeldab tööd. See ei anna kassa ega kontori õigusi. Nime muutmisel jääb ajalooline tööaeg alles.'));
      jf.append(field('Uus ametinimetus',newJob));
      saveForm(jf,'Lisa amet','people-position-create',()=>({name:newJob.value.trim()}),'/positions','settings');
      box.append(jf);
      const amend=el('div','inv-form people-form-grid people-settings-form'),currentName=input('people-position-edit-name'),activeJob=el('input'),jobMsg=el('div');
      activeJob.type='checkbox';activeJob.id='people-position-active';amend.hidden=true;
      let editingJob=null;
      const saveJob=button('Salvesta ameti muudatus','primary-btn','people-position-save',async()=>{
        if(!editingJob)return;
        await hold(async()=>{try{await call(API+'/positions/'+editingJob.id,{method:'PUT',body:{name:currentName.value.trim(),active:activeJob.checked,expected_revision:editingJob.revision}});
          await saved('settings');}catch(e){jobMsg.replaceChildren(stateBox('error',errText(e)));}});
      });
      amend.append(field('Ameti uus nimi',currentName),field('Aktiivne (lubatud uutele vahetustele)',activeJob),saveJob,button('Loobu','secondary-btn','people-position-cancel',()=>{editingJob=null;amend.hidden=true;jobMsg.replaceChildren();}),jobMsg);
      box.append(table(['Amet','Varasemad nimed','Olek',''],positions.map(p=>[p.name,p.aliases.join(', ')||'—',p.active?'Aktiivne':'Arhiveeritud',
        button('Muuda','secondary-btn',null,()=>{editingJob=p;currentName.value=p.name;activeJob.checked=p.active;amend.hidden=false;currentName.focus();})]),'people-positions'),amend);
      const config=el('div','inv-form people-form-grid people-settings-form'),fmtMinute=n=>String(Math.floor(n/60)).padStart(2,'0')+':'+String(n%60).padStart(2,'0'),
        defaultStart=input('people-default-start','text',fmtMinute(planning.default_start_minutes)),
        defaultDuration=input('people-default-duration','number',String(planning.default_duration_minutes/60)),configMsg=el('div');
      defaultStart.placeholder='HH:MM';defaultStart.maxLength=5;defaultDuration.min='0.25';defaultDuration.max='24';defaultDuration.step='0.25';
      const saveDefaults=button('Salvesta vaikeseaded','primary-btn','people-default-save',async()=>{
        const raw=defaultStart.value.trim(),[h,m]=raw.split(':').map(Number),mins=Number(defaultDuration.value)*60;
        if(!/^(?:[01]?[0-9]|2[0-3]):[0-5][0-9]$/.test(raw)||!Number.isInteger(mins)||mins<1||mins>1440){configMsg.replaceChildren(stateBox('error','Kontrolli algusaega ja kestust.'));return;}
        await hold(async()=>{try{await call(API+'/planning-settings',{method:'PUT',body:{default_start_minutes:h*60+m,default_duration_minutes:mins,expected_revision:planning.revision}});
          await saved('settings');}catch(e){configMsg.replaceChildren(stateBox('error',errText(e)));}});
      });
      config.append(field('Uue vahetuse vaikealgus (24 h)',defaultStart),field('Vahetuse vaikekestus tundides',defaultDuration),saveDefaults,configMsg);
      box.append(heading('Graafiku vaikeseaded'),el('p','muted','Praegu: '+fmtMinute(planning.default_start_minutes)+' · '+(planning.default_duration_minutes/60).toLocaleString('et-EE')+' h. Vaikeseaded täidavad ainult uusi mustandeid.'),config);
    return true;
  }

  return {render,show,
    openSection:(body,section,d=null)=>{if(d){day=d;weekDay=d;}view=HOME[section]||'week';target=section;return render(body);},
    openWork:(body,series,d)=>{day=d||day;weekDay=day;view='work';
      pendingOpen=async(box,base)=>{const {data}=await call(API+'/work?business_date='+day);const row=data.find(r=>r.series_id===series&&r.status!=='cancelled');
        if(row&&box.isConnected)editor.open({host:box,data:base,row,day,saved:()=>saved('work')});};
      return render(body);}};
}
