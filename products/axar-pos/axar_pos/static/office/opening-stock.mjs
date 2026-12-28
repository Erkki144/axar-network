// Opening balances use the existing inventory workflow and explicit human confirmation.
import { formatEuro, parseEuroInput } from '../one/format.mjs';

const BASE='/api/v1/inventory/opening-stock';
const UNIT={kg:'kg',l:'l',pcs:'tk'};
const STATES={draft:'Mustand',posted:'Kinnitatud',cancelled:'Tühistatud',superseded:'Asendatud'};
const wall=iso=>{
  const parts=new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Tallinn',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(new Date(iso));
  const get=k=>parts.find(p=>p.type===k).value;
  return `${get('year')}-${get('month')}-${get('day')}T${get('hour')}:${get('minute')}`;
};
function instant(value){
  const naive=Date.parse(value+':00Z');
  if(!Number.isFinite(naive))throw Error('Kontrolli algseisu kuupäeva ja kellaaega.');
  const found=[];
  for(let offset=-14*60;offset<=14*60;offset+=15){const d=new Date(naive-offset*60000);if(wall(d.toISOString())===value)found.push(d.toISOString());}
  if(found.length!==1)throw Error('See Eesti kellaaeg on ajamuutuse tõttu ebaselge või puudub.');
  return found[0];
}
const dollars=s=>/^0+(?:[.,]0{1,2})?$/.test(s.trim())?0:parseEuroInput(s);

