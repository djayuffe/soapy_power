'use strict';

// Workspace navigation changes presentation only. Scan and playback clocks remain independent.
const CONSOLE_VIEWS = {
  overview: ['Receiver overview', 'Reception, measurement quality and scan controls.'],
  visuals: ['Visualizations', 'Inspect original-resolution figures, interactive reports and data exports.'],
  observatory: ['Evidence observatory', 'All seven recorded-radio views: traces, spectra, Doppler, saved orbit geometry and local IQ diagnostics.'],
  theatre: ['Orbit theatre', 'Every cached satellite in real time: the globe, a ride along, and the sky from your station.'],
  meta: ['All sessions', 'What every analysed session says together: matched satellites, chance controls and pooled offsets.'],
  waterfall: ['Waterfall', 'Interactive waterfall of every recorded band in the selected session: zoom, pan, candidates and tracks.'],
  sessions: ['Session library', 'Browse captures, manage archives and open report files.'],
  queue: ['Runner queue', 'Scheduled requests, running work and recent outcomes.'],
  atlas: ['Session atlas', 'Explore the selected recording across frequency, time and sky position.'],
  geoqfh: ['GeoQFH', 'Terrain horizon, QFH antenna, link budget and 3D sky views for the receive site.'],
  satellites: ['Satellite operations', 'Predicted passes, sky geometry and ground tracks on one UTC clock.']
};
function consoleContext() {
  document.body.classList?.toggle('has-frame', !!(typeof overviewDisplayedFrame==='function'?overviewDisplayedFrame():model.detail?.live));
  const row = model.state?.sessions?.find(session => session.id === model.selected);
  const selection = document.getElementById('workspace-selection');
  selection.textContent = row ? row.label || row.id : 'No session selected';
  selection.title = row?.id || '';
  if (typeof visualBrowserSync === 'function') visualBrowserSync();
  if (typeof observatorySync === 'function') observatorySync();
  if (typeof waterfallSync === 'function') waterfallSync();
  if (typeof tracebackAuto === 'function' && document.body.dataset.view === 'satellites') tracebackAuto();
  if (typeof diagnosticsSync === 'function') diagnosticsSync();
  const count = model.state?.pending?.length || 0;
  const badge = document.getElementById('queue-count'); badge.textContent = String(count); badge.hidden = count === 0;
}
function setConsoleView(requested, writeHistory = true) {
  const view = Object.prototype.hasOwnProperty.call(CONSOLE_VIEWS, requested) ? requested : 'overview';
  const changed = document.body.dataset.view !== view;
  document.body.dataset.view = view;
  if(changed&&view!=='visuals'&&typeof visualSuspend==='function')visualSuspend();
  if(changed&&view!=='observatory'&&typeof observatorySuspend==='function')observatorySuspend();
  if(changed&&view!=='meta'&&typeof metaSuspend==='function')metaSuspend();
  if(changed&&view!=='waterfall'&&typeof waterfallSuspend==='function')waterfallSuspend();
  for (const panel of document.querySelectorAll('[data-console-view]')) {
    panel.hidden = !panel.dataset.consoleView.split(' ').includes(view);
  }
  if (view === 'geoqfh') geoqfhLoad();
  document.querySelector('.workspace-grid').hidden = !['overview', 'sessions', 'queue'].includes(view);
  document.getElementById('doppler-nav')?.removeAttribute?.('aria-current');
  for (const button of document.querySelectorAll('[data-open-view]')) {
    if (button.dataset.openView === view) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  }
  document.getElementById('workspace-title').textContent = CONSOLE_VIEWS[view][0];
  document.getElementById('workspace-description').textContent = CONSOLE_VIEWS[view][1];
  if (writeHistory && changed) {
    const url = new URL(location.href);
    if (view === 'overview') url.searchParams.delete('view'); else url.searchParams.set('view', view);
    history.pushState(null, '', url.pathname + url.search + url.hash);
  }
  if (changed) window.scrollTo({top: 0, behavior: 'instant'});
  requestAnimationFrame(() => {
    if (view === 'visuals' && typeof visualBrowserSync === 'function') visualBrowserSync();
    if (view === 'observatory' && typeof observatorySync === 'function') observatorySync();
    if (view === 'theatre' && typeof Theatre !== 'undefined') Theatre.show();
    if (view === 'meta' && typeof metaSync === 'function') metaSync();
    if (view === 'waterfall' && typeof waterfallSync === 'function') waterfallSync();
    if (view === 'satellites' && typeof tracebackAuto === 'function') tracebackAuto();
    if (view === 'overview' && typeof scheduleDraw === 'function') scheduleDraw();
    if (view === 'atlas' && typeof atlasResize === 'function') atlasResize();
    if (view === 'satellites' && typeof scheduleSkyDraw === 'function') scheduleSkyDraw();
  });
}
// GeoQFH runs in its own same-origin page; embed it lazily so the heavy 3D libraries load only when opened.
function geoqfhLoad(hash) {
  const frame = document.getElementById('geoqfh-frame');
  if (!frame) return;
  const target = (frame.dataset.src || '/geoqfh/') + (hash ? '#' + hash : '');
  if (!frame.getAttribute('src') || hash !== undefined) frame.setAttribute('src', target);
}
document.getElementById('geoqfh-reload')?.addEventListener?.('click', () => {
  const frame = document.getElementById('geoqfh-frame');
  if (frame?.contentWindow) frame.contentWindow.location.reload();
});
for (const link of document.querySelectorAll('[data-geoqfh-view]')) {
  link.addEventListener('click', event => {
    if (event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    setConsoleView('geoqfh');
    geoqfhLoad(link.dataset.geoqfhView || '');
  });
}
for (const button of document.querySelectorAll('[data-open-view]')) {
  button.addEventListener('click', () => setConsoleView(button.dataset.openView), {capture: true});
}
window.addEventListener('popstate', () => setConsoleView(new URL(location.href).searchParams.get('view'), false));
setConsoleView(new URL(location.href).searchParams.get('view'), false);
consoleContext();
document.getElementById('doppler-nav')?.addEventListener?.('click', () => {
  setConsoleView('geoqfh'); geoqfhLoad('doppler');
  document.getElementById('geoqfh-nav')?.removeAttribute('aria-current');
  document.getElementById('doppler-nav')?.setAttribute('aria-current', 'page');
});
