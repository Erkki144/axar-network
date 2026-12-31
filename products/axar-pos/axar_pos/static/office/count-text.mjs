// AXAR ONE — counting the shelves by writing or saying it (T9): "limonaad kolm kasti viis, jahu 9,5 kg, sool null".
//
// Plain rules on this page: nothing said here goes to any service. It only proposes. A line is ready when one goods and
// one amount fit what was said; anything else waits for the person's choice and is never guessed.

const SCALE = 1_000_000n;
const fold = (t) => String(t).toLocaleLowerCase('et').normalize('NFD').replace(/\p{M}/gu, '');

// ---------------------------------------------------------------- words

const FILLER = new Set(['ja', 'ning', 'on', 'siis', 'veel', 'umbes']);
const NONE = new Set(['otsas', 'puudub', 'pole']);
const ENDINGS = new Set(['', 'a', 'e', 'i', 'u', 'd', 't', 's', 'id', 'it', 'at', 'et', 'ut', 'te', 'ti', 'de', 'si']);
const UNITS = new Map([['pcs', ['tk', 'tukk', 'tukki']], ['kg', ['kg', 'kilo', 'kilod', 'kilogramm', 'kilogrammi']], ['g', ['g', 'gr', 'gramm', 'grammi']],
  ['l', ['l', 'liiter', 'liitrit', 'liitri']], ['ml', ['ml', 'milliliiter', 'milliliitrit']]].flatMap(([u, words]) => words.map((w) => [w, u])));

/** [{text, word?|number?, stop?, from, to}]: a comma inside a number belongs to it, any other one ends a line. */
export function tokens(text) {
  const out = [];
  for (const m of String(text).matchAll(/(\d+(?:[.,]\d+)?)|(\p{L}+)|([\n;,.])/gu)) {
    const [t, digits, word] = m; const at = { from: m.index, to: m.index + t.length };
    if (digits) out.push({ ...at, number: digits.replace(',', '.') }); else if (word) out.push({ ...at, word: fold(word) }); else out.push({ ...at, stop: true });
  }
  return out;
}

// ---------------------------------------------------------------- numbers

const ONES = { null: 0, uks: 1, uhe: 1, uht: 1, kaks: 2, kahe: 2, kolm: 3, kolme: 3, neli: 4, nelja: 4, viis: 5, viie: 5, kuus: 6, kuue: 6, seitse: 7, seitsme: 7,
  kaheksa: 8, uheksa: 9, kumme: 10, kumne: 10 };
function wordNumber(w) {
  if (w === undefined) return null;
  if (w in ONES) return ONES[w];
  if (w === 'sada' || w === 'saja') return 100;
  if (w === 'tuhat') return 1000;
  for (const [end, make] of [['teist', (n) => 10 + n], ['kummend', (n) => 10 * n], ['sada', (n) => 100 * n]]) {
    const n = w.endsWith(end) ? ONES[w.slice(0, -end.length)] : undefined;
    if (n >= 1 && n <= 9) return make(n);
  }
  return null;
}
const toMicro = (text) => { const [a, b = ''] = text.split('.'); return b.length > 6 ? null : BigInt(a) * SCALE + BigInt(b.padEnd(6, '0')); };

/** A number that starts at ``i``: {micro, next, text} or null. "kakskümmend viis", "üheksa koma viis", "kolm ja pool", "9,5". */
export function numberAt(ts, i) {
  const t = ts[i]; if (!t) return null;
  if (t.number !== undefined) { const micro = toMicro(t.number); return micro === null || t.number.length > 12 ? null : { micro, next: i + 1, text: t.number }; }
  if (t.word === 'pool') return { micro: SCALE / 2n, next: i + 1 };
  if (t.word === 'poolteist') return { micro: SCALE * 3n / 2n, next: i + 1 };
  if (t.word === 'veerand') return { micro: SCALE / 4n, next: i + 1 };
  let n = wordNumber(t.word); if (n === null) return null;
  let next = i + 1; let room = n >= 1000 ? 1000 : n >= 100 ? 100 : n >= 20 ? 10 : 0;
  for (let more; room && (more = wordNumber(ts[next]?.word)) !== null && more > 0 && more < room; next += 1) { n += more; room = more >= 100 ? 100 : more >= 20 ? 10 : 0; }
  let micro = BigInt(n) * SCALE;
  if (ts[next]?.word === 'koma') {
    let digits = ''; let at = next + 1;
    for (let d; digits.length < 6 && (d = ts[at]?.number !== undefined ? (/^\d+$/.test(ts[at].number) ? ts[at].number : null) : wordNumber(ts[at]?.word)) !== null; at += 1) {
      digits += String(d); if (Number(d) > 0) { at += 1; break; }
    }
    if (!digits || digits.length > 6) return null;
    micro += BigInt(digits.padEnd(6, '0')); next = at;
  } else if (ts[next]?.word === 'ja' && ts[next + 1]?.word === 'pool') { micro += SCALE / 2n; next += 2; }
  return { micro, next };
}

