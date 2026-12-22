// AXAR LAB · Kassa prototüüp (vertikaalne viil 1). Sünteetilised andmed, ainult brauseris.
// Raha arvutus: ../lib/axarContract.js (sendid, KM hinnas). Päris kassas otsustab AXAR server.
import { useMemo, useReducer, useState } from 'react';
import { ChefHat, CreditCard, Banknote, Users, Minus, Plus, StickyNote, Check, X, Store, LayoutGrid } from 'lucide-react';
import { fmt, billTotal, lineTotal, splitByQuantity, applyTender, stockBadge, vatFromGross } from '@/lib/axarContract';

const FAV = 'Lemmikud'; // the most-sold items of every group on the first screen
const GROUPS = [FAV, 'Kohvid', 'Küpsetised', 'Hommikusöök'];
const PRODUCTS = [
  { fav: true, id: 'p1', name: 'Cappuccino', group: 'Kohvid', priceCents: 350, stock: 40, low: 5, course: 0 },
  { id: 'p2', name: 'Latte', group: 'Kohvid', priceCents: 380, stock: 4, low: 5, course: 0 },
  { id: 'p3', name: 'Espresso', group: 'Kohvid', priceCents: 250, stock: 0, low: 5, course: 0 },
  { fav: true, id: 'p4', name: 'Kaneelisai', group: 'Küpsetised', priceCents: 290, stock: 12, low: 3, course: 0 },
  { id: 'p5', name: 'Croissant', group: 'Küpsetised', priceCents: 320, stock: 2, low: 3, course: 0 },
  { fav: true, id: 'p6', name: 'Kaerahelbepuder', group: 'Hommikusöök', priceCents: 590, stock: 20, low: 4, course: 1 },
  { id: 'p7', name: 'Omlett', group: 'Hommikusöök', priceCents: 790, stock: 15, low: 4, course: 1 },
];
const TABLES = ['Laud 1', 'Laud 2', 'Laud 3', 'Laud 4', 'Laud 5', 'Laud 6'];
const GUEST_COLORS = ['bg-sky-600', 'bg-emerald-600', 'bg-violet-600', 'bg-amber-600'];
const COURSE = ['Kohe', 'Pearoog'];

const init = { bills: {}, current: 'Lett', tickets: [], receipts: 0, stock: Object.fromEntries(PRODUCTS.map((p) => [p.id, p.stock])) };

function reducer(s, a) {
  const bill = s.bills[s.current] || [];
  const put = (lines) => ({ ...s, bills: { ...s.bills, [s.current]: lines } });
  switch (a.type) {
    case 'open': return { ...s, current: a.bill };
    case 'add': {
      const i = bill.findIndex((l) => l.productId === a.p.id && !l.note && !l.sent);
      if (i >= 0) return put(bill.map((l, j) => (j === i ? { ...l, qty: l.qty + 1 } : l)));
      return put([...bill, { id: `${a.p.id}-${Date.now()}-${bill.length}`, productId: a.p.id, name: a.p.name, priceCents: a.p.priceCents, qty: 1, note: '', course: a.p.course, sent: false }]);
    }
    case 'qty': return put(bill.flatMap((l) => (l.id !== a.id ? [l] : l.qty + a.d <= 0 ? [] : [{ ...l, qty: l.qty + a.d }])));
    case 'note': return put(bill.map((l) => (l.id === a.id ? { ...l, note: a.note } : l)));
    case 'send': {
      const out = bill.filter((l) => !l.sent);
      if (!out.length) return s;
      const ticket = { id: s.tickets.length + 1, bill: s.current, at: Date.now(), lines: out.map((l) => ({ ...l, ready: false })) };
      return { ...put(bill.map((l) => ({ ...l, sent: true }))), tickets: [...s.tickets, ticket] };
    }
    case 'ready': return { ...s, tickets: s.tickets.map((t) => (t.id !== a.ticket ? t : { ...t, lines: t.lines.map((l) => (l.course === a.course ? { ...l, ready: true } : l)) })) };
    case 'paid': {
      const stock = { ...s.stock };
      for (const l of a.lines) stock[l.productId] -= l.qty;
      const remaining = a.rest;
      return { ...s, stock, receipts: s.receipts + 1, bills: { ...s.bills, [s.current]: remaining } };
    }
    default: return s;
  }
}

