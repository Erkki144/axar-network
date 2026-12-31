// Till guide (#32, owner 17.12): shows a new cashier where to tap next.
//
// Rules:
// - The guide never clicks, types or calls the API. It only reads the page and draws a ring and
//   an arrow on the control the cashier should press. The cashier does every step.
// - It moves on when the till state changes (a product is in the basket, the dialog opened, the
//   receipt is shown), not on a click. A step that is no longer possible (the cashier closed the
//   dialog) goes back to the earliest step that is not done.
// - Escape closes the guide when no till dialog is open; with a dialog open, Escape stays the
//   dialog's (it closes the dialog as before).

const $ = (sel) => document.querySelector(sel);
const visible = (e) => {
  if (!e || e.closest('[hidden]')) return false;
  const r = e.getBoundingClientRect();
  const cs = getComputedStyle(e);
  return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none';
};
const shown = (sel) => visible($(sel));
const modalOpen = () => shown('#modal');
const firstVisible = (sels) => sels.map((s) => [...document.querySelectorAll(s)].find(visible)).find(Boolean) || null;
const basketCount = () => Number($('#basket-count')?.textContent || 0);

// Steps shared by the sale guides.
const drawerOpen = { text: 'Ava kassavahetus: vajuta „Ava kassavahetus“ ja sisesta vahetusraha.', target: ['#confirm-open-drawer', '#open-drawer'],
  done: () => !document.querySelector('#open-drawer') && !shown('#confirm-open-drawer') };
const express = { text: 'Ava „Kiirmüük“ vasakult menüüst.', target: ['[data-mode="express"]'], done: () => shown('#product-grid') };
const addProduct = { text: 'Vajuta tootekaarti. Toode läheb paremale ostukorvi.', target: ['#product-grid button.product'],
  done: () => basketCount() > 0 };
const nextCustomer = { text: 'Anna kliendile tšekk ja vajuta „Järgmine klient“.', target: ['#next-customer'],
  done: () => !modalOpen() && basketCount() === 0 };

export const TASKS = [
  { id: 'cash-sale', title: 'Sularahamüük', available: () => shown('#pay-button') || shown('[data-mode="express"]'), steps: [
    drawerOpen, express, addProduct,
    { text: 'Vajuta „Sularaha“.', target: ['#pay-button'], done: () => shown('#tender-input') || shown('#next-customer') },
    { text: 'Sisesta kliendilt saadud summa (või vali kiirsumma) ja kinnita. Kassa näitab tagasiantava raha.',
      target: ['#tender-input'], done: () => shown('#next-customer') },
    nextCustomer,
  ] },
  { id: 'card-sale', title: 'Kaardimakse', available: () => shown('#card-button') || shown('[data-mode="express"]'), steps: [
    drawerOpen, express, addProduct,
    { text: 'Vajuta „Kaart“.', target: ['#card-button'], done: () => shown('#bill-confirm') || shown('#next-customer') },
    { text: 'Kontrolli summat ja vajuta „Saada terminali“. Klient maksab terminalis.', target: ['#bill-confirm'],
      done: () => shown('#next-customer') },
    nextCustomer,
  ] },
  { id: 'refund', title: 'Tagastus', available: () => shown('[data-mode="manager"]:not([data-clock-only])'), steps: [
    { text: 'Ava menüüst „Tehingud ja vahetus“.', target: ['[data-mode="manager"]'], done: () => shown('#sales-list .sales-table') },
    { text: 'Leia tšekk ja vajuta selle real „Tagasta…“. Kaardimüük läheb tagasi samale kaardile.',
      target: ['#sales-list .sale-actions button:not(.sale-receipt)'], done: () => shown('#confirm-refund') || shown('#refund-paid') },
    { text: 'Vali „+“ abil tagastatav kogus, kirjuta põhjus ja vajuta „Kinnita tagastus“. Vajadusel kinnitab juhataja PIN-iga.',
      target: ['#confirm-refund'], done: () => shown('#refund-paid') },
    { text: 'Tagastus on tehtud. Anna raha või tšekk ja vajuta „Valmis“.', target: ['#refund-paid ~ button.primary-btn', '#modal-content button.primary-btn'],
      done: () => !modalOpen() },
  ] },
  { id: 'lock', title: 'Lukusta kassa', available: () => shown('#lock-button') || shown('#lock-top'), steps: [
    { text: 'Lahkud kassast? Vajuta „Lukusta“. Tagasi pääseb oma PIN-iga.', target: ['#lock-top', '#lock-button'],
      done: () => shown('#auth-screen') },
  ] },
];

