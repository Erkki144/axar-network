// AXAR ONE — office: groups are worked with the same way for goods in stock and for products on sale.
//
// - Beside the list stands the tree: a press shows what is in the group and below it.
// - A tick on a row brings up the bar: how many are chosen, and where to. The choice shows at once what would
//   change; nothing is written before "Kinnita".
import { press } from './once.mjs';

/** The tree. ``rows`` = [{ key, label, count, depth, quiet }]; ``open(key)`` shows the group. */
export function groupTree(el, { id, label, rows, chosen, open }) {
  const nav = el('nav', 'grp-tree'); nav.id = id; nav.setAttribute('aria-label', label);
  for (const r of rows) {
    const on = String(chosen) === String(r.key);
    const b = el('button', `grp-node${on ? ' active' : ''}${r.quiet ? ' grp-archived' : ''}`, r.count == null ? r.label : `${r.label} (${r.count})`);
    b.type = 'button'; b.dataset.group = String(r.key); b.setAttribute('aria-current', String(on));
    if (r.depth) b.style.paddingInlineStart = `${12 + r.depth * 16}px`;
    b.addEventListener('click', () => open(r.key)); nav.append(b);
  }
  return nav;
}

/** How many there are in a group with everything below it. */
export function countBelow(groups, id, own) {
  const seen = new Set(); let n = 0; const todo = [id];
  while (todo.length) {
    const at = todo.pop(); if (seen.has(at)) continue; seen.add(at);
    for (const g of groups) { if (g.id === at) n += own(g); if (g.parent_id === at) todo.push(g.id); }
  }
  return n;
}

/** The bar that moves the ticked rows. ``send(ids, group, preview)`` answers the list of changes. */
export function groupMover({ el, field, stateBox, errText, targets, table, send, path, one, many, keeps, done }) {
  const picks = () => [...table.querySelectorAll('.item-pick')];
  const inSight = (x) => x.getClientRects().length > 0;
  const ids = () => picks().filter((x) => x.checked).map((x) => Number(x.value));
  const say = (n) => `${n} ${n === 1 ? one : many}`;
  const bar = el('div', 'grp-move'); bar.id = 'move-bar'; bar.setAttribute('role', 'group'); bar.setAttribute('aria-label', 'Tõsta teise rühma');
  const count = el('strong', 'grp-count'); count.setAttribute('role', 'status');
  const to = el('select'); to.id = 'move-to';
  for (const [v, label] of [['', '– vali rühm –'], ...targets, ['none', '– rühmata –']]) { const o = el('option', null, label); o.value = v; to.append(o); }
  const all = el('button', 'secondary-btn', 'Vali kõik'); all.type = 'button'; all.id = 'move-all';
  const none = el('button', 'secondary-btn', 'Tühista valik'); none.type = 'button'; none.id = 'move-none';
  const plan = el('div', 'grp-plan'); plan.id = 'move-plan';
  let turn = 0;                                      // the newest choice is the one shown
  async function look() {
    const mine = ++turn; plan.replaceChildren(); const chosen = ids();
    if (!to.value || !chosen.length) return;
    const target = to.value === 'none' ? null : Number(to.value);
    try {
      const changes = await send(chosen, target, true);
      if (mine !== turn) return;
      if (!changes.length) { plan.append(el('p', 'muted', 'Valitud on juba selles rühmas.')); return; }
      const ul = el('ul', 'grp-plan-list');
      for (const c of changes.slice(0, 20)) ul.append(el('li', null, `${c.name}: ${path(c.from)} → ${path(c.to)}`));
      if (changes.length > 20) ul.append(el('li', 'muted', `ja veel ${changes.length - 20}`));
      const ok = el('button', 'primary-btn', `Kinnita (${changes.length})`); ok.type = 'button'; ok.id = 'move-confirm';
      press(ok, 'click', async () => {
        try { await send(changes.map((c) => c.item), target, false); } catch (e) { plan.replaceChildren(stateBox('error', errText(e))); return; }
        await done(`Tõstetud ${say(changes.length)}: ${path(target)}.`);
      });
      plan.append(el('p', null, keeps), ul, ok);
    } catch (e) { if (mine === turn) plan.replaceChildren(stateBox('error', errText(e))); }
  }
  function draw() {
    const n = ids().length; box.hidden = !n; count.textContent = `Valitud ${say(n)}`;
    const head = table.querySelector('.pick-all'); if (head) { const seen = picks().filter(inSight); head.checked = seen.length > 0 && seen.every((x) => x.checked); }
    look();
  }
  const mark = (on) => { for (const x of picks()) if (!on || inSight(x)) x.checked = on; draw(); };
  to.addEventListener('change', look);
  all.addEventListener('click', () => mark(true));
  none.addEventListener('click', () => { to.value = ''; mark(false); });
  table.addEventListener('change', (ev) => {
    if (ev.target.matches('.pick-all')) mark(ev.target.checked); else if (ev.target.matches('.item-pick')) draw();
  });
  bar.append(count, field('Tõsta rühma', to), all, none);
  const box = el('div', 'grp-mover'); box.hidden = true; box.dataset.noDraft = ''; box.append(bar, plan);
  return box;
}
