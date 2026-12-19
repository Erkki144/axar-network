// AXAR LAB boundary check: Base44 stays a prototyping tool, never a runtime dependency.
//  1) Product code (everything under products/ except axar-lab) must not import a Base44 package or
//     call a Base44 host: an adopted prototype is rewritten onto the AXAR API, not shipped as is.
//  2) Prototype code brought into the LAB must not use Base44 features that touch money, mail or
//     third parties (payments, integrations, connectors, service role), and must not carry secrets.
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';

const CODE = /\.(m?js|cjs|jsx|ts|tsx|py|html|json|toml|ya?ml)$/;
const SKIP_DIRS = new Set(['node_modules', '.git', '.next', 'dist', 'build', '__pycache__', '.venv']);

export const PRODUCT_RULES = [
  { id: 'base44-package', re: /@base44\/|from\s+['"]base44['"]|require\(['"]base44['"]\)/ },
  { id: 'base44-host', re: /\b[a-z0-9-]*\.?base44\.(app|com)\b/i },
];

export const PROTOTYPE_RULES = [
  { id: 'payments', re: /\.payments\./ },
  { id: 'integrations', re: /\.integrations\./ },
  { id: 'connectors', re: /\.connectors\./ },
  { id: 'service-role', re: /asServiceRole/ },
  { id: 'secret-like', re: /(sk_live_|sk_test_|ghp_[A-Za-z0-9]{20}|-----BEGIN [A-Z ]*PRIVATE KEY-----)/ },
];

function* files(dir) {
  for (const name of readdirSync(dir)) {
    if (SKIP_DIRS.has(name)) continue;
    const p = join(dir, name);
    const st = statSync(p);
    if (st.isDirectory()) yield* files(p);
    else if (CODE.test(name) && st.size < 2_000_000) yield p;
  }
}

export function scan(root, rules, { exclude = [] } = {}) {
  const found = [];
  for (const file of files(root)) {
    const rel = relative(root, file).split('\\').join('/');
    if (exclude.some((x) => rel === x || rel.startsWith(`${x}/`))) continue;
    const lines = readFileSync(file, 'utf8').split('\n');
    lines.forEach((line, i) => {
      for (const r of rules) if (r.re.test(line)) found.push({ rule: r.id, file: rel, line: i + 1 });
    });
  }
  return found;
}

// CLI: node lab/boundary.mjs <products-dir> [prototype-dir]
if (import.meta.url === `file://${process.argv[1]}`) {
  const [products, prototype] = process.argv.slice(2);
  const bad = [
    ...(products ? scan(products, PRODUCT_RULES, { exclude: ['axar-lab'] }) : []),
    ...(prototype ? scan(prototype, PROTOTYPE_RULES) : []),
  ];
  for (const b of bad) console.log(`${b.rule}\t${b.file}:${b.line}`);
  console.log(bad.length ? `FAIL ${bad.length}` : 'OK');
  process.exit(bad.length ? 1 : 0);
}
