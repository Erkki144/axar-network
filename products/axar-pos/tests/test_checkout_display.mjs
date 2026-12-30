import test from 'node:test';
import assert from 'node:assert/strict';
import { checkoutAmounts } from '../axar_pos/static/one/checkout-display.mjs';

test('card/transfer order amount is distinct from cash due', () => {
  const x = checkoutAmounts({total_cents:271,vat_cents:52,cash_rounding_cents:-1,cash_due_cents:270}, true);
  assert.equal(x.whole,'2,71 €');
  assert.equal(x.cashDue,'2,70 €');
  assert.equal(x.cashLabel,'Sularahas tasuda');
  assert.equal(x.rounding,'−0,01 €');
  assert.equal(x.miniTotal,'2,71 €');
  assert.equal(x.hideRounding,false);
});
test('upward rounding is shown as a cash-only adjustment', () => {
  const x = checkoutAmounts({total_cents:499,vat_cents:97,cash_rounding_cents:1,cash_due_cents:500}, true);
  assert.equal(x.whole,'4,99 €');
  assert.equal(x.cashDue,'5,00 €');
  assert.equal(x.rounding,'+0,01 €');
});
test('no rounding, no row for it', () => {
  assert.equal(checkoutAmounts({total_cents:500,vat_cents:97,cash_rounding_cents:0,cash_due_cents:500}, true).hideRounding,true);
});
test('part-paid order quote is not presented as a balance', () => {
  const x = checkoutAmounts({total_cents:840,vat_cents:163,cash_rounding_cents:0,cash_due_cents:840},true,true);
  assert.equal(x.whole,'8,40 €');
  assert.equal(x.cashDue,'—');
  assert.equal(x.cashLabel,'Jääk maksevaates');
  assert.equal(x.miniTotal,'Jääk maksevaates');
  assert.equal(x.hideRounding,true);
});
test('empty basket and pending quote never invent an amount', () => {
  assert.equal(checkoutAmounts(null,false).cashDue,'0,00 €');
  assert.equal(checkoutAmounts(null,true).whole,'…');
  assert.equal(checkoutAmounts(null,true).cashDue,'…');
  assert.equal(checkoutAmounts(null,true,true).cashDue,'—');
});