let G = null;   // { task, i, timer, panel, ring, arrow }

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

function button(text, id, onClick, cls = 'guide-btn') {
  const b = el('button', cls, text); b.type = 'button'; if (id) b.id = id;
  b.addEventListener('click', onClick);
  return b;
}

function ensureLayer() {
  if (G) return;
  const panel = el('section', 'guide-panel'); panel.id = 'guide-panel';
  panel.setAttribute('role', 'region'); panel.setAttribute('aria-label', 'Juhend');
  const ring = el('div', 'guide-ring'); ring.id = 'guide-ring'; ring.setAttribute('aria-hidden', 'true');
  const arrow = el('div', 'guide-arrow', '▼'); arrow.id = 'guide-arrow'; arrow.setAttribute('aria-hidden', 'true');
  document.body.append(ring, arrow, panel);
  G = { task: null, i: 0, timer: null, panel, ring, arrow, lastText: '' };
  G.timer = setInterval(tick, 250);
  window.addEventListener('resize', tick);
}

export function closeGuide() {
  if (!G) return;
  clearInterval(G.timer);
  window.removeEventListener('resize', tick);
  G.panel.remove(); G.ring.remove(); G.arrow.remove();
  G = null;
  const b = $('#guide-button'); if (b) { b.setAttribute('aria-expanded', 'false'); b.focus(); }
}

export function openGuide() {
  ensureLayer();
  G.task = null; G.i = 0;
  renderMenu();
  const b = $('#guide-button'); if (b) b.setAttribute('aria-expanded', 'true');
}

function startTask(id) {
  G.task = TASKS.find((t) => t.id === id); G.i = 0; G.lastText = '';
  tick();
  G.panel.querySelector('.guide-step')?.focus();
}

function renderMenu() {
  hideMarks();
  const p = G.panel; p.dataset.state = 'menu'; delete p.dataset.task; delete p.dataset.step;
  const list = el('div', 'guide-tasks');
  const avail = TASKS.filter((t) => t.available());
  for (const t of avail) list.append(button(t.title, `guide-task-${t.id}`, () => startTask(t.id)));
  if (!avail.length) list.append(el('p', 'guide-text', 'Selles vaates juhendeid pole.'));
  const hide = checkRow('guide-hide', 'Ära näita juhendi nuppu selles seadmes', false, (on) => {
    if (!on) return;
    setGuideHidden(true);
    closeGuide();
  });
  p.replaceChildren(el('h2', 'guide-title', 'Mida soovid teha?'),
    el('p', 'guide-text', 'Juhend näitab noolega, mida vajutada. Ise ta midagi ei vajuta.'), list, hide,
    button('Sulge juhend', 'guide-close', closeGuide, 'guide-btn ghost'));
}

// Per device (owner 17.12): the cashier can hide the "? Juhend" button on this till; it comes back
// from the Vahetus view. Kept in this browser only — no server call, nothing about money.
const LS_HIDDEN = 'axar.guide.hidden';

export function guideHidden() {
  try { return localStorage.getItem(LS_HIDDEN) === '1'; } catch { return false; }
}

export function setGuideHidden(hidden) {
  try { if (hidden) localStorage.setItem(LS_HIDDEN, '1'); else localStorage.removeItem(LS_HIDDEN); } catch { /* the button still follows this session */ }
  const b = $('#guide-button');
  if (b) b.hidden = hidden;
  const say = $('#announcer');
  if (say) say.textContent = hidden ? 'Juhendi nupp on peidetud. Tagasi saab vaatest „Tehingud ja vahetus“.' : 'Juhendi nupp on päises.';
}

function checkRow(id, text, checked, onChange, cls = 'guide-check') {
  const label = el('label', cls); label.htmlFor = id;
  const box = el('input'); box.type = 'checkbox'; box.id = id; box.checked = checked;
  box.addEventListener('change', () => onChange(box.checked));
  label.append(box, el('span', 'guide-check-box', null), el('span', 'guide-check-text', text));
  return label;
}

/** The Vahetus view's switch that brings the button back (or hides it) on this device. */
export function guideSetting() {
  return checkRow('guide-show', 'Näita juhendi nuppu („? Juhend“) selles seadmes', !guideHidden(),
    (on) => setGuideHidden(!on), 'guide-check setting');
}

function hideMarks() { G.ring.hidden = true; G.arrow.hidden = true; }

