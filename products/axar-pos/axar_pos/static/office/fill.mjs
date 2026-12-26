// Filling a form with the keyboard or a scanner: the same behaviour in every office form.
// Nothing here writes; Enter presses the form's own button, so the double-press guard (once.mjs) stays.

/** Enter in any of these fields does what the form's button does. */
export function enterPresses(inputs, btn) {
  for (const input of inputs) {
    input.addEventListener('keydown', (ev) => {
      if (ev.key !== 'Enter' || ev.isComposing) return;
      ev.preventDefault(); btn.click();
    });
  }
}

/** A field for several barcodes. A scanner ends each code with Enter: that starts the next code, it saves nothing. */
export function scanCodes(input) {
  input.inputMode = 'numeric'; input.autocomplete = 'off'; input.placeholder = 'skanni või kirjuta';
  input.addEventListener('keydown', (ev) => {
    if (ev.key !== 'Enter' || ev.isComposing) return;
    ev.preventDefault();
    const text = input.value.replace(/[\s,]+$/, '');
    input.value = text ? `${text}, ` : '';
  });
}
export const codesOf = (input) => input.value.split(/[\s,]+/).filter(Boolean);

/** Take the person to the field that needs them. The mark goes away when they change it. */
export function wrongField(input) {
  input.setAttribute('aria-invalid', 'true');
  const clear = () => input.removeAttribute('aria-invalid');
  input.addEventListener('input', clear, { once: true }); input.addEventListener('change', clear, { once: true });
  input.focus();
}

/** An error that knows its field: thrown while a form is read, shown by its catch. */
export const wrong = (text, input) => Object.assign(new Error(text), { input });

const usable = (x) => !x.disabled && !['checkbox', 'file', 'button'].includes(x.type) && x.getClientRects().length > 0;
/** The next field the person can fill after ``from`` inside ``box``, or null. */
export function nextField(box, from) {
  const all = [...box.querySelectorAll('input, select')].filter((x) => x === from || usable(x));
  return all[all.indexOf(from) + 1] || null;
}
/** Enter in a text field of ``box`` calls ``go(field)``. A field that has its own Enter (a scanner) keeps it. */
export function onEnter(box, go) {
  box.addEventListener('keydown', (ev) => {
    if (ev.key !== 'Enter' || ev.isComposing || ev.defaultPrevented || !ev.target.matches('input') || ev.target.type === 'checkbox') return;
    ev.preventDefault(); go(ev.target);
  });
}

/** Which fields a person has filled and not saved. A field that a save or a redraw has taken off its
 * page no longer counts, so nobody has to report "saved" for a form that is drawn again. */
export function unsavedWork() {
  const touched = new Set();
  const skip = (x) => ['search', 'file'].includes(x.type) || x.closest('[data-no-draft]');
  return {
    watch(node) {
      const note = (ev) => { if (!skip(ev.target)) touched.add(ev.target); };
      node.addEventListener('input', note); node.addEventListener('change', note);
    },
    add: (x) => touched.add(x),
    in: (node) => Boolean(node) && [...touched].some((x) => node.contains(x) && x.value !== ''),
    settle(node) { for (const x of touched) if (node.contains(x)) touched.delete(x); },
    prune(nodes) { for (const x of touched) if (!nodes.some((n) => n.contains(x))) touched.delete(x); },
    clear: () => touched.clear(),
  };
}
