// AXAR CONTROL CENTER - plain module, no framework. Every value from the server is set with textContent.
const $ = (id) => document.getElementById(id);
const S = { token: '', me: null, selected: null, timer: null };
const STATE_ET = { QUARANTINED: 'karantiinis', READY: 'ootel', IMPLEMENTING: 'töös', HANDOFF: 'ootab jooksutajat', CI_CHECK: 'CI', INDEPENDENT_REVIEW: 'ülevaatus',
  HUMAN_APPROVAL: 'ootab kinnitust', DONE: 'valmis', FAILED: 'ebaõnnestus', CANCELLED: 'tühistatud', BACKLOG: 'ootel' };
const CONN_ET = { ready: 'valmis', not_configured: 'seadistamata', disabled: 'välja lülitatud',
  no_price: 'hind määramata', transport_disabled: 'seadistatud, väljakõned keelatud',
  ready_needs_task_approval: 'valmis, vajab ülesande luba', stopped: 'peatatud' };

function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = String(text); return e; }
function store(k, v) { try { v == null ? sessionStorage.removeItem(k) : sessionStorage.setItem(k, v); } catch { /* private mode */ } }
function load(k) { try { return sessionStorage.getItem(k) || ''; } catch { return ''; } }

async function call(method, path, body, extra = {}) {
  const r = await fetch(path, { method, headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${S.token}`, ...extra },
    body: body == null ? undefined : JSON.stringify(body) });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) { const e = new Error(data.detail || data.error || `HTTP ${r.status}`); e.status = r.status; e.code = data.error; throw e; }
  return data;
}

function showLogin(msg = '') { $('app').hidden = true; $('login').hidden = false; $('login-error').textContent = msg; $('who').textContent = ''; clearInterval(S.timer); }

async function signIn(token) {
  S.token = token;
  try { S.me = await call('GET', '/api/me'); } catch (e) { store('axar.build.token', null); return showLogin(e.status === 401 ? 'Vale tõend.' : e.message); }
  store('axar.build.token', token);
  $('login').hidden = true; $('app').hidden = false;
  $('who').textContent = `${S.me.name} · ${S.me.role}`;
  $('owner-controls').hidden = S.me.role !== 'owner';
  const canAct = S.me.role !== 'viewer';
  $('command-send').disabled = !canAct; $('worker-btn').hidden = !canAct;
  if (!canAct) $('command-status').textContent = 'Vaatajana ei saa käske saata.';
  await refresh();
  clearInterval(S.timer); S.timer = setInterval(refresh, 5000);
}

async function refresh() {
  try {
    const [st, tasks, scout] = await Promise.all([call('GET', '/api/status'), call('GET', '/api/tasks'),
      call('GET', '/api/scout').catch(() => null)]);
    renderStatus(st); renderTasks(tasks); renderScout(scout);
    if (S.selected) await openTask(S.selected, false);
  } catch (e) { if (e.status === 401) showLogin('Seanss lõppes.'); }
}

function renderScout(sc) {
  const list = $('scout-list'), cmp = $('scout-compare');
  list.replaceChildren(); cmp.replaceChildren();
  if (!sc || !sc.available) { list.append(el('li', 'muted', 'SCOUT-i analüüse veel pole.')); return; }
  for (const r of sc.runs) {
    const li = el('li', 'scout-run'); li.dataset.target = r.target;
    li.append(el('strong', null, r.name));
    li.append(el('span', 'muted', ` · ${r.environment} · ${r.screens} ekraani, ${r.buttons} nuppu, ${r.fields} välja · ` +
      `töövood ${r.flows_passed}/${r.flows}${r.flows_failed ? ' ❌' : ' ✅'} · ${r.run_id}`));
    list.append(li);
  }
  for (const c of sc.comparisons) {
    const li = el('li', 'scout-compare'); li.dataset.target = c.target;
    li.append(el('strong', null, `${c.target} ↔ AXAR ONE`));
    li.append(el('span', null, ` · puudub AXAR-is ${c.summary.missing_in_axar} · mõlemas ${c.summary.both} · ` +
      `parem kasutus mujal ${c.summary.better_ux_elsewhere}`));
    cmp.append(li);
  }
}

function renderStatus(st) {
  const b = $('status-body'); b.replaceChildren();
  const badge = $('stop-badge'); badge.hidden = !st.control.stopped; badge.textContent = st.control.stopped ? `PEATATUD: ${st.control.stop_reason}` : '';
  const kv = el('dl', 'kv');
  const add = (k, v, cls) => { kv.append(el('dt', null, k)); const d = el('dd', cls, v); kv.append(d); };
  add('GitHub', st.github.mode === 'live' ? 'päris issue’d' : 'kuiv käivitus (issue’sid ei looda)', `st-${st.github.mode}`);
  add('Webhook', st.github.webhook ? 'seadistatud (PR ja CI liigutavad ülesandeid)' : 'seadistamata (PR/CI olekut ei tule)', st.github.webhook ? 'st-ready' : 'st-not_configured');
  add('Eelarve', `${(st.control.budget_cents / 100).toFixed(2)} € (kulutatud ${(st.control.spent_cents / 100).toFixed(2)} €)`);
  add('Järjekord', Object.entries(st.counts).map(([k, n]) => `${STATE_ET[k] || k} ${n}`).join(' · ') || 'tühi');
  b.append(kv);
  b.append(el('h3', null, 'Workerid'));
  const wl = el('ul', 'conn');
  if (!st.workers.length) wl.append(el('li', 'muted', 'Ükski worker pole veel ühendust võtnud.'));
  for (const w of st.workers) {
    const li = el('li'); li.append(el('span', null, `${w.worker_id}${w.task ? ' · ' + w.task : ''}`));
    li.append(el('span', w.alive ? 'st-alive' : 'st-dead', w.alive ? 'elus' : `viimati ${new Date(w.seen_at).toLocaleTimeString('et-EE')}`));
    wl.append(li);
  }
  b.append(wl);
  b.append(el('h3', null, 'Mudelid'));
  const ml = el('ul', 'conn'); ml.id = 'model-list';
  for (const m of st.models) {
    const li = el('li'); li.dataset.model = m.name;
    const left = el('span'); left.append(el('strong', null, m.name), el('span', 'sub', `${m.role}${m.paid ? ' · tasuline' : ''}`));
    const right = el('span', `st-${m.state}`, CONN_ET[m.state] || m.state); right.title = m.reason;
    li.append(left, right); ml.append(li);
  }
  b.append(ml);
  if (S.me?.role === 'owner' && document.activeElement !== $('budget-input')) $('budget-input').value = st.control.budget_cents;
}

function renderTasks(tasks) {
  const ul = $('task-list'); ul.replaceChildren();
  $('tasks-empty').hidden = tasks.length > 0;
  for (const t of tasks) {
    const li = el('li'); const b = el('button'); b.type = 'button'; b.dataset.key = t.key;
    const mid = el('span', 'title', t.title);
    const sub = [];
    if (t.blocked_by.length) sub.push(`ootab: ${t.blocked_by.join(', ')}`);
    sub.push(t.github.issue == null ? 'issue puudub' : t.github.mode === 'live' ? `issue #${t.github.issue}` : 'issue: kuiv käivitus');
    if (t.pr) sub.push(`PR #${t.pr.number}`);
    if (t.ci) sub.push({ green: 'CI roheline', red: 'CI punane', pending: 'CI ootel', not_configured: 'CI nõuded seadistamata' }[t.ci.verdict] || 'CI');
    if (t.simulated) sub.push('simuleeritud');
    mid.append(el('span', 'sub', sub.join(' · ')));
    b.append(el('span', 'key', t.key), mid, el('span', `chip s-${t.state}`, STATE_ET[t.state] || t.state));
    b.addEventListener('click', () => openTask(t.key, true));
    li.append(b); ul.append(li);
  }
}

async function openTask(key, scroll) {
  const t = await call('GET', `/api/tasks/${encodeURIComponent(key)}`);
  S.selected = key;
  const d = $('detail'); d.hidden = false; $('detail-h').textContent = `${t.key} · ${STATE_ET[t.state] || t.state}`;
  const body = $('detail-body'); body.replaceChildren();
  const kv = el('dl', 'kv');
  const add = (k, v) => { kv.append(el('dt', null, k), el('dd', null, v)); };
  add('Projekt', t.project); add('Katsed', `${t.attempts} / ${t.max_attempts}`);
  add('Ootab', t.blocked_by.join(', ') || '—');
  add('GitHub', t.github.mode === 'live' ? `#${t.github.issue}` : t.github.mode === 'dry_run' ? 'kuiv käivitus' : '—');
  if (t.branch) add('Haru', t.branch);
  if (t.lease_owner) add('Töös', `${t.lease_owner} kuni ${new Date(t.lease_until).toLocaleTimeString('et-EE')}`);
  body.append(kv);
  if (t.pr) {
    const p = el('p'); p.append(el('span', 'muted', 'Pull request: '));
    if (/^https:\/\/github\.com\//.test(t.pr.url)) { const a = el('a', null, `#${t.pr.number}`); a.href = t.pr.url; a.target = '_blank'; a.rel = 'noopener'; a.id = 'pr-link'; p.append(a); }
    else p.append(el('span', null, `#${t.pr.number}`));
    p.append(el('span', 'muted', ` · ${t.pr.author} · ${t.pr.head_sha.slice(0, 7)}`));
    body.append(p);
  }
  if (t.ci_runs && t.ci_runs.length) {
    body.append(el('h3', null, 'CI'));
    const ul = el('ul', 'events'); ul.id = 'ci-runs';
    for (const r of t.ci_runs) {
      const current = t.pr && r.head_sha === t.pr.head_sha;
      ul.append(el('li', current ? (r.conclusion === 'success' ? 'st-ready' : 'st-stopped') : 'muted',
        `${r.head_sha.slice(0, 7)}${current ? '' : ' (vana)'} · ${r.name} · ${r.conclusion}`));
    }
    body.append(ul);
    if (t.ci && t.ci.missing && t.ci.missing.length) body.append(el('p', 'muted', `Puudu nõutud kontrollid: ${t.ci.missing.join(', ')}`));
  }
  if (t.review && (t.review.approved_by.length || t.review.changes_requested_by.length)) {
    const p = el('p'); p.id = 'review-state';
    p.textContent = `Ülevaatus: ${t.review.approved_by.length ? 'heaks kiitnud ' + t.review.approved_by.join(', ') : ''}${t.review.changes_requested_by.length ? ' muudatusi nõuab ' + t.review.changes_requested_by.join(', ') : ''}`;
    body.append(p);
  }
  if (t.command) {
    body.append(el('h3', null, 'Käsk'), el('pre', null, t.command.text));
    if (t.command.redactions) body.append(el('p', 'sim', `Saladusi eemaldatud: ${t.command.redactions}`));
    for (const a of t.command.attachments) body.append(el('p', 'muted', `Manus: ${a.name} · ${a.size} B · sha256 ${a.sha256.slice(0, 12)}…`));
  }
  if (t.result) {
    body.append(el('h3', null, 'Tulemus'));
    if (t.result.simulated) body.append(el('p', 'sim', `Simuleeritud: kohalik worker klassifitseeris käsu, koodi ega PR-i ei tehtud. PR haru: ${t.branch || '—'}.`));
    body.append(el('pre', null, JSON.stringify(t.result, null, 2)));
  }
  if (t.model_calls && t.model_calls.length) {
    body.append(el('h3', null, 'Mudelikõned'));
    const ul = el('ul', 'events'); ul.id = 'model-calls';
    for (const c of t.model_calls) {
      ul.append(el('li', c.status === 'ok' ? null : 'muted',
        `${c.model} · ${c.purpose} · ${c.status}${c.simulated ? ' (simuleeritud)' : ''} · ${(c.cost_cents / 100).toFixed(2)} €${c.reason ? ' · ' + c.reason : ''}`));
    }
    body.append(ul);
  }
  body.append(el('h3', null, 'Agendid'));
  const am = el('ul', 'events'); am.id = 'agent-messages';
  if (!t.agent_messages || !t.agent_messages.length) am.append(el('li', 'muted', 'Agentide vastuseid pole. Vastused tulevad GitHubist (webhook) ja on nõuandvad.'));
  for (const m of t.agent_messages || []) {
    const li = el('li'); li.dataset.agent = m.agent;
    li.append(el('strong', null, `${m.agent} (samm ${m.hop})`), el('span', null, ` ${m.excerpt.slice(0, 400)}`));
    if (m.handoff_to) li.append(el('span', m.handoff_to === 'owner' ? 'sim' : 'muted', ` → ${m.handoff_to === 'owner' ? 'ootab sind' : m.handoff_to}: ${m.handoff_note}`));
    if (/^https:\/\/github\.com\//.test(m.url)) { const a = el('a', null, ' GitHub'); a.href = m.url; a.target = '_blank'; a.rel = 'noopener'; li.append(a); }
    am.append(li);
  }
  body.append(am);
  if (S.me.role !== 'viewer' && !['DONE', 'FAILED', 'CANCELLED'].includes(t.state)) {
    const row = el('div', 'row');
    for (const [agent, task, label] of [['gemini', 'review', 'Gemini: ülevaatus'], ['gemini', 'audit', 'Gemini: audit'], ['claude', 'ask', 'Claude: tee ära']]) {
      const b = el('button', null, label); b.type = 'button'; b.dataset.agent = `${agent}-${task}`;
      b.addEventListener('click', async () => {
        // One key per intended dispatch: a retry after an unclear answer reuses it, so the server checks GitHub
        // first and never posts twice. The button stays disabled while the request is open.
        const slot = `${t.key}:${agent}:${task}`;
        S.dispatchKeys = S.dispatchKeys || {};
        S.dispatchKeys[slot] = S.dispatchKeys[slot] || (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`);
        b.disabled = true; b.setAttribute('aria-busy', 'true');
        try {
          const r = await call('POST', `/api/tasks/${t.key}/agents`, { agent, task, note: '' }, { 'Idempotency-Key': S.dispatchKeys[slot] });
          delete S.dispatchKeys[slot];
          $('command-status').textContent = `Saadetud: ${agent} ${task} → #${r.on}${r.mode === 'dry_run' ? ' (kuiv käivitus)' : ''}${r.replay ? ' (juba saadetud)' : ''}`;
          await openTask(t.key, false);
        } catch (e) {
          if (e.code !== 'github_ambiguous' && e.code !== 'dispatch_in_progress') delete S.dispatchKeys[slot];
          $('command-status').textContent = e.code === 'github_ambiguous' ? 'GitHub ei kinnitanud. Proovi uuesti — topelt ei saadeta.' : e.message;
        } finally { b.disabled = false; b.removeAttribute('aria-busy'); }
      });
      row.append(b);
    }
    body.append(row);
  }
  body.append(el('h3', null, 'Kinnitused'));
  if (!t.approvals.length) body.append(el('p', 'muted', 'Kinnitusi pole. Kinnitus ainult salvestatakse: miski ei ühenda, avalda ega maksa automaatselt.'));
  for (const a of t.approvals) body.append(el('p', null, `${a.gate}: ${a.decision} (${a.by}) ${a.note}`));
  if (S.me.role === 'owner') {
    const row = el('div', 'row');
    for (const [gate, label] of [['merge', 'Luba ühendada'], ['deploy', 'Luba avaldada'], ['paid_model', 'Luba tasuline mudel']]) {
      if (gate === 'merge' && !t.pr) continue;             // a merge approval is bound to a PR and its SHA
      if (gate !== 'merge' && t.approvals.some((a) => a.gate === gate)) continue;
      const b = el('button', null, label); b.type = 'button'; b.dataset.gate = gate;
      b.addEventListener('click', async () => {
        const note = '';
        try { await call('POST', `/api/tasks/${t.key}/approvals`, { gate, decision: 'approved', note }); await openTask(t.key, false); } catch (e) { $('command-status').textContent = e.message; }
      });
      row.append(b);
    }
    body.append(row);
  }
  if (S.me.role !== 'viewer' && !['DONE', 'FAILED', 'CANCELLED'].includes(t.state)) {
    const c = el('button', 'danger', 'Tühista ülesanne'); c.type = 'button'; c.id = 'cancel-task';
    c.addEventListener('click', async () => { try { await call('POST', `/api/tasks/${t.key}/cancel`, { reason: 'tühistatud juhtpaneelist' }); await refresh(); } catch (e) { $('command-status').textContent = e.message; } });
    const r = el('div', 'row'); r.append(c); body.append(r);
  }
  body.append(el('h3', null, 'Ajalugu'));
  const ev = el('ul', 'events');
  for (const e of t.events) ev.append(el('li', null, `${new Date(e.at).toLocaleString('et-EE')} · ${e.actor} · ${e.action}${e.detail && e.detail.after ? ' → ' + (STATE_ET[e.detail.after] || e.detail.after) + (e.detail.why ? ' (' + e.detail.why + ')' : '') : ''}`));
  body.append(ev);
  if (scroll) d.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

async function readFiles(input) {
  const out = [];
  for (const f of input.files) {
    if (f.size > 1_000_000) throw new Error(`${f.name} on üle 1 MB`);
    const buf = new Uint8Array(await f.arrayBuffer());
    let bin = ''; for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode(...buf.subarray(i, i + 0x8000));
    out.push({ name: f.name, content_type: f.type || 'application/octet-stream', data_base64: btoa(bin) });
  }
  return out;
}

$('login-form').addEventListener('submit', (e) => { e.preventDefault(); signIn($('token').value.trim()); });

let pendingKey = null;
$('command-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const btn = $('command-send'); btn.disabled = true; $('command-status').textContent = 'Saadan…';
  try {
    const deps = $('command-deps').value.split(/[\s,]+/).map((x) => x.trim().toUpperCase()).filter(Boolean);
    const body = { text: $('command-text').value, project: $('command-project').value, depends_on: deps,
      source: $('command-text').dataset.voice ? 'voice' : 'text', attachments: await readFiles($('command-files')) };
    pendingKey = pendingKey || (crypto.randomUUID?.() || String(Date.now()) + Math.random());
    const t = await call('POST', '/api/commands', body, { 'Idempotency-Key': pendingKey });
    pendingKey = null;
    $('command-form').reset(); delete $('command-text').dataset.voice;
    $('command-status').textContent = `Loodud ${t.key}.`;
    await refresh(); await openTask(t.key, false);
  } catch (err) { $('command-status').textContent = `Ei õnnestunud: ${err.message}`; }
  finally { btn.disabled = S.me?.role === 'viewer'; }
});
$('command-text').addEventListener('input', () => { pendingKey = null; });

$('worker-btn').addEventListener('click', async () => {
  try { const r = await call('POST', '/api/worker/run-once'); $('command-status').textContent = r.status === 'done' ? `Worker tegi ${r.task}.` : r.status === 'idle' ? 'Workeril polnud midagi teha.' : `Worker peatatud: ${r.reason}`; await refresh(); }
  catch (e) { $('command-status').textContent = e.message; }
});
$('stop-btn').addEventListener('click', async () => { try { await call('PUT', '/api/control/stop', { stopped: true, reason: $('stop-reason').value }); await refresh(); } catch (e) { $('command-status').textContent = e.message; } });
$('resume-btn').addEventListener('click', async () => { try { await call('PUT', '/api/control/stop', { stopped: false }); await refresh(); } catch (e) { $('command-status').textContent = e.message; } });
$('budget-btn').addEventListener('click', async () => { try { await call('PUT', '/api/control/budget', { budget_cents: Number($('budget-input').value || 0) }); await refresh(); } catch (e) { $('command-status').textContent = e.message; } });
$('detail-close').addEventListener('click', () => { S.selected = null; $('detail').hidden = true; });

const Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
if (Rec) {
  const vb = $('voice-btn'); vb.hidden = false;
  vb.addEventListener('click', () => {
    const r = new Rec(); r.lang = 'et-EE'; r.interimResults = false;
    r.onresult = (ev) => { const t = $('command-text'); t.value = (t.value ? t.value + ' ' : '') + ev.results[0][0].transcript; t.dataset.voice = '1'; };
    r.onerror = () => { $('command-status').textContent = 'Kõnetuvastus ei õnnestunud.'; };
    r.start();
  });
}

const saved = load('axar.build.token');
if (saved) signIn(saved); else showLogin();
