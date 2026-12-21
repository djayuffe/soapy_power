'use strict';

// Session atlas: the run-level synthesis of the selected session (tools/session_synthesis.py, atlas.json) in the
// console. Timeline per band on one UTC clock with a heads-up readout, an overview strip, the sky linked to the
// cursor time, the satellites heard and the synthesis pages. Read-only: nothing here queues or tunes anything.

const ATLAS_COLORS = {
  bg: '#121a23', grid: '#2a3747', frame: '#344251', text: '#8b9bad', label: '#dbe5ee', cursor: 'rgba(219,229,238,.42)',
  detection: '#8fd16a', weak: 'rgba(143,209,106,.42)', rejected: '#8b9bad', listed: '#59a14f', orbit: '#76b7b2',
  unknown: '#f28e2b', common: '#5b6b88', event: 'rgba(143,160,189,.55)', eventId: 'rgba(89,161,79,.7)',
  line: 'rgba(91,107,136,.55)', select: '#76cadb', mask: '#ba9355', find: '#e8c15a'
};
const ATLAS_VERDICTS = {
  'located': '#59a14f', 'ambiguous': '#edc948', 'uncatalogued': '#e15759', 'unexplained': '#b07aa1',
  'not a satellite pass': '#8fa0bd', 'not testable': '#5b6b88'
};
const ATLAS_LAYERS = [
  ['detections', 'Detections', true], ['weak', 'Weak peaks', true], ['rejected', 'Rejected attributions', true],
  ['tracks', 'Tracks', true], ['events', 'Events', true], ['lines', 'Persistent lines', true], ['allPasses', 'Unheard passes', false]
];
const ATLAS_PAGES = [
  ['synthesis_1_census.png', 'Census'], ['synthesis_2_sky.png', 'Sky detection'], ['synthesis_3_link.png', 'Link budget'],
  ['synthesis_4_orbits.png', 'Orbits & transmitters'], ['synthesis_5_lines.png', 'Persistent lines']
];
const ATLAS_PAD = {l: 66, r: 12, t: 20, b: 24, gap: 12};

const atlasUI = {
  key: null, session: null, controller: null, status: 'idle', data: null, summary: null, base: '',
  view: null, fview: {}, hover: null, pinned: null, satellite: null, passIndex: -1, cursor: null,
  hits: [], drag: null, odrag: null, dirty: false, find: null,
  layers: Object.fromEntries(ATLAS_LAYERS.map(([k, , on]) => [k, on])), hidden: new Set()
};

// ----------------------------------------------------------------------------------------------- pure helpers
const atlasMath = {
  utc(t, seconds = true) { return finite(t) ? new Date(t * 1000).toISOString().slice(11, seconds ? 19 : 16) : '—'; },
  span(s) {
    if (!finite(s)) return '—';
    if (s >= 3600) return `${(s / 3600).toFixed(s >= 36000 ? 1 : 2)} h`;
    if (s >= 60) return `${Math.round(s / 60)} min`;
    return `${Math.round(s)} s`;
  },
  // A tick step (s) that puts roughly n ticks across the span.
  niceStep(span, n = 8) {
    const steps = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600];
    return steps.find(s => span / s <= n) || 43200;
  },
  // Keep a [t0, t1] window inside [lo, hi] and at least min seconds wide.
  clamp(view, lo, hi, min = 20) {
    let [a, b] = view, w = Math.max(min, b - a);
    if (w >= hi - lo) return [lo, hi];
    a = Math.max(lo, Math.min(a, hi - w));
    return [a, a + w];
  },
  zoom(view, factor, at, lo, hi) {
    const [a, b] = view, c = finite(at) ? at : (a + b) / 2;
    return atlasMath.clamp([c - (c - a) * factor, c + (b - c) * factor], lo, hi);
  },
  // Azimuth/elevation of a sampled pass at time t (azimuth interpolated the short way round).
  at(pass, t) {
    if (!pass || !(t >= pass.t0 && t <= pass.t1) || !(pass.step > 0)) return null;
    const x = (t - pass.t0) / pass.step, i = Math.min(Math.floor(x), pass.az.length - 2), f = x - i;
    if (i < 0) return {az: pass.az[0], el: pass.el[0]};
    let d = pass.az[i + 1] - pass.az[i];
    if (d > 180) d -= 360; else if (d < -180) d += 360;
    return {az: ((pass.az[i] + f * d) % 360 + 360) % 360, el: pass.el[i] + f * (pass.el[i + 1] - pass.el[i])};
  },
  // Detections of one satellite grouped into passes (a gap above 20 minutes starts a new one).
  passes(times, gap = 1200) {
    const out = [];
    for (const t of [...times].sort((a, b) => a - b)) {
      const last = out[out.length - 1];
      if (last && t - last[1] < gap) last[1] = t; else out.push([t, t]);
    }
    return out;
  },
  segmentDistance(px, py, x0, y0, x1, y1) {
    const dx = x1 - x0, dy = y1 - y0, l = dx * dx + dy * dy;
    const u = l ? Math.max(0, Math.min(1, ((px - x0) * dx + (py - y0) * dy) / l)) : 0;
    return Math.hypot(px - x0 - u * dx, py - y0 - u * dy);
  },
  // "437.5", "437.5 MHz" or "437500 kHz" → Hz; anything else → null.
  frequency(text) {
    const m = String(text).trim().match(/^(\d+(?:\.\d+)?)\s*(mhz|khz|hz)?$/i);
    if (!m) return null;
    const v = Number(m[1]), unit = (m[2] || 'mhz').toLowerCase();
    return unit === 'mhz' ? v * 1e6 : unit === 'khz' ? v * 1e3 : v;
  }
};

// ----------------------------------------------------------------------------------------------- loading
function atlasSessionRow(id) { return model.state?.sessions?.find(s => s.id === id) || null; }

function atlasSync() {
  const id = model.selected, row = atlasSessionRow(id);
  const key = !id ? '' : row?.atlas ? `${id}|${row.atlas_mtime}` : `${id}|none|${row?.status}|${!!row?.report_url}`;
  if (key === atlasUI.key) return;
  const sameSession = atlasUI.session === id;
  atlasUI.key = key; atlasUI.session = id;
  atlasUI.controller?.abort();
  if (!sameSession) atlasReset(true);
  if (!id) return atlasEmpty('NO SESSION', 'Select a session to see its whole run on one clock.');
  if (!row?.atlas) {
    const busy = ['running', 'paused'].includes(row?.status);
    const text = busy ? 'Scan in progress. The atlas is built with the report when the scan ends.'
      : row?.status === 'reporting' ? 'The report is being generated; the atlas appears when it is done.'
      : row?.report_url ? 'This report predates the session synthesis. Generate the report again to build the atlas.'
      : 'No report yet. The atlas is built with the report.';
    return atlasEmpty(busy ? 'SCANNING' : row?.status === 'reporting' ? 'BUILDING' : 'NO ATLAS', text,
      !busy && row?.status !== 'reporting' && /^(superscan|hopscan|fullrange)-\d{8}-\d{6}$/.test(id));
  }
  atlasLoad(id);
}

