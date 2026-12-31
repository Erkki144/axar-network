// Exact saved versions are independent of the editor. A slow read for a closed or switched event cannot
// replace the current event or its unsaved result.
import { formatEuro } from '../one/format.mjs';
import { day, when } from '../one/dates.mjs';
import { COSTS, showResult } from './catering-result.mjs';
import { workWords } from './catering-work.mjs';

/** ``current()`` → { id, revision } of the event in the editor, or null. */
export function createHistory({ call, el, stateBox, button, field, errText, timezone, onScreen, current, back }) {
  let generation = 0;
  const panel = el('section', 'catering-workspace catering-card'); panel.id = 'catering-history'; panel.hidden = true;
  panel.setAttribute('aria-labelledby', 'catering-history-heading');
  const list = el('div', 'catering-versions'); list.id = 'catering-history-list';
  const shown = el('div', 'catering-result'); shown.id = 'catering-history-result';
  const msg = el('p', 'muted'); msg.setAttribute('role', 'status');
  const number = el('input'); number.id = 'catering-history-revision'; number.type = 'number'; number.min = '1'; number.step = '1'; number.value = '1';
  const still = (id, mine) => onScreen() && !panel.hidden && current()?.id === id && generation === mine;
  const mark = (n) => { for (const b of list.querySelectorAll('button[data-revision]')) b.setAttribute('aria-pressed', String(b.dataset.revision === String(n))); };

  function close() { generation++; panel.hidden = true; list.replaceChildren(); shown.replaceChildren(); msg.textContent = ''; }
  const closeBtn = button('Sulge ajalugu', 'secondary-btn', 'catering-history-close', () => { close(); back(); });
  const load = button('Vaata versiooni', 'secondary-btn', 'catering-history-load', () => {
    const n = Number(number.value);
    if (!/^\d+$/.test(number.value) || !Number.isSafeInteger(n) || n < 1 || n > 2147483647) { msg.textContent = 'Sisesta kehtiv versiooninumber.'; return; }
    view(n);
  });
  async function view(n) {
    const at = current(); if (panel.hidden || !at) return;
    const { id } = at; const mine = ++generation;
    msg.textContent = `Laadin versiooni v${n}…`; number.value = String(n); shown.replaceChildren(); mark(null);
    try {
      const { data: d } = await call(`/api/v1/inventory/catering/drafts/${encodeURIComponent(id)}?revision=${n}`);
      if (!still(id, mine)) return;
      if (d.draft_id !== id || d.revision !== n) throw Error('Versioon ei vasta valikule.');
      showResult({ el, stateBox, timezone }, d.estimate, shown);
      shown.prepend(el('h3', null, `${d.title} · v${d.revision}`), stateBox('empty', 'Ainult vaatamiseks · salvestatud hinnang'),
        el('p', 'muted', `Sündmuse kuupäev: ${day(d.event_date)} · külalisi: ${d.guests}`),
        el('p', 'muted', `Salvestatud ${when(d.created_at)} (${timezone})`));
      shown.append(el('h3', null, 'Salvestatud muud kulud (KM-ta)'),
        el('p', null, COSTS.map(([k, label]) => `${label}: ${formatEuro(d.estimate.other_costs_cents[k])}`).join(' · ')));
      if (d.estimate.work) shown.append(el('p', null, `Töö: ${workWords(d.estimate.work)}`));
      mark(n); msg.textContent = `Kuvatud v${n} · ainult vaatamiseks.`;
    } catch (e) { if (still(id, mine)) msg.textContent = `Versiooni ei õnnestunud avada. ${errText(e)}`; }
  }
  async function open() {
    const at = current(); if (!at) return;
    const { id } = at; const mine = ++generation;
    panel.hidden = false; list.replaceChildren(); shown.replaceChildren(); msg.textContent = 'Laadin ajalugu…';
    number.value = String(at.revision); load.disabled = true; closeBtn.focus();
    try {
      const { data: versions } = await call(`/api/v1/inventory/catering/drafts/${encodeURIComponent(id)}/history?limit=100`);
      if (!still(id, mine)) return;
      if (!versions.length || versions.some((v) => v.draft_id !== id)) throw Error('Ajaloo andmed puuduvad.');
      for (const v of versions) {
        const b = button(`v${v.revision}${v === versions[0] ? ' · viimane' : ''} · ${v.title} · ${v.guests} külalist · ${when(v.created_at)}`,
          'secondary-btn', null, () => view(v.revision));
        b.dataset.revision = String(v.revision); b.setAttribute('aria-pressed', 'false'); list.append(b);
      }
      msg.textContent = versions.length === 100 ? 'Kuvatud 100 viimast versiooni; vanema avamiseks sisesta versiooninumber.' : 'Vali versioon.';
    } catch (e) { if (still(id, mine)) msg.textContent = `Ajalugu ei õnnestunud laadida. ${errText(e)}`; }
    finally { if (still(id, mine)) load.disabled = false; }
  }
  const heading = el('h2', 'today-title', 'Salvestatud versioonid'); heading.id = 'catering-history-heading';
  const pick = el('div', 'catering-grid'); pick.append(field('Versiooninumber', number), load);
  panel.append(heading, el('p', 'muted', 'Ajalugu ei muuda avatud sündmust ega arvuta tänaseid hindu.'), closeBtn, list, pick, msg, shown);
  return { panel, open, close };
}
