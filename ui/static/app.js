/* SupplyIQ UI — consolidation workspace, planning assistant, plan summary. */
'use strict';
const $ = id => document.getElementById(id);
const XL = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
let runId = null, rgFiles = [], pmFile = null, busy = false;

/* ---------- formatting ---------- */
const money = n => '$' + Number(n || 0).toLocaleString('en-US', {maximumFractionDigits: 0});
const usd2 = n => '$' + Number(n || 0).toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2});
const pct = n => (Number(n || 0) * 100).toFixed(1) + '%';
const kmoney = n => { n = Number(n || 0); const a = Math.abs(n);
  return '$' + (a >= 1e6 ? (n / 1e6).toFixed(2) + 'M' : a >= 1e3 ? Math.round(n / 1e3) + 'K' : n.toFixed(0)); };
const numf = n => Number(n || 0).toLocaleString('en-US');
const size = b => b > 1048576 ? (b / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(b / 1024)) + ' KB';
const esc = s => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
const icon = n => '<svg><use href="#i-' + n + '"/></svg>';

/* ---------- status + run pill ---------- */
function status(text, err) { const s = $('st'); s.textContent = text; s.classList.toggle('err', !!err); }
function setRun(state, text) { const p = $('runpill'); p.className = 'runpill ' + state; $('runtxt').textContent = text; }
function setDownload(on) {
  $('dl').disabled = !on; $('dl').title = on ? 'Download the consolidated workbook' : 'Run a consolidation first';
  $('dl2').style.display = on ? '' : 'none';
}
function download(e) { if (e) e.preventDefault(); if (runId) window.location.href = 'download?run_id=' + encodeURIComponent(runId); }
$('dl').addEventListener('click', download); $('dl2').addEventListener('click', download);

/* ---------- agent fleet ---------- */
async function loadAgents() {
  try {
    const j = await (await fetch('agents')).json(); const a = j.agents || [];
    const on = a.filter(x => x.online).length;
    $('agdot').className = 'dot ' + (on === a.length ? 'ok' : 'bad');
    $('agtxt').textContent = on + '/' + a.length + ' agents online';
    return a;
  } catch (e) { $('agdot').className = 'dot bad'; $('agtxt').textContent = 'Agents unreachable'; return []; }
}
function agentRow(x) {
  return '<div class="arow"><span class="d ' + (x.online ? 'on' : 'off') + '"></span><span class="t"><b>' + esc(x.name) + '</b>'
    + '<small>' + esc(x.role) + '</small></span>'
    + '<span class="s' + (x.online ? '' : ' off') + '">' + (x.online ? 'Online' : 'Offline') + '</span></div>';
}
let agentsBusy = false;
async function refreshAgents() {
  if (agentsBusy) return; agentsBusy = true; $('arefresh').disabled = true; $('arefresh').textContent = 'Checking…';
  if (!$('alist').querySelector('.arow')) $('alist').innerHTML = '<div class="ahint">Checking agents… an idle agent can take a few seconds to wake up.</div>';
  const a = await loadAgents();
  const on = a.filter(x => x.online).length;
  $('asub').textContent = a.length ? on + ' of ' + a.length + ' agents online' : 'Agent status unavailable';
  $('alist').innerHTML = a.length ? a.map(agentRow).join('') : '<div class="ahint">Could not load agent status. Try Refresh.</div>';
  agentsBusy = false; $('arefresh').disabled = false; $('arefresh').textContent = 'Refresh';
}
let navBeforeAgents = null;
function openAgents(e) {
  if (e) e.preventDefault();
  navBeforeAgents = document.querySelector('.nav a.active');
  document.querySelectorAll('.nav a').forEach(a => a.classList.remove('active')); $('agentslink').classList.add('active');
  $('amodal').style.display = 'flex';
  refreshAgents();
}
function closeAgents() {
  $('amodal').style.display = 'none'; $('agentslink').classList.remove('active');
  (navBeforeAgents && navBeforeAgents !== $('agentslink') ? navBeforeAgents : $('navcons')).classList.add('active');
}
$('agentslink').addEventListener('click', openAgents); $('online').addEventListener('click', openAgents);
$('arefresh').addEventListener('click', refreshAgents);
$('aclose').addEventListener('click', closeAgents);
$('amodal').addEventListener('click', e => { if (e.target === $('amodal')) closeAgents(); });
document.addEventListener('keydown', e => { if (e.key === 'Escape' && $('amodal').style.display !== 'none') closeAgents(); });
loadAgents();