function atlasSelectionChanged() { atlasSync(); }

async function atlasLoad(id) {
  const controller = new AbortController();
  atlasUI.controller = controller; atlasUI.status = 'loading';
  if (!atlasUI.data) atlasEmpty('LOADING', 'Loading the session atlas…');
  else put('atlas-badge', 'UPDATING');
  try {
    const reply = await request('/api/atlas?id=' + encodeURIComponent(id), null, true, controller.signal);
    if (atlasUI.session !== id || controller.signal.aborted) return;
    if (!reply.available) { atlasUI.data = null; return atlasEmpty('NO ATLAS', reply.reason || 'No atlas for this session.', true); }
    atlasPrepare(reply);
    atlasUI.status = 'ready';
    atlasRender();
  } catch (error) {
    if (error.name === 'AbortError') return;
    atlasUI.status = 'error'; atlasUI.key = null;  // the next poll tries again
    atlasEmpty('ERROR', 'The atlas could not be loaded: ' + error.message);
  }
}

function atlasPrepare(reply) {
  const d = reply.data;
  const bands = (d.bands || []).filter(b => finite(b.lo_hz) && finite(b.hi_hz) && b.hi_hz > b.lo_hz)
    .sort((a, b) => a.lo_hz - b.lo_hz);
  const points = (d.points || []).filter(p => finite(p.t) && finite(p.f_hz));
  const sats = new Map();
  for (const p of points) {
    if (p.doubtful || p.weak) continue;
    const s = sats.get(p.norad) || {norad: p.norad, name: p.name, n: 0, times: [], maxEl: -90};
    s.n++; s.times.push(p.t); if (finite(p.el)) s.maxEl = Math.max(s.maxEl, p.el);
    sats.set(p.norad, s);
  }
  for (const s of sats.values()) s.passes = atlasMath.passes(s.times);
  const rejected = new Set(points.filter(p => p.doubtful).map(p => p.name));
  atlasUI.data = {
    t0: d.t0, t1: d.t1, bands, parts: d.parts || [], lines: d.lines || [], events: d.events || [],
    tracks: d.tracks || [], points, passes: (d.passes || []).filter(p => Array.isArray(p.az) && p.az.length >= 2),
    mask: Array.isArray(d.mask) ? d.mask : [], sats: [...sats.values()].sort((a, b) => b.n - a.n), rejected: [...rejected]
  };
  atlasUI.summary = reply.summary || {};
  atlasUI.base = reply.base || '';
  atlasUI.standalone = !!reply.standalone;
  atlasUI.generated = reply.generated_unix;
  if (!atlasUI.view) atlasUI.view = [d.t0, d.t1];
  else atlasUI.view = atlasMath.clamp(atlasUI.view, d.t0, d.t1);
  for (const name of Object.keys(atlasUI.fview)) if (!bands.some(b => b.name === name)) delete atlasUI.fview[name];
  for (const name of [...atlasUI.hidden]) if (!bands.some(b => b.name === name)) atlasUI.hidden.delete(name);
}

function atlasReset(full = false) {
  if (full) { atlasUI.data = null; atlasUI.summary = null; atlasUI.hidden.clear(); }
  atlasUI.view = atlasUI.data ? [atlasUI.data.t0, atlasUI.data.t1] : null;
  atlasUI.fview = {}; atlasUI.pinned = null; atlasUI.hover = null; atlasUI.satellite = null; atlasUI.passIndex = -1;
  atlasUI.find = null; atlasUI.cursor = null;
}

function atlasEmpty(badge, text, canGenerate = false) {
  put('atlas-badge', badge);
  put('atlas-empty-text', text);
  $('atlas-empty').hidden = false; $('atlas-body').hidden = true;
  $('atlas-generate').hidden = !canGenerate;
  for (const id of ['atlas-pdf', 'atlas-standalone']) $(id).hidden = true;
  $('atlas-reset').disabled = true;
  put('atlas-subtitle', model.selected ? `${model.selected} · run-level synthesis` : 'The whole run on one clock');
}

// ----------------------------------------------------------------------------------------------- static parts
function atlasRender() {
  const d = atlasUI.data, S = atlasUI.summary || {};
  $('atlas-empty').hidden = true; $('atlas-body').hidden = false; $('atlas-reset').disabled = false;
  put('atlas-badge', 'SYNTHESIS');
  const gains = [...new Set(d.parts.map(p => p.gain))].join(' / ');
  put('atlas-subtitle', `${atlasUI.session} · ${d.parts.length} partition${d.parts.length === 1 ? '' : 's'} · ${atlasMath.utc(d.t0, false)}–${atlasMath.utc(d.t1, false)} UTC · ${gains}`);
  const pdf = $('atlas-pdf'), alone = $('atlas-standalone');
  pdf.href = atlasUI.base + 'synthesis.pdf'; pdf.hidden = !atlasUI.base;
  alone.href = atlasUI.base + 'atlas.html'; alone.hidden = !atlasUI.base || !atlasUI.standalone;
  atlasHud(S, d);
  atlasLegend(d);
  atlasChips(d);
  atlasSatellites();
  atlasPages(S);
  atlasResize();
}

function atlasTile(label, value, detail, page, level = '') {
  const tile = document.createElement(page ? 'a' : 'div');
  tile.className = 'atlas-tile' + (level ? ' ' + level : ''); tile.setAttribute('role', 'listitem');
  if (page) { tile.href = atlasUI.base + page; tile.target = '_blank'; tile.rel = 'noopener'; tile.title = 'Open the synthesis page'; }
  const l = document.createElement('span'), v = document.createElement('strong'), s = document.createElement('small');
  l.textContent = label; v.textContent = value; s.textContent = detail;
  tile.append(l, v, s);
  return tile;
}

function atlasPooled(rows, lo, hi) {
  let n = 0, k = 0;
  for (const r of rows || []) if (r.lo_edge >= lo && r.lo_edge < hi) { n += r.n || 0; k += r.k || 0; }
  return n ? k / n : null;
}