function Btn({ className = '', ...p }) {
  return <button {...p} className={`min-h-[44px] min-w-[44px] rounded-xl font-medium transition active:scale-[.98] disabled:opacity-40 focus-visible:outline focus-visible:outline-2 focus-visible:outline-amber-500 ${className}`} />;
}

export default function TillLab() {
  const [pin, setPin] = useState('');
  const [s, dispatch] = useReducer(reducer, init);
  const [view, setView] = useState('till'); // till | tables | kitchen
  const [group, setGroup] = useState(GROUPS[0]);
  const [dialog, setDialog] = useState(null); // {kind:'cash'|'note'|'split', ...}
  const [toast, setToast] = useState('');
  const bill = s.bills[s.current] || [];
  const total = billTotal(bill);
  const flash = (t) => { setToast(t); setTimeout(() => setToast(''), 2500); };

  if (pin.length < 4) {
    return (
      <main className="min-h-screen grid place-items-center bg-neutral-950 text-neutral-100 p-4">
        <div className="w-full max-w-xs text-center">
          <p className="text-lg mb-1">Sisesta PIN</p>
          <p className="text-xs text-neutral-400 mb-4">LAB-demo: mis tahes 4 numbrit</p>
          <div className="flex justify-center gap-2 mb-5" aria-label="PIN-i pikkus">{[0, 1, 2, 3].map((i) => <span key={i} className={`h-3 w-3 rounded-full ${i < pin.length ? 'bg-amber-400' : 'bg-neutral-700'}`} />)}</div>
          <div className="grid grid-cols-3 gap-2">
            {['1', '2', '3', '4', '5', '6', '7', '8', '9', '', '0', '⌫'].map((k) => k === '' ? <span key="e" /> : (
              <Btn key={k} data-testid={`pin-${k}`} aria-label={k === '⌫' ? 'Kustuta' : k} className="h-16 bg-neutral-800 text-2xl" onClick={() => setPin((p) => (k === '⌫' ? p.slice(0, -1) : p + k))}>{k}</Btn>
            ))}
          </div>
        </div>
      </main>
    );
  }

  const payCard = (amountCents, lines, rest) => {
    applyTender(amountCents, 'card', amountCents);
    dispatch({ type: 'paid', lines, rest });
    flash('Makstud ✓  Tšekk väljastatud');
  };

  return (
    <main className="h-screen flex flex-col bg-neutral-950 text-neutral-100">
      <header className="flex items-center gap-2 px-3 py-2 border-b border-neutral-800">
        <span className="font-semibold mr-auto">AXAR LAB · Kassa</span>
        {[['till', 'Kassa', Store], ['tables', 'Lauad', LayoutGrid], ['kitchen', 'Köök', ChefHat]].map(([v, label, Icon]) => (
          <Btn key={v} data-testid={`view-${v}`} aria-pressed={view === v} onClick={() => setView(v)} className={`px-3 flex items-center gap-1.5 ${view === v ? 'bg-amber-500 text-neutral-950' : 'bg-neutral-800'}`}><Icon size={18} />{label}{v === 'kitchen' && s.tickets.some((t) => t.lines.some((l) => !l.ready)) ? ' •' : ''}</Btn>
        ))}
      </header>

      {view === 'kitchen' ? <Kitchen tickets={s.tickets} onReady={(ticket, course) => dispatch({ type: 'ready', ticket, course })} /> : view === 'tables' ? (
        <section className="p-4 grid grid-cols-2 sm:grid-cols-3 gap-3">
          {['Lett', ...TABLES].map((t) => { const b = s.bills[t] || []; return (
            <Btn key={t} data-testid={`table-${t}`} onClick={() => { dispatch({ type: 'open', bill: t }); setView('till'); }} className={`h-24 text-left px-4 ${b.length ? 'bg-amber-500/15 border border-amber-500' : 'bg-neutral-900 border border-neutral-800'}`}>
              <span className="block text-lg">{t}</span><span className="text-sm text-neutral-400">{b.length ? fmt(billTotal(b)) : 'Vaba'}</span>
            </Btn>); })}
        </section>
      ) : (
        <div className="flex-1 min-h-0 flex flex-col md:flex-row">
          <section className="flex-1 min-h-0 flex flex-col">
            <nav className="flex gap-2 p-3 overflow-x-auto" aria-label="Menüü">{GROUPS.map((g) => <Btn key={g} onClick={() => setGroup(g)} aria-pressed={group === g} className={`px-4 whitespace-nowrap ${group === g ? 'bg-neutral-100 text-neutral-950' : 'bg-neutral-800'}`}>{g}</Btn>)}</nav>
            <div className="grid grid-cols-2 lg:grid-cols-3 gap-2 p-3 pt-0 overflow-y-auto">
              {PRODUCTS.filter((p) => (group === FAV ? p.fav : p.group === group)).map((p) => { const badge = stockBadge({ stock: s.stock[p.id], low: p.low }); return (
                <Btn key={p.id} data-testid={`product-${p.name}`} disabled={badge === 'out'} onClick={() => dispatch({ type: 'add', p })} className="relative h-20 bg-neutral-900 border border-neutral-800 text-left px-3">
                  <span className="block">{p.name}</span><span className="text-amber-400 tabular-nums">{fmt(p.priceCents)}</span>
                  {badge && <span className={`absolute top-2 right-2 text-xs px-1.5 py-0.5 rounded ${badge === 'out' ? 'bg-red-600' : 'bg-amber-600'}`}>{badge === 'out' ? 'Otsas' : `Vähe · ${s.stock[p.id]}`}</span>}
                </Btn>); })}
            </div>
          </section>

          <aside className="md:w-[380px] border-t md:border-t-0 md:border-l border-neutral-800 flex flex-col min-h-0">
            <div className="flex items-center justify-between px-3 py-2"><h2 className="text-lg font-semibold" data-testid="bill-title">{s.current}</h2><span className="text-sm text-neutral-400">{bill.reduce((n, l) => n + l.qty, 0)} toodet</span></div>
            <ul className="flex-1 overflow-y-auto px-3" data-testid="bill-lines">
              {!bill.length && <li className="text-neutral-500 py-8 text-center">Puuduta toodet, et lisada arvele</li>}
              {bill.map((l) => (
                <li key={l.id} className="flex items-center gap-1 py-1.5 border-b border-neutral-900">
                  <div className="flex-1 min-w-0"><p className="truncate">{l.name}{l.sent && <span className="ml-1 text-xs text-emerald-400">köögis</span>}</p>{l.note && <p className="text-xs text-amber-300 truncate">{l.note}</p>}</div>
                  <Btn aria-label={`Märkus: ${l.name}`} onClick={() => setDialog({ kind: 'note', id: l.id, note: l.note })} className={`${l.note ? 'text-amber-300' : 'text-neutral-400'} bg-neutral-900 grid place-items-center`}><StickyNote size={18} /></Btn>
                  <Btn aria-label={`Vähem: ${l.name}`} disabled={l.sent} onClick={() => dispatch({ type: 'qty', id: l.id, d: -1 })} className="bg-neutral-800 grid place-items-center"><Minus size={18} /></Btn>
                  <span className="w-6 text-center tabular-nums">{l.qty}</span>
                  <Btn aria-label={`Rohkem: ${l.name}`} disabled={l.sent} onClick={() => dispatch({ type: 'qty', id: l.id, d: 1 })} className="bg-neutral-800 grid place-items-center"><Plus size={18} /></Btn>
                  <span className="w-20 text-right tabular-nums">{fmt(lineTotal(l))}</span>
                </li>))}
            </ul>
            <div className="p-3 border-t border-neutral-800 space-y-2">
              <div className="flex justify-between text-sm text-neutral-400"><span>sh KM 24%</span><span className="tabular-nums">{fmt(vatFromGross(total))}</span></div>
              <div className="flex justify-between text-xl"><span>Kokku</span><span className="tabular-nums font-semibold" data-testid="bill-total">{fmt(total)}</span></div>
              <div className="grid grid-cols-2 gap-2">
                <Btn data-testid="send" disabled={!bill.some((l) => !l.sent)} onClick={() => { dispatch({ type: 'send' }); flash('Saadetud kööki'); }} className="bg-neutral-800 flex items-center justify-center gap-1.5"><ChefHat size={18} />Kööki</Btn>
                <Btn data-testid="split" disabled={!total} onClick={() => setDialog({ kind: 'split' })} className="bg-neutral-800 flex items-center justify-center gap-1.5"><Users size={18} />Jaga</Btn>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <Btn data-testid="pay-cash" disabled={!total} onClick={() => setDialog({ kind: 'cash', due: total, lines: bill, rest: [] })} className="h-14 bg-neutral-100 text-neutral-950 flex items-center justify-center gap-1.5"><Banknote size={20} />Sularaha</Btn>
                <Btn data-testid="pay-card" disabled={!total} onClick={() => payCard(total, bill, [])} className="h-14 bg-amber-500 text-neutral-950 font-semibold flex items-center justify-center gap-1.5"><CreditCard size={20} />Kaart {total ? fmt(total) : ''}</Btn>
              </div>
            </div>
          </aside>
        </div>
      )}

      {dialog?.kind === 'note' && <NoteDialog init={dialog.note} onClose={() => setDialog(null)} onSave={(note) => { dispatch({ type: 'note', id: dialog.id, note }); setDialog(null); }} />}
      {dialog?.kind === 'cash' && <CashDialog due={dialog.due} onClose={() => setDialog(null)} onPay={(tendered) => { const r = applyTender(dialog.due, 'cash', tendered); dispatch({ type: 'paid', lines: dialog.lines, rest: dialog.rest }); setDialog(null); flash(r.change ? `Makstud ✓  Tagasi ${fmt(r.change)}` : 'Makstud ✓'); }} />}
      {dialog?.kind === 'split' && <SplitDialog lines={bill} onClose={() => setDialog(null)} onPaid={(lines, rest, label) => { dispatch({ type: 'paid', lines, rest }); flash(label); if (!rest.length) setDialog(null); }} />}
      {toast && <div role="status" data-testid="toast" className="fixed bottom-4 left-1/2 -translate-x-1/2 bg-emerald-600 px-4 py-3 rounded-xl shadow-lg">{toast}</div>}
    </main>
  );
}

