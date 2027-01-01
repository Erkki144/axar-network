// A till with its own database that has not been in touch since the day ended: its sales may be missing from the sums.
// The server decides which tills these are (sync.py, silent_tills); here they are only named, in the same words everywhere.
import { when } from '../one/dates.mjs';

export const silentTill = (t) => `${t.name} (${t.place}), viimati ${t.last_seen_at ? when(t.last_seen_at) : 'teadmata'}`;

export function silentNote(stateBox, tills, id) {
  if (!tills?.length) return [];
  const e = stateBox('unconfirmed', `Summad ei pruugi olla lõplikud. Kassa ei ole ühendust võtnud ja selle müügid võivad siit puududa: ${tills.map(silentTill).join('; ')}.`);
  if (id) e.id = id;
  return [e];
}
