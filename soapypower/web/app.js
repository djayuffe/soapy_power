'use strict';

const $ = id => document.getElementById(id);
let token = document.querySelector('meta[name="csrf-token"]').content;
function loadDismissed() {
  try {
    const ids = JSON.parse(localStorage.getItem('soapyDismissedJobs') || '[]');
    return new Set(Array.isArray(ids) ? ids.filter(x => typeof x === 'string').slice(-100) : []);
  } catch { return new Set(); }  // private browsing or blocked storage: dismissals last for this page only
}
const model = {
  state: null, selected: null, detail: null, epoch: 0,
  connected: false, lastState: 0, lastDetail: 0, polling: false,
  timer: null, failures: 0, action: null, awaiting: null, awaitingJob: null, confirmation: null,
  detailController: null, toastTimer: null, drawPending: false, tableSignature: null, pendingLocal: null, chartSignature: null,
  jobSignature: null, dismissed: loadDismissed()
};
const finite = value => typeof value === 'number' && Number.isFinite(value);
const format = (value, digits = 1) => finite(value)
  ? value.toLocaleString(undefined, {maximumFractionDigits: digits}) : '—';
const duration = value => finite(value) && value >= 0
  ? `${Math.floor(value / 60)}m ${Math.floor(value % 60)}s` : '—';
const stamp = value => value && Number.isFinite(Date.parse(value))
  ? new Date(value).toLocaleString() : '—';
const put = (id, value) => { $(id).textContent = value ?? '—'; };
const active = session => ['running', 'paused'].includes(session?.status);
const fresh = () => model.connected && Date.now() - model.lastState < 10000;

function notify(message) {
  put('toast', message);
  $('toast').hidden = false;
  clearTimeout(model.toastTimer);
  model.toastTimer = setTimeout(() => { $('toast').hidden = true; }, 7000);
}

async function request(path, data, refreshToken = true, signal = null, requestId = null) {
  if (data && !requestId) requestId = crypto.randomUUID().replaceAll('-', '');
  let traceId=typeof crypto!=='undefined'&&crypto.randomUUID?crypto.randomUUID().replaceAll('-', ''):null;
  const controller = new AbortController();
  const abort = () => controller.abort();
  signal?.addEventListener('abort', abort, {once: true});
  if(signal?.aborted)controller.abort();
  const timer = setTimeout(abort, path === '/api/radio/decode' ? 60000 : data ? 15000 : 7000);
  try {
    const response = await fetch(path, {
      cache: 'no-store', signal: controller.signal,
      headers: {...(traceId?{'X-Trace-ID':traceId}:{}),...(data?{'Content-Type':'application/json','X-CSRF-Token':token,'X-Request-ID':requestId}:{})},
      ...(data ? {method: 'POST', body: JSON.stringify(data)} : {})
    });
    traceId=response.headers?.get?.('X-Trace-ID')||traceId;
    if (response.status === 403 && data && refreshToken) {
      const page = await fetch('/', {cache: 'no-store', signal: controller.signal});
      const html = new DOMParser().parseFromString(await page.text(), 'text/html');
      const next = html.querySelector('meta[name="csrf-token"]')?.content;
      if (next && next !== token) {
        token = next;
        return request(path, data, false, signal, requestId);
      }
    }
    const text = await response.text();
    let result;
    if(!text&&response.status===503)throw new Error('Server is busy or unavailable. Refresh status before retrying.');
    try { result = JSON.parse(text); }
    catch { throw new Error(`Invalid server response (HTTP ${response.status}).`); }
    if (!response.ok) throw new Error(result.error || `HTTP ${response.status}`);
    return result;
  } catch (error) {
    if (error.name === 'AbortError') {
      if (signal?.aborted) throw error;
      error = new Error(data
        ? 'Request timed out. Its outcome is unknown; refresh job status before retrying.'
        : 'Server response timed out.');
    }
    if(traceId&&/^[a-f0-9]{32}$/.test(traceId)&&!error.traceId){error.traceId=traceId;error.message+=' [trace '+traceId+']';}
    throw error;
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener('abort', abort);
  }
}

function selectSession(id) {
  model.detailController?.abort();
  model.selected = id;
  if(typeof visualSelectionChanged==='function')visualSelectionChanged();
  if(typeof satelliteSelectionChanged==='function')satelliteSelectionChanged();
  model.epoch += 1;
  if(typeof atlasSelectionChanged==='function')atlasSelectionChanged();
  model.detail = null;
  if (typeof sessionsVisuals === 'function') sessionsVisuals({});
  model.lastDetail = 0;
  renderEmpty();
  renderActions();
}

async function poll() {
  if (model.polling) return;
  clearTimeout(model.timer);
  model.polling = true;
  try {
    const state = await request('/api/state');
    if (!Array.isArray(state.sessions) || !Array.isArray(state.jobs)) {
      throw new Error('Server returned an invalid workspace snapshot.');
    }
    const firstState = !model.state;
    model.state = state;
    if (firstState && $('scan-dialog').open) schedule();  // a dialog opened from a link before the first snapshot
    model.connected = true;
    model.lastState = Date.now();
    model.failures = 0;
    put('connection', 'Connected');
    put('runner-label', state.runner_ready ? 'Runner available' : 'Runner unavailable');
    if (model.awaiting) {
      const created = state.sessions.find(s => !model.awaiting.has(s.id) && /-\d{8}-\d{6}$/.test(s.id));
      if (created) { selectSession(created.id); model.awaiting = null; model.awaitingJob=null; }
      else { const job=state.jobs.find(item=>item.id===model.awaitingJob); if(job&&['finished','rejected','interrupted'].includes(job.state)){model.awaiting=null;model.awaitingJob=null;notify('Job ended without a new capture. Inspect the runner status and log.');} }
    }
    if (model.selected && !state.sessions.some(s => s.id === model.selected)) selectSession(null);
    if (!model.selected && state.sessions.length) {
      selectSession((state.sessions.find(active) || state.sessions.find(s => !s.archived) || state.sessions[0]).id);
    }
    renderSessions();
    renderJobs();
    renderActions();
    if (typeof sessionsSync === 'function') sessionsSync();
    if (typeof consoleContext === 'function') consoleContext();
    if (typeof atlasSync === 'function') atlasSync();
    if (model.selected) {
      const id = model.selected, epoch = model.epoch;
      const controller = new AbortController();
      model.detailController = controller;
      try {
        const detail = await request('/api/session?id=' + encodeURIComponent(id), null, true, controller.signal);
        if (epoch === model.epoch && id === model.selected) {
          if (detail.session?.id !== id) throw new Error('Session response did not match the selection.');
          model.detail = detail;
          model.lastDetail = Date.now();
          renderDetail();
          if (typeof sessionsVisuals === 'function') sessionsVisuals(detail);
          if (typeof consoleContext === 'function') consoleContext();
        }
      } catch (error) {
        if (error.name !== 'AbortError') {
          model.lastDetail = 0;
          showNotice('Session could not be refreshed: ' + error.message);
        }
      }
    }
  } catch (error) {
    model.connected = false;
    model.failures += 1;
    put('connection', 'Disconnected');
    showNotice('Connection lost. Displayed values are saved snapshots. ' + error.message);
  } finally {
    model.polling = false;
    renderActions();
    const delay = document.hidden ? 15000 : Math.min(20000, 2000 * 2 ** Math.min(model.failures, 3));
    model.timer = setTimeout(poll, delay);
  }
}