function Modal({ title, onClose, children }) {
  return (
    <div className="fixed inset-0 bg-black/70 grid place-items-center p-4" role="dialog" aria-modal="true" aria-label={title}>
      <div className="w-full max-w-md bg-neutral-900 rounded-2xl p-4 space-y-3">
        <div className="flex items-center justify-between"><h3 className="text-lg font-semibold">{title}</h3><Btn aria-label="Sulge" onClick={onClose} className="bg-neutral-800 grid place-items-center"><X size={18} /></Btn></div>
        {children}
      </div>
    </div>
  );
}

function NoteDialog({ init, onSave, onClose }) {
  const [t, setT] = useState(init);
  const quick = ['ilma sibulata', 'ilma suhkruta', 'laktoosivaba', 'kaasa'];
  return (
    <Modal title="Märkus köögile" onClose={onClose}>
      <div className="flex flex-wrap gap-2">{quick.map((q) => <Btn key={q} onClick={() => onSave(q)} className="px-3 bg-neutral-800">{q}</Btn>)}</div>
      <label className="block text-sm">Oma tekst<input id="note-text" value={t} onChange={(e) => setT(e.target.value)} className="mt-1 w-full min-h-[44px] rounded-xl bg-neutral-800 px-3 text-base" /></label>
      <Btn onClick={() => onSave(t.trim())} className="w-full bg-amber-500 text-neutral-950">Salvesta</Btn>
    </Modal>
  );
}