function atlasHud(S, d) {
  const T = S.totals || {}, sky = S.sky || {}, L = S.link || {}, O = S.orbits || {}, K = S.lines || {};
  const pct = v => finite(v) ? `${Math.round(100 * v)} %` : '—';
  const tiles = [
    atlasTile('RUN', atlasMath.span(d.t1 - d.t0), `${d.parts.length} partitions · ${d.bands.length} bands`, 'synthesis_1_census.png'),
    atlasTile('SATELLITES HEARD', format(T.satellites_heard, 0), `${format(T.satellite_points, 0)} detections · ${format(T.weak_points, 0)} weak`, 'synthesis_1_census.png'),
    atlasTile('FOUND PER LOOK', pct(atlasPooled(sky.by_el, 30, 90)), `above 30° · below 10°: ${pct(atlasPooled(sky.by_el, 0, 10))}`, 'synthesis_2_sky.png')
  ];
  const groups = Object.entries(S.passes || {}).map(([g, r]) => r.active ? `${g} ${r.active.heard}/${r.active.passes}` : null).filter(Boolean);
  tiles.push(atlasTile('PASSES HEARD', groups[0] || '—', groups.slice(1).join(' · ') || 'satellites heard in the run', 'synthesis_2_sky.png'));
  tiles.push(atlasTile('RANGE SLOPE', finite(L.slope_db_per_decade) ? L.slope_db_per_decade.toFixed(1) : '—',
    finite(L.slope_se) ? `± ${L.slope_se.toFixed(1)} dB per decade · free space −20` : 'too few detections', 'synthesis_3_link.png',
    finite(L.slope_db_per_decade) && L.slope_db_per_decade > -15 ? 'note' : ''));
  const dip = (L.by_el || []).filter(r => finite(r.median_db) && r.n >= 10).sort((a, b) => a.median_db - b.median_db)[0];
  tiles.push(atlasTile('RECEIVE PATTERN', dip ? `${dip.median_db.toFixed(1)} dB` : '—',
    dip ? `deepest at ${dip.el_lo}–${dip.el_lo + 10}° (${dip.n} det.)` : 'needs 10 detections per bin', 'synthesis_3_link.png'));
  tiles.push(atlasTile('TLE TIMING', finite(O.dt_median_s) ? `${O.dt_median_s >= 0 ? '+' : ''}${O.dt_median_s.toFixed(2)} s` : '—',
    finite(O.dt_mad_s) ? `spread ${O.dt_mad_s.toFixed(1)} s · ${O.dt_constrained} passes` : 'no constrained fit', 'synthesis_4_orbits.png'));
  const C = K.classes || {};
  tiles.push(atlasTile('PERSISTENT LINES', format(K.lines, 0),
    `${format(C['rises as gain drops'], 0)} spurs · ${format(C['falls as gain drops'], 0)} antenna`, 'synthesis_5_lines.png'));
  const V = O.locator || {}, total = Object.values(V).reduce((a, b) => a + (b || 0), 0);
  const top = Object.entries(V).filter(([, n]) => n).sort((a, b) => b[1] - a[1]).slice(0, 2).map(([k, n]) => `${n} ${k}`).join(' · ');
  tiles.push(atlasTile('UNKNOWN DOWNLINKS', format(total, 0), top || 'none tested', 'synthesis_4_orbits.png', V.located ? 'good' : ''));
  if (d.rejected.length) tiles.push(atlasTile('LEFT OUT', format(d.rejected.length, 0), `rejected: ${d.rejected.join(', ')}`, '', 'note'));
  $('atlas-hud').replaceChildren(...tiles);
}

function atlasLegend(d) {
  const used = new Set(d.tracks.map(t => t.locator ? 'rejected' : t.verdict || t.cls));
  const items = [['listed', 'listed transmitter', ATLAS_COLORS.listed], ['orbit', 'orbit shape', ATLAS_COLORS.orbit],
    ['unknown', 'unattributed', ATLAS_COLORS.unknown], ['common', 'receiver common-mode', ATLAS_COLORS.common],
    ['rejected', 'rejected by the locator', ATLAS_COLORS.rejected],
    ...Object.entries(ATLAS_VERDICTS).map(([k, c]) => [k, 'locator: ' + k, c])].filter(([k]) => used.has(k));
  const out = [document.createTextNode('Tracks: ')];
  for (const [k, text, color] of items) {
    const span = document.createElement('span'); span.className = 'atlas-swatch' + (k === 'rejected' ? ' dashed' : '');
    span.style.setProperty('--swatch', color); span.textContent = text; out.push(span);
  }
  if (!items.length) out.push(document.createTextNode('none in this run'));
  $('atlas-legend').replaceChildren(...out);
}

function atlasChip(text, on, onChange, color = null, title = '') {
  const label = document.createElement('label'), box = document.createElement('input'), span = document.createElement('span');
  label.className = 'atlas-chip'; box.type = 'checkbox'; box.checked = on; span.textContent = text;
  if (title) label.title = title;
  if (color) span.style.setProperty('--chip', color);
  box.onchange = () => onChange(box.checked);
  label.append(box, span);
  return label;
}

function atlasChips(d) {
  $('atlas-bands').replaceChildren(...d.bands.map(b => atlasChip(b.name.split(' (')[0], !atlasUI.hidden.has(b.name), on => {
    if (on) atlasUI.hidden.delete(b.name); else atlasUI.hidden.add(b.name);
    atlasResize();
  }, null, b.name)));
  const colors = {detections: ATLAS_COLORS.detection, weak: ATLAS_COLORS.weak, rejected: ATLAS_COLORS.rejected, tracks: ATLAS_COLORS.unknown,
    events: ATLAS_COLORS.event, lines: ATLAS_COLORS.line, allPasses: ATLAS_COLORS.text};
  $('atlas-layers').replaceChildren(...ATLAS_LAYERS.map(([key, text]) => atlasChip(text, atlasUI.layers[key], on => {
    atlasUI.layers[key] = on; atlasSavePrefs(); atlasDirty();
  }, colors[key])));
  const list = $('atlas-find-list'); list.replaceChildren();
  for (const s of d.sats) { const o = document.createElement('option'); o.value = s.name; o.label = `${s.norad} · ${s.n} detections`; list.append(o); }
}

function atlasSatellites() {
  const body = $('atlas-sats'), d = atlasUI.data;
  body.replaceChildren();
  for (const s of d.sats) {
    const row = document.createElement('tr'), button = document.createElement('button');
    row.classList.toggle('selected', atlasUI.satellite === s.norad);
    button.textContent = s.name; button.className = 'link-button'; button.title = 'Show this satellite and step through its passes';
    button.onclick = () => atlasSelectSatellite(s.norad, true);
    row.title = finite(s.maxEl) && s.maxEl > -90 ? `Highest detection at ${Math.round(s.maxEl)}° elevation` : '';
    const cells = [button, String(s.norad), String(s.n), String(s.passes.length)];
    for (const c of cells) { const td = document.createElement('td'); td.append(c); row.append(td); }
    body.append(row);
  }
  if (!d.sats.length) { const row = document.createElement('tr'), td = document.createElement('td'); td.colSpan = 4; td.className = 'empty-row'; td.textContent = 'No satellite was heard in this run.'; row.append(td); body.append(row); }
}

function atlasPages(S) {
  const have = new Set(Array.isArray(S.pages) ? S.pages : []);
  $('atlas-pages').replaceChildren(...ATLAS_PAGES.filter(([file]) => have.has(file)).map(([file, title]) => {
    const link = document.createElement('a'), label = document.createElement('span'), format = document.createElement('span');
    link.href = atlasUI.base + file; link.target = '_blank'; link.rel = 'noopener'; link.className = 'atlas-page';
    link.onclick = event => { if (!event.metaKey && !event.ctrlKey && typeof openVisualization === 'function') {event.preventDefault();openVisualization(link.href);} };
    label.textContent = title; format.textContent = 'PNG ↗'; format.className = 'file-format';
    link.append(label, format); return link;
  }));
}

// ----------------------------------------------------------------------------------------------- geometry
function atlasBands() { return atlasUI.data ? atlasUI.data.bands.filter(b => !atlasUI.hidden.has(b.name)) : []; }

