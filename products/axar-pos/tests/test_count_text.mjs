// node --test products/axar-pos/tests/test_count_text.mjs
import assert from 'node:assert/strict';
import test from 'node:test';
import { numberAt, readCount, together, tokens } from '../axar_pos/static/office/count-text.mjs';

let no = 0;
const goods = (name, uom, packs = [], more = {}) => ({ item_id: ++no, name, sku: `K${no}`, uom, packs: packs.map(([n, q], i) => ({ id: i, name: n, qty_micro: q * 1e6 })), barcodes: [], ...more });
const LEMON = goods('Limonaad', 'pcs', [['Kast 6', 6]], { barcodes: ['4740001'] }), FLOUR = goods('Jahu', 'kg', [['Kott 25', 25]]), SALT = goods('Meresool', 'kg');
const MILK2 = goods('Piim 2,5%', 'l'), MILK3 = goods('Piim 3,5%', 'l'), WATER = goods('Mineraalvesi 0,5 l', 'pcs', [['Kast 12', 12], ['Kast 24', 24]]), BREAD = goods('Leib', 'pcs');
const WHOLE = goods('Täisterajahu', 'kg'), EGG = goods('Kanamunad', 'pcs'), PEPPER = goods('Sool ja pipar', 'kg'), SODA = goods('7up', 'pcs');
const ALL = [LEMON, FLOUR, SALT, MILK2, MILK3, WATER, BREAD, WHOLE, EGG, PEPPER, SODA];
const read = (text, lines = ALL) => readCount(text, lines).map((e) => (e.sure ? [e.options[0].line.name, e.options[0].total / 1e6] : [e.said, e.why]));
const num = (text) => { const n = numberAt(tokens(text), 0); return n && [Number(n.micro) / 1e6, n.next]; };

test('numbers in words and digits', () => {
  for (const [text, want] of [['kolm', 3], ['kakskümmend viis', 25], ['üksteist', 11], ['üheksateist', 19], ['sada kakskümmend kolm', 123], ['kakssada viis', 205],
    ['tuhat kakssada', 1200], ['üheksa koma viis', 9.5], ['üks koma null viis', 1.05], ['kolm ja pool', 3.5], ['pool', 0.5], ['poolteist', 1.5], ['9,5', 9.5], ['0.25', 0.25], ['null', 0], ['kümme', 10]]) {
    assert.equal(num(text)?.[0], want, text);
  }
  assert.deepEqual(num('viis kuus'), [5, 1]);                 // two numbers, not 56
  assert.deepEqual(num('kümme viis'), [10, 1]);
  assert.deepEqual(num('kakskümmend viisteist'), [20, 1]);
  assert.equal(num('viisteistkümmend'), null);
  assert.equal(num('jahu'), null);
});

test('one line each, written or dictated without a comma', () => {
  const want = [['Limonaad', 23], ['Jahu', 9.5], ['Meresool', 0]];
  assert.deepEqual(read('limonaad 3 kasti 5, jahu 9,5 kg, meresool 0'), want);
  assert.deepEqual(read('Limonaad 3 kasti 5\nJahu 9,5\nMeresool null'), want);
  assert.deepEqual(read('limonaad kolm kasti viis jahu üheksa koma viis kilo meresool null'), want);
  assert.deepEqual(read('3 kasti ja 5 tükki limonaadi; 9,5kg jahu; meresool otsas'), want);
  assert.deepEqual(read('limonaadi on kaks tükki ja jahu poolteist kotti'), [['Limonaad', 2], ['Jahu', 37.5]]);
  assert.deepEqual(read('jahu 500 g'), [['Jahu', 0.5]]);
  assert.deepEqual(read('4740001 7'), [['Limonaad', 7]]);
});

test('a number in the name is not the amount', () => {
  assert.deepEqual(read('Mineraalvesi 0,5 l 24'), [['Mineraalvesi 0,5 l', 24]]);
  assert.deepEqual(read('mineraalvett 0,5 24'), [['Mineraalvesi 0,5 l', 24]]);
  assert.deepEqual(read('piim 2,5% 4 piim 3,5% 6 liitrit'), [['Piim 2,5%', 4], ['Piim 3,5%', 6]]);
  assert.deepEqual(read('7up 3'), [['7up', 3]]);
  assert.deepEqual(read('piim 2,5', [MILK2]), [['piim 2,5', 'amount']]);
  assert.deepEqual(read('piima 2,5', [MILK2]), [['piima 2,5', 'name']]);
  assert.deepEqual(read('mineraalvesi 0,5 l'), [['mineraalvesi 0,5 l', 'amount']]);
});

test('what is not clear waits for the person', () => {
  assert.deepEqual(read('piima 4'), [['piima 4', 'choose']]);
  assert.deepEqual(readCount('piima 4', ALL)[0].options.map((o) => o.line.name), ['Piim 2,5%', 'Piim 3,5%']);
  assert.deepEqual(readCount('mineraalvesi kaks kasti', ALL)[0].options.map((o) => o.total / 1e6), [24, 48]);
  assert.deepEqual(read('mineraalvesi kaks kasti'), [['mineraalvesi kaks kasti', 'choose']]);   // a case is 12 or 24
  const packed = goods('Piim 1 l', 'pcs');                                       // the unit fits one of them only: still asked
  assert.deepEqual(read('piima 4 liitrit', [MILK2, packed]), [['piima 4 liitrit', 'choose']]);
  assert.deepEqual(read('kana 10'), [['kana 10', 'choose']]);                     // eggs only sound like it
  assert.deepEqual(read('riiul üks jahu 5'), [['riiul üks', 'goods'], ['Jahu', 5]]);
  assert.deepEqual(read('jahu'), [['jahu', 'amount']]);
  assert.deepEqual(read('jahu 3 tükki'), [['jahu 3 tükki', 'unit']]);
  assert.deepEqual(read('leiba 2,5'), [['leiba 2,5', 'half']]);
  assert.deepEqual(read('leib viis kuus'), [['leib viis kuus', 'two']]);
  assert.deepEqual(read('5'), [['5', 'goods']]);
  assert.deepEqual(read(' ,;\n.'), []);
});

test('a whole name goes before a part of another one', () => {
  assert.deepEqual(read('jahu 5'), [['Jahu', 5]]);
  assert.deepEqual(read('täisterajahu 5'), [['Täisterajahu', 5]]);
  assert.deepEqual(read('sool ja pipar 2'), [['Sool ja pipar', 2]]);
});

test('the same goods on two shelves is one sum, and what was said keeps its place in the text', () => {
  const text = 'limonaad 5, jahu 2, limonaad 3'; const got = readCount(text, ALL);
  assert.deepEqual([...together(got.map((e) => e.options[0]))], [[LEMON.item_id, 8e6], [FLOUR.item_id, 2e6]]);
  assert.deepEqual(got.map((e) => text.slice(e.from, e.to)), ['limonaad 5', 'jahu 2', 'limonaad 3']);
});

test('any text ends and never invents an amount', () => {
  const parts = ['jahu', '5', 'kasti', ',', 'ja', 'null', 'koma', '2,5', 'xyz', 'pool', '\n', 'l', 'otsas', '99999999999999', '%', 'piim'];
  let seed = 7; const next = () => (seed = seed * 48271 % 2147483647);
  for (let k = 0; k < 3000; k += 1) {
    const text = Array.from({ length: next() % 9 }, () => parts[next() % parts.length]).join(' ');
    for (const e of readCount(text, ALL)) for (const o of e.options) assert.ok(Number.isSafeInteger(o.total) && o.total >= 0, text);
  }
});
