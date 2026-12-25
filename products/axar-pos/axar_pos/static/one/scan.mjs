// F80: a barcode scanner is a keyboard that types a code and presses Enter.
//
// Nobody has to choose a field first: a code typed while no text field is in use is caught here. Its Enter must
// never reach the page: it would press the button in use, i.e. add the product tapped last once more, or pay.
// In a text field the keys belong to that field (the product search knows the codes itself).

const GAP_MS = 100;           // a scanner sends the next key within a few tens of ms; a person does not

const NOT_TEXT = ['button', 'checkbox', 'radio', 'submit', 'reset'];
const typesText = (n) => n instanceof HTMLTextAreaElement || n instanceof HTMLSelectElement || n?.isContentEditable
  || (n instanceof HTMLInputElement && !NOT_TEXT.includes(n.type));

/** Calls ``found(code)`` for every code that ends in Enter. */
export function listenForScans(found) {
  let code = ''; let last = 0;
  document.addEventListener('keydown', (ev) => {
    if (ev.repeat || ev.isComposing || ev.ctrlKey || ev.altKey || ev.metaKey || typesText(ev.target)) { code = ''; return; }
    const quick = code !== '' && ev.timeStamp - last <= GAP_MS;    // when the key was pressed, also if the page was busy
    if (ev.key.length === 1) {
      code = quick ? code + ev.key : ev.key;
      last = ev.timeStamp;
    } else if (ev.key === 'Enter') {
      const whole = code; code = '';
      if (!quick) return;
      ev.preventDefault(); ev.stopPropagation();
      found(whole);
    }
  }, true);
}