function tick() {
  if (!G || !G.task) return;
  const steps = G.task.steps;
  while (G.i < steps.length && steps[G.i].done()) G.i += 1;
  if (G.i < steps.length && !firstVisible(steps[G.i].target)) {
    // The cashier went another way (closed the dialog): back to the earliest step not done.
    const back = steps.findIndex((s, j) => j < G.i && !s.done());
    if (back >= 0) G.i = back;
  }
  if (G.i >= steps.length) { renderDone(); return; }
  const step = steps[G.i];
  const target = firstVisible(step.target);
  // A till dialog is open: dock the guide as a thin bar above it, so it never covers the dialog.
  G.panel.classList.toggle('docked', modalOpen());
  renderStep(step, target);
  place(target);
}

function renderStep(step, target) {
  const p = G.panel;
  const text = target ? step.text : `${step.text} (Nuppu pole praegu ekraanil — lõpeta pooleli tegevus.)`;
  if (p.dataset.state === 'step' && p.dataset.step === String(G.i) && G.lastText === text) return;
  G.lastText = text;
  p.dataset.state = 'step'; p.dataset.task = G.task.id; p.dataset.step = String(G.i);
  const head = el('h2', 'guide-title', `${G.task.title} · samm ${G.i + 1}/${G.task.steps.length}`);
  const msg = el('p', 'guide-text guide-step', text); msg.id = 'guide-text'; msg.tabIndex = -1;
  msg.setAttribute('aria-live', 'polite');
  p.replaceChildren(head, msg, el('div', 'guide-row', null));
  p.lastChild.append(button('Teised juhendid', 'guide-menu', () => { G.task = null; renderMenu(); }, 'guide-btn ghost'),
    button('Sulge', 'guide-close', closeGuide, 'guide-btn ghost'));
}

function renderDone() {
  const p = G.panel;
  if (p.dataset.state === 'done') return;
  hideMarks(); p.classList.remove('docked');
  p.dataset.state = 'done'; p.dataset.task = G.task.id; delete p.dataset.step;
  const msg = el('p', 'guide-text guide-step', `Valmis: ${G.task.title.toLowerCase()} on tehtud.`); msg.id = 'guide-text';
  msg.tabIndex = -1; msg.setAttribute('aria-live', 'polite');
  p.replaceChildren(el('h2', 'guide-title', '✓ Tubli!'), msg, el('div', 'guide-row', null));
  p.lastChild.append(button('Teised juhendid', 'guide-menu', () => { G.task = null; renderMenu(); }, 'guide-btn'),
    button('Sulge', 'guide-close', closeGuide, 'guide-btn ghost'));
}

function place(target) {
  if (!target) { hideMarks(); return; }
  // 'center', not 'nearest': 'nearest' left the target under the phone's fixed bottom bar.
  if (G.placed !== target) { target.scrollIntoView({ block: 'center', inline: 'nearest' }); G.placed = target; }
  const r = target.getBoundingClientRect(); const pad = 6;
  Object.assign(G.ring.style, { left: `${r.left - pad}px`, top: `${r.top - pad}px`, width: `${r.width + 2 * pad}px`, height: `${r.height + 2 * pad}px` });
  const above = r.top > 60;
  G.arrow.textContent = above ? '▼' : '▲';
  Object.assign(G.arrow.style, { left: `${r.left + r.width / 2 - 16}px`, top: above ? `${r.top - pad - 40}px` : `${r.bottom + pad + 4}px` });
  G.ring.hidden = false; G.arrow.hidden = false;
  // Never cover the control the cashier must press: move the panel to the other edge.
  const pr = G.panel.getBoundingClientRect();
  const overlaps = !(r.right < pr.left || r.left > pr.right || r.bottom < pr.top || r.top > pr.bottom);
  if (overlaps && !G.panel.classList.contains('docked') && G.flipFor !== target) { G.panel.classList.toggle('top'); G.flipFor = target; }
}

export function initGuide() {
  const b = $('#guide-button');
  if (!b) return;
  b.setAttribute('aria-expanded', 'false');
  b.setAttribute('aria-controls', 'guide-panel');
  b.addEventListener('click', () => (G ? closeGuide() : openGuide()));
  b.hidden = guideHidden();
  // Capture phase: decide before the till's own Escape handler closes a dialog.
  window.addEventListener('keydown', (e) => { if (e.key === 'Escape' && G && !modalOpen()) closeGuide(); }, true);
}
