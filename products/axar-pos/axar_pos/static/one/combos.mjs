// AXAR ONE — till: a combo is ordinary lines that carry the same ``combo.no``. They go together: one quantity, one card,
// one bill. The server says what each part gives up of its price; nothing here counts money.

/** The lines of one combo of a basket or bill. */
export const partsOf = (lines, no) => lines.filter((ln) => ln.combo?.no === no);

/** A number that no combo of these lines has. */
export const nextNo = (lines) => 1 + Math.max(0, ...lines.map((ln) => ln.combo?.no || 0));

const inOrder = (ids) => [...ids].sort((a, b) => a - b).join(',');

/** One product for each part, whatever the order they are named in. */
export function fits(combo, ids) {
  const parts = combo.parts.map((p) => p.products).sort((a, b) => a.length - b.length);
  const seat = (at, left) => at === parts.length || left.some((id, i) => parts[at].includes(id) && seat(at + 1, left.filter((_, k) => k !== i)));
  return parts.length === ids.length && seat(0, ids);
}

/** The combo already here that the same press adds to: the same parts, none of them with a note or an extra. */
export function plainCombo(lines, id, ids) {
  const nos = new Set(lines.filter((ln) => ln.combo?.id === id).map((ln) => ln.combo.no));
  for (const no of nos) {
    const mine = partsOf(lines, no);
    if (mine.every((ln) => !ln.note && !ln.extras?.length) && inOrder(mine.map((ln) => ln.product_id)) === inOrder(ids)) return mine;
  }
  return null;
}

/** The choices that can be sold now, part by part; ``out``: a part has none, so the combo is not sold. */
export function choices(combo, product) {
  const parts = combo.parts.map((p) => ({ name: p.name, products: p.products.map(product).filter(Boolean) }));
  return { parts, out: !combo.offered || parts.some((p) => !p.products.some((x) => !x.sold_out)) };
}

/** Units that split and move: a combo is one row of all its lines. */
export function rowsOf(lines) {
  const rows = [], seen = new Map();
  for (const ln of lines) {
    if (!ln.combo) { rows.push({ lines: [ln], quantity: ln.quantity }); continue; }
    if (!seen.has(ln.combo.no)) { const row = { combo: ln.combo, lines: [], quantity: ln.quantity }; seen.set(ln.combo.no, row); rows.push(row); }
    seen.get(ln.combo.no).lines.push(ln);
  }
  return rows;
}
