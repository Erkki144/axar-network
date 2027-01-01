// Colours of the till's product buttons: the till and the office's picture of it use the same rule.
export const TONES = ['sand', 'rose', 'sky', 'mint', 'lilac'];
export const TONE_WORDS = [['sand', 'Liivakarva'], ['rose', 'Roosa'], ['sky', 'Sinine'], ['mint', 'Roheline'], ['lilac', 'Lilla'], ['plain', 'Valge']];

/** key of a group → its colour: its own, else the nearest group's above it, else the turn of its place in the menu. */
export function groupTones(layout) {
  const by = new Map(layout.groups.map((g) => [g.key, g]));
  return new Map(layout.groups.map((g, i) => {
    let x = g; const seen = new Set();
    while (x && !x.tone && !seen.has(x.key)) { seen.add(x.key); x = by.get(x.parent_key); }
    return [g.key, x?.tone || TONES[i % TONES.length]];
  }));
}
