// AXAR ONE — office: tables and the floor map of each place (owner 09.12, "saalikaart").
//
// The office draws the room as a grid: tap a table, then tap an empty square to move it
// there; tap an empty square to add a table on it. Seats, name and on/off are edited on the
// selected table. The till shows the tables where they stand. The server validates every
// change (one table per square, a table with an open bill stays on) and audits it.

const MAX_ROWS = 20, MAX_COLS = 12;

export function createTablesOffice({ call, el, stateBox, announce, button, field, errText }) {
  const st = { tables: [], places: [], sel: null, add: null, msg: null };

  async function load() {
    // Button audit 13.12: every place from "Kohad ja kassad", also one without tills yet.
    const [{ data: tables }, { data: locs }] = await Promise.all([call('/api/v1/admin/tables'), call('/api/v1/admin/locations')]);
    st.tables = tables;
    st.places = locs.locations.map(({ id, code, name }) => ({ id, code, name }));
  }

  async function render(body) {
    body.replaceChildren(el('p', 'muted-p', 'Laadin…'));
    try { await load(); } catch (e) { body.replaceChildren(stateBox('error', errText(e))); return; }
    body.replaceChildren(el('div', 'section-label', 'Lauad ja saalikaart'),
      el('p', 'muted', 'Puuduta lauda ja siis tühja ruutu, et laud sinna tõsta. Puuduta tühja ruutu, et sinna uus laud lisada. ' +
        'Kassa näitab laudu samas kohas ja värviga: köögis, valmis – vii lauda, osaliselt tasutud.'));
    if (st.msg) { body.append(stateBox(st.msg[0], st.msg[1])); st.msg = null; }
    for (const p of st.places) body.append(placeBox(p, body));
  }

  const done = async (body, text) => { st.msg = ['ok', text]; announce(text); await render(body); };

  function placeBox(p, body) {
    const box = el('section', 'floor-place'); box.dataset.location = String(p.id);
    const mine = st.tables.filter((t) => t.location_id === p.id);
    const placed = mine.filter((t) => t.active && t.map_row && t.map_col);
    const rows = Math.min(MAX_ROWS, Math.max(3, ...placed.map((t) => t.map_row + 1)));
    const cols = Math.min(MAX_COLS, Math.max(4, ...placed.map((t) => t.map_col + 1)));
    box.append(el('h3', null, p.name));
    const msg = el('div'); msg.setAttribute('role', 'status');
    const grid = el('div', 'floor-grid'); grid.style.gridTemplateColumns = `repeat(${cols}, minmax(64px, 1fr))`;
    grid.setAttribute('aria-label', `Saalikaart: ${p.name}`);
    const sel = st.tables.find((t) => t.id === st.sel && t.location_id === p.id);
    for (let r = 1; r <= rows; r += 1) {
      for (let c = 1; c <= cols; c += 1) {
        const t = placed.find((x) => x.map_row === r && x.map_col === c);
        const cell = t
          ? button(`${t.name}${t.seats ? ` · ${t.seats}` : ''}`, `floor-cell table${t.id === st.sel ? ' selected' : ''}`, null, () => { st.sel = t.id === st.sel ? null : t.id; st.add = null; render(body); })
          : button(sel ? '↘' : '+', 'floor-cell empty', null, async () => {
            if (sel) {
              try { await call(`/api/v1/admin/tables/${sel.id}`, { method: 'PUT', body: { map_row: r, map_col: c } }); st.sel = null; await done(body, `${sel.name} tõstetud: rida ${r}, veerg ${c}`); }
              catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
            } else { st.add = { location: p.id, r, c }; render(body); }
          });
        cell.dataset.row = String(r); cell.dataset.col = String(c);
        cell.setAttribute('aria-label', t ? `${t.name}, rida ${r}, veerg ${c}` : `${sel ? `Tõsta ${sel.name} siia` : 'Lisa laud'}: rida ${r}, veerg ${c}`);
        grid.append(cell);
      }
    }
    box.append(grid, msg);
    const off = mine.filter((t) => !(t.active && t.map_row && t.map_col));
    if (off.length) {
      const list = el('div', 'floor-unplaced');
      list.append(el('small', 'muted', 'Kaardil pole:'));
      for (const t of off) {
        list.append(button(`${t.name}${t.active ? '' : ' (väljas)'}`, `secondary-btn floor-chip${t.id === st.sel ? ' selected' : ''}`, null, () => { st.sel = t.id === st.sel ? null : t.id; st.add = null; render(body); }));
      }
      box.append(list);
    }
    if (sel) box.append(editForm(sel, body));
    else if (st.add?.location === p.id) box.append(addForm(p, st.add, body));
    return box;
  }

  function num(value, max, cls) {
    const i = el('input'); i.type = 'number'; i.min = '1'; i.max = String(max); i.step = '1'; i.inputMode = 'numeric';
    i.value = value == null ? '' : String(value); i.className = cls; return i;
  }
  const seatsOf = (i) => (i.value.trim() === '' ? null : Number(i.value));

  function editForm(t, body) {
    const wrap = el('div', 'floor-edit'); wrap.dataset.table = t.code;
    const name = el('input'); name.value = t.name; name.maxLength = 100; name.className = 'table-edit-name';
    const seats = num(t.seats, 50, 'table-edit-seats');
    const msg = el('div'); msg.setAttribute('role', 'status');
    const save = async (patch, text) => {
      try { await call(`/api/v1/admin/tables/${t.id}`, { method: 'PUT', body: patch }); st.sel = null; await done(body, text); }
      catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
    };
    wrap.append(el('div', 'section-label', `${t.name} (${t.code})`),
      el('p', 'muted', t.active ? 'Tõstmiseks puuduta kaardil tühja ruutu.' : 'Laud on välja lülitatud: kassa seda ei näita.'),
      field('Nimi', name), field('Kohti', seats),
      button('Salvesta', 'primary-btn table-save', null, () => {
        const s = seatsOf(seats);
        if (!name.value.trim()) { msg.replaceChildren(stateBox('error', 'Sisesta laua nimi.')); return; }
        if (s !== null && (!Number.isInteger(s) || s < 1 || s > 50)) { msg.replaceChildren(stateBox('error', 'Kohti on 1–50 või jäta tühjaks.')); return; }
        save({ name: name.value.trim(), seats: s }, `${name.value.trim()} salvestatud`);
      }));
    if (t.map_row) wrap.append(button('Eemalda kaardilt', 'secondary-btn table-unplace', null, () => save({ map_row: null, map_col: null }, `${t.name} eemaldatud kaardilt`)));
    wrap.append(button(t.active ? 'Lülita välja' : 'Lülita sisse', 'secondary-btn table-toggle', null,
      () => save({ active: !t.active }, `${t.name} ${t.active ? 'välja lülitatud' : 'sisse lülitatud'}`)),
    button('Loobu', 'secondary-btn', null, () => { st.sel = null; render(body); }), msg);
    return wrap;
  }

  function addForm(p, at, body) {
    const wrap = el('div', 'floor-edit floor-add');
    // The name is what staff see ("Laud 1", may repeat in another place); the code is optional.
    const code = el('input'); code.maxLength = 32; code.placeholder = 'automaatne'; code.className = 'table-new-code';
    const name = el('input'); name.maxLength = 100; name.placeholder = 'nt Terrass 5'; name.className = 'table-new-name';
    const seats = num(null, 50, 'table-new-seats');
    const msg = el('div'); msg.setAttribute('role', 'status');
    wrap.append(el('div', 'section-label', `Uus laud: rida ${at.r}, veerg ${at.c}`), field('Nimi', name), field('Kohti', seats), field('Kood (valikuline)', code),
      button('Lisa laud', 'primary-btn table-add', null, async () => {
        const s = seatsOf(seats);
        if (code.value.trim() && !/^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$/.test(code.value.trim())) { msg.replaceChildren(stateBox('error', 'Kood: tähed ja numbrid, ilma tühikuteta (nt T5).')); return; }
        if (!name.value.trim()) { msg.replaceChildren(stateBox('error', 'Sisesta laua nimi.')); return; }
        if (s !== null && (!Number.isInteger(s) || s < 1 || s > 50)) { msg.replaceChildren(stateBox('error', 'Kohti on 1–50 või jäta tühjaks.')); return; }
        try {
          await call('/api/v1/admin/tables', { method: 'POST', body: { location_id: p.id, code: code.value.trim() || null, name: name.value.trim(), seats: s, map_row: at.r, map_col: at.c } });
          st.add = null; await done(body, `${name.value.trim()} lisatud`);
        } catch (e) { msg.replaceChildren(stateBox('error', errText(e))); }
      }),
      button('Loobu', 'secondary-btn', null, () => { st.add = null; render(body); }), msg);
    return wrap;
  }

  return { render };
}