/* ---------- navigation ---------- */
function navTo(id, link) {
  document.querySelectorAll('.nav a').forEach(a => a.classList.remove('active')); link.classList.add('active');
  $(id).scrollIntoView({behavior: 'smooth', block: 'start'});
}
$('navcons').addEventListener('click', e => { e.preventDefault(); navTo('inputs', e.currentTarget); });
$('navassist').addEventListener('click', e => { e.preventDefault(); navTo('assistant', e.currentTarget); $('q').focus(); });

/* ---------- file inputs (read into memory at attach time) ---------- */
async function snap(f) { return new File([await f.arrayBuffer()], f.name, {type: f.type || XL}); }
async function snapAll(list) {
  const ok = [], bad = [];
  for (const f of list) {
    if (!/\.xlsx$/i.test(f.name)) { bad.push(f.name + ' (not .xlsx)'); continue; }
    try { ok.push(await snap(f)); } catch (e) { bad.push(f.name); }
  }
  return [ok, bad];
}
function renderFiles() {
  const box = $('files');
  if (!rgFiles.length) { box.innerHTML = ''; return; }
  box.innerHTML = rgFiles.map((f, i) => '<div class="frow"><span class="fi">' + icon('sheet') + '</span><span class="fn"><b>' + esc(f.name)
    + '</b><small>' + size(f.size) + ' · ready</small></span><button class="rm" data-i="' + i + '" title="Remove">' + icon('x') + '</button></div>').join('')
    + '<div class="fsum">' + rgFiles.length + ' regional sheet' + (rgFiles.length > 1 ? 's' : '') + ' attached</div>';
  box.querySelectorAll('.rm').forEach(b => b.addEventListener('click', () => { rgFiles.splice(+b.dataset.i, 1); renderFiles(); readyText(); onFilesChanged(); }));
}
function readyText() {
  status(rgFiles.length ? rgFiles.length + ' sheet(s)' + (pmFile ? ' + product master' : '') + ' ready: run the consolidation, or run the agents one at a time below.'
                        : 'Attach the regional forecast sheets to begin.');
}
async function addFiles(list) {
  const [ok, bad] = await snapAll(list);
  for (const f of ok) { const i = rgFiles.findIndex(x => x.name === f.name); if (i >= 0) rgFiles[i] = f; else rgFiles.push(f); }
  renderFiles(); if (ok.length) onFilesChanged();
  if (bad.length) status('Could not read ' + bad.join(', ') + '. Close it in Excel and attach it again.', true); else readyText();
}
$('rg').addEventListener('change', async e => { await addFiles(e.target.files); e.target.value = ''; });
const drop = $('drop');
['dragenter', 'dragover'].forEach(t => drop.addEventListener(t, e => { e.preventDefault(); drop.classList.add('over'); }));
['dragleave', 'drop'].forEach(t => drop.addEventListener(t, e => { e.preventDefault(); drop.classList.remove('over'); }));
drop.addEventListener('drop', e => addFiles(e.dataTransfer.files));

function renderPm() {
  const row = document.querySelector('.pmrow'); row.classList.toggle('has', !!pmFile);
  $('pmname').textContent = pmFile ? pmFile.name + ' · ' + size(pmFile.size) : 'Optional — stock, capacity, lead times, expiry';
  $('pmbtn').textContent = pmFile ? 'Replace' : 'Attach'; $('pmclear').hidden = !pmFile;
}
$('pm').addEventListener('change', async e => {
  const [ok, bad] = await snapAll(e.target.files); e.target.value = '';
  if (ok[0]) { pmFile = ok[0]; onFilesChanged(); } renderPm();
  if (bad.length) status('Could not read ' + bad.join(', ') + '. Close it in Excel and attach it again.', true); else readyText();
});
$('pmclear').addEventListener('click', () => { pmFile = null; renderPm(); readyText(); onFilesChanged(); });

