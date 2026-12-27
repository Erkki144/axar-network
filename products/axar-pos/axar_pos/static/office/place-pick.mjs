// AXAR ONE — office: which places a view shows: one, some or all (owner 27.12).
//
// One choice for the whole office: chosen in „Müük“ it also holds in „Täna“, „Arved“, „Kaod“ and
// „Vahetused“, and every one of them shows it. The server decides which places a person may see.
export function createPlacePick({ call, el, button }) {
  let places = []; let chosen = [];                // chosen: none = every place

  const use = (list) => { places = list; chosen = chosen.filter((id) => list.some((p) => p.id === id)); };
  /** Read again by every view: a place may have been added in the meantime. */
  const load = async () => use((await call('/api/v1/admin/locations')).data.locations);
  const shown = (id) => !chosen.length || chosen.includes(id);
  const query = () => chosen.map((id) => ['location_id', String(id)]);
  const several = () => (chosen.length || places.length) > 1;
  const clear = () => { chosen = []; };

  function group(label) {
    const g = el('div', 'day-nav'); g.setAttribute('role', 'group'); g.setAttribute('aria-label', label);
    return g;
  }
  /** A button that stays pressed. ``redraw`` draws the view again; the same button has the focus afterwards. */
  function choice(label, id, on, go, redraw) {
    const b = button(label, `category-btn${on ? ' active' : ''}`, id, async () => { go(); await redraw(); document.getElementById(id)?.focus(); });
    b.setAttribute('aria-pressed', String(on));
    return b;
  }

  /** Nothing to choose from one place: null. */
  function box(redraw) {
    if (places.length < 2) return null;
    const out = el('div', 'place-pick'); out.id = 'place-pick';
    const which = group('Müügikohad');
    which.append(choice('Kõik kohad', 'place-all', !chosen.length, clear, redraw),
      ...places.map((p) => choice(p.name, `place-${p.id}`, chosen.includes(p.id),
        () => { chosen = chosen.includes(p.id) ? chosen.filter((x) => x !== p.id) : [...chosen, p.id]; }, redraw)));
    out.append(el('p', 'place-pick-label', 'Müügikohad (vali üks või mitu)'), which);
    return out;
  }

  return { load, use, shown, query, several, clear, box, group, choice, loaded: () => places.length > 0, any: () => chosen.length > 0 };
}