function CashDialog({ due, onPay, onClose }) {
  const [custom, setCustom] = useState('');
  const options = [...new Set([due, ...[500, 1000, 2000, 5000].filter((v) => v > due)])].slice(0, 4);
  const cents = Math.round(parseFloat(custom.replace(',', '.')) * 100);
  return (
    <Modal title={`Sularaha · ${fmt(due)}`} onClose={onClose}>
      <div className="grid grid-cols-2 gap-2">{options.map((v) => <Btn key={v} data-testid={`cash-${v}`} onClick={() => onPay(v)} className="h-14 bg-neutral-100 text-neutral-950 tabular-nums">{v === due ? `Täpselt ${fmt(v)}` : fmt(v)}</Btn>)}</div>
      <label className="block text-sm">Muu summa<input id="cash-custom" inputMode="decimal" value={custom} onChange={(e) => setCustom(e.target.value)} className="mt-1 w-full min-h-[44px] rounded-xl bg-neutral-800 px-3 text-base" /></label>
      <Btn disabled={!(cents >= due)} onClick={() => onPay(cents)} className="w-full bg-amber-500 text-neutral-950">{cents >= due ? `Tagasi ${fmt(cents - due)}` : 'Sisesta vähemalt summa'}</Btn>
    </Modal>
  );
}

