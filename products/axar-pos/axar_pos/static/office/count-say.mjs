// AXAR ONE — the box where a count is written or said (count-text.mjs reads it). Shows what was understood while the
// person writes; one press puts the clear lines into the count, where they are saved like any typed number.
import { readCount, together } from './count-text.mjs';

const WHY = { amount: 'Kogus puudub.', unit: 'Seda ühikut või pakendit sel kaubal ei ole.', half: 'Tükke loetakse täisarvuga.', two: 'Kaks arvu järjest. Kirjuta üks kogus.',
  small: 'Kogus on liiga täpne.', goods: 'Sellist kaupa ei leidnud. Paranda nime.', name: 'See arv on kauba nimes. Kirjuta kogus selle järele.' };

/**
 * ``lines()`` the goods of the count, ``more(text)`` goods in use that the count does not have yet, ``counted(id)`` the
 * amount already in it or null, ``put(line, total, zero)`` writes one. ``memory`` keeps the words while the page is redrawn.
 */
export function sayBox({ el, option, lines, more, counted, put, qty, unitName, memory, done }) {
  const box = el('details', 'cnt-say'); box.id = 'cnt-say'; box.dataset.noDraft = ''; box.open = Boolean(memory.text);
  const text = el('textarea'); text.id = 'cnt-say-text'; text.rows = 3; text.maxLength = 4000; text.autocomplete = 'off'; text.spellcheck = false; text.value = memory.text || '';
  text.placeholder = 'limonaad 3 kasti 5, jahu 9,5 kg, sool 0';
  const label = el('label', 'inv-field'); label.append(el('span', null, 'Mida lugesid?'), text);
  const list = el('ul', 'cnt-heard'); list.setAttribute('aria-live', 'polite');
  const go = el('button', 'primary-btn'); go.type = 'button'; go.id = 'cnt-say-go'; go.hidden = true;
  const said = el('p', 'muted'); said.setAttribute('role', 'status'); said.id = 'cnt-say-done';
  box.append(el('summary', null, 'Kirjuta või räägi'), el('p', 'muted', 'Kaup ja kogus järjest. Rääkimiseks vajuta telefoni klaviatuuril mikrofoni.'), label, list, go, said);
  // The person's choices, by the words they were made for: they stay while the rest is being written.
  const picks = memory.picks ||= new Map(); let ready = []; let turn = 0;

  function look(entries, all) {
    ready = []; list.replaceChildren();
    const chosen = entries.map((e) => { const p = picks.get(e.said) || {}; return e.sure ? e.options[0] : e.options.find((o) => `${o.line.item_id}:${o.total}` === p.option) || null; });
    const sums = together(chosen.filter(Boolean)); const shown = new Set();
    entries.forEach((e, i) => {
      const o = chosen[i]; const pick = picks.get(e.said) || {}; const li = el('li'); li.dataset.said = e.said;
      const set = (change) => { picks.set(e.said, { ...pick, ...change }); look(entries, all); };
      li.append(el('span', 'muted', `„${e.said}“`));
      let ok = Boolean(o);
      if (!e.sure && e.options.length) {
        const s = el('select'); s.setAttribute('aria-label', `Kumb kaup: ${e.said}`); s.append(option('', 'Vali, mida mõtlesid'));
        for (const x of e.options) s.append(option(`${x.line.item_id}:${x.total}`, `${x.line.name}: ${qty(x.total, x.line.uom)}`));
        s.value = pick.option || ''; s.addEventListener('change', () => set({ option: s.value })); li.append(s);
      } else if (o) li.append(el('strong', null, `${o.line.name}: ${qty(o.total, o.line.uom)}`));
      else {
        const g = e.goods?.length === 1 ? e.goods[0] : null;
        const units = g && e.why === 'unit' ? ` Sobib: ${[unitName(g.uom), ...(g.packs || []).map((p) => p.name)].join(', ')}.` : '';
        li.append(el('span', 'cnt-why', `${g ? `${g.name}. ` : ''}${WHY[e.why] || ''}${units}`));
      }
      if (o) {
        const id = o.line.item_id; const total = sums.get(id); const before = counted(id);
        if (chosen.filter((x) => x?.line.item_id === id).length > 1) li.append(el('span', 'muted', `kokku ${qty(total, o.line.uom)}`));
        if (!shown.has(id)) {
          shown.add(id);
          const ask = (key, words) => { const l = el('label', 'cnt-ask'); const c = el('input'); c.type = 'checkbox'; c.checked = Boolean(pick[key]); c.addEventListener('change', () => set({ [key]: c.checked })); l.append(c, el('span', null, words)); li.append(l); return c.checked; };
          let put_ = total;
          if (before !== null && before !== total) {
            const s = el('select'); s.setAttribute('aria-label', `Juba loetud: ${o.line.name}`);
            s.append(option('', `Juba loetud ${qty(before, o.line.uom)}. Mida teha?`), option('new', `Kirjuta asemele: ${qty(total, o.line.uom)}`), option('add', `Liida: ${qty(before + total, o.line.uom)}`));
            s.value = pick.before === before ? pick.how || '' : ''; s.addEventListener('change', () => set({ how: s.value, before })); li.append(s);
            if (!s.value) ok = false; else if (s.value === 'add') put_ = before + total;
          }
          if (put_ === 0 && !ask('zero', 'jah, seda ei ole')) ok = false;
          if (ok) ready.push({ line: o.line, total: put_ });
        } else ok = ready.some((r) => r.line.item_id === id);
      }
      li.classList.toggle('waits', !ok); list.append(li); e.ok = ok;
    });
    go.hidden = !ready.length; go.textContent = `Kanna loendusse (${ready.length})`;
    go.onclick = async () => {
      go.disabled = true;
      try { for (const r of ready) await put(r.line, r.total); } finally { go.disabled = false; }
      const n = ready.length;
      // What was not clear stays in the box, in its own words.
      text.value = entries.filter((e) => !e.ok).map((e) => e.said).join('\n'); picks.clear();
      said.textContent = `${n === 1 ? '1 kaup' : `${n} kaupa`} kantud loendusse.${text.value ? ' Ülejäänu ootab siin.' : ''}`;
      await read(); done(); text.focus();
    };
  }
  async function read() {
    const mine = ++turn; memory.text = text.value;
    let all = lines(); let entries = readCount(text.value, all);
    if (entries.some((e) => e.why === 'goods')) {
      const extra = await more(entries.filter((e) => e.why === 'goods').flatMap((e) => e.words)); if (mine !== turn) return;
      if (extra.length) { all = [...all, ...extra]; entries = readCount(text.value, all); }
    }
    look(entries, all);
  }
  text.addEventListener('input', () => { said.textContent = ''; read(); });
  if (text.value) read();
  return Object.assign(box, { again: read });
}
