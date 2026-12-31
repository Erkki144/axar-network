// Templates prefill choices, never write employee permissions. Separate save.
const API='/api/v1/admin/people/access-templates';
const modes=[['inherit','Rolli vaikimisi'],['allow','Lubatud'],['deny','Keelatud']];
export function accessTemplatePanel({call,el,stateBox,button,field,errText},labels,places,apply){
  const panel=el('section','inv-form people-form-grid');panel.id='people-access-templates';
  const content=el('div'),msg=el('div');let busy=false,key=null,last='',generation=0,selected=null;
  panel.append(el('h3',null,'Minu õiguste mallid'),el('p','muted','Mall täidab valikud ette. Töötaja õigused muutuvad ainult pärast eraldi „Salvesta õigused“ kinnitamist.'),button('Laadi mallid','secondary-btn','rights-template-load',load),msg,content);
  const keys=Object.keys(labels);
  function select(id,options){const s=el('select');s.id=id;for(const [v,t] of options){const o=el('option',null,t);o.value=v;s.append(o);}return s;}
  async function load(choose=null){
    const g=++generation;
    try{const {data}=await call(API);if(g!==generation||!panel.isConnected)return;
      content.replaceChildren();const pick=select('rights-template-pick',[['','Uus mall'],...data.map(t=>[t.id,t.name+(t.active?'':' · arhiiv')+' · v'+t.revision])]);
      if(typeof choose==='string')pick.value=choose;
      const name=el('input');name.id='rights-template-name';name.maxLength=100;
      const active=el('input');active.id='rights-template-active';active.type='checkbox';active.checked=true;
      const fields=Object.fromEntries(keys.map(k=>[k,select('rights-template-'+k,modes)]));
      const target=select('rights-template-place',[['all','Kõik lubatud müügikohad'],...places.map(l=>[l.location_id,l.name])]);
      const history=el('div');
      function chooseTemplate(){
        selected=data.find(t=>t.id===pick.value)||null;name.value=selected?.name||'';active.checked=selected?.active??true;
        for(const k of keys)fields[k].value=selected?.values[k]||'inherit';
        applyButton.disabled=!selected?.active;historyButton.disabled=!selected;history.replaceChildren();
      }
      const applyButton=button('Kasuta salvestatud malli valikute eeltäitmiseks','secondary-btn','rights-template-apply',()=>{
        if(!selected?.active)return;apply(selected.values,target.value);
        msg.replaceChildren(stateBox('ok','Valikud eeltäidetud. Vaata muudatus üle ja salvesta töötaja õigused eraldi.'));
      });
      const historyButton=button('Malli versiooniajalugu','secondary-btn','rights-template-history',async()=>{
        if(!selected)return;const id=selected.id,g2=g;
        try{const {data:versions}=await call(API+'/'+encodeURIComponent(id)+'/history');if(g2!==generation||selected?.id!==id)return;
          history.replaceChildren();for(const v of versions)history.append(el('p','muted','v'+v.revision+' · '+v.name+' · '+(v.active?'aktiivne':'arhiveeritud')+' · '+v.created_at+' · '+keys.map(k=>labels[k]+': '+(modes.find(x=>x[0]===v.values[k])?.[1]||'Rolli vaikimisi')).join(' · ')));
        }catch(e){msg.replaceChildren(stateBox('error',errText(e)));}
      });
      const saveButton=button('Salvesta mall','primary-btn','rights-template-save',async()=>{
        if(busy)return;if(!name.value.trim()){msg.replaceChildren(stateBox('error','Sisesta malli nimi.'));return;}
        const body={template_id:selected?.id||null,expected_revision:selected?.revision||0,name:name.value.trim(),active:active.checked,
                    values:Object.fromEntries(keys.map(k=>[k,fields[k].value]))};
        const encoded=JSON.stringify(body);if(encoded!==last){last=encoded;key=crypto.randomUUID();}
        busy=true;
        try{const {data:r}=await call(API,{method:'POST',body:{...body,request_key:key}});key=null;last='';await load(r.id);msg.replaceChildren(stateBox('ok','Mall salvestatud. Ühegi töötaja õigusi ei muudetud.'));}
        catch(e){msg.replaceChildren(stateBox('error',errText(e)));}finally{busy=false;}
      });
      pick.addEventListener('change',chooseTemplate);
      content.append(field('Mall',pick),field('Nimi',name),field('Aktiivne',active),
        ...keys.map(k=>field(labels[k],fields[k])),saveButton,field('Rakendamise koht',target),applyButton,historyButton,history);
      chooseTemplate();
    }catch(e){if(g===generation)msg.replaceChildren(stateBox('error',errText(e)));}
  }
  return panel;
}
