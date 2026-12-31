// Local structured text, deterministic preview, explicit human confirmation.
// Actual handoff only; no external AI or proposed stock change.
import {formatEuro} from '../one/format.mjs';
import { when } from '../one/dates.mjs';
const BASE='/api/v1/admin/ai/transfers';
const qty=(n,u)=>new Intl.NumberFormat('et-EE',{maximumFractionDigits:6}).format(n/1000000)+' '+(u==='pcs'?'tk':u);
const issues={source_unresolved:'Täpsusta lähteladu',destination_unresolved:'Täpsusta sihtladu',item_unresolved:'Täpsusta kaup',same_warehouse:'Vali erinevad laod',unit_or_quantity_unresolved:'Kontrolli kogust ja ühikut',fractional_piece_requires_explicit_item_policy:'Tükikauba kogus peab olema täisarv',insufficient_stock:'Lähtelaos ei ole piisavalt kaupa',reserve_unconfigured:'Lähtelao varutase pole seadistatud',reserve_violation:'Siire jätaks lähtelattu vähem kui kaitstud varu',target_unconfigured:'Sihtlao varutase pole seadistatud',target_violation:'Siire ületaks sihtlao sihttaseme või seis vajab kontrolli'};
export function transferAdvice({call,el,stateBox,button,field,errText}){
  const panel=el('details','ai-detail ai-transfer');panel.id='transfer-planner';
  const text=el('textarea');text.id='transfer-text';text.rows=4;text.maxLength=20000;
  text.placeholder='Pealadu -> Illu; Coca-Cola 0,5 l; 24 tk\nIllu -> Tiiger; Coca-Cola 0,5 l; 6 tk';
  const reserve=el('input');reserve.type='checkbox';reserve.id='transfer-protect-reserve';
  const preview=button('Kontrolli siirdeid','secondary-btn','transfer-preview',doPreview);
  const review=el('section');review.id='transfer-review';review.setAttribute('aria-live','polite');
  const history=el('section');history.id='transfer-history';
  const refresh=button('Viimased kinnitatud siirded','secondary-btn','transfer-history-button',loadHistory);
  panel.append(el('summary',null,'Kiired laosiirded mitme koha vahel'),el('p','muted','Kirjuta iga liikumine eraldi reale: lähteladu -> sihtladu; kaup või kood; kogus ja ühik. Kasuta täpseid nimesid.'),field('Siirded toimumise järjekorras',text),field('Järgi lähte- ja sihtlao seadistatud varutasemeid',reserve),preview,review,refresh,history);
  let generation=0,pending=null,busy=false,storageKey=null;
  preview.disabled=true;
  const persisted=()=>storageKey?localStorage.getItem(storageKey):null;
  const locked=()=>{text.disabled=true;reserve.disabled=true;preview.disabled=true;};
  const unlocked=()=>{text.disabled=false;reserve.disabled=false;preview.disabled=false;};
  function forget(key){
    if(persisted()===key)localStorage.removeItem(storageKey);
    pending=null;
  }
  async function init(){
    try{
      const me=(await call('/api/v1/auth/me')).data;
      if(!panel.isConnected)return;
      if(!me.tenant_id||!me.staff_id)throw Error('Kasutaja identiteet puudub');
      storageKey='axar.transfer.pending.v1:'+encodeURIComponent(me.tenant_id)+':'+encodeURIComponent(me.staff_id);
      const old=persisted();
      if(old){pending=old;panel.open=true;locked();await recover(old);}
      else unlocked();
    }catch(e){if(panel.isConnected){locked();review.replaceChildren(stateBox('error','Siirde taastamise kontroll ebaõnnestus. '+errText(e)));}}
  }
  queueMicrotask(init);
  async function loadHistory(){
    try{
      const r=await call(BASE+'/history');
      if(!panel.isConnected)return;
      history.replaceChildren(el('h4',null,'Viimased 20 siirdeplaani'));
      for(const b of r.data.batches){
        const d=el('details','ai-detail');
        d.append(el('summary',null,when(b.created_at)+' · '+b.legs.length+' siiret'));
        for(const x of b.legs)d.append(el('p',null,x.source.name+' → '+x.destination.name+' · '+x.item.name+' · '+qty(x.quantity.qty_micro,x.quantity.uom)));
        d.append(el('p','muted','Tunnus: '+b.batch_id));history.append(d);
      }
      if(!r.data.batches.length)history.append(el('p','muted','Kinnitatud siirdeplaane pole.'));
    }catch(e){if(panel.isConnected)history.replaceChildren(stateBox('error',errText(e)));}
  }
  text.addEventListener('input',()=>{generation++;if(!pending)review.replaceChildren();});
  reserve.addEventListener('change',()=>{generation++;if(!pending)review.replaceChildren();});
  async function doPreview(){
    if(busy||!storageKey||!text.value.trim())return;
    if(persisted()){pending=persisted();locked();await recover(pending);return;}
    const seq=++generation;busy=true;preview.disabled=true;review.replaceChildren(stateBox('warning','Kontrollin …'));
    try{
      const parsed=(await call(BASE+'/parse-text',{method:'POST',body:{text:text.value}})).data;
      if(seq!==generation||!panel.isConnected)return;
      if(parsed.issues.length||!parsed.legs.length){
        review.replaceChildren(stateBox('warning','Paranda ebaselged read. Mitte midagi ei salvestatud.'));
        for(const x of parsed.issues)review.append(el('p',null,'Rida '+x.line+': '+x.text));
        return;
      }
      const plan={legs:parsed.legs,protect_reserve:reserve.checked};
      const v=(await call(BASE+'/preview',{method:'POST',body:plan})).data;
      if(seq!==generation||!panel.isConnected)return;
      drawPreview(v);
      if(!v.preview_hash){
        for(const i of v.issues)review.append(el('p',null,'Rida '+i.split(':')[0]+': '+(issues[i.split(':')[1]]||i)));
        review.append(stateBox('warning','Siirdeid ei saa kinnitada. Paranda tekst ja kontrolli uuesti.'));return;
      }
      const check=el('input');check.type='checkbox';check.id='transfer-human-confirm';
      const confirm=button('Kinnita kõik siirded','primary-btn','transfer-confirm',()=>submit(confirm,check,plan,v,seq));
      confirm.disabled=true;check.addEventListener('change',()=>confirm.disabled=!check.checked);
      review.append(field('Kontrollisin kogused; kaup on sihtkohtadesse üle antud',check),confirm);
    }catch(e){if(seq===generation&&panel.isConnected)review.replaceChildren(stateBox('error',errText(e)));}
    finally{busy=false;preview.disabled=!!pending;}
  }
  function drawPreview(v){
      review.replaceChildren(el('h4',null,'Kontrolli liikumisi'));
      for(const x of v.legs){
        const row=el('article','ai-card');
        row.append(el('h4',null,x.leg_no+'. '+x.input.source+' → '+x.input.destination),el('p',null,x.input.item+' · '+x.input.quantity+' '+x.input.unit));
        if(Number.isInteger(x.source_after_micro)){
          const u=x.quantity.uom;
          row.append(el('p',null,'Lähteladu: '+qty(x.source_before_micro,u)+' → '+qty(x.source_after_micro,u)),
            el('p',null,'Sihtladu: '+qty(x.destination_before_micro,u)+' → '+qty(x.destination_after_micro,u)),
            el('p','muted','Siirde laoväärtus '+formatEuro(x.value_cents)));
          if(Number.isInteger(x.protected_reserve_micro))row.append(el('p',null,'Kaitstud lähtevaru: '+qty(x.protected_reserve_micro,u)),el('p',null,'Sihtvaru: '+qty(x.protected_target_micro,u)+' · teel '+qty(x.destination_on_way_micro,u)));
        }
        for(const i of x.issues)row.append(el('p','muted',issues[i]||i));
        for(const [kind,opts] of Object.entries(x.suggestions||{}))if(opts.length)
          row.append(el('p','muted','Võimalikud vasted: '+opts.map(o=>o.name+' ('+(o.code||o.sku)+')').join(', ')));
        review.append(row);
      }
  }
  async function success(key,result){
    if(!panel.isConnected)return;
    forget(key);review.replaceChildren(stateBox('ok','Siirded kinnitatud: '+result.legs.length+' liikumist.'),el('p','muted','Tunnus: '+result.batch_id));
    text.value='';unlocked();generation++;await loadHistory();
  }
  function uncertain(key,message){
    if(!panel.isConnected)return;
    locked();review.replaceChildren(stateBox('warning','Tulemus teadmata. Ära sisesta siirdeid uuesti. '+message),
      button('Kontrolli sama kinnitust','secondary-btn','transfer-recover',()=>recover(key)));
  }
  async function recover(key){
    if(busy||persisted()!==key)return;
    busy=true;locked();
    try{
      const r=(await call(BASE+'/intent?request_key='+encodeURIComponent(key))).data;
      if(!panel.isConnected||persisted()!==key)return;
      if(r.status==='posted'){await success(key,r.result);return;}
      if(r.status==='prepared'){
        drawPreview(r.preview);
        const go=button('Proovi sama kinnitust uuesti','primary-btn','transfer-confirm',()=>postIntent(key,go));
        review.append(stateBox('warning','Siirdeplaan on serveris. Laokande tulemus pole veel kinnitatud. Kordus kasutab täpselt sama tunnust.'),go);
        return;
      }
      review.replaceChildren(stateBox('warning','Server ei leidnud ettevalmistatud siiret. Ettevalmistus ise kaupa ei liigu. Kontrolli veel või alusta uut plaani.'),
        button('Kontrolli uuesti','secondary-btn','transfer-recover',()=>recover(key)),
        button('Alusta uut plaani','secondary-btn','transfer-reset',()=>{forget(key);unlocked();review.replaceChildren();}));
    }catch(e){uncertain(key,errText(e));}
    finally{busy=false;}
  }
  async function postIntent(key,confirm,alreadyBusy=false){
    if((busy&&!alreadyBusy)||persisted()!==key)return;
    busy=true;confirm.disabled=true;locked();
    try{
      const r=await call(BASE+'/confirm-intent',{method:'POST',body:{request_key:key,confirmed:true}});
      await success(key,r.data);
    }catch(e){
      if(!panel.isConnected)return;
      if(e.status===409){
        // A definitive conflict is not silently discarded: check the exact key
        // before permitting a new plan.
        try{
          const r=(await call(BASE+'/intent?request_key='+encodeURIComponent(key))).data;
          if(r.status==='posted'){await success(key,r.result);return;}
          if(r.status==='prepared'){
            review.replaceChildren(stateBox('warning','Kanne ei kinnitunud. Laoseis või plaan on muutunud.'),
              button('Kontrolli uut laoseisu','secondary-btn','transfer-reset',()=>{forget(key);unlocked();generation++;review.replaceChildren();}));
            return;
          }
        }catch{/* outcome stays unknown */}
      }
      uncertain(key,errText(e));
    }finally{busy=false;}
  }
  async function submit(confirm,check,plan,v,seq){
    if(busy||seq!==generation||!check.checked||!storageKey)return;
    const prior=persisted();
    if(prior){pending=prior;locked();await recover(prior);return;}
    const key=crypto.randomUUID();
    try{localStorage.setItem(storageKey,key);if(persisted()!==key)throw Error('Siirde tunnust ei saanud säilitada');}
    catch(e){review.replaceChildren(stateBox('error','Turvaline korduskinnitus pole võimalik. '+errText(e)));return;}
    pending=key;busy=true;confirm.disabled=true;locked();check.disabled=true;
    try{
      const r=(await call(BASE+'/prepare-intent',{method:'POST',body:{plan,preview_hash:v.preview_hash,request_key:key,confirmed:true}})).data;
      // Preparation alone moves no goods. A departed/reloaded view never posts.
      if(!panel.isConnected||persisted()!==key)return;
      if(r.status==='posted'){await success(key,r.result);return;}
      await postIntent(key,confirm,true);
    }catch(e){uncertain(key,errText(e));}
    finally{busy=false;}
  }
  panel.offerTransfers=legs=>{
    if(!storageKey||busy||persisted()){panel.open=true;locked();if(persisted())recover(persisted());return;}
    panel.open=true;reserve.checked=true;
    const decimal=n=>String(Math.floor(n/1000000))+(n%1000000?'.'+String(n%1000000).padStart(6,'0').replace(/0+$/,''):'');
    text.value=legs.map(r=>r.source_code+' -> '+r.destination_code+'; '+r.sku+'; '+decimal(r.qty_micro)+' '+(r.uom==='pcs'?'tk':r.uom)).join('\n');
    generation++;review.replaceChildren();doPreview();panel.scrollIntoView({block:'start'});
  };
  return panel;
}