function refresh() {
  clearTimeout(model.timer);
  if (!model.polling) poll();
}

function showNotice(message) {
  put('notice', message);
  $('notice').hidden = !message;
}

function renderActions() {
  const online = fresh();
  const state = model.state;
  const selected = model.detail?.session?.id === model.selected;
  const detailFresh = selected && Date.now() - model.lastDetail < 10000;
  const maintenance = state?.storage?.jobs?.some(j => ['queued', 'running'].includes(j.state));
  const canQueue = online && !maintenance && !!state?.runner_ready && !state?.busy && !model.action && !model.awaiting;
  // A scan with a start time can be scheduled while the runner is busy; the server enforces the same rule.
  const canSchedule = online && !maintenance && !!state?.runner_ready && !model.action && !model.awaiting;
  for (const id of ['new-scan', 'scan-nav', 'start-scan']) $(id).disabled = !canSchedule;
  if ($('scan-dialog').open && $('device').value !== 'bladerf' && ['satellite', 'hopscan'].includes($('workflow').value)) {
    $('start-scan').disabled = !canSchedule || !preview.result || !!preview.result.disk?.blocked;
  }
  $('probe-button').disabled = !canQueue;
  const detail = model.detail;
  $('generate-report').disabled = !canQueue || !detailFresh || active(detail?.session)
    || !/^(superscan|hopscan|fullrange)-\d{8}-\d{6}$/.test(model.selected || '');
  if ($('atlas-generate')) $('atlas-generate').disabled = $('generate-report').disabled;
  const pending = model.pendingLocal?.session === model.selected || detail?.pending_control || (active(detail?.session) && detail?.stop_requested);
  for (const [id, available] of [['pause-scan', detail?.can_pause], ['resume-scan', detail?.can_resume],
    ['retry-scan', detail?.can_retry], ['stop-scan', detail?.can_stop]]) {
    $(id).hidden = !available;
    $(id).disabled = !online || !detailFresh || !!model.action ||
      (id !== 'stop-scan' && !!pending) || (id === 'stop-scan' && detail?.stop_requested) ||
      (id === 'retry-scan' && !active(detail?.session) && !canQueue);
  }
  $('confirm-stop').disabled = !!model.action || !online || (model.confirmation?.action !== 'cancel' && !detailFresh);
  if (online) {
    if (maintenance) showNotice('Session maintenance is running. Acquisition admission resumes when it finishes.');
    else if (!state?.runner_ready) showNotice('Saved-results mode. ' + (state.runner_message || 'The scan runner is not loaded.'));
    else if (state.busy) showNotice('Runner reserved by a queued or active job. Scans with a start time can still be scheduled.');
    else if (detailFresh) showNotice(null);
  }
}

function renderSessions() {
  const body = $('session-list');
  const signature=JSON.stringify([model.selected,model.state.sessions]);
  if(signature===model.tableSignature)return;
  model.tableSignature=signature;
  const focused=body.contains(document.activeElement)?document.activeElement.dataset.session:null;
  const fragment = document.createDocumentFragment();
  const known = new Set(['running', 'paused', 'completed', 'cancelled', 'incomplete', 'failed',
    'interrupted', 'saved', 'reporting', 'report_failed', 'invalid']);
  for (const session of model.state.sessions) {
    if (typeof sessionVisible === 'function' && !sessionVisible(session)) continue;
    const row = document.createElement('tr');
    row.classList.toggle('selected', session.id === model.selected);
    const cell = () => row.appendChild(document.createElement('td'));
    const button = document.createElement('button');
    button.textContent = session.label || session.id; button.title = session.id + (session.archived ? ' · archived' : ''); button.dataset.session=session.id;
    button.onclick = () => {
      model.awaiting = null;
      selectSession(session.id);
      renderSessions();
      refresh();
    };
    cell().append(button);
    const badge = document.createElement('span');
    badge.className = 'status ' + (known.has(session.status) ? session.status : 'invalid');
    badge.textContent = String(session.status || 'unknown').replaceAll('_', ' ');
    cell().append(badge);
    cell().textContent = duration(session.credited_s);
    cell().textContent = format(session.records, 0);
    const reportCell = cell();
    if (session.report_url?.startsWith('/files/')) {
      const link = document.createElement('a');
      link.href = session.report_url; link.textContent = 'Report'; link.target = '_blank'; link.rel = 'noopener';
      reportCell.append(link);
    } else reportCell.textContent = '—';
    if (session.atlas && typeof atlasOpen === 'function') {
      const open = document.createElement('button');
      open.className = 'link-button'; open.textContent = 'Atlas'; open.title = 'Show this run in the session atlas';
      open.onclick = () => atlasOpen(session.id);
      reportCell.append(' · ', open);
    }
    fragment.append(row);
  }
  if (!fragment.childNodes.length) {
    const row = document.createElement('tr'), cell = document.createElement('td');
    cell.colSpan = 5; cell.className = 'empty-row'; cell.textContent = 'No saved sessions.';
    row.append(cell); fragment.append(row);
  }
  body.replaceChildren(fragment);
  if(focused) [...body.querySelectorAll('button')].find(button=>button.dataset.session===focused)?.focus({preventScroll:true});
}

