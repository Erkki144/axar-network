// AXAR ONE — office screens (#60 P0-2): register reconciliation + sale trace,
// POS settings (offline limit, owner decision: set in the settings screen) and
// the review queue of offline till entries. Everything is decided by the
// server; this module only shows answers and sends the manager's choices.
//
// Server mode: these are back-office actions (owner or tenant-wide manager,
// password + TOTP). The office session token lives in memory only and never
// replaces the till's own session.
import { clock as time, today as localDay, when } from '../one/dates.mjs';
import { saveBar } from './save-bar.mjs';
import { centsToInput, formatEuro, parseEuroInput } from '../one/format.mjs';
import { printPart } from './print.mjs';
import { previewMeta, reportView, zMeta } from '../one/closing-report.mjs';
import { createCatalogOffice } from './office-catalog.mjs';
import { createMenuStudio } from './menu-studio.mjs';
import { createStaffOffice } from './office-staff.mjs';
import { createDevicesOffice } from './office-devices.mjs';
import { createKitchensOffice } from './office-kitchens.mjs';
import { createPlacesOffice } from './office-places.mjs';
import { createTablesOffice } from './office-tables.mjs';
import { createReceivablesOffice } from './office-receivables.mjs';
import { createLossesOffice } from './office-losses.mjs';
import { createMonthOffice } from './office-month.mjs';
import { createOpenBillsOffice } from './office-open-bills.mjs';
import { createMarginsOffice } from './office-margins.mjs';
import { createLabelsOffice } from './office-labels.mjs';
import { createDiscountsOffice } from './office-discounts.mjs';
import { createCombosOffice } from './office-combos.mjs';
import { createSalesOffice } from './office-sales.mjs';
import { createTodayOffice } from './office-today.mjs';
import { createSafeOffice } from './office-safe.mjs';
import { createPeopleTeamOffice } from './office-people-team.mjs';
import { createPeopleCostsOffice } from './office-people-costs.mjs';
import { createIntelligenceOffice } from './office-intelligence.mjs';
import { createCateringOffice } from './office-catering.mjs';
import { createInvoicesOffice } from './office-invoices.mjs';
import { createDrafts, enterPresses, wrongField } from './fill.mjs';
import { said } from './office-words.mjs';
import { silentNote } from './silent-tills.mjs';
import { OUTCOME_ET, eventEt } from './log-words.mjs';
import { press } from './once.mjs';
import { OFFICE_VIEWS as TABS, officeGroup, officeLabel } from './office-navigation.mjs';

const STATUS_ET = { ok: 'Korras', warning: 'Ootel', fail: 'VIGA' };
// Names, groups and their order: office-navigation.mjs.
const COMPANY_TABS = ['staff', 'devices', 'settings', 'receivables', 'month'];        // refused to the manager of one place (F117, F127)
// Per-viewer convenience only: the office reopens on the tab last used. Never data.
const TAB_KEY = 'axar.office.tab';
function recalled() {
  try { const t = localStorage.getItem(TAB_KEY); return TABS.some(([k]) => k === t) ? t : 'today'; } catch { return 'today'; }
}
/** Signed out: the next person at this computer starts from the first view. */
export function forgetTab() { try { localStorage.removeItem(TAB_KEY); } catch { /* private mode: nothing was kept */ } }
function remember(tab) { try { localStorage.setItem(TAB_KEY, tab); } catch { /* private mode: fine */ } }
const SAID_ET = { restock: 'kassas „Tagasi lattu“', waste: 'kassas „Maha kanda“' };
const DISCOUNT_ET = { STAFF: 'töötaja', REGULAR: 'püsiklient', COMPLAINT: 'heastamine', PROMO: 'kampaania', OTHER: 'muu' };
const SOLD_AS_ET = { recipe: 'keskuses müüdud retseptitootena', item: 'keskuses müüdud laokaubana' };
const ENTRY_ET = { sale: 'Müük', refund: 'Tagastus', drawer_open: 'Vahetuse avamine', cash_move: 'Sularaha liikumine', drawer_close: 'Vahetuse sulgemine' };
const DRAWER_CASH_ET = { drawer_open: 'algraha', cash_move: 'summa', drawer_close: 'loetud raha' };