function atlasLayout(w, h) {
  const bands = atlasBands(), n = Math.max(bands.length, 1), P = ATLAS_PAD;
  const ph = (h - P.t - P.b - P.gap * (n - 1)) / n;
  return bands.map((b, k) => {
    const [lo, hi] = atlasUI.fview[b.name] || [b.lo_hz, b.hi_hz];
    const y0 = P.t + k * (ph + P.gap);
    return {band: b, lo, hi, y0, y1: y0 + ph, Y: f => y0 + ph - (f - lo) / (hi - lo) * ph, F: y => lo + (y0 + ph - y) / ph * (hi - lo)};
  });
}

function atlasX(w) {
  const [a, b] = atlasUI.view, P = ATLAS_PAD, span = Math.max(b - a, 1e-6);
  return {X: t => P.l + (t - a) / span * (w - P.l - P.r), T: x => a + (x - P.l) / (w - P.l - P.r) * span};
}

function atlasCanvas(id) {
  const canvas = $(id), r = canvas.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
  if (!r.width || !r.height) return null;
  const W = Math.round(r.width * dpr), H = Math.round(r.height * dpr);
  if (canvas.width !== W || canvas.height !== H) { canvas.width = W; canvas.height = H; }
  const g = canvas.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0);
  return {g, w: r.width, h: r.height};
}

function atlasResize() {
  const n = Math.max(atlasBands().length, 1);
  $('atlas-timeline').style.height = `${Math.max(300, Math.min(760, 128 * n + 44))}px`;
  atlasDirty();
}

function atlasDirty() {
  if (atlasUI.dirty) return;
  atlasUI.dirty = true;
  requestAnimationFrame(() => { atlasUI.dirty = false; if (atlasUI.data && !$('atlas-body').hidden) { atlasDrawTimeline(); atlasDrawOverview(); atlasDrawSky(); atlasReadout(); } });
}

function atlasPartAt(t) { return atlasUI.data?.parts.find(p => t >= p.t0 && t <= p.t1) || null; }

// ----------------------------------------------------------------------------------------------- timeline
function atlasDrawTimeline() {
  const c = atlasCanvas('atlas-timeline'); if (!c) return;
  const {g, w, h} = c, d = atlasUI.data, C = ATLAS_COLORS, L = atlasUI.layers, P = ATLAS_PAD;
  const {X} = atlasX(w), [v0, v1] = atlasUI.view, rows = atlasLayout(w, h), hits = [];
  const selected = atlasUI.satellite, pin = atlasUI.pinned;
  g.fillStyle = C.bg; g.fillRect(0, 0, w, h);
  g.font = '10px ui-monospace,monospace'; g.textBaseline = 'middle';
  // partitions: alternate shade, label with gain
  for (const p of d.parts) {
    const x0 = Math.max(P.l, X(p.t0)), x1 = Math.min(w - P.r, X(p.t1)); if (x1 <= x0) continue;
    g.fillStyle = p.n % 2 ? 'rgba(255,255,255,.025)' : 'rgba(118,202,219,.05)'; g.fillRect(x0, P.t, x1 - x0, h - P.t - P.b);
    const label = `P${p.n} · ${p.gain}`;
    if (x1 - x0 > g.measureText(label).width + 8) { g.fillStyle = C.text; g.textAlign = 'center'; g.fillText(label, (x0 + x1) / 2, P.t / 2); }
  }
  // time grid
  const step = atlasMath.niceStep(v1 - v0, Math.max(3, Math.floor((w - P.l - P.r) / 90)));
  g.textAlign = 'center'; g.strokeStyle = C.grid; g.lineWidth = 1;
  for (let t = Math.ceil(v0 / step) * step; t <= v1; t += step) {
    const x = Math.round(X(t)) + .5; g.beginPath(); g.moveTo(x, P.t); g.lineTo(x, h - P.b); g.stroke();
    g.fillStyle = C.text; g.fillText(atlasMath.utc(t, step < 60), x, h - P.b / 2);
  }
  for (const r of rows) {
    const b = r.band, inBand = f => f >= r.lo && f <= r.hi, visible = (t0, t1) => t1 >= v0 && t0 <= v1;
    g.strokeStyle = C.frame; g.strokeRect(P.l + .5, Math.round(r.y0) + .5, w - P.l - P.r - 1, Math.round(r.y1 - r.y0) - 1);
    g.fillStyle = C.text; g.textAlign = 'right';
    const digits = r.hi - r.lo < 2e5 ? 4 : r.hi - r.lo < 2e6 ? 3 : 1;
    g.fillText((r.hi / 1e6).toFixed(digits), P.l - 6, r.y0 + 6); g.fillText((r.lo / 1e6).toFixed(digits), P.l - 6, r.y1 - 6);
    g.save(); g.beginPath(); g.rect(P.l, r.y0, w - P.l - P.r, r.y1 - r.y0); g.clip();
    if (L.lines) for (const x of d.lines) {
      if (x.band !== b.name || !inBand(x.f_hz) || !visible(x.t0, x.t1)) continue;
      const y = Math.round(r.Y(x.f_hz)) + .5; g.strokeStyle = C.line; g.lineWidth = 1;
      g.beginPath(); g.moveTo(X(x.t0), y); g.lineTo(X(x.t1), y); g.stroke();
      hits.push({kind: 'line', ref: x, x0: X(x.t0), x1: X(x.t1), y0: y, y1: y});
    }
    if (L.events) for (const e of d.events) {
      if (e.band !== b.name || !visible(e.t0, e.t1)) continue;
      const half = Math.max(e.width_hz || 0, 2e3) / 2; if (e.f_hz + half < r.lo || e.f_hz - half > r.hi) continue;
      const x0 = X(e.t0), x1 = Math.max(X(e.t1), x0 + 2), ya = r.Y(e.f_hz + half), yb = r.Y(e.f_hz - half);
      g.fillStyle = e.name ? C.eventId : C.event; g.globalAlpha = e.wideband ? .35 : 1;
      g.fillRect(x0, ya, x1 - x0, Math.max(yb - ya, 2)); g.globalAlpha = 1;
      hits.push({kind: 'event', ref: e, x0, x1, y0: ya, y1: Math.max(yb, ya + 2)});
    }
    if (L.tracks) for (const t of d.tracks) {
      if (t.band !== b.name || !visible(t.t0, t.t1)) continue;
      const rejected = !!t.locator, color = rejected ? C.rejected : ATLAS_VERDICTS[t.verdict] || C[t.cls] || C.unknown;
      const xa = X(t.t0), xb = X(t.t1), ya = r.Y(t.f0), yb = r.Y(t.f1);
      g.lineCap = 'round';
      g.strokeStyle = C.bg; g.lineWidth = 5; g.beginPath(); g.moveTo(xa, ya); g.lineTo(xb, yb); g.stroke();
      g.strokeStyle = pin?.ref === t ? C.select : color; g.lineWidth = pin?.ref === t ? 3.2 : 2.4;
      g.setLineDash(rejected ? [4, 3] : []); g.beginPath(); g.moveTo(xa, ya); g.lineTo(xb, yb); g.stroke(); g.setLineDash([]);
      hits.push({kind: 'track', ref: t, seg: [xa, ya, xb, yb]});
    }
    for (const p of d.points) {
      if (p.t < v0 || p.t > v1 || !inBand(p.f_hz)) continue;
      if (p.doubtful ? !L.rejected : p.weak ? !L.weak : !L.detections) continue;
      const x = X(p.t), y = r.Y(p.f_hz), mine = selected === p.norad, dim = selected != null && !mine;
      g.beginPath(); g.arc(x, y, mine ? 3.4 : 2.4, 0, Math.PI * 2);
      if (p.doubtful) { g.strokeStyle = C.rejected; g.lineWidth = 1; g.stroke(); }
      else { g.fillStyle = mine ? C.select : p.weak ? C.weak : C.detection; g.globalAlpha = dim ? .35 : 1; g.fill(); g.globalAlpha = 1; }
      if (pin?.ref === p) { g.strokeStyle = '#fff'; g.lineWidth = 1.5; g.beginPath(); g.arc(x, y, 6, 0, Math.PI * 2); g.stroke(); }
      hits.push({kind: 'point', ref: p, x0: x, x1: x, y0: y, y1: y});
    }
    if (finite(atlasUI.find) && inBand(atlasUI.find)) {
      const y = Math.round(r.Y(atlasUI.find)) + .5; g.strokeStyle = C.find; g.setLineDash([6, 4]); g.lineWidth = 1;
      g.beginPath(); g.moveTo(P.l, y); g.lineTo(w - P.r, y); g.stroke(); g.setLineDash([]);
    }
    g.restore();
    const name = b.name.split(' (')[0] + (atlasUI.fview[b.name] ? ' · zoomed' : '');
    g.font = '600 11px -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif'; g.textAlign = 'left';
    const tw = g.measureText(name).width; g.fillStyle = 'rgba(18,26,35,.86)'; g.fillRect(P.l + 1, r.y0 + 1, tw + 12, 17);
    g.fillStyle = C.label; g.fillText(name, P.l + 6, r.y0 + 10); g.font = '10px ui-monospace,monospace';
  }
  if (!rows.length) { g.fillStyle = C.text; g.textAlign = 'center'; g.fillText('All bands hidden', w / 2, h / 2); }
  // crosshair (HUD)
  const cur = atlasUI.cursor;
  if (cur && cur.x >= P.l && cur.x <= w - P.r) {
    g.strokeStyle = C.cursor; g.lineWidth = 1; g.setLineDash([3, 3]);
    g.beginPath(); g.moveTo(Math.round(cur.x) + .5, P.t); g.lineTo(Math.round(cur.x) + .5, h - P.b); g.stroke();
    if (cur.row) { const y = Math.round(cur.y) + .5; g.beginPath(); g.moveTo(P.l, y); g.lineTo(w - P.r, y); g.stroke(); }
    g.setLineDash([]);
  }
  // box zoom
  const dr = atlasUI.drag;
  if (dr?.moved) {
    g.fillStyle = 'rgba(118,202,219,.14)'; g.strokeStyle = C.select; g.lineWidth = 1;
    const tall = dr.row && Math.abs(dr.y1 - dr.y0) > 12, y0 = tall ? Math.min(dr.y0, dr.y1) : P.t, y1 = tall ? Math.max(dr.y0, dr.y1) : h - P.b;
    g.fillRect(Math.min(dr.x0, dr.x1), y0, Math.abs(dr.x1 - dr.x0), y1 - y0); g.strokeRect(Math.min(dr.x0, dr.x1) + .5, y0 + .5, Math.abs(dr.x1 - dr.x0), y1 - y0);
  }
  atlasUI.hits = hits;
  atlasUI.rows = rows;
}

