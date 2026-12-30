// AXAR ONE — counting the shelves (inventuur): each number goes to the server as soon as it is typed.
//
// The server compares every item with the book at the moment it was counted. When the connection is away a number
// waits here together with its age, so that the sales made meanwhile are not taken for missing goods.

/** Sends lines one after another. ``put`` never waits; ``flush`` is true once nothing is left to send. */
export function countSaver({ send, show, refused, now = () => Date.now(), retryMs = 4000 }) {
  const waiting = new Map(); let running = null; let timer = null;
  async function work() {
    while (waiting.size) {
      const batch = [...waiting.values()];
      show('saving', { waiting: waiting.size });
      let data;
      try {
        data = await send(batch.map(({ at, ...line }) => ({ ...line, counted_ago_s: Math.max(0, Math.round((now() - at) / 1000)) })));
      } catch (error) {
        if (refused(error)) { for (const b of batch) if (waiting.get(b.item_id) === b) waiting.delete(b.item_id); show('refused', { error, lines: batch }); }
        else { show('offline', { waiting: waiting.size, error }); timer = setTimeout(run, retryMs); }
        return false;
      }
      for (const b of batch) if (waiting.get(b.item_id) === b) waiting.delete(b.item_id);
      show(waiting.size ? 'saving' : 'saved', { data, waiting: waiting.size });
    }
    return true;
  }
  function run() { clearTimeout(timer); running ||= work().finally(() => { running = null; }); return running; }
  return {
    has: (id) => waiting.has(id),
    put(line) {
      const before = waiting.get(line.item_id);
      waiting.set(line.item_id, { ...line, at: before && before.counted_qty_micro === line.counted_qty_micro ? before.at : now() });
      run();
    },
    async flush() { while (waiting.size || running) if (!(await run())) return false; return true; },
    stop() { clearTimeout(timer); waiting.clear(); },
  };
}

const plain = (t) => String(t).toLocaleLowerCase('et').normalize('NFD').replace(/\p{M}/gu, '');

/** Every typed word is somewhere in the name, the code or the group. */
export const matches = (line, text) => {
  const all = plain(`${line.name} ${line.sku} ${line.group || ''}`);
  return plain(text).split(/\s+/).every((w) => all.includes(w));
};

/** What a scanned code means on this list: the goods and, when it is a case, which case. */
export function byCode(lines, code) {
  for (const line of lines) {
    const pack = (line.packs || []).find((p) => p.barcode === code);
    if (pack) return { line, pack };
  }
  const line = lines.find((x) => (x.barcodes || []).includes(code));
  return line ? { line, pack: null } : null;
}

/** What a person should look at before the count is final: what was not counted and the largest differences. */
export function reviewOf(lines, most = 5) {
  return {
    uncounted: lines.filter((x) => x.counted_qty_micro === null),
    largest: lines.filter((x) => x.adjustment_qty_micro).sort((a, b) => Math.abs(b.adjustment_value_cents) - Math.abs(a.adjustment_value_cents)).slice(0, most),
    more: Math.max(0, lines.filter((x) => x.adjustment_qty_micro).length - most),
  };
}