export function createOffice({ api, el, stateBox, announce, ApiError, authMode, tenantId, stockPanel, recipePanel, openStock = () => {}, openPurchases = () => {}, me = () => null, rendered = () => {}, at = () => {} }) {
  const st = { tab: recalled(), token: null, report: null, trace: null, busy: false };
  let root = null;
  const drafts = createDrafts(el);

  const opts = (extra = {}) => ({ ...extra, noLock: true,
    headers: { ...(extra.headers || {}), ...(st.token ? { Authorization: `Bearer ${st.token}` } : {}) } });
  const call = (path, extra) => api(path, opts(extra));
  const needsLogin = () => authMode() === 'server' && !st.token;
  const errText = (e) => {
    if (e instanceof ApiError && (e.code === 'mfa_required' || e.status === 401)) { st.token = null; return 'Vajab kontori sisselogimist (parool + TOTP).'; }
    const words = said(e); if (words) return words;
    if (e instanceof ApiError && e.status === 403) return 'Selleks on vaja omanikku või kõigi kohtade juhatajat.';
    return e.message;
  };
  function button(text, cls, id, onClick) {
    const b = el('button', cls, text); b.type = 'button'; if (id) b.id = id; press(b, 'click', onClick); return b;
  }
  function field(label, input) { const w = el('label', 'inv-field'); w.append(el('span', null, label), input); return w; }
  const catalogUi = createCatalogOffice({ wholeCompany: () => me()?.whole_company !== false, call: (...a) => call(...a), stockPanel, el, stateBox, announce, button, field,
    errText: (e) => errText(e), opened: (id) => { if (st.tab === 'catalog') at('catalog', id, labelOf('catalog')); }, openStock: (id) => openStock({ card: id }), openLabels: () => go('labels') });
  const menuUi = createMenuStudio({ call: (...a) => call(...a), el, stateBox, button, field, errText, openProduct: (id) => go('catalog', { product: id }) });
  const staffUi = createStaffOffice({ call: (...a) => call(...a), el, stateBox, announce, button, field,
    errText: (e) => errText(e),canPolicy:()=>!me()?.demo&&me()?.roles?.includes('owner'),
    asOwner: () => Boolean(me()?.demo || me()?.roles?.includes('owner')) });
  const devicesUi = createDevicesOffice({ call: (...a) => call(...a), el, stateBox, announce, button, field,
    errText: (e) => errText(e) });
  const tablesUi = createTablesOffice({ call: (...a) => call(...a), el, stateBox, announce, button, field,
    errText: (e) => errText(e) });
  const placesUi = createPlacesOffice({ call: (...a) => call(...a), el, stateBox, announce, button, field,
    errText: (e) => errText(e), go: (tab) => go(tab) });
  const kitchensUi = createKitchensOffice({ call: (...a) => call(...a), el, stateBox, announce, button, field,
    errText: (e) => errText(e) });
  const receivablesUi = createReceivablesOffice({ call: (...a) => call(...a), el, stateBox, announce, button, field,
    errText: (e) => errText(e), openInvoice: (number) => go('invoices', { receipt: number }) });
  const openBillsUi = createOpenBillsOffice({ call: (...a) => call(...a), el, stateBox, button, field, errText: (e) => errText(e) });
  const lossesUi = createLossesOffice({ call: (...a) => call(...a), el, stateBox, button, field,
    errText: (e) => errText(e), openInvoice: (number) => go('invoices', { receipt: number }) });
  const monthUi = createMonthOffice({ call: (...a) => call(...a), el, stateBox, announce, button, field, errText: (e) => errText(e),
    openPurchases, go: (tab, look) => go(tab, look) });
  const marginsUi = createMarginsOffice({ call: (...a) => call(...a), el, stateBox, announce, button, field,
    errText: (e) => errText(e), openProduct: (id) => go('catalog', { product: id }) });
  const labelsUi = createLabelsOffice({ call: (...a) => call(...a), el, stateBox, button, field, errText: (e) => errText(e), openProduct: (id) => go('catalog', { product: id }) });
  const discountsUi = createDiscountsOffice({ call: (...a) => call(...a), wholeCompany: () => me()?.whole_company !== false, el, stateBox, announce, button, field,
    errText: (e) => errText(e), openProduct: (id) => go('catalog', { product: id }) });
  const combosUi = createCombosOffice({ call: (...a) => call(...a), wholeCompany: () => me()?.whole_company !== false, el, stateBox, announce, button, field,
    mayApprove: () => me()?.whole_company !== false && (me()?.demo || me()?.permissions?.includes('pricing.approve')), errText: (e) => errText(e) });
  const salesUi = createSalesOffice({ call: (...a) => call(...a), el, stateBox, announce, button, field,
    errText: (e) => errText(e), openProduct: (id) => go('catalog', { product: id }),
    openPerson: (id) => go('staff', { row: ['staff', id] }), canOpenPerson: () => can('staff') });
  const teamUi=createPeopleTeamOffice({call:(...a)=>call(...a),el,stateBox,button,field,errText,
    openCosts:(series=null,day=null)=>{st.teamWork=series?{series,day}:null;st.tab='people-costs';remember(st.tab);render(root);},canPlan:()=>me()?.demo||me()?.roles?.includes('owner')});
  const peopleCostsUi = createPeopleCostsOffice({ call: (...a) => call(...a), el, stateBox, button, field, errText: (e) => errText(e),canClock:()=>!me()?.demo&&me()?.roles?.includes('owner'),canContracts:()=>!me()?.demo&&me()?.roles?.includes('owner') });
  const safeUi=createSafeOffice({call:(...a)=>call(...a),el,stateBox,button,field,errText});
  const intelligenceUi = createIntelligenceOffice({call:(...a)=>call(...a),el,stateBox,button,field,errText,signedIn:()=>!needsLogin()});
  const todayUi = createTodayOffice({ call: (...a) => call(...a), el, stateBox, button, openStock, go: (tab, look) => go(tab, look), session: () => st.token,
    canSeePeople: () => me()?.demo === true || me()?.roles?.includes("owner"),
    errText: (e) => errText(e),
    open: (tab, day) => { if (tab === 'shifts') { st.shiftDay = day; st.shift = null; } if (tab === 'intelligence') st.intelligenceTool=day; if (tab === 'people-costs') st.peopleSection=day; st.tab = tab; remember(tab); render(root); } });
  const cateringUi = createCateringOffice({call:(...a)=>call(...a),el,stateBox,button,field,errText,recipePanel,
    ownsPay:()=>me()?.demo===true||Boolean(me()?.roles?.includes('owner')),
    opened:(id,instead)=>{if(st.tab==='catering')at('catering',id,labelOf('catering'),instead);},
    openShares:(day)=>{st.peopleSection='share';st.peopleDay=day;st.tab='people-costs';remember(st.tab);render(root);}});
  const invoicesUi = createInvoicesOffice({ call: (...a) => call(...a), el, stateBox, announce, button, field,
    errText: (e) => errText(e) });

  const can = (tab) => TABS.some((x) => x[0] === tab && offered(x));
  const labelOf = (tab) => TABS.find(([k]) => k === tab)?.[1];
  /** From a number, a name or a row to the view where it is explained or changed. */
  function go(tab, look = {}) { choose(tab, look); render(root); }

  async function render(container) {
    rendered();
    root = container; root.replaceChildren();
    // A view the server would refuse is not offered at all (the server still decides). The menu itself: menu.mjs.
    if (!can(st.tab)) st.tab = 'today';
    at(st.tab, st.tab === 'catalog' ? catalogUi.openId() : st.tab === 'catering' ? cateringUi.openId() : null, labelOf(st.tab));
    const body = el('section', 'inv-body'); body.id = 'office-body'; root.append(body);
    if (needsLogin()) { renderLogin(body); return; }
    const { receipt, row } = st; st.receipt = null; st.row = null;
    if (st.tab === 'today') await todayUi.render(body);
    else if (st.tab === 'recon') renderRecon(body);
    else if (st.tab === 'catering') await cateringUi.render(body);
    else if (st.tab === 'catalog') await catalogUi.render(body);
    else if (st.tab === 'margins') await marginsUi.render(body);
    else if (st.tab === 'labels') await labelsUi.render(body);
    else if (st.tab === 'discounts') await discountsUi.render(body);
    else if (st.tab === 'combos') await combosUi.render(body);
    else if (st.tab === 'menu') await menuUi.render(body);
    else if (st.tab === 'staff') await staffUi.render(body);
    else if (st.tab === 'team-board') await teamUi.render(body);
    else if (st.tab === 'people-costs') {
      const target=st.teamWork, section=st.peopleSection, onDay=st.peopleDay;st.teamWork=null;st.peopleSection=null;st.peopleDay=null;
      if(target)await peopleCostsUi.openWork(body,target.series,target.day);
      else if(section)await peopleCostsUi.openSection(body,section,onDay);else await peopleCostsUi.render(body);
    }
    else if (st.tab === 'safe') await safeUi.render(body);
    else if (st.tab === 'intelligence') { const initial=st.intelligenceTool; st.intelligenceTool=null; await intelligenceUi.render(body,initial); }
    else if (st.tab === 'places') await placesUi.render(body);
    else if (st.tab === 'devices') await devicesUi.render(body);
    else if (st.tab === 'tables') await tablesUi.render(body);
    else if (st.tab === 'kitchens') await kitchensUi.render(body);
    else if (st.tab === 'shifts') await renderShifts(body);
    else if (st.tab === 'sales') await salesUi.render(body);
    else if (st.tab === 'invoices') await (receipt ? invoicesUi.find(body, receipt) : invoicesUi.render(body));
    else if (st.tab === 'receivables') await receivablesUi.render(body);
    else if (st.tab === 'open-bills') await openBillsUi.render(body);
    else if (st.tab === 'month') await monthUi.render(body);
    else if (st.tab === 'losses') await lossesUi.render(body);
    else if (st.tab === 'log') await renderLog(body);
    else if (st.tab === 'settings') await renderSettings(body);
    else await renderQuarantine(body);
    const found = row && [...body.querySelectorAll(`[data-${row[0]}]`)].find((x) => x.dataset[row[0]] === row[1]);
    if (found) { found.scrollIntoView({ block: 'center' }); found.classList.add('found-row'); found.tabIndex = -1; found.focus({ preventScroll: true }); }
  }

  // ------------------------------------------------------------------ login

  function renderLogin(body) {
    body.replaceChildren(el('div', 'section-label', 'Kontori sisselogimine'),
      el('p', 'muted', 'Need toimingud kehtivad kõigis kohtades: vaja on omanikku või kõigi kohtade juhatajat, parooli ja ühekordset koodi.'));
    const login = el('input'); login.id = 'office-login'; login.autocomplete = 'username';
    const pw = el('input'); pw.id = 'office-password'; pw.type = 'password'; pw.autocomplete = 'current-password';
    const totp = el('input'); totp.id = 'office-totp'; totp.inputMode = 'numeric'; totp.maxLength = 6; totp.autocomplete = 'one-time-code';
    const msg = el('div', 'dialog-error'); msg.setAttribute('role', 'alert');
    const go = button('Logi sisse', 'primary-btn', 'office-login-submit', async () => {
      msg.textContent = '';
      try {
        const { data } = await api('/api/v1/auth/login', { method: 'POST', noLock: true, body: {
          tenant_id: tenantId(), login: login.value.trim(), password: pw.value, totp: totp.value.trim() } });
        st.token = data.token; pw.value = ''; totp.value = '';
        render(root);
      } catch (e) { msg.textContent = said(e) || e.message; pw.value = ''; totp.value = ''; }
    });
    const form = el('div', 'inv-form');
    form.append(field('Kasutajanimi', login), field('Parool', pw), field('Kood (TOTP)', totp), go, msg);
    body.append(form);
  }

  // --------------------------------------------------------- reconciliation

  function renderRecon(body) {
    body.replaceChildren();
    const head = el('div', 'inv-head');
    head.append(el('div', 'section-label', officeLabel('recon')),
      button('Kontrolli', 'primary-btn inv-add', 'recon-run', () => runRecon(body)));
    body.append(head, el('p', 'muted', 'Võrdleb kassasahtlit, müüke, makseid, tagastusi, tšekinumbreid, sündmusi, ladu, kööki, arveid ja kassade sünkroonimist. Midagi ei muudeta.'));
    const out = el('div'); out.id = 'recon-out'; body.append(out);
    if (st.report) drawReport(out); else out.append(el('p', 'muted-p', 'Vajuta „Kontrolli“.'));
    body.append(traceBox());
  }

  async function runRecon(body) {
    const out = body.querySelector('#recon-out');
    out.replaceChildren(el('p', 'muted-p', 'Kontrollin…'));
    try { st.report = (await call('/api/v1/admin/reconciliation')).data; drawReport(out); }
    catch (e) { out.replaceChildren(stateBox('error', errText(e))); if (needsLogin()) render(root); }
  }

  function drawReport(out) {
    const r = st.report;
    const verdict = r.ok ? (r.complete ? 'Kõik registrid on kooskõlas.' : 'Kinnitatud registrites vastuolu ei leitud; kontroll on veel pooleli (vt „Ootel“).')
      : 'Registrid ei klapi: vaata punaseid ridu.';
    out.replaceChildren(stateBox(!r.ok ? 'error' : r.complete ? 'ok' : 'unconfirmed', verdict));
    const list = el('ul', 'recon-list'); list.id = 'recon-list';
    for (const c of r.checks) {
      const li = el('li', `recon-row ${c.status}`); li.dataset.check = c.check;
      const top = el('div', 'recon-top');
      top.append(el('span', `recon-badge ${c.status}`, STATUS_ET[c.status]), el('strong', null, c.title),
        el('small', null, `${c.check} · kontrollitud ${c.checked}`));
      li.append(top);
      if (c.check === 'R8.books_export' && c.status !== 'ok') {
        const queued = c.pending.find((x) => Number.isSafeInteger(x.export_rows_not_acknowledged))?.export_rows_not_acknowledged;
        const summary = c.status === 'fail' ? 'Raamatupidamise ekspordikirjed vajavad kontrolli.'
          : queued ? `Raamatupidamise vastuvõtt kinnitamata: ${queued} ${queued === 1 ? 'kirje' : 'kirjet'}.`
            : 'Raamatupidamise eksport on veel ettevalmistamisel.';
        li.append(el('p', 'muted', summary), el('p', 'muted', 'CSV allalaadimine ei kinnita vastuvõttu.'));
      }
      if (c.check === 'R13.offline_sync' && c.pending_count) {
        li.append(el('p', 'muted', 'Kassade kinnitamata kirjed vajavad kontrolli. Tagasilükkamine ei tõenda raha liikumist.'));
        li.append(button('Vaata võrguühenduseta kirjeid', 'secondary-btn', null, () => {
          st.tab = 'quarantine'; remember(st.tab); render(root);
        }));
      }
      if (c.check === 'R10.stock_ledger') {
        const purchase = [...c.problems, ...c.pending].filter((x) => x.purchase_invoice);
        if (purchase.length) {
          const details = el('ul', 'recon-purchase-cost');
          const reasons = {
            source_document: 'Algne saateleht ei ole tõendatud.',
            duplicate_link: 'Saatelehega on seotud mitu ostudokumenti.',
            freight: 'Transpordikulu jaotus ei ole tõendatud.',
            quantity: 'Arve ja saatelehe kogused ei klapi.',
            receipt: 'Saatelehe algsed laokanded ei klapi.',
            warehouse: 'Lao seos ei ole tõendatud.',
            posting_sequence: 'Hinnavahe kannete järjekord ei klapi.',
            movement: 'Hinnavahe laokanded on vastuolus.',
            variance: 'Avatud hinnavahe on vastuolus.',
            cogs_shares: 'Müüdud kauba kulu seosed ei klapi.',
            sum: 'Hinnavahe kogusumma ei klapi.',
            offsetting_rows: 'Vastassuunalised hinnavahed ei klapi.',
            orphan_purchase_adjustment: 'Hinnavahe kandel puudub kehtiv ostuarve.',
          };
          for (const x of purchase) {
            const description = x.reason === 'unresolved_purchase_variance'
              ? `${x.open_count} lahendamata hinnavahe(t) · netosumma ${formatEuro(x.open_cents)}`
              : (reasons[x.reason] || 'Hinnavahe vajab kontrolli.');
            details.append(el('li', null, `Ostuarve ${x.doc_no || x.purchase_invoice}: ${description}`));
          }
          li.append(details);
        }
      }
      const rows = (c.status === 'fail' ? c.problems : c.status === 'warning' ? c.pending : [])
        .filter((x) => c.check !== 'R10.stock_ledger' || !x.purchase_invoice);
      if (rows.length) {
        const n = c.status === 'fail' ? c.problem_count : c.pending_count;
        const det = el('details'); det.append(el('summary', null, `${n} ${c.status === 'fail' ? 'viga' : 'ootel'}`));
        const pre = el('pre', 'recon-detail', rows.map((x) => JSON.stringify(x)).join('\n'));
        det.append(pre); li.append(det);
      }
      list.append(li);
    }
    out.append(list);
    announce(verdict);
  }

  function traceBox() {
    const box = el('div', 'recon-trace');
    const input = el('input'); input.id = 'trace-sale-id'; input.placeholder = 'müügi id';
    const out = el('div'); out.id = 'trace-out';
    const go = button('Jälgi müüki', 'secondary-btn', 'trace-run', async () => {
      out.replaceChildren(el('p', 'muted-p', 'Otsin…'));
      try { drawTrace(out, (await call(`/api/v1/admin/trace/sales/${encodeURIComponent(input.value.trim())}`)).data); }
      catch (e) { out.replaceChildren(stateBox('error', e instanceof ApiError && e.status === 404 ? 'Sellist müüki ei leitud.' : errText(e))); }
    });
    box.append(el('div', 'section-label', 'Müügi teekond läbi registrite'), field('Müük', input), go, out);
    return box;
  }

  function drawTrace(out, t) {
    const s = t.sale;
    const items = [
      `Müük ${s.receipt_label || s.receipt_no} · kassa ${s.register} · ${formatEuro(s.total_cents)} · ${s.payment_method}`,
      t.order ? `Tellimus: ${t.order.status}; köögitšekid: ${t.kitchen_tickets.map((k) => `#${k.ticket_no} ${k.status}`).join(', ') || '—'}` : 'Kiirmüük (tellimuseta)',
      `Maksed: ${t.payments.map((p) => `${p.method} ${formatEuro(p.amount_cents)} ${p.status}`).join(', ') || 'sularaha müügil'}`,
      `Tagastused: ${t.refunds.map((r) => `${r.refund_label || `#${r.refund_no}`} ${formatEuro(r.total_cents)}`).join(', ') || '—'}`,
      `Sündmused: ${t.events.map((e) => `${e.seq} ${e.type}${e.applied_by.length ? ` → ${e.applied_by.map((a) => a.consumer).join(' + ')}` : ''}`).join('; ')}`,
      `Laoliikumised: ${t.stock_movements.length}`,
      `Raamatupidamise järjekord: ${t.accounting_export.map((x) => `${x.event_type} ${x.status}`).join(', ') || '—'}`,
    ];
    const ul = el('ul', 'trace-list'); ul.id = 'trace-list';
    for (const x of items) ul.append(el('li', null, x));
    out.replaceChildren(ul);
  }

  // ------------------------------------------------------------------ shifts
  // What the tills did with cash, viewable afterwards: every drawer session of a
  // day with its close figures, and per session every cash-in / cash-out.

  const MOVE_ET = { in: 'Sisse', out: 'Välja' };
  const REASON_ET = { SAFE_DROP: 'Seifi üleandmine', FLOAT_TOPUP: 'Vahetusraha täiendamine', BANK_DEPOSIT: 'Panka üleandmine',
    CASH_CORRECTION: 'Kassa korrigeerimine', OTHER: 'Muu' };

  /** The shift's figures as label / amount pairs, readable at a glance on a phone too. */
  function figures(d) {
    const dl = el('dl', 'shift-figures');
    const add = (key, label, cents, extra = '') => {
      const w = el('div', 'fig'); w.dataset.fig = key;
      w.append(el('dt', null, label), el('dd', null, `${formatEuro(cents)}${extra}`));
      dl.append(w);
    };
    add('float', 'Algsumma', d.opening_float_cents);
    add('sales', 'Sularahamüük', d.cash_sales_cents, ` (${d.sale_count})`);
    add('refunds', 'Tagastused', d.cash_refunds_cents, ` (${d.refund_count})`);
    add('in', 'Sisse', d.cash_in_cents);
    add('out', 'Välja', d.cash_out_cents);
    add('expected', 'Oodatud', d.expected_cents);
    if (d.status === 'closed') {
      add('counted', 'Loetud', d.counted_cents);
      add('variance', 'Vahe', d.variance_cents);
      dl.lastChild.classList.add(d.variance_cents === 0 ? 'fig-ok' : 'fig-bad');
    }
    return dl;
  }

  async function renderShifts(body) {
    st.shiftDay = st.shiftDay || localDay();
    const day = el('input'); day.type = 'date'; day.id = 'shift-day'; day.value = st.shiftDay;
    day.addEventListener('change', () => { st.shiftDay = day.value; st.shift = null; renderShifts(body); });
    const shift = (n) => () => {
      const d = new Date(`${st.shiftDay}T12:00:00`); d.setDate(d.getDate() + n);
      st.shiftDay = d.toISOString().slice(0, 10); st.shift = null; renderShifts(body);
    };
    const nav = el('div', 'day-nav');
    const prev = button('◀', 'secondary-btn day-step', 'shift-prev', shift(-1)); prev.setAttribute('aria-label', 'Eelmine päev');
    const next = button('▶', 'secondary-btn day-step', 'shift-next', shift(1)); next.setAttribute('aria-label', 'Järgmine päev');
    nav.append(prev, field('Päev', day), next);
    if (st.shiftDay !== localDay()) nav.append(button('Täna', 'secondary-btn', 'shift-today', () => {
      st.shiftDay = localDay(); st.shift = null; renderShifts(body);
    }));
    body.replaceChildren(el('div', 'section-label', 'Kassavahetused'),
      el('p', 'muted', 'Iga kassasahtli avamine ja sulgemine: algsumma, sularahamüük, tagastused, sularaha sisse ja välja, oodatud ja loetud summa ning vahe.'),
      nav);
    let data;
    try { ({ data } = await call(`/api/v1/admin/drawers?business_date=${encodeURIComponent(st.shiftDay)}`)); }
    catch (e) { body.append(stateBox('error', errText(e))); return; }
    body.append(await dayClosing(body));
    if (!data.drawers.length) { body.append(stateBox('none', 'Sel päeval ei avatud ühtegi kassasahtlit.')); return; }
    const list = el('ul', 'recon-list'); list.id = 'shift-list';
    for (const d of data.drawers) {
      const bad = d.status === 'closed' && d.variance_cents !== 0;
      const li = el('li', `recon-row ${d.status === 'open' ? 'warning' : bad ? 'fail' : 'ok'}`); li.dataset.drawer = String(d.id);
      const top = el('div', 'recon-top');
      top.append(el('strong', null, `${d.register.name} · ${d.location.name}`),
        el('small', null, `${d.status === 'open' ? `avatud alates ${time(d.opened_at)}` : `${time(d.opened_at)}–${time(d.closed_at)}`}` +
          ` · avas ${d.opened_by_name}${d.closed_by_name ? `, sulges ${d.closed_by_name}` : ''}`));
      li.append(top, figures(d));
      const open = button(st.shift === d.id ? 'Peida liikumised' : 'Näita liikumisi', 'secondary-btn shift-open', null,
        () => { st.shift = st.shift === d.id ? null : d.id; renderShifts(body); });
      li.append(open, button('Selle kassa arved', 'secondary-btn shift-invoices', null,
        () => go('invoices', { invoices: { from: st.shiftDay, to: st.shiftDay, register: d.register.id } })));
      if (d.stranded) li.append(strandedClose(d, body));
      if (st.shift === d.id) li.append(await shiftDetail(d.id));
      list.append(li);
    }
    body.append(list);
  }

  /** A shift whose till is gone (device revoked): the only one that is closed here. */
  function strandedClose(d, body) {
    const box = el('div', 'inv-form shift-stranded');
    box.append(el('p', 'muted', 'Selle vahetuse kassa on tühistatud ja ei saa seda enam ise sulgeda.'));
    if (st.shiftClose !== d.id) {
      box.append(button('Sulge kassavahetus siin', 'secondary-btn', `shift-close-${d.id}`, () => { st.shiftClose = d.id; renderShifts(body); }));
      return box;
    }
    const counted = el('input'); counted.id = 'shift-close-counted'; counted.inputMode = 'decimal'; counted.autocomplete = 'off';
    const note = el('input'); note.id = 'shift-close-note'; note.maxLength = 300; note.placeholder = 'nt kassa läks katki';
    const msg = el('div', 'dialog-error'); msg.setAttribute('role', 'alert');
    const go = button('Kinnita sulgemine', 'primary-btn', 'shift-close-confirm', async () => {
      const cents = parseEuroInput(counted.value);
      if (!Number.isSafeInteger(cents) || cents < 0) { msg.textContent = 'Sisesta loetud sularaha, nt 52,50.'; counted.focus(); return; }
      if (note.value.trim().length < 5) { msg.textContent = 'Kirjuta põhjus (vähemalt 5 tähte).'; note.focus(); return; }
      go.disabled = true; msg.textContent = '';
      try {
        const { data } = await call(`/api/v1/admin/drawers/${d.id}/close`, { method: 'POST',
          body: { counted_cents: cents, note: note.value.trim() } });
        st.shiftClose = null; announce?.(`Vahetus suletud, vahe ${formatEuro(data.variance_cents)}.`);
        await renderShifts(body);
      } catch (e) { go.disabled = false; msg.textContent = errText(e); }
    });
    box.append(field('Loetud sularaha sahtlis (€)', counted), field('Põhjus', note), msg, go,
      button('Loobu', 'secondary-btn', 'shift-close-cancel', () => { st.shiftClose = null; renderShifts(body); }));
    return box;
  }

  // ------------------------------------------------ day closing (Z report)
  // One Z per place and business day, once every shift is closed. After it no
  // till of that place may open a shift for that day; the figures are frozen.

  async function dayClosing(body) {
    const box = el('section', 'z-section'); box.id = 'z-section';
    box.append(el('div', 'section-label', 'Päeva sulgemine (Z)'));
    let places;
    try {
      const { data: regs } = await call('/api/v1/admin/registers');
      places = [...new Map(regs.map((r) => [r.location.id, r.location])).values()];
    } catch (e) { box.append(stateBox('error', errText(e))); return box; }
    for (const loc of places) {
      const item = el('div', 'z-place recon-row'); item.dataset.location = String(loc.id);
      let p;
      try {
        ({ data: p } = await call(`/api/v1/admin/day-closures/preview?location_id=${loc.id}&business_date=${encodeURIComponent(st.shiftDay)}`));
      } catch (e) { item.append(el('strong', null, loc.name), stateBox('error', errText(e))); box.append(item); continue; }
      const top = el('div', 'recon-top');
      top.append(el('strong', null, loc.name));
      const acts = el('div', 'report-actions');
      const show = st.zShow === loc.id;
      const counts = p.offline_review || {};
      const locationClaims = counts.location_count > 0;
      const unassignedClaims = counts.unassigned_count > 0;
      const variances = (p.closure?.report.shifts || p.shifts || []).filter(
        (d) => !d.cash_day && Number.isSafeInteger(d.variance_cents) && d.variance_cents !== 0);
      const reviewNeeded = locationClaims || unassignedClaims || variances.length > 0;
      if (p.closure) {
        item.classList.add(reviewNeeded ? 'warning' : 'ok');
        top.append(el('small', null, `Z${p.closure.z_no} tehtud · ${p.closure.created_by_name} · ${when(p.closure.created_at)}`));
        acts.append(button(show ? 'Peida Z' : 'Näita Z-aruannet', 'secondary-btn', `z-show-${loc.id}`,
          () => { st.zShow = show ? null : loc.id; renderShifts(body); }));
        if (show) acts.append(button('Prindi', 'secondary-btn', `z-print-${loc.id}`, () => printPart(item.querySelector('.print-area'))));
        item.append(top, acts);
        if (show) item.append(reportView(p.closure.report, zMeta(p.closure)));
      } else if (p.blockers.length) {
        item.classList.add('warning');
        top.append(el('small', null, 'Päeva ei saa veel sulgeda: sulge enne kõik vahetused kassas.'));
        const ul = el('ul', 'z-blockers'); p.blockers.forEach((b) => ul.append(el('li', null, b)));
        acts.append(button(show ? 'Peida eelvaade' : 'Eelvaade', 'secondary-btn', `z-preview-${loc.id}`,
          () => { st.zShow = show ? null : loc.id; renderShifts(body); }));
        item.append(top, ul, acts);
        if (show) item.append(reportView(p, previewMeta(p)));
      } else {
        if (reviewNeeded) item.classList.add('warning');
        top.append(el('small', null, `${p.sale_count} müüki · neto ${formatEuro(p.net_cents)} · vahe ${formatEuro(p.variance_cents)}`));
        acts.append(button(show ? 'Peida eelvaade' : 'Eelvaade', 'secondary-btn', `z-preview-${loc.id}`,
          () => { st.zShow = show ? null : loc.id; st.zConfirm = null; renderShifts(body); }));
        if (st.zConfirm === loc.id) {
          const go = button(`Kinnita: sulge ${loc.name} päev`, 'primary-btn', `z-confirm-${loc.id}`, async () => {
            go.disabled = true;
            try {
              await call('/api/v1/admin/day-closures', { method: 'POST', body: { location_id: loc.id, business_date: st.shiftDay } });
              st.zConfirm = null; st.zShow = loc.id; announce?.(`${loc.name}: päev suletud.`);
              await renderShifts(body);
            } catch (e) { go.disabled = false; item.append(stateBox('error', errText(e))); }
          });
          acts.append(go, button('Loobu', 'secondary-btn', `z-cancel-${loc.id}`, () => { st.zConfirm = null; renderShifts(body); }));
          item.append(top, el('p', 'muted', 'Pärast sulgemist ei saa selle koha kassad sel päeval enam vahetust avada ega müüa. Aruannet ei saa muuta. Z ei lahenda lahtisi rahalisi erinevusi.'), acts);
        } else {
          acts.append(button('Sulge päev (Z)', 'primary-btn', `z-close-${loc.id}`, () => { st.zConfirm = loc.id; renderShifts(body); }));
          item.append(top, acts);
        }
        if (show) item.append(reportView(p, previewMeta(p)));
      }
      const notice = el('div', 'z-review');
      notice.append(...silentNote(stateBox, p.silent_tills));
      if (!p.closure && p.cash_count_complete === false) {
        notice.append(el('p', 'muted', 'Sularaha loendamata: loetud kogusumma ja vahe on teadmata.'));
      }
      if (variances.length) {
        notice.append(el('p', 'muted', `${variances.length} kassavahetus(t) erinevusega. Z ei lahenda rahavahet.`));
      }
      if (locationClaims || unassignedClaims) {
        if (locationClaims) notice.append(el('p', 'muted', `Praegu kontrollimata võrguühenduseta rahakirjeid selle koha seadmetelt: ${counts.location_count}.`));
        if (unassignedClaims) notice.append(el('p', 'muted', `Ettevõttes määramata seadmete rahakirjeid: ${counts.unassigned_count} (müügikoht teadmata).`));
        notice.append(el('p', 'muted', 'Need ei ole valitud päeva kinnitatud käive ega tegeliku raha tõend.'),
          button('Vaata rahakirjeid', 'secondary-btn', null, () => {
            st.tab = 'quarantine'; remember(st.tab); render(root);
          }));
      }
      if (notice.childNodes.length) top.after(notice);
      box.append(item);
    }
    return box;
  }

  async function shiftDetail(id) {
    const box = el('div', 'shift-detail'); box.id = 'shift-detail';
    try {
      const { data } = await call(`/api/v1/admin/drawers/${id}`);
      if (!data.movements.length) { box.append(el('p', 'muted', 'Sularaha sisse- ega väljamakseid ei olnud.')); return box; }
      const ul = el('ul', 'trace-list'); ul.id = 'shift-movements';
      for (const m of data.movements) {
        ul.append(el('li', null, `${time(m.created_at)} · ${MOVE_ET[m.direction] || m.direction} ${formatEuro(m.amount_cents)} · ` +
          `${REASON_ET[m.reason_code] || m.reason_code}${m.reason_text ? ` (${m.reason_text})` : ''} · ${m.actor_name}` +
          `${m.approval_id ? ' · juhataja kinnitusega' : ''}`));
      }
      box.append(ul);
      if (data.note) box.append(el('p', 'muted', `Sulgemise märkus: ${data.note}`));
    } catch (e) { box.append(stateBox('error', errText(e))); }
    return box;
  }

  // ------------------------------------------------------- activity log (G5)
  // Every login, approval, PIN / till-grant change, device and settings change
  // is stored append-only on the server; here it is readable afterwards.

  async function renderLog(body) {
    const only = el('input'); only.type = 'checkbox'; only.id = 'log-problems'; only.checked = !!st.logProblems;
    only.addEventListener('change', () => { st.logProblems = only.checked; renderLog(body); });
    const lab = el('label', 'staff-grant'); lab.append(only, el('span', null, 'Ainult probleemid (ebaõnnestunud, keelatud, lukustatud)'));
    body.replaceChildren(el('div', 'section-label', 'Tegevuslogi'),
      el('p', 'muted', 'Sisselogimised, juhataja kinnitused, PIN-i ja kassaõiguste muutused, seadmed ja seadete muudatused. ' +
        'Logi täieneb ainult juurde; seda ei saa muuta ega kustutada. Viimased 200 kirjet.'), lab);
    let rows;
    try { ({ data: rows } = await call(`/api/v1/admin/auth-events?limit=200${st.logProblems ? '&problems_only=true' : ''}`)); }
    catch (e) { body.append(stateBox('error', errText(e))); return; }
    if (!rows.length) { body.append(stateBox('none', 'Kirjeid pole.')); return; }
    const list = el('ul', 'recon-list'); list.id = 'log-list';
    for (const r of rows) {
      const li = el('li', `recon-row ${r.outcome === 'ok' ? 'ok' : 'fail'}`); li.dataset.event = r.event;
      const top = el('div', 'recon-top');
      top.append(el('strong', null, eventEt(r.event)), el('small', null, `${when(r.at)} · ${OUTCOME_ET[r.outcome] || r.outcome}`));
      const who = [r.staff_name && `kes: ${r.staff_name}`, r.device_name && `seade: ${r.device_name}`, r.detail_text]
        .filter(Boolean).join(' · ');
      li.append(top, el('p', 'muted log-info', who || '—'));
      // Nothing is hidden: the stored record itself is one press away. A bare approval number says no more than the row does.
      if (r.detail && (!r.detail_text || r.detail.startsWith('{')) && !/^approval=\S+$/.test(r.detail)) {
        const raw = el('details', 'log-raw'); raw.append(el('summary', null, 'Kirje andmed'), el('code', null, r.detail)); li.append(raw);
      }
      list.append(li);
    }
    body.append(list);
  }

  // ---------------------------------------------------------------- settings

  async function renderSettings(body) {
    body.replaceChildren(el('p', 'muted-p', 'Laadin…'));
    let cur;
    try { cur = (await call('/api/v1/admin/pos-settings')).data; }
    catch (e) { body.replaceChildren(stateBox('error', errText(e))); if (needsLogin()) render(root); return; }
    const hours = el('input'); hours.id = 'offline-limit'; hours.type = 'number'; hours.min = '1';
    hours.max = String(cur.offline_limit_max_hours); hours.value = String(cur.offline_limit_hours);
    const openMax = el('input'); openMax.id = 'open-price-max'; openMax.inputMode = 'decimal';
    openMax.value = centsToInput(cur.open_price_max_cents);
    const discFree = el('input'); discFree.id = 'discount-free-pct'; discFree.type = 'number'; discFree.min = '0'; discFree.max = '100';
    discFree.value = String(cur.discount_free_pct ?? 10);
    const refundFree = el('input'); refundFree.id = 'refund-free'; refundFree.inputMode = 'decimal';
    refundFree.value = centsToInput(cur.refund_free_cents ?? 0);
    const refundStaff = el('input'); refundStaff.id = 'refund-free-staff'; refundStaff.inputMode = 'decimal';
    refundStaff.value = centsToInput(cur.refund_free_staff_cents_24h ?? 0);
    const msg = el('div'); msg.id = 'settings-msg'; msg.setAttribute('role', 'status');
    const refuse = (text, input) => { msg.replaceChildren(stateBox('error', text)); wrongField(input); };
    const inputs = [hours, openMax, discFree, refundFree, refundStaff];
    for (const x of inputs) drafts.hold(x, `settings/${x.id}`);
    const save = button('Salvesta', 'primary-btn', 'settings-save', async () => {
      const v = Number(hours.value);
      if (!Number.isInteger(v) || v < 1 || v > cur.offline_limit_max_hours) {
        refuse(`Sisesta täisarv 1–${cur.offline_limit_max_hours}.`, hours); return;
      }
      const maxCents = parseEuroInput(openMax.value);
      if (maxCents === null || maxCents < 100) {
        refuse('Vaba summa ülempiir: sisesta summa vähemalt 1,00 €, nt 200,00.', openMax); return;
      }
      const pct = Number(discFree.value);
      if (!Number.isInteger(pct) || pct < 0 || pct > 100) {
        refuse('Soodustuse piir: sisesta täisarv 0–100 (%).', discFree); return;
      }
      const refundCents = parseEuroInput(refundFree.value || '0');
      if (refundCents === null || refundCents < 0 || refundCents > 100_000) {
        refuse('Tagastuse piir: sisesta summa 0,00–1000,00 €.', refundFree); return;
      }
      const staffCents = parseEuroInput(refundStaff.value || '0');
      if (staffCents === null || staffCents < 0 || staffCents > 1_000_000) {
        refuse('Töötaja 24 h tagastuspiir: sisesta summa 0,00–10000,00 €.', refundStaff); return;
      }
      try {
        const { data } = await call('/api/v1/admin/pos-settings', { method: 'PUT', body: { offline_limit_hours: v, open_price_max_cents: maxCents, discount_free_pct: pct, refund_free_cents: refundCents, refund_free_staff_cents_24h: staffCents } });
        hours.value = String(data.offline_limit_hours);
        openMax.value = centsToInput(data.open_price_max_cents);
        discFree.value = String(data.discount_free_pct);
        refundFree.value = centsToInput(data.refund_free_cents);
        refundStaff.value = centsToInput(data.refund_free_staff_cents_24h);
        drafts.drop('settings/');
        announce('Kassa seaded salvestatud'); msg.replaceChildren(stateBox('ok', `Salvestatud: ${data.offline_limit_hours} h · vaba summa kuni ${formatEuro(data.open_price_max_cents)} · soodustus ilma juhatajata kuni ${data.discount_free_pct} % · ${data.refund_free_cents > 0 && data.refund_free_staff_cents_24h > 0 ? `tagastus ilma juhatajata kuni ${formatEuro(data.refund_free_cents)} tšeki ja ${formatEuro(data.refund_free_staff_cents_24h)} töötaja kohta 24 h jooksul` : 'iga tagastus juhataja kinnitusega'}. Kassad saavad uue piirangu järgmisel ühendusel.`));
      } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    });
    const rule = (title, words, ...fields) => { const r = el('section', 'set-rule'); const say = el('div'); say.append(el('div', 'section-label', title), words); const put = el('div', 'set-put'); put.append(...fields); r.append(say, put); return r; };
    body.replaceChildren(rule('Võrguühenduseta müük',
      el('p', 'muted', `Kui kaua tohib kassa müüa ilma keskserverita (1–${cur.offline_limit_max_hours} h). Piiri ületamisel kassa lukustub; tehtud müügid jäävad alles.`),
      field('Piirang (tundi)', hours)),
      rule('Vaba summa',
      el('p', 'muted', 'Suurim summa, mille kassapidaja võib vaba summaga tootele (nt „Muu kaup“) ise sisestada. Suurem summa lükatakse tagasi.'),
      field('Ülempiir (€)', openMax)),
      rule('Soodustused',
      el('p', 'muted', 'Suurim soodustus (%), mille teenindaja või kassapidaja annab ise. Suurema kinnitab teine juhataja oma PIN-iga. 0 = alati juhataja kinnitusega.'),
      field('Ilma juhatajata kuni (%)', discFree)),
      rule('Tagastused',
      el('p', 'muted', 'Summa tšeki kohta, mille kassapidaja tagastab ise (sularaha ja arvega müük). Mitme tagastuse summa liidetakse. Lisaks on igal töötajal 24 tunni libisev piir kõigi tšekkide peale kokku – vahetuse vahetus ega uus sisselogimine seda ei nulli. Suurema summa kinnitab juhataja oma PIN-iga. Kaardimakse tagastus vajab alati juhatajat. Kui kumbki piir on 0, kinnitab iga tagastuse juhataja. X- ja Z-aruanne näitab ilma juhatajata tagastused eraldi.'),
      field('Ilma juhatajata kuni (€ tšeki kohta)', refundFree),
      field('Töötaja kohta kokku (€ 24 h jooksul)', refundStaff)), saveBar(save), drafts.mark('settings/'), msg);
    enterPresses(inputs, save);
  }

  // -------------------------------------------------------------- quarantine

  async function renderQuarantine(body) {
    body.replaceChildren(el('p', 'muted-p', 'Laadin…'));
    let rows;
    try { rows = (await call('/api/v1/sync/quarantine?include_dismissed=true')).data; }
    catch (e) { body.replaceChildren(stateBox('error', errText(e))); return; }
    body.replaceChildren(el('div', 'section-label', officeLabel('quarantine')),
      el('p', 'muted', 'Kassa saatis need kirjed, aga keskserver ei saanud neid rakendada. Paranda põhjus (nt ava kassa) ja proovi uuesti, või lükka tagasi koos põhjusega. Tagasilükkamine ei kinnita raha liikumist ega lahenda rahalist erinevust.'));
    if (!rows.length) { body.append(stateBox('ok', 'Läbivaatust ootavaid kirjeid pole.')); return; }
    const list = el('ul', 'recon-list'); list.id = 'quarantine-list';
    for (const r of rows) {
      const li = el('li', 'recon-row warning'); li.dataset.row = String(r.id);
      const p = r.payload || {};
      const claim = r.money_claim || {};
      const total = claim.claimed_total_cents;
      const cash = claim.claimed_cash_cents;
      const shown = (v) => Number.isSafeInteger(v) && v >= 0 ? formatEuro(v) : 'teadmata';
      li.append(el('div', 'recon-top'));
      const kind = r.entry_type === 'cash_move' ? ({ in: 'Sularaha sissemakse', out: 'Sularaha väljamakse' }[p.direction] || ENTRY_ET.cash_move)
        : ENTRY_ET[r.entry_type] || r.entry_type;
      const amount = DRAWER_CASH_ET[r.entry_type] ? `${DRAWER_CASH_ET[r.entry_type]} ${shown(cash)}` : shown(total);
      li.firstChild.append(el('strong', null, `${kind} · väidetud kassa ${typeof p.register_code === 'string' ? p.register_code : '?'} · ${amount} (kassa väide)`),
        el('small', null, `${r.device_id} #${r.seq} · ${when(r.received_at)}`));
      const old = r.older_price;
      const plain = r.money_only;
      const off = r.discounts;
      if (!old && !plain && !off) li.append(el('p', 'muted', r.reason || ''));
      if (!old && ['sale', 'refund'].includes(r.entry_type)) {
        li.append(el('p', 'muted', `Kassa väidetud ${r.entry_type === 'refund' ? 'väljamakse' : 'sularaha'}: ${shown(cash)} · kinnitamata`));
      }
      if (r.status === 'dismissed') {
        li.append(el('strong', null, 'Tagasi lükatud · raha vajab kontrolli'),
          el('p', 'muted', r.resolution_note || 'Põhjus puudub'),
          el('p', 'muted', 'Võrdle kassa tegelikku rahaseisu ja algdokumente. Tagasilükkamine ise ei tee rahakannet.'));
        list.append(li);
        continue;
      }
      const accept = old && !off && button(`Võta vastu ${formatEuro(old.charged_cents)}`, 'primary-btn q-older-price', null, async () => {
        accept.disabled = true;
        try { await call(`/api/v1/sync/quarantine/${r.id}/accept-older-price`, { method: 'POST', body: { replaced_at: old.replaced_at } }); st.report = null; announce('Müük võeti vastu kassa hinnaga'); await renderQuarantine(body); }
        catch (e) { accept.disabled = false; msg.replaceChildren(stateBox('error', errText(e))); }
      });
      if (old) {
        li.append(el('p', 'q-older', `Kassa müüs varem kinnitatud hinnaga. Uus hind kinnitati ${when(old.replaced_at)}, aga polnud veel kassasse jõudnud.`));
        const ul = el('ul', 'q-older-lines');
        for (const x of old.lines) {
          ul.append(el('li', null, `${x.quantity} × ${x.name}: ${formatEuro(x.charged_unit_cents)}`
            + (x.central_unit_cents === x.charged_unit_cents ? '' : ` (uus hind ${x.central_unit_cents === null ? 'puudub' : formatEuro(x.central_unit_cents)})`)));
        }
        li.append(ul);
      }
      const asMoney = plain && button(`Võta vastu ainult rahana ${shown(cash)}`, 'primary-btn q-money-only', null, async () => {
        asMoney.disabled = true;
        try { await call(`/api/v1/sync/quarantine/${r.id}/accept-money-only`, { method: 'POST' }); st.report = null; announce('Tagastus võeti vastu ainult rahana'); await renderQuarantine(body); }
        catch (e) { asMoney.disabled = false; msg.replaceChildren(stateBox('error', errText(e))); }
      });
      if (plain) {
        li.append(el('p', 'q-older', 'Keskuses ei saa nende kaupade laoseisu kassa valiku järgi muuta. Raha saab kirja panna, laoseis jääb samaks:'));
        const ul = el('ul', 'q-older-lines q-money-lines');
        for (const x of plain.lines) {
          ul.append(el('li', null, `${x.quantity} × ${x.name}: ${SAID_ET[x.said] || 'kassa ei öelnud, mis kaubast sai'} (${SOLD_AS_ET[x.sold_as] || 'müügil pole keskuses laoallikat'})`));
        }
        li.append(ul, el('p', 'muted', 'Kontrolli pärast kaup üle: Ladu → Inventuur.'));
      }
      const asGiven = off && button('Kinnita soodustus ja võta müük vastu', 'primary-btn q-discounts', null, async () => {
        asGiven.disabled = true;
        try { await call(`/api/v1/sync/quarantine/${r.id}/accept-discounts`, { method: 'POST', body: { proof: off.proof, replaced_at: old ? old.replaced_at : null } }); st.report = null; announce('Soodustus kinnitatud, müük võeti vastu'); await renderQuarantine(body); }
        catch (e) {
          asGiven.disabled = false;
          if (!(e instanceof ApiError && e.code === 'discounts_changed')) { msg.replaceChildren(stateBox('error', errText(e))); return; }
          await renderQuarantine(body);
          body.prepend(stateBox('error', 'Kinnitamist vajavad soodustused on vahepeal muutunud. Midagi ei kinnitatud; vaata uus nimekiri üle.'));
        }
      });
      if (off) {
        li.append(el('p', 'q-older', `Kassas anti soodustus üle piiri (${off.limit_pct} %) ja juhataja kinnitust ei saa tõendada. Klient on juba maksnud; kinnitus läheb kirja sinu nimele.`));
        const ul = el('ul', 'q-older-lines q-discount-lines');
        for (const x of off.lines) {
          ul.append(el('li', null, `${x.quantity} × ${x.name}: −${x.pct} % (${formatEuro(x.discount_cents)}), ${x.discount_name || DISCOUNT_ET[x.reason_code] || x.reason_code}${x.takes_at_most_pct != null ? ` (sellele tootele kõige rohkem ${x.takes_at_most_pct} %)` : ''}${x.reason_text ? ` „${x.reason_text}“` : ''}, andis ${x.given_by || 'teadmata'}`));
        }
        li.append(ul);
      }
      const note = el('input'); note.placeholder = 'tagasilükkamise põhjus (vähemalt 5 märki)'; note.className = 'q-note';
      const msg = el('div'); msg.setAttribute('role', 'status');
      const retry = button('Proovi uuesti', 'primary-btn q-retry', null, async () => {
        try { await call(`/api/v1/sync/quarantine/${r.id}/retry`, { method: 'POST' }); st.report = null; announce('Kirje rakendati'); await renderQuarantine(body); }
        catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
      });
      const dismiss = button('Lükka tagasi', 'secondary-btn q-dismiss', null, async () => {
        if (note.value.trim().length < 5) { msg.replaceChildren(stateBox('error', 'Kirjuta põhjus (vähemalt 5 märki).')); return; }
        try { await call(`/api/v1/sync/quarantine/${r.id}/dismiss`, { method: 'POST', body: { note: note.value.trim() } }); st.report = null; announce('Kirje tagasi lükatud; rahaline kontroll jääb avatuks'); await renderQuarantine(body); }
        catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
      });
      const actions = el('div', 'q-actions'); actions.append(asGiven || accept || asMoney || retry, note, dismiss);
      li.append(actions, msg);
      list.append(li);
    }
    body.append(list);
  }

  /** The till was locked or its session ended: end the office session too
   * (server-side logout), so the next person at this till cannot use it. */
  function forget() {
    const token = st.token;
    st.token = null; st.report = null;
    if (token) api('/api/v1/auth/logout', { method: 'POST', noLock: true, headers: { Authorization: `Bearer ${token}` } }).catch(() => {});
  }

  const offered = ([k]) => (k!=='safe'||(!me()?.demo&&me()?.roles?.includes('owner'))) && (k!=='team-board'||me()?.people_team!==false) && (!['people-costs','intelligence'].includes(k) || me()?.demo === true || me()?.roles?.includes('owner')) && (k !== 'log' || me()?.audit_log !== false) && (!COMPANY_TABS.includes(k) || me()?.whole_company !== false);
  /** The views this person has, for the search box. */
  const views = () => {
    const visible=TABS.filter(offered).map(([key,label])=>({key,label,group:officeGroup(key)||'Kontor'}));
    // Exact subview destinations, not a second registry; same owner/demo rules as the actual PEOPLE screen.
    if(offered(['people-costs'])) {
      for(const [section,label] of [['week','Nädalagraafik'],['work','Tegelik tööaeg'],['share','Milleks tööaeg kulus'],['pay','Palgatingimused'],['portal','Töötaja ligipääs'],['close','Päevatulemuse kinnitamine']])
        visible.push({key:'people:'+section,label,group:'Personal · '+officeLabel('people-costs'),tab:'people-costs',at:{peopleSection:section}});
      if(!me()?.demo&&me()?.roles?.includes('owner'))visible.push({key:'people:contracts',label:'Lepingud',group:'Personal · '+officeLabel('people-costs'),tab:'people-costs',at:{peopleSection:'contracts'}});
    }
    return visible;
  };
  /** Chooses what the next render shows. ``at``: a product, an invoice number or the row to bring into sight. */
  function choose(tab, look) {
    const at = look || {};
    st.tab = tab; if (labelOf(tab)) remember(tab); st.receipt = at.receipt || null; st.row = at.row || null;
    if(tab==='intelligence')st.intelligenceTool=at.aiTool||null;
    st.peopleSection=tab==='people-costs'?at.peopleSection||null:null;
    if (at.product !== undefined) catalogUi.show(at.product); else if (at.list && tab === 'catalog') catalogUi.toList();
    if (tab === 'catering') cateringUi.show(at.event ?? null);
    if (at.day) { st.shiftDay = at.day; st.shift = null; }
    if (at.sales) salesUi.look(at.sales);
    if (at.invoices) invoicesUi.look(at.invoices);
  }

  // What others change (office-live.mjs): a view that is only read can read itself again.
  const waiting = { catering: cateringUi, combos: combosUi, discounts: discountsUi, intelligence: intelligenceUi };      // a form there waits by itself
  const reading = { today: todayUi, sales: salesUi, 'open-bills': openBillsUi };
  const live = { tab: () => st.tab, reads: () => Boolean(reading[st.tab]) && !needsLogin(), redraw: () => render(root),
    reread: () => { const body = root?.querySelector('#office-body'); return body ? reading[st.tab]?.reread(body) : null; } };
  return { render, views, can, unfinished: (tab) => Boolean((tab === 'catalog' ? catalogUi : waiting[tab])?.unfinished()), keeps: () => st.tab in waiting, choose, forget, ...live, refresh: () => (root && st.tab === 'quarantine' ? render(root) : null) };
}
