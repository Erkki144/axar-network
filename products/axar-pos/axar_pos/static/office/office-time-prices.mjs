// AXAR ONE — office: a price that holds between two times (time_prices.py, docs/AJAHINNAD_K7.md, owner 30.12).
//
// On the product's own card: one form for a new one and for a change, with weekdays already chosen. What waits for the
// second person stands beside the other waiting prices. Nothing reaches a till before it is approved.
import { centsToInput, formatEuro, parseEuroInput } from '../one/format.mjs';
import { enterPresses, wrongField } from './fill.mjs';
import { saveBar } from './save-bar.mjs';

const DAYS = [['E', 'esmaspäev'], ['T', 'teisipäev'], ['K', 'kolmapäev'], ['N', 'neljapäev'], ['R', 'reede'], ['L', 'laupäev'], ['P', 'pühapäev']];
const WEEKDAYS = 31, WEEKEND = 96, EVERY_DAY = 127;
const clock = (m) => `${String(Math.floor(m / 60)).padStart(2, '0')}.${String(m % 60).padStart(2, '0')}`;
const field24 = (m) => clock(m % 1440).replace('.', ':');
const minutes = (text) => { const m = /^(\d{1,2}):(\d{2})/.exec(text); return m ? Number(m[1]) * 60 + Number(m[2]) : null; };
const daysText = (n) => (n === EVERY_DAY ? 'iga päev' : n === WEEKDAYS ? 'E–R' : n === WEEKEND ? 'L–P' : DAYS.filter((_, i) => n >> i & 1).map(([d]) => d).join(' '));
const dateText = (d) => d.split('-').reverse().join('.');
const hours = (v) => `${clock(v.from_minute)}–${clock(v.to_minute)}${v.to_minute && v.to_minute <= v.from_minute ? ' (järgmisel päeval)' : ''}`;
const said = (v) => [daysText(v.days), hours(v), v.first_day && `alates ${dateText(v.first_day)}`, v.last_day && `kuni ${dateText(v.last_day)}`].filter(Boolean).join(' · ');
const SAID = [
  [/overlaps (\d+) ([\d.]+)-([\d.]+) (\d+) (\w+)/, (m) => `Samal ajal kehtib juba teine ajahind: ${formatEuro(Number(m[4]))}, ${daysText(Number(m[1]))} ${m[2]}–${m[3]}${m[5] === 'draft' ? ' (ootab kinnitust)' : ''}. Muuda seda või vali teine aeg.`],
  [/the product is not on sale/, () => 'Toode ei ole müügil.'],
  [/has no price of its own/, () => 'Vaba summaga tootel ei ole oma hinda, seepärast ei saa sel olla ajahinda.'],
  [/choose one of the product's variants/, () => 'Sellel tootel on variandid. Ava variandi enda kaart ja pane ajahind sinna.'],
  [/the product is not sold there/, () => 'Toodet ei müüda seal või tal ei ole veel kinnitatud hinda.'],
  [/the last day is over/, () => 'Lõppkuupäev on möödas või enne algust.'],
  [/none of the chosen days/, () => 'Valitud kuupäevade vahele ei jää ühtegi valitud nädalapäeva.'],
  [/needs a start and another end/, () => 'Algus ja lõpp ei saa olla sama kellaaeg.'],
  [/keeps its place/, () => 'Ajahinna müügikohta ei muudeta. Lõpeta see ja tee uus.'],
  [/another person's proposal waits|another proposal in its place waits/, () => 'Selle ajahinna kohta ootab juba muudatus. Otsusta enne see.'],
  [/changed meanwhile|already decided|not in use/, () => 'See ajahind on vahepeal muutunud. Vaata uuesti.'],
  [/four eyes/, () => 'Ajahinna kinnitab teine inimene kui see, kes selle esitas.'],
  [/every place is changed by/, () => 'Kõigi kohtade ajahinda muudab omanik või kõigi kohtade juhataja.'],
  [/own place only/, () => 'Ajahinna saad panna ainult oma kohale.'],
  [/not found/, () => 'Seda enam ei ole. Ava vaade uuesti.'],
];

export function createTimePrices({ call, wholeCompany, el, stateBox, announce, button, field, errText: plainErr }) {
  const errText = (e) => { for (const [re, say] of SAID) { const m = re.exec(e.message || ''); if (m) return say(m); } return plainErr(e); };
  const placeOf = (v) => (v.location_id == null ? 'kõik kohad' : v.place_name);
  const step = (v, what) => call(`/api/v1/pricing/time-prices/${v.id}/${what}`, { method: 'POST', body: {} });
  const line = (v, ...lead) => el('span', 'muted', [...lead, said(v), placeOf(v), v.usual_cents == null ? '' : `muidu ${formatEuro(v.usual_cents)}`].filter(Boolean).join(' · '));

  /** What waits for the second person, for the page where the other prices are approved. */
  async function pending(redraw) {
    const box = el('section', 'cat-box'); box.id = 'time-pending'; box.hidden = true;
    const draw = async (note) => {
      let rows;
      try { rows = (await call('/api/v1/pricing/time-prices')).data.filter((v) => v.status === 'draft' && (wholeCompany() || v.own)); }
      catch (e) { box.hidden = false; box.replaceChildren(stateBox('error', errText(e))); return; }
      box.hidden = !rows.length && !note;
      const msg = el('div'); msg.setAttribute('role', 'status'); if (note) msg.append(note);
      box.replaceChildren(el('div', 'section-label', `Kinnitamist ootavad ajahinnad (${rows.length})`), msg);
      const ul = el('ul', 'disc-list');
      for (const v of rows) {
        const li = el('li'); li.dataset.timePrice = v.id;
        li.append(el('strong', null, v.product_name), el('strong', 'num', formatEuro(v.price_cents)), line(v, `esitas ${v.own ? 'sina' : v.by}`));
        const act = (text, cls, what, done) => button(text, cls, null, async () => {
          try { await step(v, what); announce(done); if (redraw) redraw(); await draw(stateBox('ok', done)); } catch (e) {
            // Without an answer the row stays: the same press again gets the answer of the first one.
            if (e.status) await draw(stateBox('error', errText(e))); else msg.replaceChildren(stateBox('error', errText(e)));
          }
        });
        const acts = el('div', 'q-actions');
        if (v.own) acts.append(el('span', 'muted', 'Kinnitab teine inimene.'), act('Võta tagasi', 'secondary-btn', 'reject', `${v.product_name}: ajahind on tagasi võetud.`));
        else acts.append(act('Kinnita', 'primary-btn', 'approve', `${v.product_name} ${formatEuro(v.price_cents)} on kinnitatud. Kassad vahetavad hinda ise õigel ajal.`),
          act('Lükka tagasi', 'secondary-btn', 'reject', `${v.product_name}: ajahind on tagasi lükatud.`));
        li.append(acts); ul.append(li);
      }
      box.append(ul);
    };
    await draw();
    return box;
  }

  /** The product card's part. It loads itself; the form opens by a press, so the card stays short. */
  function card(p) {
    const box = el('div'); box.id = 'time-prices';
    let data = null, open = null;                               // open: null | 'new' | the one being changed
    const head = () => el('div', 'section-label', 'Hind kellaaja järgi');
    async function load(note) {
      try { ({ data } = await call(`/api/v1/pricing/products/${p.id}/time-prices`)); }
      catch (e) { box.replaceChildren(head(), stateBox('error', errText(e)), button('Proovi uuesti', 'secondary-btn', null, () => load())); return; }
      open = null; draw(note);
    }
    const mayAdd = () => !data.refused && (wholeCompany() || data.places.some((x) => x.yours && x.usual_cents != null));
    function draw(note) {
      const ul = el('ul', 'disc-list'), msg = el('div'); msg.id = 'time-msg'; msg.setAttribute('role', 'status'); if (note) msg.append(note);
      for (const v of data.rows) {
        const li = el('li'); li.dataset.timePrice = v.id;
        const state = v.status === 'draft' ? `ootab kinnitust, esitas ${v.own ? 'sina' : v.by}` : v.holds_now ? 'kehtib praegu' : '';
        li.append(el('strong', 'num', formatEuro(v.price_cents)), line(v, state));
        const mine = v.yours && (wholeCompany() || v.location_id != null), acts = el('div', 'q-actions');
        const act = (text, what, done) => button(text, 'secondary-btn', null, async () => {
          if (what === 'end' && !window.confirm(`Lõpeta ajahind ${formatEuro(v.price_cents)} kohe? Tagasi saab selle ainult uuesti esitades ja teise inimese kinnitusega.`)) return;
          try { await step(v, what); announce(done); await load(stateBox('ok', done)); } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
        });
        if (mine && (v.status === 'approved' || v.own)) acts.append(button('Muuda', 'secondary-btn', null, () => { open = v; draw(); box.querySelector('#time-price').focus(); }));
        if (mine && v.status === 'approved') acts.append(act('Lõpeta', 'end', 'Ajahind on lõpetatud. Kassas kehtib jälle tavaline hind.'));
        else if (mine) acts.append(act(v.own ? 'Võta tagasi' : 'Lükka tagasi', 'reject', v.own ? 'Ajahind on tagasi võetud.' : 'Ajahind on tagasi lükatud.'));
        if (acts.childNodes.length) li.append(acts);
        ul.append(li);
      }
      const add = button('Lisa ajahind', 'secondary-btn', 'time-add', () => { open = 'new'; draw(); box.querySelector('#time-price').focus(); });
      box.replaceChildren(head(), el('p', 'muted', data.refused ? errText({ message: data.refused })
        : 'Teine hind kindlatel päevadel ja tundidel, näiteks supp lõuna ajal. Kassa vahetab hinda ise ja muud soodustust sellele ei lisata.'),
      ...(data.rows.length ? [ul] : []), ...(open ? [form(open === 'new' ? null : open)] : mayAdd() ? [add] : []), msg);
    }

    function form(v) {
      const wrap = el('div'); wrap.id = 'time-form';
      const price = el('input'); price.id = 'time-price'; price.inputMode = 'decimal'; price.maxLength = 10; price.autocomplete = 'off'; price.placeholder = 'nt 4,90'; price.value = v ? centsToInput(v.price_cents) : '';
      const time = (id, m) => { const i = el('input'); i.type = 'time'; i.id = id; i.value = field24(m); return i; };
      const from = time('time-from', v?.from_minute ?? 660), to = time('time-to', v?.to_minute ?? 840);
      const date = (id, x) => { const i = el('input'); i.type = 'date'; i.id = id; i.value = x || ''; return i; };
      const first = date('time-first', v?.first_day), last = date('time-last', v?.last_day);
      const place = el('select'); place.id = 'time-place'; place.disabled = Boolean(v);
      for (const [k, t] of [...(wholeCompany() ? [['', 'Kõik kohad']] : []), ...data.places.filter((x) => x.yours && x.usual_cents != null).map((x) => [String(x.id), x.name])]) { const o = el('option', null, t); o.value = k; place.append(o); }
      if (v) place.value = v.location_id == null ? '' : String(v.location_id);
      let on = v?.days ?? WEEKDAYS;
      const days = el('div', 'combo-days'); days.setAttribute('role', 'group'); days.setAttribute('aria-label', 'Päevad');
      DAYS.forEach(([short, long], i) => {
        const paint = () => { const yes = Boolean(on >> i & 1); b.setAttribute('aria-pressed', String(yes)); b.classList.toggle('active', yes); };
        const b = button(short, 'menu-tab', null, () => { on ^= 1 << i; paint(); says(); }); b.setAttribute('aria-label', long); paint(); days.append(b);
      });
      const sum = el('p'); sum.id = 'time-sum'; sum.setAttribute('role', 'status');
      const usual = () => (place.value ? data.places.find((x) => String(x.id) === place.value)?.usual_cents : data.usual_cents ?? data.places.find((x) => x.usual_cents != null)?.usual_cents);
      const window = () => { const a = minutes(from.value), b = minutes(to.value); return a == null || b == null ? null : { from_minute: a, to_minute: b === 0 ? 1440 : b }; };
      function says() {
        const cents = parseEuroInput(price.value), w = window(), was = usual();
        const dearer = Boolean(cents) && was != null && cents > was;
        sum.classList.toggle('combo-bad', dearer);
        sum.textContent = [was == null ? '' : `Tavaline hind ${formatEuro(was)}.`, !cents || !w ? '' : `${daysText(on) || 'Ühelgi päeval'} ${hours(w)} maksab ${formatEuro(cents)}.`,
          dearer ? 'NB! See on tavalisest hinnast kallim.' : ''].filter(Boolean).join(' ');
      }
      const msg = el('div'); msg.setAttribute('role', 'alert');
      const refuse = (text, input) => { msg.replaceChildren(stateBox('error', text)); if (input) wrongField(input); };
      const save = button('Saada kinnitamiseks', 'primary-btn', 'time-save', async () => {
        const cents = parseEuroInput(price.value), w = window();
        if (!cents) { refuse('Kirjuta hind, näiteks 4,90.', price); return; }
        if (!on) { refuse('Vali vähemalt üks päev.'); return; }
        if (!w) { refuse('Kirjuta algus ja lõpp, näiteks 11:00 ja 14:00.', minutes(from.value) == null ? from : to); return; }
        if (last.value && first.value && last.value < first.value) { refuse('Lõppkuupäev on enne algust.', last); return; }
        try {
          await call(`/api/v1/pricing/products/${p.id}/time-prices`, { method: 'POST', body: { ...w, price_cents: cents, days: on,
            location_id: place.value ? Number(place.value) : null, first_day: first.value || null, last_day: last.value || null, replaces_id: v?.id || null } });
          const done = `${formatEuro(cents)} ${daysText(on)} ${hours(w)} ootab teise inimese kinnitust.${v?.status === 'approved' ? ' Seni kehtib senine ajahind.' : ''}`;
          announce(done); await load(stateBox('ok', done));
        } catch (e) { refuse(errText(e)); }
      });
      enterPresses([price], save);
      for (const e of ['input', 'change']) wrap.addEventListener(e, () => { msg.replaceChildren(); says(); });
      const when = el('div', 'inv-field'); when.append(el('span', null, 'Päevad'), days);
      const fields = el('div', 'cat-form'); fields.append(field('Hind sel ajal (€)', price), field('Kell alates', from), field('Kell kuni', to), when, field('Müügikoht', place));
      const more = el('details'); more.open = Boolean(v?.first_day || v?.last_day);
      const dates = el('div', 'cat-form'); dates.append(field('Esimene päev', first), field('Viimane päev', last)); more.append(el('summary', null, 'Ainult kindlatel kuupäevadel'), dates);
      const bar = saveBar(save); bar.append(button('Loobu', 'secondary-btn', 'time-cancel', () => { open = null; draw(); }));
      wrap.append(fields, more, sum, msg, bar); says();
      return wrap;
    }
    box.append(head(), el('p', 'muted-p', 'Laadin…')); load();
    return box;
  }
  return { card, pending };
}
