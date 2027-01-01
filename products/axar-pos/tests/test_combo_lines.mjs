// node --test products/axar-pos/tests/test_combo_lines.mjs
import assert from 'node:assert/strict';
import test from 'node:test';
import { choices, fits, nextNo, plainCombo, rowsOf } from '../axar_pos/static/one/combos.mjs';

const combo = (...parts) => ({ id: 7, name: 'X', offered: true, parts: parts.map((products) => ({ name: '', products })) });
const line = (product_id, no, more = {}) => ({ product_id, quantity: 1, combo: no ? { id: 7, no, name: 'X' } : null, ...more });

test('one product for each part in any order, and no product for two parts', () => {
  const x = combo([1, 2], [2]);
  assert.ok(fits(x, [1, 2]) && fits(x, [2, 1]) && fits(x, [2, 2]));
  for (const ids of [[1, 1], [1], [2, 2, 2], [2, 3], []]) assert.equal(fits(x, ids), false, String(ids));
  assert.ok(fits(combo([1], [1], [2]), [1, 2, 1]));
});
test('the same press adds to the plain combo only', () => {
  const lines = [line(1), line(1, 1, { note: 'ilma' }), line(2, 1), line(2, 2), line(1, 2)];
  assert.equal(plainCombo(lines, 7, [1, 2])[0].combo.no, 2);
  assert.equal(plainCombo(lines, 7, [1, 3]), null);
  assert.equal(plainCombo(lines, 8, [1, 2]), null);
  assert.equal(plainCombo([line(1, 1, { extras: [5] }), line(2, 1)], 7, [1, 2]), null);
  assert.equal(nextNo(lines), 3); assert.equal(nextNo([]), 1); assert.equal(nextNo([line(1)]), 1);
});
test('a combo is one row that moves with all its lines', () => {
  const rows = rowsOf([line(1), line(1, 1, { quantity: 3 }), line(4), line(2, 1, { quantity: 3 })]);
  assert.deepEqual(rows.map((r) => [r.lines.map((x) => x.product_id), r.quantity]), [[[1], 1], [[1, 2], 3], [[4], 1]]);
});
test('sold out only when a part has nothing left', () => {
  const goods = { 1: { id: 1 }, 2: { id: 2, sold_out: true }, 3: { id: 3, sold_out: true } };
  assert.equal(choices(combo([1, 2], [1]), (id) => goods[id]).out, false);
  assert.equal(choices(combo([1], [2, 3]), (id) => goods[id]).out, true);
  assert.equal(choices(combo([1], [9]), (id) => goods[id]).out, true);
  assert.equal(choices({ ...combo([1], [1]), offered: false }, (id) => goods[id]).out, true);
});
