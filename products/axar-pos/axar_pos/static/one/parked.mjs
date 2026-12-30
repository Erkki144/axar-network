// AXAR ONE — till: a counter basket put aside while its guest looks for the wallet.
//
// Nothing is sold, sent or recorded yet, so the list lives on this till only, like the basket itself. A basket leaves the
// screen only after the list was read back; whoever takes one removes it first, so two tabs never sell the same one.
export const MOST_PARKED = 12;
const keyOf = (registerId) => `axar.one.parked.v1.${registerId}`;

export function readParked(store, registerId, now, maxAge) {
  let all;
  try { all = JSON.parse(store.getItem(keyOf(registerId)) || '[]'); } catch { return []; }
  return Array.isArray(all) ? all.filter((x) => typeof x?.id === 'string' && x.basket?.v === 1 && x.basket.registerId === registerId
    && typeof x.at === 'number' && now - x.at <= maxAge) : [];
}

function write(store, registerId, all) {
  const raw = JSON.stringify(all);
  store.setItem(keyOf(registerId), raw);
  if (store.getItem(keyOf(registerId)) !== raw) throw new Error('verify failed');
}

/** ``false``: it could not be kept (private mode, full) or the list is full – the basket must stay on the screen. */
export function park(store, registerId, entry, maxAge) {
  const all = readParked(store, registerId, entry.at, maxAge);
  if (all.length >= MOST_PARKED) return false;
  try { write(store, registerId, [...all, entry]); return true; } catch { return false; }
}

/** The basket, or null when it is no longer there (taken in another tab). ``instead`` takes its place in the same write. */
export function take(store, registerId, id, now, maxAge, instead = null) {
  const all = readParked(store, registerId, now, maxAge);
  const found = all.find((x) => x.id === id);
  if (!found) return null;
  try { write(store, registerId, [...all.filter((x) => x !== found), ...(instead ? [instead] : [])]); } catch { return null; }
  return found;
}