// ---------------------------------------------------------------- goods

const nameTokens = (line) => (line.said ||= tokens(line.name).filter((t) => !t.stop && !FILLER.has(t.word)));
/** 3 the same, 2 another form of the word, 1 only a part of it, 0 nothing. */
function alike(w, t) {
  if (w === t) return 3;
  const [a, b] = w.length < t.length ? [w, t] : [t, w];
  if (a.length >= 3 && b.startsWith(a) && ENDINGS.has(b.slice(a.length))) return 2;
  let same = 0; while (same < a.length && a[same] === b[same]) same += 1;
  // leib, leiva; mineraalvesi, mineraalvett
  if (same >= 4 && b.length - same <= 2 && a.length - same <= (same >= 6 ? 2 : 1)) return 2;
  return w.length >= 3 && t.includes(w) ? 1 : 0;
}

/** How well the words name the goods: {level, whole} or null. ``numbers``: those said with the name ("0,5"). */
function fit(line, words, numbers = []) {
  const all = nameTokens(line); const own = all.filter((t) => t.word); const hit = new Set(); let level = 3;
  if (words.length === 1 && words[0] === fold(line.sku)) return { level: 3, whole: true };
  for (const w of words) {
    let best = 0, which = null;
    for (const t of own) { const v = alike(w, t.word); if (v > best) { best = v; which = t; } }
    if (!best) return null;
    hit.add(which); level = Math.min(level, best);
  }
  if (!numbers.every((n) => all.some((t) => t.number !== undefined && toMicro(t.number) === n))) return null;
  return { level, whole: own.filter((t) => !UNITS.has(t.word)).every((t) => hit.has(t)) };
}

/** The whole name, word for word, starts at ``i``: where it ends. "Mineraalvesi 0,5 l 24" is 24 pieces. */
function wholeNameAt(lines, ts, i) {
  let end = 0;
  for (const line of lines) {
    const own = nameTokens(line); let at = i, k = 0;
    while (k < own.length && ts[at] && !ts[at].stop) {
      if (FILLER.has(ts[at].word)) { at += 1; continue; }
      if (own[k].word !== undefined ? own[k].word !== ts[at].word : toMicro(own[k].number) !== (ts[at].number === undefined ? null : toMicro(ts[at].number))) break;
      at += 1; k += 1;
    }
    if (own.length && k === own.length && own.some((t) => t.number !== undefined)) end = Math.max(end, at);
  }
  return end;
}

const packsNamed = (line, word) => (line.packs || []).filter((p) => { const t = tokens(p.name).find((x) => x.word); return t && alike(word, t.word) >= 2; });

/** What was said as an amount of this goods: [{total, parts}] (several when two packs have that name) or a reason. */
function amounts(line, said) {
  let all = [{ total: 0n, parts: [] }]; let bare = 0;
  for (const q of said) {
    let each;
    if (!q.unit) { bare += 1; each = [[q.micro, null]]; }
    else if (q.unit === line.uom) each = [[q.micro, null]];
    else if ((q.unit === 'g' && line.uom === 'kg') || (q.unit === 'ml' && line.uom === 'l')) { if (q.micro % 1000n) return 'small'; each = [[q.micro / 1000n, null]]; }
    else each = packsNamed(line, q.unit).map((p) => [q.micro * BigInt(p.qty_micro) / SCALE, p]);
    if (!each.length) return 'unit';
    all = all.flatMap((a) => each.map(([n, p]) => ({ total: a.total + n, parts: [...a.parts, { micro: Number(q.micro), pack: p }] })));
  }
  if (bare > 1) return 'two';
  if (line.uom === 'pcs' && all.some((a) => a.total % SCALE)) return 'half';
  const seen = new Set();
  return all.map((a) => ({ ...a, total: Number(a.total) })).filter((a) => a.total <= 1e12 && !seen.has(a.total) && seen.add(a.total));
}

