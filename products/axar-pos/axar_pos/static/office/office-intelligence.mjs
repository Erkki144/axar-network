import { officeLabel } from './office-navigation.mjs';
// AXAR Intelligence R2: a company owner can read actual AXAR data even when
// the optional hosted planner is disabled. Browser code has no provider key.
import { formatEuro } from '../one/format.mjs';
import { when } from '../one/dates.mjs';
import {transferAdvice} from './office-transfer-advice.mjs';
import { createKeptForms } from './fill.mjs';
import { sourceReview } from './office-receiving-source.mjs';

const BASE = '/api/v1/admin/ai';
const LABELS = {
  sales: 'Müük kokku', site_result: 'Müügikoha tulemus',
  stock: 'Laoseis', staffing: 'Tööjõud', order_advice: 'Tellimisvajadus',
};
const SOURCES = {
  sales: 'Müügiaruanne', site_result: 'Tööaeg ja töötasu · päevatulemus',
  stock: 'Ladu · laoseis', staffing: 'Tööaeg ja töötasu · töötajad',
  order_advice: 'Ladu · tellimisvajadus',
};
const missing = 'Andmed puuduvad';
const euro = n => Number.isInteger(n) ? formatEuro(n) : missing;
const qty = (n,uom='') => Number.isInteger(n)
  ? new Intl.NumberFormat('et-EE',{maximumFractionDigits:6}).format(n/1000000)+(uom?' '+uom:'') : missing;
const hours = n => Number.isInteger(n)
  ? new Intl.NumberFormat('et-EE',{maximumFractionDigits:2}).format(n/3600)+' h' : missing;
const count = n => Number.isInteger(n) ? String(n) : missing;
const est = s => ({confirmed:'Kinnitatud',estimated:'Hinnang',missing:'Andmed puuduvad'}[s]||'Kontrolli andmeid');

