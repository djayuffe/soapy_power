'use strict';

// Session atlas extras: layout modes (focus, wide, fullscreen), actions that carry the selected satellite into the other
// views, and optional visual effects (animated sky, count-up tiles). Loaded after atlas.js. Read-only: nothing here queues
// or tunes hardware, and every effect can be switched off (and is off for prefers-reduced-motion).

const atlasFx = {on: true, focus: false, wide: false, raf: 0, last: 0, stars: null};

function atlasFxReduced() {
  try { return Boolean(matchMedia('(prefers-reduced-motion: reduce)').matches); } catch { return false; }
}

// Leading number of a tile value, so "12 detections" can count up from 0 while keeping the unit text.
function atlasFxSplit(text) {
  const m = /^(-?\d+(?:\.\d+)?)([\s\S]*)$/.exec(String(text ?? ''));
  if (!m) return null;
  return {n: Number(m[1]), decimals: (m[1].split('.')[1] || '').length, rest: m[2]};
}

function atlasFxSeeds(count) {
  let s = 20261221;
  const next = () => (s = (s * 1664525 + 1013904223) >>> 0) / 4294967296;
  return Array.from({length: count}, () => ({a: next() * Math.PI * 2, r: Math.sqrt(next()), p: next() * 6.28, v: .6 + next() * 1.8, z: .5 + next() * 1.1}));
}

function atlasFxSave() {
  try { localStorage.setItem('soapyAtlasFx', JSON.stringify({on: atlasFx.on, focus: atlasFx.focus, wide: atlasFx.wide})); }
  catch { /* optional */ }
}

function atlasFxLoad() {
  try {
    const saved = JSON.parse(localStorage.getItem('soapyAtlasFx') || 'null');
    for (const key of ['on', 'focus', 'wide']) if (typeof saved?.[key] === 'boolean') atlasFx[key] = saved[key];
  } catch { /* invalid or blocked storage */ }
  if (atlasFxReduced()) atlasFx.on = false;
}

function atlasFxApply() {
  const panel = $('atlas-panel');
  panel.classList.toggle('atlas-focus', atlasFx.focus);
  panel.classList.toggle('atlas-wide', atlasFx.wide);
  panel.classList.toggle('atlas-fx-off', !atlasFx.on);
  for (const [id, key] of [['atlas-focus', 'focus'], ['atlas-wide', 'wide'], ['atlas-fx', 'on']]) $(id)?.setAttribute('aria-pressed', String(atlasFx[key]));
  if (typeof atlasResize === 'function') atlasResize();
  atlasFxLoop();
}

function atlasFxVisible() {
  return atlasFx.on && !document.hidden && !$('atlas-panel').hidden && !$('atlas-body').hidden && typeof atlasUI !== 'undefined' && atlasUI.data;
}

// ------------------------------------------------------------------------------------------- satellite actions
// Hand a satellite (and optionally its measured trace) to GeoQFH. A frame that is already open only changes its hash and
// fires no load event, so the message is repeated until the page acknowledges it; a newer hand-over replaces an older one.
const atlasFxHandover = {id: 0, timer: null};
function atlasFxOpenGeoqfh(view, norad, trace = null) {
  setConsoleView('geoqfh');
  geoqfhLoad(view);
  const frame = $('geoqfh-frame');
  clearInterval(atlasFxHandover.timer);
  if (!frame || norad == null) return;
  const id = ++atlasFxHandover.id; let left = 60;
  const send = () => {
    if (left-- <= 0) return clearInterval(atlasFxHandover.timer);
    try { frame.contentWindow.postMessage({type: 'soapy-select-sat', id, norad, trace}, location.origin); } catch { /* frame not ready */ }
  };
  atlasFxHandover.timer = setInterval(send, 500); send();
}
if (typeof window !== 'undefined' && window.addEventListener) window.addEventListener('message', event => {
  if (event.origin === location.origin && event.data?.type === 'soapy-select-ack' && event.data.id === atlasFxHandover.id) clearInterval(atlasFxHandover.timer);
});

