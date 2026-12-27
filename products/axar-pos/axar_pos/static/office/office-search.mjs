// AXAR ONE — office: one search box over the views, products, goods, people, places and tills.
//
// Views are found here by their name or by what is done in them; the rest is asked from the server,
// which answers only with what this person may open. Every result is a button that opens its view.
const WORDS = {                                    // what people call it when they look for it
  today: 'avaleht ülevaade', shifts: 'z aruanne päeva lõpetamine sahtel sularaha', sales: 'aruanne analüüs käive kasum kate tooterühm makseviis csv', invoices: 'tšekk arve number',
  receivables: 'pank maksed võlg kliendi arve', losses: 'tühistus maha kantud', catalog: 'hind hinnakiri menüü käibemaks triipkood', staff: 'pin õigused inimesed lahkus deaktiveeri', menu: 'nupud kassanupud paigutus avaldamine rühmad',
  places: 'müügikoht register', devices: 'tahvel seade sidumine', tables: 'saaliplaan', kitchens: 'köök baar printer', recon: 'kooskõla vead registrid',
  quarantine: 'võrguühenduseta offline karantiin', log: 'tegevuste logi ajalugu', settings: 'allahindlus piirmäär offline',
  'inventory:invoices': 'ostuarve saateleht tarnija', 'inventory:stock': 'laojääk tellimine miinimum', 'inventory:items': 'kaup tooraine rühm pakend',
  'inventory:transfers': 'ladude vahel', 'inventory:writeoffs': 'praak', 'inventory:counts': 'loendus', 'inventory:recipes': 'omahind koostis',
  'inventory:production': 'partii', 'inventory:warehouses': 'ladu' };
const WAIT_MS = 220; const LEAST = 2;

/** ``views()``: [{ key, label, group, go }] this person has now. ``open``: { product, item, person, place, register, receipt }. */
export function createSearch({ box, input, panel, api, el, views, open, errText }) {
  let asked = 0; let timer = 0; let shownFor = null;                    // only the answer to the last question is shown
  const low = (x) => x.toLocaleLowerCase('et');

  function close() { asked += 1; shownFor = null; clearTimeout(timer); panel.hidden = true; panel.replaceChildren(); }
  function clear() { input.value = ''; close(); }

  function section(title, rows) {
    if (!rows.length) return null;
    const part = el('section', 'search-part'); part.append(el('h2', null, title));
    for (const [text, detail, go] of rows) {
      const b = el('button', 'search-hit'); b.type = 'button';
      b.append(el('strong', null, text)); if (detail) b.append(el('small', null, detail));
      b.addEventListener('click', () => { clear(); go(); });
      part.append(b);
    }
    return part;
  }

  function viewsLike(q) {
    const at = views().filter((v) => low(v.label).includes(low(q)) || ` ${WORDS[v.key] || ''}`.includes(` ${low(q)}`));
    at.sort((a, b) => low(b.label).startsWith(low(q)) - low(a.label).startsWith(low(q)));
    return section('Vaated', at.slice(0, 6).map((v) => [v.label, v.group, v.go]));
  }

  function show(q, found, note) {
    const off = (x) => (x.active ? '' : ' · pole kasutusel');
    const parts = [viewsLike(q)];
    if (found) {
      parts.push(section('Tooted', found.products.map((p) => [p.name, `${p.sku}${off(p)}`, () => open.product(p)])),
        section('Laokaubad', found.items.map((i) => [i.name, `${i.sku}${off(i)}`, () => open.item(i)])),
        section('Inimesed', found.people.map((x) => [x.name, x.active ? null : 'pole kasutusel', () => open.person(x)])),
        section('Kohad ja kassad', [...found.places.map((x) => [x.name, x.code, () => open.place(x)]),
          ...found.registers.map((x) => [x.name, `${x.code} · ${x.place}`, () => open.register(x)])]));
    }
    if (/\d/.test(q) && q.length <= 32) parts.push(section('Arved', [[`Otsi arvet „${q}“`, 'Kõigist päevadest', () => open.receipt(q)]]));
    const hits = parts.filter(Boolean);
    if (note) hits.push(note); else if (!hits.length) hits.push(el('p', 'muted', `„${q}“ järgi ei leitud midagi.`));
    panel.replaceChildren(...hits); panel.hidden = false; panel.scrollTop = 0; shownFor = q;
  }

  /** Nothing typed yet: every view by its group, so on a phone the whole menu is one press away. */
  function showViews() {
    const groups = new Map();
    for (const v of views()) { if (!groups.has(v.group)) groups.set(v.group, []); groups.get(v.group).push([v.label, null, v.go]); }
    panel.replaceChildren(...[...groups].map(([name, rows]) => section(name, rows))); panel.hidden = false; panel.scrollTop = 0; shownFor = '';
  }
  /** One letter asks nothing from the server, but the views are known here. */
  function oneLetter() {
    const hits = viewsLike(input.value.trim()); if (!hits) { close(); return; }
    panel.replaceChildren(hits); panel.hidden = false; panel.scrollTop = 0; shownFor = input.value.trim();
  }
  const openFirst = () => panel.querySelector('.search-hit')?.click();

  async function ask({ go = false } = {}) {
    const q = input.value.trim(); const mine = ++asked;
    if (!q) { showViews(); return; }
    if (q.length < LEAST) { oneLetter(); return; }
    try {
      const { data } = await api(`/api/v1/admin/search?q=${encodeURIComponent(q)}`);
      if (mine === asked) { show(q, data); if (go) openFirst(); }
    } catch (e) {
      if (mine !== asked) return;
      const said = el('p', 'dialog-error', errText(e)); said.setAttribute('role', 'alert'); show(q, null, said);
    }
  }

  input.addEventListener('input', () => {
    asked += 1; clearTimeout(timer);
    if (!input.value.trim()) showViews(); else if (input.value.trim().length < LEAST) oneLetter(); else timer = setTimeout(ask, WAIT_MS);
  });
  input.addEventListener('focus', () => { if (panel.hidden) ask(); });
  input.addEventListener('click', () => { if (panel.hidden) ask(); });
  box.addEventListener('keydown', (ev) => {
    const hits = [...panel.querySelectorAll('.search-hit')]; const i = hits.indexOf(document.activeElement);
    if (ev.key === 'Escape') { ev.preventDefault(); clear(); input.focus(); }
    else if (ev.key === 'ArrowDown' && hits.length) { ev.preventDefault(); hits[Math.min(i + 1, hits.length - 1)].focus(); }
    else if (ev.key === 'ArrowUp' && i >= 0) { ev.preventDefault(); (i ? hits[i - 1] : input).focus(); }
    else if (ev.key === 'Enter' && ev.target === input) { ev.preventDefault(); clearTimeout(timer); const q = input.value.trim(); if (q) { if (shownFor === q) openFirst(); else ask({ go: true }); } }
  });
  document.addEventListener('pointerdown', (ev) => { if (!panel.hidden && !box.contains(ev.target)) close(); });
  box.addEventListener('focusout', (ev) => { if (ev.relatedTarget && !box.contains(ev.relatedTarget)) close(); });
  document.addEventListener('keydown', (ev) => {
    if ((ev.ctrlKey || ev.metaKey) && !ev.altKey && ev.key.toLowerCase() === 'k' && !box.hidden) { ev.preventDefault(); input.focus(); input.select(); }
  });
  return { clear };
}