/* ---------- streaming helper ---------- */
async function readStream(resp, onMsg) {
  const rd = resp.body.getReader(), dec = new TextDecoder(); let buf = '';
  for (;;) {
    const {done, value} = await rd.read(); if (done) break;
    buf += dec.decode(value, {stream: true}); let i;
    while ((i = buf.indexOf('\n')) >= 0) { const ln = buf.slice(0, i).trim(); buf = buf.slice(i + 1); if (ln) { try { onMsg(JSON.parse(ln)); } catch (e) {} } }
  }
  if (buf.trim()) { try { onMsg(JSON.parse(buf)); } catch (e) {} }
}

/* ---------- agents: run all (orchestrator) or any one on its own (direct A2A) ---------- */
const STEPS = [['data_steward', 'Data Steward', 'Validate & normalise the regional sheets', ''],
               ['forecaster', 'Forecaster', 'Consensus forecast & forecast value added', ''],
               ['stock_planner', 'Stock Planner', 'Stock, capacity & supply risk', 'parallel'],
               ['cost', 'Cost', 'Drug cost + freight → landed cost & margin', 'parallel'],
               ['workbook', 'Workbook', 'Assemble workbook & executive narrative', '']];
const AGENT_KEYS = STEPS.filter(s => s[0] !== 'workbook').map(s => s[0]);
const NAME = Object.fromEntries(STEPS.map(s => [s[0], s[1]]));
const DESC = Object.fromEntries(STEPS.map(s => [s[0], s[2]]));
const NEEDS = {data_steward: [], forecaster: ['data_steward'], stock_planner: ['forecaster'], cost: ['data_steward', 'forecaster']};
const pipe = {t0: {}, tick: null, start: 0, text: {}, filesDirty: false};
const names = ks => ks.map(k => NAME[k] || k).join(' and ');
const hhmm = t => new Date(t * 1000).toLocaleTimeString('en-US', {hour: '2-digit', minute: '2-digit'});

function renderPipeline() {
  const p = $('pipeline'); p.hidden = false;
  p.innerHTML = '<div class="ptitle"><b id="ptitle">Agents</b><span class="phint">Run all with <i>Run consolidation</i>, or run any agent on its own</span><span id="ptime"></span></div>'
    + STEPS.map(([k, l, d, tag]) => '<div class="pstep wait" data-k="' + k + '"><span class="pi"></span><span class="pl"><b>' + l
      + (tag ? ' <em class="ptag" title="In a full run, Stock Planner and Cost run at the same time">parallel</em>' : '')
      + '</b><small>' + d + '</small></span><span class="pt"></span>'
      + (k !== 'workbook' ? '<button class="prun" type="button" data-agent="' + k + '" title="Run ' + l
        + ' on its own, directly over A2A">' + icon('play') + 'Run</button>' : '') + '</div>').join('');
}
function startTimer(title) {
  if ($('pipeline').hidden || !$('pipeline').innerHTML) renderPipeline();
  $('ptitle').textContent = title; pipe.t0 = {}; pipe.start = Date.now();
  $('pipeline').querySelectorAll('.pt').forEach(el => el.textContent = '');
  clearInterval(pipe.tick); $('pipeline').classList.add('busy');
  pipe.tick = setInterval(() => {
    const t = $('ptime'); if (t) t.textContent = Math.round((Date.now() - pipe.start) / 1000) + 's';
    $('pipeline').querySelectorAll('.pstep.running').forEach(el => { const s = pipe.t0[el.dataset.k]; if (s) el.querySelector('.pt').textContent = Math.round((Date.now() - s) / 1000) + 's'; });
  }, 1000);
}
function stopTimer() { clearInterval(pipe.tick); $('pipeline').classList.remove('busy'); }
function setStep(k, state, text) {
  const el = $('pipeline').querySelector('[data-k="' + k + '"]'); if (!el) return;
  if (state === 'running' && !pipe.t0[k]) pipe.t0[k] = Date.now();
  if (state === 'done' && pipe.t0[k]) el.querySelector('.pt').textContent = Math.round((Date.now() - pipe.t0[k]) / 1000) + 's';
  if (state === 'done' && text && k !== 'workbook') pipe.text[k] = text;
  el.className = 'pstep ' + state; if (text) el.querySelector('small').textContent = text;
}
function rowState(k, cls, text, canRun, why) {
  const el = $('pipeline').querySelector('[data-k="' + k + '"]'); if (!el) return;
  el.className = 'pstep ' + cls; el.querySelector('small').textContent = text;
  const b = el.querySelector('.prun');
  if (b) { b.disabled = !canRun; b.title = canRun ? 'Run ' + NAME[k] + ' on its own, directly over A2A' : why; }
}
/* Paint each agent's state: done, out of date, ready, or blocked on an earlier agent.
   st = /run_status for the current run, or null when the attached files are not uploaded yet. */
