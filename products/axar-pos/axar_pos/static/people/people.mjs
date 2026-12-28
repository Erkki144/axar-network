// Employee realm only. No Office/POS imports, no financial credentials.
import {showSafe} from './people-safe.mjs';
import {safeReadFailed,safeWrite} from '../ui-shared/safe-draft.mjs';
const root=document.querySelector('#root'), logout=document.querySelector('#logout');
const prefix='/api/v1/people';
let token=null, day=null, mode='schedule', generation=0, busy=false;
const E=(tag,text='',cls='')=>{const x=document.createElement(tag);if(cls)x.className=cls;if(text)x.textContent=text;return x;};
const button=(text,fn,cls='quiet',id=null)=>{const b=E('button',text,cls);b.type='button';if(id)b.id=id;b.addEventListener('click',fn);return b;};
const field=(label,id,type='text',value='',auto='off')=>{const l=E('label','','field');l.append(E('span',label));const i=E('input');i.id=id;i.type=type;i.value=value;i.autocomplete=auto;i.required=true;l.append(i);return [l,i];};
function error(box,message){box.replaceChildren(E('p',message,'alert'));box.firstChild.setAttribute('role','alert');}
function friendly(e){return e.status===401?'Sisselogimine või kinnituskood ei kehti. Kontrolli andmeid.':e.status===409?'Graafikut muudeti. Värskenda ja vaata uus vahetus üle.':e.status===403?'Ligipääs ei ole lubatud. Võta ühendust juhatajaga.':e.status===429?'Liiga palju katseid. Proovi mõne aja pärast.':e.status===400?'Kontrolli andmeid. Parool peab olema piisavalt tugev.':'Andmeid ei õnnestunud laadida. Proovi uuesti.';}
async function call(path,body=null,priv=true){
  const res=await fetch(prefix+path,{method:body===null?'GET':'POST',cache:'no-store',headers:{...(body===null?{}:{'Content-Type':'application/json'}),...(priv&&token?{Authorization:'Bearer '+token}:{})},...(body===null?{}:{body:JSON.stringify(body)})});
  if(!res.ok){const e=new Error('request failed');e.status=res.status;throw e;}return res.json();
}
function wipe(){token=null;try{sessionStorage.removeItem('axar_people_session');}catch{};generation++;logout.hidden=true;root.replaceChildren();}
let company='',email='';try{company=localStorage.getItem('axar_people_company')||'';}catch{}
const fragment=new URLSearchParams(location.hash.slice(1));company=fragment.get('tenant')||company;email=fragment.get('email')||'';const invite=fragment.get('code');
if(location.hash)history.replaceState(null,'',location.pathname);
function authView(activate=!!invite,provided=''){
  wipe(); const panel=E('section','','card login'), msg=E('div');root.append(panel);
  panel.append(E('h1',activate?'Loo oma ligipääs':'Tere tulemast!'),E('p',activate?'Vali isiklik parool. Kutse kehtib ühe korra.':'Siin näed oma vahetusi ja registreeritud töötunde.','muted'));
  const form=E('form');panel.append(form);
  const [cl,ci]=field('Ettevõtte kood','company','text',company,'organization');
  const [el,ei]=field('E-posti aadress','email','email',email,'username');
  const [pl,pi]=field('Parool','password','password','',activate?'new-password':'current-password');
  form.append(cl,el);
  let co,ti;
  if(activate){const [l,i]=field('Kutsekood','invite','text',provided||invite||'');co=i;form.append(l);}
  form.append(pl);
  if(!activate){const [l,i]=field('6-kohaline autentimiskood','totp','text','','one-time-code');ti=i;ti.inputMode='numeric';ti.maxLength=6;ti.pattern='[0-9]{6}';form.append(l);}
  const submit=E('button',activate?'Loo ligipääs':'Logi sisse','wide');submit.id=activate?'activate':'login';form.append(submit,msg);
  panel.append(button(activate?'Mul on juba konto':'Mul on kutsekood',()=>authView(!activate),'quiet wide'));
  form.addEventListener('submit',async ev=>{
    ev.preventDefault();if(busy)return;busy=true;submit.disabled=true;
    company=ci.value.trim();email=ei.value.trim().toLowerCase();
    try{localStorage.setItem('axar_people_company',company);}catch{}
    try{
      if(activate){const d=await call('/activate',{tenant_id:company,email,code:co.value.trim(),password:pi.value},false);
        pi.value='';co.value='';root.replaceChildren();const card=E('section','','card login');root.append(card);
        card.append(E('h1','Lisa autentimisrakendus'),E('p','Lisa oma autentimisrakendusse uus AXAR PEOPLE konto. Sisesta allolev salajane võti. Ära jaga seda kellelegi.','muted'),E('code',d.totp_secret,'code'));
        if(d.otpauth_uri?.startsWith('otpauth://totp/')){
          const a=E('a','Ava autentimisrakendus','auth-app');a.href=d.otpauth_uri;a.rel='noreferrer';card.append(a);
        }
        card.append(button('Kopeeri võti',async()=>{try{await navigator.clipboard.writeText(d.totp_secret);}catch{const range=document.createRange();range.selectNodeContents(card.querySelector('code'));getSelection().removeAllRanges();getSelection().addRange(range);}},'quiet wide'),
          button('Olen lisanud · logi sisse',()=>authView(false),'wide','setup-done'));
      }else{
        const d=await call('/login',{tenant_id:company,email,password:pi.value,totp:ti.value},false);
        token=d.token;try{sessionStorage.setItem('axar_people_session',token);}catch{}
        pi.value='';ti.value='';logout.hidden=false;day=null;await show();
      }
    }catch(e){error(msg,friendly(e));}
    finally{busy=false;submit.disabled=false;}
  });
}
function localDate(iso,tz){return new Intl.DateTimeFormat('sv-SE',{timeZone:tz,year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date(iso));}
function dateLabel(iso,tz){return new Intl.DateTimeFormat('et-EE',{timeZone:tz,weekday:'long',day:'numeric',month:'long'}).format(new Date(iso));}
function clock(iso,tz){return iso?new Intl.DateTimeFormat('et-EE',{timeZone:tz,hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(iso)):'töötab';}
const brief=d=>new Intl.DateTimeFormat('et-EE',{day:'numeric',month:'numeric',year:'numeric',timeZone:'UTC'}).format(new Date(d+'T12:00Z'));
const add=(d,n)=>{const x=new Date(d+'T12:00Z');x.setUTCDate(x.getUTCDate()+n);return x.toISOString().slice(0,10);};
function monday(d){return add(d,-((new Date(d+'T12:00Z').getUTCDay()+6)%7));}
const hours=n=>new Intl.NumberFormat('et-EE',{maximumFractionDigits:2}).format(n/3600)+' h';
async function show(){
  const mine=++generation;root.replaceChildren(E('p','Laadin sinu graafikut…','muted'));
  try{
    if(!day){const current=await call('/schedule?days=1');if(mine!==generation||!token)return;day=monday(current.date_from);}
    const data=await call('/schedule?date_from='+day+'&days=7');
    if(mine!==generation||!token)return;
    const tz=data.timezone;root.replaceChildren(E('h1','Tere, '+data.name+'!'),E('p',data.company,'muted'));
    const nav=E('nav','','nav');for(const [id,label] of [['schedule','Minu graafik'],['attendance','Minu tööaeg'],['contracts','Minu lepingud'],['safe','Minu enesekontroll']]){
      const b=button(label,()=>{mode=id;show();},'quiet','view-'+id);b.setAttribute('aria-pressed',String(mode===id));nav.append(b);}
    root.append(nav);
    if(mode==='safe'){
      const content=E('section');content.dataset.safeOperational='true';root.append(content);
      const live=()=>mine===generation&&!!token&&content.isConnected;
      async function refreshSafe(){
        const stage=E('section');
        try{
          await showSafe({root:stage,scope:root,E,button,field,error,call,live,refresh:refreshSafe});
          if(live())content.replaceChildren(...stage.childNodes);
        }catch(e){
          if(!live())return;
          if(e.status===401){authView(false);return;}
          if(e.status===403){error(content,friendly(e));return;}
          safeReadFailed(content,'safe-refresh-retry',()=>safeWrite(root,null,refreshSafe));
        }
      }
      await refreshSafe();return;
    }
    if(mode==='contracts'){
      const rows=await call('/contracts');if(mine!==generation||!token)return;
      root.append(E('h2','Minu dokumendid'),E('p','Lugemisest märku andmine ei ole digiallkiri.','muted'));
      if(!rows.length)root.append(E('p','Sulle ei ole praegu avaldatud ühtegi dokumenti.','muted'));
      for(const r of rows){
        const c=E('section','','card'),msg=E('div');
        const kind={employment:'Tööleping',amendment:'Lepingu lisa',termination:'Lõpetamise dokument'};
        c.append(E('h3',kind[r.kind]||'Dokument'),E('p','Versioon '+r.revision+' · '+(r.acknowledged_at?'Lugemine kinnitatud':'Lugemine kinnitamata'),'muted'));
        c.append(button('Vaata dokumenti',async()=>{
          try{const d=await call('/contracts/'+encodeURIComponent(r.series_id));if(mine!==generation||!token)return;
            msg.replaceChildren(E('h3',d.document.title),E('p',d.document.employer+' · '+d.document.employee),
              E('p','Jõustub: '+d.document.effective_from),E('p',d.document.terms,'contract-text'));
            if(d.document.pay_term){const t=d.document.pay_term;msg.append(E('p','Seotud tasukokkulepe: '+(t.gross_cents/100).toLocaleString('et-EE')+' € · '+(t.kind==='hourly'?'tunnitasu':'kuutasu')));}
            if(!d.acknowledged_at)msg.append(button('Olen dokumendi läbi lugenud (ei allkirjasta)',async()=>{
              try{await call('/contracts/acknowledge',{series_id:d.series_id,revision:d.revision,content_hash:d.content_hash});if(mine===generation)await show();}
              catch(e){error(msg,'Dokumenti ei saanud kinnitada. Värskenda ja proovi uuesti.');}
            },'wide','contract-ack'));
          }catch(e){if(mine===generation)error(msg,'Dokumenti ei õnnestunud avada.');}
        },'quiet','contract-'+r.series_id),msg);root.append(c);
      }
      return;
    }
    const week=E('div','','week');
    week.append(button('‹ Eelmine',()=>{day=add(day,-7);show();},'quiet','prev'),E('strong',brief(day)+' – '+brief(add(day,6))),button('Järgmine ›',()=>{day=add(day,7);show();},'quiet','next'));root.append(week);
    if(mode==='attendance'){
      const total=data.attendance.reduce((sum,r)=>sum+r.paid_seconds,0);
      const card=E('section','','card');card.append(E('p','Registreeritud tasustatud aeg','muted'),E('div',hours(total),'hours'),E('p','Tööaeg ei ole veel lõplik palgaarvestus.','muted'));root.append(card);
      if(data.clock_observations?.length){
        root.append(E('h2','Kellast registreeritud tõendid'));
        const labels={open:'Avatud',held:'Vajab selgitust',explained:'Selgitatud',unreviewed:'Ülevaatamata',draft:'Mustand',approved:'Kinnitatud',inconsistent:'Kontrollimisel'};
        for(const r of data.clock_observations){const c=E('section','','card');c.append(E('strong',r.location+(r.position?' · '+r.position:'')),E('p',dateLabel(r.starts_at,tz)+' · '+clock(r.starts_at,tz)+' – '+clock(r.ends_at,tz)),E('p',labels[r.status]||r.status,'muted'));root.append(c);}
      }
      if(!data.attendance.length)root.append(E('p','Sel nädalal pole tööaega registreeritud.','muted'));
      for(const r of data.attendance){const c=E('section','','card');c.append(E('strong',r.location+' · '+r.position),E('p',dateLabel(r.starts_at,tz)+' · '+clock(r.starts_at,tz)+' – '+clock(r.ends_at,tz)),E('p',hours(r.paid_seconds)+' · '+(r.status==='approved'?'Kinnitatud':'Ülevaatamisel'),'muted'));root.append(c);}return;
    }
    const todo=data.shifts.filter(r=>!r.acknowledged_at);
    if(todo.length)root.append(E('p',todo.length+' vahetust vajab sinu kinnitust.','notice'));
    const upcoming=data.shifts.filter(r=>r.status==='published'&&new Date(r.ends_at)>new Date(data.as_of)).sort((a,b)=>a.starts_at.localeCompare(b.starts_at))[0];
    if(upcoming){const card=E('section','','card next');card.append(E('p','Järgmine vahetus','muted'),E('h2',upcoming.location+' · '+upcoming.position),E('p',dateLabel(upcoming.starts_at,tz)+' · '+clock(upcoming.starts_at,tz)+'–'+clock(upcoming.ends_at,tz)));root.append(card);}
    if(!data.shifts.length){root.append(E('p','Sel nädalal pole sulle avaldatud vahetusi.','muted'));return;}
    root.append(E('h2','Sinu avaldatud vahetused'));
    for(const r of data.shifts){
      const changed=!!r.previous&&!r.acknowledged_at,c=E('article','','card shift'+(changed?' changed':''));
      const l=E('div','','left');l.append(E('p',dateLabel(r.starts_at,tz),'muted'),E('strong',r.location),E('p',r.position));c.append(l,E('span',r.status==='cancelled'?'Tühistatud':r.acknowledged_at?'Kinnitatud':changed?'Muudetud':'Uus',r.acknowledged_at?'pill':'pill warn'));
      const details=E('div','','details');details.append(E('strong',clock(r.starts_at,tz)+'–'+clock(r.ends_at,tz)+(localDate(r.starts_at,tz)!==localDate(r.ends_at,tz)?' (+1 päev)':'')));
      if(r.previous)details.append(E('p','Enne: '+r.previous.location+' · '+r.previous.position+' · '+dateLabel(r.previous.starts_at,tz)+' '+clock(r.previous.starts_at,tz)+'–'+clock(r.previous.ends_at,tz),'muted'));
      c.append(details);if(!r.acknowledged_at){const msg=E('div');const b=button(r.status==='cancelled'?'Sain tühistamisest aru':'Sain vahetusest aru',async()=>{b.disabled=true;try{await call('/acknowledge',{series_id:r.series_id,revision:r.revision});if(mine===generation)await show();}catch(e){error(msg,friendly(e));if(e.status===409)msg.append(button('Värskenda',show));b.disabled=false;}},'wide','ack-'+r.series_id);c.append(b,msg);}
      root.append(c);
    }
  }catch(e){if(mine!==generation)return;if(e.status===401){authView(false);return;}root.replaceChildren(E('h1','Ei õnnestunud laadida'),E('p',friendly(e),'alert'),button('Proovi uuesti',show));}
}
logout.addEventListener('click',async()=>{const old=token;wipe();authView(false);if(old)try{await fetch('/api/v1/auth/logout',{method:'POST',headers:{Authorization:'Bearer '+old},cache:'no-store'});}catch{}});
if(invite)authView(true);else{try{token=sessionStorage.getItem('axar_people_session');}catch{}if(token){logout.hidden=false;show();}else authView(false);}
