// F86: on a slow connection people press again. Until the first press has finished its work, the next
// one does nothing. Every listener that writes is attached here (tests/test_office_presses.py).

export function press(node, type, work) {
  let busy = false;
  node.addEventListener(type, async (ev) => {
    if (type === 'submit') ev.preventDefault();
    if (busy) return;
    busy = true;
    const shown = ev.submitter || node;
    shown.setAttribute('aria-busy', 'true');
    try { await work(ev); } finally { busy = false; shown.removeAttribute('aria-busy'); }
  });
}
