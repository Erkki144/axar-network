// Paper. Every office view prints as a sheet that says whose it is, what it is and from which moment; one document
// (an offer, an order to a supplier, a transfer) prints alone. The look is in office.css (@media print).
import { when } from '../one/dates.mjs';

const make = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
let company = () => '', only = null, head = null, title = '';
const skipped = new Set();
const skip = (node) => { node.classList.add('print-skip'); skipped.add(node); };

/** Only this part of the page on paper. */
export function printPart(node, name = '') {
  only = { node, name };
  window.print();
  // A phone prints after print() has returned: the choice stands until the person does something else.
  const forget = () => { only = null; after(); };
  for (const what of ['pointerdown', 'keydown']) window.addEventListener(what, forget, { capture: true, once: true });
}

/** A document that is not on the screen: what it is, facts, one table, and who signs it. */
export function printSheet({ name, facts = [], heads, rows, signs = [] }) {
  document.querySelector('.paper-sheet')?.remove();
  const sheet = make('article', 'paper-sheet'); sheet.append(make('p', 'offer-company', company()), make('h2', null, name));
  const dl = make('dl', 'paper-facts');
  for (const [k, v] of facts) if (v) dl.append(make('dt', null, k), make('dd', null, v));
  const table = make('table'); const th = make('thead'); const hr = make('tr'); const tb = make('tbody');
  heads.forEach((h, i) => hr.append(make('th', i ? 'num' : null, h))); th.append(hr); table.append(th, tb);
  for (const r of rows) { const tr = make('tr'); r.forEach((c, i) => tr.append(make('td', i ? 'num' : null, c))); tb.append(tr); }
  sheet.append(dl, table);
  if (signs.length) { const row = make('div', 'paper-signs'); for (const s of signs) row.append(make('p', null, s)); sheet.append(row); }
  document.querySelector('.office-main').append(sheet);
  printPart(sheet, name);
}

const entry = 'input:not([type="checkbox"]):not([type="radio"]):not([type="search"]):not([type="file"]), select, textarea';
const ENTRY_FORMS = '.inv-form, .cat-box, .grp-new-item, .grp-tools, .recon-trace, .set-put';
/** What waits to be typed in is not part of the document: an empty form, an empty field, a heading left with nothing. */
function leaveOutForms(root) {
  for (const form of root.querySelectorAll('[id$="-file"]:has(input[type="file"]), .alg-form')) skip(form);
  for (const form of root.querySelectorAll(ENTRY_FORMS)) {
    if (form.querySelector('table, li, .inv-offer')) continue;
    if ([...form.querySelectorAll(entry)].some((x) => x.type !== 'date' && !x.closest('[hidden]') && !x.value.trim())) skip(form);
  }
  for (const field of root.querySelectorAll('label.inv-field, label.line-cell')) {
    const x = field.querySelector(entry); if (x && !x.value.trim() && !field.closest('table')) skip(field);
  }
  const silent = (x) => x.matches('.print-skip, [hidden], button, .q-actions, .muted, details:not([open])');
  for (const h of [...root.querySelectorAll('.section-label, h2, h3')].slice(1)) {
    let at = h.nextElementSibling; const under = [];
    while (at && !at.matches('.section-label, h2, h3')) { under.push(at); at = at.nextElementSibling; }
    if (under.length && under.some((x) => x.classList.contains('print-skip')) && under.every(silent)) { skip(h); under.forEach(skip); }
  }
}

function before(root) {
  after();
  const node = only?.node.isConnected ? only.node : root.querySelector('.paper');
  title = document.title;
  if (node) {
    for (let x = node; x.parentElement && x !== document.body; x = x.parentElement) for (const y of x.parentElement.children) if (y !== x) skip(y);
    document.title = (only?.name || node.dataset.name || title).replace(/[:/\\]/g, '-');
    if (node.matches('.paper, .paper-sheet')) return;
  } else leaveOutForms(root);
  const view = document.querySelector('#office-menu [aria-current] strong')?.textContent.trim() || 'Kontor'; const now = when(new Date().toISOString());
  head = make('div', 'print-head');
  head.append(make('strong', null, company()), make('span', null, view), make('span', null, `Prinditud ${now}`));
  if (!node) {
    // Paper must not pass a part for the whole: a search, a closed group and a "show more" are said on it.
    const rows = [...root.querySelectorAll('table.listed > tbody > tr:not(.list-group)')]; const out = rows.filter((tr) => tr.classList.contains('list-out')).length;
    for (const q of root.querySelectorAll('input[type="search"]')) if (q.value.trim() && !q.closest('[hidden]')) head.append(make('b', null, `Otsing: ${q.value.trim()}`));
    if (out) head.append(make('b', null, `Valik: ${rows.length - out} rida ${rows.length}-st`));
    if ([...root.querySelectorAll('button')].some((b) => /^Näita (rohkem|veel)/.test(b.textContent))) head.append(make('b', null, 'Nimekiri ei ole täielik: kõik read ei olnud ekraanil'));
    document.title = `${view} ${now}`.replace(/[:.]/g, '-');             // the name offered for the PDF
  }
  (node || root).before(head);
}
function after() {
  for (const x of skipped) x.classList.remove('print-skip');
  skipped.clear(); head?.remove(); head = null; if (title) document.title = title; title = '';
}

export function setUpPrint({ button, root, me }) {
  company = () => me()?.tenant_name || me()?.tenant_id || '';
  window.addEventListener('beforeprint', () => { if (me()) before(root); });
  window.addEventListener('afterprint', after);
  button.addEventListener('click', () => { only = null; window.print(); });
}
