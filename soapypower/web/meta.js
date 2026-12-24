'use strict';

// All-sessions view: starts the meta-analysis on the host and shows its page (soapypower.meta_analysis) in a sandboxed frame.
const metaUI = {frame: null, shown: null, timer: null, status: null, busy: false};

function metaText(id, text) { const node = document.getElementById(id); if (node) node.textContent = text; }
function metaMessage(status) {
  if (!status) return 'Checking…';
  if (status.state === 'running') return status.total ? `Working on session ${Math.min(status.done + 1, status.total)} of ${status.total}: ${status.session}` : 'Starting…';
  if (status.state === 'failed') return 'The last run failed: ' + status.error + (status.report ? '. The earlier result is still shown.' : '');
  if (status.state === 'interrupted') return 'The last run was interrupted. Finished sessions are kept, so running it again is quick.';
  if (!status.report) return status.available ? `${status.available} sessions are ready to combine.` : 'No session has a report with a frozen reference yet. Scan with satellite predictions on, then generate a report.';
  return status.newer ? `${status.newer} ${status.newer === 1 ? 'session has a newer report' : 'sessions have newer reports'} than this result. Update to include ${status.newer === 1 ? 'it' : 'them'}.` : 'Up to date with every session report.';
}
function metaRender(status) {
  metaUI.status = status; const stage = document.getElementById('meta-stage'), run = document.getElementById('meta-run'), open = document.getElementById('meta-open'); if (!stage) return;
  metaText('meta-status', metaMessage(status));
  run.disabled = metaUI.busy || status.state === 'running' || !status.available;
  run.textContent = status.state === 'running' ? 'Running…' : status.report ? 'Update' : 'Combine all sessions';
  open.hidden = !status.report; if (status.report) open.href = status.report;
  if (!status.report) { if (!metaUI.frame) stage.replaceChildren(Object.assign(document.createElement('div'), {className: 'visual-empty', textContent: 'Every measured trace, refitted and tested against chance, then pooled per satellite.'})); return; }
  const theme = document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light', key = status.report + '|' + status.generated + '|' + theme;
  if (metaUI.shown === key) return;
  const frame = document.createElement('iframe'); frame.className = 'meta-frame'; frame.title = 'Meta-analysis of all sessions'; frame.referrerPolicy = 'no-referrer';
  frame.setAttribute('sandbox', 'allow-scripts allow-downloads'); frame.src = `${status.report}?v=${encodeURIComponent(status.generated || '')}#theme=${theme}`;
  stage.replaceChildren(frame); metaUI.frame = frame; metaUI.shown = key;
}
async function metaPoll() {
  clearTimeout(metaUI.timer); if (document.body.dataset.view !== 'meta') return;
  try { metaRender(await request('/api/meta')); } catch (error) { metaText('meta-status', 'Status unavailable: ' + error.message); }
  if (document.body.dataset.view === 'meta') metaUI.timer = setTimeout(metaPoll, metaUI.status?.state === 'running' ? 1200 : 20000);
}
async function metaRun() {
  if (metaUI.busy) return; metaUI.busy = true; document.getElementById('meta-run').disabled = true;
  try { await request('/api/meta/run', {}); metaText('meta-status', 'Starting…'); } catch (error) { notify(error.message); } finally { metaUI.busy = false; }
  clearTimeout(metaUI.timer); metaUI.timer = setTimeout(metaPoll, 500);
}
function metaSync() { metaPoll(); }
function metaSuspend() { clearTimeout(metaUI.timer); document.getElementById('meta-stage')?.replaceChildren(); metaUI.frame = null; metaUI.shown = null; }
// The frame has an opaque origin, so its window is the only proof of who is speaking; every value is checked again here.
function metaReceive(event) {
  const data = event.data; if (!metaUI.frame || event.source !== metaUI.frame.contentWindow || !data || typeof data !== 'object') return;
  if (data.type === 'soapy-meta-height' && Number.isFinite(data.height)) metaUI.frame.style.height = Math.max(500, Math.min(30000, Math.ceil(data.height))) + 'px';
  else if (data.type === 'soapy-meta-orbit' && Number.isInteger(data.norad) && data.norad > 0 && typeof Theatre !== 'undefined') Theatre.open(data.norad);
  else if (data.type === 'soapy-meta-trace' && typeof data.session === 'string' && /^[A-Za-z0-9_-]{1,128}$/.test(data.session) && typeof data.trace === 'string' && data.trace.length <= 240) tracebackFromMeta(data.session, data.trace, Number.isInteger(data.norad) ? data.norad : null);
}
if (typeof document !== 'undefined' && document.getElementById('meta-panel')) {
  document.getElementById('meta-run').addEventListener('click', metaRun);
  window.addEventListener('message', metaReceive);
  new MutationObserver(() => { if (document.body.dataset.view === 'meta' && metaUI.status) metaRender(metaUI.status); }).observe(document.documentElement, {attributes: true, attributeFilter: ['data-theme']});
}