/**
 * [{said, words, options: [{line, total, parts}], sure, why}]: ``lines`` are the goods of the count.
 * ``why`` when it is not sure: goods (none like it), amount (no number), unit, half, two, small, choose, name.
 */
export function readCount(text, lines) {
  const ts = tokens(text); const out = [];
  const packWord = (w) => w !== undefined && lines.some((x) => packsNamed(x, w).length);
  const amountAt = (i) => {
    const n = numberAt(ts, i); if (!n) return null;
    const unit = ts[n.next]?.word;
    return unit !== undefined && (UNITS.has(unit) || packWord(unit)) ? { ...n, unit: UNITS.get(unit) || unit, next: n.next + 1 } : n;
  };
  const skip = (i) => { while (ts[i] && FILLER.has(ts[i].word)) i += 1; return i; };
  let i = 0;
  while (i < ts.length) {
    i = skip(i); if (i >= ts.length) break;
    if (ts[i].stop) { i += 1; continue; }
    const start = i; const words = []; const said = []; const numbers = [];
    const takeAmounts = () => { for (let q; (q = amountAt(skip(i))); i = q.next) said.push(q); };
    const code = ts[i].number !== undefined && /^\d{7,}$/.test(ts[i].number) ? lines.find((x) => (x.barcodes || []).includes(ts[i].number)) : null;
    const named = code ? i + 1 : wholeNameAt(lines, ts, i);
    if (named) { for (; i < named; i += 1) if (ts[i].word !== undefined) { if (!FILLER.has(ts[i].word)) words.push(ts[i].word); } else numbers.push(toMicro(ts[i].number)); }
    const first = !named && amountAt(i) !== null;
    if (first) takeAmounts();                                             // "3 kasti limonaadi"
    if (!named) for (i = skip(i); ts[i]?.word !== undefined && !NONE.has(ts[i].word) && (first ? !numberAt(ts, i) : !amountAt(i)); i = skip(i + 1)) words.push(ts[i].word);
    if (!first) takeAmounts();
    if (!said.length && NONE.has(ts[i]?.word)) { said.push({ micro: 0n }); i += 1; }
    if (i === start) { i += 1; continue; }
    const last = ts[i - 1].to; const entry = { said: text.slice(ts[start].from, last), from: ts[start].from, to: last, words, options: [], sure: false, why: null };
    out.push(entry);
    propose(entry, code ? [code] : lines, said, numbers, Boolean(code));
  }
  return out;
}

function propose(entry, lines, said, numbers, exact) {
  const found = (amountsSaid, own) => lines.map((line) => ({ line, ...(exact ? { level: 3, whole: true } : entry.words.length ? fit(line, entry.words, own) : null) }))
    .filter((x) => x.level).map((x) => ({ ...x, got: amountsSaid.length ? amounts(x.line, amountsSaid) : 'amount' }));
  let hits = found(said, numbers);
  // "värska 0,5 l 24": the first number is a part of the name when goods with it exist and another number follows.
  if (said.length > 1) { const inName = found(said.slice(1), [...numbers, said[0].micro]); if (inName.length) { hits = inName; said = said.slice(1); } }
  if (!hits.length) { entry.why = 'goods'; return; }
  const whole = hits.filter((x) => x.whole && x.level >= 2);
  const mine = whole.length ? whole : hits.sort((a, b) => b.level - a.level);
  entry.goods = mine.map((x) => x.line);
  entry.options = mine.filter((x) => typeof x.got !== 'string').flatMap((x) => x.got.map((a) => ({ line: x.line, ...a }))).slice(0, 8);
  if (!entry.options.length) { entry.why = mine[0].got; return; }
  if (entry.options.length > 1 || mine.length > 1 || mine[0].level < 2) { entry.why = 'choose'; return; }
  // The only number is also in the name ("piim 2,5" of "Piim 2,5 %"): was it the amount at all?
  if (said.length === 1 && !numbers.length && nameTokens(mine[0].line).some((t) => t.number !== undefined && toMicro(t.number) === said[0].micro)) { entry.why = 'name'; return; }
  entry.sure = true;
}

/** The same goods on two shelves is one sum: Map(item_id -> total). ``chosen``: [{line, total}]. */
export function together(chosen) {
  const sums = new Map();
  for (const o of chosen) sums.set(o.line.item_id, (sums.get(o.line.item_id) || 0) + o.total);
  return sums;
}
