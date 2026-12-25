// AXAR ONE — office: products and prices from a CSV file and back.
//
// Download, change in a spreadsheet, choose the file, look at what would change,
// load it. The server decides everything; this screen shows its plan and sends
// back the plan's hash, so exactly the shown changes are made or none.
// Prices become proposals: a second person approves them.
import { formatEuro } from '../one/format.mjs';
import { press } from './once.mjs';

const ACTION_ET = { error: 'VIGA', new: 'Uus', change: 'Muutub', same: 'Sama' };

export function createCatalogFile({ call, el, stateBox, announce, button, field, errText }) {
  let done = null;                                 // the last result, shown after the screen is drawn again

  // A spreadsheet in Estonian Windows saves Windows-1257, others UTF-8. UTF-8 text is recognised for sure.
  async function readText(file) {
    const bytes = await file.arrayBuffer();
    try { return new TextDecoder('utf-8', { fatal: true }).decode(bytes); }
    catch { return new TextDecoder('windows-1257').decode(bytes); }
  }

  function box(refresh) {
    const wrap = el('section', 'cat-box'); wrap.id = 'cat-file';
    const out = el('div'); out.id = 'cat-file-out'; out.setAttribute('role', 'status');
    const input = el('input'); input.type = 'file'; input.id = 'cat-file-input'; input.accept = '.csv,.txt,text/csv';
    press(input, 'change', async () => {
      const file = input.files[0];
      if (!file) return;
      input.disabled = true; done = null;
      out.replaceChildren(el('p', 'muted-p', 'Loen faili…'));
      try {
        if (/\.(xlsx?|ods|numbers)$/i.test(file.name)) {
          out.replaceChildren(stateBox('error', 'See on tabelifail. Salvesta see tabeliprogrammis CSV-failina ja vali uuesti.'));
          return;
        }
        if (file.size > 2_000_000) { out.replaceChildren(stateBox('error', 'Fail on liiga suur. Jaga see väiksemateks failideks.')); return; }
        await show(await readText(file));
      } catch (e) { out.replaceChildren(stateBox('error', errText(e))); }
      finally { input.disabled = false; input.value = ''; }     // the same file may be chosen again after a correction
    });
    const load = button('Laadi tooted alla (CSV)', 'secondary-btn', 'cat-file-download', async () => {
      try {
        const { data } = await call('/api/v1/catalog/export');
        const url = URL.createObjectURL(new Blob([data], { type: 'text/csv;charset=utf-8' }));
        const a = el('a'); a.href = url; a.download = 'tooted.csv';
        document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(url);
        announce('CSV laaditud');
      } catch (e) { out.replaceChildren(stateBox('error', errText(e))); }
    });
    wrap.append(el('div', 'section-label', 'Tooted ja hinnad failist'),
      el('p', 'muted', 'Laadi tooted alla, muuda tabelis ja vali fail siin. Enne sisselugemist näed kõiki muudatusi. Tühi lahter jätab olemasoleva toote välja muutmata. Hinnad on põhihinnad koos käibemaksuga ja vajavad teise inimese kinnitust.'),
      load, field('CSV-fail', input), out);
    if (done) { out.append(done); done = null; }

    async function show(text) {
      const { data: plan } = await call('/api/v1/catalog/import/preview', { method: 'POST', body: { text } });
      const c = plan.counts;
      const parts = [el('p', null, `Uusi ${c.new} · muutub ${c.change} · samaks jääb ${c.same}${c.error ? ` · vigaseid ${c.error}` : ''}`)];
      if (plan.ignored_columns.length) parts.push(stateBox('unconfirmed', `Neid veerge ei loeta: ${plan.ignored_columns.join(', ')}.`));
      if (plan.new_groups.length) parts.push(el('p', null, `Lisatakse rühmad: ${plan.new_groups.join(', ')}.`));
      if (c.error) parts.push(stateBox('error', 'Paranda vigased read failis ja vali fail uuesti. Seni ei loeta midagi sisse.'));
      const rows = plan.rows.filter((r) => r.action !== 'same' || r.notes.length);
      rows.sort((a, b) => (b.action === 'error') - (a.action === 'error') || a.line - b.line);
      if (rows.length) parts.push(table(rows));
      if (!c.error && c.new + c.change) {
        const go = button(`Loe sisse ${c.new + c.change} toodet`, 'primary-btn', 'cat-file-apply', async () => {
          input.disabled = true;
          try {
            const { data } = await call('/api/v1/catalog/import', { method: 'POST', body: { text, hash: plan.hash } });
            done = stateBox('ok', `Sisse loetud: uusi ${data.counts.new}, muudetud ${data.counts.change}.${data.prices ? ` Teise inimese kinnitust ootab ${data.prices} hinda.` : ''}`);
            announce('Tooted loetud sisse'); await refresh();
          } catch (e) {
            if (e.status === 0) {                  // the answer was lost: the products say whether it was done
              out.replaceChildren(stateBox('error', 'Server ei vastanud, tulemus pole teada. Vali fail uuesti: mis jõudis kohale, on seal märgitud samaks.'));
            } else if (e.status === 409) {
              await show(text);
              out.prepend(stateBox('unconfirmed', 'Tooted või hinnad olid vahepeal muutunud. Midagi ei loetud sisse. Vaata uus eelvaade üle.'));
            } else out.prepend(stateBox('error', errText(e)));
          } finally { input.disabled = false; }
        });
        parts.push(go);
      } else if (!c.error) parts.push(stateBox('ok', 'Failis on kõik sama, mis praegu. Midagi pole sisse lugeda.'));
      out.replaceChildren(...parts);
    }
    return wrap;
  }

  function table(rows) {
    const holder = el('div', 'report-scroll');
    const t = el('table', 'report-table'); t.id = 'cat-file-plan';
    const head = el('tr');
    for (const h of ['Rida', 'Toode', 'Mis juhtub']) { const th = el('th', null, h); th.scope = 'col'; head.append(th); }
    const thead = el('thead'); thead.append(head);
    const body = el('tbody');
    for (const r of rows) {
      const tr = el('tr', r.action === 'error' ? 'plan-error' : null); tr.dataset.line = String(r.line); tr.dataset.action = r.action;
      const name = el('th', null, r.name || '—'); name.scope = 'row'; name.append(el('small', null, r.sku || 'tootenumber puudub'));
      const what = el('td'); what.append(el('strong', null, ACTION_ET[r.action]));
      const li = (text) => what.append(el('div', null, text));
      for (const x of r.errors) li(x);
      if (r.price_after_cents != null) li(r.price_before_cents == null ? `hind ${formatEuro(r.price_after_cents)}` : `hind ${formatEuro(r.price_before_cents)} → ${formatEuro(r.price_after_cents)}`);
      if (r.action !== 'error') for (const x of r.changes) li(r.action === 'new' ? `${x.field}: ${x.after}` : `${x.field}: ${x.before || 'puudub'} → ${x.after}`);
      for (const x of r.notes) li(x);
      tr.append(el('td', null, String(r.line)), name, what); body.append(tr);
    }
    t.append(thead, body); holder.append(t);
    return holder;
  }

  return { box };
}