function applyStatus(st) {
  if (!rgFiles.length && !runId) { $('pipeline').hidden = true; return; }
  if ($('pipeline').hidden || !$('pipeline').innerHTML) renderPipeline();
  $('ptitle').textContent = 'Agents';
  const a = (st && st.agents) || {};
  for (const k of AGENT_KEYS) {
    const s = a[k] || {done: false, stale: false, ready: k === 'data_steward' && rgFiles.length > 0,
                       missing: NEEDS[k], changed: []};
    const ready = s.ready || (k === 'data_steward' && rgFiles.length > 0);
    if (s.done && s.stale) rowState(k, 'stale', 'Out of date: ' + names(s.changed) + ' ran again after it. Run it to update.', ready, '');
    else if (s.done) rowState(k, 'done', (pipe.text[k] || 'Done') + ' · ' + hhmm(s.updated), ready, '');
    else if (ready) rowState(k, 'wait ready', DESC[k] + ' · ready to run', true, '');
    else rowState(k, 'wait', 'Needs ' + names(s.missing.length ? s.missing : NEEDS[k]) + ' first', false,
                  'Run ' + names(s.missing.length ? s.missing : NEEDS[k]) + ' first');
  }
  pipe.last = st;
  markSelection();
  const wb = st ? st.workbook : 'none';
  if (wb === 'fresh') rowState('workbook', 'done', 'Workbook and summary are up to date', false, '');
  else if (wb === 'stale') rowState('workbook', 'stale', 'Out of date: rebuilds when every agent above is up to date', false, '');
  else rowState('workbook', 'wait', 'Builds automatically once all four agents have run', false, '');
  setDownload(wb !== 'none');
}
async function refreshStatus() {
  if (!runId || pipe.filesDirty) { applyStatus(null); return null; }
  try { const st = await (await fetch('run_status?run_id=' + encodeURIComponent(runId))).json(); applyStatus(st); return st; }
  catch (e) { return null; }
}
function onFilesChanged() { if (runId) pipe.filesDirty = true; pipe.text = {}; applyStatus(null); updatePick(); }

/* Read one NDJSON stream from a run endpoint into the agent rows. */
async function streamRun(url, init) {
  let ok = false, err = '', workbook = false, hint = '';
  try {
    const r = await fetch(url, init);
    if (!r.ok) { let t = await r.text(); try { t = JSON.parse(t).error || t; } catch (e) {} throw new Error(String(t).slice(0, 200)); }
    await readStream(r, m => {
      if (m.type === 'start') runId = m.run_id;
      else if (m.type === 'step') setStep(m.key, m.state, m.text);
      else if (m.type === 'done') { runId = m.run_id; ok = true; workbook = !!m.workbook; hint = m.text || ''; }
      else if (m.type === 'error') err = m.text;
    });
  } catch (e) { err = e.message; }
  return {ok, err, workbook, hint};
}
function lockUi(on, pill) { busy = on; $('consolidate').disabled = on; if (pill) setRun('running', pill); updatePick(); }

