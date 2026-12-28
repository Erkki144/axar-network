// C1 — internal menu estimate; no financial or stock writes, no saved proposal.
import { formatEuro, parseEuroInput } from '../one/format.mjs';

const COSTS = [['labour', 'Tööjõukulu'], ['transport', 'Transport'], ['rental', 'Rent ja inventar'],
  ['packaging', 'Pakendid'], ['other', 'Muud kulud'], ['overhead', 'Üldkulud']];
const UNITS = { pcs: 'tk', kg: 'kg', l: 'l' };
/** Format approved integer micro-units/basis points without losing a decimal digit. */
export function displayScaledInteger(value, digits) {
  if (!Number.isSafeInteger(value) || !Number.isInteger(digits) || digits<0 || digits>6) return '—';
  const n=BigInt(value), abs=n<0n?-n:n, scale=10n**BigInt(digits);
  const fraction=(abs%scale).toString().padStart(digits,'0').replace(/0+$/,'');
  return (n<0n?'−':'')+(abs/scale).toLocaleString('et-EE')+(fraction?','+fraction:'');
}
const qty = (micro, unit) => `${displayScaledInteger(micro,6)} ${UNITS[unit] || unit}`;

export function createCateringOffice({ call, el, stateBox, button, field, errText }) {
  async function render(body) {
    body.replaceChildren(el('div', 'section-label', 'Catering · menüümeister'), el('p', 'muted', 'Laadin tooteid ja ladusid…'));
    let offers, warehouses, meta;
    try {
      const [o,w,m] = await Promise.all([call('/api/v1/inventory/offers'), call('/api/v1/inventory/warehouses'), call('/api/v1/inventory/catering/meta')]);
      offers = o.data; warehouses = w.data.filter(x => x.can_receive); meta=m.data;
    } catch (e) {
      if (body.isConnected) body.replaceChildren(stateBox('error', errText(e)),
        button('Proovi uuesti', 'secondary-btn', 'catering-retry', () => render(body)));
      return;
    }
    if (!body.isConnected) return;
    const box = el('div', 'catering-workspace'); box.id = 'catering';
    const rows = [], costInputs = new Map(), result = el('div', 'catering-result'); result.id = 'catering-result';
    const msg = el('div'); msg.setAttribute('role','status');
    let revision = 0, pending = false;
    const invalidate = () => {
      revision++;
      result.replaceChildren(stateBox('empty', 'Arvuta menüü, et näha uuendatud ülevaadet.'));
    };
    const input = (id, value, type='text') => { const i = el('input'); i.id=id; i.type=type; i.value=value; return i; };
    const select = (id, values) => {
      const s = el('select'); s.id = id;
      for (const [v,t] of values) { const opt = el('option',null,t); opt.value=v; s.append(opt); }
      return s;
    };
    const watch = (node) => { node.addEventListener('input',invalidate); node.addEventListener('change',invalidate); return node; };
    const guests = watch(input('catering-guests','80','number')); guests.min='1'; guests.max='10000';
    const day = watch(input('catering-day',meta.today,'date'));day.min=meta.today;
    const warehouse = watch(select('catering-warehouse', warehouses.map(w=>[w.id,w.name+' · '+w.code])));
    const menu = el('div','catering-lines'); menu.id='catering-lines';
    const search = input('catering-search',''); search.placeholder='Otsi toodet nimetuse või koodi järgi';
    const matches = el('div','catering-matches'); matches.id='catering-matches';
    function totalRows() {
      const filtered = offers.filter(p => (p.name+' '+p.sku).toLocaleLowerCase('et-EE').includes(search.value.trim().toLocaleLowerCase('et-EE')));
      matches.replaceChildren();
      for (const p of filtered.slice(0,40)) {
        const b=button(p.name+' · '+p.sku,'secondary-btn',null,()=>addLine(p));
        b.dataset.productId=p.id; matches.append(b);
      }
      if (!filtered.length) matches.append(el('p','muted','Toodet ei leitud.'));
      if (filtered.length>40) matches.append(el('p','muted',`${filtered.length} vastet. Täpsusta otsingut.`));
    }
    function addLine(p) {
      if (rows.length >= 100) { msg.textContent='Ühes menüüs kuni 100 rida.'; return; }
      const row = el('div','catering-line');
      const count = watch(input(null,'1','number')); count.min='1'; count.max='10000';
      const basis = watch(select(null,[['per_guest','inimese kohta'],['fixed','kokku']]));
      const price = watch(input(null,'')); price.inputMode='decimal';price.placeholder='Hinnakirjast';
      const model={p,count,basis,price,row}; rows.push(model);
      row.append(el('strong',null,p.name),field('Kogus',count),field('Arvestus',basis),
        field('Pakutav ühikuhind KM-ga',price),button('Eemalda','secondary-btn',null,()=>{
          rows.splice(rows.indexOf(model),1);row.remove();invalidate();
        }));
      menu.append(row); invalidate();
    }
    search.addEventListener('input',totalRows);totalRows();
    const settings = el('div','catering-grid');
    settings.append(field('Sündmuse kuupäev',day),field('Külalisi',guests),field('Tootmise / kasumi lähteladu',warehouse));
    const costs = el('div','catering-grid');
    for (const [k,label] of COSTS) {
      const i=watch(input('catering-cost-'+k,'')); i.inputMode='decimal'; i.placeholder='Teadmata';
      costInputs.set(k,i); costs.append(field(label+' (€ KM-ta)',i));
    }
    const zero=button('Märgi täitmata kulud teadlikult nulliks','secondary-btn','catering-zero-costs',()=>{
      for (const i of costInputs.values()) if (!i.value.trim()) i.value='0';invalidate();
    });
    function buildRequest() {
      const integer = (i) => /^\d+$/.test(i.value) && Number.isSafeInteger(Number(i.value)) && Number(i.value)>0 && Number(i.value)<=10000 ? Number(i.value) : null;
      const guestCount=integer(guests);
      if (!guestCount || !warehouse.value || !day.value || !rows.length) throw Error('Vali kuupäev, ladu, külaliste arv ja vähemalt üks menüürida.');
      const lines=rows.map(({p,count,basis,price})=>{
        const n=integer(count),c=price.value.trim()?parseEuroInput(price.value):null;
        if(!n || (price.value.trim() && (c===null||c>100000000)))throw Error(p.name+': kontrolli kogust ja hinda.');
        return {product_id:p.id,count:n,basis:basis.value,proposed_unit_gross_cents:c};
      });
      const costs={};
      for(const [k,i] of costInputs) {
        const value=i.value.trim()?parseEuroInput(i.value):null;
        if(i.value.trim()&&(value===null||value>100000000))throw Error('Kontrolli kulude summasid.');
        costs[k]=value;
      }
      return {warehouse_id:Number(warehouse.value),event_date:day.value,guests:guestCount,lines,costs};
    }
    const calculate=button('Arvuta menüü','primary-btn','catering-calculate',async()=>{
      if(pending)return;
      msg.textContent='';
      let request;
      try{request=buildRequest();}catch(e){msg.textContent=e.message;return;}
      const version=revision;pending=true;calculate.disabled=true;
      result.replaceChildren(el('p','muted','Arvutan…'));
      try{
        const {data}=await call('/api/v1/inventory/catering/preview',{method:'POST',body:request});
        if(body.isConnected&&revision===version)showResult(data);
      }catch(e){if(body.isConnected&&revision===version)result.replaceChildren(stateBox('error',e.code==='variant_required'?'Vali konkreetne tootevariant otsingust.':errText(e)));}
      finally{pending=false;calculate.disabled=false;}
    });
    function showResult(d) {
      const summary=el('div','catering-grid catering-summary');
      for(const [label,value] of [['Müük KM-ta',d.net_cents],['Käibemaks',d.vat_cents],['Hind kokku',d.gross_cents],
        ['Hind inimese kohta KM-ga',d.gross_per_guest_cents],['Arvestuslik kaubakulu',d.food_cost_cents],
        ['Kõik sisestatud kulud',d.total_cost_cents],['Eeldatav tulemus',d.estimated_result_cents]]) {
        const card=el('div','catering-metric');card.append(el('span','muted',label),el('strong',null,formatEuro(value)));summary.append(card);
      }
      const margin=el('div','catering-metric');margin.append(el('span','muted','Eeldatav marginaal'),el('strong',null,
        d.margin_out_of_range?'Väljaspool kuvapiiri':d.margin_bp==null?'—':displayScaledInteger(d.margin_bp,2)+' %'));summary.append(margin);
      const table=el('div','catering-review');
      for (const l of d.menu) {
        const item=el('div','catering-review-row');item.append(el('strong',null,l.name),el('span',null,`${l.quantity} portsjonit · ${formatEuro(l.gross_cents)}`),
          el('small','muted',l.price_source==='manual_estimate'?'Käsitsi pakutud hind':l.price_source==='none'?'Hind puudub':'Hinnakirjast'),
          el('small','muted', l.source_missing?'Retsept või laoseos puudub':l.components.map(c=>c.recipe_version?'retsept v'+c.recipe_version:'laokaup').filter((x,i,a)=>a.indexOf(x)===i).join(', ')));
        table.append(item);
      }
      const goods=el('div','catering-review');
      for (const g of d.goods) {
        const item=el('div','catering-review-row');item.append(el('strong',null,g.name),el('span',null,`Vaja ${qty(g.required_micro,g.uom)} · laos ${qty(g.on_hand_micro,g.uom)}`),
          el('strong',g.shortage_micro?'catering-shortage':null,g.shortage_micro?`Puudu ${qty(g.shortage_micro,g.uom)}`:'Kogus olemas'),
          el('small','muted',`Hinnanguline kulu ${formatEuro(g.estimated_cost_cents)}`),
          el('small','muted',g.direct_allergen_mark==null?'Kauba allergeenimärge kontrollimata':
            g.direct_allergen_mark?'Kaubakaardi allergeenimärge: '+g.direct_allergen_mark:'Kaubakaardil allergeene märkimata'));goods.append(item);
      }
      result.replaceChildren(el('h2','today-title','Menüü ülevaade'),summary);
      const named = { ...Object.fromEntries(COSTS), stock_source:'toote retsept/laoseos',ingredient_cost:'tooraine omahind',inactive_ingredient:'kasutuseta tooraine'};
      if(d.missing_costs.length||d.net_cents===null)result.append(stateBox('error',
        'Täielikku kasumit ei saa arvestada. Puudub: '+[...d.missing_costs.map(k=>named[k]||k),...(d.net_cents===null?['müügihind']:[])].join(', ')+'.'));
      result.append(el('p','muted','Hinnakirja hetk: '+new Date(d.price_at).toLocaleString('et-EE',{timeZone:meta.timezone})+' ('+meta.timezone+'); tulevase päeva korral esialgu keskpäev.'));
      result.append(el('h3',null,'Menüüread'),table,el('h3',null,'Kaup ja kogused'),goods,
        el('p','muted','Hinnang praeguste laoväärtuste ja valitud päeva retsepti alusel. Valmistooteid käsitletakse laokaubana. Ei kontrolli veel köögivõimsust, kõiki allergeeniseoseid ega teisi broneeringuid; ei reserveeri kaupa.'));
    }
    box.append(el('div','section-label','Catering · menüümeister'),
      stateBox('empty','SISEMINE KALKULATSIOON · salvestamata. Ei ole kliendipakkumine, arve ega laokanne.'),
      settings,el('h2','today-title','Lisa menüüsse'),field('Tooteotsing',search),matches,
      menu,el('h2','today-title','Töö ja muud kulud'),costs,zero,calculate,msg,result);
    if(!warehouses.length) box.append(stateBox('empty','Oma asukohas pole ladu seadistatud.'));
    invalidate();body.replaceChildren(box);
  }
  return {render};
}