function atlasHit(x, y) {
  let best = null, bd = 9;
  for (const h of atlasUI.hits) {
    const dist = h.seg ? atlasMath.segmentDistance(x, y, ...h.seg)
      : Math.hypot(x < h.x0 ? h.x0 - x : x > h.x1 ? x - h.x1 : 0, y < h.y0 ? h.y0 - y : y > h.y1 ? y - h.y1 : 0);
    const bias = h.kind === 'point' ? -1.5 : h.kind === 'track' ? -.5 : h.kind === 'line' ? 1.5 : 0;  // marks win over areas
    if (dist + bias < bd) { bd = dist + bias; best = h; }
  }
  return best;
}

function atlasDescribe(h) {
  if (!h) return null;
  const x = h.ref, part = atlasPartAt(x.t ?? x.t0), mhz = f => finite(f) ? `${(f / 1e6).toFixed(5)} MHz` : '—';
  const rows = [];
  if (h.kind === 'point') {
    rows.push(['Satellite', `${x.name} · ${x.norad}`], ['Time', `${atlasMath.utc(x.t)} UTC`], ['Frequency', mhz(x.f_hz)],
      ['Azimuth / elevation', `${format(x.az, 0)}° / ${format(x.el, 0)}°`], ['Slant range', `${format(x.range_km, 0)} km`],
      ['Level over floor', `${format(x.level_db, 1)} dB`]);
    rows.push(['Evidence', x.doubtful ? 'attribution rejected by the locator' : x.weak ? 'weak peak along the fitted curve' : 'detection']);
    return {title: 'Satellite detection', rows, part};
  }
  if (h.kind === 'track') {
    rows.push(['Kind', x.kind], ['Time', `${atlasMath.utc(x.t0)}–${atlasMath.utc(x.t1)} UTC`], ['Frequency', `${mhz(x.f0)} → ${mhz(x.f1)}`],
      ['Shift', finite(x.f1 - x.f0) ? `${format((x.f1 - x.f0) / 1e3, 2)} kHz` : '—']);
    if (x.name) rows.push(['Attribution', `${x.name}${x.cls === 'orbit' ? ' (orbit shape)' : ''}`]);
    if (x.verdict) rows.push(['Locator', x.verdict]);
    if (x.locator) rows.push(['Locator', x.locator]);
    return {title: x.cls === 'unknown' ? 'Unattributed track' : x.cls === 'common' ? 'Receiver common-mode drift' : 'Attributed track', rows, part};
  }
  if (h.kind === 'event') {
    rows.push(['Time', `${atlasMath.utc(x.t0)}–${atlasMath.utc(x.t1)} UTC`], ['Frequency', mhz(x.f_hz)], ['Width', `${format((x.width_hz || 0) / 1e3, 1)} kHz`],
      ['Peak', `${format(x.peak_db, 1)} dB`]);
    if (x.name) rows.push(['Attribution', x.name]);
    if (x.wideband) rows.push(['Context', 'inside a wideband transient']);
    return {title: 'Event', rows, part};
  }
  rows.push(['Frequency', mhz(x.f_hz)], ['Excess', `${format(x.excess_db, 1)} dB over the floor`]);
  return {title: 'Persistent line', rows, part: part || atlasUI.data.parts.find(q => q.n === x.part)};
}

