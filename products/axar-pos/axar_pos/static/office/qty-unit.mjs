// The unit beside a typed quantity: goods kept in kg or l may be written in g or ml too. One pair of parts for every form.
import { SMALL_UNIT, UOM_ET, inputQty, parseQtyIn } from './inventory.mjs';

export function unitTools(el) {
  const option = (value, text, chosen) => { const o = el('option', null, text); o.value = value; o.selected = chosen; return o; };
  function unitPick(cls, startSmall) {
    const sel = el('select', cls); sel.setAttribute('aria-label', 'Ühik'); let small = startSmall;
    sel.addEventListener('change', () => { small = sel.value === 'small'; });
    sel.set = (uom, want = small) => {
      small = want; sel.hidden = !SMALL_UNIT[uom];
      sel.replaceChildren(...(sel.hidden ? [] : [option('small', SMALL_UNIT[uom], small), option('base', UOM_ET[uom], !small)]));
    };
    sel.isSmall = () => !sel.hidden && sel.value === 'small';
    sel.set(null);
    return sel;
  }
  /** The same quantity in the other unit ("= 0,018 kg"), so a wrong g / kg is seen before saving. */
  function unitEcho(input, unit, uomNow) {
    const out = el('span', 'inv-qty-hint muted unit-echo'); out.setAttribute('aria-live', 'polite');
    const show = () => {
      const q = unit.hidden ? null : parseQtyIn(input.value, unit.isSmall());
      out.textContent = q === null ? '' : unit.isSmall() ? `= ${inputQty(q)} ${UOM_ET[uomNow()]}` : `= ${inputQty(q, true)} ${SMALL_UNIT[uomNow()]}`;
    };
    input.addEventListener('input', show); unit.addEventListener('change', show);
    return Object.assign(out, { show });
  }
  return { unitPick, unitEcho };
}
