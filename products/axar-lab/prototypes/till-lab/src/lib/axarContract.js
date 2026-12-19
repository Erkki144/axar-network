// AXAR LAB – simulated AXAR contract for UX prototypes (synthetic data only).
// Money is integer cents, prices include VAT. The AXAR core server stays the
// authority: these functions only let a prototype show the same numbers the
// core would, so the UX can be judged. Mirrors axar_pos/money.py semantics.

export const VAT_BP = 2400; // 24 %, basis points

export function fmt(cents) {
  const s = cents < 0 ? '-' : '';
  const a = Math.abs(cents);
  return `${s}${Math.floor(a / 100)},${String(a % 100).padStart(2, '0')} €`;
}

/** VAT contained in a VAT-inclusive amount, half-up to the cent (money.vat_from_gross). */
export function vatFromGross(grossCents, rateBp = VAT_BP) {
  const num = grossCents * rateBp;
  const den = 10000 + rateBp;
  return Math.floor((2 * num + den) / (2 * den));
}

export const lineTotal = (l) => l.qty * l.priceCents;
export const billTotal = (lines) => lines.reduce((s, l) => s + lineTotal(l), 0);

/**
 * Split by quantity: assign[lineId][guest] = qty. Returns per-guest totals,
 * the unassigned remainder and whether the split covers the bill exactly.
 * Invariant: sum(guests) + unassigned === billTotal.
 */
export function splitByQuantity(lines, assign, guests) {
  const per = Object.fromEntries(guests.map((g) => [g, 0]));
  let unassigned = 0;
  for (const l of lines) {
    const a = assign[l.id] || {};
    let used = 0;
    for (const g of guests) {
      const q = a[g] || 0;
      if (q < 0 || !Number.isInteger(q)) throw new Error('quantity must be a whole number ≥ 0');
      per[g] += q * l.priceCents;
      used += q;
    }
    if (used > l.qty) throw new Error(`more than ${l.qty} assigned on ${l.name}`);
    unassigned += (l.qty - used) * l.priceCents;
  }
  return { per, unassigned, complete: unassigned === 0 };
}

/** Cash is rounded to 5 cents (AXAR_POS_CASH_ROUNDING default); card is exact. */
export function cashDue(cents, step = 5) {
  return Math.floor((cents + Math.floor(step / 2)) / step) * step;
}

/**
 * Apply one tender to a remaining amount. Card may not exceed what is due;
 * cash may (change is returned). Returns { paid, change, remaining }.
 */
export function applyTender(remaining, method, amountCents) {
  if (!Number.isInteger(amountCents) || amountCents <= 0) throw new Error('amount must be > 0 cents');
  if (method === 'card') {
    if (amountCents > remaining) throw new Error('card cannot exceed the amount due');
    return { paid: amountCents, change: 0, remaining: remaining - amountCents };
  }
  if (method === 'cash') {
    const due = amountCents >= remaining ? cashDue(remaining) : amountCents;
    const paid = Math.min(amountCents, due);
    const change = Math.max(0, amountCents - due);
    const left = amountCents >= remaining ? 0 : remaining - amountCents;
    return { paid, change, remaining: left, rounding: amountCents >= remaining ? due - remaining : 0 };
  }
  throw new Error(`unknown method ${method}`);
}

/** Low-stock badge is derived from stock, never set by hand. */
export function stockBadge(p) {
  if (p.stock <= 0) return 'out';
  if (p.stock <= p.low) return 'low';
  return null;
}