// ----------------------------------------------------------------------------------------------- overview and sky
function atlasDrawOverview() {
  const c = atlasCanvas('atlas-overview'); if (!c) return;
  const {g, w, h} = c, d = atlasUI.data, C = ATLAS_COLORS, P = ATLAS_PAD;
  const X = t => P.l + (t - d.t0) / Math.max(d.t1 - d.t0, 1) * (w - P.l - P.r);
  g.fillStyle = C.bg; g.fillRect(0, 0, w, h);
  for (const p of d.parts) { g.fillStyle = p.n % 2 ? 'rgba(255,255,255,.04)' : 'rgba(118,202,219,.08)'; g.fillRect(X(p.t0), 0, X(p.t1) - X(p.t0), h); }
  const bins = new Float32Array(Math.max(1, Math.floor(w - P.l - P.r))), max = {v: 1};
  for (const p of d.points) if (!p.doubtful && !p.weak) { const i = Math.floor(X(p.t) - P.l); if (i >= 0 && i < bins.length) max.v = Math.max(max.v, ++bins[i]); }
  g.fillStyle = C.detection;
  for (let i = 0; i < bins.length; i++) if (bins[i]) { const bh = 4 + (h - 10) * Math.sqrt(bins[i] / max.v); g.fillRect(P.l + i, h - bh - 2, 1, bh); }
  for (const t of d.tracks) { g.fillStyle = ATLAS_VERDICTS[t.verdict] || ATLAS_COLORS[t.cls] || C.unknown; g.fillRect(X(t.t0), 3, Math.max(1, X(t.t1) - X(t.t0)), 3); }
  if (atlasUI.satellite != null) {
    const s = d.sats.find(x => x.norad === atlasUI.satellite);
    g.fillStyle = C.select; for (const [a, b] of s?.passes || []) g.fillRect(X(a) - 1, 8, Math.max(2, X(b) - X(a) + 2), 4);
  }
  const [a, b] = atlasUI.view, xa = X(a), xb = X(b);
  g.fillStyle = 'rgba(18,26,35,.55)'; g.fillRect(P.l, 0, xa - P.l, h); g.fillRect(xb, 0, w - P.r - xb, h);
  g.strokeStyle = C.select; g.lineWidth = 1.5; g.strokeRect(xa + .5, .75, Math.max(2, xb - xa - 1), h - 1.5);
  g.fillStyle = C.text; g.font = '10px ui-monospace,monospace'; g.textAlign = 'right'; g.textBaseline = 'middle';
  g.fillText('RUN', P.l - 6, h / 2);
  atlasUI.overviewX = X;
}

function atlasDrawSky() {
  const c = atlasCanvas('atlas-sky'); if (!c) return;
  const {g, w, h} = c, d = atlasUI.data, C = ATLAS_COLORS, cx = w / 2, cy = h / 2, R = Math.min(w, h) / 2 - 18;
  const P = (az, el) => { const r = (90 - Math.max(el, 0)) / 90 * R, a = az * Math.PI / 180; return [cx + r * Math.sin(a), cy - r * Math.cos(a)]; };
  const [v0, v1] = atlasUI.view, cursor = atlasUI.cursor?.t, sat = atlasUI.satellite;
  g.fillStyle = C.bg; g.fillRect(0, 0, w, h);
  g.strokeStyle = C.frame; g.lineWidth = 1;
  for (const e of [0, 30, 60]) { g.beginPath(); g.arc(cx, cy, R * (90 - e) / 90, 0, Math.PI * 2); g.stroke(); }
  g.beginPath(); g.moveTo(cx - R, cy); g.lineTo(cx + R, cy); g.moveTo(cx, cy - R); g.lineTo(cx, cy + R); g.stroke();
  g.fillStyle = C.label; g.font = '11px ui-monospace,monospace'; g.textAlign = 'center'; g.textBaseline = 'middle';
  for (const [s, a] of [['N', 0], ['E', 90], ['S', 180], ['W', 270]]) { const [x, y] = P(a, -9); g.fillText(s, x, y); }
  if (d.mask.some(finite)) {
    g.strokeStyle = C.mask; g.setLineDash([4, 3]); g.beginPath(); let pen = false;
    d.mask.forEach((m, i) => { if (!finite(m)) { pen = false; return; } const [x, y] = P(i * 5 + 2.5, m); pen ? g.lineTo(x, y) : g.moveTo(x, y); pen = true; });
    if (finite(d.mask[0]) && finite(d.mask.at(-1))) g.lineTo(...P(2.5, d.mask[0]));  // join across north only; gaps stay gaps
    g.stroke(); g.setLineDash([]);
  }
  let shown = 0;
  const passes = d.passes.filter(p => p.t1 >= v0 && p.t0 <= v1 && (p.heard || atlasUI.layers.allPasses || p.norad === sat));
  for (const p of passes.sort((a, b) => (a.norad === sat) - (b.norad === sat) || a.heard - b.heard)) {
    shown++;
    const mine = p.norad === sat;
    g.strokeStyle = mine ? C.select : p.heard ? 'rgba(143,209,106,.55)' : 'rgba(139,155,173,.22)'; g.lineWidth = mine ? 2.4 : p.heard ? 1.4 : 1;
    g.beginPath(); let pen = false;
    for (let i = 0; i < p.az.length; i++) {
      const t = p.t0 + i * p.step; if (t < v0 - p.step || t > v1 + p.step) { pen = false; continue; }
      const [x, y] = P(p.az[i], p.el[i]); pen ? g.lineTo(x, y) : g.moveTo(x, y); pen = true;
    }
    g.stroke();
  }
  for (const p of d.points) {
    if (p.t < v0 || p.t > v1 || p.doubtful || !finite(p.az) || !finite(p.el)) continue;
    const [x, y] = P(p.az, p.el); g.fillStyle = p.norad === sat ? C.select : p.weak ? C.weak : C.detection;
    g.beginPath(); g.arc(x, y, 2.3, 0, Math.PI * 2); g.fill();
  }
  // cursor time: where every satellite in view was at that instant
  if (finite(cursor)) {
    let labels = 0;
    for (const p of passes) {
      const s = atlasMath.at(p, cursor); if (!s || s.el < 0) continue;
      const [x, y] = P(s.az, s.el), mine = p.norad === sat;
      g.strokeStyle = mine ? C.select : p.heard ? C.detection : C.text; g.lineWidth = 1.6;
      g.beginPath(); g.arc(x, y, mine ? 6 : 4.5, 0, Math.PI * 2); g.stroke();
      if (mine && globalThis.SatModel?.data) SatModel.stamp(g, SatModel.classify(p.norad, p.name), x, y - 15, 11);
      if ((p.heard || mine) && labels++ < 8) { g.fillStyle = C.label; g.textAlign = 'left'; g.font = '10px ui-monospace,monospace'; g.fillText(String(p.name || p.norad).slice(0, 16), x + 8, y - 7); }
    }
    g.fillStyle = C.label; g.textAlign = 'left'; g.font = '11px ui-monospace,monospace'; g.fillText(`${atlasMath.utc(cursor)} UTC`, 8, 12);
  }
  put('atlas-sky-note', `${atlasMath.utc(v0, false)}–${atlasMath.utc(v1, false)} UTC · ${shown} pass${shown === 1 ? '' : 'es'} · rings at the cursor time · amber: elevation mask`);
}

