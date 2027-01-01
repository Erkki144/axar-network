// F80: a barcode scanner is a keyboard that types a code and presses Enter.
//
// Nobody has to choose a field first: a code typed while no text field is in use is caught here. Its Enter must
// never reach the page: it would press the button in use, i.e. add the product tapped last once more, or pay.
// In a text field the keys belong to that field (the product search knows the codes itself).
//
// F84: a sum of money is the exception. A code there would become the cash received, the counted cash or a price, so
// once its Enter shows that it was a scan, every sum in the window is put back as it was before the first key.

const GAP_MS = 100;           // a scanner sends the next key within a few tens of ms; a person does not
const TYPIST_GAP_MS = 50;     // in a sum a person types too, some of them quickly: a short code must come faster
const LONGER_THAN_A_SUM = 8;  // nobody types this many characters as a sum
const SHORTEST_CODE = 3;

const NOT_TEXT = ['button', 'checkbox', 'radio', 'submit', 'reset'];
const typesText = (n) => n instanceof HTMLTextAreaElement || n instanceof HTMLSelectElement || n?.isContentEditable
  || (n instanceof HTMLInputElement && !NOT_TEXT.includes(n.type));
const isSum = (n) => n instanceof HTMLInputElement && (n.inputMode === 'decimal' || n.dataset.keys === 'decimal');
const sums = () => [...document.querySelectorAll('input[inputmode="decimal"], input[data-keys="decimal"]')].map((input) => ({ input, value: input.value }));

/** Puts the sums back. The scanned one goes first: a window may work out its other sums from it. */
function putBack(before, scanned) {
  const own = before.filter((x) => x.input === scanned);
  for (const { input, value } of [...own, ...before.filter((x) => x.input !== scanned)]) {
    if (!input.isConnected || input.value === value) continue;
    input.value = value;
    input.dispatchEvent(new Event('input', { bubbles: true }));
  }
}

/** Calls ``found(code)`` for every code that ends in Enter; ``refused(code, input)`` when it was scanned into a sum. */
export function listenForScans(found, refused) {
  let code = ''; let last = 0; let slowest = 0; let field = null; let before = [];
  document.addEventListener('keydown', (ev) => {
    const sum = isSum(ev.target) ? ev.target : null;
    if (ev.repeat || ev.isComposing || ev.ctrlKey || ev.altKey || ev.metaKey || (!sum && typesText(ev.target))) { code = ''; return; }
    const gap = ev.timeStamp - last;                               // when the key was pressed, also if the page was busy
    const quick = code !== '' && gap <= GAP_MS && field === sum;
    if (ev.key.length === 1) {
      if (!quick) { field = sum; before = sum ? sums() : []; }
      slowest = quick ? Math.max(slowest, gap) : 0;
      code = quick ? code + ev.key : ev.key;
      last = ev.timeStamp;
    } else if (ev.key === 'Enter') {
      const whole = code; code = '';
      if (!quick) return;
      const scanned = whole.length >= LONGER_THAN_A_SUM
        || (whole.length >= SHORTEST_CODE && Math.max(slowest, gap) <= TYPIST_GAP_MS);
      if (sum && !scanned) return;                                 // a person typed the sum
      ev.preventDefault(); ev.stopPropagation();
      if (sum) { putBack(before, sum); refused(whole, sum); } else found(whole);
    }
  }, true);
}
