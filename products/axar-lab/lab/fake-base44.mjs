// AXAR LAB — a local stand-in for the Base44 entities API, so a Base44 prototype runs and is tested
// without the Base44 cloud, without real data and without any AXAR backend.
//
// Rules this server enforces (they are the LAB boundary, not convenience):
//  - only 127.0.0.1; only the synthetic fixture; nothing is written to disk;
//  - entities AXAR owns as money or stock ledgers (StockLevel, Sale) are READ-ONLY here: a prototype
//    may show them, never change them. Money and stock rules live in AXAR, not in a UI prototype;
//  - an entity that is not in the fixture is 404, so a prototype cannot invent new data silently.
import http from 'node:http';
import { readFileSync } from 'node:fs';

export const LEDGER_ENTITIES = new Set(['StockLevel', 'Sale']);

function loadFixture(path) {
  const raw = JSON.parse(readFileSync(path, 'utf8'));
  const store = {};
  for (const [name, rows] of Object.entries(raw)) if (!name.startsWith('_')) store[name] = rows.map((r) => ({ ...r }));
  return store;
}

function sortRows(rows, sort) {
  if (!sort) return rows;
  const desc = sort.startsWith('-'); const key = desc ? sort.slice(1) : sort;
  return [...rows].sort((a, b) => (a[key] > b[key] ? 1 : a[key] < b[key] ? -1 : 0) * (desc ? -1 : 1));
}

function matches(row, q) {
  return Object.entries(q).every(([k, v]) => (Array.isArray(row[k]) ? row[k].includes(v) : row[k] === v));
}

export async function startFakeBase44({ fixture, appId = 'axar-lab', token = 'lab-only' } = {}) {
  const store = loadFixture(fixture);
  const log = [];
  let seq = 0;
  const server = http.createServer((req, res) => {
    let body = '';
    req.on('data', (c) => { body += c; });
    req.on('end', () => {
      const url = new URL(req.url, 'http://lab');
      log.push({ method: req.method, path: url.pathname, query: url.search });
      const send = (status, data) => { res.writeHead(status, { 'content-type': 'application/json' }); res.end(JSON.stringify(data)); };
      if (req.headers.authorization !== `Bearer ${token}`) return send(401, { message: 'LAB token required' });
      const m = url.pathname.match(/^\/api\/apps\/([^/]+)\/entities\/([A-Za-z]+)(?:\/([^/]+))?$/);
      if (!m || m[1] !== appId) return send(404, { message: 'not part of the LAB API' });
      const [, , entity, id] = m;
      const rows = store[entity];
      if (!rows) return send(404, { message: `entity ${entity} is not in the synthetic fixture` });
      if (req.method !== 'GET' && LEDGER_ENTITIES.has(entity)) {
        return send(403, { message: `${entity} is an AXAR ledger: read-only in the LAB` });
      }
      let data = {};
      try { data = body ? JSON.parse(body) : {}; } catch { return send(400, { message: 'invalid JSON' }); }
      if (req.method === 'GET' && id) {
        const row = rows.find((r) => r.id === id);
        return row ? send(200, row) : send(404, { message: 'not found' });
      }
      if (req.method === 'GET') {
        const q = url.searchParams.get('q');
        let out = q ? rows.filter((r) => matches(r, JSON.parse(q))) : rows;
        out = sortRows(out, url.searchParams.get('sort'));
        const limit = Number(url.searchParams.get('limit')) || out.length;
        return send(200, out.slice(0, limit));
      }
      if (req.method === 'POST' && !id) {
        const row = { ...data, id: `lab-${entity.toLowerCase()}-${++seq}` };
        rows.push(row);
        return send(200, row);
      }
      if (req.method === 'PUT' && id) {
        const row = rows.find((r) => r.id === id);
        if (!row) return send(404, { message: 'not found' });
        Object.assign(row, data, { id });
        return send(200, row);
      }
      if (req.method === 'DELETE' && id) {
        const i = rows.findIndex((r) => r.id === id);
        if (i < 0) return send(404, { message: 'not found' });
        rows.splice(i, 1);
        return send(200, { id });
      }
      return send(405, { message: 'not supported in the LAB' });
    });
  });
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  const { port } = server.address();
  return { url: `http://127.0.0.1:${port}`, appId, token, log, store, close: () => new Promise((r) => server.close(r)) };
}
