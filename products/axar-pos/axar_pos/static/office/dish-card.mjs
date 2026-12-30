// The pictures of a dish and how it is made, beside its recipe. A picture is saved at once; the words when the person
// saves them, with or without the recipe. The cook sees both on the kitchen screen or on a phone.
import { pictureBox, pictureStore, shrink } from '../ui-shared/pictures.mjs';
import { press } from './once.mjs';

const MOST = 8;

export function createDishCards({ api, el, announce, stateBox, errText, wholeCompany, work }) {
  const P = '/api/v1/inventory';
  const store = pictureStore(async (id, small) => (await api(`${P}/dish-pictures/${id}?small=${small}`, { binary: true })).data);

  /** ``owner``: { product_id } or { output_item_id }. ``node`` to show, ``save()`` writes the words if they were changed. */
  async function card(owner, name) {
    const [[key, id]] = Object.entries(owner);
    let { data: now } = await api(`${P}/dish-card?${key}=${id}`);
    const node = el('section', 'dish-card'); node.id = 'dish-card'; const may = wholeCompany();
    const msg = el('div'); msg.setAttribute('role', 'status'); msg.id = 'dish-msg';
    const tell = (kind, text) => msg.replaceChildren(stateBox(kind, text));
    const pictures = el('div', 'dish-pictures'); pictures.id = 'dish-pictures';

    function draw() {
      pictures.replaceChildren(...now.pictures.map((p, i) => {
        const one = el('figure', 'dish-one'); one.dataset.picture = p;
        one.append(pictureBox(() => store(p, true), `${name}, pilt ${i + 1}`));
        if (may) {
          const acts = el('div', 'dish-one-acts');
          if (i) acts.append(act('Esimeseks', `Pilt ${i + 1} esimeseks`, () => change(p, 'first', 'Pilt on nüüd esimene')));
          acts.append(act('Eemalda', `Eemalda pilt ${i + 1}`, async (b) => {
            if (b.dataset.sure) { await change(p, 'remove', 'Pilt eemaldatud'); return; }
            b.dataset.sure = '1'; b.textContent = 'Eemalda kindlasti'; b.classList.add('danger-btn');
          }));
          one.append(acts);
        }
        return one;
      }));
      if (!now.pictures.length) pictures.append(el('p', 'muted', 'Pilte veel pole.'));
      if (may) { add.hidden = now.pictures.length >= MOST; }
    }
    function act(text, label, go) {
      const b = el('button', 'secondary-btn', text); b.type = 'button'; b.setAttribute('aria-label', label); press(b, 'click', () => go(b)); return b;
    }
    async function change(p, what, said) {
      try {
        await api(`${P}/dish-pictures/${p}/${what}`, { method: 'POST', body: {} });
        now = { ...now, pictures: (await api(`${P}/dish-card?${key}=${id}`)).data.pictures }; draw(); announce(said); msg.replaceChildren();
      } catch (e) { tell('error', errText(e)); }
    }

    const file = el('input'); file.type = 'file'; file.accept = 'image/*'; file.multiple = true; file.id = 'dish-file';
    const add = el('label', 'secondary-btn dish-add'); add.append(el('span', null, '+ Lisa pilt'), file);
    press(file, 'change', async () => {
      const files = [...file.files]; let done = 0;
      if (!files.length) return;
      file.disabled = true; tell('busy', files.length > 1 ? `Salvestan ${files.length} pilti…` : 'Salvestan pilti…');
      try {
        for (const f of files) {
          const { data } = await api(`${P}/dish-pictures`, { method: 'POST', body: { ...owner, ...await shrink(f) } });
          now = { ...now, pictures: data.pictures }; done += 1; draw();
        }
        tell('ok', done > 1 ? `${done} pilti salvestatud.` : 'Pilt salvestatud.'); announce('Pilt salvestatud');
      } catch (e) { tell('error', `${done ? `${done} pilti salvestatud, järgmine jäi salvestamata. ` : ''}${errText(e)}`); }
      finally { file.disabled = false; file.value = ''; }
    });

    const steps = el('textarea'); steps.id = 'dish-steps'; steps.rows = 6; steps.maxLength = 8000; steps.value = now.steps;
    steps.placeholder = 'Iga samm uuel real, nt\nKoori ja tükelda kartulid\nKeeda 20 minutit';
    const minutes = el('input'); minutes.id = 'dish-minutes'; minutes.inputMode = 'numeric'; minutes.maxLength = 4; minutes.value = now.minutes ?? ''; minutes.placeholder = 'nt 25';
    const field = (label, input) => { const w = el('label', 'inv-field'); w.append(el('span', null, label), input); return w; };
    const touched = () => steps.value !== now.steps || minutes.value.trim() !== String(now.minutes ?? '');

    /** True when everything typed here is saved. */
    async function save() {
      if (!may || !touched()) return true;
      const m = minutes.value.trim();
      if (m && !(/^\d{1,4}$/.test(m) && Number(m) >= 1 && Number(m) <= 2880)) {
        tell('error', 'Aeg on täisarv minutites, 1…2880.'); minutes.setAttribute('aria-invalid', 'true'); minutes.focus(); return false;
      }
      minutes.removeAttribute('aria-invalid');
      try {
        const { data } = await api(`${P}/dish-card`, { method: 'POST', body: { ...owner, version: now.version, minutes: m ? Number(m) : null, steps: steps.value } });
        now = data; steps.value = data.steps; work?.settle(words); tell('ok', 'Juhis salvestatud.'); announce('Juhis salvestatud'); return true;
      } catch (e) { tell('error', errText(e)); return false; }
    }
    const go = el('button', 'secondary-btn', 'Salvesta juhis'); go.type = 'button'; go.id = 'dish-save'; press(go, 'click', save);
    const words = el('div', 'dish-words');
    words.addEventListener('input', () => { msg.replaceChildren(); minutes.removeAttribute('aria-invalid'); });      // what it said is being put right
    node.append(el('div', 'section-label', 'Pildid ja valmistamine'), el('p', 'muted', 'Kokk näeb neid koos koostisega köögiekraanil ja telefonis.'), pictures);
    if (may) { words.append(field('Valmistamine', steps), field('Aeg (min)', minutes)); node.append(add, words, go, msg); }
    else {
      if (now.minutes) node.append(el('p', null, `Aeg: ${now.minutes} min`));
      const list = el('ol', 'dish-steps'); list.append(...now.steps.split('\n').filter(Boolean).map((x) => el('li', null, x)));
      node.append(now.steps ? list : el('p', 'muted', 'Juhist veel pole.'), msg);
    }
    draw();
    return { node, save, touched };
  }
  return { card };
}
