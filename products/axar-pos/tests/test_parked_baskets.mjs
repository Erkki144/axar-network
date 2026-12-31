import assert from 'node:assert/strict';
import test from 'node:test';
import { MOST_PARKED, park, readParked, take } from '../axar_pos/static/one/parked.mjs';

const HOUR = 3600e3;
const memory = () => { const m = new Map(); return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, String(v)) }; };
const entry = (id, at = 0, registerId = 1) => ({ id, at, basket: { v: 1, registerId, qty: { 5: 1 } } });

test('a basket put aside is there once and leaves with the one who takes it', () => {
  const s = memory();
  assert.equal(park(s, 1, entry('a'), HOUR), true);
  assert.equal(take(s, 1, 'a', 1, HOUR).id, 'a');
  assert.equal(take(s, 1, 'a', 1, HOUR), null);
});
test('tills do not see each other and yesterday is gone', () => {
  const s = memory(); park(s, 1, entry('a'), HOUR);
  assert.deepEqual(readParked(s, 2, 1, HOUR), []);
  assert.equal(readParked(s, 1, HOUR, HOUR).length, 1);
  assert.deepEqual(readParked(s, 1, HOUR + 1, HOUR), []);
});
test('one takes the place of the other in one write', () => {
  const s = memory(); for (let i = 0; i < MOST_PARKED; i += 1) assert.equal(park(s, 1, entry(`x${i}`), HOUR), true);
  assert.equal(park(s, 1, entry('more'), HOUR), false);
  assert.equal(take(s, 1, 'x0', 1, HOUR, entry('now')).id, 'x0');
  assert.deepEqual(readParked(s, 1, 1, HOUR).map((x) => x.id).at(-1), 'now');
});
test('what cannot be kept is said, never lost', () => {
  const full = { getItem: () => null, setItem: () => { throw new Error('QuotaExceeded'); } };
  assert.equal(park(full, 1, entry('a'), HOUR), false);
  const silent = { getItem: () => null, setItem: () => {} };
  assert.equal(park(silent, 1, entry('a'), HOUR), false);
  const broken = { getItem: () => '{oops', setItem: () => {} };
  assert.deepEqual(readParked(broken, 1, 0, HOUR), []);
});