/* Full run: the orchestrator runs every agent by dependency (Stock Planner || Cost). */
$('consolidate').addEventListener('click', async () => {
  if (busy) return;
  if (!rgFiles.length) { status('Attach the regional forecast sheets first.', true); return; }
  const fd = new FormData(); for (const f of rgFiles) fd.append('regions', f, f.name); if (pmFile) fd.append('product_master', pmFile, pmFile.name);
  lockUi(true, 'Consolidating…'); status('Orchestrator running all agents over A2A…'); setDownload(false);
  pipe.text = {}; renderPipeline(); startTimer('Full run · ' + rgFiles.length + ' regional sheet(s)');
  const r = await streamRun('consolidate_stream', {method: 'POST', body: fd});
  stopTimer();
  if (r.ok) pipe.filesDirty = false;
  await refreshStatus();
  lockUi(false);
  if (r.ok) {
    setRun('done', 'Completed · ' + new Date().toLocaleTimeString('en-US', {hour: '2-digit', minute: '2-digit'}));
    status('Consolidation complete. Review the summary, download the workbook, or ask the assistant.');
    sysMessage('Plan consolidated across ' + rgFiles.length + ' regional sheet(s). Ask about demand vs supply, freight and drug costs, stock-outs, reorders, expiry, usage history or margins.');
    loadSummary();
  } else { setRun('error', 'Failed'); status('Consolidation failed: ' + (r.err || 'see the agents above') + '.', true); }
});

/* Single agent: upload the attached files if needed, then call that agent directly (no orchestrator). */
async function ensureRun() {
  if (runId && !pipe.filesDirty) return;
  if (!rgFiles.length) throw new Error('Attach the regional forecast sheets first');
  const fd = new FormData(); for (const f of rgFiles) fd.append('regions', f, f.name); if (pmFile) fd.append('product_master', pmFile, pmFile.name);
  const r = await fetch('upload', {method: 'POST', body: fd});
  if (!r.ok) throw new Error('Upload failed: HTTP ' + r.status);
  runId = (await r.json()).run_id; pipe.filesDirty = false; pipe.text = {};
  $('sumbody').innerHTML = EMPTY; $('summeta').textContent = 'No consolidation yet';
}
/* Run the chosen agents: one -> called directly over A2A (no orchestrator);
   several -> the orchestrator runs just those, by dependency. */
async function runAgents(keys) {
  if (busy || !keys.length) return;
  const label = keys.map(k => NAME[k]).join(', ');
  const one = keys.length === 1;
  lockUi(true, 'Running ' + (one ? NAME[keys[0]] : keys.length + ' agents') + '…');
  status(one ? 'Calling ' + label + ' directly over A2A (no orchestrator)…'
             : 'Orchestrator running ' + label + ' by dependency…');
  let r;
  try {
    await ensureRun(); await refreshStatus();
    startTimer(one ? label + ' · run on its own' : 'Selected agents · ' + label);
    const first = AGENT_KEYS.filter(k => keys.includes(k) && NEEDS[k].every(n => !keys.includes(n)));
    first.forEach(k => setStep(k, 'running', DESC[k]));
    r = await streamRun('agent_run_stream', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                             body: JSON.stringify({run_id: runId, agents: keys})});
  } catch (err) { r = {ok: false, err: err.message}; }
  stopTimer();
  await refreshStatus();
  lockUi(false);
  const t = new Date().toLocaleTimeString('en-US', {hour: '2-digit', minute: '2-digit'});
  if (r.ok) {
    setRun('done', (one ? label : keys.length + ' agents') + ' done · ' + t);
    if (r.workbook) { status(label + ' ran. Every agent is up to date, so the summary and workbook were rebuilt.'); loadSummary(); }
    else status(label + ' ran. ' + (r.hint || ''));
  } else {
    setRun('error', 'Failed');
    keys.forEach(k => { const el = $('pipeline').querySelector('[data-k="' + k + '"]'); if (el && /running|wait/.test(el.className)) setStep(k, 'error', r.err || 'Failed'); });
    status('Could not run ' + label + ': ' + (r.err || 'see the agents above') + '.', true);
  }
}
$('pipeline').addEventListener('click', e => {
  const b = e.target.closest('.prun'); if (!b || b.disabled) return;
  runAgents([b.dataset.agent]);
});

