// AXAR ONE — office: the till PIN of the person who is signed in.
//
// Only the owner and the manager themself may change a manager's PIN (F213). The manager of one place has no staff view,
// so their own PIN is behind their name at the top.
import { press } from './once.mjs';

export function createOwnPin({ call, el, stateBox, errText }) {
  function open(me, from) {
    const over = el('dialog', 'dish-dialog own-pin'); over.id = 'own-pin'; over.setAttribute('aria-labelledby', 'own-pin-title');
    const title = el('h2', null, 'Minu kassa PIN'); title.id = 'own-pin-title';
    const shut = el('button', 'secondary-btn', 'Sulge'); shut.type = 'button'; shut.id = 'own-pin-close';
    shut.addEventListener('click', () => over.close());
    const head = el('div', 'dish-dialog-head'); head.append(title, shut);
    const make = el('button', 'primary-btn', 'Tee mulle uus PIN'); make.type = 'button'; make.id = 'own-pin-make';
    const answer = el('div'); answer.setAttribute('role', 'status');
    press(make, 'click', async () => {
      try {
        const { data } = await call(`/api/v1/admin/staff/${me.staff_id}/pin/generate`, { method: 'POST' });
        const pin = el('strong', 'pin-once', data.pin); pin.id = 'own-pin-value';
        const box = el('div', 'state-box ok'); box.append('Sinu uus PIN: ', pin, el('p', 'muted', 'Pea meelde: pärast sulgemist seda enam ei näidata. Vana PIN enam ei kehti. Ühenduseta kassa lukustub, kui ühendus taastub.'));
        answer.replaceChildren(box); make.hidden = true;
      } catch (e) { answer.replaceChildren(stateBox('error', errText(e))); }
    });
    over.addEventListener('close', () => { over.remove(); from.focus(); });                 // the PIN goes with the window
    over.append(head, el('p', 'muted', 'PIN-iga avad kassa ja kinnitad tagastusi. Ära ütle seda kellelegi. Uus PIN lukustab kassad, mille oled vanaga avanud.'), make, answer);
    document.body.append(over); over.showModal();
  }
  /** Who is signed in; the name opens their own PIN. */
  return function show(box, me, server) {
    document.getElementById('own-pin')?.close();
    box.replaceChildren(el('span', null, me.display_name || me.staff_id || ''), el('span', 'who-company', ` · ${me.tenant_name || me.tenant_id || ''}`));
    if (!server) return;
    const mine = el('button', 'link-btn', 'Minu PIN'); mine.type = 'button'; mine.id = 'own-pin-open';
    mine.addEventListener('click', () => open(me, mine));
    box.append(' ', mine);
  };
}
