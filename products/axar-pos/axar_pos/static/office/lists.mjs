// AXAR ONE — office: what every list can do.
//
// - A press on the name of a column puts the list in that order: names A–Z, numbers and days the greatest first; the
//   second press turns it round, the third brings the list's own order back. On a phone the same choice is a box.
// - Rows that name their group (data-group) stand under it, with the number of rows; a group can be closed. The list
//   can also be shown as one, to compare all rows with each other.
// - What was chosen stays while the person works: a list is redrawn after every save and every sale.
// Nothing here changes data. A row that belongs to the one above it (details, a check) always moves with it.

const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const NONE = 'Rühmata';
const low = (x) => String(x).toLocaleLowerCase('et');
const byName = (a, b) => a.localeCompare(b, 'et', { numeric: true, sensitivity: 'base' });
export const groupOrder = (a, b) => (a === NONE) - (b === NONE) || byName(a, b);

/** The value a cell is ordered by: a day, a number, or its words. Nothing in it = null (always last). */
export function valueOf(text) {
  const t = text.replace(/[\u00a0\u202f]/g, ' ').trim();
  if (!t || /^[–—-]$/.test(t)) return null;
  const d = /^(\d{2})\.(\d{2})\.(\d{4})(?: (\d{2}:\d{2}))?/.exec(t);
  if (d) return Date.parse(`${d[3]}-${d[2]}-${d[1]}T${d[4] || '00:00'}Z`);
  const n = /^([−-]?)(\d{1,3}(?: \d{3})+|\d+)(?:,(\d+))?(?: ?(?:€|%|kg|g|l|ml|tk|×).*)?(?: ⚠)?$/.exec(t);
  if (n) return (n[1] ? -1 : 1) * Number(`${n[2].replace(/ /g, '')}.${n[3] || 0}`);
  return t;
}
export function compare(a, b, dir) {
  if (a === null || b === null) return (a === null) - (b === null);
  const both = typeof a === 'number' && typeof b === 'number';
  return dir * (both ? a - b : byName(String(a), String(b)));
}

const kept = new Map();                            // a list's name → what the person chose in it
export function forgetLists() { kept.clear(); }
let last = null;                                   // the box typed in last: a redraw gives it back
document.addEventListener('focusin', (ev) => { last = ev.target.dataset?.list || null; });

