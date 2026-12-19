'use strict';

// All seven recorded-radio observatory views share the selected session's published report.
const OBSERVATORY_MODES = [
  ['relief', 'Doppler cathedral'],
  ['spectrum', 'Sampled PSD'],
  ['contrast', 'Spectral light'],
  ['band', 'Locked band / dimensions'],
  ['doppler', 'Doppler evidence'],
  ['sky', 'Predicted sky'],
  ['phase', 'IQ / phase']
];
const observatoryBrowser = {mode: 'relief', session: null, url: null, frame: null};
function observatoryURL(session, mode = observatoryBrowser.mode) {
  if (typeof session !== 'string' || !session) return null;
  const row = model.state?.sessions?.find(item => item.id === session);
  const value = row?.observatory_url;
  if (typeof value !== 'string' || !value.startsWith('/files/')) return null;
  let url;
  try {
    const parsed = new URL(value, location.href);
    if (parsed.origin !== location.origin) return null;
    const prefix = '/files/' + encodeURIComponent(session) + '/';
    const path = decodeURIComponent(parsed.pathname);
    if (!parsed.pathname.startsWith(prefix) || path.split('/').some(part => part === '..' || part === '.' || part.includes('\\'))) return null;
    url = parsed.pathname;
  } catch { return null; }
  if (!OBSERVATORY_MODES.some(([key]) => key === mode)) mode = 'relief';
  return url + '?mode=' + encodeURIComponent(mode);
}
function observatoryModeName(mode) {
  return (OBSERVATORY_MODES.find(([key]) => key === mode) || OBSERVATORY_MODES[0])[1];
}
function observatorySync(force = false) {
  if (document.body.dataset.view !== 'observatory') return;
  const session = model.selected;
  const row = model.state?.sessions?.find(item => item.id === session);
  const url = session ? observatoryURL(session, observatoryBrowser.mode) : null;
  const modeName = observatoryModeName(observatoryBrowser.mode);
  const subtitle = $('observatory-subtitle');
  if (subtitle) subtitle.textContent = !session
    ? 'Select a session to open all seven recorded-radio views.'
    : url
      ? `${session} · ${modeName} · saved evidence only`
      : `${session} has no published observatory report yet. Generate a report to open its views.`;
  for (const button of document.querySelectorAll('[data-observatory-mode]')) {
    const active = button.dataset.observatoryMode === observatoryBrowser.mode;
    button.disabled = !url;
    button.classList.toggle('active', active);
    button.setAttribute('aria-pressed', String(active));
  }
  const link = $('observatory-open');
  if (link) { link.hidden = !url; if (url) link.href = url; }
  const state = $('observatory-status');
  const stage = $('observatory-stage');
  if (!stage) return;
  if (!url) {
    observatoryBrowser.frame = null; observatoryBrowser.url = null;
    const empty = document.createElement('div');
    empty.className = 'visual-empty';
    empty.textContent = session ? 'No published observatory report for this session yet. Generate a report first.' : 'Choose a session from the Sessions view.';
    stage.replaceChildren(empty);
    if (state) state.textContent = session ? 'Observatory unavailable' : 'No session selected';
    return;
  }
  if (!force && observatoryBrowser.url === url && observatoryBrowser.frame && stage.contains(observatoryBrowser.frame)) {
    if (state) state.textContent = 'Interactive observatory · ' + modeName;
    return;
  }
  const frame = document.createElement('iframe');
  frame.title = `Recorded-radio observatory · ${session} · ${observatoryBrowser.mode}`;
  frame.className = 'observatory-frame';
  frame.referrerPolicy = 'no-referrer';
  frame.setAttribute('sandbox', 'allow-scripts allow-downloads');
  frame.onload = () => { if (state && observatoryBrowser.frame === frame) state.textContent = 'Interactive observatory · ' + modeName; };
  stage.replaceChildren(frame);
  frame.src = url;
  observatoryBrowser.frame = frame; observatoryBrowser.url = url; observatoryBrowser.session = session;
  if (state) state.textContent = 'Loading observatory…';
}
function observatorySetMode(mode) {
  if (!OBSERVATORY_MODES.some(([key]) => key === mode)) return;
  observatoryBrowser.mode = mode;
  observatorySync(true);
}
function observatorySuspend() {
  observatoryBrowser.url = null; observatoryBrowser.frame = null;
  const stage = $('observatory-stage'); if (stage) stage.replaceChildren();
}
if (typeof document !== 'undefined') {
  for (const button of document.querySelectorAll('[data-observatory-mode]')) {
    button.addEventListener('click', () => observatorySetMode(button.dataset.observatoryMode));
  }
  const sessions = $('observatory-sessions');
  if (sessions) sessions.addEventListener('click', () => setConsoleView('sessions'));
  const reload = $('observatory-reload');
  if (reload) reload.addEventListener('click', () => observatorySync(true));
}
