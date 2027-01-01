// Filling a form with the keyboard or a scanner: the same behaviour in every office form.
// Nothing here writes; Enter presses the form's own button, so the double-press guard (once.mjs) stays.

/** Enter in any of these fields does what the form's button does. */
export function enterPresses(inputs, btn) {
  for (const input of inputs) {
    input.addEventListener('keydown', (ev) => {
      if (ev.key !== 'Enter' || ev.isComposing) return;
      ev.preventDefault(); btn.click();
    });
  }
}

/** A field for several barcodes. A scanner ends each code with Enter: that starts the next code, it saves nothing. */
export function scanCodes(input) {
  input.inputMode = 'numeric'; input.autocomplete = 'off'; input.placeholder = 'skanni või kirjuta';
  input.addEventListener('keydown', (ev) => {
    if (ev.key !== 'Enter' || ev.isComposing) return;
    ev.preventDefault();
    const text = input.value.replace(/[\s,]+$/, '');
    input.value = text ? `${text}, ` : '';
  });
}
export const codesOf = (input) => input.value.split(/[\s,]+/).filter(Boolean);

/** Take the person to the field that needs them. The mark goes away when they change it. */
export function wrongField(input) {
  input.setAttribute('aria-invalid', 'true');
  const clear = () => input.removeAttribute('aria-invalid');
  input.addEventListener('input', clear, { once: true }); input.addEventListener('change', clear, { once: true });
  input.focus();
}

/** An error that knows its field: thrown while a form is read, shown by its catch. */
export const wrong = (text, input) => Object.assign(new Error(text), { input });

const usable = (x) => !x.disabled && !['checkbox', 'file', 'button'].includes(x.type) && x.getClientRects().length > 0;
/** The next field the person can fill after ``from`` inside ``box``, or null. */
export function nextField(box, from) {
  const all = [...box.querySelectorAll('input, select')].filter((x) => x === from || usable(x));
  return all[all.indexOf(from) + 1] || null;
}
/** Enter in a text field of ``box`` calls ``go(field)``. A field that has its own Enter (a scanner) keeps it. */
export function onEnter(box, go) {
  box.addEventListener('keydown', (ev) => {
    if (ev.key !== 'Enter' || ev.isComposing || ev.defaultPrevented || !ev.target.matches('input') || ev.target.type === 'checkbox') return;
    ev.preventDefault(); go(ev.target);
  });
}

/** Which fields a person has filled and not saved. A field that a save or a redraw has taken off its
 * page no longer counts, so nobody has to report "saved" for a form that is drawn again. */
export function unsavedWork() {
  const touched = new Set();
  const skip = (x) => ['search', 'file'].includes(x.type) || x.closest('[data-no-draft]');
  return {
    watch(node) {
      const note = (ev) => { if (!skip(ev.target)) touched.add(ev.target); };
      node.addEventListener('input', note); node.addEventListener('change', note);
    },
    add: (x) => touched.add(x),
    in: (node) => Boolean(node) && [...touched].some((x) => node.contains(x) && x.value !== ''),
    settle(node) { for (const x of touched) if (node.contains(x)) touched.delete(x); },
    prune(nodes) { for (const x of touched) if (!nodes.some((n) => n.contains(x))) touched.delete(x); },
    clear: () => touched.clear(),
  };
}

/** Enter in a short form: to the next field that is still empty, and from there on to the form's button. */
export function enterSteps(inputs, btn) {
  inputs.forEach((input, i) => input.addEventListener('keydown', (ev) => {
    if (ev.key !== 'Enter' || ev.isComposing) return;
    ev.preventDefault();
    const next = inputs.slice(i + 1).find((x) => !x.value);
    if (next) next.focus(); else btn.click();
  }));
}

/** What was typed on a page that is drawn again from the server after every save. Each field has a key
 * ("p3/routes/…"; the last sign of a form's key is "/"); its unsaved value is put back into the new field.
 * Never used for passwords. A new office (another person) starts with a new, empty one. */
export function createDrafts(el) {
  const kept = new Map(); const fields = new Map(); let marks = [];
  const has = (form) => [...kept.keys()].some((k) => k.startsWith(form));
  const show = () => { marks = marks.filter((m) => m.node.isConnected || !m.seen); for (const m of marks) { m.seen ||= m.node.isConnected; m.node.hidden = !has(m.form); } };
  return {
    has,
    hold(input, key) {
      const at = input.type === 'checkbox' ? 'checked' : 'value';
      const me = { saved: input[at], now: () => input[at] }; fields.set(key, me);
      if (kept.has(key)) {
        input[at] = kept.get(key);
        // the choice is no longer offered, or the server has the same by now: nothing is unsaved
        if (input[at] !== kept.get(key) || input[at] === me.saved) { input[at] = me.saved; kept.delete(key); }
      }
      const note = () => { if (input[at] === me.saved) kept.delete(key); else kept.set(key, input[at]); show(); };
      input.addEventListener('input', note); input.addEventListener('change', note);
      return input;
    },
    /** Saved or given up: what stands in the fields now is what the server has. */
    drop(form) {
      for (const k of [...kept.keys()]) if (k.startsWith(form)) kept.delete(k);
      for (const [k, f] of fields) if (k.startsWith(form)) f.saved = f.now();
      show();
    },
    /** "Salvestamata" beside the form's button, while something in it is unsaved. */
    mark(form) {
      const node = el('span', 'unsaved-mark', 'Salvestamata'); node.hidden = !has(form);
      marks.push({ node, form, seen: false }); return node;
    },
  };
}

/** Forms whose choices are more than fields (parts, days, ticks): the unsaved form itself waits, by its record, while
 * the person looks elsewhere, and comes back as it was. Belongs to one office: another person gets a new, empty one. */
export function createKeptForms(el) {
  const all = new Map();
  const quiet = (node) => node.querySelector(':scope > .inv-kept')?.remove();
  return {
    any: () => all.size > 0,
    drop: (key) => all.delete(key),
    /** ``state()``: everything the form holds, as one text. What is put back to how it was is not unsaved. */
    watch(key, node, state) {
      const first = state();
      const note = () => { if (state() !== first) all.set(key, node); else if (all.get(key) === node) { all.delete(key); quiet(node); } };
      for (const kind of ['input', 'change', 'click']) node.addEventListener(kind, note);
      return node;
    },
    /** The form that waits for this record, or a new one from ``make()``. ``again``: draws the view after "Alusta uuesti". */
    form(key, make, again) {
      const node = all.get(key); if (!node) return make();
      if (!node.isConnected && !node.querySelector(':scope > .inv-kept')) {        // not while it only stays on the same page
        const bar = el('div', 'inv-kept'); bar.setAttribute('role', 'status');
        const b = el('button', 'secondary-btn', 'Alusta uuesti'); b.type = 'button';
        b.addEventListener('click', (ev) => { ev.stopPropagation(); all.delete(key); again(); });
        bar.append(el('span', null, 'Sinu pooleli töö on alles. See ei ole veel salvestatud.'), b); node.prepend(bar);
      }
      return node;
    },
  };
}