/** Makes a drawn table a list one can order; ``find`` = the words of its search box, for lists that have groups or grow long. */
export function makeList(table, { find = null } = {}) {
  const name = [...table.classList].filter((c) => c !== 'sales-table' && c !== 'stock-rows').join('.');
  const head = table.tHead?.rows[0]; const tb = table.tBodies[0];
  if (!name || !head || !tb || table.dataset.whole === 'no') return null;
  // a row with fewer cells, or one that spans, belongs to the one above it
  const sets = [];
  for (const tr of [...tb.rows]) {
    if (tr.cells.length === head.cells.length || !sets.length) sets.push({ at: sets.length, main: tr, rows: [tr] }); else sets.at(-1).rows.push(tr);
  }
  if (sets.length < 2 || sets[0].main.cells.length !== head.cells.length) return null;
  if (!kept.has(name)) kept.set(name, { by: null, dir: 1, q: '', group: '', together: true, closed: new Set() });
  const is = kept.get(name);
  const names = [...new Set(sets.map((x) => x.main.dataset.group).filter((g) => g !== undefined))].sort(groupOrder);
  // groups that have an order of their own (data-group-at: as at the till) stand in it
  const at = new Map(sets.map((x) => [x.main.dataset.group, Number(x.main.dataset.groupAt ?? Infinity)]));
  names.sort((a, b) => { const x = at.get(a); const y = at.get(b); return x === y ? groupOrder(a, b) : x - y; });
  const grouped = names.length > 1;
  if (is.group && !names.includes(is.group)) is.group = '';

  const cols = [...head.cells].map((th, i) => ({ th, i, label: th.textContent.trim() }))
    .filter(({ label, i }) => label && !sets.some((x) => x.main.cells[i].querySelector('input:not(.item-pick), select, textarea')));
  const value = (x, i) => valueOf(x.main.cells[i].innerText ?? x.main.cells[i].textContent);
  const numeric = (i) => sets.some((x) => typeof value(x, i) === 'number') && sets.every((x) => typeof value(x, i) !== 'string');
  const pick = el('select');
  function choose(label, dir) { is.by = label; is.dir = dir; draw(); }
  for (const c of cols) {
    const b = el('button', 'list-by', c.label); b.type = 'button'; c.th.replaceChildren(b); c.button = b;
    b.addEventListener('click', () => {
      const first = numeric(c.i) ? -1 : 1;
      if (is.by !== c.label) choose(c.label, first); else if (is.dir === first) choose(c.label, -first); else choose(null, 1);
    });
  }

  const heads = new Map();
  function headOf(g) {
    if (heads.has(g)) return heads.get(g);
    const tr = el('tr', 'list-group'); const td = el('td'); td.colSpan = head.cells.length;
    const b = el('button', 'list-group-name'); b.type = 'button'; const n = el('span', 'list-group-count'); b.append(el('span', null, g), n);
    b.addEventListener('click', () => { if (!is.closed.delete(g)) is.closed.add(g); draw(); });
    td.append(b); tr.append(td); const h = { tr, b, n }; heads.set(g, h); return h;
  }

  function draw() {
    const col = cols.find((c) => c.label === is.by);
    const order = [...sets];
    if (col) {
      const v = new Map(sets.map((x) => [x, value(x, col.i)]));
      order.sort((a, b) => compare(v.get(a), v.get(b), is.dir) || a.at - b.at);
    }
    for (const c of cols) c.th.setAttribute('aria-sort', c !== col ? 'none' : is.dir > 0 ? 'ascending' : 'descending');
    const q = low(is.q.trim());
    const fits = (x) => (!is.group || x.main.dataset.group === is.group) && (!q || low(x.main.dataset.words || x.main.textContent).includes(q));
    const show = (x, on) => { for (const tr of x.rows) tr.classList.toggle('list-out', !on); };
    for (const h of heads.values()) h.tr.remove();
    if (grouped && is.together) {
      for (const g of names) {
        const mine = order.filter((x) => (x.main.dataset.group ?? NONE) === g); const seen = mine.filter(fits);
        const closed = is.closed.has(g) && !q;                       // what is looked for is never hidden in a closed group
        const h = headOf(g); h.n.textContent = String(seen.length); h.b.setAttribute('aria-expanded', String(!closed)); h.tr.classList.toggle('list-out', !seen.length);
        tb.append(h.tr);
        for (const x of mine) { show(x, !closed && fits(x)); tb.append(...x.rows); }
      }
    } else for (const x of order) { show(x, fits(x)); tb.append(...x.rows); }
    none.hidden = sets.some(fits);
    pick.value = col ? `${col.label}|${is.dir}` : '';
  }

  // the tools stand in the table's own caption, so they are with it wherever it is drawn
  const none = el('p', 'muted list-none', 'Midagi ei leitud.'); none.hidden = true; none.setAttribute('role', 'status');
  const bar = el('caption', 'list-bar'); const tools = el('div', 'list-tools'); bar.append(tools, none);
  const labelled = (words, box, cls) => { const l = el('label', cls); l.append(...(box.type === 'checkbox' ? [box, el('span', null, words)] : [el('span', null, words), box])); return l; };
  if (find && (grouped || sets.length > 12 || is.q)) {
    const q = el('input'); q.type = 'search'; q.className = 'list-find'; q.placeholder = find; q.dataset.list = name; q.value = is.q;
    q.addEventListener('input', () => { is.q = q.value; draw(); }); tools.append(labelled('Otsi', q, 'list-check list-search'));
    if (last === name && !document.activeElement?.dataset?.list) queueMicrotask(() => { if (q.isConnected && document.activeElement === document.body) { q.focus(); q.setSelectionRange(q.value.length, q.value.length); } });
  } else is.q = '';
  if (grouped) {
    const g = el('select', 'list-in'); g.append(new Option('Kõik rühmad', ''), ...names.map((x) => new Option(x, x))); g.value = is.group;
    g.addEventListener('change', () => { is.group = g.value; draw(); });
    const t = el('input', 'list-together'); t.type = 'checkbox'; t.checked = is.together; t.addEventListener('change', () => { is.together = t.checked; draw(); });
    tools.append(...(table.dataset.tree ? [] : [labelled('Rühm', g, 'list-check')]), labelled('Rühmade kaupa', t, 'list-check'));      // a tree beside the list chooses the group
  }
  pick.className = 'list-order'; pick.append(new Option('tavaline', ''));
  for (const c of cols) {
    const num = numeric(c.i);
    pick.append(...(num ? [-1, 1] : [1, -1]).map((d) => new Option(`${c.label} ${num ? (d < 0 ? '↓' : '↑') : d > 0 ? 'A–Z' : 'Z–A'}`, `${c.label}|${d}`)));
  }
  pick.addEventListener('change', () => { const [label, d] = pick.value.split('|'); choose(label || null, Number(d) || 1); });
  if (cols.length) tools.append(labelled('Järjesta', pick, 'list-sort'));
  table.prepend(bar); table.classList.add('listed');
  draw();
  return { find: (words) => { is.q = words; draw(); } };
}
