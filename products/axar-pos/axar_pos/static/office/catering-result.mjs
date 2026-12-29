// What an event menu costs and leaves: the figures first, then the dishes and the goods they take.
import { formatEuro } from '../one/format.mjs';
import { when } from '../one/dates.mjs';

export const SECTIONS = [['welcome', 'Tervitus'], ['starter', 'Eelroad'], ['main', 'Pearoad'], ['side', 'Lisandid'],
  ['dessert', 'Magustoit'], ['drinks', 'Joogid'], ['other', 'Muu']];
export const COSTS = [['labour', 'Tööjõukulu'], ['transport', 'Transport'], ['rental', 'Rent ja inventar'],
  ['packaging', 'Pakendid'], ['other', 'Muud kulud'], ['overhead', 'Üldkulud']];
const NAMED = { ...Object.fromEntries(COSTS), stock_source: 'toote retsept või laoseos', ingredient_cost: 'tooraine omahind',
  inactive_ingredient: 'kasutuseta tooraine' };
const UNITS = { pcs: 'tk', kg: 'kg', l: 'l' };

/** Format approved integer micro-units/basis points without losing a decimal digit. */
export function displayScaledInteger(value, digits) {
  if (!Number.isSafeInteger(value) || !Number.isInteger(digits) || digits < 0 || digits > 6) return '—';
  const n = BigInt(value), abs = n < 0n ? -n : n, scale = 10n ** BigInt(digits);
  const fraction = (abs % scale).toString().padStart(digits, '0').replace(/0+$/, '');
  return (n < 0n ? '−' : '') + (abs / scale).toLocaleString('et-EE') + (fraction ? ',' + fraction : '');
}
const qty = (micro, unit) => `${displayScaledInteger(micro, 6)} ${UNITS[unit] || unit}`;
const percent = (bp) => `${displayScaledInteger(bp, 2)} %`;

/** What is still not known, in words: "tööjõukulu, transport". */
export const missingWords = (missing, priced = true) =>
  [...missing.map((k) => NAMED[k] || k), ...(priced ? [] : ['müügihind'])].map((w) => w.toLowerCase()).join(', ');

export function showResult({ el, stateBox, timezone }, d, target) {
  const top = el('div', 'catering-metric catering-first');
  top.append(el('span', 'muted', 'Hind inimese kohta KM-ga'), el('strong', null, formatEuro(d.gross_per_guest_cents)),
    el('span', 'muted', `${d.guests} külalist · kokku ${formatEuro(d.gross_cents)}`));
  const figures = el('dl', 'catering-figures');
  const share = d.food_cost_bp != null ? percent(d.food_cost_bp) : null;
  for (const [label, value, note] of [['Müük KM-ta', formatEuro(d.net_cents)], ['Käibemaks', formatEuro(d.vat_cents)],
    ['Kaubakulu', formatEuro(d.food_cost_cents), share], ['Kõik kulud', formatEuro(d.total_cost_cents)],
    ['Eeldatav tulemus', formatEuro(d.estimated_result_cents),
      d.margin_out_of_range ? 'väljaspool kuvapiiri' : d.margin_bp == null ? null : percent(d.margin_bp)]]) {
    const row = el('div'); const dd = el('dd', null, value); if (note) dd.append(' ', el('small', 'muted', note));
    row.append(el('dt', null, label), dd); figures.append(row);
  }
  target.replaceChildren(top, figures);
  if (d.missing_costs.length || d.net_cents === null) target.append(stateBox('error',
    `Tulemust ei saa veel arvestada. Puudub: ${missingWords(d.missing_costs, d.net_cents !== null)}.`));
  const short = d.goods.filter((g) => g.shortage_micro);
  const goods = el('div', 'catering-review');
  for (const g of [...short, ...d.goods.filter((x) => !x.shortage_micro)]) {
    const row = el('div', 'catering-review-row');
    row.append(el('strong', null, g.name), el('span', null, `Vaja ${qty(g.required_micro, g.uom)} · laos ${qty(g.on_hand_micro, g.uom)}`),
      el('strong', g.shortage_micro ? 'catering-shortage' : 'catering-enough', g.shortage_micro ? `Puudu ${qty(g.shortage_micro, g.uom)}` : 'Kogus olemas'),
      el('small', 'muted', `Kulu ${formatEuro(g.estimated_cost_cents)}`),
      el('small', 'muted', g.direct_allergen_mark == null ? 'Allergeenid kontrollimata'
        : g.direct_allergen_mark ? `Allergeenid kaubakaardil: ${g.direct_allergen_mark}` : 'Kaubakaardil allergeene märkimata'));
    goods.append(row);
  }
  const menu = el('div', 'catering-review');
  for (const l of d.menu) {
    const row = el('div', 'catering-review-row');
    row.append(el('strong', null, l.name), el('span', null, `${l.quantity} portsjonit · ${formatEuro(l.gross_cents)}`),
      el('small', 'muted', l.price_source === 'manual_estimate' ? 'Käsitsi pakutud hind' : l.price_source === 'none' ? 'Hind puudub' : 'Hinnakirjast'),
      el('small', 'muted', l.source_missing ? 'Retsept või laoseos puudub'
        : [...new Set(l.components.map((c) => (c.recipe_version ? `retsept v${c.recipe_version}` : 'laokaup')))].join(', ')));
    menu.append(row);
  }
  const part = (title, node, open) => { const x = el('details', 'catering-part'); x.open = open; x.append(el('summary', null, title), node); return x; };
  const about = el('div');
  about.append(el('p', 'muted', `Laoseisu ja omahinna arvutamise hetk: ${when(d.priced_at)} (${timezone}).`),
    el('p', 'muted', `Hinnakirja hetk: ${when(d.price_at)} (${timezone}); tulevase päeva korral keskpäev.`),
    el('p', 'muted', 'Hinnang on tehtud arvutamise hetkel fikseeritud laoseisu ja laoväärtuse ning valitud päeva retsepti järgi. Köögi võimsust, kõiki allergeeniseoseid ega teisi sündmusi see ei kontrolli ja kaupa ei reserveeri.'));
  target.append(part(short.length ? `Kaup ja kogused · puudu ${short.length}` : 'Kaup ja kogused', goods, short.length > 0),
    part('Roogade kogused ja hinnad', menu, false), part('Kuidas on arvutatud', about, false));
}
