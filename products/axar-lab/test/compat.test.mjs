// Compatibility: the REAL @base44/sdk, used exactly as the menu-lab prototype uses it, runs against
// the local synthetic stand-in. Nothing leaves 127.0.0.1 and AXAR ledgers stay read-only.
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import net from 'node:net';
import { fileURLToPath } from 'node:url';
import { createClient } from '@base44/sdk';
import { startFakeBase44 } from '../lab/fake-base44.mjs';

const fixture = fileURLToPath(new URL('../fixtures/synthetic.json', import.meta.url));
const hosts = [];
const realConnect = net.Socket.prototype.connect;
let lab; let b44;
const items = (r) => (Array.isArray(r) ? r : r?.items || []);

before(async () => {
  net.Socket.prototype.connect = function (...args) {      // record every outgoing connection
    const a = Array.isArray(args[0]) ? args[0] : args;          // Node passes [options, cb] internally
    const o = typeof a[0] === 'object' && a[0] !== null ? a[0] : { port: a[0], host: a[1] };
    hosts.push(o.host || (o.path ? `unix:${o.path}` : 'unknown'));
    return realConnect.apply(this, args);
  };
  lab = await startFakeBase44({ fixture });
  b44 = createClient({ appId: lab.appId, serverUrl: lab.url, token: lab.token });
});

after(async () => { net.Socket.prototype.connect = realConnect; await lab.close(); });

test('the prototype reads its menus and products the way MenuLab.jsx does', async () => {
  const groups = items(await b44.entities.MenuGroup.list('sort'));
  const products = items(await b44.entities.MenuProduct.list('name'));
  assert.deepEqual(groups.map((g) => g.name), ['Kohvid', 'Küpsetised', 'Hommikusöök']);
  assert.deepEqual(products.map((p) => p.name), ['Cappuccino (näidis)', 'Kaneelisai (näidis)']);
});

test('one product card in several menus: ticking a menu updates the same record, no copy', async () => {
  const before = items(await b44.entities.MenuProduct.list()).length;
  await b44.entities.MenuProduct.update('p2', { menu_groups: ['Küpsetised', 'Hommikusöök'] });
  const inBreakfast = await b44.entities.MenuProduct.filter({ menu_groups: 'Hommikusöök' });
  assert.deepEqual(items(inBreakfast).map((p) => p.id).sort(), ['p1', 'p2']);
  assert.equal(items(await b44.entities.MenuProduct.list()).length, before);
});

test('AXAR ledgers are read-only in the LAB: writing stock or a sale is refused', async () => {
  assert.equal(items(await b44.entities.StockLevel.list()).length, 2);
  await assert.rejects(b44.entities.StockLevel.update('s1', { qty: 999 }), (e) => e.status === 403);
  await assert.rejects(b44.entities.Sale.create({ menu_item_id: 'p1', qty: 1 }), (e) => e.status === 403);
  assert.equal(lab.store.StockLevel.find((s) => s.id === 's1').qty, 12.5);
  assert.equal(lab.store.Sale.length, 1);
});

test('an entity the fixture does not have is not invented', async () => {
  await assert.rejects(b44.entities.Customer.list(), (e) => e.status === 404);
});

test('a client without the LAB token gets nothing', async () => {
  const anon = createClient({ appId: lab.appId, serverUrl: lab.url });
  await assert.rejects(anon.entities.MenuGroup.list(), (e) => e.status === 401);
});

test('every connection stayed on 127.0.0.1 (no Base44 cloud, no telemetry)', () => {
  assert.ok(hosts.length > 0, 'no request was made at all');
  assert.deepEqual([...new Set(hosts)], ['127.0.0.1']);
  assert.ok(lab.log.every((r) => r.path.startsWith(`/api/apps/${lab.appId}/entities/`)));
});