function atlasFxGo(action) {
  const norad = atlasUI.satellite;
  if (action === 'doppler') return atlasFxOpenGeoqfh('doppler', norad);
  if (action === 'pov') return atlasFxOpenGeoqfh('pov', norad);
  const anchors = {radio: 'satellite-radio-panel', traceback: 'traceback-title', iq: 'iq-panel'};
  setConsoleView('satellites');
  if (action === 'traceback' && typeof tracebackOpen === 'function') tracebackOpen(norad, atlasUI.session, atlasUI.data?.points.filter(p => p.norad === norad && !p.doubtful) || []);
  requestAnimationFrame(() => document.getElementById(anchors[action])?.scrollIntoView({block: 'start'}));
}

function atlasFxSync() {
  const has = atlasUI.satellite !== null && atlasUI.satellite !== undefined;
  for (const button of document.querySelectorAll('#atlas-actions [data-act]')) button.disabled = !has;
  const label = $('atlas-actions-label');
  if (label) label.textContent = has ? `Selected ${atlasUI.data?.passes?.find(p => p.norad === atlasUI.satellite)?.name || atlasUI.satellite}` : 'Select a satellite to continue elsewhere';
}

// ------------------------------------------------------------------------------------------- tile count-up
function atlasFxCountUp() {
  if (!atlasFx.on) return;
  const tiles = [...document.querySelectorAll('#atlas-hud .atlas-tile')];
  tiles.forEach((tile, i) => {
    tile.style.setProperty('--i', String(i));
    const out = tile.querySelector('strong'), parts = atlasFxSplit(out?.textContent);
    if (!parts || !Number.isFinite(parts.n) || Math.abs(parts.n) < 2) return;
    const final = out.textContent, t0 = performance.now(), dur = 650 + i * 40;
    const step = now => {
      const k = Math.min(1, (now - t0) / dur), e = 1 - (1 - k) ** 3;
      out.textContent = k >= 1 ? final : (parts.n * e).toFixed(parts.decimals) + parts.rest;
      if (k < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  });
}

// ------------------------------------------------------------------------------------------- animated sky overlay
function atlasFxCanvas() {
  const base = $('atlas-sky'), fx = $('atlas-sky-fx');
  if (!base || !fx) return null;
  const w = base.clientWidth, h = base.clientHeight, dpr = Math.min(devicePixelRatio || 1, 2);
  if (!w || !h) return null;
  if (fx.width !== Math.round(w * dpr) || fx.height !== Math.round(h * dpr)) { fx.width = Math.round(w * dpr); fx.height = Math.round(h * dpr); }
  const g = fx.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, h);
  return {g, w, h};
}

function atlasFxSky(t) {
  const c = atlasFxCanvas(); if (!c) return;
  const {g, w, h} = c, cx = w / 2, cy = h / 2, R = Math.min(w, h) / 2 - 18;
  const P = (az, el) => { const r = (90 - Math.max(el, 0)) / 90 * R, a = az * Math.PI / 180; return [cx + r * Math.sin(a), cy - r * Math.cos(a)]; };
  g.save(); g.beginPath(); g.arc(cx, cy, R, 0, Math.PI * 2); g.clip();
  atlasFx.stars ||= atlasFxSeeds(90);
  for (const s of atlasFx.stars) {
    const a = .12 + .38 * (.5 + .5 * Math.sin(t * s.v + s.p));
    g.fillStyle = `rgba(200,220,240,${a.toFixed(3)})`;
    g.beginPath(); g.arc(cx + Math.cos(s.a) * s.r * R, cy + Math.sin(s.a) * s.r * R, s.z, 0, Math.PI * 2); g.fill();
  }
  const angle = (t * .9) % (Math.PI * 2);
  if (g.createConicGradient) {
    const sweep = g.createConicGradient(angle - Math.PI / 2 - .9, cx, cy);
    sweep.addColorStop(0, 'rgba(118,202,219,0)'); sweep.addColorStop(.14, 'rgba(118,202,219,.20)'); sweep.addColorStop(.1425, 'rgba(118,202,219,0)'); sweep.addColorStop(1, 'rgba(118,202,219,0)');
    g.fillStyle = sweep; g.fillRect(0, 0, w, h);
  }
  g.strokeStyle = 'rgba(118,202,219,.55)'; g.lineWidth = 1;
  g.beginPath(); g.moveTo(cx, cy); g.lineTo(cx + Math.cos(angle - Math.PI / 2) * R, cy + Math.sin(angle - Math.PI / 2) * R); g.stroke();
  g.restore();
  // comet tail and pulse on the selected satellite at the cursor time
  const sat = atlasUI.satellite, cursor = atlasUI.cursor?.t;
  if (sat == null || !Number.isFinite(cursor)) return;
  const pass = atlasUI.data.passes.find(p => p.norad === sat && cursor >= p.t0 && cursor <= p.t1 + p.step);
  if (!pass || typeof atlasMath === 'undefined') return;
  const step = Math.max(pass.step || 10, 5);
  for (let k = 14; k >= 1; k--) {
    const s = atlasMath.at(pass, cursor - k * step); if (!s || s.el < 0) continue;
    const [x, y] = P(s.az, s.el);
    g.fillStyle = `rgba(118,202,219,${((15 - k) / 15 * .5).toFixed(3)})`;
    g.beginPath(); g.arc(x, y, 1.2 + (15 - k) / 15 * 2, 0, Math.PI * 2); g.fill();
  }
  const now = atlasMath.at(pass, cursor); if (!now || now.el < 0) return;
  const [x, y] = P(now.az, now.el), ph = (t % 1.8) / 1.8;
  const glow = g.createRadialGradient(x, y, 0, x, y, 16);
  glow.addColorStop(0, 'rgba(118,202,219,.55)'); glow.addColorStop(1, 'rgba(118,202,219,0)');
  g.fillStyle = glow; g.beginPath(); g.arc(x, y, 16, 0, Math.PI * 2); g.fill();
  g.strokeStyle = `rgba(118,202,219,${(1 - ph).toFixed(3)})`; g.lineWidth = 1.5;
  g.beginPath(); g.arc(x, y, 6 + ph * 20, 0, Math.PI * 2); g.stroke();
}

function atlasFxLoop() {
  cancelAnimationFrame(atlasFx.raf); atlasFx.raf = 0;
  if (!atlasFxVisible()) { $('atlas-sky-fx')?.getContext('2d').clearRect(0, 0, 9999, 9999); return; }
  const frame = now => {
    if (!atlasFxVisible()) { atlasFx.raf = 0; $('atlas-sky-fx')?.getContext('2d').clearRect(0, 0, 9999, 9999); return; }
    if (now - atlasFx.last > 33) { atlasFx.last = now; atlasFxSky(now / 1000); }
    atlasFx.raf = requestAnimationFrame(frame);
  };
  atlasFx.raf = requestAnimationFrame(frame);
}

if (typeof document !== 'undefined' && $('atlas-panel') && $('atlas-focus')) {
  atlasFxLoad(); atlasFxApply();
  $('atlas-focus').onclick = () => { atlasFx.focus = !atlasFx.focus; atlasFxSave(); atlasFxApply(); };
  $('atlas-wide').onclick = () => { atlasFx.wide = !atlasFx.wide; atlasFxSave(); atlasFxApply(); };
  $('atlas-fx').onclick = () => { atlasFx.on = !atlasFx.on; atlasFxSave(); atlasFxApply(); };
  $('atlas-fullscreen').onclick = () => {
    if (document.fullscreenElement) document.exitFullscreen?.();
    else $('atlas-panel').requestFullscreen?.().catch(() => globalThis.toast?.('Fullscreen is not available here', 'warn'));
  };
  document.addEventListener('fullscreenchange', () => { $('atlas-panel').classList.toggle('atlas-full', document.fullscreenElement === $('atlas-panel')); atlasResize(); });
  for (const button of document.querySelectorAll('#atlas-actions [data-act]')) button.onclick = () => atlasFxGo(button.dataset.act);
  const readout = atlasReadout; atlasReadout = function () { readout(); atlasFxSync(); };
  new MutationObserver(atlasFxCountUp).observe($('atlas-hud'), {childList: true});
  new MutationObserver(atlasFxLoop).observe($('atlas-panel'), {attributes: true, attributeFilter: ['hidden']});
  new MutationObserver(atlasFxLoop).observe($('atlas-body'), {attributes: true, attributeFilter: ['hidden']});
  document.addEventListener('visibilitychange', atlasFxLoop);
  atlasFxSync();
}