function SplitDialog({ lines, onPaid, onClose }) {
  const [guests, setGuests] = useState(2);
  const [cur, setCur] = useState(1);
  const [assign, setAssign] = useState({});
  const ids = Array.from({ length: guests }, (_, i) => i + 1);
  const split = useMemo(() => splitByQuantity(lines, assign, ids), [lines, assign, guests]);
  const left = (l) => l.qty - ids.reduce((n, g) => n + (assign[l.id]?.[g] || 0), 0);
  const give = (l) => left(l) > 0 && setAssign((a) => ({ ...a, [l.id]: { ...a[l.id], [cur]: (a[l.id]?.[cur] || 0) + 1 } }));
  const take = (l) => (assign[l.id]?.[cur] || 0) > 0 && setAssign((a) => ({ ...a, [l.id]: { ...a[l.id], [cur]: a[l.id][cur] - 1 } }));
  const payGuest = (method) => {
    const amount = split.per[cur];
    if (!amount) return;
    applyTender(amount, method, amount);
    const paidLines = [];
    const rest = [];
    for (const l of lines) {
      const q = assign[l.id]?.[cur] || 0;
      if (q) paidLines.push({ ...l, qty: q });
      if (l.qty - q) rest.push({ ...l, qty: l.qty - q });
    }
    setAssign((a) => Object.fromEntries(Object.entries(a).map(([k, v]) => [k, { ...v, [cur]: 0 }])));
    onPaid(paidLines, rest, `Külaline ${cur} makstud ✓ ${fmt(amount)}`);
    const next = ids.find((g) => g !== cur && split.per[g] > 0);
    if (next) setCur(next);
  };
  return (
    <Modal title="Jaga arve" onClose={onClose}>
      <div className="flex items-center gap-2">
        <span className="text-sm text-neutral-400 mr-auto">Külalisi</span>
        <Btn aria-label="Vähem külalisi" onClick={() => setGuests((g) => Math.max(2, g - 1))} className="bg-neutral-800 grid place-items-center"><Minus size={18} /></Btn>
        <span className="w-6 text-center">{guests}</span>
        <Btn aria-label="Rohkem külalisi" onClick={() => setGuests((g) => Math.min(4, g + 1))} className="bg-neutral-800 grid place-items-center"><Plus size={18} /></Btn>
      </div>
      <div className="flex flex-wrap gap-2">{ids.map((g) => <Btn key={g} data-testid={`guest-${g}`} aria-pressed={cur === g} onClick={() => setCur(g)} className={`px-3 text-white ${GUEST_COLORS[g - 1]} ${cur === g ? 'ring-2 ring-white' : 'opacity-70'}`}>Külaline {g} · {fmt(split.per[g])}</Btn>)}</div>
      <ul className="space-y-1 max-h-60 overflow-y-auto">
        {lines.map((l) => (
          <li key={l.id} className="flex items-center gap-2">
            <Btn data-testid={`assign-${l.name}`} disabled={!left(l)} onClick={() => give(l)} className="flex-1 text-left px-3 bg-neutral-800">{l.name} <span className="text-neutral-400">· jagamata {left(l)}</span></Btn>
            <span className={`min-w-[44px] text-center rounded-lg py-2 text-white ${GUEST_COLORS[cur - 1]}`}>{assign[l.id]?.[cur] || 0}</span>
            <Btn aria-label={`Võta tagasi: ${l.name}`} onClick={() => take(l)} className="bg-neutral-800 grid place-items-center"><Minus size={18} /></Btn>
          </li>))}
      </ul>
      <p className="text-sm text-neutral-400">Jagamata {fmt(split.unassigned)}</p>
      <div className="grid grid-cols-2 gap-2">
        <Btn data-testid="guest-cash" disabled={!split.per[cur]} onClick={() => payGuest('cash')} className="h-14 bg-neutral-100 text-neutral-950">Sularaha {fmt(split.per[cur])}</Btn>
        <Btn data-testid="guest-card" disabled={!split.per[cur]} onClick={() => payGuest('card')} className="h-14 bg-amber-500 text-neutral-950 font-semibold">Kaart {fmt(split.per[cur])}</Btn>
      </div>
    </Modal>
  );
}