export async function renderOpeningStock(body,ctx){
  const {api,el,field,stateBox,announce,errText,fillOwn,goodsSelect,items,whName,formatQty,parseQty,wholeCompany,back}=ctx;
  const box=el('section');box.id='opening-stock';body.replaceChildren(box);
  const btn=(label,id,fn,primary=false)=>{const b=el('button',primary?'primary-btn':'secondary-btn',label);b.type='button';b.id=id;b.addEventListener('click',fn);return b;};
  const message=(node,kind,txt)=>node.replaceChildren(stateBox(kind,txt));
  function title(){box.replaceChildren(btn('← Inventuur','opening-back',back),el('div','section-label','Alginventuur'),
      el('p','muted','Ainult uue, liikumisteta lao avamiseks. Sisesta olemasoleva kauba kogus ja tegelik koguväärtus. See ei ole ostuarve ega müügitulu.'));}
  async function review(doc){
    if(!box.isConnected)return;
    title();box.append(el('div','section-label',`${whName(doc.warehouse_id)} · ${STATES[doc.status]}`),
      el('p',null,`Algseis ${wall(doc.as_of).replace('T',' ')} · ${doc.source}`));
    const list=el('div','inv-form');list.id='opening-review';
    for(const x of doc.lines)list.append(el('p',null,`${x.name} (${x.sku}) · ${formatQty(x.qty_micro,x.uom)} · ${formatEuro(x.value_cents)}`));
    box.append(list,el('strong',null,`Kokku ${formatEuro(doc.total_cents)}`));
    if(doc.status==='posted')box.append(stateBox('ok','Algseis on kinnitatud. Raamatupidamise algsaldo kanne on ettevalmistamiseks, mitte välisesse süsteemi saadetud.'));
    if(doc.status==='draft'){
      const confirm=el('input');confirm.type='checkbox';confirm.id='opening-cutover-confirm';
      const msg=el('div');msg.setAttribute('role','status');msg.id='opening-decision-msg';
      let busy=false;
      const submit=btn('Kinnita algseis','opening-post',async()=>{
        if(busy||!confirm.checked)return;busy=true;submit.disabled=true;cancel.disabled=true;
        try{const r=await api(`${BASE}/${doc.id}/post`,{method:'POST',body:{cutover_confirmed:true}});announce('Algseis kinnitatud');await review(r.data);}
        catch(e){message(msg,'error',errText(e));}finally{busy=false;submit.disabled=!confirm.checked;cancel.disabled=false;}
      },true);submit.disabled=true;
      confirm.addEventListener('change',()=>{submit.disabled=!confirm.checked||busy;});
      const cancel=btn('Tühista mustand','opening-cancel',async()=>{
        if(busy)return;busy=true;cancel.disabled=true;submit.disabled=true;
        try{const r=await api(`${BASE}/${doc.id}/cancel`,{method:'POST'});await review(r.data);}
        catch(e){message(msg,'error',errText(e));}finally{busy=false;cancel.disabled=false;submit.disabled=!confirm.checked;}
      });
      if(wholeCompany())box.append(field('Ladu pole veel müügiks avatud, varasemad tehingud on kooskõlastatud ja loetud kogused kontrollitud',confirm),submit);
      else box.append(stateBox('warning','Kinnitada saab omanik või kogu ettevõtte juhataja.'));
      box.append(cancel,msg);
    }
    box.append(btn('Alginventuuride nimekiri','opening-list',render));
  }
  async function render(){
    title();const form=el('div','inv-form');form.id='opening-form';
    const wh=el('select');wh.id='opening-wh';const can=fillOwn(wh);
    const time=el('input');time.type='datetime-local';time.id='opening-time';time.value=wall(new Date().toISOString());
    const source=el('input');source.id='opening-source';source.maxLength=300;source.placeholder='nt allkirjastatud algsaldo leht';
    const rows=el('div');rows.id='opening-rows';const msg=el('div');msg.id='opening-msg';msg.setAttribute('role','status');
    function add(){
      const row=el('div','inv-form');row.classList.add('opening-row');
      const item=el('select');const opt=el('option',null,'Vali laokaup');opt.value='';item.append(opt);goodsSelect(item,items.filter(x=>x.active!==false));
      const qty=el('input');qty.inputMode='decimal';qty.placeholder='0';const val=el('input');val.inputMode='decimal';val.placeholder='0,00';
      const zero=el('input');zero.type='checkbox';const unit=el('span',null,'');
      item.addEventListener('change',()=>{const it=items.find(x=>x.id===Number(item.value));unit.textContent=it?` (${UNIT[it.uom]||it.uom})`:'';});
      const q=field('Kogus',qty);q.querySelector('span').append(unit);
      row.append(field('Laokaup',item),q,field('Koguväärtus € (KM-ta)',val),field('Kaubal on tõendatult nullväärtus',zero),
        btn('Eemalda rida','',()=>row.remove()));rows.append(row);
    }
    add();let key=null,last='',busy=false;
    const prepare=btn('Salvesta kontrollimiseks','opening-prepare',async()=>{
      if(busy)return;
      try{
        const lines=[...rows.children].map((r,i)=>{const [item]=r.querySelectorAll('select');const [q,v,z]=r.querySelectorAll('input');
          const qty=parseQty(q.value),value=dollars(v.value);
          if(!item.value||qty==null||value==null||value<0||(!v.value.trim())||(value===0&&!z.checked))throw Error(`Rida ${i+1}: vali kaup, kogus ja kinnitatud väärtus.`);
          return {item_id:Number(item.value),qty_micro:qty,value_cents:value,confirm_zero_value:z.checked};});
        if(!source.value.trim()||!lines.length)throw Error('Lisa vähemalt üks kaup ja algväärtuse allikas.');
        const data={warehouse_id:Number(wh.value),as_of:instant(time.value),source:source.value.trim(),lines};
        const signature=JSON.stringify(data);if(signature!==last){last=signature;key=crypto.randomUUID();}
        busy=true;prepare.disabled=true;const r=await api(BASE,{method:'POST',headers:{'Idempotency-Key':key},body:data});
        await review(r.data);
      }catch(e){message(msg,'error',errText(e));}finally{busy=false;prepare.disabled=!can;}
    },true);prepare.disabled=!can;
    form.append(field('Ladu',wh),field('Algseisu kuupäev ja kellaaeg (Eesti aeg)',time),field('Väärtuse allikas / dokument',source),
      rows,btn('Lisa kaup','opening-add',add),prepare,msg);box.append(form);
    const history=el('div');history.id='opening-history';box.append(el('div','section-label','Varasemad algseisud'),history);
    try{const {data}=await api(BASE);if(!history.isConnected)return;
      for(const doc of data){const r=el('div','inv-form');r.append(el('p',null,`${whName(doc.warehouse_id)} · ${STATES[doc.status]} · ${formatEuro(doc.total_cents)}`),
          btn('Ava','opening-doc-'+doc.id,async()=>{const r=await api(`${BASE}/${doc.id}`);await review(r.data);}));history.append(r);}
      if(!data.length)history.append(el('p','muted','Alginventuure pole veel tehtud.'));
    }catch(e){if(history.isConnected)message(history,'error',errText(e));}
  }
  await render();
}