/* ---------- sidebar: choose which agents run ---------- */
const PICK_KEY = 'supplyiq.agents';
const picks = () => [...document.querySelectorAll('#agpick input')];
const selected = () => picks().filter(i => i.checked).map(i => i.value);
try {
  const saved = JSON.parse(localStorage.getItem(PICK_KEY) || 'null');
  if (Array.isArray(saved)) picks().forEach(i => { i.checked = saved.includes(i.value); });
} catch (e) {}
function markSelection() {
  const sel = selected();
  AGENT_KEYS.forEach(k => { const el = $('pipeline').querySelector('[data-k="' + k + '"]');
    if (el) el.classList.toggle('unsel', !sel.includes(k) && !/running/.test(el.className)); });
}
/* What would stop the selection from running: needs that are neither selected nor already done. */
function pickProblems(sel) {
  const done = k => !!(pipe.last && !pipe.filesDirty && pipe.last.agents[k] && pipe.last.agents[k].done);
  return sel.flatMap(k => {
    const lacking = NEEDS[k].filter(n => !sel.includes(n) && !done(n));
    return lacking.length ? [NAME[k] + ' needs ' + names(lacking)] : [];
  });
}
function updatePick() {
  const sel = selected(), hint = $('pickhint'), btn = $('runsel');
  $('runseln').textContent = sel.length ? ' (' + sel.length + ')' : '';
  const haveInputs = rgFiles.length > 0 || (runId && !pipe.filesDirty);
  const probs = pickProblems(sel);
  let msg = '', bad = false;
  if (!haveInputs) msg = 'Attach the regional sheets first.';
  else if (!sel.length) msg = 'Tick at least one agent.';
  else if (probs.length) { msg = probs.join('; ') + ': tick it too, or run it first.'; bad = true; }
  else if (sel.length === 1) msg = 'Runs ' + NAME[sel[0]] + ' on its own, directly over A2A.';
  else if (sel.length === AGENT_KEYS.length) msg = 'Runs all four by dependency (Stock Planner and Cost in parallel).';
  else msg = 'Runs these ' + sel.length + ' by dependency; the others keep their last results.';
  hint.textContent = msg; hint.classList.toggle('bad', bad);
  btn.disabled = busy || !haveInputs || !sel.length || probs.length > 0;
}
picks().forEach(i => i.addEventListener('change', () => {
  try { localStorage.setItem(PICK_KEY, JSON.stringify(selected())); } catch (e) {}
  markSelection(); updatePick();
}));
$('runsel').addEventListener('click', () => { if (!$('runsel').disabled) runAgents(selected()); });
updatePick();

