// Display only. The server owns the order quote and the authoritative bill balance.
import { formatEuro } from './format.mjs';

/** A cart quote describes the entire order, not the balance of a part-paid bill.
 * Do not present its cash-rounded total (or rounding) as the current balance.
 * The existing payment dialog fetches that balance from the bill API. */
export function checkoutAmounts(quote, hasItems, partlyPaid = false) {
  const unknown = hasItems ? '…' : formatEuro(0);
  const whole = quote ? formatEuro(quote.total_cents) : unknown;
  const vat = quote ? formatEuro(quote.vat_cents) : unknown;
  const rounding = quote ? quote.cash_rounding_cents : 0;
  return {
    whole, vat,
    rounding: `${rounding > 0 ? '+' : ''}${formatEuro(rounding)}`,
    cashLabel: partlyPaid ? 'Jääk maksevaates' : 'Sularahas tasuda',
    cashDue: partlyPaid ? '—' : quote ? formatEuro(quote.cash_due_cents) : unknown,
    hideRounding: partlyPaid || !rounding,      // a row that says 0,00 € only takes the place of the order
    miniTotal: partlyPaid ? 'Jääk maksevaates' : quote ? whole : '…',
  };
}