// ----------------------------------------------------------------------------------------------- HUD readout
function atlasReadout() {
  const box = $('atlas-readout'), focus = atlasUI.pinned || atlasUI.hover, d = atlasUI.data;
  const rows = [], title = $('atlas-readout-title');
  const sat = atlasUI.satellite != null ? d.sats.find(s => s.norad === atlasUI.satellite) : null;
  const info = atlasDescribe(focus);
  if (info) {
    title.textContent = info.title + (atlasUI.pinned ? ' · pinned' : '');
    rows.push(...info.rows);
    if (info.part) rows.push(['Partition', `P${info.part.n} · ${info.part.gain}`]);
  } else if (sat) {
    title.textContent = `${sat.name} · ${sat.norad}`;
    rows.push(['Detections', String(sat.n)], ['Passes heard', String(sat.passes.length)],
      ['First / last', `${atlasMath.utc(sat.passes[0][0], false)} / ${atlasMath.utc(sat.passes[sat.passes.length - 1][1], false)} UTC`],
      ['Highest detection', `${Math.round(sat.maxEl)}°`]);
    if (atlasUI.passIndex >= 0) rows.push(['Showing pass', `${atlasUI.passIndex + 1} of ${sat.passes.length} (N / P to step)`]);
  } else {
    title.textContent = 'Readout';
    rows.push(['Hover', 'a mark for its details'], ['Click', 'to pin it; Esc clears'], ['Satellites', 'pick one below to step through its passes']);
  }
  box.replaceChildren(...rows.map(([k, v]) => { const div = document.createElement('div'), dt = document.createElement('dt'), dd = document.createElement('dd'); dt.textContent = k; dd.textContent = v; div.append(dt, dd); return div; }));
  $('atlas-pass-prev').disabled = $('atlas-pass-next').disabled = !sat || sat.passes.length < 1;
}

function atlasCursorHud() {
  const hud = $('atlas-cursor'), cur = atlasUI.cursor;
  if (!cur || !atlasUI.data) { hud.hidden = true; return; }
  const part = atlasPartAt(cur.t), parts = [`${atlasMath.utc(cur.t)} UTC`];
  if (part) parts.push(`P${part.n} · ${part.gain}`);
  if (cur.row) parts.push(`${cur.row.band.name.split(' (')[0]} · ${(cur.f / 1e6).toFixed(cur.row.hi - cur.row.lo < 2e6 ? 5 : 4)} MHz`);
  const [a, b] = atlasUI.view;
  parts.push(`window ${atlasMath.span(b - a)}`);
  hud.textContent = parts.join('  ·  ');
  hud.hidden = false;
  const tip = $('atlas-tip'), info = atlasDescribe(atlasUI.hover);
  if (info && !atlasUI.drag?.moved) {
    tip.replaceChildren();
    const strong = document.createElement('strong'); strong.textContent = info.title; tip.append(strong);
    for (const [k, v] of info.rows.slice(0, 5)) { const line = document.createElement('span'); line.textContent = `${k}: ${v}`; tip.append(line); }
    const stage = $('atlas-timeline').getBoundingClientRect();
    tip.style.left = `${Math.min(cur.x + 14, stage.width - 260)}px`; tip.style.top = `${Math.min(cur.y + 14, stage.height - 110)}px`;
    tip.hidden = false;
  } else tip.hidden = true;
}

// ----------------------------------------------------------------------------------------------- actions
function atlasSetView(view) {
  const d = atlasUI.data; if (!d) return;
  atlasUI.view = atlasMath.clamp(view, d.t0, d.t1, Math.min(20, d.t1 - d.t0));
  atlasDirty();
}

function atlasSelectSatellite(norad, step = false) {
  const d = atlasUI.data, sat = d?.sats.find(s => s.norad === norad);
  if (!sat) return;
  if (atlasUI.satellite !== norad) { atlasUI.satellite = norad; atlasUI.passIndex = -1; }
  atlasUI.pinned = null;
  if (step) atlasStepPass(1);
  atlasSatellites(); atlasDirty();
}

function atlasStepPass(direction) {
  const d = atlasUI.data, sat = d?.sats.find(s => s.norad === atlasUI.satellite);
  if (!sat?.passes.length) return;
  if (atlasUI.passIndex < 0 && direction < 0) atlasUI.passIndex = 0;  // stepping back from none lands on the last pass
  atlasUI.passIndex = ((atlasUI.passIndex + direction) % sat.passes.length + sat.passes.length) % sat.passes.length;
  const [a, b] = sat.passes[atlasUI.passIndex], pad = Math.max(240, (b - a) * .35);
  atlasSetView([a - pad, b + pad]);
}

function atlasFind(text) {
  const d = atlasUI.data; if (!d) return;
  const q = String(text).trim(); atlasUI.find = null;
  if (!q) return atlasDirty();
  const f = atlasMath.frequency(q);
  if (f != null && d.bands.some(b => f >= b.lo_hz && f <= b.hi_hz)) {
    atlasUI.find = f;
    const band = d.bands.find(b => f >= b.lo_hz && f <= b.hi_hz); atlasUI.hidden.delete(band.name);
    atlasChips(d); atlasResize(); return;
  }
  const needle = q.toLowerCase(), sat = d.sats.find(s => s.name.toLowerCase() === needle || String(s.norad) === q)
    || d.sats.find(s => s.name.toLowerCase().includes(needle));
  if (sat) atlasSelectSatellite(sat.norad, true);
  else notify(`Nothing in this run matches “${q.slice(0, 40)}”.`);
}

function atlasPointer(event) {
  const canvas = $('atlas-timeline'), r = canvas.getBoundingClientRect(), x = event.clientX - r.left, y = event.clientY - r.top;
  const {T} = atlasX(r.width), row = (atlasUI.rows || []).find(q => y >= q.y0 && y <= q.y1) || null;
  return {x, y, t: T(x), row, f: row ? row.F(y) : null};
}

