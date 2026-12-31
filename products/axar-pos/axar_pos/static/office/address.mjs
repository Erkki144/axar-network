// AXAR ONE — office: every view has an address, so Back, Forward, a reload and a saved link lead where they should.
//
// The address holds only the names of the area and the view and the number of the record that is open
// (#kontor/catalog/12, #ladu/stock/5; an event has a long random one, and /pakkumine is its offer). No name, amount or key ever stands in it, and it opens nothing by itself:
// the view asks the server, which decides what this person may see.
const AREA_ET = { office: 'kontor', inventory: 'ladu' };
const FORM = /^#(kontor|ladu)\/([a-z][a-z-]{0,39})(?:\/(\d{1,12}|[a-z]{1,20}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}(?:\/pakkumine)?))?$/;

export function readAddress(hash) {
  const m = FORM.exec(hash || ''); if (!m) return null;
  return { area: m[1] === 'ladu' ? 'inventory' : 'office', tab: m[2], id: m[3] == null ? null : /^\d+$/.test(m[3]) ? Number(m[3]) : m[3] };
}
export const writeAddress = (area, tab, id = null) => `#${AREA_ET[area]}/${tab}${id == null ? '' : `/${id}`}`;

/** ``open(place)`` shows the view of an address. ``ready()``: somebody is signed in. */
export function createAddress({ open, ready }) {
  let going = false; const plain = document.title;
  // Where each step of the history stood on its page. Memory only: a reload starts a view from its top.
  // Numbered from the clock, so the steps made before a reload are never taken for new ones.
  const heights = new Map(); let step = Date.now(), last = step, stop = () => {};
  const mark = () => heights.set(step, window.scrollY);
  history.scrollRestoration = 'manual'; history.replaceState({ step }, '');
  // A person leaves a view with a press; when the new one is drawn, the page is already short and says nothing.
  for (const kind of ['click', 'keydown']) document.addEventListener(kind, mark, true);
  /** The rows come from the server a moment later: the page goes to its place as soon as it is long enough, and never
   *  under the hands of a person who has begun to do something. */
  function returnTo(y) {
    stop(); if (!y) { window.scrollTo(0, 0); return; }
    const put = () => { if (Math.abs(window.scrollY - y) > 1) window.scrollTo(0, y); };
    const grows = new ResizeObserver(put); const timer = setTimeout(() => stop(), 5000);
    const hands = ['wheel', 'touchstart', 'pointerdown', 'keydown'];
    stop = () => { grows.disconnect(); clearTimeout(timer); for (const k of hands) window.removeEventListener(k, stop, true); stop = () => {}; };
    for (const k of hands) window.addEventListener(k, stop, true);
    grows.observe(document.body); put();
  }
  /** The view on screen now. A new one is a step in the history; the same one again, or the one Back leads to, is not.
   *  ``instead``: what is on screen got its number now (a new record was saved), the step stays the same. */
  function at(area, tab, id, label, instead = false) {
    document.title = label ? `${label} · ${plain}` : plain;
    const to = writeAddress(area, tab, id);
    if (to === location.hash) return;
    if (going || instead || !readAddress(location.hash)) history.replaceState({ step }, '', to);
    else {
      const other = readAddress(location.hash), same = other.area === area && other.tab === tab;
      history.pushState({ step: step = ++last }, '', to); stop();
      if (!same) window.scrollTo(0, 0);                      // another view is read from its beginning
    }
  }
  function go() {
    const place = readAddress(location.hash); if (!place || !ready()) return false;
    going = true; try { open(place); } finally { going = false; }
    return true;
  }
  /** The next person at this computer does not start from where the last one stopped. */
  function clear() { document.title = plain; if (location.hash) history.replaceState(null, '', location.pathname + location.search); }
  window.addEventListener('popstate', (e) => {
    mark();
    if (Number.isInteger(e.state?.step)) step = e.state.step; else { step = ++last; history.replaceState({ step }, ''); }
    if (go()) returnTo(heights.get(step) || 0);
  });
  return { at, go, clear };
}