export function createIntelligenceOffice({call,el,stateBox,button,field,errText,signedIn=()=>true}) {
  let generation = 0;
  let wording='';                                             // a question half written
  const forms=createKeptForms(el);let paper=null;             // a paper that is being received waits while its user looks elsewhere
  const newPaper=()=>{const p=sourceReview({call,el,stateBox,button,field,errText,signedIn});paper=p;return forms.watch('paper',p,()=>p.typed());};
  function paperPanel(body){
    if(paper?.stored)forms.drop('paper');                    // stored and seen: the next one begins empty
    const p=forms.form('paper',()=>paper?.unseen?paper:newPaper(),()=>{paper.gone=true;void render(body);});
    if(p===paper)void p.back();
    return p;
  }
  async function render(body,initialTool=null) {
    const ownGeneration=++generation;
    body.replaceChildren();
    const h=el('div','inv-head');
    h.append(el('div','section-label',officeLabel('intelligence')),el('span','ai-status','Kontrollin ühendust…'));
    body.append(h,el('p','muted','Küsi ettevõtte andmeid. Raha, kogused ja tööaeg arvutab AXAR, mitte AI.'));
    const statusBox=el('div','ai-provider-status');statusBox.id='ai-provider-status';
    const question=el('textarea','ai-question');question.id='ai-question';question.rows=2;question.maxLength=1000;question.value=wording;question.addEventListener('input',()=>{wording=question.value;});
    question.placeholder='Näiteks: milline müügikoht teenis täna kõige rohkem?';
    const ask=button('Küsi AXARilt','primary-btn','ai-ask',()=>runQuestion());
    question.disabled=true;ask.disabled=true;
    const toolbar=el('div','ai-prompt');
    toolbar.hidden=true;toolbar.append(field('Sinu küsimus',question),ask);
    const filters=el('div','ai-filters');
    const from=el('input');from.type='date';from.id='ai-from';
    const to=el('input');to.type='date';to.id='ai-to';
    const place=el('select');place.id='ai-place';
    const warehouse=el('select');warehouse.id='ai-warehouse';
    const query=el('input');query.type='search';query.id='ai-stock-query';query.maxLength=100;
    query.placeholder='Kauba nimi või kood';
    const opt=(value,name)=>{const o=el('option',null,name);o.value=String(value);return o;};
    place.append(opt('','Kõik müügikohad'));warehouse.append(opt('','Kõik laod'));
    filters.append(field('Alates',from),field('Kuni / äripäev',to),field('Müügikoht',place),
      field('Ladu',warehouse),field('Otsi kaupa',query));
    const actions=el('div','ai-actions');
    const quickButtons=[];
    for(const [name,label] of Object.entries(LABELS)){
      const b=button(label,'secondary-btn','ai-read-'+name,()=>runRead(name));
      b.disabled=true;quickButtons.push(b);actions.append(b);
    }
    const note=el('p','muted','Müük kokku hõlmab kogu ettevõtet; laoseis ja tellimisvajadus näitavad praegust seisu.');
    const output=el('section','ai-output');output.id='ai-output';output.setAttribute('aria-live','polite');
    output.append(el('p','muted','Vali kiire andmevaade või küsi AXARilt.'));
    const details=el('details','ai-detail');details.id='ai-filters-toggle';
    details.append(el('summary',null,'Täpsusta päringut · kuupäev, koht, ladu'),filters);
    const transfers=transferAdvice({call,el,stateBox,button,field,errText});
    body.append(statusBox,toolbar,el('h3',null,'Kiired andmevaated'),actions,details,note,output,transfers,paperPanel(body));
    let seq=0,enabled=false;
    const current=(request)=>ownGeneration===generation && body.isConnected && request===seq;
    const clear=(message)=>output.replaceChildren(stateBox('warning',message));
    const val=el=>el.value||null;
    const numeric=el=>el.value?Number(el.value):null;
    const warehouseName=id=>[...warehouse.options].find(x=>x.value===String(id))?.textContent||'Ladu '+id;
    function args(name){
      if(name==='sales')return {date_from:val(from),date_to:val(to)};
      if(name==='stock')return {warehouse_id:numeric(warehouse),item_query:query.value.trim()||null};
      if(name==='order_advice')return {location_id:numeric(place)};
      return {day:val(to),location_id:numeric(place)};
    }
    async function read(plan,request){
      const r=await call(BASE+'/read',{method:'POST',body:plan});
      if(!current(request))return;
      show(r.data);
    }
    async function runRead(name){
      const request=++seq;clear('AXAR loeb andmeid…');
      try{await read({tool:name,arguments:args(name)},request);}
      catch(e){if(current(request))output.replaceChildren(stateBox('error',errText(e)));}
    }
    async function runQuestion(){
      if(!enabled)return;
      const text=question.value.trim();
      if(!text){clear('Kirjuta kõigepealt küsimus.');question.focus();return;}
      const request=++seq;clear('AI valmistab ette lubatud päringu…');
      try{
        const r=await call(BASE+'/plan',{method:'POST',body:{question:text}});
        if(!current(request))return; // do not run a stale plan after switching view/request
        clear('AXAR arvutab tegelikud andmed…');
        await read(r.data,request);
      }catch(e){if(current(request))output.replaceChildren(stateBox('error',errText(e)));}
    }
    function card(title,entries,measure=null,max=0){
      const a=el('article','ai-card');a.append(el('h4',null,title));
      const dl=el('dl','ai-values');
      for(const [name,value] of entries){
        const dt=el('dt',null,name),dd=el('dd',null,value);
        if(value===missing)dd.classList.add('ai-missing');dl.append(dt,dd);
      }
      a.append(dl);
      if(Number.isInteger(measure)&&max>0){
        const meter=el('meter','ai-measure');
        meter.min=-max;meter.max=max;meter.value=measure;
        meter.setAttribute('aria-label',title+' '+euro(measure));a.append(meter);
      }
      return a;
    }
    function show(result){
      const data=result.data||{},rows=data.rows||[];
      output.replaceChildren(el('h3',null,LABELS[result.tool]||'AXARi andmed'));
      output.append(el('p','muted','Allikas: '+(SOURCES[result.tool]||'AXAR')+' · '+when(result.as_of)+' · ainult lugemine'));
      if(data.settlement)output.append(el('p','muted','Juhtimisarvestus, mitte lõplik palgaarvestus ega kinnitatud raamatupidamine.'));
      if(data.truncated)output.append(stateBox('warning','Näidatakse esimesi '+rows.length+' / '+data.total_rows+' rida. Täpsusta filtrit.'));
      if(result.tool==='staffing'&&!data.live_available)output.append(stateBox('warning','Reaalaja kohalolek on nähtav ainult tänase päeva kohta.'));
      if(result.tool==='order_advice'&&data.internal_transfer){
        const r=data.internal_transfer, section=el('section','ai-output');section.id='ai-rebalance';
        section.append(el('h4',null,'Enne ostmist · sisemised laosiirded'),
          el('p','muted','Arvestuslik soovitus. Lähtelao seadistatud sihtvaru jäetakse alles; teel olevat kaupa ei liigutata. Kinnita ainult tegelik üleandmine.'));
        if(r.legs.length){
          for(const x of r.legs)section.append(el('p',null,x.source_name+' → '+x.destination_name+' · '+x.name+' · '+qty(x.qty_micro,x.uom)));
          section.append(button('Valmista siirdeplaan','primary-btn','ai-prepare-rebalance',()=>transfers.offerTransfers(r.legs)));
        }else section.append(el('p','muted','Seadistatud varude põhjal pole sisemist ülejääki, mida siirata.'));
        if(r.limit_reached)section.append(stateBox('warning','Kõiki siirdeid korraga ei kuvata; kontrolli kuni 100 siiret ja arvuta uuesti.'));
        for(const x of r.remaining){
          if(x.hold_reason)section.append(stateBox('warning',x.name+' · '+warehouseName(x.warehouse_id)+': negatiivne laoseis, kontrolli tegelikku kaupa.'));
          else if(x.proposed_transfer_micro)section.append(el('p',null,x.name+' · '+warehouseName(x.warehouse_id)+': pärast soovitatud siiret vajaka '+qty(x.remaining_need_micro,x.uom)+(x.remaining_purchase_micro===null?'':' · võimalik ost '+qty(x.remaining_purchase_micro,x.uom))));
        }
        section.append(el('p','muted','Allolev tellimisvajadus põhineb praegusel laoseisul. Pärast tegelikku siiret arvuta uuesti.'));output.append(section);
      }
      const grid=el('div','ai-cards');
      const metric=result.tool==='sales'?'net_revenue_cents':result.tool==='site_result'?'operating_result_cents':null;
      const max=metric?Math.max(0,...rows.map(r=>Number.isInteger(r[metric])?Math.abs(r[metric]):0)):0;
      for(const r of rows){
        let title,fields;
        if(result.tool==='sales'){
          title=r.business_date;fields=[['Netomüük KM-ta',euro(r.net_revenue_cents)],['Müük tagastustega, KM-ga',euro(r.net_total_cents)],
            ['Käibemaks',euro(r.net_vat_cents)],['Müügid',count(r.sale_count)],['Tagastused',count(r.refund_count)]];
        }else if(result.tool==='site_result'){
          title=r.name;fields=[['Netomüük',euro(r.net_revenue_cents)],['Kaubakulu',euro(r.cogs_cents)],['Tööjõukulu',euro(r.labour_cents)],
            ['Rent',euro(r.rent_cents)],['Muud kulud',euro(r.other_cents)],...(r.event_goods_cents?[['Sündmuste kaup',euro(r.event_goods_cents)]]:[]),['Laokadu',euro(r.stock_loss_cents)],
            ['Päevatulemus',euro(r.operating_result_cents)],['Tööjõu alus',est(r.labour_status)],['Juhtimiskinnitus',r.ready_to_confirm?'Valmis ülevaatuseks':'Veel kontrollida']];
        }else if(result.tool==='stock'){
          title=r.name+' · '+r.sku;fields=[['Ladu',warehouseName(r.warehouse_id)],
            ['Kogus',qty(r.qty_micro,r.uom)],['Väärtus',euro(r.value_cents)],['Seis',r.negative?'Negatiivne laoseis':'Registreeritud']];
        }else if(result.tool==='staffing'){
          title=r.name;fields=[['Töötajad',count(r.staff_count)],['Tegelik aeg',hours(r.paid_seconds)],['Tööjõukulu',euro(r.labour_cents)],
            ['Graafiku aeg',hours(r.planned_paid_seconds)],['Graafiku tööjõukulu',euro(r.planned_labour_cents)],['Alus',est(r.labour_status)]];
        }else{
          title=r.name+' · '+r.sku;
          fields=[['Ladu',warehouseName(r.warehouse_id)],
            ['Laos',qty(r.qty_micro,r.uom)],['Teel',qty(r.on_way_qty_micro,r.uom)],
            ['Tellimissoovitus',qty(r.order_qty_micro,r.uom)],['Pakke',count(r.pack_count)],
            ['Hinnanguline netosumma',euro(r.net_cents)]];
        }
        grid.append(card(title,fields,metric?r[metric]:null,max));
      }
      if(!rows.length)grid.append(el('p','muted',result.tool==='order_advice'?'Seadistatud miinimumide põhjal pole tellimisvajadust.':'Selle valiku kohta pole registreeritud ridu.'));
      output.append(grid);
      if(result.tool==='staffing'&&data.live_available){
        output.append(el('h4',null,'Kohalolek praegu'));
        for(const p of data.staffing||[])output.append(el('p',null,p.name+' · '+p.place+' · '+({working:'Tööl',on_break:'Pausil',working_elsewhere:'Teises kohas',not_recorded:'Tööaeg registreerimata'}[p.status]||'Kontrolli')));
      }
    }
    try{
      const [st,locs,wh]=await Promise.all([call(BASE+'/status'),call('/api/v1/admin/locations'),call('/api/v1/inventory/warehouses')]);
      if(ownGeneration!==generation||!body.isConnected)return;
      enabled=st.data.external_enabled===true;
      statusBox.append(stateBox(enabled?'ok':'warning',enabled?'OpenAI ühendus aktiivne. Küsimus saadetakse AI-le, vastus tuleb AXARi andmetest.':'OpenAI välisühendus on väljas. Kiired andmevaated töötavad ilma tasulise AI-ta.'));
      toolbar.hidden=!enabled;question.disabled=!enabled;ask.disabled=!enabled;
      from.value=st.data.business_date||'';to.value=st.data.business_date||'';
      for(const b of quickButtons)b.disabled=false;
      for(const l of locs.data.locations||[])place.append(opt(l.id,l.name));
      for(const w of wh.data||[])warehouse.append(opt(w.id,w.name));
      h.querySelector('.ai-status').textContent=enabled?'AI ühendatud':'Kohalik andmestik';
      if(initialTool && Object.hasOwn(LABELS,initialTool))await runRead(initialTool);
    }catch(e){
      if(ownGeneration===generation&&body.isConnected)statusBox.append(stateBox('error',errText(e)));
    }
  }
  return {render,unfinished:forms.any};
}
