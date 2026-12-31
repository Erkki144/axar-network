// AXAR ONE — office: draws the one menu (office-navigation.mjs). A list at the side where there is room; on a phone and
// a tablet it opens over the page from „☰“. A group opens under its name, one at a time; opening it loads nothing and
// loses nothing. A group of one view is that view.
import { MENU } from './office-navigation.mjs';

const ICONS = {
  chart: 'M4 20V10M10 20V4M16 20v-7M21 20H3', spark: 'M12 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2zM19 16v4M17 18h4',
  coins: 'M4 7h16v11H4zM4 11h16M8 15h3', cloche: 'M3 18h18M5 18a7 7 0 0 1 14 0M12 11V8M10 8h4',
  dish: 'M7 3v7a2 2 0 0 1-4 0V3M5 12v9M17 3c-2 1-3 4-3 7h3zM17 3v18', box: 'M4 8l8-4 8 4v9l-8 4-8-4zM4 8l8 4 8-4M12 12v9',
  people: 'M9 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM3 20a6 6 0 0 1 12 0M16 5a3 3 0 0 1 0 6M18 14a6 6 0 0 1 3 6', shield: 'M12 3l8 3v6c0 5-4 8-8 9-4-1-8-4-8-9V6zM9 12l2 2 4-4',
  shop: 'M4 10v10h16V10M3 10l2-6h14l2 6zM10 20v-5h4v5', gear: 'M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.2 2.2M16.2 16.2l2.2 2.2M5.6 18.4l2.2-2.2M16.2 7.8l2.2-2.2',
};
/** What a group of one view holds, said on a phone under its name. */
const HOLDS = { catering: 'Sündmused · Pakkumised · Menüüd · Kalkulatsioonid', safe: 'Kontrollid · Dokumendid', today: 'Päeva tulemused', intelligence: 'Küsi ja lase ette valmistada' };

/** ``has(key)``: this person has the view. ``go(key)`` opens it. ``unfinished(key)``: something typed there is not saved. */
export function createMenu({ box, opener, el, has, go, unfinished }) {
  let at = null; let open = null; let drawn = '';
  const line = (name) => {
    const ns = 'http://www.w3.org/2000/svg'; const svg = document.createElementNS(ns, 'svg'); const path = document.createElementNS(ns, 'path');
    svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('aria-hidden', 'true'); svg.classList.add('menu-icon');
    path.setAttribute('d', ICONS[name]); svg.append(path); return svg;
  };
  const wide = () => getComputedStyle(opener).display === 'none';
  const groupOf = (key) => MENU.find(([, , views]) => views.some(([k]) => k === key))?.[0] || null;

  function viewButton([key, label], icon, title) {
    const b = el('button', icon ? 'menu-row' : 'menu-view'); b.type = 'button';
    if (key.startsWith('inventory:')) b.dataset.tab = key.slice(10); else b.id = `office-tab-${key}`;
    const words = el('span', 'menu-words'); words.append(el('strong', null, title || label));
    if (icon) { b.append(line(icon)); if (HOLDS[key]) { const hint = el('small', null, HOLDS[key]); hint.setAttribute('aria-hidden', 'true'); words.append(hint); } }
    if (key !== at && unfinished(key)) words.append(el('small', 'menu-left', 'pooleli'));
    b.append(words);
    if (key === at) { b.classList.add('active'); b.setAttribute('aria-current', 'page'); }
    b.addEventListener('click', () => { shut(); go(key); });
    return b;
  }

  function draw() {
    const groups = MENU.map(([group, icon, views]) => [group, icon, views.filter(([k]) => has(k))]).filter(([, , views]) => views.length);
    const now = JSON.stringify([at, open, groups.map(([g, , v]) => [g, v.map(([k]) => [k, k !== at && unfinished(k)])])]);
    if (now === drawn) return;
    drawn = now;
    const held = box.contains(document.activeElement) ? document.activeElement : null; const same = held && (held.id ? `#${held.id}` : held.dataset.tab ? `[data-tab="${held.dataset.tab}"]` : `[data-group="${held.dataset.group}"]`);
    box.replaceChildren(...groups.map(([group, icon, views]) => {
      if (views.length === 1) return viewButton(views[0], icon, group === 'Catering' ? group : null);
      const part = el('div', 'menu-part'); const hint = el('small', null, views.map(([, l]) => l).join(' · ')); hint.setAttribute('aria-hidden', 'true'); const b = el('button', 'menu-row menu-group'); b.type = 'button'; b.dataset.group = group;
      const words = el('span', 'menu-words'); words.append(el('strong', null, group), hint);
      const shown = open === group; const inside = el('div', 'menu-views'); inside.hidden = !shown;
      if (!shown && views.some(([k]) => k !== at && unfinished(k))) words.append(el('small', 'menu-left', 'pooleli'));
      b.append(line(icon), words); b.setAttribute('aria-expanded', String(shown)); b.classList.toggle('holds', group === groupOf(at));
      b.addEventListener('click', () => { open = open === group ? null : group; draw(); });
      inside.append(...views.map((v) => viewButton(v))); part.append(b, inside); return part;
    }));
    if (same) box.querySelector(same)?.focus({ preventScroll: true });
    box.querySelector('[aria-expanded="true"], .active')?.scrollIntoView({ block: 'nearest' });
  }

  function shut() {
    if (!box.classList.contains('open')) return;
    box.classList.remove('open'); document.body.classList.remove('menu-open'); opener.setAttribute('aria-expanded', 'false');
  }
  opener.addEventListener('click', () => {
    if (box.classList.contains('open')) { shut(); return; }
    open = groupOf(at); draw();
    box.classList.add('open'); document.body.classList.add('menu-open'); opener.setAttribute('aria-expanded', 'true');
    box.scrollTop = 0; box.querySelector('button')?.focus({ preventScroll: true });
  });
  document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape' && box.classList.contains('open') && !wide()) { shut(); opener.focus(); } });
  document.addEventListener('click', (ev) => { if (!box.contains(ev.target) && !opener.contains(ev.target) && ev.target.isConnected) shut(); });

  return {
    /** The view on screen now; its group is the one that is open. */
    at(key, label) { if (key !== at) open = groupOf(key) || null; at = key; opener.querySelector('span').textContent = label || 'Menüü'; draw(); },
    show(on) { box.hidden = !on; opener.hidden = !on; if (!on) { shut(); at = null; open = null; drawn = ''; box.replaceChildren(); } },
  };
}
