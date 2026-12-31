// What a saved event really took, beside what was planned (#415 W2). The server counts: the hours come from approved shifts,
// the goods from the stock (catering-goods.mjs), the other costs from what was written with its source (catering-costs.mjs).
import { formatEuro } from '../one/format.mjs';
import { shortDay } from '../one/dates.mjs';
import { costName, createCosts } from './catering-costs.mjs';
import { createGoods } from './catering-goods.mjs';
import { hours, refusal } from './office-people-kit.mjs';
import { createSharesView, DOING } from './office-people-shares.mjs';

const P = '/api/v1/admin/catering/drafts';

export function createWorkDone({ call, el, stateBox, button, field, errText, ownsPay }, { today, openShares, place }) {
  const box = el('section', 'catering-card catering-done'); box.id = 'catering-done'; box.hidden = true; box.setAttribute('aria-label', 'Tegelik töö ja kulud');
  let turn = 0; let shown = null; const tools = { call, el, stateBox, button, field, errText };
  const saved = (r) => { if (box.isConnected) { turn += 1; draw(r); } };
  const costs = createCosts(tools, { today, saved });
  const reread = async () => {
    const mine = ++turn;
    try { const { data } = await call(`${P}/${encodeURIComponent(shown)}/result`); if (mine === turn && box.isConnected) draw(data); return mine === turn; } catch { return false; }
  };
  const goods = createGoods(tools, { saved, reread });
  // Whoever runs the place divides the shifts right here: hours only. The owner has the whole view of working time, with its cost.
  const crewBox = el('div', 'event-hours'); crewBox.id = 'event-hours'; let look = 0; let busy = false;
  const hold = async (work) => { if (busy) return; busy = true; crewBox.setAttribute('aria-busy', 'true'); try { await work(); } finally { busy = false; crewBox.removeAttribute('aria-busy'); } };
  const shares = createSharesView({ ...tools, hold, event: () => shown || '' });
  const shutHours = () => { look += 1; shares.close(true); crewBox.replaceChildren(); };
  async function hoursOf(r) {
    const mine = ++look; const next = el('div'); const alive = () => mine === look && box.isConnected;
    try { await shares.render(next, { day: r.event_date, alive, refresh: async () => { await hoursOf(r); await reread(); } }); } catch (e) {
      next.replaceChildren(stateBox('error', refusal(e.message) || errText(e)), button('Proovi uuesti', 'secondary-btn', 'event-hours-again', () => hoursOf(r)));
    }
    if (!alive()) return;
    crewBox.replaceChildren(next);
  }
  const clear = () => { turn += 1; shutHours(); costs.clear(); goods.clear(); box.hidden = true; box.replaceChildren(); };

  /** ``d``: the saved event. A job still ahead with no hours says nothing. */
  async function show(d) {
    const mine = ++turn; shown = d.draft_id;
    try {
      const { data } = await call(`${P}/${encodeURIComponent(d.draft_id)}/result`);
      if (mine === turn && box.isConnected) draw(data);
    } catch (e) {
      if (mine !== turn || !box.isConnected) return;
      if (e.status === 403) { clear(); return; }                         // who keeps the stock does not see people's work
      box.replaceChildren(el('h2', 'today-title', 'Tegelik töö'), stateBox('error', errText(e)), button('Proovi uuesti', 'secondary-btn', 'catering-done-again', () => show(d)));
      box.hidden = false;
    }
  }

  function draw(r) {
    const any = r.paid_seconds != null; const told = r.goods.took || r.costs.some((c) => c.done_cents != null); const over = r.event_date <= today;
    place(over);
    costs.draw(r); goods.draw(r); box.hidden = false;
    if (!any && !told && !r.to_review.length && !over) { box.replaceChildren(goods.box, costs.box); return; }        // ahead of the day only goods and a bill can come
    box.replaceChildren(el('h2', 'today-title', any ? `Tegelik töö · ${hours(r.paid_seconds)}` : 'Tegelik töö ja kulud'));
    if (any || told) box.append(sums(r));
    if (any) {
      const crew = el('ul', 'catering-crew');
      for (const c of r.crew) { const li = el('li'); li.append(el('span', null, c.staff || '—'), el('span', 'num', hours(c.seconds))); crew.append(li); }
      box.append(crew);
    } else if (!r.to_review.length) box.append(el('p', 'muted', 'Kellegi tööaega ei ole selle sündmuse alla kirjutatud.'));
    if (r.to_review.length) box.append(stateBox('warning', `Tööaega parandati pärast jaotamist, seda siin ei arvestata: ${
      r.to_review.map((x) => `${x.staff || '—'} ${shortDay(x.business_date)}`).join(', ')}. Jaga see tööaeg uuesti.`));
    if (r.pay_missing) box.append(stateBox('warning', 'Tegelikku tööjõukulu ei saa öelda: mõnel töötajal puudub palgatingimus.'));
    const planned = [r.goods.took ? null : 'kaup', r.costs.some((c) => c.done_cents == null && c.planned_cents !== 0) ? 'kirjutamata kulud' : null].filter(Boolean).join(' ja ');
    const rest = [any && r.estimated ? 'Osa tööst on kinnitamata või kuupalgaga: hinnang.' : null, planned ? `${planned[0].toUpperCase()}${planned.slice(1)} on plaani (v${r.revision}) järgi.` : null].filter(Boolean).join(' ');
    if ((any || told) && r.money && rest) box.append(el('p', 'muted', rest));
    if (ownsPay?.()) box.append(button(any || r.to_review.length ? 'Muuda tööaja jaotust' : 'Kirjuta tööaeg', 'secondary-btn', 'catering-done-hours', () => openShares(r.event_date)));
    else {
      const open = crewBox.childElementCount > 0;
      const go = button(open ? 'Sulge vahetused' : any || r.to_review.length ? 'Muuda tööaja jaotust' : 'Kirjuta tööaeg', 'secondary-btn', 'catering-done-hours', async () => {
        if (crewBox.childElementCount) { if (!shares.close()) return; shutHours(); } else await hoursOf(r);
        draw(r); document.getElementById('catering-done-hours')?.focus({ preventScroll: true });
      });
      go.setAttribute('aria-expanded', String(open)); go.setAttribute('aria-controls', 'event-hours'); box.append(go, crewBox);
    }
    box.append(goods.box, costs.box);
  }

  function sums(r) {
    const table = el('table', 'catering-compare'); table.id = 'catering-compare';
    const head = el('tr'); for (const t of ['', 'Plaanis', 'Tegelik']) { const th = el('th', null, t); th.scope = 'col'; head.append(th); }
    const thead = el('thead'); thead.append(head); const body = el('tbody');
    const time = (label, plan, done, part) => {
      const tr = el('tr', part ? 'part' : null); const th = el('th', null, label); th.scope = 'row';
      tr.append(th, ...[plan, done].map((v) => el('td', 'num', v == null ? '—' : hours(v)))); body.append(tr);
    };
    time('Töötunnid', r.planned_seconds, r.paid_seconds);
    if (r.stages.some((x) => x.stage)) for (const x of r.stages) time(DOING.find(([k]) => k === x.stage)?.[1] || 'Täpsustamata', x.planned_seconds, x.done_seconds, true);
    const euros = (label, plan, done, none = 'Puudub') => {
      const tr = el('tr'); const th = el('th', null, label); th.scope = 'row';
      tr.append(th, ...[plan, done].map((v) => el('td', 'num', v == null ? none : formatEuro(v)))); body.append(tr);
    };
    if (r.money) euros('Tööjõukulu', r.planned.labour_cents, r.actual.labour_cents);
    euros('Kaup', r.goods.planned_cents, r.goods.done_cents, r.goods.took ? 'Puudub' : '—');
    for (const c of r.costs) if (c.done_cents != null || c.planned_cents) euros(costName(c.kind), c.planned_cents, c.done_cents, '—');
    if (r.money) for (const [label, key] of [['Kõik kulud', 'total_cost_cents'], ['Tulemus', 'result_cents']]) euros(label, r.planned[key], r.actual[key]);
    table.append(thead, body); return table;
  }
  return { box, show, clear, unsaved: () => costs.unsaved() || goods.unsaved() || shares.unsaved() };
}