/* ---------- planning assistant ---------- */
const chat = $('chat'), q = $('q'), send = $('send');
function bubble(cls, html) {
  $('chatempty').style.display = 'none';
  const d = document.createElement('div'); d.className = 'msg ' + cls; d.innerHTML = html; chat.appendChild(d);
  chat.scrollTop = chat.scrollHeight; return d;
}
function sysMessage(text) { bubble('sys', esc(text)); }
function renderMd(t) {
  const lines = esc(t).split('\n'), out = []; let i = 0;
  while (i < lines.length) {
    if (/^\s*\|.*\|\s*$/.test(lines[i]) && i + 1 < lines.length && /^\s*\|[\s:|-]+\|\s*$/.test(lines[i + 1])) {
      const hd = lines[i].trim().replace(/^\||\|$/g, '').split('|').map(s => s.trim()); i += 2; const rows = [];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) { rows.push(lines[i].trim().replace(/^\||\|$/g, '').split('|').map(s => s.trim())); i++; }
      out.push('<table class="md"><tr>' + hd.map(h => '<th>' + h + '</th>').join('') + '</tr>' + rows.map(r => '<tr>' + r.map(c => '<td>' + c + '</td>').join('') + '</tr>').join('') + '</table>');
    } else if (/^\s*([*\-•]|\d+[.)])\s+/.test(lines[i])) {
      const ordered = /^\s*\d+[.)]\s+/.test(lines[i]), items = [];
      while (i < lines.length && /^\s*([*\-•]|\d+[.)])\s+/.test(lines[i])) { items.push(lines[i].replace(/^\s*([*\-•]|\d+[.)])\s+/, '')); i++; }
      const tag = ordered ? 'ol' : 'ul';
      out.push('<' + tag + ' class="mdl">' + items.map(x => '<li>' + x + '</li>').join('') + '</' + tag + '>');
    } else if (/^\s*#{1,6}\s+/.test(lines[i])) { out.push('<b class="mdh">' + lines[i].replace(/^\s*#{1,6}\s+/, '') + '</b>'); i++; }
    else { out.push(lines[i]); i++; }
  }
  return out.join('\n').replace(/\n+(<table|<ul|<ol|<b class="mdh")/g, '\n$1').replace(/(<\/table>|<\/ul>|<\/ol>|<\/b>(?=\n))\n+/g, '$1')
    .replace(/^\n+|\n+$/g, '').replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/`([^`]+)`/g, '$1');
}
async function ask(text) {
  if (!text || send.disabled) return;
  bubble('u', esc(text)); q.value = ''; q.style.height = 'auto'; send.disabled = true;
  const w = bubble('a', '<div class="live"><span class="spin"></span><span class="ltxt">Analyst agent is reading your question</span><span class="lt"></span></div>');
  const ltxt = w.querySelector('.ltxt'), lt = w.querySelector('.lt'), t0 = Date.now();
  const tick = setInterval(() => { lt.textContent = Math.round((Date.now() - t0) / 1000) + 's'; }, 1000);
  try {
    const r = await fetch('ask_stream', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({question: text, run_id: runId})});
    if (!r.ok) throw new Error('HTTP ' + r.status);
    let ans = null, used = [];
    await readStream(r, m => {
      if (m.type === 'status') { ltxt.textContent = m.text + '…'; chat.scrollTop = chat.scrollHeight; }
      else if (m.type === 'answer') { ans = m.text; used = m.tools || []; if (m.run_id) runId = m.run_id; }
      else if (m.type === 'error') ans = 'Sorry — the assistant hit an error: ' + m.text;
    });
    const names = {query_planning_data: 'consolidated plan', query_demand_supply: 'demand vs supply lookup'};
    w.innerHTML = renderMd(ans || '(no answer)') + (used.length ? '<div class="used">Sources: ' + used.map(u => names[u] || u).join(', ')
      + ' · ' + Math.round((Date.now() - t0) / 1000) + 's</div>' : '');
  } catch (e) { w.textContent = 'Error: ' + e.message; }
  clearInterval(tick); send.disabled = false; chat.scrollTop = chat.scrollHeight;
}
send.addEventListener('click', () => ask(q.value.trim()));
q.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); ask(q.value.trim()); } });
q.addEventListener('input', () => { q.style.height = 'auto'; q.style.height = Math.min(q.scrollHeight, 140) + 'px'; });
const sugmenu = $('sugmenu');
$('sugbtn').addEventListener('click', e => { e.stopPropagation(); sugmenu.hidden = !sugmenu.hidden; });
document.addEventListener('click', e => { if (!sugmenu.hidden && !sugmenu.contains(e.target)) sugmenu.hidden = true; });
sugmenu.querySelectorAll('a').forEach(a => a.addEventListener('click', () => { q.value = a.textContent; q.dispatchEvent(new Event('input')); sugmenu.hidden = true; q.focus(); }));
function clearChat() { chat.querySelectorAll('.msg').forEach(m => m.remove()); $('chatempty').style.display = ''; }
$('clearchat').addEventListener('click', clearChat);

/* ---------- plan summary ---------- */
const EMPTY = '<div class="sumempty">Run a consolidation to see demand, cost &amp; margin, supply risk and usage history here.</div>';
const kv = (k, v) => '<div class="kv"><span>' + k + '</span><b>' + v + '</b></div>';
async function loadSummary() {
  if (!runId) return;
  try {
    const s = await (await fetch('summary?run_id=' + encodeURIComponent(runId))).json(); if (!s || !s.skus) return;
    $('summeta').textContent = s.regions + ' regions · ' + s.skus + ' products · ' + s.months + '-mo horizon · ' + (s.history_months || 0) + '-mo history';
    const adj = s.adj_pct || 0;
    let h = '<div class="kpis">'
      + '<div class="kpi"><small>Consensus demand</small><b>' + numf(s.consensus_units) + '</b><span class="' + (adj >= 0 ? 'up' : 'down') + '">' + (adj >= 0 ? '+' : '') + pct(adj) + ' vs baseline</span></div>'
      + '<div class="kpi"><small>Revenue</small><b>' + money(s.revenue) + '</b><span>forecast horizon</span></div>'
      + '<div class="kpi"><small>Landed cost</small><b>' + money(s.landed) + '</b><span>incl. ' + kmoney(s.commute) + ' freight</span></div>'
      + '<div class="kpi"><small>Net margin</small><b>' + pct(s.net_pct) + '</b><span>' + kmoney(s.net_margin) + ' · gross ' + pct(s.gross_pct) + '</span></div></div>';
    const d = s.demand_supply || {};
    if (d.demand) {
      h += '<div class="sec"><h3>Demand vs supply</h3><div class="bar"><i style="width:' + Math.min(100, (d.fill_rate || 0) * 100).toFixed(1) + '%"></i></div>'
        + kv('Fill rate', pct(d.fill_rate)) + kv('Demand / supply', numf(d.demand) + ' / ' + numf(d.supply) + ' units')
        + kv('Shortfall', numf(d.gap) + ' units · ' + d.short_months + ' product-months') + '</div>';
    }
    h += '<div class="sec"><h3>Supply risk</h3>' + ((s.top_risks && s.top_risks.length)
      ? s.top_risks.map(r => '<div class="risk"><span class="badge ' + esc(r.level) + '">' + esc(r.level) + '</span><div><b>' + esc(r.product)
        + '</b><span>' + esc(r.issues) + '</span></div></div>').join('')
      : '<div class="risk"><span class="badge Low">Low</span><div><b>No material supply risks</b><span>All products within capacity and cover</span></div></div>') + '</div>';
    if (s.drug_costs && s.drug_costs.length) {
      h += '<div class="sec"><h3>Cost per unit (USD)</h3><table class="sum"><tr><th>Product</th><th class="v">Drug cost</th><th class="v">Freight</th><th class="v">Landed</th></tr>'
        + s.drug_costs.map(c => '<tr><td>' + esc(c.product) + '</td><td class="v">' + usd2(c.drug_cost) + '</td><td class="v">' + usd2(c.freight)
          + '<small>' + usd2(c.freight_min) + '–' + usd2(c.freight_max) + '</small></td><td class="v">' + usd2(c.landed) + '</td></tr>').join('') + '</table></div>';
    }
    if (s.sources && s.sources.length) {
      h += '<div class="sec"><h3>Supply sources · ' + s.lanes + ' lanes</h3><div class="chips">' + s.sources.map(x => '<span class="chip">' + esc(x) + '</span>').join('') + '</div></div>';
    }
    if (s.usage && s.usage.length) {
      h += '<div class="sec"><h3>5-year usage (units / month)</h3><table class="sum"><tr><th>Product</th><th class="v">Min</th><th class="v">Avg</th><th class="v">Max</th></tr>'
        + s.usage.map(u => '<tr><td>' + esc(u.product) + '</td><td class="v">' + numf(u.min) + '</td><td class="v">' + numf(u.avg) + '</td><td class="v">' + numf(u.max) + '</td></tr>').join('') + '</table></div>';
    }
    $('sumbody').innerHTML = h;
  } catch (e) { /* summary is best-effort */ }
}

/* ---------- new consolidation ---------- */
$('newchat').addEventListener('click', e => {
  e.preventDefault(); if (busy) return;
  runId = null; rgFiles = []; pmFile = null; pipe.filesDirty = false; pipe.text = {}; pipe.last = null; renderFiles(); renderPm(); clearChat(); updatePick();
  $('pipeline').hidden = true; $('pipeline').innerHTML = ''; setDownload(false); setRun('idle', 'No run yet');
  $('sumbody').innerHTML = EMPTY; $('summeta').textContent = 'No consolidation yet'; readyText();
  document.querySelectorAll('.nav a').forEach(a => a.classList.remove('active')); $('navcons').classList.add('active');
  $('inputs').scrollIntoView({behavior: 'smooth', block: 'start'});
});
