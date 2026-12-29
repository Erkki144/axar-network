// AXAR ONE Office terminology. Stable route IDs are not translations or permissions.
// This registry only names existing views. The caller still filters with offered().
const sections = [
  ['', [
    ['today', 'Ülevaade', 'Täna'],
    ['intelligence', 'AI-assistent', 'AI abiline'],
  ]],
  ['Müük ja finantsid', [
    ['sales', 'Müügiaruanded', 'Müük'],
    ['invoices', 'Müügiarved', 'Arved'],
    ['receivables', 'Ülekandearved ja laekumised', 'Ülekanded; Ülekandega arved; Laekumised'],
    ['shifts', 'Kassavahetused', 'Vahetused'],
    ['losses', 'Müügikaod', 'Kaod; Tagastused ja kaod'],
  ]],
  ['Catering', [
    ['catering', 'Sündmused ja kalkulatsioonid', 'Menüümeister; Peoteenindus; Menüü kalkulatsioon'],
  ]],
  ['Tooted ja menüüd', [
    ['catalog', 'Tooted ja hinnad', 'Tooted; Hinnakiri'],
    ['margins', 'Toorainekulu ja müügikate', 'Toorainekulu; Marginaal'],
    ['menu', 'Kassamenüü', 'Kassa menüü'],
  ]],
  ['Personal', [
    ['staff', 'Töötajad', 'Töötajakaart'],
    ['team-board', 'Meeskond ja graafikud', 'Meeskond; Töögraafik'],
    ['people-costs', 'Tööaeg ja töötasu', 'Töö ja kulud; Palgatingimused; Palgaarvestus'],
  ]],
  ['Toiduohutus', [
    ['safe', 'Enesekontroll', 'HACCP; Toiduohutus'],
  ]],
  ['Müügikohad ja seadmed', [
    ['places', 'Müügikohad ja kassad', 'Kohad ja kassad; Asukohad'],
    ['tables', 'Saaliplaan ja lauad', 'Lauad; Saalikaart'],
    ['kitchens', 'Köögid', 'Köök'],
    ['devices', 'Seadmed', 'Seadmed ja kassad'],
  ]],
  ['Kontroll ja seaded', [
    ['recon', 'Registrite kontroll', 'Kooskõla; Registrite kooskõla'],
    ['quarantine', 'Sünkroonimise erandid', 'Võrguühenduseta kirjed; Offline; Karantiin'],
    ['log', 'Tegevuslogi', 'Tegevuste logi; Audit'],
    ['settings', 'Kassaseaded', 'Kassa seaded'],
  ]],
];

export const OFFICE_GROUPS = Object.freeze(sections.map(([group, entries]) =>
  Object.freeze([group, Object.freeze(entries.map(([id, label]) => Object.freeze([id, label])))])));
const entries = sections.flatMap(([, views]) => views);
const labels = new Map(entries.map(([id, label]) => [id, label]));
const aliases = new Map(entries.map(([id, , old]) => [id, old]));

export function officeLabel(id) {
  if (!labels.has(id)) throw new Error('Unknown Office view: ' + id);
  return labels.get(id);
}

export function matchesOfficeView(view, query, extraAliases = '') {
  // Search only accepts a descriptor already made visible by its role filter.
  const norm = s => String(s ?? '').normalize('NFC').trim().toLocaleLowerCase('et-EE');
  const q = norm(query);
  if (!q) return false;
  return [view.label, view.group, aliases.get(view.key), extraAliases, ...(
    view.group === 'Müük ja finantsid' ? ['Müük ja raha'] :
    view.group === 'Tooted ja menüüd' ? ['Tooted'] :
    view.group === 'Müügikohad ja seadmed' ? ['Kohad ja seadmed'] : []
  )].some(s => norm(s).includes(q));
}
