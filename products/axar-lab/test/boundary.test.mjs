// Boundary: Base44 never becomes part of an AXAR product, and a LAB prototype stays away from money,
// mail and third parties. Both checks are proven to fire on planted violations.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, writeFileSync, mkdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { scan, PRODUCT_RULES, PROTOTYPE_RULES } from '../lab/boundary.mjs';

const products = fileURLToPath(new URL('../..', import.meta.url));
const prototypes = fileURLToPath(new URL('../prototypes', import.meta.url));

test('no AXAR product imports Base44 or calls a Base44 host', () => {
  assert.deepEqual(scan(products, PRODUCT_RULES, { exclude: ['axar-lab'] }), []);
});

test('pulled prototypes use no payments, integrations, connectors, service role or secrets', () => {
  assert.deepEqual(scan(prototypes, PROTOTYPE_RULES), []);
});

test('the checks fire on planted violations (negative control)', () => {
  const dir = mkdtempSync(join(tmpdir(), 'axar-lab-'));
  try {
    mkdirSync(join(dir, 'axar-pos'));
    writeFileSync(join(dir, 'axar-pos', 'a.mjs'), "import { createClient } from '@base44/sdk';\n");
    writeFileSync(join(dir, 'axar-pos', 'b.py'), "URL = 'https://app.base44.com/api'\n");
    writeFileSync(join(dir, 'p.jsx'), 'await base44.payments.checkout(x);\nbase44.asServiceRole.entities.X.list();\n');
    assert.deepEqual(scan(dir, PRODUCT_RULES).map((f) => f.rule).sort(), ['base44-host', 'base44-package']);
    assert.deepEqual(scan(dir, PROTOTYPE_RULES).map((f) => f.rule).sort(), ['payments', 'service-role']);
  } finally { rmSync(dir, { recursive: true, force: true }); }
});