const epochTime = t => finite(t) ? new Date(t * 1000).toLocaleString(undefined,
  {weekday: 'short', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit'}) : '—';
const interval = s => s >= 86400 && s % 86400 === 0 ? `${s / 86400} d` : s >= 3600 && s % 3600 === 0 ? `${s / 3600} h` : `${Math.round(s / 60)} min`;
const FAILED = ['failed', 'interrupted', 'expired'];

function renderJobs() {
  const state = model.state, jobs = state?.jobs || [], pending = state?.pending || [], runner = state?.runner || {};
  const job = jobs[0];
  put('job-status', job ? `${job.id || job.mode || 'Job'} · ${job.outcome || job.state || 'unknown'}${job.exit != null ? ' · exit ' + job.exit : ''}` : 'No runner jobs recorded');
  put('runner-summary', !runner.version ? 'Runner heartbeat not seen yet (the launch agent starts the runner within 15 s).'
    : `Runner v${runner.version} · ${runner.state || 'unknown'}${runner.next_start_utc ? ' · next scheduled start ' + stamp(runner.next_start_utc) : ''}${runner.time_zone ? ' · ' + runner.time_zone : ''}`);
  const failed = jobs.find(j => FAILED.includes(j.outcome) && !j.resolved_by);
  const when = failed && Date.parse(failed.finished_utc || failed.utc || '');
  const recent = failed && Number.isFinite(when) && Date.now() - when < 6 * 3600e3 && !model.dismissed.has(failed.id);
  $('job-alert').hidden = !recent;
  if (recent) put('job-alert-text', `${failed.id}: ${failed.message}`);
  const signature = JSON.stringify([pending, jobs.slice(0, 10).map(j => [j.id, j.state, j.outcome, j.message, j.session])]);
  if (signature === model.jobSignature) return;
  model.jobSignature = signature;
  const rows = [];
  for (const p of pending) rows.push({id: p.id, kind: p.kind, state: p.due ? 'queued' : 'scheduled',
    time: p.due ? 'next' : epochTime(p.not_before), series: !!p.series, cancel: p.series || p.id,
    detail: (p.series ? `Occurrence ${p.occurrence} of ${p.repeat_count}, every ${interval(p.repeat_every_s)}. ` : '')
      + (p.due ? 'Starts when the runner is free.' : 'Waits for its start time.')});
  for (const j of jobs.slice(0, 10)) {
    if (!j.id) continue;
    rows.push({id: j.id, kind: j.kind || j.mode || '', state: j.resolved_by ? 'resolved' : j.outcome === 'ok' ? 'completed' : j.outcome,
      time: stamp(j.finished_utc || j.started_utc || j.utc), detail: j.message, session: j.session,
      series: !!j.series, cancel: j.state === 'running' && (j.series || !['stopping','reporting','finalizing'].includes(j.outcome)) ? (j.series || j.id) : null, running: j.state === 'running'});
  }
  const body = $('job-list'), fragment = document.createDocumentFragment();
  for (const row of rows) {
    const tr = document.createElement('tr'), cell = () => tr.appendChild(document.createElement('td'));
    cell().textContent = row.id;
    cell().textContent = row.kind || '—';
    const badge = document.createElement('span');
    badge.className = 'status ' + row.state; badge.textContent = row.state === 'completed' ? 'done' : row.state;
    cell().append(badge);
    cell().textContent = row.time;
    const detail = cell(); detail.className = 'detail'; detail.textContent = row.detail || '';
    if (row.session) {
      const open = document.createElement('button');
      open.className = 'ghost small'; open.textContent = 'Open session';
      open.onclick = () => { model.awaiting = null; selectSession(row.session); renderSessions(); refresh(); };
      detail.append(open);
    }
    const action = cell();
    if (row.cancel) {
      const button = document.createElement('button');
      button.className = 'ghost small'; button.textContent = row.series ? 'Cancel series' : 'Cancel';
      button.onclick = () => confirmCancel(row);
      action.append(button);
    }
    fragment.append(tr);
  }
  if (!rows.length) {
    const tr = document.createElement('tr'), td = document.createElement('td');
    td.colSpan = 6; td.className = 'empty-row'; td.textContent = 'No queued or recent runner jobs.';
    tr.append(td); fragment.append(tr);
  }
  body.replaceChildren(fragment);
}

function confirmCancel(row) {
  model.confirmation = {action: 'cancel', job: row.cancel};
  put('confirm-title', row.series ? 'Cancel this repeating scan?' : 'Cancel this job?');
  put('confirm-message', row.running
    ? 'The runner stops the running request. Supervised satellite captures stop gracefully: accepted data is kept and the report is generated.'
    : row.series ? 'Every remaining occurrence is removed from the queue.' : 'The request is removed from the queue before it starts.');
  put('confirm-stop', 'Cancel job');
  $('confirm-dialog').showModal(); renderActions();
}
$('job-alert-close').onclick = () => {
  const failed = (model.state?.jobs || []).find(j => FAILED.includes(j.outcome));
  if (failed) model.dismissed.add(failed.id);
  // Kept across reloads: a dismissed failure must not come back every time the page loads.
  try { localStorage.setItem('soapyDismissedJobs', JSON.stringify([...model.dismissed].slice(-100))); } catch { /* storage off */ }
  $('job-alert').hidden = true;
};

function renderEmpty() {
  for (const id of ['acquisition-state', 'duration-value', 'record-value', 'recovery-value', 'temperature',
    'peak-value', 'p999-value', 'lo-value', 'continuity-value', 'rf-value', 'rate-value', 'gain-value',
    'resolution-value', 'frame-time', 'progress-percent']) put(id, '—');
  put('selected-name', model.selected || 'No session selected');
  put('acquisition-note', model.selected ? 'Loading selected session' : 'Select a session');
  put('spectrum-subtitle', 'No frame loaded');
  $('spectrum-empty').hidden = false;
  $('report-link').hidden = true;
  $('observatory-link').hidden = true;
  $('open-atlas').hidden = true;
  $('open-waterfall').hidden = true;
  $('open-expert-job').hidden = true;
  $('control-status').hidden = true;
  $('progress-bar').style.width = '0%';
  put('log', 'No log loaded.');
  model.chartSignature=null;
  scheduleDraw();
}

function renderDetail() {
  if(typeof overviewSync==='function')overviewSync();
  const detail = model.detail, session = detail.session, live = typeof overviewDisplayedFrame==='function'?overviewDisplayedFrame():detail.live;
  const local=model.pendingLocal;
  if(local?.session===session.id && (!active(session)||detail.pending_control||(detail.controls||[]).some(event=>event.id===local.id)||detail.stop_requested)) model.pendingLocal=null;
  put('acquisition-state', String(session.status).replaceAll('_', ' '));
  put('acquisition-note', session.requested_s != null ? `${session.attempts} finalized attempt${session.attempts === 1 ? '' : 's'}` : 'No supervision manifest');
  put('duration-value', duration(session.credited_s));
  $('open-expert-job').hidden = !session.expert;
  put('duration-note', session.expert ? 'Expert process budget; no qualified-time credit' : session.status === 'running' && finite(session.live_estimated_s)
    ? `Unvalidated span estimate: ${duration(session.live_estimated_s)}` : 'Confirmed accepted time');
  put('record-value', format(session.records, 0));
  put('record-note', session.expert ? 'Rows passing all recorded receive guards' : session.records == null ? 'Awaiting confirmed totals' : 'Confirmed saved records');
  put('recovery-value', session.recoveries);
  put('selected-name', session.id);
  const observatory = $('observatory-link');
  observatory.hidden = !session.observatory_url?.startsWith('/files/');
  if (!observatory.hidden) observatory.href = session.observatory_url;
  const report = $('report-link');
  report.hidden = !session.report_url?.startsWith('/files/');
  if (!report.hidden) report.href = session.report_url;
  $('open-atlas').hidden = !session.atlas;
  $('open-waterfall').hidden = !session.report_url;
  const percent = finite(session.requested_s) && session.requested_s > 0 && finite(session.credited_s)
    ? Math.min(100, 100 * session.credited_s / session.requested_s) : null;
  $('progress-bar').style.width = `${percent ?? 0}%`;
  put('progress-percent', percent == null ? '—' : format(percent) + '%');
  put('progress-description', session.expert ? `Expert process budget: ${duration(session.requested_s)} · controls in Workbench` : session.requested_s
    ? `${duration(session.credited_s)} accepted / ${duration(session.requested_s)} requested` : 'No supervised time budget');
  const pending = active(session) && detail.stop_requested ? 'Abort requested. Preserving accepted data.'
    : detail.pending_control ? `${detail.pending_control} requested; waiting for supervisor acknowledgement.`
    : session.status === 'paused' ? 'Paused. RX stream closed; the runner remains reserved.'
    : session.status === 'interrupted' ? 'Supervisor is not running. Live controls are unavailable; inspect the retained log.' : '';
  put('control-status', pending); $('control-status').hidden = !pending;
  put('retry-scan', active(session) ? 'Retry attempt' : 'Repeat scan');
  put('stop-scan', detail.stop_requested ? 'Aborting…' : 'Abort');
  const list = $('control-history'); list.replaceChildren();
  for (const event of detail.controls || []) {
    const item = document.createElement('li');
    item.textContent = `${event.action} · ${stamp(event.acknowledged_utc)} · ${duration(event.credited_seconds)} accepted`;
    list.append(item);
  }
  if (!list.children.length) list.textContent = 'No operator controls recorded.';
  put('log', (detail.report_error ? `REPORT ERROR\n${detail.report_error}\n\n` : '') + (detail.log || 'No acquisition log.'));
  $('spectrum-empty').hidden = !!live;
  put('frame-status', !live ? 'NO FRAME' : live.qualified ? 'QUALIFIED RECORD' : 'UNQUALIFIED PREVIEW');
  put('spectrum-subtitle', live
    ? `LO ${format(finite(live.center_hz) ? live.center_hz / 1e6 : null, 4)} MHz  |  ${format(finite(live.rate_hz) ? live.rate_hz / 1e6 : null, 2)} MS/s  |  ${format(live.bins, 0)} bins`
    : 'No complete spectrum record available');
  put('frame-time', live ? stamp(live.stop) : '—');
  put('power-unit', live ? live.unit || 'Power unit unavailable' : 'Power spectrum · uncalibrated');
  put('quality-badge','RECORDED STATE');
  put('temperature', finite(live?.temperature_c) ? `${format(live.temperature_c)} °C` : '—');
  put('lo-value', live?.lo_locked === true ? 'Locked' : live?.lo_locked === false ? 'Unlocked' : 'Unknown');
  put('rf-value', live?.rf_valid === true ? 'Accepted' : live?.rf_valid === false ? 'Rejected' : 'Unknown');
  put('continuity-value', typeof live?.continuity === 'string' ? live.continuity : 'Unknown');
  put('rate-value', finite(live?.rate_hz) ? `${format(finite(live.rate_hz) ? live.rate_hz / 1e6 : null, 2)} MS/s` : '—');
  put('gain-value', live?.gain ? Object.entries(live.gain).map(([k,v]) => `${k} ${format(v)} dB`).join(', ') : '—');
  put('resolution-value', live?.rate_hz && live.bins ? `${format(live.rate_hz / live.bins, 2)} Hz` : '—');
  put('receiver-name', typeof live?.hardware === 'string' ? live.hardware : 'Receiver');
  for (const [key, id, limitKey] of [['max_component', 'peak', 'maximum_limit'], ['p999_component', 'p999', 'p999_limit']]) {
    const value = live?.headroom?.[key], reference = live?.headroom?.[limitKey];
    put(id+'-limit',finite(reference)?`Saved guard limit: ${format(reference,4)}`:'Saved guard limit unavailable');
    put(id + '-value', format(value, 4));
    $(id + '-meter').style.width = `${finite(value) ? Math.min(100, Math.max(0, value * 100)) : 0}%`;
    $(id + '-meter').classList.toggle('exceeded', finite(value) && finite(reference) && value >= reference);
  }
  const chartSignature=JSON.stringify([session.id,live?.stop,live?.bins,live?.rate_hz,live?.gain,live?.history?.length]);
  if(chartSignature!==model.chartSignature){model.chartSignature=chartSignature;scheduleDraw();}
  renderActions();
}

function chartContext(id) {
  const canvas = $(id), bounds = canvas.getBoundingClientRect(), ratio = window.devicePixelRatio || 1;
  if (!bounds.width || !bounds.height) return null;
  canvas.width = Math.round(bounds.width * ratio); canvas.height = Math.round(bounds.height * ratio);
  const context = canvas.getContext('2d'); context.scale(ratio, ratio);
  return {context, width: bounds.width, height: bounds.height};
}
function scheduleDraw() {
  if (model.drawPending) return;
  model.drawPending = true;
  requestAnimationFrame(() => { model.drawPending = false; drawCharts(); });
}
function drawCharts() {
  const plot = chartContext('spectrum'), waterfall = chartContext('waterfall');
  if (!plot || !waterfall) return;
  const fullFrame=typeof overviewDisplayedFrame==='function'?overviewDisplayedFrame():model.detail?.live;
  const live=typeof overviewPlotFrame==='function'?overviewPlotFrame(fullFrame):fullFrame;
  const {context:c, width:w, height:h} = plot;
  c.fillStyle = '#121a23'; c.fillRect(0, 0, w, h);
  const values = live?.power?.filter(finite) || [];
  let low = values.length ? Math.floor(Math.min(...values) / 10) * 10 - 5 : -120;
  let high = values.length ? Math.ceil(Math.max(...values) / 10) * 10 + 5 : -60;
  if (high - low < 20) high = low + 20;
  const left = 47, right = Math.max(left + 1, w - 17), top = 14, bottom = h - 30;
  c.font = '10px ui-monospace, monospace'; c.strokeStyle = '#2a3747'; c.fillStyle = '#a4b0bf'; c.lineWidth = .5;
  for (let i = 0; i <= 4; i++) {
    const y = top + (bottom - top) * i / 4;
    c.beginPath(); c.moveTo(left, y); c.lineTo(right, y); c.stroke();
    c.textAlign='left';
    c.fillText(format(high - (high - low) * i / 4, 0), 8, y + 3);
    const x = left + (right - left) * i / 4;
    const frequencies = live?.frequencies_hz;
    const firstHz=frequencies?.[0], lastHz=frequencies?.at(-1);
    const hz=finite(firstHz)&&finite(lastHz)?firstHz+(lastHz-firstHz)*i/4:null;
    c.textAlign=i===0?'left':i===4?'right':'center';
    c.fillText(finite(hz) ? format(hz / 1e6, 3) : '—', x, h - 9);
  }
  if (live && values.length) {
    c.beginPath(); let pen = false;
    live.power.forEach((value, index) => {
      if (!finite(value)) { pen = false; return; }
      const frequencies=live.frequencies_hz, first=frequencies?.[0], last=frequencies?.at(-1), hz=frequencies?.[index];
      const offset=finite(first)&&finite(last)&&finite(hz)&&last!==first?(hz-first)/(last-first):index/Math.max(1,live.power.length-1);
      const x=left+offset*(right-left);
      const y = bottom - (value - low) / (high - low) * (bottom - top);
      if (pen) c.lineTo(x, y); else c.moveTo(x, y);
      pen = true;
    });
    c.strokeStyle = '#d8b76a'; c.lineWidth = 1.2; c.stroke();
  }
  if(typeof drawSatelliteOverlay==='function')drawSatelliteOverlay(c,{left,right,top,bottom},live);
  if(typeof drawOverviewSpectrum==='function')drawOverviewSpectrum(c,{left,right,top,bottom,low,high},live);
  if(typeof overviewSync==='function')overviewSync();
  if(typeof renderSatelliteFrame==='function')renderSatelliteFrame();
  const {context:a, width:ww, height:hh} = waterfall;
  a.fillStyle = '#121a23'; a.fillRect(0, 0, ww, hh);
  const rows = (fullFrame?.history || []).filter(row => finite(Date.parse(row.start)) && finite(Date.parse(row.stop)));
  if (!rows.length) { put('if-label', 'IF offset · no sampled visits'); return; }
  const end = Date.parse(rows.at(-1).stop), first = Date.parse(rows[0].start), span = Math.max(1, end - first);
  for (const row of rows) {
    const start = Date.parse(row.start), stop = Date.parse(row.stop);
    const y = (start - first) / span * hh, height = (stop - start) / span * hh;
    if (height <= 0) continue;
    // Sub-pixel visits may vanish at this scale; do not fill acquisition gaps.
    row.power.forEach((value, index) => {
      if (!finite(value)) return;
      const t = Math.max(0, Math.min(1, (value - low) / (high - low)));
      a.fillStyle = `hsl(${225 - 185 * t} 48% ${12 + 54 * t}%)`;
      a.fillRect(index / row.power.length * ww, y, ww / row.power.length + .25, height);
    });
  }
  if(typeof drawSatelliteWaterfall==='function')drawSatelliteWaterfall(a,fullFrame,rows,ww,hh,first,span);
  put('if-label', `IF ±${format(finite(fullFrame?.rate_hz)?fullFrame.rate_hz/2e6:null, 2)} MHz · ${rows.length} sampled visits · RF center varies`);
}

function rangeText() {
  const edge = id => String(+Number($(id).value).toFixed(3));
  return `${edge('range-lo')}-${edge('range-hi')}`;
}
function configure() {
  const blade = $('device').value === 'bladerf';
  if (blade) $('workflow').value = 'fullrange';
  for (const option of $('workflow').options) option.disabled = blade && option.value !== 'fullrange';
  const workflow = $('workflow').value, satellite = !blade && workflow === 'satellite', hop = !blade && workflow === 'hopscan';
  const long = satellite || hop;
  document.querySelectorAll('.satellite-field').forEach(field => { field.hidden = !satellite; });
  document.querySelectorAll('.rate-field').forEach(field => { field.hidden = !long; });
  document.querySelectorAll('.hopscan-field').forEach(field => { field.hidden = !hop; });
  document.querySelector('.custom-field').hidden = !satellite || $('plan').value !== 'custom';
  $('blade-job').hidden = !blade; $('antenna-field').hidden = blade;
  $('gain').closest('label').hidden = blade;
  $('gain').querySelector('[value="auto"]').disabled = !satellite;
  $('gain').querySelector('[value="76"]').disabled = !satellite;
  if (!satellite && ['auto', '76'].includes($('gain').value)) $('gain').value = '60';
  for (const option of $('duration').options) if ('long' in option.dataset) option.disabled = !long;
  if ($('duration').selectedOptions[0]?.disabled) $('duration').value = '3600';
  const summaries = {
    satellite: 'Supervised satellite bands. Pause/resume, bounded recovery and automatic reports. Time is credited only after record validation.',
    hopscan: `${rangeText().replace('-', '–')} MHz hop scan with automatic analysis (soapy_power planner, 25 % overlap). Live pause/retry is unavailable for this workflow.`,
    fullrange: '70–6000 MHz survey. Dither ON and OFF each use the selected duration; total acquisition is approximately twice that duration. Live pause/retry is unavailable.',
    baseline: 'Fixed baseline procedure uses its own capture lengths. The duration selector does not change those captures.',
    suite: '100–300 MHz experiment suite. Duration applies to each experiment, not to the entire suite.'
  };
  put('scan-summary', blade ? 'Uses the bladeRF + XB-200 gain/filter profile. Duration applies to each selected procedure. Live pause/retry is unavailable.' : summaries[workflow]);
  document.querySelector('.included').hidden = !satellite;
  schedulePreview();
}
function localInput(time) {
  const d = new Date(time); d.setSeconds(0, 0);
  return new Date(d - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 16);
}
function schedule() {
  const mode = $('start-mode').value, every = Number($('repeat-every').value);
  $('start-at-field').hidden = mode !== 'at'; $('start-in-field').hidden = mode !== 'in';
  $('repeat-count-field').hidden = !every;
  const v2 = (model.state?.runner?.version || 0) >= 2, scheduled = mode !== 'now' || every;
  const text = !scheduled ? '' : !v2 ? 'Scheduling needs runner v2; its heartbeat has not been seen yet.'
    : `${mode === 'now' ? 'Starts as soon as the runner is free' : mode === 'at' ? 'Starts at the chosen time on this Mac' : 'Starts after the delay'}`
      + (every ? `, then every ${interval(every)} for ${$('repeat-count').value} occurrences in total. An occurrence that cannot start within one interval is skipped.`
        : '. Skipped if it cannot start within 30 minutes (Mac asleep or runner busy).')
      + ' Idle sleep is prevented while a scheduled scan is pending.';
  $('schedule-summary').hidden = !text; put('schedule-summary', text);
}
$('start-mode').onchange = schedule; $('repeat-every').onchange = schedule; $('repeat-count').oninput = schedule;
function openScan(prefilled = false) {
  if (!prefilled) $('prefill-banner').hidden = true;
  configure();
  if (!$('start-at').value || Date.parse($('start-at').value) < Date.now()) $('start-at').value = localInput(Date.now() + 15 * 6e4);
  schedule(); $('form-error').hidden = true;
  if (!$('scan-dialog').open) $('scan-dialog').showModal();
  updatePreview();
}

/* ---- scan settings payload and the live plan preview (POST /api/scan-plan: nothing is queued) ---- */
function scanPayload() {
  const data = Object.fromEntries(new FormData($('scan-form')));
  const b200 = data.device !== 'bladerf', satellite = b200 && data.workflow === 'satellite', hop = b200 && data.workflow === 'hopscan';
  for (const key of ['duration_s', 'rate_msps', 'dither_khz', 'dwell_s']) if (key in data) data[key] = Number(data[key]);
  if (data.gain !== 'auto') data.gain = Number(data.gain);
  if (!satellite) { delete data.plan; delete data.dither_khz; delete data.bands; }
  else if (data.plan !== 'custom') delete data.bands;
  else data.bands = data.bands.trim();
  if (!satellite && !hop) { delete data.rate_msps; delete data.dwell_s; }
  if (hop) data.range_mhz = rangeText();
  const mode = data.start_mode, every = Number(data.repeat_every_s);
  delete data.start_mode;
  if (mode !== 'at') delete data.start_at;
  if (mode === 'in') data.start_in_s = Number(data.start_in_s); else delete data.start_in_s;
  if (every) { data.repeat_every_s = every; data.repeat_count = Number(data.repeat_count); }
  else { delete data.repeat_every_s; delete data.repeat_count; if (mode !== 'now') data.max_late_s = 1800; }
  return data;
}
const preview = {timer: null, controller: null, seq: 0, result: null};
function schedulePreview() {
  if (!$('scan-dialog').open) return;
  clearTimeout(preview.timer); preview.controller?.abort(); preview.seq++;
  preview.result = null; $('start-scan').disabled = true;
  put('plan-preview-state', 'Updating current settings…');
  $('plan-tiles').replaceChildren(); $('plan-table').replaceChildren(); $('plan-notes').replaceChildren();
  $('plan-canvas').hidden = true; document.querySelector('.plan-legend').hidden = true;
  preview.timer = setTimeout(updatePreview, 250);
}
const bytes = n => !finite(n) ? '—' : n >= 1e9 ? `${format(n / 1e9, n >= 1e10 ? 0 : 1)} GB` : n >= 1e6 ? `${format(n / 1e6, 0)} MB` : `${format(n / 1e3, 0)} kB`;
const span = s => !finite(s) ? '—' : s < 90 ? `${format(s, s < 10 ? 1 : 0)} s` : s < 5400 ? `${format(s / 60, s < 600 ? 1 : 0)} min` : `${format(s / 3600, 1)} h`;
const mhz = hz => `${format(hz / 1e6, hz < 1e7 ? 3 : 1)} MHz`;
const freq = hz => String(+(hz / 1e6).toFixed(3));  // RF labels without digit grouping
async function updatePreview() {
  clearTimeout(preview.timer);
  const box = $('plan-preview'), seq = ++preview.seq;
  preview.result = null; $('start-scan').disabled = true;
  let data;
  try { data = scanPayload(); } catch (error) { return; }
  if (data.device === 'bladerf' || !['satellite', 'hopscan'].includes(data.workflow)) {
    box.hidden = true; preview.result = null; renderActions(); return;
  }
  preview.controller?.abort(); preview.controller = new AbortController();
  box.hidden = false; put('plan-preview-state', 'Computing…');
  try {
    const result = await request('/api/scan-plan', data, true, preview.controller.signal);
    if (seq === preview.seq) renderPreview(result);
  } catch (error) {
    if (seq !== preview.seq || error.name === 'AbortError') return;
    preview.result = null; box.classList.add('blocked'); put('plan-preview-state', error.message);
    $('plan-tiles').replaceChildren(); $('plan-table').replaceChildren(); $('plan-notes').replaceChildren(); put('plan-basis', '');
    drawPlan(null); $('plan-canvas').hidden = true; document.querySelector('.plan-legend').hidden = true;
    $('start-scan').disabled = true;
  }
}
function tile(value, label, level = '') {
  const node = document.createElement('div'), b = document.createElement('b'), s = document.createElement('span');
  node.className = 'plan-tile' + (level ? ' ' + level : ''); b.textContent = value; s.textContent = label; b.title = value;
  node.append(b, s); return node;
}
function renderPreview(r) {
  preview.result = r;
  const box = $('plan-preview'), e = r.estimate, d = r.disk, hop = r.workflow === 'hopscan';
  box.classList.toggle('blocked', !!d.blocked);
  put('plan-preview-state', d.blocked ? 'Not enough disk space for this scan' : `${r.label || r.plan}${r.spec && r.plan === 'custom' ? ' · ' + r.spec : ''}`);
  const minViews = Math.min(...r.bands.map(b => b.min_views ?? Infinity));
  const tiles = [
    tile(String(e.hops), `hops · ${format(e.resolution_hz, 0)} Hz bins`),
    tile(span(e.sweep_s), hop ? 'per sweep' : 'revisit per band', e.sweeps < 2 ? 'bad' : e.sweep_s > 60 ? 'warn' : ''),
    tile(format(Math.floor(e.sweeps), 0), `sweeps in ${span(r.seconds)}`, e.sweeps < 2 ? 'bad' : e.sweeps < 8 ? 'warn' : ''),
    tile(mhz(r.covered_hz), hop ? 'range' : Number.isFinite(minViews) ? `covered · min ${minViews} LO view${minViews === 1 ? '' : 's'}` : 'covered', !hop && minViews < 1 ? 'bad' : ''),
    tile(bytes(d.need_bytes), d.occurrences > 1 ? `raw data · ${bytes(d.series_bytes)} for ${d.occurrences} runs` : 'raw data (JSONL)', d.series_short ? 'warn' : ''),
    tile(bytes(d.free_bytes), `free · ${bytes(d.reserve_bytes)} reserve`, d.blocked ? 'bad' : d.series_short ? 'warn' : ''),
    tile(span(e.wall_s), e.calibration_s ? `wall time · ${span(e.calibration_s)} auto-gain` : 'wall time incl. setup'),
  ];
  $('plan-tiles').replaceChildren(...tiles);
  const table = $('plan-table'), head = document.createElement('tr');
  const columns = hop ? ['Range', 'Width', 'Hops'] : ['Band', 'Width', 'Hops', '2+ LO views', '1 view', 'Gap'];
  for (const [i, text] of columns.entries()) { const th = document.createElement('th'); th.textContent = text; if (i) th.className = 'num'; head.append(th); }
  const rows = r.bands.map(b => {
    const tr = document.createElement('tr');
    const cells = hop ? [b.name, mhz(b.width_hz), b.hops] : [b.name, mhz(b.width_hz), b.hops, `${format(b.two_view_pct, 1)} %`, `${format(b.single_view_pct, 1)} %`, `${format(b.uncovered_pct, 1)} %`];
    for (const [i, text] of cells.entries()) { const td = document.createElement('td'); td.textContent = String(text); if (i) td.className = 'num'; tr.append(td); }
    return tr;
  });
  table.replaceChildren(head, ...rows);
  const notes = [...r.notes];
  if (d.blocked) notes.unshift(`About ${bytes(d.need_bytes)} of raw data plus the ${bytes(d.reserve_bytes)} reserve exceed the ${bytes(d.free_bytes)} free. Shorten the scan, lower the rate or free space.`);
  else if (d.series_short) notes.unshift(`${d.occurrences} runs write about ${bytes(d.series_bytes)}; only ${bytes(d.free_bytes)} are free. Later runs will be refused when the disk is short.`);
  if (d.total_bytes && d.free_bytes / d.total_bytes < 0.05) notes.push(`The sessions disk is ${format(100 - d.free_bytes / d.total_bytes * 100, 0)} % full.`);
  $('plan-notes').replaceChildren(...notes.map(text => { const li = document.createElement('li'); li.textContent = text; return li; }));
  const c = r.calibration;
  put('plan-basis', `${c.source === 'measured' ? `Timing and size measured on ${c.sessions} completed scan${c.sessions === 1 ? '' : 's'} at ${format(r.sample_rate_hz / 1e6, 0)} MS/s` : `Modelled timing and size (no completed scan at ${format(r.sample_rate_hz / 1e6, 0)} MS/s yet)`}: ${format(r.dwell_s + c.overhead_s, 3)} s per hop, ${format(c.bytes_per_bin, 1)} bytes per bin. ${hop ? 'soapy_power hop planner, 25 % overlap.' : `DC exclusion ±${format(r.dc_exclude_hz / 1e3, 0)} kHz, trusted ±${format(r.usable_halfwidth_hz / 1e3, 0)} kHz per LO${r.dither_hz ? `, ${format(r.dither_hz / 1e3, 0)} kHz dither` : ''}.`}`);
  $('start-scan').disabled = !!d.blocked; renderActions();
  $('plan-canvas').hidden = false; document.querySelector('.plan-legend').hidden = false;
  drawPlan(r);
}
function viewCount(f, centers, usable, dc) {
  let n = 0;
  for (const c of centers) { const off = Math.abs(f - c); if (off >= dc && off <= usable) n++; }
  return n;
}
function drawPlan(r) {
  const canvas = $('plan-canvas'), ratio = window.devicePixelRatio || 1;
  const width = Math.max(240, canvas.clientWidth || 600), height = canvas.clientHeight || 120;
  canvas.width = Math.round(width * ratio); canvas.height = Math.round(height * ratio);
  const g = canvas.getContext('2d'); g.setTransform(ratio, 0, 0, ratio, 0, 0); g.clearRect(0, 0, width, height);
  if (!r?.bands?.length) return;
  const hop = r.workflow === 'hopscan', centers = r.centers_hz.slice().sort((a, b) => a - b);
  const usable = hop ? r.sample_rate_hz / 2 : r.usable_halfwidth_hz, dc = hop ? 2500 : r.dc_exclude_hz;
  const weights = r.bands.map(b => Math.sqrt(b.width_hz)), gap = 12, total = weights.reduce((a, b) => a + b, 0);
  const free = width - 16 - gap * (r.bands.length - 1), minimum = Math.min(70, free / r.bands.length);
  const widths = weights.map(w => Math.max(minimum, w / total * free)), scale = free / widths.reduce((a, b) => a + b, 0);
  let x0 = 8;
  g.font = '10px -apple-system, BlinkMacSystemFont, sans-serif'; g.textBaseline = 'alphabetic';
  r.bands.forEach((band, index) => {
    const w = widths[index] * scale, serving = centers.filter(c => c - usable < band.hi_hz && c + usable > band.lo_hz);
    const lo = Math.min(band.lo_hz, ...serving.map(c => c - (hop ? 0 : dc))), hi = Math.max(band.hi_hz, ...serving.map(c => c + (hop ? 0 : dc)));
    const pad = (hi - lo) * 0.03 || 1e4, a = lo - pad, b = hi + pad, X = f => x0 + (f - a) / (b - a) * w;
    g.fillStyle = '#26313d'; g.textAlign = 'left';
    const title = `${freq(band.lo_hz)}–${freq(band.hi_hz)} MHz`;
    g.fillText(w > g.measureText(title).width ? title : freq(band.lo_hz), x0, 12);
    const steps = Math.max(1, Math.min(600, Math.round(X(band.hi_hz) - X(band.lo_hz))));
    for (let i = 0; i < steps; i++) {
      const f = band.lo_hz + (i + 0.5) / steps * (band.hi_hz - band.lo_hz), k = viewCount(f, serving, usable, dc);
      g.fillStyle = k >= 2 ? '#2d608b' : k === 1 ? '#9cc0de' : '#e6b1ae';
      g.fillRect(X(band.lo_hz) + i / steps * (X(band.hi_hz) - X(band.lo_hz)), 20, (X(band.hi_hz) - X(band.lo_hz)) / steps + 0.6, 22);
    }
    g.globalAlpha = 0.5;
    serving.forEach((c, i) => {
      const y = 50 + (i % 4) * 9; g.fillStyle = '#5f8fb8';
      if (hop) g.fillRect(X(c - usable), y, X(c + usable) - X(c - usable), 5);
      else { g.fillRect(X(c - usable), y, X(c - dc) - X(c - usable), 5); g.fillRect(X(c + dc), y, X(c + usable) - X(c + dc), 5); }
    });
    g.globalAlpha = 1; g.fillStyle = '#26313d';
    for (const c of serving) g.fillRect(Math.round(X(c)), 46, 1, 42);
    g.fillStyle = '#657180'; g.textAlign = 'left'; g.fillText(`${serving.length} hop${serving.length === 1 ? '' : 's'}`, x0, height - 6);
    x0 += w + gap;
  });
}
function setDuration(seconds) {
  const select = $('duration'), value = String(Math.max(30, Math.min(14400, Math.round(seconds))));
  select.querySelectorAll('[data-pass]').forEach(option => option.remove());
  if (![...select.options].some(option => option.value === value)) {
    const option = document.createElement('option'); option.value = value; option.dataset.pass = '';
    if (Number(value) > 3600) option.dataset.long = '';
    option.textContent = `${duration(Number(value))} · from the selected pass`; select.append(option);
  }
  select.value = value;
}
function prefillFromLink() {
  const match = location.hash.match(/^#scan=(.{1,4000})$/);
  if (!match) return;
  history.replaceState(null, '', location.pathname + location.search);
  let p;
  try { p = JSON.parse(decodeURIComponent(match[1])); } catch { notify('Ignored an unreadable scan link'); return; }
  if (!p || typeof p !== 'object' || Array.isArray(p)) return;
  $('device').value = 'b200';
  if (['satellite', 'hopscan'].includes(p.workflow)) $('workflow').value = p.workflow;
  const choose = (id, value) => { if (value !== undefined && [...$(id).options].some(o => o.value === String(value))) $(id).value = String(value); };
  choose('plan', p.plan); choose('rate', p.rate_msps); choose('dither', p.dither_khz); choose('dwell', p.dwell_s); choose('gain', p.gain);
  if (typeof p.bands === 'string') $('bands').value = p.bands.slice(0, 400);
  if (typeof p.range_mhz === 'string' && /^\d{2,4}(\.\d{1,3})?-\d{2,4}(\.\d{1,3})?$/.test(p.range_mhz)) {
    const [lo, hi] = p.range_mhz.split('-'); $('range-lo').value = lo; $('range-hi').value = hi; $('range-preset').value = 'custom';
  }
  if (finite(p.duration_s)) setDuration(p.duration_s);
  if (finite(p.start_at_ms) && p.start_at_ms > Date.now() + 60000) { $('start-mode').value = 'at'; $('start-at').value = localInput(p.start_at_ms); }
  else $('start-mode').value = 'now';
  $('repeat-every').value = '0';
  put('prefill-banner', `Prefilled from GeoQFH: ${String(p.label || 'selected pass').slice(0, 200)}. Review the bands, start time and duration; nothing is queued until you start the scan.`);
  $('prefill-banner').hidden = false;
  openScan(true);
}
function confirmAction(action) {
  if (!model.detail || model.detail.session.id !== model.selected) return;
  const isActive = active(model.detail.session), cfg = model.detail.retry_config;
  model.confirmation = {action, session: model.selected, active: isActive};
  put('confirm-title', action === 'abort' ? 'Abort acquisition?' : isActive ? 'Retry current attempt?' : 'Repeat scan?');
  put('confirm-message', action === 'abort'
    ? 'Close RX, preserve qualified records and generate the available partial report. The requested duration may remain incomplete.'
    : isActive ? 'Preserve the accepted prefix, reopen RX and continue with the remaining time and current gain. A new measurement partition will be created.'
    : `Create a NEW session: ${cfg?.device}, ${cfg?.workflow}, ${duration(cfg?.duration_s)} per configured capture, ${cfg?.input}, gain ${cfg?.gain}. Check the physical input before proceeding.`);
  put('confirm-stop', action === 'abort' ? 'Abort and preserve data' : isActive ? 'Retry attempt' : 'Queue new session');
  $('confirm-dialog').showModal(); renderActions();
}
async function perform(action, data, onSuccess = null) {
  if (model.action) return;
  model.action = action; renderActions();
  try {
    const result = await request('/api/' + action, data);
    if (result.job_id && result.state !== 'scheduled' && action !== 'report' && action !== 'probe') {
      model.awaiting = new Set(model.state?.sessions.map(session => session.id) || []);
      model.awaitingJob=result.job_id;
    }
    if(result.request_id || result.state==='stop_requested')model.pendingLocal={session:data.session,action,id:result.request_id};
    onSuccess?.(result);
    notify(result.job_id ? `${result.state === 'scheduled' ? 'Scheduled' : 'Queued'} ${result.job_id}`
      : action === 'cancel' ? (result.detail || 'Cancel requested') : `${action} requested. Awaiting supervisor acknowledgement.`);
  } catch (error) { notify(error.message); throw error; }
  finally { model.action = null; renderActions(); refresh(); }
}

$('new-scan').onclick = openScan; $('scan-nav').onclick = openScan;
$('close-dialog').onclick = () => $('scan-dialog').close();
$('device').onchange = configure; $('workflow').onchange = configure;
function applyFocusedScan(plan) {
  if (!['sat-137', 'sat-435', 'sat-137-435'].includes(plan)) return;
  $('device').value = 'b200'; $('workflow').value = 'satellite'; $('plan').value = plan;
  $('rate').value = '4'; $('dwell').value = '0.25'; $('dither').value = '300'; $('gain').value = 'auto';
  configure();
}
document.querySelectorAll('[data-focused-plan]').forEach(button => button.onclick = () => applyFocusedScan(button.dataset.focusedPlan));

$('refresh').onclick = refresh;
$('history-nav').onclick = () => typeof setConsoleView === 'function' ? setConsoleView('sessions') : document.querySelector('.session-panel').scrollIntoView({behavior: 'smooth'});
$('overview-nav').onclick = () => typeof setConsoleView === 'function' ? setConsoleView('overview') : window.scrollTo({top: 0, behavior: 'smooth'});
$('probe-button').onclick = () => perform('probe', {device: $('device').value}).catch(() => {});
$('generate-report').onclick = () => perform('report', {session: model.selected}).catch(() => {});
$('pause-scan').onclick = () => perform('pause', {session: model.selected}).catch(() => {});
$('resume-scan').onclick = () => perform('resume', {session: model.selected}).catch(() => {});
$('stop-scan').onclick = () => confirmAction('abort');
$('retry-scan').onclick = () => confirmAction('retry');
$('cancel-stop').onclick = () => $('confirm-dialog').close();
$('confirm-stop').onclick = () => {
  const confirmation = model.confirmation;
  if (confirmation?.action === 'cancel') { perform('cancel', {job: confirmation.job}, () => $('confirm-dialog').close()).catch(() => {}); return; }
  if(confirmation && (confirmation.session!==model.selected || (confirmation.action==='retry' && confirmation.active!==active(model.detail?.session)))) { $('confirm-dialog').close(); notify('Session state changed. Review the action again.'); return; }
  if (confirmation) perform(confirmation.action, {session: confirmation.session, ...(confirmation.action === 'retry' ? {mode: confirmation.active ? 'attempt' : 'repeat'} : {})}, () => $('confirm-dialog').close()).catch(() => {});
};
$('scan-form').onsubmit = async event => {
  event.preventDefault();
  const data = scanPayload();
  if (data.device !== 'bladerf' && ['satellite', 'hopscan'].includes(data.workflow) && (!preview.result || preview.result.disk?.blocked)) {
    put('form-error', 'Wait for a valid current preview with enough disk space before starting.'); $('form-error').hidden = false; return;
  }
  try { await perform('scan', data, () => $('scan-dialog').close()); }
  catch (error) { put('form-error', error.message); $('form-error').hidden = false; }
};
$('scan-form').addEventListener('input', event => {
  if (['range-lo', 'range-hi'].includes(event.target.id)) $('range-preset').value = 'custom';
  schedulePreview();
});
$('scan-form').addEventListener('change', event => {
  if (event.target.id === 'plan') { if (['sat-137', 'sat-435', 'sat-137-435'].includes(event.target.value)) applyFocusedScan(event.target.value); else configure(); }
  else if (event.target.id === 'range-preset' && event.target.value !== 'custom') {
    const [lo, hi] = event.target.value.split('-'); $('range-lo').value = lo; $('range-hi').value = hi; configure();
  } else if (['range-lo', 'range-hi'].includes(event.target.id)) configure();
  else schedulePreview();
});
$('scan-dialog').addEventListener('close', () => { preview.controller?.abort(); clearTimeout(preview.timer); });
window.addEventListener('hashchange', prefillFromLink);
new ResizeObserver(() => { if (preview.result && $('scan-dialog').open) drawPlan(preview.result); }).observe($('plan-canvas'));
new ResizeObserver(scheduleDraw).observe($('spectrum'));
document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
window.addEventListener('online', refresh);
window.addEventListener('pagehide', () => { clearTimeout(model.timer); model.detailController?.abort(); });
setInterval(renderActions, 1000);
renderEmpty(); poll(); prefillFromLink();
