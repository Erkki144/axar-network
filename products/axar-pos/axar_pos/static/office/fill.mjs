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
