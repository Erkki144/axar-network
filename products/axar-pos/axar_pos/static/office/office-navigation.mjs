// AXAR ONE — the one menu of the office: every view, its Estonian name and its group (#415, owner 30.12).
//
// Keys are stable and are not permissions: the caller passes only the views this person has. ``inventory:…`` are the
// views of the stock. Old names stay as search words, so nobody has to learn where a thing went.
const sections = [
  ['', '', '', [['today', 'Ülevaade', 'Täna; Avaleht', 'chart']]],
  ['', '', '', [['intelligence', 'AI-assistent', 'AI abiline', 'spark']]],
  ['Müük ja finantsid', 'coins', 'Müük ja raha', [
    ['sales', 'Müügiaruanded', 'Müük'],
    ['invoices', 'Müügiarved', 'Arved'],
    ['open-bills', 'Avatud arved', 'Maksmata arved; Avatud lauad'],
    ['receivables', 'Ülekandearved ja laekumised', 'Ülekanded; Ülekandega arved; Laekumised'],
    ['shifts', 'Kassavahetused', 'Vahetused'],
    ['month', 'Raamatupidaja kuu', 'Kuu kokkuvõte; Käibemaks'],
    ['losses', 'Müügikaod', 'Kaod; Tagastused ja kaod'],
  ]],
  ['Catering', 'cloche', 'Peoteenindus', [
    ['catering', 'Sündmused ja kalkulatsioonid', 'Menüümeister; Peoteenindus; Menüü kalkulatsioon; Pakkumised'],
  ]],
  ['Tooted ja retseptid', 'dish', 'Tooted; Tooted ja menüüd; Köök', [
    ['catalog', 'Tooted ja hinnad', 'Tooted; Hinnakiri'],
    ['inventory:recipes', 'Retseptid', 'Roakaart; Koostis'],
    ['combos', 'Komplektid', 'Päevapakkumised; Kombod'],
    ['discounts', 'Soodustused', 'Allahindlused; Kampaaniad'],
    ['margins', 'Toorainekulu ja müügikate', 'Toorainekulu; Marginaal'],
    ['menu', 'Kassamenüü', 'Kassa menüü'],
    ['labels', 'Hinnasildid', 'Sildid'],
    ['inventory:allergens', 'Allergeenid', ''],
  ]],
  ['Ladu', 'box', 'Riiul; Ost; Nimekirjad', [
    ['inventory:stock', 'Laoseis', 'Jääk'],
    ['inventory:counts', 'Inventuur', 'Loendus'],
    ['inventory:invoices', 'Ostuarved', 'Saateleht; Vastuvõtt'],
    ['inventory:production', 'Tootmine', 'Pooltooted'],
    ['inventory:transfers', 'Liikumised', 'Ladude vahel'],
    ['inventory:writeoffs', 'Mahakandmine', 'Praak'],
    ['inventory:items', 'Kaubad', 'Laokaubad'],
    ['inventory:warehouses', 'Laod', 'Ladu'],
  ]],
  ['Personal', 'people', 'Inimesed', [
    ['staff', 'Töötajad', 'Töötajakaart'],
    ['team-board', 'Meeskond ja graafikud', 'Meeskond; Töögraafik'],
    ['people-costs', 'Tööaeg ja töötasu', 'Töö ja kulud; Palgatingimused; Palgaarvestus'],
  ]],
  ['Toiduohutus', 'shield', '', [
    ['safe', 'Enesekontroll', 'HACCP; Toiduohutus'],
  ]],
  ['Müügikohad ja seadmed', 'shop', 'Kohad ja seadmed', [
    ['places', 'Müügikohad ja kassad', 'Kohad ja kassad; Asukohad'],
    ['tables', 'Saaliplaan ja lauad', 'Lauad; Saalikaart'],
    ['kitchens', 'Köögid', 'Köök'],
    ['devices', 'Seadmed', 'Seadmed ja kassad'],
  ]],
  ['Süsteem ja seadistused', 'gear', 'Kontroll ja seaded', [
    ['settings', 'Kassaseaded', 'Kassa seaded'],
    ['recon', 'Registrite kontroll', 'Kooskõla; Registrite kooskõla'],
    ['quarantine', 'Sünkroonimise erandid', 'Võrguühenduseta kirjed; Offline; Karantiin'],
    ['log', 'Tegevuslogi', 'Tegevuste logi; Audit'],
  ]],
];

/** [group, icon, [[key, label], …]] — a view without a group stands in the menu by itself. */
export const MENU = Object.freeze(sections.map(([group, icon, , views]) =>
  Object.freeze([group, icon || views[0][3], Object.freeze(views.map(([key, label]) => Object.freeze([key, label])))])));
const STOCK = 'inventory:';
const entries = sections.flatMap(([group, , , views]) => views.map(([key, label, old]) => ({ key, label, old, group })));
/** The views of the office itself; those of the stock are drawn by inventory.mjs. */
export const OFFICE_VIEWS = Object.freeze(entries.filter((v) => !v.key.startsWith(STOCK)).map((v) => Object.freeze([v.key, v.label])));
export const STOCK_VIEWS = Object.freeze(entries.filter((v) => v.key.startsWith(STOCK)).map((v) => Object.freeze([v.key.slice(STOCK.length), v.label])));
const known = new Map(entries.map((v) => [v.key, v]));
const groupWords = new Map(sections.map(([group, , old]) => [group, old]));

export function officeLabel(key) {
  if (!known.has(key)) throw new Error('Unknown Office view: ' + key);
  return known.get(key).label;
}
export const officeGroup = (key) => known.get(key)?.group || '';

export function matchesOfficeView(view, query, extraWords = '') {
  // Search only accepts a descriptor already made visible by its role filter.
  const norm = (s) => String(s ?? '').normalize('NFC').trim().toLocaleLowerCase('et-EE');
  const q = norm(query);
  if (!q) return false;
  return [view.label, view.group, known.get(view.key)?.old, groupWords.get(view.group)].some((s) => norm(s).includes(q))
    || ` ${norm(extraWords)}`.includes(` ${q}`);              // free words from their beginning: „kes“ is not „keskus“
}
