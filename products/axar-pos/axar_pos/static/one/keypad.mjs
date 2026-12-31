// Number keys on the screen for a till without a keyboard: beside every number asked for in a window.
//
// The window need not know of them. Whenever a window of the till holds a sum, a count or a PIN (``inputmode`` decimal or
// numeric), the keys stand beside it, also in a window made later. They write as a keyboard does: over what is
// selected, else at the cursor. On a phone the system's own number keys come up by themselves, so ours stay away.

const NUMBERS = 'input[inputmode="decimal"], input[inputmode="numeric"], input[data-keys]';
const KEYS = ['1', '2', '3', '4', '5', '6', '7', '8', '9', ',', '0', '⌫'];
const LONGEST = 10;
const NO_KEYBOARD = 'axar.one.touch';

const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text) n.textContent = text; return n; };

/** Somebody who enters the PIN on the screen has no keyboard, whatever the computer says about its screen. */
export function usesScreenKeys(yes) {
  try { if (yes) sessionStorage.setItem(NO_KEYBOARD, '1'); else sessionStorage.removeItem(NO_KEYBOARD); } catch { /* then the screen's own word counts */ }
}
function wanted() {
  if (!matchMedia('(min-width: 641px)').matches) return false;
  try { if (sessionStorage.getItem(NO_KEYBOARD)) return true; } catch { /* below */ }
  return matchMedia('(any-pointer: coarse)').matches;
}

export function write(input, key) {
  let from = input.selectionStart ?? input.value.length, to = input.selectionEnd ?? from;
  if (key === '⌫') {
    if (from === to) from = Math.max(0, from - 1);
    if (from === to) return;
    key = '';
  } else {
    const rest = input.value.slice(0, from) + input.value.slice(to);
    if (key === ',' && /[.,]/.test(rest)) return;
    if (key === ',' && !input.value.slice(0, from)) key = '0,';
    const most = input.maxLength > 0 ? input.maxLength : LONGEST;
    if (rest.length + key.length > most) return;
  }
  input.setRangeText(key, from, to, 'end');
  input.dispatchEvent(new Event('input', { bubbles: true }));
}

/** Keeps the keys in ``box`` for as long as a number is asked for in it. */
export function numberKeys(box) {
  let field = null;                                       // the one being filled
  const open = () => [...box.querySelectorAll(NUMBERS)].filter((n) => !n.disabled && !n.readOnly);
  const target = () => {
    const now = open();
    if (now.includes(document.activeElement)) return document.activeElement;
    return now.includes(field) ? field : now.find((n) => n.dataset.first) || now[0];
  };
  const pad = el('div', 'keypad sum-keys'); pad.setAttribute('role', 'group'); pad.setAttribute('aria-label', 'Numbriklahvid');
  for (const k of KEYS) {
    const b = el('button', 'key', k); b.type = 'button'; b.dataset.key = k;
    if (k === '⌫') b.setAttribute('aria-label', 'Kustuta');
    if (k === ',') b.setAttribute('aria-label', 'Koma');
    b.addEventListener('pointerdown', (ev) => ev.preventDefault());     // the cursor stays in the field
    b.addEventListener('mousedown', (ev) => ev.preventDefault());
    b.addEventListener('click', () => {
      const input = target();
      if (!input) return;
      if (document.activeElement !== input) input.focus();
      write(input, k);
      mark();
    });
    pad.append(b);
  }
  function mark() {
    const now = pad.isConnected ? target() : null;
    for (const n of box.querySelectorAll('.takes-keys')) if (n !== now) n.classList.remove('takes-keys');
    if (!now) return;
    now.classList.add('takes-keys');
    const comma = pad.querySelector('[data-key=","]'), off = now.dataset.keys === 'numeric';
    if (comma.disabled !== off) comma.disabled = off;                    // the same value again would wake the observer for ever
  }
  function look() {
    const there = open();
    if (!there.length || box.querySelector('.keypad:not(.sum-keys), .pin-pad') || !wanted()) { pad.remove(); mark(); return; }
    for (const n of there) if (!n.dataset.keys) { n.dataset.keys = n.inputMode; n.inputMode = 'none'; }    // the system's keys would cover the window
    if (pad.parentNode !== box) box.append(pad);
    mark();
  }
  box.addEventListener('focusin', (ev) => { if (ev.target.matches?.(NUMBERS)) { field = ev.target; mark(); } });
  new MutationObserver(look).observe(box, { childList: true, subtree: true, attributes: true, attributeFilter: ['disabled'] });
}
