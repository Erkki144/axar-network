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
  /** The view on screen now. A new one is a step in the history; the same one again, or the one Back leads to, is not.
   *  ``instead``: what is on screen got its number now (a new record was saved), the step stays the same. */
  function at(area, tab, id, label, instead = false) {
    document.title = label ? `${label} · ${plain}` : plain;
    const to = writeAddress(area, tab, id);
    if (to === location.hash) return;
    if (going || instead || !readAddress(location.hash)) history.replaceState(null, '', to); else history.pushState(null, '', to);
  }
  function go() {
    const place = readAddress(location.hash); if (!place || !ready()) return false;
    going = true; try { open(place); } finally { going = false; }
    return true;
  }
  /** The next person at this computer does not start from where the last one stopped. */
  function clear() { document.title = plain; if (location.hash) history.replaceState(null, '', location.pathname + location.search); }
  window.addEventListener('popstate', go);
  return { at, go, clear };
}
