// Memory-only, exact target draft preservation while a SAFE write refreshes its
// view. Never copy a measurement into a different day, version or event state.
const pending=new WeakSet();
export function markSafeDraft(control,group,field){
  control.dataset.safeDraftGroup=group;
  control.dataset.safeDraftKey=JSON.stringify([group,field]);
  return control;
}
export async function safeWrite(root,submittedGroup,work){
  if(pending.has(root))return;
  pending.add(root);
  const values=new Map();
  for(const c of root.querySelectorAll('[data-safe-draft-key]')){
    if(c.dataset.safeDraftGroup!==submittedGroup&&!c.dataset.safeCommitted&&c.value!=='')values.set(c.dataset.safeDraftKey,c.value);
  }
  const enabled=Array.from(root.querySelectorAll('input,select,textarea,button')).filter(c=>!c.disabled);
  for(const c of enabled)c.disabled=true;
  const wasInert=root.inert;root.inert=true;root.setAttribute('aria-busy','true');
  try{await work();}
  finally{
    if(root.isConnected){
      for(const c of root.querySelectorAll('[data-safe-draft-key]')){
        if(values.has(c.dataset.safeDraftKey)){
          c.value=values.get(c.dataset.safeDraftKey);
          values.delete(c.dataset.safeDraftKey);
        }
      }
      // A stale version/sequence is not silently reattached or submitted.
      if(values.size&&root.querySelector('[data-safe-operational]')){
        const msg=document.createElement('p');msg.setAttribute('role','status');
        msg.className='notice';msg.textContent='Mõni salvestamata sisestus ei kuulu enam samasse plaani või olekusse. Kontrolli ja vajadusel mõõda uuesti.';
        root.append(msg);
      }
    }
    for(const c of enabled)if(c.isConnected&&!c.dataset.safeStaleLock&&!c.dataset.safeCommitted)c.disabled=false;
    root.inert=wasInert;root.removeAttribute('aria-busy');pending.delete(root);
  }
}

// Acknowledged POST is distinct from a successful read of the new state.
export function markSafeCommitted(root,group){
  for(const c of root.querySelectorAll('[data-safe-draft-group]')){
    if(c.dataset.safeDraftGroup===group){c.dataset.safeCommitted='true';c.disabled=true;}
  }
}
// Keep the previous fields visible but unavailable until a fresh read succeeds.
// The retry itself is outside the stale controls, and is also guarded.
export function safeReadFailed(target,retryId,retry){
  target.querySelector('[data-safe-read-error]')?.remove();
  for(const c of target.querySelectorAll('input,select,textarea,button')){
    c.dataset.safeStaleLock='true';c.disabled=true;
  }
  const alert=document.createElement('div');alert.dataset.safeReadError='true';
  alert.setAttribute('role','alert');alert.className='notice';
  alert.textContent='Värskendamine ebaõnnestus. Vaade pole ajakohane; sisestused on säilinud. Värskenda enne järgmist salvestust.';
  const b=document.createElement('button');b.type='button';b.id=retryId;
  b.className='secondary-btn';b.textContent='Proovi värskendamist uuesti';b.addEventListener('click',retry);
  alert.append(b);target.append(alert);
}
