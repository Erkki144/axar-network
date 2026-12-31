// R5 manual review: file stays on this device until explicit archive.
// No OCR is claimed yet; source text and typed fields are editable.
import {formatEuro} from '../one/format.mjs';
const BASE='/api/v1/admin/ai/receiving';
const LIMIT=8*1024*1024;
const cents=s=>{
  const m=/^([0-9]{1,7})(?:[,.]([0-9]{1,2}))?$/.exec(s.trim());
  if(!m)return null;
  const n=Number(m[1])*100+Number((m[2]||'').padEnd(2,'0'));
  return n<=100000000?n:null;
};
const binary64=bytes=>{
  let s='';for(let i=0;i<bytes.length;i+=16384)s+=String.fromCharCode(...bytes.subarray(i,i+16384));
  return btoa(s);
};
const digest=async bytes=>Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),b=>b.toString(16).padStart(2,'0')).join('');

/** One paper on its way into the program. The panel itself waits while its user looks at another view (a new supplier, a price):
 *  ``signedIn()`` ends with that person's work here, ``panel.typed()`` what would be lost, ``panel.back()`` reads the lists again on the way back. */
export function sourceReview({call,el,stateBox,button,field,errText,signedIn=()=>true}) {
  const panel=el('details','ai-detail ai-source-review');panel.id='ai-source-review';
  panel.append(el('summary',null,'Saatelehe foto / PDF · kontrollitud vastuvõtt'));
  const box=el('section','ai-source-body');panel.append(box);
  box.append(el('p','muted','Loe foto kohalikult või kleebi PDF-ist saadud tekst. AXAR täidab tuvastatud väljad ja pakub laokaubad. Ebaselged väljad jäävad sinu kontrollida. Originaalfail saadetakse AXARisse alles kinnitatud mustandi salvestamisel. Laoseis muutub alles pärast kauba tegelikku kontrolli ja kinnitamist.'));
  const controls=el('fieldset','ai-source-fields');controls.disabled=true;box.append(controls);
  const archiveSearch=el('section','ai-source-archive');archiveSearch.id='source-archive-lookup';box.append(archiveSearch);
  archiveSearch.append(el('h4',null,'Leia varasem originaal'));
  const searchNo=el('input');searchNo.id='source-archive-no';searchNo.type='search';searchNo.maxLength=64;
  const found=el('div');found.id='source-archive-results';found.setAttribute('aria-live','polite');
  const isLive=()=>signedIn()&&!panel.gone;                    // not whether it is on the screen: the panel may stand aside meanwhile
  let lookupSeq=0;
  async function download(row){
    try{
      const data=(await call(BASE+'/sources/'+encodeURIComponent(row.document_id)+'/original',{binary:true})).data;
      if(!isLive())return;
      const suffix=({'image/png':'png','image/jpeg':'jpg','application/pdf':'pdf'})[row.media_type]||'bin';
      const url=URL.createObjectURL(data);const link=el('a');link.href=url;link.download='saateleht-originaal.'+suffix;link.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
    }catch(e){if(isLive())found.append(stateBox('error',errText(e)));}
  }
  async function lookup(){
    const n=searchNo.value.trim();if(!n){found.replaceChildren(stateBox('warning','Sisesta saatelehe number.'));return;}
    const stamp=++lookupSeq;found.replaceChildren(el('p','muted','Otsin…'));
    try{
      const data=(await call(BASE+'/sources?doc_no='+encodeURIComponent(n))).data;
      if(!isLive()||stamp!==lookupSeq)return;
      found.replaceChildren();
      if(!data.rows.length)found.append(el('p','muted','Selle numbriga arhiveeritud originaali ei leitud.'));
      for(const row of data.rows){
        const card=el('article','ai-card');card.append(el('p',null,row.doc_no+' · '+row.doc_date+' · '+({draft:'Mustand',posted:'Kinnitatud',cancelled:'Tühistatud'}[row.status]||row.status)));
        if(row.source_scope==='earlier_version')card.append(el('p','muted','Originaal kuulub varasemale dokumendiversioonile '+row.source_doc_no+'. Praeguse versiooni read võivad olla parandatud.'));
        card.append(button('Laadi originaal alla','secondary-btn','source-download-'+row.document_id,()=>download(row)));
        found.append(card);
      }
      if(data.truncated)found.append(stateBox('warning','Liiga palju vasteid; kontrolli dokumente registris.'));
    }catch(e){if(isLive()&&stamp===lookupSeq)found.replaceChildren(stateBox('error',errText(e)));}
  }
  searchNo.addEventListener('input',()=>{lookupSeq++;found.replaceChildren();});
  archiveSearch.append(field('Arhiveeritud saatelehe number',searchNo),button('Leia originaal','secondary-btn','source-archive-find',lookup),found);
  const original=el('div','ai-source-original'), editor=el('div','ai-source-editor');
  controls.append(original,editor);
  const msg=el('div');msg.id='source-message';msg.setAttribute('aria-live','polite');box.append(msg);
  const notify=(kind,text)=>msg.replaceChildren(stateBox(kind,text));
  const opt=(id,label)=>{const o=el('option',null,label);o.value=String(id);return o;};
  const text=(id,placeholder='',type='text')=>{const x=el('input');x.id=id;x.type=type;if(placeholder)x.placeholder=placeholder;return x;};
  const pick=(id,entries)=>{const x=el('select');x.id=id;for(const [v,t] of entries)x.append(opt(v,t));return x;};
  const localFile=text('source-file','','file');localFile.accept='image/png,image/jpeg,application/pdf';
  const camera=text('source-camera','','file');camera.accept='image/jpeg,image/png';camera.setAttribute('capture','environment');
  const picture=el('div','ai-source-picture');picture.id='source-picture';
  const ocrStatus=el('p','muted');ocrStatus.id='source-local-ocr-status';
  const ocrRun=button('Loe foto uuesti','primary-btn','source-local-ocr',()=>runLocalOcr());
  ocrRun.disabled=true;
  const ocrCancel=button('Katkesta lugemine','secondary-btn','source-ocr-cancel',()=>{cancelOcr();ocrStatus.textContent='Lugemine katkestatud. Saad käsitsi jätkata.';});
  ocrCancel.hidden=true;
  original.append(field('Vali foto või PDF (kuni 8 MB)',localFile),field('Pildista saateleht',camera),picture,ocrStatus,ocrRun,ocrCancel);
  const textBox=el('details','ai-detail ai-ocr-text');textBox.id='source-text-import';
  textBox.append(el('summary',null,'Täida väljad kopeeritud teksti põhjal'));
  const ocrInput=el('textarea');ocrInput.id='source-ocr-text';ocrInput.rows=6;ocrInput.maxLength=128000;
  const unresolved=el('div');unresolved.id='source-ocr-unresolved';
  const resolution=text('source-ocr-resolution','nt aadress või käsitsi lisatud rida');resolution.maxLength=500;
  const resolutionField=field('Selgita lahendatud OCR-i erandeid või lisatud ridu',resolution);resolutionField.hidden=true;
  const parseBtn=button('Tuvasta väljad tekstist','secondary-btn','source-parse-text',()=>applyText());
  textBox.append(el('p','muted','Kleebi algne tekst muutmata. AXAR ei kinnita ühtegi rida sinu eest.'),field('Dokumendi tekst',ocrInput),parseBtn,unresolved,resolutionField);editor.append(textBox);
  const supplier=pick('source-supplier',[['','Vali tarnija']]),warehouse=pick('source-warehouse',[['','Vali ladu']]);
  const no=text('source-no','Saatelehe number'), day=text('source-date','','date');
  const net=text('source-net','nt 50,00'),freight=text('source-freight','nt 0,00');
  net.inputMode=freight.inputMode='decimal';
  editor.append(field('Tarnija',supplier),field('Vastuvõtu ladu',warehouse),field('Saatelehe nr',no),field('Dokumendi kuupäev',day),
    field('Neto kokku koos transpordiga (€)',net),field('Transport neto (€)',freight));
  const lines=el('div');lines.id='source-lines';editor.append(lines);
  const rows=[];let file=null,bytes=null,hash=null,media=null,rev=0,fileSeq=0,preview=null,prepared=null,locked=false,rowSerial=0,ocrText=null,initialOcrText=null,ocrType=null,ocrDirty=false,ocrReady=false,ocrWorker=null,ocrTimer=null,ocrStarting=false,ocrToken=0,manualRev=0;
  const reviewBtn=button('Kontrolli andmeid','secondary-btn','source-preview',()=>inspect());
  const prepareBtn=button('Kontrolli valitud kaupu','secondary-btn','source-prepare',()=>prepareReview());
  const bulkVat=pick('source-bulk-vat',[['','Vali KM käsitlus'],['yes','Mahaarvatav'],['no','Ei ole mahaarvatav']]);
  const bulkVatBtn=button('Rakenda KM käsitlus kõikidele ridadele','secondary-btn','source-bulk-vat-apply',()=>{
    if(!bulkVat.value)return;for(const r of rows)r.recover.value=bulkVat.value;choiceChanged();});
  const bulkKnown=button('Kinnita kõik selged vasted','secondary-btn','source-bulk-known',()=>{
    if(!preview)return;let n=0;
    for(const row of preview.rows){const r=rows[row.line_no-1];if(row.prefill_item_id!=null&&String(row.prefill_item_id)===r.select.value&&r.recover.value&&!row.issues.length){r.checked.checked=true;n++;}}
    choiceChanged();notify('ok',n+' täpset vastet kinnitatud. Ebaselged read jäid kontrollimiseks.');
  });
  const saveBtn=button('Salvesta originaal ja mustand','primary-btn','source-save',()=>save());
  const confirm=el('input');confirm.type='checkbox';confirm.id='source-confirm';
  const after=el('div');after.id='source-selection';
  const ready=()=>{ocrRun.disabled=!ocrReady||!hash||!picture.querySelector('canvas')||!!ocrWorker||ocrStarting||locked;ocrCancel.hidden=!ocrWorker&&!ocrStarting;reviewBtn.disabled=!hash||locked;prepareBtn.disabled=!preview||locked;bulkKnown.disabled=!preview||locked;confirm.disabled=!prepared||locked;saveBtn.disabled=!prepared||!confirm.checked||locked;};
  function changed(manual=true){rev++;if(manual)manualRev++;preview=null;prepared=null;confirm.checked=false;after.replaceChildren();for(const r of rows){r.result.textContent='';r.select.replaceChildren(opt('','Otsi ja vali kaup'));r.checked.checked=false;r.remember.checked=false;}ready();}
  function choiceChanged(){rev++;manualRev++;prepared=null;confirm.checked=false;after.replaceChildren();ready();}
  function addRow(){
    if(rows.length>=100){notify('warning','Selles vaates saab korraga kontrollida kuni 100 rida.');return;}
    const n=++rowSerial, card=el('section','ai-source-row');
    const name=text('source-name-'+n,'Kauba nimetus'),code=text('source-code-'+n,'Võib puududa');
    const raw=el('textarea');raw.id='source-raw-'+n;raw.rows=2;raw.maxLength=500;
    const q=text('source-qty-'+n,'nt 10000');q.inputMode='decimal';
    const u=pick('source-unit-'+n,[['','Vali ühik'],...['kg','g','l','dl','cl','ml','tk','pcs'].map(x=>[x,x])]);
    const v=text('source-value-'+n,'nt 50,00'),vat=text('source-vat-'+n,'nt 24');v.inputMode=vat.inputMode='decimal';
    const r={name,code,raw,q,u,v,vat,select:pick('source-item-'+n,[['','Otsi ja vali kaup']]),checked:el('input'),recover:pick('source-recover-'+n,[['','Vali'],['yes','Jah'],['no','Ei']]),remember:el('input'),result:el('p','muted')};
    r.checked.type=r.remember.type='checkbox';r.checked.id='source-row-confirm-'+n;r.remember.id='source-remember-'+n;
    const query=text('source-item-query-'+n,'Kauba nimi või SKU','search');
    const find=button('Otsi kaupa','secondary-btn','source-find-'+n,async()=>{
      const term=query.value.trim()||name.value.trim();
      if(term.length<2){notify('warning','Sisesta otsingusse vähemalt kaks märki.');return;}
      const stamp=rev;
      try{
        const x=(await call('/api/v1/inventory/items?in_use=true&q='+encodeURIComponent(term.slice(0,100)))).data;
        if(!isLive()||stamp!==rev)return;
        r.select.replaceChildren(opt('','Vali kaup'));
        for(const it of x.slice(0,100))r.select.append(opt(it.id,it.name+' · '+it.sku+' · '+it.uom));
        r.checked.checked=false;r.remember.checked=false;choiceChanged();
        r.result.textContent=x.length?'Vali täpne laokaup; sarnasus ei tähenda samasust.':'Kaupa ei leitud.';
      }catch(e){if(isLive()&&stamp===rev)notify('error',errText(e));}
    });
    r.select.addEventListener('change',()=>{r.checked.checked=false;r.remember.checked=false;choiceChanged();});
    r.checked.addEventListener('change',choiceChanged);r.recover.addEventListener('change',choiceChanged);r.remember.addEventListener('change',choiceChanged);
    for(const x of [name,code,raw,q,u,v,vat])x.addEventListener('input',changed);
    const heading=el('h4',null,'Kaubarida '+(rows.length+1));
    const remove=button('Eemalda rida','secondary-btn','source-remove-'+n,()=>{if(rows.length<=1)return;rows.splice(rows.indexOf(r),1);card.remove();rows.forEach((v,i)=>{v.heading.textContent='Kaubarida '+(i+1);});changed();});
    r.heading=heading;r.ocrHint=el('p','muted');card.append(heading,r.ocrHint,field('Originaalil olev rida / tekst',raw),field('Kauba nimetus',name),field('Tarnija kood',code),
      field('Kogus originaalil',q),field('Ühik originaalil',u),field('Rea netosumma (€)',v),field('KM %',vat),r.result,
      field('Otsi olemasolevat kaupa',query),find,field('Valitud laokaup',r.select),field('Kinnitan selle kauba ja rea',r.checked),
      field('Sisendkäibemaks on mahaarvatav',r.recover),field('Jäta tarnija nimetus edaspidiseks meelde',r.remember),remove);
    rows.push(r);lines.append(card);changed();return r;
  }
  editor.append(button('Lisa kaubarida','secondary-btn','source-add-line',addRow),reviewBtn,field('Sama KM käsitlus kõigile (soovi korral)',bulkVat),bulkVatBtn,bulkKnown,prepareBtn,after,field('Olen originaali, summad ja kõik kaubaread üle vaadanud',confirm),saveBtn);
  confirm.addEventListener('change',ready);
  for(const x of [supplier,warehouse])x.addEventListener('input',()=>changed(false));
  for(const x of [no,day,net,freight])x.addEventListener('input',changed);
  function cancelOcr(){
    ocrToken++;ocrStarting=false;
    if(ocrTimer){clearTimeout(ocrTimer);ocrTimer=null;}
    if(ocrWorker){ocrWorker.terminate();ocrWorker=null;}
    ready();
  }
  async function runLocalOcr(){
    if(!ocrReady||!hash||ocrWorker||ocrStarting||!isLive())return;
    if(ocrText&&!window.confirm('Lugeda foto uuesti ja asendada praegu sisestatud OCR-tekst?'))return;
    const canvas=picture.querySelector('canvas');if(!canvas)return;
    const stamp=manualRev,fstamp=fileSeq,token=++ocrToken;ocrStarting=true;ready();
    // The local preview already decoded the image with a pixel bound. Downscale
    // further for recognition when needed; never send the original to a model.
    let input=canvas;
    if(canvas.width*canvas.height>4000000){
      const ratio=Math.sqrt(4000000/(canvas.width*canvas.height));input=el('canvas');
      input.width=Math.max(1,Math.floor(canvas.width*ratio));input.height=Math.max(1,Math.floor(canvas.height*ratio));
      input.getContext('2d').drawImage(canvas,0,0,input.width,input.height);
    }
    const blob=await new Promise(resolve=>input.toBlob(resolve,'image/png'));
    if(!blob||!isLive()||token!==ocrToken||fstamp!==fileSeq){if(token===ocrToken)cancelOcr();return;}
    const buffer=await blob.arrayBuffer();
    if(!isLive()||token!==ocrToken||fstamp!==fileSeq){if(token===ocrToken)cancelOcr();return;}
    try{
      const worker=new Worker('/office/ocr-browser-worker.js');ocrWorker=worker;ocrStarting=false;ready();
      ocrStatus.textContent='Loen fotot sinu seadmes…';
      const finish=(message)=>{if(ocrWorker!==worker)return;cancelOcr();if(isLive())ocrStatus.textContent=message;};
      ocrTimer=setTimeout(()=>finish('Lugemine võttis liiga kaua. Proovi selgemat pilti või sisesta tekst käsitsi.'),45000);
      worker.onerror=()=>finish('Kohalik lugemine ebaõnnestus. Kasuta teksti või käsitsi sisestust.');
      worker.onmessage=({data})=>{
        if(ocrWorker!==worker)return;
        if(!isLive()||fstamp!==fileSeq){cancelOcr();return;}
        if(data.kind==='progress'){ocrStatus.textContent='Loen fotot sinu seadmes · '+Math.round(data.value*100)+'%';return;}
        if(data.kind==='error'){finish('Kohalik lugemine ebaõnnestus. Proovi selgemat pilti.');return;}
        if(data.kind==='result'){
          finish('Foto loetud. Kontrolli tuvastatud andmeid.');
          if(stamp!==manualRev){ocrStatus.textContent='Vaade muutus lugemise ajal; sinu sisestust ei asendatud.';return;}
          if(!data.text?.trim()){notify('warning','Fotolt ei leitud loetavat teksti.');return;}
          ocrInput.value=data.text;ocrDirty=false;textBox.open=true;void applyText();
        }
      };
      worker.postMessage(buffer,[buffer]);
    }catch(e){cancelOcr();ocrStatus.textContent='Kohalik tekstituvastus pole selles brauseris saadaval.';}
  }
  async function loadFile(f){
    cancelOcr();const stamp=++fileSeq;panel.stored=false;
    no.value=day.value=net.value=freight.value='';supplier.value='';ocrInput.value=resolution.value='';ocrText=null;initialOcrText=null;ocrType=null;ocrDirty=false;resolutionField.hidden=true;unresolved.replaceChildren();
    rows.splice(0);rowSerial=0;lines.replaceChildren();addRow();changed();file=null;bytes=null;hash=null;media=null;picture.replaceChildren();ready();
    if(!f)return;
    if(f.size<1||f.size>LIMIT){notify('error','Fail peab olema kuni 8 MB ja mitte tühi.');return;}
    try{
      const data=new Uint8Array(await f.arrayBuffer());
      const type=data[0]===137&&data[1]===80&&data[2]===78&&data[3]===71?'image/png':
        data[0]===255&&data[1]===216&&data[2]===255?'image/jpeg':
        String.fromCharCode(...data.slice(0,5))==='%PDF-'?'application/pdf':null;
      if(!type)throw Error('Toetatud on PNG, JPEG ja PDF.');
      const h=await digest(data);
      if(!isLive()||stamp!==fileSeq)return;
      file=f;bytes=data;media=type;hash=h;
      picture.append(el('p','muted',f.name+' · '+Math.ceil(f.size/1024)+' KB · SHA-256 '+h.slice(0,12)+'…'));
      if(type.startsWith('image/')){
        // Decode the local raster into a canvas without a blob URL fetch. Keep
        // the existing strict CSP (img-src 'self'), no inline PDF or script.
        try{
          const bitmap=await createImageBitmap(new Blob([data],{type}));
          if(!isLive()||stamp!==fileSeq){bitmap.close();return;}
          if(bitmap.width*bitmap.height>40000000){bitmap.close();throw Error('preview too large');}
          const canvas=el('canvas');canvas.id='source-image-preview';canvas.setAttribute('role','img');
          canvas.setAttribute('aria-label','Saatelehe originaalfoto');
          canvas.width=Math.min(1200,bitmap.width);canvas.height=Math.round(bitmap.height*canvas.width/bitmap.width);
          canvas.getContext('2d').drawImage(bitmap,0,0,canvas.width,canvas.height);bitmap.close();picture.append(canvas);
        }catch(e){if(isLive()&&stamp===fileSeq)picture.append(el('p','muted','Pilti ei saa siin ohutult kuvada. Vaata originaali seadmes eraldi.'));}
      }else picture.append(el('p','muted','PDF-i ei kuvata siin automaatselt. Vaata originaali eraldi PDF-lugejas.'));
      if(isLive()&&stamp===fileSeq){notify('ok','Fail valitud. Kontrolli dokumenti ja sisesta read.');ready();if(ocrReady&&picture.querySelector('canvas'))void runLocalOcr();}
    }catch(e){if(isLive()&&stamp===fileSeq)notify('error',errText(e));}
  }
  localFile.addEventListener('change',()=>loadFile(localFile.files[0]));
  camera.addEventListener('change',()=>loadFile(camera.files[0]));
  function extraction(){
    return {source_sha256:hash,supplier_id:Number(supplier.value),warehouse_id:Number(warehouse.value),
      doc_type:ocrType==='invoice'?'invoice':'delivery_note',doc_no:no.value.trim()||null,doc_date:day.value||null,paper_net_cents:cents(net.value),freight_cents:cents(freight.value),ocr_text:ocrText,initial_ocr_text:initialOcrText,ocr_resolution_note:ocrText?resolution.value.trim()||null:null,
      lines:rows.map(r=>({source_text:r.raw.value.trim(),name:r.name.value.trim()||null,code:r.code.value.trim()||null,barcode:null,quantity:r.q.value.trim()||null,unit:r.u.value||null,net_cents:cents(r.v.value),vat_rate_bp:cents(r.vat.value)}))};
  }
  function euroText(n){return Number.isInteger(n)?String(Math.floor(n/100))+','+String(n%100).padStart(2,'0'):'';}
  ocrInput.addEventListener('input',()=>{ocrDirty=true;changed();});
  resolution.addEventListener('input',changed);
  async function applyText(){
    if(!hash){notify('warning','Vali kõigepealt saatelehe originaalfail.');return;}
    const raw=ocrInput.value;if(!raw.trim()){notify('warning','Kleebi kõigepealt dokumendi tekst.');return;}
    if(ocrText&&ocrDirty&&!window.confirm('Asendada praegused kaubaread teksti uute tuvastatud ridadega?'))return;
    const stamp=++manualRev;rev++;preview=null;prepared=null;ready();
    try{
      const data=(await call(BASE+'/parse-text',{method:'POST',body:{text:raw}})).data;
      if(!isLive()||stamp!==manualRev)return;
      if(data.lines.length>100){notify('warning','Dokumendil on üle 100 tuvastatud rea. Seda vaadet ei tohi kasutada osalise mustandi loomiseks.');return;}
      if(initialOcrText===null)initialOcrText=raw;ocrText=raw;ocrType=data.doc_type;ocrDirty=false;resolution.value='';
      no.value=data.doc_no||'';day.value=data.doc_date||'';net.value=euroText(data.paper_net_cents);freight.value=euroText(data.freight_cents);
      rows.splice(0);lines.replaceChildren();rowSerial=0;
      for(const row of data.lines){
        const r=addRow();r.raw.value=row.source_text;r.name.value=row.name||'';r.code.value=row.code||'';r.q.value=row.quantity||'';
        r.u.value=row.unit||'';r.v.value=euroText(row.net_cents);r.vat.value=euroText(row.vat_rate_bp);
        if(row.review_flags?.length)r.ocrHint.textContent='OCR ei kinnitanud ühikut või kogust: '+(row.unit_as_read||row.quantity_as_read||'teadmata')+(row.unit_suggestions?.length?' · võimalik ühik '+row.unit_suggestions.join(', ')+' – vali ise.':' · kontrolli originaalilt.');
      }
      if(!rows.length)addRow();
      unresolved.replaceChildren();
      if(data.unparsed_lines.length){
        unresolved.append(stateBox('warning','Tuvastamata tekst – kontrolli, et ühtegi kaubarida ei jääks vahele.'));
        const ul=el('ul');for(const line of data.unparsed_lines)ul.append(el('li',null,line));unresolved.append(ul);
      }
      resolutionField.hidden=false;changed();
      notify(data.doc_type==='invoice'?'warning':'ok',data.doc_type==='invoice'?'Tuvastati ostuarve, mitte saateleht. Ostuarve sidumine algse saatelehega vajab eraldi töövoogu.':
        'Tuvastatud väljad on eeltäidetud. Paranda vajadusel ja kontrolli kaubavasteid.');
    }catch(e){if(isLive()&&stamp===manualRev)notify('error',errText(e));}
  }
  async function inspect(){
    if(!hash||!supplier.value||!warehouse.value){notify('warning','Vali fail, tarnija ja ladu.');return;}
    if(ocrDirty){notify('warning','Tekst on muutunud; rakenda see uuesti või vali uus originaal.');return;}
    const stamp=++rev;preview=null;prepared=null;confirm.checked=false;after.replaceChildren();ready();
    try{
      const p=(await call(BASE+'/preview',{method:'POST',body:extraction()})).data;
      if(!isLive()||stamp!==rev)return;
      let issues=p.issues.length;
      for(const row of p.rows){
        const r=rows[row.line_no-1];issues+=row.issues.length;
        r.checked.checked=false;
        r.select.replaceChildren(opt('','Vali soovitatud kaup või otsi teist'));
        for(const candidate of row.suggestions||[]){
          const detail=(candidate.pack?' · pakend '+candidate.pack.name:'')+
            (!candidate.compatible_base_unit?' · ühik ei sobi':candidate.relation==='differs'?' · erinev toode':'');
          r.select.append(opt(candidate.item_id,(candidate.relation==='known'?'Tuntud: ':'Soovitus: ')+candidate.name+' · '+candidate.sku+' · '+candidate.uom+detail));
        }
        if(row.prefill_item_id!=null)r.select.value=String(row.prefill_item_id);
        r.result.textContent=(row.base_quantity?String(row.base_quantity.qty_micro/1000000)+' '+row.base_quantity.uom:'Ühik või kogus kontrollimata')+
          ' · '+({matched:'Tuntud vaste',suggested:'Võimalik vaste',conflict:'Vastuoluline vaste',unknown:'Vaste puudub'}[row.match.status]||'Kontrolli')+
          (row.issues.length?' · Puudulikud väljad':'');
      }
      preview=issues?null:p;notify(issues?'warning':'ok',issues?(p.issues.includes('unparsed_text_needs_resolution')?'Selgita või lisa lugemata jäänud read.':'Dokumendi andmed või summad vajavad parandamist.'):'Summad kontrollitud. Soovitused on ridadel; kinnita iga laokaup.');ready();
    }catch(e){if(isLive()&&stamp===rev)notify('error',errText(e));}
  }
  function reviewBody(){
    return {extraction:extraction(),preview_hash:preview.preview_hash,document_confirmed:true,
      choices:rows.map((r,n)=>({line_no:n+1,item_id:Number(r.select.value),confirmed:r.checked.checked,vat_recoverable:r.recover.value==='yes',remember_name:r.remember.checked}))};
  }
  async function prepareReview(){
    if(!preview||rows.some(r=>!r.select.value||!r.checked.checked||!r.recover.value)){notify('warning','Vali ja kinnita eraldi iga kaubarida ning märgi sisendkäibemaks.');return;}
    const stamp=++rev;prepared=null;confirm.checked=false;after.replaceChildren();ready();
    const review=reviewBody();
    try{
      const p=(await call(BASE+'/prepare',{method:'POST',body:review})).data;
      if(!isLive()||stamp!==rev)return;
      prepared={review,selection_hash:p.selection_hash};confirm.checked=false;
      after.append(el('h4',null,'Kinnitatav mustand'),el('p',null,p.draft.doc_no+' · '+p.draft.doc_date.split('-').reverse().join('.')+' · '+supplier.selectedOptions[0].textContent+' → '+warehouse.selectedOptions[0].textContent));
      for(const r of p.selection)after.append(el('p',null,r.name+' · '+r.sku+' · '+String(r.qty_micro/1000000)+' '+r.uom));
      after.append(el('p','muted','Neto kokku '+formatEuro(p.draft.paper_net_cents)+' · laoseisu ei muudeta.'));
      notify('ok','Kontrolli valitud ridu ja kinnita dokument.');ready();
    }catch(e){if(isLive()&&stamp===rev)notify('error',errText(e));}
  }
  async function save(){
    if(!prepared||!confirm.checked||!bytes||locked)return;
    locked=true;controls.disabled=true;ready();notify('warning','Salvestan originaali ja mustandi…');
    try{
      const r=(await call(BASE+'/archive',{method:'POST',body:{...prepared,media_type:media,content_b64:binary64(bytes)}})).data;
      if(!isLive())return;
      panel.stored=true;panel.unseen=!panel.isConnected;
      notify('ok','Originaal salvestatud. Mustand '+r.evidence.draft.doc_no+' · '+r.status+'. Laoseis pole muutunud.');
      after.append(el('p','muted','Edasi: Ladu → Arved → ava see saateleht ja kontrolli tegelikult saabunud kaupa.'));
      searchNo.value=r.evidence.draft.doc_no;void lookup();
      bytes=null;file=null;hash=null;preview=null;prepared=null;confirm.checked=false;localFile.value="";camera.value="";picture.replaceChildren(); // no stale repeat or readable local file after save
    }catch(e){if(isLive())notify('error',errText(e));}
    finally{if(isLive()){locked=false;controls.disabled=false;ready();}}
  }
  // What the person gave: nothing typed, or what is stored already, is nothing to lose.
  panel.typed=()=>panel.stored?'':[...controls.querySelectorAll('input,select,textarea')].filter(x=>x!==confirm&&x!==bulkVat&&x.type!=='search')
    .map(x=>x.type==='checkbox'?(x.checked?x.id:''):x.value.trim()&&x.id+'='+x.value).filter(Boolean).join('\n');
  async function lists(){
    const [sup,wh]=await Promise.all([call('/api/v1/inventory/suppliers'),call('/api/v1/inventory/warehouses')]);
    if(!isLive())return false;
    const fill=(select,rows)=>{const was=select.value;select.replaceChildren(select.options[0],...rows);select.value=was;if(select.value!==was){select.value='';changed();}};
    fill(supplier,sup.data.map(x=>opt(x.id,x.name+' · '+x.code)));
    fill(warehouse,wh.data.filter(x=>x.can_receive!==false).map(x=>opt(x.id,x.name)));
    return true;
  }
  panel.back=async()=>{panel.unseen=false;if(loaded&&!locked)try{await lists();}catch(e){if(isLive())notify('error',errText(e));}};
  let loaded=false;
  panel.addEventListener('toggle',async()=>{
    if(!panel.open||loaded)return;
    try{
      if(!await lists())return;
      loaded=true;controls.disabled=false;addRow();ready();
      try{
        const manifest=(await call('/ocr-local/manifest.json')).data;
        if(isLive()&&manifest?.version==='6.0.1/core6.0.0'){
          ocrReady=true;ocrStatus.textContent='Kohalik foto lugemine valmis (eesti ja inglise keel).';if(hash&&picture.querySelector('canvas'))void runLocalOcr();
        }else if(isLive())ocrStatus.textContent='Kohalik tekstituvastus pole paigaldatud.';
      }catch(e){if(isLive())ocrStatus.textContent='Kohalik tekstituvastus pole paigaldatud; käsitsi kontroll töötab.';}
      ready();
    }catch(e){if(isLive())notify('error',errText(e));}
  });
  return panel;
}