function Kitchen({ tickets, onReady }) {
  const open = tickets.filter((t) => t.lines.some((l) => !l.ready));
  if (!open.length) return <p className="p-10 text-center text-neutral-500">Köögis pole ootel tellimusi</p>;
  return (
    <section className="p-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
      {open.map((t) => { const mins = Math.floor((Date.now() - t.at) / 60000); return (
        <article key={t.id} data-testid={`ticket-${t.id}`} className={`rounded-2xl border-2 p-3 ${mins >= 15 ? 'border-red-500' : mins >= 8 ? 'border-amber-500' : 'border-emerald-600'}`}>
          <header className="flex justify-between mb-2"><b>#{t.id} · {t.bill}</b><span className="tabular-nums">{mins} min</span></header>
          {[0, 1].filter((c) => t.lines.some((l) => l.course === c)).map((c) => { const ls = t.lines.filter((l) => l.course === c); const done = ls.every((l) => l.ready); return (
            <div key={c} className={`mb-2 ${done ? 'opacity-50' : ''}`}>
              <div className="flex items-center justify-between"><span className="text-sm text-amber-400">{COURSE[c]}</span>{!done && <Btn data-testid={`ready-${t.id}-${c}`} onClick={() => onReady(t.id, c)} className="px-3 bg-emerald-600 flex items-center gap-1"><Check size={16} />Valmis</Btn>}</div>
              {ls.map((l) => <p key={l.id} className={done ? 'line-through' : ''}>{l.qty} × {l.name}{l.note && <span className="text-amber-300"> — {l.note}</span>}</p>)}
            </div>); })}
        </article>); })}
    </section>
  );
}
