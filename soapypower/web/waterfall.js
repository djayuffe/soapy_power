'use strict';

// Universal waterfall view: every interactive band waterfall a session has published, one tab per band.
// Pages come from /api/waterfalls (soapypower.waterfall_view); each is a self-contained viewer page in a sandboxed frame.
const waterfallBrowser = {session: null, list: null, slug: null, loading: false, frame: null, url: null, token: 0};

function waterfallSafeURL(value, session) {
  if (typeof value !== 'string' || typeof session !== 'string' || !session) return null;
  try {
    const parsed = new URL(value, location.href);
    const prefix = '/files/' + encodeURIComponent(session) + '/';
    const path = decodeURIComponent(parsed.pathname);
    if (parsed.origin !== location.origin || !parsed.pathname.startsWith(prefix)) return null;
    if (path.split('/').some(part => part === '..' || part === '.' || part.includes('\\'))) return null;
    return parsed.pathname;
  } catch { return null; }
}
function waterfallBand(row) {
  const lo = Number(row.f0_mhz), hi = Number(row.f1_mhz);
  return Number.isFinite(lo) && Number.isFinite(hi) ? `${lo.toFixed(3)}–${hi.toFixed(3)} MHz` : '';
}
function waterfallPick(list, wanted) {
  if (!Array.isArray(list) || !list.length) return null;
  return list.find(row => row.slug === wanted) || list[0];
}
function waterfallStatus(text) { const el = $('waterfall-status'); if (el) el.textContent = text; }
function waterfallEmpty(stage, text) {
  const empty = document.createElement('div');
  empty.className = 'visual-empty'; empty.textContent = text;
  stage.replaceChildren(empty);
  waterfallBrowser.frame = null; waterfallBrowser.url = null;
}
function waterfallRenderTabs(list, current) {
  const tabs = $('waterfall-bands'); if (!tabs) return;
  tabs.replaceChildren(...(list || []).map(row => {
    const button = document.createElement('button');
    button.className = 'small' + (row.slug === current ? ' active' : '');
    button.setAttribute('aria-pressed', String(row.slug === current));
    button.dataset.waterfallBand = row.slug;
    button.title = `${row.title} · ${waterfallBand(row)} · ${row.rows} sweeps · ${row.candidates} candidates · ${row.tracks} tracks`;
    const base = row.title.replace(/\s*\(.*$/, '').replace(/\s*\+.*$/, '');
    const label = row.part ? `${row.part} · ${base}` : row.title;
    button.textContent = label.length > 58 ? label.slice(0, 57) + '…' : label;
    button.addEventListener('click', () => waterfallSelect(row.slug));
    return button;
  }));
}
function waterfallDescribe(row) {
  const parts = [waterfallBand(row), `${row.rows} sweeps`, row.start ? `from ${row.start}` : '',
    `${row.candidates} candidates`, `${row.events} events`, `${row.tracks} tracks`, `${row.predicted} predicted`];
  return parts.filter(Boolean).join(' · ');
}
function waterfallShow() {
  const stage = $('waterfall-stage'); if (!stage) return;
  const session = waterfallBrowser.session, row = waterfallPick(waterfallBrowser.list, waterfallBrowser.slug);
  const open = $('waterfall-open');
  const subtitle = $('waterfall-subtitle');
  waterfallRenderTabs(waterfallBrowser.list, row?.slug);
  if (!row) {
    if (open) open.hidden = true;
    if (subtitle) subtitle.textContent = session ? `${session} · no interactive waterfall published` : 'Select a session to browse its waterfalls.';
    waterfallEmpty(stage, session ? 'This session has no published waterfall yet. Generate a report to build one per band.' : 'Choose a session from the Sessions view.');
    waterfallStatus(session ? 'No waterfall available' : 'No session selected');
    return;
  }
  const url = waterfallSafeURL(row.url, session);
  if (!url) { waterfallEmpty(stage, 'This waterfall link is not inside the session.'); waterfallStatus('Blocked'); return; }
  waterfallBrowser.slug = row.slug;
  if (subtitle) subtitle.textContent = `${session} · ${row.title}`;
  $('waterfall-detail').textContent = waterfallDescribe(row);
  if (open) { open.hidden = false; open.href = url; }
  if (waterfallBrowser.url === url && waterfallBrowser.frame && stage.contains(waterfallBrowser.frame)) {
    waterfallStatus('Interactive waterfall · ' + row.title); return;
  }
  const frame = document.createElement('iframe');
  frame.className = 'waterfall-frame'; frame.title = `Waterfall · ${session} · ${row.title}`;
  frame.referrerPolicy = 'no-referrer'; frame.setAttribute('sandbox', 'allow-scripts allow-downloads');
  frame.onload = () => { if (waterfallBrowser.frame === frame) waterfallStatus('Interactive waterfall · ' + row.title); };
  stage.replaceChildren(frame); frame.src = url;
  waterfallBrowser.frame = frame; waterfallBrowser.url = url;
  waterfallStatus('Loading waterfall…');
}
async function waterfallLoad(session) {
  const stage = $('waterfall-stage'); if (!stage) return;
  const token = ++waterfallBrowser.token;
  waterfallBrowser.session = session; waterfallBrowser.list = null; waterfallBrowser.loading = true;
  waterfallStatus('Looking for waterfalls…');
  try {
    const reply = await fetch('/api/waterfalls?id=' + encodeURIComponent(session), {cache: 'no-store'});
    if (!reply.ok) throw new Error('HTTP ' + reply.status);
    const data = await reply.json();
    if (token !== waterfallBrowser.token) return;
    waterfallBrowser.list = Array.isArray(data.waterfalls) ? data.waterfalls : [];
  } catch (error) {
    if (token !== waterfallBrowser.token) return;
    waterfallBrowser.list = [];
    waterfallStatus('Could not list waterfalls: ' + (error?.message || error));
  } finally { if (token === waterfallBrowser.token) waterfallBrowser.loading = false; }
  if (token === waterfallBrowser.token) waterfallShow();
}
function waterfallSelect(slug) {
  waterfallBrowser.slug = slug;
  waterfallBrowser.url = null; waterfallBrowser.frame = null;
  waterfallShow();
}
function waterfallSync(force = false) {
  if (document.body.dataset.view !== 'waterfall') return;
  const session = typeof model !== 'undefined' ? model.selected : null;
  if (!session) { waterfallBrowser.session = null; waterfallBrowser.list = null; waterfallShow(); return; }
  if (force || waterfallBrowser.session !== session || (!waterfallBrowser.list && !waterfallBrowser.loading)) { waterfallLoad(session); return; }
  if (!waterfallBrowser.loading) waterfallShow();
}
function waterfallSuspend() {
  waterfallBrowser.url = null; waterfallBrowser.frame = null;
  const stage = $('waterfall-stage'); if (stage) stage.replaceChildren();
}
// Open the waterfall view on one band of a session: waterfallOpen('superscan-…', 'vhf_137_138_mhz').
function waterfallOpen(session, slug) {
  if (slug) waterfallBrowser.slug = slug;
  if (session && typeof model !== 'undefined' && session !== model.selected && typeof selectSession === 'function') {
    model.awaiting = null; selectSession(session); if (typeof renderSessions === 'function') renderSessions(); if (typeof refresh === 'function') refresh();
  }
  if (typeof setConsoleView === 'function') setConsoleView('waterfall');
}
if (typeof document !== 'undefined' && $('waterfall-panel')) {
  $('waterfall-reload')?.addEventListener('click', () => waterfallSync(true));
  $('waterfall-traceback')?.addEventListener('click', () => {
    const row = waterfallPick(waterfallBrowser.list, waterfallBrowser.slug);
    if (waterfallBrowser.session && typeof tracebackFromWaterfall === 'function') tracebackFromWaterfall(waterfallBrowser.session, row ? row.name : '');
  });
  $('waterfall-sessions')?.addEventListener('click', () => setConsoleView('sessions'));
  $('open-waterfall')?.addEventListener('click', () => waterfallOpen(null));
}
