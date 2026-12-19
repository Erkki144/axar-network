import test from 'node:test';
import assert from 'node:assert/strict';
import { fmt, vatFromGross, billTotal, splitByQuantity, applyTender, cashDue, stockBadge }
  from '../prototypes/till-lab/src/lib/axarContract.js';

const lines = [
  { id: 'a', name: 'Cappuccino', qty: 3, priceCents: 350 },
  { id: 'b', name: 'Kaneelisai', qty: 1, priceCents: 290 },
];

test('formats cents Estonian style', () => {
  assert.equal(fmt(1240), '12,40 €'); assert.equal(fmt(5), '0,05 €'); assert.equal(fmt(-290), '-2,90 €');
});

test('VAT is contained in the gross price (24 %, half-up), not added on top', () => {
  assert.equal(vatFromGross(1240), 240);   // 12.40 * 24/124 = 2.40
  assert.equal(vatFromGross(350), 68);     // 67.74 -> 68
  assert.equal(vatFromGross(100), 19);     // 19.35 -> 19
});

test('split by quantity always adds up to the bill, to the cent', () => {
  const s = splitByQuantity(lines, { a: { 1: 2, 2: 1 }, b: { 2: 1 } }, [1, 2]);
  assert.deepEqual(s.per, { 1: 700, 2: 640 });
  assert.equal(s.unassigned, 0); assert.equal(s.complete, true);
  assert.equal(s.per[1] + s.per[2] + s.unassigned, billTotal(lines));
});

test('a partial split reports the remainder; over-assignment is refused', () => {
  const s = splitByQuantity(lines, { a: { 1: 1 } }, [1, 2]);
  assert.equal(s.unassigned, 2 * 350 + 290); assert.equal(s.complete, false);
  assert.throws(() => splitByQuantity(lines, { b: { 1: 1, 2: 1 } }, [1, 2]), /more than 1/);
  assert.throws(() => splitByQuantity(lines, { a: { 1: 0.5 } }, [1]), /whole number/);
});

test('card is exact and cannot overpay; cash rounds to 5 cents and gives change', () => {
  assert.deepEqual(applyTender(1040, 'card', 1040), { paid: 1040, change: 0, remaining: 0 });
  assert.throws(() => applyTender(1040, 'card', 1100), /cannot exceed/);
  assert.equal(cashDue(1042), 1040); assert.equal(cashDue(1043), 1045);
  const c = applyTender(1043, 'cash', 2000);
  assert.equal(c.paid, 1045); assert.equal(c.change, 955); assert.equal(c.remaining, 0); assert.equal(c.rounding, 2);
  assert.deepEqual(applyTender(1040, 'cash', 500), { paid: 500, change: 0, remaining: 540, rounding: 0 });
  assert.throws(() => applyTender(100, 'card', 0), /> 0/);
});

test('low / out badge comes from stock, not from a hand-set field', () => {
  assert.equal(stockBadge({ stock: 0, low: 3 }), 'out');
  assert.equal(stockBadge({ stock: 2, low: 3 }), 'low');
  assert.equal(stockBadge({ stock: 9, low: 3 }), null);
});
