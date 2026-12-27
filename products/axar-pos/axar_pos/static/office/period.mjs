// AXAR ONE — office: the same quick periods in every view, and the one that is shown is seen.
export function periodButtons({ button, prefix, from, to, today, shift, set }) {
  const month = `${today.slice(0, 8)}01`; const before = shift(month, -1);
  return [['Täna', 'today', today, today], ['Eile', 'yesterday', shift(today, -1), shift(today, -1)], ['7 päeva', 'week', shift(today, -6), today],
    ['See kuu', 'month', month, today], ['Eelmine kuu', 'last-month', `${before.slice(0, 8)}01`, before]].map(([label, id, f, t]) => {
    const on = from === f && to === t;
    const b = button(label, `secondary-btn${on ? ' period-on' : ''}`, `${prefix}-${id}`, () => set(f, t, `${prefix}-${id}`));
    b.setAttribute('aria-pressed', String(on)); return b;
  });
}