function atlasBindTimeline() {
  const canvas = $('atlas-timeline');
  canvas.addEventListener('pointerdown', event => {
    if (!atlasUI.data || event.button !== 0) return;
    const p = atlasPointer(event); canvas.setPointerCapture(event.pointerId); canvas.focus({preventScroll: true});
    atlasUI.drag = {x0: p.x, y0: p.y, x1: p.x, y1: p.y, row: p.row, moved: false};
  });
  canvas.addEventListener('pointermove', event => {
    if (!atlasUI.data) return;
    const p = atlasPointer(event); atlasUI.cursor = p;
    const dr = atlasUI.drag;
    if (dr) { dr.x1 = p.x; dr.y1 = p.y; dr.moved = dr.moved || Math.abs(p.x - dr.x0) > 5 || Math.abs(p.y - dr.y0) > 5; }
    atlasUI.hover = dr?.moved ? null : atlasHit(p.x, p.y);
    canvas.style.cursor = atlasUI.hover ? 'pointer' : 'crosshair';
    atlasCursorHud(); atlasDirty();
  });
  canvas.addEventListener('pointerup', event => {
    const dr = atlasUI.drag; atlasUI.drag = null; if (!dr || !atlasUI.data) return;
    const {T} = atlasX(canvas.getBoundingClientRect().width);
    if (dr.moved && Math.abs(dr.x1 - dr.x0) > 5) {
      atlasSetView([T(Math.min(dr.x0, dr.x1)), T(Math.max(dr.x0, dr.x1))]);
      if (dr.row && Math.abs(dr.y1 - dr.y0) > 12) {
        const f = [dr.row.F(Math.max(dr.y0, dr.y1)), dr.row.F(Math.min(dr.y0, dr.y1))];
        if (f[1] - f[0] > 2e3) atlasUI.fview[dr.row.band.name] = f;
      }
    } else if (!dr.moved) {
      const hit = atlasHit(dr.x0, dr.y0);
      atlasUI.pinned = hit;
      if (hit?.kind === 'point' && !hit.ref.doubtful) { atlasUI.satellite = hit.ref.norad; atlasUI.passIndex = -1; atlasSatellites(); }
      else if (!hit) { atlasUI.satellite = null; atlasSatellites(); }
    }
    atlasDirty(); atlasCursorHud();
  });
  canvas.addEventListener('pointerleave', () => { atlasUI.cursor = null; atlasUI.hover = null; $('atlas-cursor').hidden = true; $('atlas-tip').hidden = true; atlasDirty(); });
  canvas.addEventListener('pointercancel', () => { atlasUI.drag = null; atlasDirty(); });
  canvas.addEventListener('dblclick', () => { if (!atlasUI.data) return; atlasUI.fview = {}; atlasSetView([atlasUI.data.t0, atlasUI.data.t1]); });
  canvas.addEventListener('wheel', event => {
    if (!atlasUI.data) return;
    const p = atlasPointer(event), [a, b] = atlasUI.view;
    if (event.ctrlKey || event.metaKey) {
      event.preventDefault();
      atlasUI.view = atlasMath.zoom(atlasUI.view, Math.exp(event.deltaY * .0025), p.t, atlasUI.data.t0, atlasUI.data.t1); atlasDirty();
    } else if (event.shiftKey || Math.abs(event.deltaX) > Math.abs(event.deltaY)) {
      event.preventDefault();
      const delta = (event.shiftKey ? event.deltaY || event.deltaX : event.deltaX) / canvas.getBoundingClientRect().width * (b - a);
      atlasSetView([a + delta, b + delta]);
    }
  }, {passive: false});
  canvas.addEventListener('keydown', event => {
    if (!atlasUI.data) return;
    const [a, b] = atlasUI.view, w = b - a, at = atlasUI.cursor?.t, d = atlasUI.data;
    const keys = {
      ArrowLeft: () => atlasSetView([a - w * (event.shiftKey ? .5 : .2), b - w * (event.shiftKey ? .5 : .2)]),
      ArrowRight: () => atlasSetView([a + w * (event.shiftKey ? .5 : .2), b + w * (event.shiftKey ? .5 : .2)]),
      '+': () => { atlasUI.view = atlasMath.zoom(atlasUI.view, .5, at, d.t0, d.t1); atlasDirty(); },
      '=': () => { atlasUI.view = atlasMath.zoom(atlasUI.view, .5, at, d.t0, d.t1); atlasDirty(); },
      '-': () => { atlasUI.view = atlasMath.zoom(atlasUI.view, 2, at, d.t0, d.t1); atlasDirty(); },
      '0': () => { atlasUI.fview = {}; atlasSetView([d.t0, d.t1]); }, Home: () => { atlasUI.fview = {}; atlasSetView([d.t0, d.t1]); },
      n: () => atlasStepPass(1), N: () => atlasStepPass(1), p: () => atlasStepPass(-1), P: () => atlasStepPass(-1),
      Escape: () => { atlasUI.pinned = null; atlasUI.satellite = null; atlasUI.passIndex = -1; atlasSatellites(); atlasDirty(); }
    };
    if (keys[event.key] && !event.metaKey && !event.ctrlKey && !event.altKey) { event.preventDefault(); keys[event.key](); }
  });
  const overview = $('atlas-overview');
  const move = event => {
    if (!atlasUI.data || !atlasUI.overviewX) return;
    const r = overview.getBoundingClientRect(), d = atlasUI.data, P = ATLAS_PAD;
    const t = d.t0 + (event.clientX - r.left - P.l) / (r.width - P.l - P.r) * (d.t1 - d.t0), [a, b] = atlasUI.view;
    const grab = atlasUI.odrag ?? (t >= a && t <= b ? t - a : (b - a) / 2);
    atlasUI.odrag = grab; atlasSetView([t - grab, t - grab + (b - a)]);
  };
  overview.addEventListener('pointerdown', event => { if (event.button !== 0) return; overview.setPointerCapture(event.pointerId); atlasUI.odrag = null; move(event); });
  overview.addEventListener('pointermove', event => { if (atlasUI.odrag != null) move(event); });
  for (const end of ['pointerup', 'pointercancel']) overview.addEventListener(end, () => { atlasUI.odrag = null; });
}

function atlasSavePrefs() {
  try { localStorage.setItem('soapyAtlasView', JSON.stringify({layers: atlasUI.layers})); }
  catch { /* view preferences are optional */ }
}

function atlasLoadPrefs() {
  try {
    const saved = JSON.parse(localStorage.getItem('soapyAtlasView') || 'null');
    for (const [key] of ATLAS_LAYERS) if (typeof saved?.layers?.[key] === 'boolean') atlasUI.layers[key] = saved.layers[key];
  } catch { /* invalid or blocked storage */ }
}

function atlasOpen(id) {
  if (id && id !== model.selected && typeof selectSession === 'function') { model.awaiting = null; selectSession(id); renderSessions(); refresh(); }
  if (typeof setConsoleView === 'function') setConsoleView('atlas');
  else $('atlas-panel').scrollIntoView({behavior: 'smooth', block: 'start'});
  setTimeout(() => $('atlas-timeline').focus({preventScroll: true}), 400);
}

if (typeof document !== 'undefined' && $('atlas-panel')) {
  atlasLoadPrefs();
  atlasBindTimeline();
  $('atlas-reset').onclick = () => { atlasUI.pinned = null; atlasUI.fview = {}; atlasUI.find = null; $('atlas-find').value = ''; if (atlasUI.data) atlasSetView([atlasUI.data.t0, atlasUI.data.t1]); };
  $('atlas-generate').onclick = () => $('generate-report').click();
  $('atlas-pass-prev').onclick = () => atlasStepPass(-1);
  $('atlas-pass-next').onclick = () => atlasStepPass(1);
  $('atlas-find-form').onsubmit = event => { event.preventDefault(); atlasFind($('atlas-find').value); };
  $('atlas-find').addEventListener('search', () => { if (!$('atlas-find').value) atlasFind(''); });
  $('atlas-nav').onclick = () => atlasOpen(null);
  $('open-atlas').onclick = () => atlasOpen(null);
  new ResizeObserver(atlasDirty).observe($('atlas-timeline'));
  new ResizeObserver(atlasDirty).observe($('atlas-sky'));
  atlasEmpty('NO SESSION', 'Select a session to see its whole run on one clock.');
}
