// F69, F75: a redraw waits until nobody is pressing.
//
// The page is redrawn when something happens elsewhere (an order, a price, stock). If that takes the pressed
// button away, a mouse press is lost without a word. A finger is worse: the browser looks up what is under it
// when it lifts, so the tap lands on whatever moved there, e.g. another table's kitchen ticket.
//
// Every finger, the mouse and the space bar are followed separately: the redraw waits for the last of them.

const CLICK_WAIT_MS = 350;    // a finger's click comes a moment after it lifts, or not at all (it slid away)
const LONGEST_MS = 5000;      // a cloth or a pan on the glass must not keep new orders off the screen

const held = new Map();       // pointer id or 'space' -> { touch, lifted, timer }
let waiting = null;           // promise shared by everyone who waits, while something is held
let done = null;

function drop(key) {
  const h = held.get(key);
  if (!h) return;
  clearTimeout(h.timer);
  held.delete(key);
  if (!held.size && waiting) { const go = done; waiting = null; done = null; go(); }
}
const dropAll = () => { for (const key of [...held.keys()]) drop(key); };

function dropAfter(key, ms) {
  const h = held.get(key);
  if (!h) return;
  clearTimeout(h.timer);
  h.timer = setTimeout(drop, ms, key);
}

function press(key, touch) {
  clearTimeout(held.get(key)?.timer);
  held.set(key, { touch, lifted: false, timer: 0 });
  waiting ||= new Promise((resolve) => { done = resolve; });
  dropAfter(key, LONGEST_MS);
}

function lift(key) {
  const h = held.get(key);
  if (!h) return;
  h.lifted = true;
  dropAfter(key, h.touch ? CLICK_WAIT_MS : 0);   // mouse and space: the click is in this same task
}

document.addEventListener('pointerdown', (ev) => {
  if (ev.button === 0) press(ev.pointerId, ev.pointerType !== 'mouse');
}, true);
document.addEventListener('pointerup', (ev) => lift(ev.pointerId), true);
document.addEventListener('pointercancel', (ev) => drop(ev.pointerId), true);   // it became a scroll: no click follows
document.addEventListener('click', () => {
  for (const [key, h] of held) if (h.lifted) dropAfter(key, 0);                 // after the button has done its work
}, true);
document.addEventListener('keydown', (ev) => {
  if (ev.key === ' ' && !ev.repeat && ev.target.closest?.('button, summary')) press('space', false);
}, true);
document.addEventListener('keyup', (ev) => { if (ev.key === ' ') lift('space'); }, true);
window.addEventListener('blur', dropAll);        // the release may never reach a page that lost the screen
document.addEventListener('visibilitychange', () => { if (document.hidden) dropAll(); });

/** Resolves when nothing is pressed (at once if nothing is). */
export async function pressOver() { while (waiting) await waiting; }

const queued = new Set();

/** Draw now, or once when the press ends. ``draw`` reads the current state itself, so asking twice draws once. */
export function whenReleased(draw) {
  if (!waiting) { draw(); return; }
  if (queued.has(draw)) return;
  queued.add(draw);
  pressOver().then(() => { queued.delete(draw); draw(); });
}
