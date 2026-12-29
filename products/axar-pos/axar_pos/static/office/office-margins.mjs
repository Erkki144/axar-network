import { officeLabel } from './office-navigation.mjs';
// AXAR ONE — office: how much of the price the ingredients cost, and which offers cost too much (margin_guard.py).
//
// The server does the sums and names the reason and the lowest price that is enough; here the person agrees or types
// another one. A price is only proposed: another person approves it, as everywhere. What was typed on one card stays
// when another card is saved.
import { createDrafts, enterPresses, wrongField } from './fill.mjs';
import { day } from '../one/dates.mjs';
import { makeList } from './lists.mjs';
import { centsToInput, formatEuro, parseEuroInput } from '../one/format.mjs';

const UOM_ET = { kg: 'kg', l: 'l', pcs: 'tk' };
const pct = (bp) => (bp == null ? '—' : `${(bp / 100).toLocaleString('et-EE', { maximumFractionDigits: 1 })} %`);
const unitPrice = (micro) => formatEuro(Math.round(micro / 1_000_000));

export function createMarginsOffice({ call, el, stateBox, announce, button, field, errText, openProduct }) {
  const drafts = createDrafts(el);
  const st = { msg: null };
  const refuse = (msg, text, input) => { msg.replaceChildren(stateBox('error', text)); if (input) wrongField(input); };

  async function render(body) {
    if (!body.querySelector('#margins')) body.replaceChildren(el('p', 'muted-p', 'Laadin…'));
    let data;
    try { ({ data } = await call('/api/v1/pricing/margins')); } catch (e) {
      body.replaceChildren(el('div', 'section-label', officeLabel('margins')), stateBox('error', errText(e)),
        button('Proovi uuesti', 'secondary-btn', 'margins-refresh', () => render(body)));
      return;
    }
    if (!body.isConnected) return;
    const box = el('div'); box.id = 'margins';
    const head = el('div', 'inv-head');
    head.append(el('div', 'section-label', officeLabel('margins')), button('Värskenda', 'secondary-btn', 'margins-refresh', () => render(body)));
    box.append(head, el('p', 'muted', 'Kui suure osa müügihinnast võtab tooraine. Hind on arvestatud ilma käibemaksuta, kulu on sama mis retsepti lehel.'));
    if (st.msg) { box.append(stateBox('ok', st.msg)); st.msg = null; }
    box.append(...limitForms(data, body));
    const over = data.rows.filter((r) => r.over);
    if (over.length) {
      const list = el('ul', 'margin-list'); list.id = 'margins-over';
      for (const r of over) list.append(card(r, data, body));
      box.append(el('h2', 'today-title', `Üle piiri (${over.length})`), list);
    } else if (data.rows.some((r) => r.limit)) {
      const ok = stateBox('ok', 'Ükski arvestatud toode ei ole üle piiri.'); ok.id = 'margins-ok'; box.append(ok);
    }
    const rest = data.rows.filter((r) => !r.over && !r.no_price.length);
    if (rest.length) box.append(el('h2', 'today-title', over.length ? 'Ülejäänud tooted' : 'Tooted'), table(rest, data, body));
    box.append(...unknown(data));
    if (!data.rows.length && !data.no_recipe.length) box.append(stateBox('empty', 'Müügil olevaid tooteid veel pole.'));
    body.replaceChildren(box);
  }

  const done = async (body, text) => { st.msg = text; announce(text); await render(body); };
  const saveLimit = (limit_bp, where = {}) => call('/api/v1/pricing/cost-limits', { method: 'PUT', body: { limit_bp, ...where } });

  /** "30" -> 3000, "" -> null (no limit), anything else -> undefined. */
  function limitOf(input) {
    const text = input.value.trim().replace(/\s*%$/, '');
    if (!text) return null;
    return /^\d{1,3}$/.test(text) && Number(text) >= 1 && Number(text) <= 100 ? Number(text) * 100 : undefined;
  }
  function limitInput(id, bp, key, placeholder) {
    const input = el('input'); input.id = id; input.inputMode = 'numeric'; input.autocomplete = 'off'; input.maxLength = 5;
    input.value = bp == null ? '' : String(bp / 100); input.placeholder = placeholder;
    return drafts.hold(input, key);
  }

  function limitForms(data, body) {
    if (!data.can_change) {
      return [el('p', 'muted', `${data.limit_bp == null ? 'Üldist piiri ei ole pandud.' : `Tooraine võib võtta kuni ${pct(data.limit_bp)} hinnast.`} `
        + 'Piire ja hindu muudab omanik või kõigi kohtade juhataja.')];
    }
    const msg = el('div'); msg.setAttribute('role', 'alert');
    const all = limitInput('cost-limit', data.limit_bp, 'limit/all', 'nt 30');
    const hint = el('small', 'muted'); hint.id = 'cost-limit-hint';
    const tell = () => { const bp = limitOf(all); hint.textContent = bp ? `Muuks jääb hinnast vähemalt ${pct(10000 - bp)}.` : 'Tühi: piiri ei ole.'; };
    all.addEventListener('input', tell); tell();
    const save = button('Salvesta piir', 'primary-btn', 'cost-limit-save', async () => {
      const bp = limitOf(all);
      if (bp === undefined) { refuse(msg, 'Kirjuta täisarv 1 kuni 100.', all); return; }
      try { await saveLimit(bp); drafts.drop('limit/'); await done(body, bp ? `Piir on ${pct(bp)}.` : 'Üldine piir on ära võetud.'); }
      catch (e) { refuse(msg, errText(e), all); }
    });
    enterPresses([all], save);
    const form = el('div', 'margin-limit');
    form.append(field('Tooraine võib võtta kuni, % hinnast', all), save, drafts.mark('limit/'), hint);
    return data.groups.length ? [form, msg, groupForm(data, body)] : [form, msg];
  }

  function groupForm(data, body) {
    const det = el('details', 'margin-groups'); det.id = 'group-limits';
    det.open = data.groups.some((g) => g.limit_bp != null) || drafts.has('groups/');
    det.append(el('summary', null, 'Rühmal oma piir (nt joogid)'),
      el('p', 'muted', 'Tühi lahter: kehtib ülemrühma piir või üldine piir.'));
    const msg = el('div'); msg.setAttribute('role', 'alert');
    const grid = el('div', 'margin-group-grid');
    const inputs = data.groups.map((g) => {
      const input = limitInput(`group-limit-${g.id}`, g.limit_bp, `groups/${g.id}`, '—');
      grid.append(field(`${g.name}, %`, input)); return [g, input];
    });
    const save = button('Salvesta rühmade piirid', 'primary-btn', 'group-limits-save', async () => {
      const wanted = inputs.map(([g, input]) => [g, input, limitOf(input)]);
      const wrong = wanted.find(([, , bp]) => bp === undefined);
      if (wrong) { refuse(msg, `${wrong[0].name}: kirjuta täisarv 1 kuni 100 või jäta tühjaks.`, wrong[1]); return; }
      const changed = wanted.filter(([g, , bp]) => bp !== g.limit_bp);
      if (!changed.length) { refuse(msg, 'Ühtegi piiri ei muudetud.'); return; }
      try { for (const [g, , bp] of changed) await saveLimit(bp, { group_id: g.id }); } catch (e) { refuse(msg, errText(e)); return; }
      drafts.drop('groups/');
      await done(body, 'Rühmade piirid on salvestatud.');
    });
    enterPresses(inputs.map(([, input]) => input), save);
    det.append(grid, save, drafts.mark('groups/'), msg);
    return det;
  }

  const limitText = (l) => (l == null ? '—' : `${pct(l.bp)}${l.from === 'group' ? ` (${l.name})` : l.from === 'product' ? ' (oma piir)' : ''}`);
  const nameOf = (r) => `${r.name}${r.price_list ? ` · ${r.price_list}` : ''}`;

  function card(r, data, body) {
    const li = el('li', 'margin-card'); li.dataset.product = String(r.product_id); li.dataset.list = r.price_list_id ?? 'base';
    const say = (cls, text) => { const p = el('p', cls, text); li.append(p); return p; };
    const name = el('strong'); name.append(button(nameOf(r), 'link-btn row-link', null, () => openProduct(r.product_id))); li.append(name);
    say('margin-now', `Hind ${formatEuro(r.price_cents)}, tooraine ${formatEuro(r.cost_cents)} ehk ${pct(r.cost_bp)}. Piir ${limitText(r.limit)}.`);
    if (r.next_cost_cents != null) say('margin-next', `Viimase ostuhinnaga läheb tooraine maksma ${formatEuro(r.next_cost_cents)} ehk ${pct(r.next_bp)}.`);
    for (const w of r.why) {
      const up = Math.round((w.now_micro - w.before_micro) * 100 / w.before_micro);
      say('margin-why', `${w.name} kallines: ${unitPrice(w.before_micro)} → ${unitPrice(w.now_micro)} / ${UOM_ET[w.uom] || w.uom}${up ? ` (+${up} %)` : ''}. Dokument ${w.doc_no}, ${day(w.doc_date)}.`);
    }
    if (r.place) say('muted', `Arvestatud on koht, kus kulu on suurim: ${r.place}.`);
    const waits = r.pending; const coming = r.coming;
    if (waits) say('margin-waits', `Hind ${formatEuro(waits.price_cents)} ootab teise inimese kinnitust${waits.enough ? '.' : ', aga jääb piirile alla.'}`);
    if (coming) say('margin-waits', `Alates ${day(coming.valid_from)} kehtib hind ${formatEuro(coming.price_cents)}${coming.enough ? '.' : ', aga see jääb piirile alla.'}`);
    if (!data.can_change) { say('margin-need', `Piirile vastab hind alates ${formatEuro(r.needed_cents)}.`); return li; }
    if (waits?.enough || coming?.enough) return li;
    const key = `price/${r.product_id}/${r.price_list_id ?? 'base'}`;
    const msg = el('div'); msg.setAttribute('role', 'alert');
    const price = el('input', 'margin-price'); price.inputMode = 'decimal'; price.autocomplete = 'off'; price.value = centsToInput(r.needed_cents);
    drafts.hold(price, key);
    const send = button('Esita hind', 'primary-btn margin-send', null, async () => {
      const cents = parseEuroInput(price.value);
      if (cents === null) { refuse(msg, 'Kirjuta hind, nt 9,40.', price); return; }
      if (cents === r.price_cents) { refuse(msg, 'See on praegune hind.', price); return; }
      try {
        await call('/api/v1/pricing/prices', { method: 'POST', body: { product_id: r.product_id, price_list_id: r.price_list_id, price_cents: cents,
          reason: `Tooraine ${pct(Math.max(r.cost_bp, r.next_bp || 0))} hinnast, piir ${pct(r.limit.bp)}` } });
      } catch (e) { refuse(msg, errText(e), price); return; }
      drafts.drop(key);
      await done(body, `${nameOf(r)}: hind ${formatEuro(cents)} ootab teise inimese kinnitust.`);
    });
    const own = Math.ceil(Math.max(r.cost_bp, r.next_bp || 0) / 100) * 100;
    const keep = button('Jäta hind nii', 'secondary-btn margin-keep', null, async () => {
      try { await saveLimit(own, { product_id: r.product_id }); } catch (e) { refuse(msg, errText(e)); return; }
      drafts.drop(key);
      await done(body, `${r.name}: hind jääb. Selle toote oma piir on nüüd ${pct(own)}; hoiatame, kui kulu läheb sellest suuremaks.`);
    });
    enterPresses([price], send);
    const form = el('div', 'margin-form'); form.append(field(`Uus hind, € (piirile vastab alates ${centsToInput(r.needed_cents)})`, price), send, keep);
    li.append(form, msg);
    return li;
  }

  function table(rows, data, body) {
    const box = el('div', 'report-scroll'); const tb = el('table', 'sales-table stock-rows margins-rest'); tb.id = 'margins-rest';
    const heads = [['Toode'], ['Hind', 1], ['Tooraine', 1], ['Osa hinnast', 1], ['Piir', 1]];
    const hr = el('tr'); for (const [h, num] of heads) { const th = el('th', num ? 'num' : null, h); th.scope = 'col'; hr.append(th); }
    const thead = el('thead'); thead.append(hr); const list = el('tbody');
    for (const r of rows) {
      const tr = el('tr'); tr.dataset.product = String(r.product_id); tr.dataset.group = r.group || 'Rühmata';
      const cells = [nameOf(r), formatEuro(r.price_cents), formatEuro(r.cost_cents), pct(r.cost_bp), limitText(r.limit)];
      cells.forEach((text, i) => { const td = el('td', i ? 'num' : null, text); td.dataset.label = heads[i][0]; tr.append(td); });
      tr.firstChild.replaceChildren(button(nameOf(r), 'link-btn row-link', null, () => openProduct(r.product_id)));
      if (r.limit?.from === 'product' && data.can_change) {
        const msg = el('div'); msg.setAttribute('role', 'alert');
        tr.lastChild.append(button('Võta oma piir ära', 'secondary-btn margin-own-off', null, async () => {
          try { await saveLimit(null, { product_id: r.product_id }); } catch (e) { refuse(msg, errText(e)); return; }
          await done(body, `${r.name}: kehtib jälle üldine või rühma piir.`);
        }), msg);
      }
      list.append(tr);
    }
    tb.append(thead, list); makeList(tb, { find: 'otsi toodet' }); box.append(tb);
    return box;
  }

  /** What cannot be said is said: which purchase price or recipe is missing. */
  function unknown(data) {
    const out = [];
    const blind = data.rows.filter((r) => r.no_price.length);
    if (blind.length) {
      const list = el('ul', 'today-list'); list.id = 'margins-no-price';
      for (const r of blind) list.append(el('li', null, `${nameOf(r)}: ostuhind puudub (${r.no_price.join(', ')})${r.place ? `, ${r.place}` : ''}`));
      out.push(el('h2', 'today-title', 'Kulu ei ole teada'), el('p', 'muted', 'Neid ei hinnata enne, kui puuduva kauba ostuarve on sisestatud.'), list);
    }
    if (data.no_recipe.length) {
      const det = el('details'); det.id = 'margins-no-recipe';
      const list = el('ul', 'today-list'); for (const name of data.no_recipe) list.append(el('li', null, name));
      det.append(el('summary', null, `Retsepti või laokaubata tooted (${data.no_recipe.length})`), list);
      out.push(det);
    }
    return out;
  }

  return { render };
}
