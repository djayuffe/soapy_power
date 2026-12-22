/* GeoQFH V18 observatory, integrated into soapy_power.
   Differences from the standalone file: every remote source goes through bridge.js (the receiver host),
   the observer and the published elevation mask are soapy_power's (sessions/qth.json), terrain rasters are
   downloaded and cached by the host (python -m soapypower.terrain), and no address or position is built in. */
'use strict';
/* ===== core: constants, math, state, persistence, event bus ===== */
const D = Math.PI / 180, C = 299792458, KB = 1.380649e-23, TWO_PI = 2 * Math.PI;
const WGS_A = 6378137, WGS_B = 6356752.314245, R_E = 6371000, OMEGA_E = 7.292115e-5;
const $ = id => document.getElementById(id);
const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
const db = x => 10 * Math.log10(Math.max(1e-30, x));
const lin = x => 10 ** (x / 10);
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const mod = (a, n) => ((a % n) + n) % n;
const fin = Number.isFinite;
const fx = (x, n = 1) => fin(x) ? x.toFixed(n) : '—';
const dirENU = (az, el) => [Math.sin(az) * Math.cos(el), Math.cos(az) * Math.cos(el), Math.sin(el)];
const COMPASS = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW'];
const compass = deg => COMPASS[Math.round(mod(deg, 360) / 22.5) % 16];
const isoS = ms => fin(ms) ? new Date(ms).toISOString().slice(0, 19).replace('T', ' ') : '—';
const hms = ms => fin(ms) ? new Date(ms).toISOString().slice(11, 19) : '—';
const dur = s => { if (!fin(s)) return '—'; s = Math.round(Math.abs(s)); const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, x = s % 60; return h ? `${h}h ${String(m).padStart(2, '0')}m` : `${m}m ${String(x).padStart(2, '0')}s`; };
const sleep = () => new Promise(r => setTimeout(r, 0));
/* insert gaps where an azimuth trace (items with .az in radians) crosses north */
const unwrapAz = l => l.flatMap((s, i) => s && l[i - 1] && Math.abs(s.az - l[i - 1].az) > Math.PI ? [null, s] : [s]);

const DEFAULTS = {
  obs: { address: '', lat: null, lon: null, altMode: 'auto', alt: 30, agl: 6, datum: 0 },
  time: { hours: 24, step: 20, speed: 60 },
  mask: { minEl: 0, source: 'soapy', sectors: [5, 10, 20, 45, 65, 45, 20, 10], domExclude: 15, refraction: 1 },
  rf: { freq: 435, band: '435,430,440', lo: 430, hi: 440, filter: 'all', perSat: false, eirp: 30, nf: 3, bw: 12500, cable: 2, thr: 6 },
  noise: { taMode: 'sky', ta: 200, ground: 290, air: 270, atmos: 0.05, iono: 0, rfi: 0, tec: 10, mag: 40 },
  pol: { hand: 'RHCP', tx: 'unknown', angle: 0, ar: 1 },
  ant: { source: 'analytic', kappa: 2, beta: 2, heading: 0, tilt: 0, hole: 0, width: 15, eta: 85 },
  tle: { group: 'band' }
};
const clone = o => JSON.parse(JSON.stringify(o));
const STORE_KEY = 'soapy_power.geoqfh.v2';
const Store = {
  get(k) { try { return JSON.parse(localStorage.getItem(STORE_KEY + '.' + k)); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(STORE_KEY + '.' + k, JSON.stringify(v)); } catch { /* storage unavailable or full */ } },
  del(k) { try { localStorage.removeItem(STORE_KEY + '.' + k); } catch { } }
};
function mergeSettings(base, over) {
  const out = clone(base);
  if (!over || typeof over !== 'object') return out;
  for (const g in out) for (const k in out[g]) {
    const v = over[g]?.[k];
    if (v === undefined) continue;
    const d = out[g][k];
    if (d === null ? (v === null || fin(v)) : Array.isArray(d) ? (Array.isArray(v) && v.length === d.length && v.every(fin)) : typeof v === typeof d) out[g][k] = v;
  }
  return out;
}
const S = mergeSettings(DEFAULTS, Store.get('settings'));

const App = {
  sats: [], rejected: [], catalogInfo: 'none', transmitters: new Map(), txInfo: '',
  t: Date.now(), t0: Date.now() - 600000, mode: 'live', selected: null, selPass: null,
  passes: [], samples: [], computing: false, computed: null, now: [],
  terrain: { rasters: [], site: null, horizon: null, status: 'Terrain not loaded', busy: false },
  grid: null, pattern: null
};

const Bus = {
  h: {},
  on(e, f) { (this.h[e] ||= []).push(f); },
  emit(e, a) { for (const f of this.h[e] || []) { try { f(a); } catch (err) { console.error(e, err); toast(err.message, 'critical'); } } }
};
function toast(msg, kind = 'info') {
  const box = $('toasts'); if (!box) return;
  const icon = { info: 'ℹ', good: '✓', warning: '⚠', critical: '✕' }[kind] || 'ℹ';
  if ([...box.children].some(c => c.dataset.msg === msg)) return;
  const el = document.createElement('div'); el.className = 'toast ' + kind; el.dataset.msg = msg;
  el.textContent = icon + '  ' + msg; el.onclick = () => el.remove(); box.append(el);
  while (box.children.length > 4) box.firstChild.remove();
  setTimeout(() => el.remove(), kind === 'critical' ? 12000 : 6000);
}
function saveSettings() { Store.set('settings', S); }
function download(name, text, type = 'text/csv') {
  const url = URL.createObjectURL(new Blob([text], { type })), a = document.createElement('a');
  a.href = url; a.download = name; document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}
const csvCell = v => { let s = v === null || v === undefined ? '' : String(v); if (typeof v === 'string' && /^[=+\-@]/.test(s)) s = "'" + s; return /[",\n]/.test(s) ? '"' + s.replaceAll('"', '""') + '"' : s; };
const toCSV = rows => rows.map(r => r.map(csvCell).join(',')).join('\n') + '\n';

/* ===== catalogue: TLE / 3LE / OMM-JSON parsing, remote sources, transmitters ===== */
const cleanName = s => String(s ?? '').replace(/[<>\u0000-\u001f]/g, ' ').replace(/^0 /, '').trim().slice(0, 40);
const normId = id => {
  // TLE lines write numbers from 100000 up as Alpha-5 (A1750 = 101750; I and O are not used)
  const s = String(id).trim(), a5 = /^([A-HJ-NP-Z])(\d{4})$/.exec(s);
  return a5 ? String((10 + 'ABCDEFGHJKLMNPQRSTUVWXYZ'.indexOf(a5[1])) * 10000 + Number(a5[2])) : s.replace(/^0+(?=.)/, '');
};
function tleChecksum(line) { let s = 0; for (let i = 0; i < 68; i++) { const c = line.charCodeAt(i); if (c >= 48 && c <= 57) s += c - 48; else if (c === 45) s++; } return s % 10; }
function makeSat(name, rec) {
  const epoch = (rec.jdsatepoch + (rec.jdsatepochF || 0) - 2440587.5) * 86400000;
  const id = normId(rec.satnum);
  const periodMin = TWO_PI / rec.no;
  return { id, name: cleanName(name) || id, rec, epoch, incl: rec.inclo / D, ecc: rec.ecco, periodMin };
}
function parseCatalog(text) {
  const out = new Map(), rejected = [];
  const add = s => { const old = out.get(s.id); if (!old || s.epoch > old.epoch) out.set(s.id, s); };
  const trimmed = text.trim();
  if (!trimmed) return { sats: [], rejected };
  if (trimmed[0] === '[' || trimmed[0] === '{') {
    let j = JSON.parse(trimmed); if (!Array.isArray(j)) j = [j];
    for (const o of j) {
      try {
        const need = ['NORAD_CAT_ID', 'EPOCH', 'MEAN_MOTION', 'ECCENTRICITY', 'INCLINATION', 'RA_OF_ASC_NODE', 'ARG_OF_PERICENTER', 'MEAN_ANOMALY'];
        if (need.some(k => o[k] === undefined || o[k] === null || o[k] === '')) throw Error('missing OMM fields');
        const rec = satellite.json2satrec({ BSTAR: 0, MEAN_MOTION_DOT: 0, MEAN_MOTION_DDOT: 0, ...o });
        if (rec.error || !fin(rec.no) || !(rec.no > 0) || !fin(rec.jdsatepoch)) throw Error('SGP4 initialisation failed');
        add(makeSat(o.OBJECT_NAME, rec));
      } catch (e) { rejected.push((o.OBJECT_NAME || o.NORAD_CAT_ID || 'object') + ': ' + e.message); }
    }
  } else {
    const l = trimmed.split(/\r?\n/).map(x => x.trim()).filter(Boolean);
    for (let i = 0; i < l.length; i++) {
      if (!l[i].startsWith('1 ')) continue;
      const a = l[i], b = l[i + 1] || '', label = i && !/^[12] /.test(l[i - 1]) ? l[i - 1] : a.slice(2, 7);
      if (!b.startsWith('2 ') || a.slice(2, 7) !== b.slice(2, 7)) { rejected.push(label + ': line 2 missing or catalogue number mismatch'); continue; }
      if (a.length < 69 || b.length < 69) { rejected.push(label + ': short TLE line'); i++; continue; }
      if (tleChecksum(a) !== +a[68] || tleChecksum(b) !== +b[68]) { rejected.push(label + ': checksum failed'); i++; continue; }
      const rec = satellite.twoline2satrec(a, b);
      if (rec.error || !fin(rec.no) || !(rec.no > 0)) rejected.push(label + ': SGP4 initialisation failed');
      else add(makeSat(label, rec));
      i++;
    }
  }
  return { sats: [...out.values()], rejected };
}
function setCatalog(text, source) {
  const { sats, rejected } = parseCatalog(text);
  if (!sats.length) throw Error('No valid orbital elements found' + (rejected.length ? ' (' + rejected[0] + ')' : ''));
  App.sats = sats.sort((a, b) => a.name.localeCompare(b.name)); App.rejected = rejected; App.catalogInfo = source;
  $('tle').value = text; Store.set('tle', { text, source, at: Date.now(),...(Store.get('tle')?.text===text?{satellite_metadata:Store.get('tle').satellite_metadata,metadata_sources:Store.get('tle').metadata_sources}:{}) });
  if (!App.sats.some(s => s.id === App.selected)) { App.selected = null; App.selPass = null; }
  if (rejected.length) toast(`${rejected.length} element set(s) rejected — see Setup`, 'warning');
  Bus.emit('catalog'); invalidate();
}
async function fetchTimeout(url, ms = 30000) {
  const r = await fetch(url, { signal: AbortSignal.timeout(ms) });
  if (!r.ok) throw Error('HTTP ' + r.status);
  return r;
}
async function fetchElements(force = false) {
  /* elements and downlinks from soapy_power's SatNOGS cache; a pasted or opened set is never replaced silently */
  const group = S.tle.group, cached = Store.get('tle');
  const source = 'soapy_power SatNOGS cache · ' + group;
  if (!force && cached?.source?.startsWith(source) && Date.now() - cached.at < 600000 && cached.satellite_metadata) {setCatalog(cached.text,cached.source);App.satelliteMetadata=cached.satellite_metadata;App.metadataSources=cached.metadata_sources||[];return;}
  try {
    const c = await Soapy.catalog(group, S.rf.lo, S.rf.hi);
    if (!c.elements) throw Error(group === 'band' ? `no cached satellite has a downlink in ${S.rf.lo}–${S.rf.hi} MHz` : 'the cache has no satellites for scope “' + group + '”');
    const label = source + (c.fetched_utc ? ' (fetched ' + isoS(Date.parse(c.fetched_utc)) + ' UTC)' : '');
    setCatalog(c.elements, label); App.satelliteMetadata=c.satellite_metadata||{};App.metadataSources=c.metadata_sources||[]; Store.set('tle', { text: c.elements, source: label, at: Date.now(),satellite_metadata:App.satelliteMetadata,metadata_sources:App.metadataSources });
    const m = new Map(); for (const [id, lo, hi, text] of c.transmitters) addTx(m, id, lo, hi, cleanName(text));
    if (m.size) setTransmitters(m, 'SatNOGS (soapy_power cache)');
    toast(`${App.sats.length} satellites from the soapy_power SatNOGS cache`, 'good');
  } catch (e) {
    if (cached?.text) { setCatalog(cached.text, cached.source + ' (stored ' + isoS(cached.at) + ')'); toast('Catalogue not updated: ' + e.message + '. The previous elements stay loaded.', 'warning'); }
    else throw Error('Satellite catalogue unavailable (' + e.message + '). Update all sources in soapy_power, or paste TLE / OMM JSON in Setup.');
  }
}
async function geocode() {
  /* Kartverket address register through the host; the chosen point becomes soapy_power's observer */
  const q = S.obs.address.trim(); if (!q) throw Error('Enter an address');
  const a = (await Soapy.geocode(q)).candidates;
  if (!a.length) throw Error('Address not found: ' + q);
  if (a.length > 1 && !a.every(x => x.text === a[0].text && x.municipality_number === a[0].municipality_number)) throw Error(`Address is ambiguous (${a.length} hits, e.g. ${a.slice(0, 3).map(x => x.text + ' ' + x.municipality).join('; ')}). Add municipality or enter coordinates.`);
  await moveObserver(a[0].lat_deg, a[0].lon_deg, `${a[0].text}, ${a[0].municipality}`);
}
/* soapy_power owns the observer: a new position is saved there (its previous file is kept in .observer-history)
   and the published mask becomes stale until it is recomputed for the new point */
async function moveObserver(lat, lon, label) {
  const o = Soapy.observer;
  if (o && Math.abs(o.lat_deg - lat) < 1e-7 && Math.abs(o.lon_deg - lon) < 1e-7) return;
  const what = `${label ? label + ' → ' : ''}${fx(lat, 5)}°, ${fx(lon, 5)}°`;
  if (!confirm(`Save ${what} as the soapy_power observer?\n\nPredictions, reports and prepared targets use it. A published horizon mask for the old position stops being applied until it is recomputed.`)) { syncObserver(); throw Error('Observer unchanged'); }
  await Soapy.saveObserver({ lat_deg: lat, lon_deg: lon, alt_m: o?.alt_m ?? S.obs.alt, min_elevation_deg: o?.min_elevation_deg ?? S.mask.minEl });
  syncObserver(); toast('soapy_power observer saved: ' + what, 'good');
}
/* adopt the host's observer, floor and terrain parameters; the terrain cache is reloaded when the point moved */
function syncObserver() {
  const o = Soapy.observer, moved = o && (S.obs.lat !== o.lat_deg || S.obs.lon !== o.lon_deg);
  if (o) { S.obs.lat = o.lat_deg; S.obs.lon = o.lon_deg; if (fin(o.alt_m)) S.obs.alt = o.alt_m; if (fin(o.min_elevation_deg)) S.mask.minEl = clamp(o.min_elevation_deg, 0, 89); }
  const p = Soapy.state?.mask?.params;
  if (p && Soapy.state.mask.source === 'terrain') { if (fin(p.agl_m)) S.obs.agl = p.agl_m; if (fin(p.dom_exclude_m)) S.mask.domExclude = p.dom_exclude_m; if (fin(p.refraction_k)) S.mask.refraction = p.refraction_k; }
  if (Soapy.state?.mask?.source === 'manual' && Array.isArray(p?.sectors) && p.sectors.length === 8) S.mask.sectors = p.sectors.slice();
  if (moved) { App.terrain.rasters = []; App.terrain.site = null; App.terrain.horizon = null; App.terrain.status = 'Terrain not loaded for this position'; }
  saveSettings(); syncFields(); Bus.emit('settings'); invalidate();
  return moved;
}
/* ---- transmitters ---- */
function addTx(map, id, lo, hi, label) {
  if (!fin(lo) || !fin(hi) || lo <= 0 || hi < lo) return;
  id = normId(id); if (!map.has(id)) map.set(id, []); map.get(id).push([lo, hi, label || '']);
}
function parseTxCSV(text) {
  const m = new Map();
  for (const line of text.split(/\r?\n/)) { const [id, lo, hi, label] = line.split(','); if (/^\d+$/.test(id?.trim() || '')) addTx(m, id, +lo, +(hi?.trim() ? hi : lo), cleanName(label)); }
  if (!m.size) throw Error('No rows of the form norad,low_mhz,high_mhz found');
  return m;
}
async function fetchSatnogs() {
  const c = await Soapy.catalog('all'), m = new Map();
  for (const [id, lo, hi, text] of c.transmitters) addTx(m, id, lo, hi, cleanName(text));
  if (!m.size) throw Error('The soapy_power cache lists no active downlinks');
  setTransmitters(m, 'SatNOGS (soapy_power cache' + (c.fetched_utc ? ', fetched ' + isoS(Date.parse(c.fetched_utc)) + ' UTC' : '') + ')');
}
function setTransmitters(m, source) {
  App.transmitters = m; App.txInfo = `${source}: ${m.size} NORAD IDs with downlinks. Operational status not guaranteed.`;
  Store.set('tx', { source, list: [...m] }); Bus.emit('catalog'); invalidate();
}
function bandMatches(id) { return (App.transmitters.get(id) || []).filter(r => r[0] <= S.rf.hi && r[1] >= S.rf.lo); }
function activeSats() { return S.rf.filter === 'known' ? App.sats.filter(s => bandMatches(s.id).length) : App.sats; }
/* frequency in MHz used for one satellite */
function satFreq(id) {
  if (!S.rf.perSat) return S.rf.freq;
  const m = bandMatches(id)[0];
  return m ? clamp(S.rf.freq, m[0], m[1]) : S.rf.freq;
}

/* ===== physics: one engine shared by every view ===== */
function observer() {
  const o = S.obs; if (!fin(o.lat) || !fin(o.lon)) return null;
  const site = App.terrain.site;
  const useTerrain = o.altMode === 'auto' && site && fin(site.ground);
  const height = useTerrain ? site.ground + o.agl + o.datum : o.alt;
  const geo = { latitude: o.lat * D, longitude: o.lon * D, height: height / 1000 };
  const ecf = satellite.geodeticToEcf(geo);
  const lat = geo.latitude, lon = geo.longitude;
  return {
    geo, ecf, height, fromTerrain: !!useTerrain, lat, lon,
    east: [-Math.sin(lon), Math.cos(lon), 0],
    north: [-Math.sin(lat) * Math.cos(lon), -Math.sin(lat) * Math.sin(lon), Math.cos(lat)],
    up: [Math.cos(lat) * Math.cos(lon), Math.cos(lat) * Math.sin(lon), Math.sin(lat)]
  };
}
function earthBlocked(o, p) {
  const vx = o.x / 6378.137, vy = o.y / 6378.137, vz = o.z / 6356.752314245;
  const dx = (p.x - o.x) / 6378.137, dy = (p.y - o.y) / 6378.137, dz = (p.z - o.z) / 6356.752314245;
  const q = clamp(-(vx * dx + vy * dy + vz * dz) / (dx * dx + dy * dy + dz * dz), 0, 1);
  const x = vx + q * dx, y = vy + q * dy, z = vz + q * dz;
  return x * x + y * y + z * z < 1 - 1e-10;
}
/* fast geometry for one satellite at one instant; null when SGP4 fails */
function geometry(sat, ms, obs) {
  const date = new Date(ms), p = satellite.propagate(sat.rec, date);
  if (!p || !p.position || sat.rec.error) return null;
  const gmst = satellite.gstime(date);
  const ecf = satellite.eciToEcf(p.position, gmst);
  if (!fin(ecf.x)) return null;
  const q = satellite.ecfToLookAngles(obs.geo, ecf);
  const g = { ecf, eci: p.position, vel: p.velocity, gmst, az: mod(q.azimuth, TWO_PI), el: q.elevation, range: q.rangeSat };
  return g;
}
/* range rate km/s from the Earth-fixed relative velocity */
function rangeRate(g, obs) {
  const v = satellite.eciToEcf(g.vel, g.gmst);
  const vx = v.x + OMEGA_E * g.ecf.y, vy = v.y - OMEGA_E * g.ecf.x, vz = v.z;
  const dx = g.ecf.x - obs.ecf.x, dy = g.ecf.y - obs.ecf.y, dz = g.ecf.z - obs.ecf.z;
  return (dx * vx + dy * vy + dz * vz) / Math.hypot(dx, dy, dz);
}
/* Unit vector to the Sun, equator and equinox of date: Astronomical Almanac low-precision series (0.01° for 1950–2050).
   satellite.js 6.0.1 sunPos() is not used: it is up to 1° off against Astronomy Engine. */
function sunVector(ms) {
  const n = ms / 86400000 + 2440587.5 - 2451545, g = (357.528 + .9856003 * n) * D;
  const l = (280.46 + .9856474 * n + 1.915 * Math.sin(g) + .02 * Math.sin(2 * g)) * D, e = (23.439 - 4e-7 * n) * D;
  return [Math.cos(l), Math.cos(e) * Math.sin(l), Math.sin(e) * Math.sin(l)];
}
function sunState(ms, obs) {
  const date = new Date(ms), u = sunVector(ms);
  const gmst = satellite.gstime(date);
  const e = satellite.eciToEcf({ x: u[0], y: u[1], z: u[2] }, gmst), ecf = [e.x, e.y, e.z];
  let az = NaN, el = NaN;
  if (obs) { const E = dot(ecf, obs.east), N = dot(ecf, obs.north), U = dot(ecf, obs.up); az = mod(Math.atan2(E, N), TWO_PI); el = Math.asin(clamp(U, -1, 1)); }
  return { eci: u, ecf, az, el };
}
const sunlit = (eciKm, sunEci) => { const p = [eciKm.x, eciKm.y, eciKm.z], a = dot(p, sunEci); return a > 0 || Math.hypot(p[0] - a * sunEci[0], p[1] - a * sunEci[1], p[2] - a * sunEci[2]) > 6378.137; };

/* ---- antenna ---- */
function antennaAxes() {
  const h = S.ant.heading * D, t = S.ant.tilt * D;
  /* rigid tilt of the whole antenna toward the heading */
  return { axis: dirENU(h, Math.PI / 2 - t), north: dirENU(h, -t) };
}
function rawPattern(u, p) {
  const q = dot(u, p.axis);
  let v = Math.exp(p.k * dot(u, p.north) + p.beta * q);
  if (p.hole > 0) v *= 1 - p.hole * Math.exp(-((Math.acos(clamp(q, -1, 1)) / p.width) ** 2));
  return v;
}
const _normCache = new Map();
function antennaModel(over = {}) {
  const a = { ...S.ant, ...over }, h = a.heading * D, t = a.tilt * D;
  const p = { k: a.kappa, beta: a.beta, axis: dirENU(h, Math.PI / 2 - t), north: dirENU(h, -t), hole: 1 - lin(-Math.max(0, a.hole)), width: Math.max(0.5, a.width) * D, eta: clamp(a.eta, 1, 100) / 100 };
  const key = [p.k, p.beta, p.hole, p.width].join(':');
  let mean = _normCache.get(key);
  if (mean === undefined) {
    /* mean over the sphere is rotation invariant, so integrate in the antenna frame */
    const f = { ...p, axis: [0, 0, 1], north: [0, 1, 0] }, N = 90, M = 90; let s = 0;
    for (let j = 0; j < M; j++) { const el = Math.asin(-1 + 2 * (j + .5) / M); for (let i = 0; i < N; i++) s += rawPattern(dirENU(TWO_PI * i / N, el), f); }
    mean = s / (N * M); _normCache.set(key, mean); if (_normCache.size > 200) _normCache.clear();
  }
  p.norm = p.eta / mean;
  p.gain = u => p.norm * rawPattern(u, p);
  return p;
}
/* polarisation loss factor between an elliptical antenna (axial ratio dB) and the incoming wave */
function polFactor(arDb, tx, hand, angle) {
  const r = lin(arDb), a = Math.sqrt(r);
  if (tx === 'unknown') return .5;
  if (tx === 'linear') return (r * Math.cos(angle) ** 2 + Math.sin(angle) ** 2) / (r + 1);
  return (a + (tx === hand ? 1 : -1)) ** 2 / (2 * (r + 1));
}
function patternSample(az, el, f) {
  return AntennaModel.patternSample(App.pattern, az / D, el / D, f * 1e6);
}
function validatePattern(p) {
  if (!p || !p.source || !['measured', 'solver', 'prescribed-current'].includes(p.kind) || !Array.isArray(p.bands) || !p.bands.length) throw Error('Pattern needs source, kind (measured|solver|prescribed-current) and bands[]');
  for (const b of p.bands) if (!(b.mhz > 0) || !Number.isInteger(b.na) || !Number.isInteger(b.ne) || b.na < 4 || b.ne < 3 || b.na * b.ne > 1000000 || !['rhcp', 'lhcp'].every(k => Array.isArray(b[k]) && b[k].length === b.na * b.ne && b[k].every(v => fin(v) && v >= 0))) throw Error('Invalid linear realized-gain grid');
  return p;
}
/* gain (linear) and polarisation loss (dB) toward a direction; gain null = unknown */
function antennaResponse(az, el, f, faraday, model) {
  if (S.ant.source === 'imported') {
    const g = patternSample(az, el, f); if (!g) return { gain: null, pol: 0 };
    const tx = S.pol.tx;
    return { gain: tx === 'RHCP' ? g.rhcp : tx === 'LHCP' ? g.lhcp : tx === 'unknown' ? (g.rhcp + g.lhcp) / 2 : null, pol: 0 };
  }
  return { gain: model.gain(dirENU(az, el)), pol: -db(polFactor(S.pol.ar, S.pol.tx, S.pol.hand, S.pol.angle * D + faraday)) };
}

/* ---- atmosphere, ionosphere, noise ---- */
const slantTo = (el, h) => { const s = Math.sin(Math.max(0, el)); return Math.sqrt((R_E * s) ** 2 + 2 * R_E * h + h * h) - R_E * s; };
const airmass = el => slantTo(el, 12000) / 12000;
const faradayRad = fMHz => 2.36e4 * S.noise.tec * 1e16 * (S.noise.mag * 1e-6) / (fMHz * 1e6) ** 2;
const ionoDelay = fMHz => 40.3 * S.noise.tec * 1e16 / (fMHz * 1e6) ** 2 / C;
const GAL_POLE = [Math.cos(27.12825 * D) * Math.cos(192.85948 * D), Math.cos(27.12825 * D) * Math.sin(192.85948 * D), Math.sin(27.12825 * D)];
/* Galactic-latitude sky proxy (not a measured map), Kelvin */
function skyTemp(u, lat, lon, gmst, f) {
  const [e, n, z] = u, s = Math.sin(lat), c = Math.cos(lat), l = lon + gmst;
  const v = [-Math.sin(l) * e - s * Math.cos(l) * n + c * Math.cos(l) * z, Math.cos(l) * e - s * Math.sin(l) * n + c * Math.sin(l) * z, c * n + s * z];
  const b = Math.asin(clamp(dot(v, GAL_POLE), -1, 1));
  return 2.725 + (120 + 900 * Math.exp(-.5 * (b / (12 * D)) ** 2)) * (f / 145) ** -2.55;
}
function skyBrightness(u, el, obs, gmst, f, horizonEl) {
  if (el < horizonEl) return S.noise.ground;
  const L = lin(S.noise.atmos * airmass(el));
  return skyTemp(u, obs.lat, obs.lon, gmst, f) / L + S.noise.air * (1 - 1 / L);
}
const _taCache = new Map();
function clearCaches() { _taCache.clear(); }
function antennaTemp(ms, obs, f, model) {
  if (S.noise.taMode === 'manual') return S.noise.ta;
  if (S.ant.source === 'imported' && !App.pattern) return S.noise.ta;
  const key = Math.round(ms / 600000) + ':' + f.toFixed(1);
  let v = _taCache.get(key); if (v !== undefined) return v;
  const gmst = satellite.gstime(new Date(Math.round(ms / 600000) * 600000)), N = 48, M = 32; let sg = 0, st = 0;
  for (let j = 0; j < M; j++) {
    const el = Math.asin(-1 + 2 * (j + .5) / M);
    for (let i = 0; i < N; i++) {
      const az = TWO_PI * (i + .5) / N, u = dirENU(az, el);
      let g; if (S.ant.source === 'imported') { const q = patternSample(az, el, f); if (!q) return S.noise.ta; g = q.rhcp + q.lhcp; } else g = rawPattern(u, model);
      sg += g; st += g * skyBrightness(u, el, obs, gmst, f, horizonAt(az));
    }
  }
  const eta = S.ant.source === 'imported' ? 1 : model.eta;
  v = eta * st / sg + (1 - eta) * S.noise.ground; _taCache.set(key, v); return v;
}
const systemTemp = ta => { const L = lin(S.rf.cable); return ta + (L - 1) * S.noise.ground + L * 290 * (lin(S.rf.nf) - 1) + S.noise.rfi; };
const noiseDbm = ts => db(KB * ts * S.rf.bw) + 30;
const fsplDb = (km, f) => 32.4478 + 20 * Math.log10(f) + 20 * Math.log10(km);
const knifeLoss = v => v <= -.78 ? 0 : 6.9 + 20 * Math.log10(Math.sqrt((v - .1) ** 2 + 1) + v - .1);

/* ---- horizon / mask ---- */
function sectorAt(list, az) { const u = mod(az / D, 360) / (360 / list.length), i = Math.floor(u) % list.length; return list[i] + (list[(i + 1) % list.length] - list[i]) * (u - Math.floor(u)); }
function maskSource() {
  const m = S.mask.source;
  if (m === 'soapy') return Soapy.mask ? 'soapy' : App.terrain.horizon ? 'terrain' : 'manual';
  if (m === 'flat') return 'flat';
  if (m === 'manual') return 'manual';
  if (m === 'grid') return App.grid?.horizon ? 'grid' : 'manual';
  return App.terrain.horizon ? 'terrain' : 'manual';
}
const MASK_LABEL = { soapy: 'soapy_power published mask', flat: 'Flat horizon (geometric)', manual: 'Assumed 8-sector profile', terrain: 'Computed DTM/DOM terrain', grid: 'Imported grid horizon' };
function profileAt(h, az) { const u = mod(az / D, 360), i = Math.floor(u) % 360; return h[i] + (h[(i + 1) % 360] - h[i]) * (u - Math.floor(u)); }
/* obstruction elevation in radians (may be negative for computed terrain) */
function horizonAt(az) {
  const src = maskSource();
  if (src === 'flat') return 0;
  if (src === 'manual') return sectorAt(S.mask.sectors, az) * D;
  if (src === 'grid') return profileAt(App.grid.horizon, az) * D;
  if (src === 'soapy') return profileAt(Soapy.mask.el_deg, az) * D;
  return profileAt(App.terrain.horizon.el, az) * D;
}
const maskAt = az => Math.max(S.mask.minEl * D, horizonAt(az));

/* terrain obstruction along one direction from the pre-computed ray profiles */
function terrainPath(az, el, f) {
  const T = App.terrain.horizon; if (!T) return null;
  const i = Math.round(mod(az / D, 360)) % 360, r = T.rays[i], lambda = C / (f * 1e6), te = Math.tan(el), ce = Math.cos(el);
  let v = -Infinity, fres = Infinity, at = NaN;
  for (let k = 0; k < r.n; k++) {
    const d = r.d[k], gap = (d * te - r.h[k]) * ce, ratio = gap / Math.sqrt(lambda * d);
    if (ratio < fres) { fres = ratio; at = d; }
  }
  if (fin(fres)) v = -Math.SQRT2 * fres;
  return { loss: fin(v) ? knifeLoss(v) : 0, fres, at, blocked: fres < 0, covered: r.complete, far: r.max };
}

/* full link sample: every dimension of one satellite at one instant */
function linkSample(sat, ms, obs, model, g = geometry(sat, ms, obs), sun = sunState(ms, obs)) {
  if (!g) return null;
  const f = satFreq(sat.id), az = g.az, el = g.el;
  const earth = earthBlocked(obs.ecf, g.ecf), mask = maskAt(az), rr = rangeRate(g, obs);
  const geo = satellite.eciToGeodetic(g.eci, g.gmst);
  const s = { id: sat.id, name: sat.name, t: ms, az, el, range: g.range, rate: rr, f, dopp: -f * 1e6 * rr / 299792.458, fspl: fsplDb(g.range, f),
    ecf: g.ecf, lat: geo.latitude / D, lon: geo.longitude / D, alt: geo.height, sunlit: sunlit(g.eci, sun.eci), mask,
    gain: null, pol: NaN, atm: NaN, iono: NaN, diff: null, fres: NaN, obstacle: NaN, ta: NaN, tsys: NaN, noise: NaN, gt: null, snr: null, far: faradayRad(f) / D, delay: ionoDelay(f) * 1e9, state: 'earth' };
  if (earth) return s;
  const terr = terrainPath(az, el, f);
  const above = el >= mask;
  s.state = !above ? 'below' : terr ? (terr.blocked ? 'terrain' : terr.covered ? 'clear' : 'unverified') : 'unverified';
  if (terr) { s.diff = terr.loss; s.fres = terr.fres; s.obstacle = terr.at; }
  const a = antennaResponse(az, el, f, s.far * D, model);
  s.atm = S.noise.atmos * airmass(el); s.iono = S.noise.iono; s.pol = a.pol;
  s.ta = antennaTemp(ms, obs, f, model); s.tsys = systemTemp(s.ta); s.noise = noiseDbm(s.tsys);
  if (a.gain !== null && a.gain > 0) {
    s.gain = db(a.gain);
    s.gt = s.gain - s.pol - db(s.tsys);
    if (el > 0) s.snr = S.rf.eirp + s.gain - s.pol - s.fspl - s.atm - s.iono - (s.diff ?? 0) - s.noise;
  }
  return s;
}
const STATE = {
  clear: { label: 'Clear (terrain-sampled)', short: 'Clear', icon: '●', color: '#0aac23' },
  unverified: { label: 'Above mask, terrain unverified', short: 'Unverified', icon: '◐', color: '#fbb315' },
  terrain: { label: 'Terrain / surface blocked', short: 'Terrain', icon: '▲', color: '#f18a59' },
  below: { label: 'Below mask', short: 'Masked', icon: '▽', color: '#8294a8' },
  earth: { label: 'Earth blocked', short: 'Earth', icon: '✕', color: '#dc3c3d' }
};
const isUp = s => s.state === 'clear' || s.state === 'unverified';
/* decode-probability proxy used by the optimisers */
const decodeProxy = snr => 1 / (1 + Math.exp(-(snr - S.rf.thr) / 2));

/* ===== terrain: Kartverket WCS rasters, horizon extraction, local grid import ===== */
const UTM33 = '+proj=utm +zone=33 +ellps=GRS80 +units=m +no_defs';
const toUTM = (lon, lat) => proj4('EPSG:4326', UTM33, [lon, lat]);
/* one cached Kartverket raster from the receiver host, decoded exactly like the standalone WCS path */
async function hostCoverage(i, meta, cx, cy) {
  const tif = await GeoTIFF.fromArrayBuffer(await Soapy.raster(i)), im = await tif.getImage();
  const [x0, y0, x1, y1] = im.getBoundingBox(), w = im.getWidth(), h = im.getHeight();
  const z = await im.readRasters({ samples: [0], interleave: true }), nd = im.getGDALNoData();
  if (im.getGeoKeys().ProjectedCSTypeGeoKey !== 25833 || Math.abs((x0 + x1) / 2 - cx) > meta.step_m * 2 || Math.abs((y0 + y1) / 2 - cy) > meta.step_m * 2) throw Error('Unexpected raster CRS or extent');
  return { kind: meta.kind, id: meta.coverage, x0, y0, x1, y1, w, h, z, nd: nd === null || nd === undefined ? null : Number(nd), dx: (x1 - x0) / w, dy: (y1 - y0) / h };
}
function sampleRaster(g, x, y) {
  const u = (x - g.x0) / g.dx - .5, v = (g.y1 - y) / g.dy - .5;
  if (!(u >= 0 && v >= 0 && u < g.w - 1 && v < g.h - 1)) return null;
  const i = u | 0, j = v | 0, k = j * g.w + i;
  const p0 = g.z[k], p1 = g.z[k + 1], p2 = g.z[k + g.w], p3 = g.z[k + g.w + 1];
  const bad = q => !(q > -12000 && q < 9000) || q === g.nd;
  if (bad(p0) || bad(p1) || bad(p2) || bad(p3)) return null;
  const a = u - i, b = v - j;
  return (1 - b) * ((1 - a) * p0 + a * p1) + b * ((1 - a) * p2 + a * p3);
}
const rastersByRes = kind => App.terrain.rasters.filter(g => g.kind === kind).sort((a, b) => a.dx - b.dx);
function layerHeight(list, x, y) { for (const g of list) { const z = sampleRaster(g, x, y); if (z !== null) return z; } return null; }
async function loadTerrain(download = false) {
  const T = App.terrain; if (T.busy) return;
  T.busy = true;
  const status = s => { T.status = s; Bus.emit('terrain-status'); };
  try {
    if (!window.proj4 || !window.GeoTIFF) throw Error('Decoder unavailable');
    await Soapy.refresh(); syncObserver();
    if (!observer()) throw Error('Observer position required: set it in soapy_power or in Setup');
    let t = Soapy.terrain;
    if (download || !t.cached || !t.current) {
      /* the host downloads Kartverket DTM/DOM (≈15 MB) into its private cache; the published mask is unchanged */
      if (!Soapy.busy) await Soapy.publish({ action: 'download', params: { agl_m: S.obs.agl, dom_exclude_m: S.mask.domExclude, refraction_k: S.mask.refraction } });
      const job = await Soapy.waitJob(text => status('Receiver host: ' + text));
      if (job.state !== 'finished') throw Error(job.error || 'terrain download ' + job.state);
      t = Soapy.terrain; if (!t.cached || !t.current) throw Error(t.error || 'terrain cache does not match the observer');
    }
    const lat = S.obs.lat, lon = S.obs.lon, [x, y] = toUTM(lon, lat);
    const rasters = [], errors = (t.errors || []).slice();
    for (let i = 0; i < t.rasters.length; i++) {
      const m = t.rasters[i]; status(`Loading ${m.kind.toUpperCase()} ±${m.radius_m} m from the receiver host (${i + 1}/${t.rasters.length})…`);
      try { rasters.push(await hostCoverage(i, m, x, y)); } catch (e) { errors.push(`${m.kind} ±${m.radius_m} m: ${e.message}`); }
    }
    if (S.obs.lat !== lat || S.obs.lon !== lon) throw Error('Position changed during loading; reload terrain');
    T.rasters = rasters;
    const ground = layerHeight(rastersByRes('dtm'), x, y);
    if (ground === null) throw Error('No valid ground height' + (errors.length ? ': ' + errors.join('; ') : ''));
    /* UTM grid convergence + scale so true azimuths map onto the grid */
    const [nx, ny] = toUTM(lon, lat + 0.01);
    const dist = 0.01 * (111132.92 - 559.82 * Math.cos(2 * lat * D) + 1.175 * Math.cos(4 * lat * D));
    T.site = { lat, lon, x, y, ground, convergence: Math.atan2(nx - x, ny - y), scale: Math.hypot(nx - x, ny - y) / dist };
    status('Computing 360° terrain horizon…'); await sleep();
    computeHorizon();
    status(`Kartverket via receiver host (fetched ${isoS(Date.parse(t.fetched_utc))} UTC): ${rasters.map(g => g.kind.toUpperCase() + ' ' + fx(g.dx, 0) + ' m').join(', ')} · ground ${fx(ground, 2)} m (source datum)` + (errors.length ? ' · failed: ' + errors.join('; ') : ''));
    Bus.emit('terrain'); invalidate();
  } catch (e) { status('Terrain unavailable: ' + e.message); throw e; }
  finally { T.busy = false; Bus.emit('terrain-status'); }
}
/* true azimuth + ground distance -> UTM */
function siteXY(az, d) { const s = App.terrain.site, a = az + s.convergence; return [s.x + d * s.scale * Math.sin(a), s.y + d * s.scale * Math.cos(a)]; }
function computeHorizon() {
  const T = App.terrain; if (!T.site) return;
  T.horizon = horizonFromRasters(S.obs.agl);
  clearCaches();
}
function horizonFromRasters(agl) {
  const s = App.terrain.site;
  const dtm = rastersByRes('dtm'), dom = rastersByRes('dom');
  const z0 = s.ground + agl, Reff = R_E * Math.max(1, S.mask.refraction), excl = Math.max(0, S.mask.domExclude);
  const el = new Float64Array(360), dist = new Float64Array(360), cover = new Float64Array(360), rays = [];
  const steps = []; for (let d = 2; d <= 50000; d += d < 300 ? 1.5 : d < 2000 ? 5 : d < 5000 ? 12 : 100) steps.push(d);
  for (let a = 0; a < 360; a++) {
    const D_ = new Float32Array(steps.length), H = new Float32Array(steps.length); let n = 0, best = -Infinity, bd = NaN, max = 0, gaps = 0;
    for (const d of steps) {
      const [x, y] = siteXY(a * D, d);
      let z = layerHeight(dtm, x, y);
      if (d >= excl) { const m = layerHeight(dom, x, y); if (m !== null) z = z === null ? m : Math.max(z, m); }
      if (z === null) { gaps++; continue; }
      const h = z - z0 - d * d / (2 * Reff);
      D_[n] = d; H[n] = h; n++; max = d;
      const e = Math.atan2(h, d); if (e > best) { best = e; bd = d; }
    }
    el[a] = n ? best / D : 0; dist[a] = bd; cover[a] = n / steps.length;
    rays.push({ d: D_.subarray(0, n), h: H.subarray(0, n), n, max, complete: n / steps.length > .98 && max > 40000 });
  }
  return { el, dist, cover, rays };
}
/* ---- local grid (CSV east,north,height  or JSON {x,y,dx,dy,w,h,z}) ---- */
function parseGrid(text, label) {
  const t = text.trim();
  if (t[0] === '{') {
    const g = JSON.parse(t);
    if (![g.x, g.y, g.dx, g.dy, g.w, g.h].every(fin) || g.dx <= 0 || g.dy <= 0 || !Number.isInteger(g.w) || !Number.isInteger(g.h) || g.w < 2 || g.h < 2 || g.w * g.h > 4000000 || !Array.isArray(g.z) || g.z.length !== g.w * g.h || !g.z.every(v => v === null || fin(v))) throw Error('Invalid JSON grid');
    return { x: g.x, y: g.y, dx: g.dx, dy: g.dy, w: g.w, h: g.h, z: g.z, label };
  }
  const rows = t.split(/\r?\n/).filter(x => x.trim()).map(x => x.trim().split(/[,;\s]+/).map(Number));
  if (rows.length && rows[0].some(x => !fin(x))) rows.shift();
  if (!rows.length || rows.length > 1000000 || rows.some(r => r.length !== 3 || !r.every(fin))) throw Error('CSV needs rows east_m,north_m,height_m');
  const xs = [...new Set(rows.map(r => r[0]))].sort((a, b) => a - b), ys = [...new Set(rows.map(r => r[1]))].sort((a, b) => a - b);
  if (xs.length < 2 || ys.length < 2 || xs.length * ys.length !== rows.length) throw Error('Requires a complete rectangular grid');
  const dx = xs[1] - xs[0], dy = ys[1] - ys[0];
  if (xs.some((x, i) => Math.abs(x - xs[0] - i * dx) > 1e-5) || ys.some((y, i) => Math.abs(y - ys[0] - i * dy) > 1e-5)) throw Error('Requires even grid spacing');
  const z = new Array(rows.length).fill(null);
  for (const [x, y, h] of rows) { const k = Math.round((y - ys[0]) / dy) * xs.length + Math.round((x - xs[0]) / dx); if (z[k] !== null) throw Error('Duplicate grid point'); z[k] = h; }
  return { x: xs[0], y: ys[0], dx, dy, w: xs.length, h: ys.length, z, label };
}
function gridHeight(g, x, y) {
  const u = (x - g.x) / g.dx, v = (y - g.y) / g.dy;
  if (!(u >= 0 && v >= 0 && u <= g.w - 1 && v <= g.h - 1)) return null;
  const i = Math.min(g.w - 2, u | 0), j = Math.min(g.h - 2, v | 0), a = u - i, b = v - j, k = j * g.w + i, z = g.z;
  const q = [z[k], z[k + 1], z[k + g.w], z[k + g.w + 1]];
  if (!q.every(fin)) return null;
  return (1 - b) * ((1 - a) * q[0] + a * q[1]) + b * ((1 - a) * q[2] + a * q[3]);
}
function gridRays(g, e, n, z0) {
  const el = new Float64Array(360), rays = [], step = Math.min(g.dx, g.dy) / 2;
  for (let a = 0; a < 360; a++) {
    const out = []; let best = -Infinity;
    for (let d = step, k = 0; k < 20000; k++, d += step) {
      const z = gridHeight(g, e + d * Math.sin(a * D), n + d * Math.cos(a * D)); if (z === null) break;
      const h = z - z0 - d * d / (2 * R_E * Math.max(1, S.mask.refraction)); out.push([d, h]); best = Math.max(best, Math.atan2(h, d));
    }
    el[a] = out.length ? best / D : 0; rays.push(out);
  }
  return { el, rays };
}
function syntheticGrid() {
  const rows = [];
  for (let y = -1000; y <= 1000; y += 25) for (let x = -1000; x <= 1000; x += 25) rows.push([x, y, 10 + 180 * Math.exp(-((x / 450) ** 2 + ((y + 450) / 180) ** 2))].join(','));
  return parseGrid(rows.join('\n'), 'SYNTHETIC test terrain — not real terrain');
}

/* ===== pass prediction and the sample cube ===== */
let computeToken = 0, computeTimer = 0;
function invalidate(delay = 250) {
  clearCaches(); computeToken++; clearTimeout(computeTimer);
  App.computing = true; Bus.emit('progress', 0);
  computeTimer = setTimeout(() => computePasses().catch(e => { console.error(e); toast('Computation failed: ' + e.message, 'critical'); App.computing = false; Bus.emit('progress', 1); }), delay);
}
function elevMargin(sat, ms, obs) {
  const g = geometry(sat, ms, obs); if (!g) return -1;
  if (earthBlocked(obs.ecf, g.ecf)) return Math.min(-1e-6, g.el - maskAt(g.az));
  return g.el - maskAt(g.az);
}
function bisect(sat, obs, lo, hi, rising) {
  for (let i = 0; i < 24 && hi - lo > 500; i++) { const m = (lo + hi) / 2, up = elevMargin(sat, m, obs) >= 0; if (up === rising) hi = m; else lo = m; }
  return rising ? hi : lo;
}
function culmination(sat, obs, a, b) {
  const el = t => geometry(sat, t, obs)?.el ?? -9;
  for (let i = 0; i < 30 && b - a > 500; i++) { const m1 = a + (b - a) / 3, m2 = b - (b - a) / 3; if (el(m1) < el(m2)) a = m1; else b = m2; }
  return (a + b) / 2;
}
/* one pass between two horizon crossings: samples, culmination and the summary numbers every view uses */
function passRecord(sat, obs, model, aos, los, step, sunAt, openStart = false, openEnd = false) {
  const n = clamp(Math.ceil((los - aos) / step), 8, 1440);
  const list = [];
  for (let i = 0; i <= n; i++) { const t = aos + (los - aos) * i / n, s = linkSample(sat, t, obs, model, geometry(sat, t, obs), sunAt(t)); if (s) list.push(s); }
  if (list.length < 2) return null;
  let best = 0; list.forEach((s, i) => { if (s.el > list[best].el) best = i; });
  const tca = culmination(sat, obs, list[Math.max(0, best - 1)].t, list[Math.min(list.length - 1, best + 1)].t);
  const top = linkSample(sat, tca, obs, model, geometry(sat, tca, obs), sunAt(tca));
  const snrs = list.map(s => s.snr).filter(x => x !== null), rng = list.map(s => s.range), dop = list.map(s => s.dopp);
  return { key: sat.id + '@' + Math.round(aos), id: sat.id, name: sat.name, aos, los, tca, dur: (los - aos) / 1000, maxEl: Math.max(top?.el ?? -9, list[best].el) / D,
    azAos: list[0].az / D, azTca: (top || list[best]).az / D, azLos: list.at(-1).az / D, minRange: Math.min(...rng), peakSnr: snrs.length ? Math.max(...snrs) : null,
    dopSpan: (Math.max(...dop) - Math.min(...dop)) / 1000, clear: list.filter(s => s.state === 'clear').length / list.length * 100,
    decode: snrs.length ? list.reduce((a, s) => a + (s.snr !== null && s.state !== 'terrain' ? decodeProxy(s.snr) : 0), 0) / list.length * (los - aos) / 1000 : null,
    sunlit: list.filter(s => s.sunlit).length / list.length * 100, age: (aos - sat.epoch) / 86400000,
    openStart, openEnd, samples: list };
}
async function computePasses() {
  const token = ++computeToken, obs = observer(), sats = activeSats();
  App.computing = true;
  const finish = () => { App.computing = false; App.computed = { at: Date.now() }; Bus.emit('progress', 1); Bus.emit('passes'); };
  if (!obs || !sats.length) { App.passes = []; App.samples = []; App.now = []; return finish(); }
  const hours = clamp(S.time.hours, 0.5, 168), t0 = App.t0, t1 = t0 + hours * 3600000;
  let step = clamp(S.time.step, 1, 120) * 1000;
  const budget = 1500000, need = sats.length * (t1 - t0) / step;
  if (need > budget) { step = Math.ceil(sats.length * (t1 - t0) / budget / 1000) * 1000; toast(`Time step raised to ${step / 1000} s to keep the computation bounded`, 'warning'); }
  /* the coarse search step never exceeds 60 s so short passes are not skipped */
  const search = Math.min(step, 60000);
  const model = antennaModel(), passes = [], samples = [];
  let slice = performance.now();
  const sunCache = new Map(), sunAt = t => { const k = Math.round(t / 60000); let s = sunCache.get(k); if (!s) sunCache.set(k, s = sunState(k * 60000, obs)); return s; };
  for (let si = 0; si < sats.length; si++) {
    const sat = sats[si]; let prevT = t0, up = elevMargin(sat, t0, obs) >= 0, start = up ? t0 : null;
    const spans = [];
    for (let t = t0 + search; prevT < t1; t += search) {
      const tt = Math.min(t, t1), now = elevMargin(sat, tt, obs) >= 0;
      if (now && !up) start = bisect(sat, obs, prevT, tt, true);
      if (!now && up) spans.push([start, bisect(sat, obs, prevT, tt, false)]);
      up = now; prevT = tt;
      if (performance.now() - slice > 40) { Bus.emit('progress', (si + (tt - t0) / (t1 - t0)) / sats.length); await sleep(); if (token !== computeToken) return; slice = performance.now(); }
    }
    if (up) spans.push([start, t1]);
    for (const [aos, los] of spans) {
      if (los - aos < 1000) continue;
      const p = passRecord(sat, obs, model, aos, los, step, sunAt, aos <= t0 + 1, los >= t1 - 1); if (!p) continue;
      passes.push(p); for (const s of p.samples) { s.pass = p.key; samples.push(s); }
    }
  }
  if (token !== computeToken) return;
  passes.sort((a, b) => a.aos - b.aos);
  App.passes = passes; App.samples = samples; App.window = { t0, t1, step: step / 1000 };
  if (App.recorded && App.recorded.key !== App.selPass) App.recorded = null;
  if (!selectedPass()) App.selPass = null;
  autoSelect(); refreshNow(); finish();
}
function autoSelect() {
  if (App.selPass) return;
  const P = App.passes; if (!P.length) return;
  let p = App.selected && (P.find(p => p.id === App.selected && p.los >= App.t) || P.find(p => p.id === App.selected));
  if (!p) { const next = P.filter(p => p.los >= App.t && p.aos < App.t + 3 * 3600000); p = (next.length ? next : P).reduce((a, b) => b.maxEl > a.maxEl ? b : a); }
  App.selected = p.id; App.selPass = p.key;
}
function selectSat(id, passKey) {
  App.selected = id;
  const P = App.passes.filter(p => p.id === id);
  App.selPass = passKey || (P.find(p => p.los >= App.t) || P[0])?.key || null;
  Bus.emit('select');
}
/* A satellite chosen elsewhere in the console (Atlas actions) is selected here once the passes are ready. */
window.addEventListener('message', event => {
  if (event.origin !== location.origin || event.data?.type !== 'soapy-select-sat') return;
  const { id: handover, norad, trace } = event.data, want = String(norad);
  event.source?.postMessage({ type: 'soapy-select-ack', id: handover }, location.origin);  // the console repeats until this
  if (handover !== undefined && handover === lastHandover) return;
  lastHandover = handover; let tries = 0;
  const apply = () => {
    if (handover !== undefined && handover !== lastHandover) return;  // replaced by a newer choice
    const sat = App.sats.find(s => String(s.id) === want), hit = App.passes.find(p => String(p.id) === want);
    if (observer() && !App.computing && App.computed) {
      if (trace && showRecorded(frozenSat(want, trace.elements) || sat, trace)) return;
      if (hit) return selectSat(hit.id);
    }
    if (App.computing || !App.computed || ++tries < 40) return void setTimeout(apply, 500);  // a large catalogue takes a while
    toast(sat ? `${cleanName(sat.name)} has no pass above the mask in the computed window` : `NORAD ${want} is not in the loaded catalogue`, 'warning');
  };
  apply();
});
let lastHandover;
/* The satellite from the capture's own frozen elements, so the overlay uses the orbit the traceback fitted. */
function frozenSat(id, e) {
  const ok = l => typeof l === 'string' && l.length === 69 && tleChecksum(l) === +l[68];
  if (!e || !ok(e.l1) || !ok(e.l2)) return null;
  const rec = satellite.twoline2satrec(e.l1, e.l2);
  return rec.error || !(rec.no > 0) ? null : { ...makeSat(cleanName(e.name) || 'NORAD ' + id, rec), id, frozen: true };
}
/* The recorded pass a measured trace belongs to. */
function recordedPass(sat, t0, t1) {
  const obs = observer(), up = t => (geometry(sat, t, obs)?.el ?? -1) > 0; let a = t0, b = t1;
  for (let k = 0; k < 180 && up(a - 10000); k++) a -= 10000;
  for (let k = 0; k < 180 && up(b + 10000); k++) b += 10000;
  const p = passRecord(sat, obs, antennaModel(), a, b, 5000, t => sunState(t, obs));
  return p && { ...p, key: 'recorded-' + p.key, recorded: true, sat };
}
function showRecorded(sat, trace) {
  if (!sat) return false;
  const f = Number(trace.carrier_hz), pts = (Array.isArray(trace.points) ? trace.points : []).slice(0, 20000).filter(p => fin(p?.[0]) && fin(p?.[1]));
  if (!(f > 0) || pts.length < 2) return false;
  const pass = recordedPass(sat, pts[0][0] * 1000, pts.at(-1)[0] * 1000); if (!pass) return false;
  App.recorded = pass; App.selected = sat.id; App.selPass = pass.key;
  Dop.measured = pts.map(p => ({ t: p[0] * 1000, hz: p[1] - f })); $('dpFc').value = (f / 1e6).toFixed(6);
  Bus.emit('select'); toast(`Recorded pass of ${cleanName(sat.name)} with ${pts.length} measured points`, 'good');
  return true;
}
const selectedPass = () => App.passes.find(p => p.key === App.selPass) || (App.recorded?.key === App.selPass ? App.recorded : null);
const selectedSat = () => App.sats.find(s => s.id === App.selected) || null;
function refreshNow() {
  const obs = observer(); if (!obs) { App.now = []; return; }
  const model = antennaModel(), sun = sunState(App.t, obs);
  App.now = activeSats().map(s => linkSample(s, App.t, obs, model, geometry(s, App.t, obs), sun)).filter(Boolean);
  App.sun = sun;
}

/* ===== UI toolkit: plots, tables, parameter binding ===== */
const THEME = { bg: '#0a121d', panel: '#101c2c', grid: '#24384f', axis: '#4a6482', text: '#e6eef8', sub: '#9fb3c8', muted: '#6f859c', accent: '#338ced',
  cat: ['#338ced', '#e76624', '#00a888', '#d28e05', '#e24d8b', '#0aac23', '#9887ef', '#eb6263'] };
/* single-hue ramp for magnitude on a dark surface (dim = low, bright = high) */
const SEQ = [[0, '#12365f'], [.25, '#1b64be'], [.5, '#338ced'], [.75, '#84b9f3'], [1, '#e3f0fe']];
const DIV = [[0, '#338ced'], [.5, '#55616e'], [1, '#eb6263']];
const GROUND = [[0, '#14343a'], [.3, '#2f5d47'], [.6, '#7d7a4c'], [.85, '#a8906a'], [1, '#e4ddcc']];
const axis = (title, extra = {}) => ({ title: { text: title, font: { size: 11, color: THEME.sub } }, gridcolor: THEME.grid, zerolinecolor: THEME.axis, linecolor: THEME.axis, tickfont: { color: THEME.sub, size: 10 }, automargin: true, ...extra });
const axis3 = (title, extra = {}) => ({ ...axis(title), backgroundcolor: THEME.panel, showbackground: false, ...extra });
const scene3 = (x, y, z, extra = {}) => ({ xaxis: axis3(x), yaxis: axis3(y), zaxis: axis3(z), bgcolor: THEME.panel, aspectmode: 'data', ...extra });
const narrow = () => window.innerWidth <= 760, touch = () => window.matchMedia('(pointer: coarse)').matches;
const baseLayout = () => ({ paper_bgcolor: THEME.panel, plot_bgcolor: THEME.panel, font: { color: THEME.text, family: 'system-ui, -apple-system, Segoe UI, sans-serif', size: 12 }, margin: { l: 55, r: 18, t: 14, b: 44 }, colorway: THEME.cat,
  hoverlabel: { bgcolor: '#1b2d44', bordercolor: THEME.axis, font: { color: THEME.text } }, legend: { font: { size: 11, color: THEME.sub }, bgcolor: 'rgba(0,0,0,0)' } });
const cameras = {};
let pointerPlot = null;
window.addEventListener('pointerup', () => setTimeout(() => pointerPlot = null, 400));
window.addEventListener('pointercancel', () => pointerPlot = null);
function plot(id, traces, layout = {}, { force = false, onclick } = {}) {
  const el = $(id); if (!el || !el.offsetParent && !document.fullscreenElement) return;
  if (!force && pointerPlot === el) return;
  const L = { ...baseLayout(), uirevision: id, ...layout };
  for (const k of Object.keys(L)) if (/^scene\d*$/.test(k)) { const cam = el._fullLayout?.[k]?.camera || cameras[id + k]; if (cam) L[k] = { ...L[k], camera: cam }; }
  if (!el._hooked) { el._hooked = true; el.addEventListener('pointerdown', () => pointerPlot = el); el.addEventListener('wheel', () => { pointerPlot = el; clearTimeout(el._wt); el._wt = setTimeout(() => { if (pointerPlot === el) pointerPlot = null; }, 600); }, { passive: true }); }
  /* on touch screens a 2-D drag scrolls the page instead of zooming the chart */
  if (touch()) L.dragmode = false;
  Plotly.react(el, traces, L, { displayModeBar: narrow() ? false : 'hover', responsive: true, displaylogo: false, scrollZoom: false, plotGlPixelRatio: Math.min(2, window.devicePixelRatio || 1), modeBarButtonsToRemove: ['sendDataToCloud', 'lasso2d', 'select2d'], toImageButtonOptions: { format: 'png', scale: 2, filename: id } });
  if (onclick && el._click !== true && el.on) { el._click = true; el.on('plotly_click', ev => el._onclick?.(ev)); }
  if (onclick) el._onclick = onclick;
}
function purgePlots(root) {
  root.querySelectorAll('.js-plotly-plot').forEach(el => {
    for (const k in el._fullLayout || {}) if (/^scene\d*$/.test(k)) { const sc = el._fullLayout[k]; cameras[el.id + k] = sc._scene?.getCamera?.() || sc.camera; }
    Plotly.purge(el); el._click = false;
  });
}
function emptyPlot(id, msg) { plot(id, [], { xaxis: { visible: false }, yaxis: { visible: false }, annotations: [{ text: msg, showarrow: false, xref: 'paper', yref: 'paper', x: .5, y: .5, font: { color: THEME.sub, size: 13 } }] }, { force: true }); }

/* ---- tables (textContent only: external names are never interpreted as HTML) ---- */
const tableSort = {};
function table(id, cols, rows, { onRow, selected, empty = 'No data', limit = 600 } = {}) {
  const host = $(id); if (!host) return;
  const sort = tableSort[id]; let data = rows;
  if (sort && cols[sort.i]) { const g = cols[sort.i].v; data = rows.slice().sort((a, b) => { const x = g(a), y = g(b); const nx = x === null || x === undefined || Number.isNaN(x), ny = y === null || y === undefined || Number.isNaN(y); if (nx || ny) return nx - ny; return (typeof x === 'string' ? x.localeCompare(y) : x - y) * sort.d; }); }
  const t = document.createElement('table'), hr = t.createTHead().insertRow();
  cols.forEach((c, i) => { const th = document.createElement('th'); th.textContent = c.h + (sort?.i === i ? (sort.d > 0 ? ' ▲' : ' ▼') : ''); th.tabIndex = 0; if (c.title) th.title = c.title; if (c.num) th.className = 'num';
    th.onclick = th.onkeydown = e => { if (e.type === 'keydown' && e.key !== 'Enter') return; tableSort[id] = { i, d: sort?.i === i ? -sort.d : 1 }; table(id, cols, rows, { onRow, selected, empty, limit }); }; hr.append(th); });
  const body = t.createTBody();
  for (const r of data.slice(0, limit)) {
    const tr = body.insertRow(); if (selected?.(r)) tr.className = 'sel';
    for (const c of cols) { const td = tr.insertCell(); if (c.num) td.className = 'num'; if (c.state) { const st = STATE[c.v(r)]; const sp = document.createElement('span'); sp.className = 'badge'; sp.style.setProperty('--c', st.color); sp.textContent = st.icon + ' ' + st.short; sp.title = st.label; td.append(sp); } else td.textContent = c.f ? c.f(r) : c.v(r); }
    if (onRow) { tr.classList.add('click'); tr.tabIndex = 0; tr.onclick = () => onRow(r); tr.onkeydown = e => { if (e.key === 'Enter') onRow(r); }; }
  }
  const top = host.scrollTop, left = host.scrollLeft;
  host.replaceChildren(t);
  if (!data.length) { const p = document.createElement('p'); p.className = 'empty'; p.textContent = empty; host.append(p); }
  if (data.length > limit) { const p = document.createElement('p'); p.className = 'empty'; p.textContent = `Showing ${limit} of ${data.length} rows — export CSV for all.`; host.append(p); }
  host.scrollTop = top; host.scrollLeft = left;
}
function kpis(id, list) {
  const host = $(id); if (!host) return;
  host.replaceChildren(...list.map(([label, value, sub]) => { const d = document.createElement('div'); d.className = 'kpi';
    for (const [c, x] of [['k-label', label], ['k-value', value], ['k-sub', sub || ' ']]) { const e = document.createElement('div'); e.className = c; e.textContent = x; d.append(e); } return d; }));
}

/* ---- parameter fields, bound to the settings object ---- */
const FIELDS = {
  'obs.address': ['Norwegian address (Kartverket lookup)', 'text'], 'obs.lat': ['Latitude °', 'num', { min: -90, max: 90, nullable: true }], 'obs.lon': ['Longitude °', 'num', { min: -180, max: 180, nullable: true }],
  'obs.altMode': ['Antenna height from', 'sel', [['auto', 'Terrain ground + AGL (when loaded)'], ['manual', 'Manual ellipsoid height']]], 'obs.alt': ['Ellipsoid height m (manual / fallback)', 'num', { min: -100, max: 10000 }],
  'obs.agl': ['Antenna height above ground m', 'num', { min: 0.5, max: 200 }], 'obs.datum': ['Ellipsoid − source height m', 'num', { min: -200, max: 200 }, 'Geoid separation. Take it from a verified geoid model; 0 keeps source heights.'],
  'time.hours': ['Prediction window h', 'num', { min: 1, max: 168 }], 'time.step': ['Sample step s', 'num', { min: 1, max: 120 }],
  'mask.minEl': ['Minimum elevation °', 'num', { min: 0, max: 89 }],
  'mask.source': ['Horizon source', 'sel', [['soapy', 'soapy_power published mask'], ['auto', 'Auto: computed terrain, else profile'], ['manual', 'Assumed 8-sector profile'], ['flat', 'Flat geometric horizon'], ['grid', 'Imported grid (Grid lab)']]],
  'mask.domExclude': ['Ignore surface model within m', 'num', { min: 0, max: 200 }, 'Keeps your own roof or mast from filling the whole sky.'], 'mask.refraction': ['Effective Earth radius factor k', 'num', { min: 1, max: 2 }, '1 = straight ray; 4/3 = standard refraction.'],
  'rf.band': ['Band preset', 'sel', [['145,144,146', 'VHF · 2 m'], ['435,430,440', 'UHF · 70 cm'], ['137,137,138', 'Weather 137 MHz'], ['2250,2200,2300', 'S-band'], ['0,0,0', 'Custom']]],
  'rf.freq': ['Frequency MHz', 'num', { min: 1, max: 100000 }], 'rf.lo': ['Band low MHz', 'num', { min: 1, max: 100000 }], 'rf.hi': ['Band high MHz', 'num', { min: 1, max: 100000 }],
  'rf.filter': ['Satellite filter', 'sel', [['all', 'All (frequency may be unknown)'], ['known', 'Only known downlinks in band']]], 'rf.perSat': ['Use each satellite’s catalogued downlink', 'chk'],
  'rf.eirp': ['TX EIRP dBm', 'num', { min: -50, max: 120 }], 'rf.nf': ['Receiver noise figure dB', 'num', { min: 0, max: 30 }], 'rf.bw': ['Bandwidth Hz', 'num', { min: 1, max: 1e9 }], 'rf.cable': ['Cable loss dB', 'num', { min: 0, max: 60 }], 'rf.thr': ['Decode threshold SNR dB', 'num', { min: -30, max: 60 }],
  'noise.taMode': ['Antenna temperature', 'sel', [['sky', 'Integrated sky + ground model'], ['manual', 'Fixed value']]], 'noise.ta': ['Fixed T antenna K', 'num', { min: 1, max: 100000 }], 'noise.ground': ['Ground / cable K', 'num', { min: 0, max: 1000 }], 'noise.air': ['Atmosphere K', 'num', { min: 0, max: 400 }],
  'noise.atmos': ['Zenith atmospheric loss dB', 'num', { min: 0, max: 30 }], 'noise.iono': ['Ionospheric loss dB', 'num', { min: 0, max: 60 }], 'noise.rfi': ['Interference (equivalent K)', 'num', { min: 0, max: 1e8 }], 'noise.tec': ['Slant TEC TECU', 'num', { min: 0, max: 500 }], 'noise.mag': ['Line-of-sight B µT', 'num', { min: -100, max: 100 }],
  'pol.hand': ['RX handedness', 'sel', [['RHCP', 'RHCP'], ['LHCP', 'LHCP']]], 'pol.tx': ['TX polarisation', 'sel', [['unknown', 'Unknown (−3 dB mean)'], ['RHCP', 'RHCP'], ['LHCP', 'LHCP'], ['linear', 'Linear']]], 'pol.angle': ['Linear angle °', 'num', { min: -360, max: 360 }], 'pol.ar': ['Axial ratio dB', 'num', { min: 0, max: 40 }],
  'ant.source': ['Pattern source', 'sel', [['analytic', 'Analytic model'], ['imported', 'Imported measured / solver JSON']]],
  'ant.kappa': ['North focus κ', 'range', { min: 0, max: 4, step: .1 }], 'ant.beta': ['Axial focus β', 'range', { min: 0, max: 5, step: .1 }], 'ant.heading': ['Heading °', 'range', { min: 0, max: 359, step: 1 }], 'ant.tilt': ['Tilt toward heading °', 'range', { min: -90, max: 90, step: 1 }],
  'ant.hole': ['Axial depression dB', 'num', { min: 0, max: 60 }], 'ant.width': ['Depression width °', 'num', { min: 1, max: 90 }], 'ant.eta': ['Efficiency %', 'num', { min: 1, max: 100 }],
  'tle.group': ['Catalogue scope', 'sel', [['downlinks', 'SatNOGS downlinks'], ['band', 'Downlinks in the RF band'], ['all', 'Every cached element set']]]
};
const getK = k => { const [g, n] = k.split('.'); return S[g][n]; };
function setK(k, v) {
  const [g, n] = k.split('.'); if (S[g][n] === v) return; S[g][n] = v;
  if (k === 'rf.band') { const [f, lo, hi] = v.split(',').map(Number); if (f) { S.rf.freq = f; S.rf.lo = lo; S.rf.hi = hi; } }
  if (k === 'rf.freq' || k === 'rf.lo' || k === 'rf.hi') S.rf.band = FIELDS['rf.band'][2].map(o => o[0]).find(b => b === [S.rf.freq, S.rf.lo, S.rf.hi].join(',')) || '0,0,0';
  if (k === 'obs.lat' || k === 'obs.lon') { App.terrain.rasters = []; App.terrain.site = null; App.terrain.horizon = null; App.terrain.status = 'Terrain not loaded for this position';
    if (fin(S.obs.lat) && fin(S.obs.lon)) moveObserver(S.obs.lat, S.obs.lon).catch(e => toast(e.message, 'warning')); }
  /* the host catalogue follows the scope and, for the band scope, the RF band */
  if (k === 'tle.group' || (S.tle.group === 'band' && ['rf.band', 'rf.freq', 'rf.lo', 'rf.hi'].includes(k))) { clearTimeout(setK.catalog); setK.catalog = setTimeout(() => fetchElements(true).catch(e => toast(e.message, 'warning')), 800); }
  if (['obs.agl', 'mask.domExclude', 'mask.refraction'].includes(k) && App.terrain.site) computeHorizon();
  saveSettings(); syncFields(); Bus.emit('param', k);
  if (g !== 'tle' && k !== 'time.speed') invalidate(g === 'ant' ? 350 : 200);
}
function fieldHTML(k) {
  const [label, type, o, help] = FIELDS[k], tip = help ? ` title="${help}"` : '';
  if (type === 'sel') return `<label class="f"${tip}><span>${label}</span><select data-k="${k}">${o.map(([v, t]) => `<option value="${v}">${t}</option>`).join('')}</select></label>`;
  if (type === 'chk') return `<label class="f chk"${tip}><input type="checkbox" data-k="${k}"><span>${label}</span></label>`;
  if (type === 'range') return `<label class="f"${tip}><span>${label} <output data-o="${k}"></output></span><input type="range" data-k="${k}" min="${o.min}" max="${o.max}" step="${o.step}"></label>`;
  return `<label class="f"${tip}><span>${label}</span><input type="${type === 'text' ? 'text' : 'number'}" step="any" data-k="${k}"${o ? ` min="${o.min}" max="${o.max}"` : ''}></label>`;
}
const fields = (...keys) => `<div class="fields">${keys.map(fieldHTML).join('')}</div>`;
function syncFields() {
  document.querySelectorAll('[data-k]').forEach(el => { const v = getK(el.dataset.k); if (el.type === 'checkbox') el.checked = !!v; else if (el !== document.activeElement || el.tagName === 'SELECT') el.value = v ?? ''; });
  document.querySelectorAll('[data-o]').forEach(el => el.textContent = getK(el.dataset.o));
}
function bindFields() {
  document.addEventListener('input', e => { const k = e.target.dataset?.k; if (k && e.target.type === 'range') document.querySelectorAll(`[data-o="${k}"]`).forEach(o => o.textContent = e.target.value); });
  document.addEventListener('change', e => {
    const el = e.target, k = el.dataset?.k; if (!k) return;
    const [, type, o] = FIELDS[k]; let v;
    if (type === 'chk') v = el.checked; else if (type === 'sel' || type === 'text') v = el.value;
    else {
      if (el.value.trim() === '' && o.nullable) v = null;
      else { v = Number(el.value); if (el.value.trim() === '' || !fin(v) || v < o.min || v > o.max) { toast(`${FIELDS[k][0]}: enter a value between ${o.min} and ${o.max}`, 'warning'); el.blur(); el.value = getK(k) ?? ''; return; } }
    }
    setK(k, v);
  });
  syncFields();
}
const card = (title, body, { id, full = true, cls = '', tools = '' } = {}) => `<section class="card ${cls}"${id ? ` id="${id}"` : ''}><header><h2>${title}</h2><div class="tools">${tools}${full ? '<button class="ghost" data-full title="Fullscreen" aria-label="Fullscreen">⛶</button>' : ''}</div></header>${body}</section>`;
const plotDiv = (id, h = 420) => `<div class="plot" id="${id}" style="height:${h}px"></div>`;
const sel = (id, label, opts, val) => `<label class="f inline"><span>${label}</span><select id="${id}">${opts.map(([v, t]) => `<option value="${v}"${v === val ? ' selected' : ''}>${t}</option>`).join('')}</select></label>`;
const guard = fn => async (...a) => { try { await fn(...a); } catch (e) { console.warn(e); toast(e.message, 'critical'); } };
const Views = [];
const view = v => Views.push(v);

/* ===== shared plot builders ===== */
function skyPolar(id, { height, compact = false } = {}) {
  const obs = observer(); if (!obs) return emptyPlot(id, 'Set the observer position in Setup');
  const R = el => clamp(90 - el, 0, 90), az = Array.from({ length: 361 }, (_, i) => i);
  const traces = [
    { type: 'scatterpolar', mode: 'lines', theta: az, r: az.map(() => 90), line: { width: 0 }, hoverinfo: 'skip', showlegend: false },
    { type: 'scatterpolar', mode: 'lines', theta: az, r: az.map(a => R(maskAt(a * D) / D)), fill: 'tonext', fillcolor: 'rgba(125,122,76,.28)', line: { color: '#a8906a', width: 1.5 }, name: 'Mask', hovertemplate: 'Az %{theta:.0f}° mask %{customdata:.1f}°<extra></extra>', customdata: az.map(a => maskAt(a * D) / D) }];
  if (App.terrain.horizon && maskSource() !== 'terrain') traces.push({ type: 'scatterpolar', mode: 'lines', theta: az, r: az.map(a => R(profileAt(App.terrain.horizon.el, a * D))), line: { color: '#00a888', width: 1, dash: 'dot' }, name: 'Terrain horizon', hoverinfo: 'skip' });
  const p = selectedPass();
  if (p) {
    const vis = p.samples;
    traces.push({ type: 'scatterpolar', mode: 'lines', theta: vis.map(s => s.az / D), r: vis.map(s => R(s.el / D)), line: { color: THEME.accent, width: 3 }, name: p.name + ' pass', customdata: vis.map(s => [hms(s.t), s.el / D]), hovertemplate: '%{customdata[0]} UTC<br>Az %{theta:.1f}° El %{customdata[1]:.1f}°<extra></extra>' });
    const marks = [[p.samples[0], 'AOS'], [p.samples.reduce((a, b) => b.el > a.el ? b : a), 'TCA'], [p.samples.at(-1), 'LOS']];
    traces.push({ type: 'scatterpolar', mode: 'markers+text', theta: marks.map(m => m[0].az / D), r: marks.map(m => R(m[0].el / D)), text: marks.map(m => m[1] + ' ' + hms(m[0].t).slice(0, 5)), textposition: 'top center', textfont: { size: 10, color: THEME.sub }, marker: { color: THEME.accent, size: 7, symbol: 'diamond' }, hoverinfo: 'text', showlegend: false });
  }
  for (const [key, st] of Object.entries(STATE)) {
    if (key === 'earth') continue;
    const l = App.now.filter(s => s.state === key && s.el >= 0); if (!l.length) continue;
    traces.push({ type: 'scatterpolar', mode: compact || l.length > 25 ? 'markers' : 'markers+text', name: st.short, theta: l.map(s => s.az / D), r: l.map(s => R(s.el / D)), text: l.map(s => s.name), textposition: 'bottom center', textfont: { size: 9, color: THEME.sub },
      marker: { color: st.color, symbol: key === 'clear' ? 'circle' : key === 'unverified' ? 'circle-open-dot' : key === 'terrain' ? 'triangle-up' : 'triangle-down-open', size: l.map(s => s.id === App.selected ? 15 : 9), line: { width: l.map(s => s.id === App.selected ? 2 : 0), color: '#fff' } },
      customdata: l.map(s => [s.id, s.el / D, s.range, s.dopp / 1000, fx(s.snr, 1)]), hovertemplate: '<b>%{text}</b><br>Az %{theta:.1f}° El %{customdata[1]:.1f}°<br>%{customdata[2]:.0f} km · Doppler %{customdata[3]:.2f} kHz<br>SNR %{customdata[4]} dB<extra></extra>' });
  }
  plot(id, traces, { margin: { l: 34, r: 34, t: 26, b: 30 }, polar: { bgcolor: '#0d1928', angularaxis: { rotation: 90, direction: 'clockwise', tickmode: 'array', tickvals: [0, 45, 90, 135, 180, 225, 270, 315], ticktext: ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'], gridcolor: THEME.grid, linecolor: THEME.axis, tickfont: { color: THEME.text, size: 12 } }, radialaxis: { range: [0, 90], tickvals: [0, 30, 60, 90], ticktext: ['90°', '60°', '30°', '0°'], gridcolor: THEME.grid, tickfont: { color: THEME.muted, size: 9 }, angle: 22 } }, showlegend: !compact, legend: { orientation: 'h', y: -0.08, font: { size: 10, color: THEME.sub } } },
    { onclick: ev => { const c = ev.points[0]?.customdata; if (Array.isArray(c) && typeof c[0] === 'string' && App.sats.some(s => s.id === c[0])) selectSat(c[0]); } });
}
const seqColor = t => { t = clamp(t, 0, 1); let i = 1; while (i < SEQ.length - 1 && SEQ[i][0] < t) i++; const [a, ca] = SEQ[i - 1], [b, cb] = SEQ[i], u = (t - a) / (b - a), h = c => [1, 3, 5].map(k => parseInt(c.slice(k, k + 2), 16)), x = h(ca), y = h(cb); return `rgb(${x.map((v, k) => Math.round(v + (y[k] - v) * u)).join(',')})`; };
const PASS_METRIC = { maxEl: ['Max elevation °', p => p.maxEl], peakSnr: ['Peak SNR dB', p => p.peakSnr], decode: ['Expected decodable s', p => p.decode], minRange: ['Closest range km', p => p.minRange], clear: ['Terrain-clear %', p => p.clear], sunlit: ['Sunlit %', p => p.sunlit] };
function gantt(id, passes, metric = 'maxEl', height) {
  if (!passes.length) return emptyPlot(id, App.computing ? 'Computing passes…' : 'No passes in this window');
  const [label, get] = PASS_METRIC[metric], vals = passes.map(get).filter(fin), lo = Math.min(...vals), hi = Math.max(...vals);
  const names = [...new Map(passes.map(p => [p.id, p.name])).entries()].slice(0, 80), idx = new Map(names.map(([id], i) => [id, i]));
  const shown = passes.filter(p => idx.has(p.id));
  const h = height || clamp(names.length * 17 + 80, 220, 1400), el = $(id); if (el) el.style.height = h + 'px';
  const traces = [{ type: 'bar', orientation: 'h', base: shown.map(p => new Date(p.aos).toISOString()), x: shown.map(p => p.los - p.aos), y: shown.map(p => idx.get(p.id)), width: .72,
    marker: { color: shown.map(p => fin(get(p)) ? seqColor((get(p) - lo) / ((hi - lo) || 1)) : '#55616e'), line: { width: shown.map(p => p.key === App.selPass ? 2 : 0), color: '#fff' } },
    customdata: shown.map(p => [p.key, p.name, hms(p.aos), hms(p.los), dur(p.dur), p.maxEl, fx(get(p), 1)]), hovertemplate: '<b>%{customdata[1]}</b><br>%{customdata[2]} → %{customdata[3]} UTC (%{customdata[4]})<br>Max el %{customdata[5]:.1f}°<br>' + label + ': %{customdata[6]}<extra></extra>', showlegend: false, textposition: 'none' },
    { type: 'scatter', x: [null], y: [null], mode: 'markers', marker: { colorscale: SEQ, cmin: lo, cmax: hi || 1, color: [lo], showscale: !narrow(), colorbar: { title: { text: label, side: 'right' }, thickness: 10, tickfont: { color: THEME.sub } } }, hoverinfo: 'skip', showlegend: false }];
  plot(id, traces, { height: el?.closest('.card:fullscreen') ? undefined : h, margin: { l: narrow() ? 76 : 120, r: narrow() ? 8 : 70, t: 10, b: 44 }, barmode: 'overlay', xaxis: axis('UTC', { type: 'date', range: [new Date(App.window.t0).toISOString(), new Date(App.window.t1).toISOString()] }), yaxis: axis('', { tickvals: names.map((_, i) => i), ticktext: names.map(n => n[1]), range: [names.length - .4, -.6], zeroline: false }), shapes: nowLine() },
    { onclick: ev => { const c = ev.points[0]?.customdata; if (c) { const p = App.passes.find(p => p.key === c[0]); if (p) selectSat(p.id, p.key); } } });
}
const nowLine = (x = new Date(App.t).toISOString()) => [{ type: 'line', x0: x, x1: x, y0: 0, y1: 1, yref: 'paper', line: { color: '#fbb315', width: 1.5, dash: 'dot' } }];
const moveNow = (id, x) => { const el = $(id); if (el?._fullLayout && pointerPlot !== el) Plotly.relayout(el, { shapes: nowLine(x) }); };

const LIVE_COLS = [
  { h: 'Satellite', v: s => s.name }, { h: 'State', v: s => s.state, state: true }, { h: 'Az °', num: 1, v: s => s.az / D, f: s => `${fx(s.az / D, 1)} ${compass(s.az / D)}` }, { h: 'El °', num: 1, v: s => s.el / D, f: s => fx(s.el / D, 1) },
  { h: 'Range km', num: 1, v: s => s.range, f: s => fx(s.range, 0) }, { h: 'Doppler kHz', num: 1, v: s => s.dopp, f: s => fx(s.dopp / 1000, 2) }, { h: 'SNR dB', num: 1, v: s => s.snr, f: s => fx(s.snr, 1) }];

/* ===== Mission ===== */
view({ id: 'mission', name: 'Mission', icon: '◎',
  html: () => `<div class="kpis" id="mKpi"></div><div class="grid two">${card('Sky now', plotDiv('mSky', 520))}${card('Satellites above the horizon', '<div class="scroll" id="mLive" style="height:520px"></div>', { full: false })}</div>
  ${card('Upcoming passes', '<div class="toolbar"><button id="mScan" class="primary">Scan the selected pass with soapy_power…</button>' + iqControls('mIq') + '</div><div class="scroll" id="mNext" style="max-height:320px"></div>', { full: false })}${card('Next 6 hours', plotDiv('mGantt', 300))}`,
  init() { $('mScan').onclick = guard(() => (window.top || window).location.assign(passScanLink(selectedPass()))); wireIq('mIq'); },
  render() { this.tick(true); this.timeline(); },
  timeline() { const a = App.t, b = a + 6 * 3600000; if (!App.window) return emptyPlot('mGantt', 'Waiting for orbital data'); const l = App.passes.filter(p => p.los > a && p.aos < b).sort((x, y) => y.maxEl - x.maxEl).slice(0, 40); gantt('mGantt', l.sort((x, y) => x.aos - y.aos), 'maxEl'); const el = $('mGantt'); if (el?._fullLayout && l.length) Plotly.relayout(el, { 'xaxis.range': [new Date(a - 600000).toISOString(), new Date(b).toISOString()] }); this.at = a; },
  tick(force) {
    const up = App.now.filter(s => s.el >= 0), good = App.now.filter(isUp), next = App.passes.find(p => p.aos > App.t), p = selectedPass(), cur = App.now.find(s => s.id === App.selected);
    kpis('mKpi', [
      ['Usable now', String(good.length), `${up.length} above horizon · ${App.now.length} tracked`],
      ['Next acquisition', next ? dur((next.aos - App.t) / 1000) : '—', next ? `${next.name} · max ${fx(next.maxEl, 0)}°` : 'none in window'],
      ['Selected', p ? p.name : '—', p ? `${App.t < p.aos ? 'AOS in ' + dur((p.aos - App.t) / 1000) : App.t <= p.los ? 'LOS in ' + dur((p.los - App.t) / 1000) : 'pass ended'} · max ${fx(p.maxEl, 0)}°` : 'pick a satellite'],
      ['Selected SNR', cur && cur.el > 0 ? fx(cur.snr, 1) + ' dB' : '—', cur ? `El ${fx(cur.el / D, 1)}° · ${fx(cur.dopp / 1000, 2)} kHz` : ''],
      ['System noise', good[0] ? fx(good[0].tsys, 0) + ' K' : cur?.tsys ? fx(cur.tsys, 0) + ' K' : '—', `${S.rf.freq} MHz · BW ${S.rf.bw} Hz`],
      ['Horizon', { flat: 'Flat', manual: 'Assumed', terrain: 'Terrain', grid: 'Grid' }[maskSource()], MASK_LABEL[maskSource()]]]);
    skyPolar('mSky');
    table('mLive', LIVE_COLS, up.slice().sort((a, b) => b.el - a.el), { onRow: s => selectSat(s.id), selected: s => s.id === App.selected, empty: App.sats.length ? 'Nothing above the horizon right now' : 'No orbital elements loaded — open Setup' });
    table('mNext', PASS_COLS, App.passes.filter(p => p.los >= App.t).slice(0, 25), { onRow: p => selectSat(p.id, p.key), selected: p => p.key === App.selPass, empty: App.computing ? 'Computing…' : 'No upcoming passes' });
    if (!force && Math.abs(App.t - (this.at || 0)) > 120000) this.timeline(); else if (!force) moveNow('mGantt');
  }
});

/* ===== Passes ===== */
const PASS_COLS = [
  { h: 'Satellite', v: p => p.name }, { h: 'AOS UTC', v: p => p.aos, f: p => isoS(p.aos).slice(5) + (p.openStart ? ' ◂' : '') }, { h: 'TCA', v: p => p.tca, f: p => hms(p.tca) }, { h: 'LOS', v: p => p.los, f: p => (isoS(p.los).slice(0, 10) === isoS(p.aos).slice(0, 10) ? hms(p.los) : isoS(p.los).slice(5)) + (p.openEnd ? ' ▸' : '') }, { h: 'Duration', num: 1, v: p => p.dur, f: p => dur(p.dur) },
  { h: 'Max el °', num: 1, v: p => p.maxEl, f: p => fx(p.maxEl, 1) }, { h: 'Az AOS→TCA→LOS', v: p => p.azAos, f: p => `${compass(p.azAos)} → ${compass(p.azTca)} → ${compass(p.azLos)}` }, { h: 'Min km', num: 1, v: p => p.minRange, f: p => fx(p.minRange, 0) },
  { h: 'Peak SNR', num: 1, v: p => p.peakSnr, f: p => fx(p.peakSnr, 1) }, { h: 'Decode s', num: 1, v: p => p.decode, f: p => fx(p.decode, 0), title: 'Expected decodable seconds from the logistic decode proxy' }, { h: 'Δ Doppler kHz', num: 1, v: p => p.dopSpan, f: p => fx(p.dopSpan, 2) }, { h: 'Clear %', num: 1, v: p => p.clear, f: p => fx(p.clear, 0) }, { h: 'Sunlit %', num: 1, v: p => p.sunlit, f: p => fx(p.sunlit, 0) }, { h: 'TLE age d', num: 1, v: p => p.age, f: p => fx(p.age, 1) }];
/* Raw IQ for the selected pass: the console plans and validates the recording, the operator confirms, the runner records it. */
const iqControls = id => `<label class="f inline"><span>IQ s</span><input id="${id}Sec" type="number" min="5" max="600" value="30" style="width:64px"></label><label class="f inline"><span>Baud</span><input id="${id}Baud" type="number" min="100" max="100000" value="9600" style="width:76px"></label><button id="${id}Rec" title="Record raw IQ of the selected pass transmitter on the receiver host">Record IQ…</button>`;
async function recordPassIq(p, baud, seconds) {
  if (!p) throw Error('Select a pass first');
  if (p.los <= Date.now() + 60000) throw Error('That pass has ended; pick an upcoming or current one');
  const freq_hz = Math.round(satFreq(p.id) * 1e6), norad = Number(p.id);
  if (!Number.isInteger(norad)) throw Error('This pass has no NORAD number');
  const plan = await Soapy.post('/api/iq/plan', { freq_hz, baud: Number(baud), seconds: Number(seconds), norad, label: String(p.name || '').slice(0, 60) });
  const text = `Record ${seconds} s of raw IQ from ${p.name} at ${(freq_hz / 1e6).toFixed(4)} MHz?\n${(plan.output_rate_hz / 1e3).toFixed(1)} kS/s, ${(plan.output_samples * 8 / 1e6).toFixed(1)} MB. The receiver is held for the whole recording; nothing else can use it meanwhile.`;
  if (!confirm(text)) { toast('IQ recording cancelled; nothing queued'); return; }
  await Soapy.post('/api/expert', { command: plan.command, values: plan.values, runtime: plan.runtime, seconds: plan.seconds, anti_spur: false });
  toast('IQ recording queued. Decode it in the console (SatNOGS → Raw IQ recordings).', 'info');
}
function wireIq(id) { $(id + 'Rec').onclick = guard(() => recordPassIq(selectedPass(), $(id + 'Baud').value, $(id + 'Sec').value)); }

/* soapy_power console link for a pass: a custom satellite band around the catalogued downlinks (Doppler + 10 kHz
   margin), starting 2 min before AOS and ending 1 min after LOS. The console opens its scan dialog prefilled; nothing
   is queued until the operator starts it there. */
function passScanLink(p) {
  if (!p) throw Error('Select a pass first');
  const now = Date.now();
  if (p.los <= now + 60000) throw Error('That pass has ended; pick an upcoming one');
  const known = bandMatches(p.id).length ? bandMatches(p.id) : (App.transmitters.get(p.id) || []);
  const doppler = p.samples.reduce((a, s) => Math.max(a, Math.abs(s.dopp || 0)), 0) / 1e6;
  const pad = doppler + 0.01, f = satFreq(p.id);
  const ranges = (known.length ? known.map(r => [r[0], r[1]]) : [[f, f]])
    .map(([lo, hi]) => [Math.max(70, Math.min(lo, hi) - pad), Math.min(6000, Math.max(lo, hi) + pad)]).filter(([lo, hi]) => hi > lo).sort((a, b) => a[0] - b[0]);
  const merged = [];
  for (const r of ranges) { const last = merged.at(-1); if (last && r[0] <= last[1]) last[1] = Math.max(last[1], r[1]); else merged.push(r.slice()); }
  if (!merged.length) throw Error('No downlink of this satellite lies within the receiver range 70–6000 MHz');
  if (merged.length > 24) throw Error('This satellite lists more than 24 separate downlinks; narrow the RF band in Setup');
  const start = p.aos - 120000 > now + 90000 ? p.aos - 120000 : null, from = start ?? now;
  const plan = { workflow: 'satellite', plan: 'custom', bands: merged.map(([lo, hi]) => `${+lo.toFixed(4)}-${+hi.toFixed(4)}`).join(','),
    duration_s: Math.max(60, Math.min(14400, Math.ceil((p.los - from) / 1000) + 60)), rate_msps: 2, dither_khz: 300, dwell_s: 0.5,
    label: `${cleanName(p.name)} (NORAD ${p.id}) · AOS ${isoS(p.aos)} UTC · max ${fx(p.maxEl, 0)}°${known.length ? '' : ' · no catalogued downlink: using the RF centre frequency'}` };
  if (start !== null) plan.start_at_ms = start;
  return '/#scan=' + encodeURIComponent(JSON.stringify(plan));
}
function filteredPasses() { const m = +$('paMin').value || 0, q = $('paQ').value.trim().toLowerCase(), future = $('paFuture').checked; return App.passes.filter(p => p.maxEl >= m && (!q || p.name.toLowerCase().includes(q) || p.id.includes(q)) && (!future || p.los >= App.t)); }
const SAMPLE_COLS = ['t', 'az', 'el', 'range', 'rate', 'f', 'dopp', 'fspl', 'gain', 'pol', 'atm', 'iono', 'diff', 'fres', 'ta', 'tsys', 'noise', 'gt', 'snr', 'far', 'delay', 'lat', 'lon', 'alt', 'sunlit', 'state'];
function exportSamples(list, name) {
  if (!list.length) throw Error('Nothing to export — compute passes first');
  const head = ['name', 'norad', 'utc', 'az_deg', 'el_deg', 'range_km', 'range_rate_km_s', 'freq_mhz', 'doppler_hz', 'fspl_db', 'gain_dbi', 'pol_loss_db', 'atm_db', 'iono_db', 'diffraction_db', 'fresnel_ratio', 't_antenna_k', 't_system_k', 'noise_dbm', 'gt_db_k', 'snr_db', 'faraday_deg', 'iono_delay_ns', 'sub_lat', 'sub_lon', 'altitude_km', 'sunlit', 'state'];
  download(name, toCSV([head, ...list.map(s => [s.name, s.id, ...SAMPLE_COLS.map(k => k === 't' ? new Date(s.t).toISOString() : k === 'az' || k === 'el' ? s[k] / D : k === 'fres' && !fin(s[k]) ? '' : s[k])])]));
}
view({ id: 'passes', name: 'Passes', icon: '◷',
  html: () => `<div class="toolbar"><label class="f inline"><span>Min peak elevation °</span><input id="paMin" type="number" min="0" max="89" value="0"></label><label class="f inline"><span>Search</span><input id="paQ" type="search" placeholder="name or NORAD"></label><label class="f inline chk"><input id="paFuture" type="checkbox"><span>Upcoming only</span></label>${sel('paMetric', 'Colour by', Object.entries(PASS_METRIC).map(([k, v]) => [k, v[0]]), 'maxEl')}<span class="grow"></span><button id="paCsv">Passes CSV</button><button id="paSamples">All samples CSV</button><button id="paSel">Selected pass CSV</button><button id="paScan" class="primary">Scan selected pass…</button>${iqControls('paIq')}</div>
  ${card('Pass timeline', '<div class="scroll" style="max-height:620px">' + plotDiv('paGantt', 420) + '</div>')}${card('Pass table', '<div class="scroll" id="paTable" style="max-height:520px"></div>', { full: false })}${card('Satellite summary', '<div class="scroll" id="paSum" style="max-height:360px"></div>', { full: false })}`,
  init() {
    for (const i of ['paMin', 'paQ', 'paFuture', 'paMetric']) $(i).addEventListener('input', () => this.render());
    $('paCsv').onclick = guard(() => { const l = filteredPasses(); if (!l.length) throw Error('No passes to export'); download('passes.csv', toCSV([['name', 'norad', 'aos_utc', 'tca_utc', 'los_utc', 'duration_s', 'max_el_deg', 'az_aos', 'az_tca', 'az_los', 'min_range_km', 'peak_snr_db', 'decode_s', 'doppler_span_khz', 'clear_pct', 'sunlit_pct', 'tle_age_days'], ...l.map(p => [p.name, p.id, new Date(p.aos).toISOString(), new Date(p.tca).toISOString(), new Date(p.los).toISOString(), p.dur, p.maxEl, p.azAos, p.azTca, p.azLos, p.minRange, p.peakSnr, p.decode, p.dopSpan, p.clear, p.sunlit, p.age])])); });
    $('paSamples').onclick = guard(() => exportSamples(App.samples, 'samples.csv'));
    $('paSel').onclick = guard(() => exportSamples(selectedPass()?.samples || [], 'pass.csv'));
    $('paScan').onclick = guard(() => (window.top || window).location.assign(passScanLink(selectedPass())));
    wireIq('paIq');
  },
  render() {
    const l = filteredPasses(); gantt('paGantt', l, $('paMetric').value);
    table('paTable', PASS_COLS, l, { onRow: p => selectSat(p.id, p.key), selected: p => p.key === App.selPass, empty: App.computing ? 'Computing…' : 'No passes match' });
    const by = new Map(); for (const p of l) { let r = by.get(p.id); if (!r) by.set(p.id, r = { id: p.id, name: p.name, n: 0, max: -9, total: 0, snr: null, decode: 0, age: p.age }); r.n++; r.max = Math.max(r.max, p.maxEl); r.total += p.dur; r.decode += p.decode || 0; if (p.peakSnr !== null) r.snr = Math.max(r.snr ?? -999, p.peakSnr); }
    table('paSum', [{ h: 'Satellite', v: r => r.name }, { h: 'NORAD', v: r => r.id }, { h: 'Passes', num: 1, v: r => r.n }, { h: 'Visible time', num: 1, v: r => r.total, f: r => dur(r.total) }, { h: 'Max el °', num: 1, v: r => r.max, f: r => fx(r.max, 1) }, { h: 'Peak SNR dB', num: 1, v: r => r.snr, f: r => fx(r.snr, 1) }, { h: 'Decode s', num: 1, v: r => r.decode, f: r => fx(r.decode, 0) }, { h: 'TLE age d', num: 1, v: r => r.age, f: r => fx(r.age, 1) }], [...by.values()], { onRow: r => selectSat(r.id), selected: r => r.id === App.selected });
  },
  tick() { moveNow('paGantt'); }
});

/* ===== Dimensions: every variable of the sample cube, linked views ===== */
const enu = s => { const h = s.range * Math.cos(s.el); return [h * Math.sin(s.az), h * Math.cos(s.az), s.range * Math.sin(s.el)]; };
const DIMS = {
  t: ['Time (min from window start)', s => (s.t - App.window.t0) / 60000], az: ['Azimuth °', s => s.az / D], el: ['Elevation °', s => s.el / D], range: ['Slant range km', s => s.range],
  E: ['East km', s => enu(s)[0]], N: ['North km', s => enu(s)[1]], U: ['Up km', s => enu(s)[2]], lat: ['Sub-satellite latitude °', s => s.lat], lon: ['Sub-satellite longitude °', s => s.lon], alt: ['Altitude km', s => s.alt],
  rate: ['Range rate km/s', s => s.rate], dopp: ['Doppler kHz', s => s.dopp / 1000], f: ['Frequency MHz', s => s.f], fspl: ['Free-space loss dB', s => s.fspl], gain: ['Antenna gain dBi', s => s.gain], pol: ['Polarisation loss dB', s => s.pol],
  atm: ['Atmospheric loss dB', s => s.atm], iono: ['Ionospheric loss dB', s => s.iono], diff: ['Diffraction loss dB', s => s.diff], fres: ['Fresnel clearance ratio', s => fin(s.fres) ? clamp(s.fres, -20, 20) : null], obstacle: ['Obstacle distance km', s => fin(s.obstacle) ? s.obstacle / 1000 : null],
  ta: ['Antenna temperature K', s => s.ta], tsys: ['System temperature K', s => s.tsys], noise: ['Noise power dBm', s => s.noise], gt: ['G/T dB/K', s => s.gt], snr: ['SNR dB', s => s.snr], far: ['Faraday rotation °', s => s.far], delay: ['Ionospheric delay ns', s => s.delay], sunlit: ['Sunlit (0/1)', s => +s.sunlit]
};
const DIM_OPTS = Object.entries(DIMS).map(([k, v]) => [k, v[0]]);
const PRESETS = { link: ['Link budget space', 'el', 'range', 'snr', 'gain'], space: ['Space-time (East, North, time)', 'E', 'N', 't', 'snr'], sky: ['Local sky volume (ENU km)', 'E', 'N', 'U', 'dopp'], doppler: ['Doppler signature', 't', 'dopp', 'el', 'range'], rf: ['Noise & gain', 'az', 'el', 'tsys', 'gain'], ground: ['Ground position & altitude', 'lon', 'lat', 'alt', 'el'] };
const SERIES = ['el', 'az', 'range', 'rate', 'dopp', 'fspl', 'gain', 'pol', 'atm', 'diff', 'tsys', 'snr'];
function scopeSamples(scope) {
  if (scope === 'pass') return selectedPass()?.samples || [];
  if (scope === 'sat') return App.samples.filter(s => s.id === App.selected);
  return App.samples;
}
const thin = (l, n) => l.length <= n ? l : l.filter((_, i) => i % Math.ceil(l.length / n) === 0);
view({ id: 'dims', name: 'Dimensions', icon: '✦',
  html: () => card('Selected pass · every link variable against time', '<p class="note" id="dSerNote"></p>' + plotDiv('dSeries', 760)) +
    card('Hyperspace explorer · choose any five dimensions', `<div class="toolbar">${sel('dPreset', 'Preset', Object.entries(PRESETS).map(([k, v]) => [k, v[0]]), 'link')}${sel('dX', 'X', DIM_OPTS, 'el')}${sel('dY', 'Y', DIM_OPTS, 'range')}${sel('dZ', 'Z', DIM_OPTS, 'snr')}${sel('dC', 'Colour', DIM_OPTS, 'gain')}${sel('dS', 'Size', [['none', 'Constant'], ...DIM_OPTS], 'none')}${sel('dScope', 'Samples', [['all', 'All passes'], ['sat', 'Selected satellite'], ['pass', 'Selected pass']], 'all')}</div>${plotDiv('dCube', 640)}<p class="note" id="dCubeNote"></p>`) +
    card('Parallel coordinates · drag along any axis to filter', `<div class="toolbar">${sel('dPmode', 'Rows', [['passes', 'One line per pass'], ['samples', 'One line per sample']], 'passes')}${sel('dPc', 'Colour', DIM_OPTS.concat([['maxEl', 'Max elevation']]), 'maxEl')}</div>${plotDiv('dPar', 480)}`) +
    `<div class="grid two">${card('Sky map · azimuth × elevation', `<div class="toolbar">${sel('dHm', 'Value', [['count', 'Dwell time (samples)'], ...DIM_OPTS.filter(([k]) => !['az', 'el', 't'].includes(k))], 'count')}</div>${plotDiv('dHeat', 440)}`)}${card('Correlation between dimensions', plotDiv('dCorr', 500))}</div>`,
  init() {
    $('dPreset').onchange = () => { const [, x, y, z, c] = PRESETS[$('dPreset').value];['dX', 'dY', 'dZ', 'dC'].forEach((id, i) => $(id).value = [x, y, z, c][i]); this.cube(); };
    for (const i of ['dX', 'dY', 'dZ', 'dC', 'dS', 'dScope']) $(i).onchange = () => this.cube();
    $('dPmode').onchange = () => { if ($('dPmode').value === 'samples' && $('dPc').value === 'maxEl') $('dPc').value = 'snr'; this.parallel(); };
    $('dPc').onchange = () => this.parallel(); $('dHm').onchange = () => this.heat();
  },
  render() { this.series(); this.cube(); this.parallel(); this.heat(); this.corr(); },
  series() {
    const p = selectedPass(); $('dSerNote').textContent = p ? `${p.name} · ${isoS(p.aos)} → ${hms(p.los)} UTC` : ''; if (!p) return emptyPlot('dSeries', 'No pass selected');
    const el = $('dSeries'), w = el.clientWidth, cols = w < 620 ? 1 : w < 900 ? 2 : 3, rows = Math.ceil(SERIES.length / cols), height = Math.max(760, rows * 165);
    el.style.height = height + 'px';
    const x = p.samples.map(s => new Date(s.t).toISOString()), traces = [], layout = { height, showlegend: false, margin: { l: 52, r: 12, t: 30, b: 30 }, annotations: [], shapes: [], hovermode: 'closest' };
    SERIES.forEach((k, i) => {
      const n = i ? i + 1 : '', cx = i % cols, cy = Math.floor(i / cols), x0 = cx / cols + (cx ? .035 : 0), x1 = (cx + 1) / cols - (cx < cols - 1 ? .015 : 0), y1 = 1 - cy / rows, y0 = 1 - (cy + 1) / rows + 52 / height;
      traces.push({ type: 'scatter', mode: 'lines', x, y: p.samples.map(DIMS[k][1]), xaxis: 'x' + n, yaxis: 'y' + n, line: { color: THEME.accent, width: 2 }, connectgaps: false, hovertemplate: '%{x|%H:%M:%S}<br>' + DIMS[k][0] + ' %{y:.3f}<extra></extra>' });
      layout['xaxis' + n] = axis('', { domain: [x0, x1], anchor: 'y' + n, type: 'date', matches: i ? 'x' : undefined, nticks: 5, tickformat: '%H:%M' });
      layout['yaxis' + n] = axis('', { domain: [y0, y1 - .02], anchor: 'x' + n });
      layout.annotations.push({ text: DIMS[k][0], x: x0, y: y1, xref: 'paper', yref: 'paper', showarrow: false, xanchor: 'left', yanchor: 'bottom', yshift: -8, font: { size: 12, color: THEME.text } });
      if (p.samples.every(s => DIMS[k][1](s) === null)) layout.annotations.push({ text: k === 'diff' ? 'needs terrain' : 'unknown', x: (x0 + x1) / 2, y: (y0 + y1) / 2, xref: 'paper', yref: 'paper', showarrow: false, font: { color: THEME.muted } });
    });
    layout.shapes = this.cursor(); layout.title = { text: '' };
    layout.uirevision = p.key; plot('dSeries', traces, layout);
  },
  cursor() { const p = selectedPass(); if (!p || App.t < p.aos || App.t > p.los) return []; const x = new Date(App.t).toISOString(); return SERIES.map((_, i) => ({ type: 'line', xref: 'x' + (i ? i + 1 : ''), yref: 'y' + (i ? i + 1 : '') + ' domain', x0: x, x1: x, y0: 0, y1: 1, line: { color: '#fbb315', width: 1.5, dash: 'dot' } })); },
  cube() {
    const k = ['dX', 'dY', 'dZ', 'dC', 'dS'].map(i => $(i).value), all = scopeSamples($('dScope').value);
    const usable = all.filter(s => k.slice(0, 4).every(d => { const v = DIMS[d][1](s); return v !== null && fin(v); }));
    const l = thin(usable, 12000);
    if (!l.length) { $('dCubeNote').textContent = ''; return emptyPlot('dCube', all.length ? 'Chosen dimensions have no values here (terrain or pattern data missing)' : 'No samples yet'); }
    const get = d => l.map(DIMS[d][1]); let size = 2.6;
    if (k[4] !== 'none') { const v = get(k[4]), f = v.filter(fin), lo = Math.min(...f), hi = Math.max(...f); size = v.map(x => fin(x) ? 2 + 9 * (x - lo) / ((hi - lo) || 1) : 1); }
    const c = get(k[3]), signed = ['dopp', 'rate', 'far', 'E', 'N'].includes(k[3]), m = Math.max(...c.map(Math.abs));
    const traces = [{ type: 'scatter3d', mode: 'markers', x: get(k[0]), y: get(k[1]), z: get(k[2]), marker: { size, color: c, colorscale: signed ? DIV : SEQ, ...(signed ? { cmin: -m, cmax: m } : {}), showscale: true, colorbar: { title: { text: DIMS[k[3]][0], side: 'right' }, thickness: 12, tickfont: { color: THEME.sub } }, line: { width: 0 }, opacity: .85 },
      customdata: l.map((s, i) => [s.id, s.name, isoS(s.t), c[i]]), hovertemplate: `<b>%{customdata[1]}</b><br>%{customdata[2]}<br>${DIMS[k[0]][0]} %{x:.2f}<br>${DIMS[k[1]][0]} %{y:.2f}<br>${DIMS[k[2]][0]} %{z:.2f}<br>${DIMS[k[3]][0]} %{customdata[3]:.2f}<extra></extra>`, showlegend: false }];
    const path = selectedPass()?.samples.filter(s => k.slice(0, 3).every(d => fin(DIMS[d][1](s))));
    if (path?.length) traces.push({ type: 'scatter3d', mode: 'lines', x: path.map(DIMS[k[0]][1]), y: path.map(DIMS[k[1]][1]), z: path.map(DIMS[k[2]][1]), line: { color: '#e76624', width: 7 }, name: 'Selected pass', connectgaps: false });
    plot('dCube', traces, { margin: { l: 0, r: 0, t: 0, b: 0 }, legend: { x: 0, y: 1, font: { color: THEME.sub } }, scene: scene3(DIMS[k[0]][0], DIMS[k[1]][0], DIMS[k[2]][0], { aspectmode: 'cube' }), uirevision: k.slice(0, 3).join() }, { onclick: ev => { const d = ev.points[0]?.customdata; if (d) selectSat(d[0]); } });
    $('dCubeNote').textContent = `${l.length.toLocaleString()} of ${all.length.toLocaleString()} samples plotted${all.length - usable.length ? ` · ${(all.length - usable.length).toLocaleString()} lack a chosen value` : ''}. Orange line: selected pass. Click a point to select its satellite.`;
  },
  parallel() {
    const mode = $('dPmode').value, c = $('dPc').value; let rows, dims, color, label;
    if (mode === 'passes') {
      rows = App.passes;
      const cols = [['Start h', p => (p.aos - App.window.t0) / 3600000], ['Duration min', p => p.dur / 60], ['Max el °', p => p.maxEl], ['Az AOS', p => p.azAos], ['Az TCA', p => p.azTca], ['Az LOS', p => p.azLos], ['Min range km', p => p.minRange], ['Peak SNR', p => p.peakSnr], ['Decode s', p => p.decode], ['Δ Doppler kHz', p => p.dopSpan], ['Clear %', p => p.clear], ['Sunlit %', p => p.sunlit]];
      dims = cols.filter(([, g]) => rows.some(p => fin(g(p)))).map(([label, g]) => ({ label, values: rows.map(p => fin(g(p)) ? g(p) : 0) }));
      const g = c === 'maxEl' ? p => p.maxEl : p => { const v = p.samples.map(DIMS[c][1]).filter(fin); return v.length ? Math.max(...v) : 0; };
      color = rows.map(p => g(p) ?? 0); label = c === 'maxEl' ? 'Max el °' : 'max ' + DIMS[c][0];
    } else {
      rows = thin(App.samples, 5000); const keys = ['t', 'az', 'el', 'range', 'dopp', 'fspl', 'gain', 'diff', 'tsys', 'snr', 'far', 'alt'];
      dims = keys.filter(k => rows.some(s => fin(DIMS[k][1](s)))).map(k => ({ label: DIMS[k][0].replace(/ \(.*\)/, ''), values: rows.map(s => DIMS[k][1](s) ?? 0) }));
      const key = c === 'maxEl' ? 'el' : c; color = rows.map(s => DIMS[key][1](s) ?? 0); label = DIMS[key][0];
    }
    if (!rows.length) return emptyPlot('dPar', 'No data yet');
    plot('dPar', [{ type: 'parcoords', dimensions: dims, line: { color, colorscale: SEQ, showscale: true, colorbar: { title: { text: label, side: 'right' }, thickness: 12, tickfont: { color: THEME.sub } } }, labelfont: { color: THEME.text, size: 11 }, tickfont: { color: THEME.sub, size: 10 }, rangefont: { color: THEME.muted, size: 9 }, unselected: { line: { color: '#55616e', opacity: .08 } } }], { margin: { l: 50, r: 40, t: 56, b: 24 }, uirevision: mode });
  },
  heat() {
    const k = $('dHm').value, W = 72, H = 18, sum = Array.from({ length: H }, () => new Float64Array(W)), n = Array.from({ length: H }, () => new Float64Array(W));
    for (const s of App.samples) { if (s.el < 0) continue; const v = k === 'count' ? 1 : DIMS[k][1](s); if (v === null || !fin(v)) continue; const i = Math.floor(s.az / D / 5) % W, j = Math.min(H - 1, Math.floor(s.el / D / 5)); sum[j][i] += v; n[j][i]++; }
    if (!App.samples.length) return emptyPlot('dHeat', 'No data yet');
    const z = sum.map((r, j) => Array.from(r, (v, i) => n[j][i] ? (k === 'count' ? v : v / n[j][i]) : null)), x = Array.from({ length: W }, (_, i) => i * 5 + 2.5);
    /* dwell is heavy-tailed (a geostationary object sits in one cell all day): colour it logarithmically */
    const logC = k === 'count', top = logC ? Math.max(1, ...z.flat().map(v => v || 0)) : 0, ticks = [1, 3, 10, 30, 100, 300, 1000, 3000, 10000, 30000].filter(v => v <= top);
    plot('dHeat', [{ type: 'heatmap', x, y: Array.from({ length: H }, (_, j) => j * 5 + 2.5), z: logC ? z.map(r => r.map(v => v === null || !v ? null : Math.log10(v))) : z, customdata: z, colorscale: ['dopp', 'rate'].includes(k) ? DIV : SEQ, ...(['dopp', 'rate'].includes(k) ? { zmid: 0 } : {}), hoverongaps: false, colorbar: { thickness: 12, tickfont: { color: THEME.sub }, ...(logC ? { title: { text: 'samples (log)', side: 'right' }, tickvals: ticks.map(Math.log10), ticktext: ticks.map(String) } : {}) }, hovertemplate: 'Az %{x}° El %{y}°<br>%{customdata:.2f}<extra></extra>' },
      { type: 'scatter', mode: 'lines', x: Array.from({ length: 361 }, (_, i) => i), y: Array.from({ length: 361 }, (_, i) => Math.max(0, maskAt(i * D) / D)), line: { color: '#fbb315', width: 2 }, name: 'Mask', hoverinfo: 'skip' }], { showlegend: false, xaxis: axis('Azimuth °', { range: [0, 360], dtick: 45 }), yaxis: axis('Elevation °', { range: [0, 90] }) });
  },
  corr() {
    const keys = ['el', 'range', 'rate', 'fspl', 'gain', 'pol', 'atm', 'diff', 'ta', 'tsys', 'snr', 'alt', 'sunlit'], l = thin(App.samples, 8000);
    if (l.length < 3) return emptyPlot('dCorr', 'No data yet');
    const cols = keys.map(k => l.map(DIMS[k][1]));
    const r = (a, b) => { let n = 0, sx = 0, sy = 0, xx = 0, yy = 0, xy = 0; for (let i = 0; i < a.length; i++) { const x = a[i], y = b[i]; if (x === null || y === null || !fin(x) || !fin(y)) continue; n++; sx += x; sy += y; xx += x * x; yy += y * y; xy += x * y; } const vx = xx - sx * sx / n, vy = yy - sy * sy / n; return n > 2 && vx > 1e-9 * Math.max(1, xx) && vy > 1e-9 * Math.max(1, yy) ? clamp((xy - sx * sy / n) / Math.sqrt(vx * vy), -1, 1) : null; };
    /* constant or unavailable dimensions have no correlation: leave them out rather than draw blank rows */
    const keep = cols.map((a, i) => r(a, a) === null ? -1 : i).filter(i => i >= 0), z = keep.map(i => keep.map(j => r(cols[i], cols[j]))), names = keep.map(i => DIMS[keys[i]][0].replace(/ (dB|dBi|km|K|°|\().*$/, ''));
    plot('dCorr', [{ type: 'heatmap', x: names, y: names, z, zmin: -1, zmax: 1, colorscale: DIV, text: z.map(r => r.map(v => v === null ? '' : v.toFixed(1))), texttemplate: '%{text}', textfont: { size: 9 }, hovertemplate: '%{y} × %{x}<br>r = %{z:.3f}<extra></extra>', colorbar: { thickness: 12, tickfont: { color: THEME.sub } } }], { margin: { l: 110, r: 20, t: 10, b: 100 }, xaxis: axis('', { tickangle: -50 }), yaxis: axis('', { autorange: 'reversed' }) });
  },
  tick() { const el = $('dSeries'); if (el?._fullLayout && selectedPass() && pointerPlot !== el) Plotly.relayout(el, { shapes: this.cursor() }); }
});

/* ===== Sky POV: first-person antenna view on a HiDPI canvas ===== */
const POV = { heading: 0, pitch: 25, fov: 85, drag: null, hits: [] };
function povDraw() {
  const c = $('pov'); if (!c || !c.offsetParent) return;
  const dpr = Math.min(2, window.devicePixelRatio || 1), W = c.clientWidth, H = c.clientHeight; if (!W) return;
  if (c.width !== Math.round(W * dpr) || c.height !== Math.round(H * dpr)) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); }
  const ctx = c.getContext('2d'); ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const cur = App.now.find(s => s.id === App.selected);
  if ($('povFollow').checked && cur && cur.el > -.05) { POV.heading = cur.az / D; POV.pitch = clamp(cur.el / D, -30, 89); }
  const a = POV.heading * D, e = POV.pitch * D, F = W / 2 / Math.tan(POV.fov * D / 2);
  const fw = dirENU(a, e), right = [Math.cos(a), -Math.sin(a), 0], up = [-Math.sin(a) * Math.sin(e), -Math.cos(a) * Math.sin(e), Math.cos(e)];
  const project = (az, el) => { const v = dirENU(az, el), z = dot(v, fw); return z > .08 ? [W / 2 + F * dot(v, right) / z, H / 2 - F * dot(v, up) / z] : null; };
  const sun = App.sun, day = sun && fin(sun.el) ? clamp((sun.el / D + 8) / 20, 0, 1) : 0;
  const mix = (p, q) => `rgb(${p.map((v, i) => Math.round(v + (q[i] - v) * day)).join(',')})`;
  const sky = ctx.createLinearGradient(0, 0, 0, H); sky.addColorStop(0, mix([6, 15, 34], [20, 52, 92])); sky.addColorStop(1, mix([27, 48, 70], [70, 112, 140])); ctx.fillStyle = sky; ctx.fillRect(0, 0, W, H);
  window.SceneViews?.gainOverlay(ctx,project);
  window.SceneViews?.drawSky(ctx,project,W,H);
  const line = (pts, color, width = 1, dash = []) => { ctx.beginPath(); let prev = null; for (const p of pts) { if (p && prev && Math.abs(p[0] - prev[0]) < W) ctx.lineTo(p[0], p[1]); else if (p) ctx.moveTo(p[0], p[1]); prev = p; } ctx.strokeStyle = color; ctx.lineWidth = width; ctx.setLineDash(dash); ctx.stroke(); ctx.setLineDash([]); };
  const range = (n, f) => Array.from({ length: n }, (_, i) => f(i));
  if ($('povGrid').checked) { for (let el = -20; el <= 80; el += 10) line(range(181, i => project(i * 2 * D, el * D)), el === 0 ? '#9fb3c877' : '#7493aa33'); for (let az = 0; az < 360; az += 15) line(range(46, i => project(az * D, (i * 2 - 1) * D)), '#7493aa33'); }
  /* Galactic plane (brightest sky noise) */
  const obs = observer();
  if ($('povGal').checked && obs) {
    const gmst = satellite.gstime(new Date(App.t)), l = obs.lon + gmst;
    /* basis of the plane perpendicular to the Galactic pole, equatorial frame */
    const n = GAL_POLE, u = (() => { const v = [-n[1], n[0], 0], m = Math.hypot(...v); return v.map(x => x / m); })(), w = [n[1] * u[2] - n[2] * u[1], n[2] * u[0] - n[0] * u[2], n[0] * u[1] - n[1] * u[0]];
    const E = [-Math.sin(l), Math.cos(l), 0], N = [-Math.sin(obs.lat) * Math.cos(l), -Math.sin(obs.lat) * Math.sin(l), Math.cos(obs.lat)], U = [Math.cos(obs.lat) * Math.cos(l), Math.cos(obs.lat) * Math.sin(l), Math.sin(obs.lat)];
    line(range(181, i => { const t = i * 2 * D, v = u.map((x, k) => x * Math.cos(t) + w[k] * Math.sin(t)), el = Math.asin(clamp(dot(v, U), -1, 1)); return project(Math.atan2(dot(v, E), dot(v, N)), el); }), '#9887ef55', 3);
  }
  if (!window.SceneViews && sun && fin(sun.el)) { const p = project(sun.az, sun.el); if (p) { ctx.fillStyle = '#ffd35a'; ctx.beginPath(); ctx.arc(p[0], p[1], 9, 0, TWO_PI); ctx.fill(); ctx.fillStyle = '#ffe9ad'; ctx.font = '12px system-ui'; ctx.fillText('Sun', p[0] + 13, p[1] + 4); } }
  /* tracks */
  if ($('povTracks').checked) for (const p of App.passes) { if (p.key === App.selPass || p.los < App.t - 600000 || p.aos > App.t + 1800000) continue; line(p.samples.map(s => project(s.az, s.el)), '#54d9ed55', 1.2); }
  const sp = selectedPass();
  if (sp) { line(sp.samples.map(s => project(s.az, s.el)), '#338ced', 3.5); ctx.font = '11px system-ui'; const every = Math.max(1, Math.round(sp.samples.length / 8)); sp.samples.forEach((s, i) => { if (i % every && i !== sp.samples.length - 1) return; const q = project(s.az, s.el); if (!q) return; ctx.fillStyle = '#cfe4ff'; ctx.beginPath(); ctx.arc(q[0], q[1], 2.5, 0, TWO_PI); ctx.fill(); ctx.fillText(hms(s.t), q[0] + 5, q[1] + 12); }); }
  const detailedTerrain=window.SceneViews?.drawTerrain(ctx,SceneModel.camera(a,e,W,H,POV.fov*D));
  /* ground: terrain silhouette and mask */
  if ($('povMask').checked) {
    if(!detailedTerrain){
    const step = 1.5, prof = az => maskAt(az * D);
    ctx.fillStyle = mix([17, 34, 33], [35, 62, 52]);
    for (let az = 0; az < 360; az += step) {
      const top0 = prof(az), top1 = prof(az + step);
      for (let k = 0; k < 14; k++) {
        const f0 = k / 14, f1 = (k + 1) / 14, lo = -89 * D;
        const q = [project(az * D, lo + (top0 - lo) * f0), project((az + step + .15) * D, lo + (top1 - lo) * f0), project((az + step + .15) * D, lo + (top1 - lo) * f1), project(az * D, lo + (top0 - lo) * f1)];
        if (q.every(Boolean) && q.every(p => Math.abs(p[0]) < 5 * W && Math.abs(p[1]) < 5 * H)) { ctx.beginPath(); ctx.moveTo(...q[0]); for (let j = 1; j < 4; j++) ctx.lineTo(...q[j]); ctx.closePath(); ctx.fill(); }
      }
    }
    }
    line(range(361, i => project(i * D, maskAt(i * D))), '#f4b85a', 2);
    if (App.terrain.horizon && maskSource() !== 'terrain') line(range(361, i => project(i * D, profileAt(App.terrain.horizon.el, i * D) * D)), '#00a888', 1.5, [5, 4]);
  }
  ctx.font = '600 15px system-ui'; ctx.textAlign = 'center';
  for (let i = 0; i < 8; i++) { const p = project(i * Math.PI / 4, maskAt(i * Math.PI / 4) + 2.5 * D); if (p) { ctx.fillStyle = i ? '#dcecff' : '#ff9d7a'; ctx.fillText(['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'][i], p[0], p[1]); } }
  ctx.textAlign = 'left';
  /* satellites */
  POV.hits = []; const boxes = []; let count = 0;
  const showHidden = $('povHidden').checked;
  for (const s of App.now.slice().sort((x, y) => (y.id === App.selected) - (x.id === App.selected) || y.el - x.el)) {
    if (s.state === 'earth' || (!isUp(s) && !showHidden && s.id !== App.selected)) continue;
    const p = project(s.az, s.el); if (!p || p[0] < 0 || p[0] > W || p[1] < 0 || p[1] > H) continue;
    if (isUp(s)) count++;
    const st = STATE[s.state], me = s.id === App.selected; POV.hits.push([p[0], p[1], s]);
    ctx.fillStyle = st.color; ctx.strokeStyle = '#0a121d'; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(p[0], p[1], me ? 8 : 5, 0, TWO_PI); ctx.fill(); ctx.stroke();
    if (me) { ctx.strokeStyle = '#fff'; ctx.beginPath(); ctx.arc(p[0], p[1], 13, 0, TWO_PI); ctx.stroke(); }
    const label = `${st.icon} ${s.name}` + (me ? ` · ${fx(s.range, 0)} km · ${fx(s.dopp / 1000, 2)} kHz · SNR ${fx(s.snr, 1)}` : '');
    ctx.font = (me ? '600 13px' : '12px') + ' system-ui'; const tw = ctx.measureText(label).width;
    for (const [dx, dy] of [[12, -8], [12, 14], [-tw - 12, -8], [-tw - 12, 14]]) { const b = [p[0] + dx - 3, p[1] + dy - 12, tw + 6, 16]; if (!me && boxes.some(o => b[0] < o[0] + o[2] && o[0] < b[0] + b[2] && b[1] < o[1] + o[3] && o[1] < b[1] + b[3])) continue; boxes.push(b); ctx.fillStyle = '#07101bc0'; ctx.fillRect(...b); ctx.fillStyle = '#eaf3ff'; ctx.fillText(label, p[0] + dx, p[1] + dy); break; }
  }
  POV.hits.push(...(window.SceneViews?.state.skyHits||[]));
  /* antenna north-lobe boresight and reticle */
  const ax = antennaAxes(), bp = project(Math.atan2(ax.north[0], ax.north[1]), Math.asin(clamp(ax.north[2], -1, 1)));
  if (bp) { ctx.strokeStyle = '#e24d8b'; ctx.lineWidth = 1.5; ctx.beginPath(); ctx.arc(bp[0], bp[1], 18, 0, TWO_PI); ctx.stroke(); ctx.fillStyle = '#ffb3d1'; ctx.font = '11px system-ui'; ctx.fillText('κ lobe', bp[0] + 21, bp[1] + 4); }
  ctx.strokeStyle = '#ffffff88'; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(W / 2 - 12, H / 2); ctx.lineTo(W / 2 + 12, H / 2); ctx.moveTo(W / 2, H / 2 - 12); ctx.lineTo(W / 2, H / 2 + 12); ctx.stroke();
  window.SceneViews?.augment(ctx,project,W,H);
  $('povStatus').textContent = `Heading ${fx(mod(POV.heading, 360), 0)}° ${compass(POV.heading)} · pitch ${fx(POV.pitch, 0)}° · FOV ${fx(POV.fov, 0)}° · ${count} usable satellites in frame · ${isoS(App.t)} UTC · ${MASK_LABEL[maskSource()]} (angular view, not a photograph).`;
  for (const [id, v] of [['povH', mod(POV.heading, 360)], ['povP', POV.pitch], ['povF', POV.fov]]) if (document.activeElement !== $(id)) $(id).value = v;
}
view({ id: 'pov', name: 'Sky POV', icon: '⌖',
  html: () => card('Antenna point of view', `<div class="toolbar"><label class="f"><span>Heading</span><input id="povH" type="range" min="0" max="359" value="0"></label><label class="f"><span>Pitch</span><input id="povP" type="range" min="-30" max="89" value="25"></label><label class="f"><span>Field of view</span><input id="povF" type="range" min="25" max="120" value="85"></label>${['Tracks:povTracks:1', 'Horizon:povMask:1', 'Grid:povGrid:1', 'Galactic plane:povGal:1', 'Masked satellites:povHidden:0', 'Follow selected:povFollow:0'].map(x => { const [l, i, c] = x.split(':'); return `<label class="f inline chk"><input id="${i}" type="checkbox"${+c ? ' checked' : ''}><span>${l}</span></label>`; }).join('')}<button id="povNorth">North</button><button id="povZenith">Zenith</button></div><canvas id="pov" tabindex="0" aria-label="Sky view. Drag to look around, wheel to zoom, click a satellite to select it."></canvas><p class="note" id="povStatus"></p><p class="note">Drag to look around · wheel to zoom · arrow keys · click a satellite. Dashed teal: computed terrain horizon when another mask is active.</p>`),
  init() {
    const c = $('pov');
    $('povH').oninput = e => { POV.heading = +e.target.value; $('povFollow').checked = false; povDraw(); };
    $('povP').oninput = e => { POV.pitch = +e.target.value; $('povFollow').checked = false; povDraw(); };
    $('povF').oninput = e => { POV.fov = +e.target.value; povDraw(); };
    for (const i of ['povTracks', 'povMask', 'povGrid', 'povGal', 'povHidden', 'povFollow']) $(i).onchange = povDraw;
    $('povNorth').onclick = () => { POV.heading = 0; POV.pitch = 25; $('povFollow').checked = false; povDraw(); };
    $('povZenith').onclick = () => { POV.pitch = 89; $('povFollow').checked = false; povDraw(); };
    c.onpointerdown = e => { POV.drag = { x: e.clientX, y: e.clientY, moved: 0 }; c.setPointerCapture(e.pointerId); };
    c.onpointermove = e => {
      if (!POV.drag) { const h = POV.hits.find(h => Math.hypot(h[0] - e.offsetX, h[1] - e.offsetY) < 12); c.style.cursor = h ? 'pointer' : 'grab'; c.title = h ? `${h[2].name}\nAz ${fx(h[2].az / D)}° El ${fx(h[2].el / D)}°\n${fx(h[2].range, 0)} km · SNR ${fx(h[2].snr)} dB` : ''; return; }
      const dx = e.clientX - POV.drag.x, dy = e.clientY - POV.drag.y, k = POV.fov / c.clientWidth; POV.drag.moved += Math.abs(dx) + Math.abs(dy);
      if (POV.drag.moved > 4) { $('povFollow').checked = false; POV.heading = mod(POV.heading - dx * k, 360); POV.pitch = clamp(POV.pitch + dy * k, -30, 89); }
      POV.drag.x = e.clientX; POV.drag.y = e.clientY; povDraw();
    };
    c.onpointerup = e => { if (POV.drag && POV.drag.moved <= 4) { const h = POV.hits.find(h => Math.hypot(h[0] - e.offsetX, h[1] - e.offsetY) < 14); if (h) {if(h[2].kind)window.SceneViews?.inspect(h[2]);else {selectSat(h[2].id);window.SceneViews?.inspect(h[2]);}} else {const mapHit=window.SceneMap?.pick(e.offsetX,e.offsetY);if(mapHit)window.SceneViews?.inspect(mapHit);} } POV.drag = null; };
    c.onpointercancel = () => POV.drag = null;
    c.addEventListener('wheel', e => { e.preventDefault(); POV.fov = clamp(POV.fov * Math.exp(e.deltaY * .001), 25, 120); povDraw(); }, { passive: false });
    c.onkeydown = e => { const m = { ArrowLeft: [-3, 0], ArrowRight: [3, 0], ArrowUp: [0, 3], ArrowDown: [0, -3] }[e.key]; if (!m) return; e.preventDefault(); e.stopPropagation(); $('povFollow').checked = false; POV.heading = mod(POV.heading + m[0], 360); POV.pitch = clamp(POV.pitch + m[1], -30, 89); povDraw(); };
    new ResizeObserver(povDraw).observe(c);
  },
  render: povDraw, tick: povDraw
});

/* ===== Local 3D: antenna-centred ENU scene (sky dome or true scale) ===== */
function patternSurface(scale, { hand = S.pol.hand, N = 72, M = 36, opacity = .5, showscale = true, name = 'Antenna pattern' } = {}) {
  const model = antennaModel(), f = S.rf.freq, rows = [];
  for (let j = 0; j <= M; j++) { const el = -Math.PI / 2 + Math.PI * j / M, row = []; for (let i = 0; i <= N; i++) {
    const az = TWO_PI * (i % N) / N; let g;
    if (S.ant.source === 'imported') { const q = patternSample(az, el, f); if (!q) return null; g = hand === 'RHCP' ? q.rhcp : q.lhcp; }
    else g = model.gain(dirENU(az, el)) * polFactor(S.pol.ar, hand, S.pol.hand, 0);
    row.push({ u: dirENU(az, el), g, az: az / D, el: el / D }); } rows.push(row); }
  const gmax = Math.max(...rows.flat().map(q => q.g), 1e-9), r = q => scale * Math.sqrt(q.g / gmax), m = k => rows.map(row => row.map(k));
  return { type: 'surface', name, x: m(q => q.u[0] * r(q)), y: m(q => q.u[1] * r(q)), z: m(q => q.u[2] * r(q)), surfacecolor: m(q => Math.max(-30, db(q.g))), colorscale: SEQ, cmin: -20, cmax: Math.max(5, Math.ceil(db(gmax))), opacity, showscale, showlegend: true, colorbar: { title: { text: 'dBi' }, thickness: 12, len: .6, tickfont: { color: THEME.sub } }, customdata: m(q => [q.az, q.el, db(q.g)]), hovertemplate: 'Az %{customdata[0]:.0f}° El %{customdata[1]:.0f}°<br>%{customdata[2]:.2f} dBi<extra>' + name + '</extra>', contours: { x: { highlight: false }, y: { highlight: false }, z: { highlight: false } } };
}
/* Generic spacecraft model of the selected satellite (nominal bus shape chosen from its name; exaggerated in size, not to scale). */
function satMesh(sat, centre, size, radial) {
  if (!sat || !globalThis.SatModel?.data) return null;
  return SatModel.mesh3d(SatModel.classify(sat.id, sat.name), { radial, centre, size, name: `${sat.name} · generic model, not to scale` });
}
const enuRadial = s => { const d = dirENU(s.az, s.el), k = (s.range || 0); return [d[0] * k, d[1] * k, d[2] * k + 6371]; };
if (globalThis.SatModel) SatModel.load().then(() => Bus.emit('select')).catch(() => { });

const line3 = (pts, color, name, extra = {}) => ({ type: 'scatter3d', mode: 'lines', x: pts.map(p => p && p[0]), y: pts.map(p => p && p[1]), z: pts.map(p => p && p[2]), line: { color, width: 3 }, name, connectgaps: false, hoverinfo: 'name', ...extra });
view({ id: 'orbit', name: 'Local 3D', icon: '⬡',
  html: () => card('Antenna-centred sky · East / North / Up', `<div class="toolbar">${sel('oMode', 'Scale', [['dome', 'Sky dome (direction only)'], ['range', 'True scale (1 unit = 1000 km)']], 'dome')}${sel('oColor', 'Colour tracks by', [['snr', 'SNR dB'], ['el', 'Elevation °'], ['gain', 'Gain dBi'], ['dopp', 'Doppler kHz'], ['range', 'Range km'], ['state', 'Link state']], 'snr')}${sel('oScope', 'Tracks', [['sel', 'Selected satellite'], ['all', 'All passes']], 'all')}${['Antenna lobe:oLobe:1', 'Rays to satellites:oRays:1', 'Blocked rays:oBlocked:0', 'Horizon wall:oWall:1'].map(x => { const [l, i, c] = x.split(':'); return `<label class="f inline chk"><input id="${i}" type="checkbox"${+c ? ' checked' : ''}><span>${l}</span></label>`; }).join('')}</div>${plotDiv('oScene', 760)}<p class="note" id="oNote"></p>`),
  init() { for (const i of ['oMode', 'oColor', 'oScope', 'oLobe', 'oRays', 'oBlocked', 'oWall']) $(i).onchange = () => this.render(); },
  render() {
    const obs = observer(); if (!obs) return emptyPlot('oScene', 'Set the observer position in Setup');
    const dome = $('oMode').value === 'dome', colorKey = $('oColor').value, pos = s => dirENU(s.az, s.el).map(v => v * (dome ? 1.25 : s.range / 1000)), traces = [];
    const maxR = dome ? 1.25 : Math.min(4, Math.max(1.5, ...App.samples.slice(0, 3000).map(s => s.range / 1000)));
    if ($('oLobe').checked) { const p = patternSurface(dome ? 1 : maxR * .35, { showscale: false, opacity: .42 }); if (p) traces.push(p); }
    if ($('oWall').checked) { const R = dome ? 1.25 : maxR, rows = [az => -.02, az => Math.max(0, maskAt(az))].map(f => Array.from({ length: 181 }, (_, i) => dirENU(i * 2 * D, f(i * 2 * D)).map(v => v * R))); traces.push({ type: 'surface', x: rows.map(r => r.map(p => p[0])), y: rows.map(r => r.map(p => p[1])), z: rows.map(r => r.map(p => p[2])), colorscale: [[0, '#a8906a'], [1, '#a8906a']], showscale: false, opacity: .35, name: 'Horizon mask', hoverinfo: 'name', showlegend: true });
      traces.push(line3(rows[1], '#f4b85a', 'Mask edge', { showlegend: false })); }
    for (const el of [30, 60]) traces.push(line3(Array.from({ length: 181 }, (_, i) => dirENU(i * 2 * D, el * D).map(v => v * 1.25)), '#2d4765', el + '°', { showlegend: false, hoverinfo: 'skip', line: { color: '#2d4765', width: 1 } }));
    traces.push({ type: 'scatter3d', mode: 'lines+text', x: [0, 0, null, -1.65, 1.65], y: [0, 1.7, null, 0, 0], z: [0, 0, null, 0, 0], text: ['', 'NORTH', '', 'WEST', 'EAST'], textfont: { color: '#ff9d7a', size: 13 }, line: { color: '#ff9d7a', width: 4 }, name: 'Compass', hoverinfo: 'skip', showlegend: false });
    let passes = $('oScope').value === 'sel' ? App.passes.filter(p => p.id === App.selected) : App.passes;
    passes = passes.length > 120 ? passes.slice().sort((a, b) => Math.abs(a.tca - App.t) - Math.abs(b.tca - App.t)).slice(0, 120) : passes;
    const pts = []; for (const p of passes) { for (const s of p.samples) pts.push(s); pts.push(null); }
    if (pts.length) {
      const key = colorKey === 'state' ? null : DIMS[colorKey][1], stIdx = Object.keys(STATE), col = pts.map(s => !s ? 0 : key ? (key(s) ?? 0) : stIdx.indexOf(s.state)), dop = colorKey === 'dopp', m = dop ? Math.max(...col.map(Math.abs)) : 0;
      const finite = key ? pts.filter(s => s && key(s) !== null).map(key) : [];
      const scale = key ? (dop ? { colorscale: DIV, cmin: -m, cmax: m } : { colorscale: SEQ, cmin: finite.length ? Math.min(...finite) : 0, cmax: finite.length ? Math.max(...finite) : 1 }) : { colorscale: stIdx.flatMap((k, i) => [[i / stIdx.length, STATE[k].color], [(i + 1) / stIdx.length, STATE[k].color]]), cmin: -.5, cmax: stIdx.length - .5 };
      const P = pts.map(s => s ? pos(s) : null);
      traces.push({ type: 'scatter3d', mode: 'lines+markers', name: 'Pass tracks', showlegend: false, x: P.map(p => p && p[0]), y: P.map(p => p && p[1]), z: P.map(p => p && p[2]), connectgaps: false, line: { color: col, width: 3, ...scale }, marker: { size: 2, color: col, ...scale, showscale: true, colorbar: { title: { text: key ? DIMS[colorKey][0] : 'State' }, thickness: 12, ...(key ? {} : { tickvals: stIdx.map((_, i) => i), ticktext: stIdx.map(k => STATE[k].short) }), tickfont: { color: THEME.sub } } },
        customdata: pts.map(s => s ? [s.id, s.name, hms(s.t), s.az / D, s.el / D, s.range, fx(s.gain, 2), fx(s.snr, 1), STATE[s.state].short] : null), hovertemplate: '<b>%{customdata[1]}</b> %{customdata[2]}<br>Az %{customdata[3]:.1f}° El %{customdata[4]:.1f}° · %{customdata[5]:.0f} km<br>Gain %{customdata[6]} dBi · SNR %{customdata[7]} dB<br>%{customdata[8]}<extra></extra>' });
    }
    const sp = selectedPass(); if (sp) traces.push(line3(sp.samples.map(pos), '#ffffff', sp.name + ' (selected)', { line: { color: '#ffffff', width: 6 } }));
    const shownNow = App.now.filter(s => isUp(s) || ($('oBlocked').checked && s.state !== 'earth' && s.el > -.1) || ($('oBlocked').checked && s.id === App.selected));
    if ($('oRays').checked) for (const k of Object.keys(STATE)) { const l = shownNow.filter(s => s.state === k); if (!l.length) continue; const v = l.flatMap(s => [[0, 0, 0], pos(s), null]); traces.push(line3(v, STATE[k].color, 'Rays · ' + STATE[k].short, { line: { color: STATE[k].color, width: 2.5 } })); }
    if (shownNow.length) { const P = shownNow.map(pos); traces.push({ type: 'scatter3d', mode: shownNow.length > 20 ? 'markers' : 'markers+text', name: 'Satellites now', x: P.map(p => p[0]), y: P.map(p => p[1]), z: P.map(p => p[2]), text: shownNow.map(s => s.name), textfont: { size: 10, color: THEME.text }, marker: { size: shownNow.map(s => s.id === App.selected ? 9 : 5), color: shownNow.map(s => STATE[s.state].color) }, customdata: shownNow.map(s => [s.id, STATE[s.state].short]), hovertemplate: '%{text}<br>%{customdata[1]}<extra></extra>' }); }
    { const cur = App.now.find(s => s.id === App.selected && s.el > -.1), m = cur && satMesh(cur, pos(cur), dome ? 0.16 : maxR * 0.07, enuRadial(cur)); if (m) traces.push(m); }
    traces.push({ type: 'scatter3d', mode: 'markers', x: [0], y: [0], z: [0], marker: { size: 6, color: '#fbb315', symbol: 'diamond' }, name: 'Antenna' });
    const unit = dome ? '' : ' (1000 km)', r = maxR * (dome ? 1.42 : 1.05), ax = t => axis3(t + unit, { range: [-r, r] });
    plot('oScene', traces, { margin: { l: 0, r: 0, t: 0, b: 0 }, legend: { x: 0, y: 1, font: { color: THEME.sub, size: 11 } }, scene: { xaxis: ax('East'), yaxis: ax('North'), zaxis: axis3('Up' + unit, { range: [dome ? -1.3 : -r * .45, r] }), bgcolor: THEME.panel, aspectmode: 'manual', aspectratio: dome ? { x: 1, y: 1, z: 1 } : { x: 1, y: 1, z: .725 }, camera: { eye: { x: .9, y: -1.25, z: .75 } } }, uirevision: $('oMode').value }, { onclick: ev => { const c = ev.points[0]?.customdata; if (c && typeof c[0] === 'string') selectSat(c[0]); } });
    $('oNote').textContent = `${dome ? 'Directions on a sphere; lobe radius ∝ √gain.' : 'Positions to scale; lobe is not in km.'} ${passes.length} pass track(s). Mask: ${MASK_LABEL[maskSource()]}.`;
  },
  tick() { this.render(); }, tickEvery: 3000
});

/* ===== Globe & map ===== */
let _coast = {};
function coastlines(res) {
  if (_coast[res]) return _coast[res];
  const topo = res === 'hi' ? WORLD50 : WORLD110, geo = topojson.feature(topo, topo.objects.land), lon = [], lat = [];
  const ring = r => { let prev = null; for (const [x, y] of r) { if (prev !== null && Math.abs(x - prev) > 180) { lon.push(null); lat.push(null); } lon.push(x); lat.push(y); prev = x; } lon.push(null); lat.push(null); };
  const walk = g => { if (g.type === 'Polygon') g.coordinates.forEach(ring); else if (g.type === 'MultiPolygon') g.coordinates.forEach(p => p.forEach(ring)); };
  (geo.features || [geo]).forEach(f => walk(f.geometry));
  return _coast[res] = { lon, lat };
}
const ecefLL = (latD, lonD, h = 0) => { const la = latD * D, lo = lonD * D, e2 = 1 - (WGS_B / WGS_A) ** 2, n = WGS_A / Math.sqrt(1 - e2 * Math.sin(la) ** 2); return [(n + h) * Math.cos(la) * Math.cos(lo) / 1000, (n + h) * Math.cos(la) * Math.sin(lo) / 1000, (n * (1 - e2) + h) * Math.sin(la) / 1000]; };
/* small circle of angular radius psi around (lat, lon), degrees */
function smallCircle(lat, lon, psi, n = 120) {
  const la = lat * D, lo = lon * D;
  return Array.from({ length: n + 1 }, (_, i) => { const b = TWO_PI * i / n, p = Math.asin(clamp(Math.sin(la) * Math.cos(psi) + Math.cos(la) * Math.sin(psi) * Math.cos(b), -1, 1)); return [p / D, mod(lon + Math.atan2(Math.sin(b) * Math.sin(psi) * Math.cos(la), Math.cos(psi) - Math.sin(la) * Math.sin(p)) / D + 180, 360) - 180]; });
}
const footprintAngle = (altKm, el = 0) => Math.acos(clamp(6371 * Math.cos(el) / (6371 + altKm), -1, 1)) - el;
function groundTrack(sat, a, b, n = 360) {
  const out = [];
  for (let i = 0; i <= n; i++) { const t = a + (b - a) * i / n, d = new Date(t), p = satellite.propagate(sat.rec, d); if (!p || !p.position || sat.rec.error) { out.push(null); continue; } const gm = satellite.gstime(d), g = satellite.eciToGeodetic(p.position, gm), e = satellite.eciToEcf(p.position, gm); out.push({ t, lat: g.latitude / D, lon: g.longitude / D, alt: g.height, ecf: [e.x, e.y, e.z] }); }
  return out;
}
function splitLon(track) { const x = [], y = [], c = []; let prev = null; for (const p of track) { if (!p) { x.push(null); y.push(null); c.push(null); prev = null; continue; } if (prev !== null && Math.abs(p.lon - prev) > 180) { x.push(null); y.push(null); c.push(null); } x.push(p.lon); y.push(p.lat); c.push(p.t ? hms(p.t) : ''); prev = p.lon; } return { x, y, c }; }
const allTracks = { key: '', list: [] };
function trackSet() {
  const key = [App.computed?.at, Math.floor(App.t / 600000), App.selected].join(':'); if (allTracks.key === key) return allTracks.list;
  const sats = activeSats(), first = sats.filter(s => s.id === App.selected), list = first.concat(sats.filter(s => s.id !== App.selected)).slice(0, 80);
  allTracks.key = key; allTracks.list = list.map(s => { const half = Math.min(s.periodMin, 1440) * 60000 / 2; return { sat: s, track: groundTrack(s, App.t - half, App.t + half, s.id === App.selected ? 360 : 120) }; });
  return allTracks.list;
}
view({ id: 'globe', name: 'Globe & map', icon: '◍',
  html: () => `<div class="toolbar">${['All orbits:gAll:0', 'LOS rays:gLos:1', 'Blocked rays:gBlocked:0', 'Footprint:gFoot:1', 'Day / night:gNight:1'].map(x => { const [l, i, c] = x.split(':'); return `<label class="f inline chk"><input id="${i}" type="checkbox"${+c ? ' checked' : ''}><span>${l}</span></label>`; }).join('')}<button id="gCenter">Centre on observer</button><span class="grow"></span><span class="note" id="gNote"></span></div>${card('Earth-fixed 3D (WGS84)', plotDiv('gGlobe', 720))}${card('Ground track, footprint and terminator', plotDiv('gMap', 600))}`,
  init() { for (const i of ['gAll', 'gLos', 'gBlocked', 'gFoot', 'gNight']) $(i).onchange = () => this.render(); $('gCenter').onclick = () => { const el = $('gGlobe'), eye = this.eye(); if (el._fullLayout) Plotly.relayout(el, { 'scene.camera': { eye, up: { x: 0, y: 0, z: 1 } } }); }; },
  eye() { const o = observer(); if (!o) return { x: 1.3, y: 1.3, z: .9 }; const m = 1.75; return { x: m * Math.cos(o.lat * .75) * Math.cos(o.lon), y: m * Math.cos(o.lat * .75) * Math.sin(o.lon), z: m * Math.sin(o.lat * .75) }; },
  render() { this.globe(); this.map(); $('gNote').textContent = `${isoS(App.t)} UTC · ${App.now.length} satellites` + (activeSats().length > 80 ? ' · orbit lines limited to 80' : ''); },
  globe() {
    const obs = observer(), sun = sunState(App.t, obs), night = $('gNight').checked, x = [], y = [], z = [], c = [];
    for (let lat = -90; lat <= 90; lat += 3) { const r = [[], [], [], []]; for (let lon = -180; lon <= 180; lon += 3) { const p = ecefLL(lat, lon); p.forEach((v, i) => r[i].push(v * .996)); const n = [Math.cos(lat * D) * Math.cos(lon * D), Math.cos(lat * D) * Math.sin(lon * D), Math.sin(lat * D)]; r[3].push(night ? clamp(dot(n, sun.ecf) * 3 + .5, 0, 1) : .7); } x.push(r[0]); y.push(r[1]); z.push(r[2]); c.push(r[3]); }
    const co = coastlines('lo'), P = co.lon.map((lo, i) => lo === null ? null : ecefLL(co.lat[i], lo, 12000));
    const traces = [{ type: 'surface', x, y, z, surfacecolor: c, cmin: 0, cmax: 1, colorscale: [[0, '#0b1b30'], [.5, '#17395c'], [1, '#2c6a92']], showscale: false, hoverinfo: 'skip', name: 'Earth', lighting: { ambient: .9, diffuse: .3, specular: .05 } }, line3(P, '#8fc7a0', 'Coastlines', { line: { color: '#8fc7a0', width: 1.5 }, hoverinfo: 'skip', showlegend: false })];
    const set = trackSet();
    if ($('gAll').checked) { const l = set.filter(t => t.sat.id !== App.selected).flatMap(t => [...t.track.map(p => p && p.ecf), null]); if (l.length) traces.push(line3(l, '#6f859c', 'Other orbits', { line: { color: '#6f859c', width: 1 }, hoverinfo: 'skip' })); }
    const mine = set.find(t => t.sat.id === App.selected);
    if (mine) traces.push(line3(mine.track.map(p => p && p.ecf), '#338ced', mine.sat.name + ' · ±½ orbit', { line: { color: '#338ced', width: 5 } }));
    const cur = App.now.find(s => s.id === App.selected);
    if (cur && $('gFoot').checked) { const f = smallCircle(cur.lat, cur.lon, footprintAngle(cur.alt)).map(p => ecefLL(p[0], p[1], 30000)); traces.push(line3(f, '#e76624', 'Footprint (0° elevation)', { line: { color: '#e76624', width: 4 } })); }
    if (obs) { const o = [obs.ecf.x, obs.ecf.y, obs.ecf.z];
      traces.push({ type: 'scatter3d', mode: 'markers+text', x: [o[0]], y: [o[1]], z: [o[2]], text: ['Observer'], textfont: { color: '#ffd9a0' }, textposition: 'top center', marker: { size: 6, color: '#fbb315', symbol: 'diamond' }, name: 'Observer' });
      if ($('gLos').checked) for (const k of Object.keys(STATE)) { if (!['clear', 'unverified'].includes(k) && !$('gBlocked').checked) continue; const l = App.now.filter(s => s.state === k).flatMap(s => [o, [s.ecf.x, s.ecf.y, s.ecf.z], null]); if (l.length) traces.push(line3(l, STATE[k].color, 'LOS · ' + STATE[k].short, { line: { color: STATE[k].color, width: k === 'earth' ? 1 : 3 }, opacity: k === 'earth' ? .35 : 1 })); } }
    if (App.now.length) traces.push({ type: 'scatter3d', mode: 'markers', name: 'Satellites', x: App.now.map(s => s.ecf.x), y: App.now.map(s => s.ecf.y), z: App.now.map(s => s.ecf.z), text: App.now.map(s => s.name), customdata: App.now.map(s => [s.id, s.alt, STATE[s.state].short]), marker: { size: App.now.map(s => s.id === App.selected ? 8 : 3.5), color: App.now.map(s => s.id === App.selected ? '#ffffff' : STATE[s.state].color) }, hovertemplate: '%{text}<br>Altitude %{customdata[1]:.0f} km<br>%{customdata[2]}<extra></extra>' });
    { const cur = App.now.find(s => s.id === App.selected), m = cur && satMesh(cur, [cur.ecf.x, cur.ecf.y, cur.ecf.z], 900, [cur.ecf.x, cur.ecf.y, cur.ecf.z]); if (m) traces.push(m); }
    const maxAlt = App.now.filter(s => s.id === App.selected).reduce((m, s) => Math.max(m, s.alt), 1500), r = (6378 + Math.min(maxAlt, 42000)) * 1.08, hide = { visible: false, range: [-r, r] };
    plot('gGlobe', traces, { margin: { l: 0, r: 0, t: 0, b: 0 }, legend: { x: 0, y: 1, font: { color: THEME.sub, size: 11 } }, scene: { xaxis: hide, yaxis: hide, zaxis: hide, aspectmode: 'cube', bgcolor: '#070e18', camera: { eye: this.eye() } } }, { onclick: ev => { const d = ev.points[0]?.customdata; if (d) selectSat(d[0]); } });
  },
  map() {
    const obs = observer(), co = coastlines('hi'), traces = [];
    if ($('gNight').checked) { const sun = sunState(App.t, obs), decl = Math.asin(sun.ecf[2]), slon = Math.atan2(sun.ecf[1], sun.ecf[0]); const lon = Array.from({ length: 181 }, (_, i) => -180 + i * 2), lat = lon.map(l => Math.atan(-Math.cos(l * D - slon) / Math.tan(Math.abs(decl) < 1e-4 ? 1e-4 : decl)) / D), pole = decl > 0 ? -90 : 90;
      traces.push({ type: 'scatter', mode: 'lines', x: [...lon, 180, -180, -180], y: [...lat, pole, pole, lat[0]], fill: 'toself', fillcolor: 'rgba(0,0,0,.38)', line: { color: '#55718f', width: 1 }, name: 'Night', hoverinfo: 'skip' }); }
    traces.push({ type: 'scattergl', mode: 'lines', x: co.lon, y: co.lat, line: { color: '#6d9a80', width: 1 }, name: 'Coastline', hoverinfo: 'skip', showlegend: false });
    const set = trackSet();
    if ($('gAll').checked) { const parts = set.filter(t => t.sat.id !== App.selected).map(t => splitLon(t.track)); if (parts.length) traces.push({ type: 'scattergl', mode: 'lines', x: parts.flatMap(p => [...p.x, null]), y: parts.flatMap(p => [...p.y, null]), line: { color: 'rgba(111,133,156,.45)', width: 1 }, name: 'Other orbits', hoverinfo: 'skip' }); }
    const mine = set.find(t => t.sat.id === App.selected);
    if (mine) { const past = splitLon(mine.track.filter(p => !p || p.t <= App.t)), fut = splitLon(mine.track.filter(p => !p || p.t >= App.t));
      for (const [p, n, dash] of [[past, 'Past', 'dot'], [fut, 'Ahead', 'solid']]) traces.push({ type: 'scatter', mode: 'lines', x: p.x, y: p.y, text: p.c, line: { color: THEME.accent, width: 2.5, dash }, name: mine.sat.name + ' · ' + n, hovertemplate: '%{text} UTC<br>%{y:.2f}°, %{x:.2f}°<extra></extra>' }); }
    const circle = (lat, lon, psi, color, name) => { const f = smallCircle(lat, lon, psi).map(p => ({ lat: p[0], lon: p[1] })), s = splitLon(f); traces.push({ type: 'scatter', mode: 'lines', x: s.x, y: s.y, line: { color, width: 2 }, name, hoverinfo: 'name' }); };
    const cur = App.now.find(s => s.id === App.selected);
    if (cur && $('gFoot').checked) circle(cur.lat, cur.lon, footprintAngle(cur.alt), '#e76624', 'Footprint');
    if (obs) { if (cur && $('gFoot').checked) circle(S.obs.lat, S.obs.lon, footprintAngle(cur.alt, Math.max(0, S.mask.minEl * D)), '#fbb315', 'Observer reach at this altitude');
      traces.push({ type: 'scatter', mode: 'markers', x: [S.obs.lon], y: [S.obs.lat], marker: { color: '#fbb315', size: 11, symbol: 'diamond', line: { color: '#000', width: 1 } }, name: 'Observer' }); }
    if (App.now.length) traces.push({ type: 'scatter', mode: 'markers', x: App.now.map(s => s.lon), y: App.now.map(s => s.lat), text: App.now.map(s => s.name), customdata: App.now.map(s => [s.id, s.alt]), marker: { size: App.now.map(s => s.id === App.selected ? 13 : 7), color: App.now.map(s => STATE[s.state].color), line: { color: App.now.map(s => s.id === App.selected ? '#fff' : '#07101b'), width: 1.5 } }, name: 'Satellites', hovertemplate: '%{text}<br>%{y:.2f}°, %{x:.2f}° · %{customdata[1]:.0f} km<extra></extra>' });
    plot('gMap', traces, { margin: { l: 44, r: 10, t: 6, b: 40 }, legend: { orientation: 'h', y: -.1, font: { color: THEME.sub, size: 11 } }, plot_bgcolor: '#0d2036', xaxis: axis('Longitude °', { range: [-180, 180], dtick: 30 }), yaxis: axis('Latitude °', { range: [-90, 90], dtick: 30 }) }, { onclick: ev => { const d = ev.points[0]?.customdata; if (d) selectSat(d[0]); } });
  },
  tick() { this.render(); }, tickEvery: 3000
});

/* ===== Antenna pattern, cuts and optimiser ===== */
let optResult = null, optBusy = false;
function applyAnt(kappa, heading) { Object.assign(S.ant, { kappa, heading }); saveSettings(); syncFields(); Bus.emit('param', 'ant.heading'); invalidate(); toast(`Applied κ ${kappa}, heading ${heading}°`, 'good'); }
function gainDbiAt(az, el, f, model, hand = S.pol.hand) {
  if (S.ant.source === 'imported') { const q = patternSample(az, el, f); return q ? db(hand === 'RHCP' ? q.rhcp : q.lhcp) : null; }
  return db(model.gain(dirENU(az, el)) * polFactor(S.pol.ar, hand, S.pol.hand, 0));
}
function cutMetrics(vals) {
  let peak = -Infinity, at = 0; vals.forEach((v, i) => { if (v > peak) { peak = v; at = i; } });
  const n = vals.length; let a = 0, b = 0; while (a < n && vals[mod(at + a + 1, n)] >= peak - 3) a++; while (b < n && vals[mod(at - b - 1, n)] >= peak - 3) b++;
  return { peak, at, width: Math.min(360, (a + b) * 360 / n) };
}
async function optimise(metric) {
  if (optBusy) return; if (S.ant.source !== 'analytic') throw Error('The optimiser works on the analytic model');
  const list = thin(App.samples.filter(s => s.el > 0 && s.state !== 'terrain' && s.state !== 'earth'), 8000); if (!list.length) throw Error('Compute visible passes first');
  optBusy = true;
  try {
    const kappas = [0, .5, 1, 1.5, 2, 2.5, 3, 3.5, 4], headings = Array.from({ length: 24 }, (_, i) => i * 15), z = [];
    const base = antennaModel(); const dirs = list.map(s => dirENU(s.az, s.el)), baseG = dirs.map(u => db(base.gain(u)));
    for (const k of kappas) { const row = []; for (const h of headings) { const m = antennaModel({ kappa: k, heading: h }); let sc = 0;
      for (let i = 0; i < list.length; i++) { const s = list[i]; if (metric === 'power') sc += m.gain(dirs[i]) / (s.range * s.range); else if (s.snr !== null) sc += decodeProxy(s.snr + db(m.gain(dirs[i])) - baseG[i]); }
      row.push(metric === 'power' ? sc : 100 * sc / list.length); } z.push(row); $('aOptStatus').textContent = `Evaluating κ = ${k}…`; await sleep(); }
    if (metric === 'power') { const ref = z[0][0]; for (const r of z) for (let i = 0; i < r.length; i++) r[i] = db(r[i] / ref); }
    let best = { v: -Infinity }; z.forEach((r, j) => r.forEach((v, i) => { if (v > best.v + 1e-9) best = { v, k: kappas[j], h: headings[i] }; }));
    optResult = { z, kappas, headings, best, metric, n: list.length };
  } finally { optBusy = false; }
}
view({ id: 'antenna', name: 'Antenna', icon: '♆',
  html: () => `<div class="grid side">${card('Model', fields('ant.source', 'ant.kappa', 'ant.beta', 'ant.heading', 'ant.tilt', 'ant.hole', 'ant.width', 'ant.eta', 'pol.hand', 'pol.ar') + `<div class="toolbar"><button id="aLoadHost">Load saved receive model</button><button id="aSaveHost">Publish model to scans &amp; reports</button><a href="/?view=satellites" target="_blank" rel="noopener">QFH geometry editor ↗</a></div><p class="note" id="aHostStatus">Local edits are scenarios until published.</p><label class="f"><span>Measured / solver pattern JSON</span><input id="aFile" type="file" accept=".json"></label><p class="note" id="aPatInfo">No measured pattern supplied. Format: {source, kind:"measured"|"solver", bands:[{mhz, na, ne, rhcp[], lhcp[]}]} — linear realised gain, azimuth 0 = N clockwise (endpoint excluded), elevation −90…+90, row-major, installed ENU orientation.</p>`, { full: false })}
  <div>${card('3D pattern', `<div class="toolbar">${sel('aHand', 'Show', [['co', 'Co-polar'], ['cross', 'Cross-polar'], ['both', 'Both']], 'co')}<label class="f inline chk"><input id="aSats" type="checkbox" checked><span>Satellite directions now</span></label></div>${plotDiv('aPattern', 620)}<p class="note" id="aLobeNote">Radius ∝ √(linear gain); model assumptions are shown with the source.</p>`)}</div></div>
  <div class="kpis" id="aKpi"></div>
  <div class="grid two">${card('Elevation cut (vertical plane through heading)', plotDiv('aElCut', 420))}${card('Azimuth cut', `<div class="toolbar"><label class="f"><span>At elevation <output id="aCutOut">20</output>°</span><input id="aCutEl" type="range" min="-10" max="89" value="20"></label></div>${plotDiv('aAzCut', 360)}`)}</div>
  ${card('Gain over the whole sky (az × el) with pass directions', plotDiv('aMap', 420))}
  ${card('Optimiser · κ × heading over the predicted passes', `<div class="toolbar">${sel('aMetric', 'Score', [['decode', 'Decode proxy (SNR vs threshold)'], ['power', 'Relative received power (equal EIRP)']], 'decode')}<button id="aOpt" class="primary">Evaluate 216 combinations</button><button id="aApply" disabled>Apply best</button><span class="note" id="aOptStatus">Click a cell to apply that combination.</span></div>${plotDiv('aOptPlot', 400)}`)}`,
  init() {
    $('aLoadHost').onclick = guard(loadSharedAntenna); $('aSaveHost').onclick = guard(saveSharedAntenna);
    $('aHand').onchange = () => this.render(); $('aSats').onchange = () => this.render();
    $('aCutEl').oninput = () => { $('aCutOut').textContent = $('aCutEl').value; this.cuts(); };
    $('aMetric').onchange = () => { optResult = null; $('aApply').disabled = true; this.opt(); };
    $('aOpt').onclick = guard(async () => { $('aOpt').disabled = true; try { await optimise($('aMetric').value); this.opt(); } finally { $('aOpt').disabled = false; } });
    $('aApply').onclick = () => { if (optResult) applyAnt(optResult.best.k, optResult.best.h); };
    $('aFile').onchange = guard(async e => { const f=e.target.files[0];if(!f)return;if(f.size>3*1024*1024)throw Error('Antenna import exceeds 3 MiB');let p=JSON.parse(await f.text());if(p.bands){const data=await Soapy.get('/api/antenna'),frequencies=p.bands.map(b=>b.mhz*1e6);p={...data.template,mode:'imported',source:p.source,pattern:p,frequency_min_hz:Math.min(...frequencies),frequency_max_hz:Math.max(...frequencies),reference_frequency_hz:frequencies[0]};}const result=await Soapy.post('/api/antenna',{action:'preview',profile:p});applySharedAntenna(result.profile,'Imported draft · not published');this.patInfo();this.render(); });
  },
  patInfo() { if (App.pattern) $('aPatInfo').textContent = `User supplied ${App.pattern.kind}: ${cleanName(App.pattern.source)} · ${App.pattern.bands.map(b => b.mhz + ' MHz').join(', ')} (provenance asserted; linear interpolation between frequency anchors, no extrapolation).`; },
  render() {
    this.patInfo();if($('aLobeNote'))$('aLobeNote').textContent='Radius ∝ √(linear power gain); color is gain or axial ratio. Wire overlay has an independent display scale. '+(S.ant.source==='imported'?'Imported '+App.pattern?.kind+' realised-gain grid; no extrapolation or inferred impedance.':'Normalized analytic von Mises–Fisher scenario; not an electromagnetic QFH solution.'); const f = S.rf.freq, other = S.pol.hand === 'RHCP' ? 'LHCP' : 'RHCP', mode = $('aHand').value, traces = [];
    if (mode !== 'cross') { const p = (window.SceneViews?.antennaSurface||patternSurface)(1, { hand: S.pol.hand, opacity: mode === 'both' ? .75 : .9, name: S.pol.hand + ' (co)' }); if (p) traces.push(p); }
    if (mode === 'cross'||mode === 'both') { const p = (window.SceneViews?.antennaSurface||patternSurface)(1, { hand: other, opacity: mode === 'both' ? .45 : .9, showscale: mode === 'cross', name: other + ' (cross)' }); if (p) { if (mode === 'both') p.colorscale = [[0, '#4a1d0c'], [.5, '#e76624'], [1, '#ffd9c2']]; traces.push(p); } }
    if (!traces.length) { for (const id of ['aPattern', 'aElCut', 'aAzCut', 'aMap']) emptyPlot(id, S.pol.hand + ` pattern unavailable at ${f} MHz — import a band or switch to the analytic model`); kpis('aKpi', []); return this.opt(); }
    traces.push(line3([[0, 0, 0], [0, 1.4, 0]], '#ff9d7a', 'North', { line: { color: '#ff9d7a', width: 6 } }), line3(Array.from({ length: 181 }, (_, i) => [1.15 * Math.sin(i * 2 * D), 1.15 * Math.cos(i * 2 * D), 0]), '#6f859c', 'Horizontal', { hoverinfo: 'skip' }));
    const geometry=App.sharedAntenna?.geometry;
    if(S.ant.source==='imported'&&App.pattern===App.sharedAntenna?.pattern&&geometry?.paths_enu_m&&($('aWireVisible')?.checked??true)){
      const max=Math.max(...geometry.paths_enu_m.flat().map(p=>Math.hypot(...p))),scale=.55/Math.max(max,.001);
      for(const [i,path]of geometry.paths_enu_m.entries())traces.push(line3(path.map(p=>p.map(v=>v*scale)),i?'#ffbd59':'#61e5df',`QFH loop ${i+1} · geometry scaled to overlay`,{line:{width:5}}));
    }
    const ax = antennaAxes(); traces.push(line3([[0, 0, 0], ax.axis.map(v => v * 1.3)], '#e24d8b', 'Antenna axis', { line: { color: '#e24d8b', width: 4, dash: 'dash' } }));
    { const cur = App.now.find(s => s.id === App.selected && s.el > 0), m = cur && satMesh(cur, dirENU(cur.az, cur.el).map(v => 1.15 * v), 0.14, enuRadial(cur)); if (m) traces.push(m); }
    if ($('aSats').checked) { const l = App.now.filter(s => s.el > 0); if (l.length) traces.push({ type: 'scatter3d', mode: 'markers+text', name: 'Satellites now', x: l.map(s => 1.15 * dirENU(s.az, s.el)[0]), y: l.map(s => 1.15 * dirENU(s.az, s.el)[1]), z: l.map(s => 1.15 * dirENU(s.az, s.el)[2]), text: l.map(s => s.name), textfont: { size: 10 }, marker: { size: 5, color: l.map(s => STATE[s.state].color) } }); }
    const r = Math.max(1.4,...traces.filter(t=>t.type==='surface').flatMap(t=>[t.x,t.y,t.z].flat(2)).filter(Number.isFinite).map(Math.abs))*1.08; plot('aPattern', traces, { margin: { l: 0, r: 0, t: 0, b: 0 }, legend: { x: 0, y: 1, font: { color: THEME.sub } }, scene: scene3('East', 'North', 'Up', { aspectmode: 'cube', xaxis: axis3('East', { range: [-r, r] }), yaxis: axis3('North', { range: [-r, r] }), zaxis: axis3('Up', { range: [-r, r] }), camera: { eye: { x: 1.25, y: -1.15, z: .7 } } }) });
    this.cuts(); this.skymap(); this.opt();
  },
  cuts() {
    const f = S.rf.freq, model = antennaModel(), h = S.ant.heading * D, other = S.pol.hand === 'RHCP' ? 'LHCP' : 'RHCP', th = Array.from({ length: 361 }, (_, i) => i);
    /* vertical plane: 0° = horizon toward heading, 90° = zenith, 180° = horizon behind */
    const vcut = hand => th.map(t => { const a = t * D, c = Math.cos(a), el = Math.asin(Math.sin(a)); return gainDbiAt(c >= 0 ? h : h + Math.PI, el, f, model, hand); });
    const el = +$('aCutEl').value * D, hcut = hand => th.map(a => gainDbiAt(a * D, el, f, model, hand));
    const co = vcut(S.pol.hand); if (co.some(v => v === null)) return;
    const polar = (id, a, b, rot, dirn, labels) => { const peak = Math.max(...a, ...b.filter(fin)), floor = peak - 35, c = v => Math.max(floor, v); plot(id, [[a, S.pol.hand + ' (co)', THEME.accent], [b, other + ' (cross)', '#e76624']].map(([v, n, col]) => ({ type: 'scatterpolar', mode: 'lines', theta: th, r: v.map(c), customdata: v, name: n, line: { color: col, width: 2 }, hovertemplate: '%{theta}°: %{customdata:.2f} dBi<extra>' + n + '</extra>' })), { margin: { l: 40, r: 40, t: 24, b: 30 }, legend: { orientation: 'h', y: -.08, font: { color: THEME.sub } }, polar: { bgcolor: '#0d1928', angularaxis: { rotation: rot, direction: dirn, tickmode: 'array', ...labels, gridcolor: THEME.grid, tickfont: { color: THEME.text, size: 11 } }, radialaxis: { range: [floor, peak + 1], ticksuffix: ' dBi', gridcolor: THEME.grid, tickfont: { color: THEME.muted, size: 9 }, angle: 60 } } }); };
    polar('aElCut', co, vcut(other), 0, 'counterclockwise', { tickvals: [0, 45, 90, 135, 180, 225, 270, 315], ticktext: ['fwd 0°', '45°', 'zenith', '45°', 'back 0°', '−45°', 'nadir', '−45°'] });
    const az = hcut(S.pol.hand);
    polar('aAzCut', az, hcut(other), 90, 'clockwise', { tickvals: [0, 45, 90, 135, 180, 225, 270, 315], ticktext: ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'] });
    const mv = cutMetrics(co.slice(0, 360)), ma = cutMetrics(az.slice(0, 360)), g = (a, e) => gainDbiAt(a, e, f, model);
    kpis('aKpi', [['Peak (elevation cut)', fx(mv.peak, 2) + ' dBi', `at ${mv.at}° in the cut`], ['−3 dB width, vertical', fx(mv.width, 0) + '°', 'in the heading plane'], ['−3 dB width, azimuth', fx(ma.width, 0) + '°', `at ${$('aCutEl').value}° elevation`], ['Zenith', fx(g(0, Math.PI / 2), 2) + ' dBi', ''], ['Forward / back (20° el)', fx(g(h, 20 * D) - g(h + Math.PI, 20 * D), 1) + ' dB', ''], ['Cross-pol, zenith', fx(g(0, Math.PI / 2) - gainDbiAt(0, Math.PI / 2, f, model, other), 1) + ' dB', 'discrimination']]);
  },
  skymap() {
    const f = S.rf.freq, model = antennaModel(), x = Array.from({ length: 121 }, (_, i) => i * 3), y = Array.from({ length: 46 }, (_, i) => i * 2), z = y.map(el => x.map(az => gainDbiAt(az * D, el * D, f, model)));
    const pts = []; for (const p of App.passes.filter(p => p.id === App.selected || p.key === App.selPass)) { for (const s of p.samples) pts.push(s); pts.push(null); }
    const trk = unwrapAz(pts);
    plot('aMap', [{ type: 'contour', x, y, z, colorscale: SEQ, contours: { showlabels: true, labelfont: { size: 10, color: '#000' } }, ncontours: 18, colorbar: { title: { text: 'dBi' }, thickness: 12, tickfont: { color: THEME.sub } }, hovertemplate: 'Az %{x}° El %{y}°<br>%{z:.2f} dBi<extra></extra>' },
      { type: 'scatter', mode: 'lines', x: trk.map(s => s && s.az / D), y: trk.map(s => s && s.el / D), line: { color: '#e76624', width: 3 }, connectgaps: false, name: 'Selected satellite', hoverinfo: 'skip' },
      { type: 'scatter', mode: 'lines', x: Array.from({ length: 361 }, (_, i) => i), y: Array.from({ length: 361 }, (_, i) => Math.max(0, maskAt(i * D) / D)), line: { color: '#fbb315', width: 2, dash: 'dot' }, name: 'Mask', hoverinfo: 'skip' }], { showlegend: false, xaxis: axis('Azimuth °', { dtick: 45, range: [0, 360] }), yaxis: axis('Elevation °', { range: [0, 90] }) });
  },
  opt() {
    const o = optResult; if (!o) { $('aApply').disabled = true; return emptyPlot('aOptPlot', 'Run the optimiser to see the κ × heading score surface'); }
    $('aApply').disabled = false; const unit = o.metric === 'power' ? 'dB vs κ=0' : 'decode %';
    $('aOptStatus').textContent = `Best: κ ${o.best.k}, heading ${o.best.h}° → ${fx(o.best.v, 2)} ${unit} (${o.n} samples, β/tilt unchanged). Re-run after changing inputs.`;
    plot('aOptPlot', [{ type: 'heatmap', x: o.headings, y: o.kappas, z: o.z, colorscale: SEQ, colorbar: { title: { text: unit, side: 'right' }, thickness: 12, tickfont: { color: THEME.sub } }, hovertemplate: 'Heading %{x}°, κ %{y}<br>%{z:.3f}<extra></extra>' }, { type: 'scatter', mode: 'markers', x: [o.best.h], y: [o.best.k], marker: { symbol: 'star', size: 16, color: '#e76624', line: { color: '#fff', width: 1 } }, name: 'Best', hoverinfo: 'name' }], { showlegend: false, xaxis: axis('Heading °', { dtick: 45 }), yaxis: axis('North focus κ') }, { onclick: ev => { const p = ev.points[0]; applyAnt(p.y, p.x); } });
  },
  tickEvery: 5000, tick() { if ($('aSats').checked) this.render(); }
});

/* ===== Link budget & noise ===== */
view({ id: 'link', name: 'Link & noise', icon: '≈',
  html: () => card('Scenario inputs (applied to every view)', fields('rf.freq', 'rf.eirp', 'rf.bw', 'rf.nf', 'rf.cable', 'rf.thr', 'noise.taMode', 'noise.ta', 'noise.ground', 'noise.air', 'noise.atmos', 'noise.iono', 'noise.rfi', 'noise.tec', 'noise.mag', 'pol.hand', 'pol.tx', 'pol.angle', 'pol.ar'), { full: false }) + `<div class="kpis" id="lKpi"></div>
  <div class="grid two">${card('Link budget · selected satellite now', plotDiv('lBudget', 430))}${card('System noise temperature', plotDiv('lNoise', 430))}</div>
  ${card('Sky brightness temperature (Galactic-latitude proxy + atmosphere + local horizon)', plotDiv('lSky', 440))}
  ${card('Trade space · SNR over frequency × elevation for the selected altitude', plotDiv('lTrade', 480))}
  <div class="grid two">${card('Faraday rotation vs frequency', plotDiv('lFar', 320))}${card('Ionospheric group delay vs frequency', plotDiv('lDelay', 320))}</div>
  ${card('Every satellite above the horizon · full link', '<div class="scroll" id="lTable" style="max-height:460px"></div>', { full: false })}`,
  current() {
    const obs = observer(); if (!obs) return null;
    let s = App.now.find(s => s.id === App.selected), when = 'now';
    if (!s || s.el <= 0 || s.snr === null) { const p = selectedPass(); if (p) { s = p.samples.reduce((a, b) => b.el > a.el ? b : a); when = 'at culmination of the selected pass'; } }
    return s ? { s, when, obs } : null;
  },
  render(live = false) {
    const c = this.current();
    if (!c) { for (const id of ['lBudget', 'lNoise', 'lSky', 'lTrade']) emptyPlot(id, 'Needs an observer position and orbital data'); this.iono(); kpis('lKpi', []); return this.table(); }
    const { s, when } = c;
    kpis('lKpi', [['Satellite', s.name, `${when} · El ${fx(s.el / D, 1)}°`], ['SNR', s.snr === null ? 'unknown' : fx(s.snr, 1) + ' dB', s.snr === null ? 'no gain value for this case' : `margin ${fx(s.snr - S.rf.thr, 1)} dB`], ['Received power', s.gain === null ? '—' : fx(s.snr + s.noise, 1) + ' dBm', `noise ${fx(s.noise, 1)} dBm`], ['T system', fx(s.tsys, 0) + ' K', `T antenna ${fx(s.ta, 0)} K`], ['G/T', fx(s.gt, 1) + ' dB/K', ''], ['Faraday · delay', fx(s.far, 1) + '°', fx(s.delay, 1) + ' ns']]);
    if (s.gain !== null) {
      const steps = [['TX EIRP (dBm)', S.rf.eirp, 'absolute'], ['RX antenna gain', s.gain], ['Polarisation', -s.pol], ['Free space', -s.fspl], ['Atmosphere', -s.atm], ['Ionosphere', -s.iono], ['Diffraction', -(s.diff ?? 0)], ['Received', 0, 'total'], ['− Noise power', -s.noise], ['SNR (dB)', 0, 'total']];
      let acc = 0; const text = steps.map(([, v, m]) => { if (m === 'total') return fx(acc, 1); acc += v; return (m === 'absolute' ? '' : v >= 0 ? '+' : '') + fx(v, 1); });
      plot('lBudget', [{ type: 'waterfall', x: steps.map(x => x[0]), y: steps.map(x => x[1]), measure: steps.map(x => x[2] || 'relative'), text, textposition: 'outside', textfont: { color: THEME.text, size: 10 }, increasing: { marker: { color: '#00a888' } }, decreasing: { marker: { color: '#e76624' } }, totals: { marker: { color: THEME.accent } }, connector: { line: { color: THEME.axis, width: 1 } }, hovertemplate: '%{x}: %{text}<extra></extra>', cliponaxis: false }], { margin: { l: 55, r: 12, t: 24, b: 90 }, xaxis: axis('', { tickangle: -35 }), yaxis: axis('dB / dBm'), showlegend: false });
    } else emptyPlot('lBudget', 'Antenna gain unknown for this frequency / polarisation');
    const L = lin(S.rf.cable), parts = [['Antenna (sky + ground)', s.ta], ['Cable', (L - 1) * S.noise.ground], ['Receiver', L * 290 * (lin(S.rf.nf) - 1)], ['Interference', S.noise.rfi]];
    plot('lNoise', [{ type: 'bar', orientation: 'h', y: parts.map(p => p[0]), x: parts.map(p => p[1]), text: parts.map(p => fx(p[1], 0) + ' K'), textposition: 'auto', marker: { color: THEME.accent, cornerradius: 4 }, hovertemplate: '%{y}: %{x:.1f} K<extra></extra>' }], { margin: { l: 150, r: 20, t: 10, b: 40 }, xaxis: axis('Kelvin (referred to antenna terminal)'), yaxis: axis('', { autorange: 'reversed' }), showlegend: false });
    /* on clock ticks the slow surfaces are redrawn only when they would visibly change */
    if (!live || Math.abs(App.t - this.skyAt) > 120000) { this.sky(c.obs); this.skyAt = App.t; }
    if (!live || this.tradeFor !== s.id) { this.trade(s); this.tradeFor = s.id; }
    if (!live) this.iono();
    this.table();
  },
  sky(obs) {
    const f = S.rf.freq, gmst = satellite.gstime(new Date(App.t)), x = Array.from({ length: 121 }, (_, i) => i * 3), y = Array.from({ length: 51 }, (_, i) => -10 + i * 2);
    const z = y.map(el => x.map(az => Math.log10(skyBrightness(dirENU(az * D, el * D), el * D, obs, gmst, f, horizonAt(az * D))))), up = App.now.filter(s => s.el > 0);
    const flat = z.flat(), lo = Math.min(...flat), hi = Math.max(...flat), tv = [3, 10, 20, 30, 50, 100, 200, 300, 500, 1000, 3000, 10000, 100000].filter(v => Math.log10(v) >= lo - .05 && Math.log10(v) <= hi + .05);
    plot('lSky', [{ type: 'heatmap', x, y, z, zsmooth: 'best', colorscale: SEQ, colorbar: { title: { text: 'K (log)' }, tickvals: tv.map(Math.log10), ticktext: tv.map(String), thickness: 12, tickfont: { color: THEME.sub } }, customdata: z.map(r => r.map(v => 10 ** v)), hovertemplate: 'Az %{x}° El %{y}°<br>%{customdata:.0f} K<extra></extra>' },
      { type: 'scatter', mode: 'markers', x: up.map(s => s.az / D), y: up.map(s => s.el / D), text: up.map(s => s.name), marker: { size: up.map(s => s.id === App.selected ? 14 : 8), color: up.map(s => STATE[s.state].color), line: { color: '#fff', width: 1.5 } }, hovertemplate: '%{text}<extra></extra>' }], { showlegend: false, xaxis: axis('Azimuth °', { range: [0, 360], dtick: 45 }), yaxis: axis('Elevation °', { range: [-10, 90] }) });
  },
  trade(s) {
    if (S.ant.source !== 'analytic' || s.gain === null) return emptyPlot('lTrade', 'Trade space requires the analytic antenna and a defined polarisation');
    const model = antennaModel(), obs = observer(), freqs = Array.from({ length: 60 }, (_, i) => 100 * 10 ** (i * Math.log10(100) / 59)), els = Array.from({ length: 45 }, (_, i) => 1 + i * 2);
    const z = els.map(eld => { const el = eld * D, h = s.alt * 1000, range = slantTo(el, h) / 1000, g = db(model.gain(dirENU(s.az, el))), atm = S.noise.atmos * airmass(el);
      return freqs.map(f => { const pol = -db(polFactor(S.pol.ar, S.pol.tx, S.pol.hand, S.pol.angle * D + faradayRad(f))); const ts = systemTemp(S.noise.taMode === 'manual' ? S.noise.ta : antennaTemp(App.t, obs, +f.toPrecision(2), model)); return S.rf.eirp + g - pol - fsplDb(range, f) - atm - S.noise.iono - noiseDbm(ts); }); });
    plot('lTrade', [{ type: 'surface', x: freqs, y: els, z, colorscale: SEQ, colorbar: { title: { text: 'SNR dB' }, thickness: 12, len: .7, tickfont: { color: THEME.sub } }, hovertemplate: '%{x:.0f} MHz · El %{y}°<br>SNR %{z:.1f} dB<extra></extra>' },
      { type: 'surface', x: freqs, y: els, z: els.map(() => freqs.map(() => S.rf.thr)), opacity: .35, showscale: false, colorscale: [[0, '#fbb315'], [1, '#fbb315']], hoverinfo: 'skip', name: 'Threshold' },
      { type: 'scatter3d', mode: 'markers', x: [s.f], y: [Math.max(1, s.el / D)], z: [s.snr], marker: { size: 6, color: '#e76624' }, name: 'Operating point', hoverinfo: 'name' }], { margin: { l: 0, r: 0, t: 0, b: 0 }, showlegend: false, scene: { bgcolor: THEME.panel, xaxis: axis3('Frequency MHz', { type: 'log', tickvals: [100, 300, 1000, 3000, 10000], ticktext: ['100', '300', '1 G', '3 G', '10 G'] }), yaxis: axis3('Elevation °'), zaxis: axis3('SNR dB'), aspectmode: 'manual', aspectratio: { x: 1.4, y: 1, z: .7 }, camera: { eye: { x: -1.5, y: -1.5, z: .8 } } } });
  },
  iono() {
    const f = Array.from({ length: 80 }, (_, i) => 100 * 10 ** (i * 2 / 79));
    for (const [id, fn, label] of [['lFar', v => faradayRad(v) / D, 'Rotation °'], ['lDelay', v => ionoDelay(v) * 1e9, 'Delay ns']]) plot(id, [{ type: 'scatter', mode: 'lines', x: f, y: f.map(fn), line: { color: THEME.accent, width: 2 }, hovertemplate: '%{x:.0f} MHz: %{y:.3g}<extra></extra>' }, { type: 'scatter', mode: 'markers', x: [S.rf.freq], y: [fn(S.rf.freq)], marker: { size: 10, color: '#e76624' }, hovertemplate: 'Selected %{x} MHz: %{y:.3g}<extra></extra>' }], { showlegend: false, xaxis: axis('Frequency MHz', { type: 'log' }), yaxis: axis(label, { type: 'log' }) });
  },
  table() {
    table('lTable', [...LIVE_COLS.slice(0, 4), { h: 'MHz', num: 1, v: s => s.f, f: s => fx(s.f, 3) }, ...[['FSPL', 'fspl', 1], ['Gain dBi', 'gain', 2], ['Pol dB', 'pol', 2], ['Atm dB', 'atm', 3], ['Iono dB', 'iono', 2], ['Diff dB', 'diff', 1], ['T sys K', 'tsys', 0], ['G/T', 'gt', 1], ['SNR dB', 'snr', 1], ['Faraday °', 'far', 1], ['Delay ns', 'delay', 1]].map(([h, k, n]) => ({ h, num: 1, v: s => s[k], f: s => fx(s[k], n) }))], App.now.filter(s => s.el > 0).sort((a, b) => b.el - a.el), { onRow: s => selectSat(s.id), selected: s => s.id === App.selected, empty: 'Nothing above the horizon' });
  },
  tickEvery: 2000, tick() { this.render(true); }
});

/* ===== Terrain view: real DTM/DOM mosaic, horizon, profiles ===== */
let meshCache = null;
function mergedMesh(range, quality, layer) {
  const T = App.terrain, s = T.site, key = [range, quality, layer].join(':');
  if (meshCache && meshCache.key === key && meshCache.rasters === T.rasters) return meshCache;
  const dtm = rastersByRes('dtm'), dom = rastersByRes('dom'), tiles = []; let used = 0, low = Infinity, high = -Infinity, prevR = 0;
  for (const raster of dtm) {
    const loX = Math.max(-range, raster.x0 - s.x + raster.dx * .5), hiX = Math.min(range, raster.x1 - s.x - raster.dx * .5), loY = Math.max(-range, raster.y0 - s.y + raster.dy * .5), hiY = Math.min(range, raster.y1 - s.y - raster.dy * .5);
    if (hiX <= loX || hiY <= loY) continue;
    const reach = Math.min(hiX, hiY, -loX, -loY); if (reach <= prevR + 1) continue;
    const spacing = Math.max(raster.dx, raster.dy, (hiX - loX) / (quality - 1)), nx = Math.ceil((hiX - loX) / spacing) + 1, ny = Math.ceil((hiY - loY) / spacing) + 1;
    const x = Array.from({ length: nx }, (_, i) => loX + (hiX - loX) * i / (nx - 1)), y = Array.from({ length: ny }, (_, i) => loY + (hiY - loY) * i / (ny - 1));
    const inner = prevR - spacing;
    const z = y.map(yy => x.map(xx => {
      if (inner > 0 && Math.abs(xx) < inner && Math.abs(yy) < inner) return null;
      const X = s.x + xx, Y = s.y + yy, d = layerHeight(dtm, X, Y); let v = d;
      if (layer === 'both') { const m = layerHeight(dom, X, Y); if (m !== null) v = d === null ? m : Math.max(d, m); }
      if (v !== null) { if (v < low) low = v; if (v > high) high = v; } return v;
    }));
    used += nx * ny; tiles.push({ x, y, z, spacing }); prevR = reach; if (reach >= range - raster.dx) break;
  }
  return meshCache = { key, rasters: T.rasters, tiles, used, low: fin(low) ? low : 0, high: fin(high) ? high : 1 };
}
function rayPoints(az, el, range, z0) { const out = [], k = Math.max(1, S.mask.refraction); for (let i = 0; i <= 40; i++) { const d = range * i / 40 * 1.4, [X, Y] = siteXY(az, d), x = X - App.terrain.site.x, y = Y - App.terrain.site.y; if (Math.abs(x) > range || Math.abs(y) > range) break; out.push([x, y, z0 + d * Math.tan(el) + d * d / (2 * R_E * k)]); } return out; }
/* ---- Doppler studio: predicted Doppler, rate and tuning plan for the selected pass; optional measured overlay ---- */
const Dop = {
  measured: [],
  carrier(p) { const v = parseFloat($('dpFc').value); return fin(v) && v > 0 ? v : satFreq(p.id); },
  series(p, fMHz) {
    const hz = rate => -fMHz * 1e6 * rate / 299792.458;
    const rows = (this.fine(p) || p.samples.filter(s => fin(s.rate)).map(s => ({ t: s.t, el: s.el / D, kms: s.rate }))).map(r => ({ t: r.t, el: r.el, hz: hz(r.kms) }));
    rows.forEach((r, i) => {
      const a = rows[Math.max(0, i - 1)], b = rows[Math.min(rows.length - 1, i + 1)], dt = (b.t - a.t) / 1000;
      r.rate = dt > 0 ? (b.hz - a.hz) / dt : NaN;
    });
    return rows;
  },
  /* range rate about once a second: the pass samples are too coarse to show the steep part of a high pass */
  fine(p) {
    if (this._fine?.p === p) return this._fine.rows;
    const sat = p.sat || App.sats.find(s => s.id === p.id), obs = sat && observer(); if (!obs) return null;
    const n = clamp(Math.ceil((p.los - p.aos) / 1000), 60, 1500), rows = [];
    for (let i = 0; i <= n; i++) { const t = p.aos + (p.los - p.aos) * i / n, g = geometry(sat, t, obs); if (g) rows.push({ t, el: g.el / D, kms: rangeRate(g, obs) }); }
    this._fine = { p, rows }; return rows;
  },
  at(rows, ms) {
    if (!rows.length || ms < rows[0].t || ms > rows.at(-1).t) return NaN;
    let i = 0; while (i + 1 < rows.length - 1 && rows[i + 1].t < ms) i++;
    const f = (ms - rows[i].t) / (rows[i + 1].t - rows[i].t || 1);
    return rows[i].hz + f * (rows[i + 1].hz - rows[i].hz);
  },
  plan(rows, step, tol) {
    // retune only when the held frequency has drifted by more than `tol` Hz from the prediction
    const out = []; let held = null;
    for (let t = rows[0].t; t <= rows.at(-1).t; t += step * 1000) {
      const hz = this.at(rows, t);
      if (held === null || Math.abs(hz - held) > tol) { held = hz; out.push({ t, hz }); }
    }
    return out;
  },
  parse(text) {
    const out = [];
    for (const line of text.split(/\r?\n/)) {
      const [a, b] = line.split(/[,;\t ]+/); let t = Number(a); const hz = Number(b);
      if (!fin(t) || !fin(hz)) continue; if (t < 1e11) t *= 1000; out.push({ t, hz });
    }
    return out;
  }
};
view({ id: 'doppler', name: 'Doppler studio', icon: '∿',
  html: () => card('Doppler inputs', `<div class="fields">
    <label class="field"><span>Carrier MHz (blank = the pass downlink)</span><input id="dpFc" type="number" step="any" min="1"></label>
    <label class="field"><span>Receiver bandwidth kHz</span><input id="dpBw" type="number" step="any" min="0.1" value="12.5"></label>
    <label class="field"><span>Allowed tuning error Hz</span><input id="dpTol" type="number" step="any" min="1" value="500"></label>
    <label class="field"><span>Plan step s</span><input id="dpStep" type="number" step="1" min="1" max="120" value="5"></label></div>
    <div class="toolbar"><button id="dpPlanCsv">Export tuning plan CSV</button><button id="dpSeriesCsv">Export Doppler series CSV</button>
    <label class="field"><span>Measured carrier CSV (unix seconds, Hz offset)</span><input id="dpMeasured" type="file" accept=".csv,.txt"></label><button id="dpClear">Clear measured</button></div>
    <p class="note" id="dpNote"></p>`)
  + `<div class="kpis" id="dpKpi"></div>
  <div class="grid two">${card('Predicted Doppler shift', plotDiv('dpCurve', 420))}${card('Doppler rate', plotDiv('dpRate', 420))}</div>
  <div class="grid two">${card('Doppler against elevation', plotDiv('dpEl', 380))}${card('Measured minus predicted', plotDiv('dpResid', 380))}</div>
  ${card('Tuning plan (retune when the held frequency is off by more than the allowed error)', '<div class="scroll" id="dpPlan" style="max-height:320px"></div>')}
  <p class="note">Predictions come from SGP4 and the observer position. A measured trace comes from your own recording; this view does not decide identity or reception. See the Evidence observatory Doppler view and the Traceback dossier for recorded-data matching.</p>`,
  init() {
    for (const id of ['dpFc', 'dpBw', 'dpTol', 'dpStep']) $(id).oninput = () => this.render();
    $('dpMeasured').onchange = guard(async () => { const f = $('dpMeasured').files[0]; if (!f) return; Dop.measured = Dop.parse(await f.text()); if (!Dop.measured.length) throw Error('No "unix_seconds, offset_hz" rows found'); toast(Dop.measured.length + ' measured points loaded', 'good'); this.render(); });
    $('dpClear').onclick = () => { Dop.measured = []; $('dpMeasured').value = ''; this.render(); };
    $('dpSeriesCsv').onclick = guard(() => { const c = this.cur(); if (!c) throw Error('Select a pass first'); download('doppler-series.csv', toCSV([['utc', 'elevation_deg', 'doppler_hz', 'rate_hz_per_s'], ...c.rows.map(r => [new Date(r.t).toISOString(), +r.el.toFixed(2), +r.hz.toFixed(1), +r.rate.toFixed(3)])])); });
    $('dpPlanCsv').onclick = guard(() => { const c = this.cur(); if (!c) throw Error('Select a pass first'); download('tuning-plan.csv', toCSV([['utc', 'tune_offset_hz', 'tune_hz'], ...c.plan.map(r => [new Date(r.t).toISOString(), +r.hz.toFixed(1), Math.round(c.f * 1e6 + r.hz)])])); });
  },
  cur() {
    const p = selectedPass(); if (!p) return null;
    const rows = Dop.series(p, Dop.carrier(p)); if (rows.length < 3) return null;
    const f = Dop.carrier(p), plan = Dop.plan(rows, Math.max(1, +$('dpStep').value || 5), Math.max(1, +$('dpTol').value || 500));
    return { p, f, rows, plan };
  },
  render() {
    const c = this.cur();
    if (!c) { for (const id of ['dpCurve', 'dpRate', 'dpEl', 'dpResid']) emptyPlot(id, 'Select a pass with a known downlink'); kpis('dpKpi', []); $('dpPlan').textContent = ''; $('dpNote').textContent = ''; return; }
    const { p, f, rows, plan } = c, bw = Math.max(.1, +$('dpBw').value || 12.5) * 1000, x = rows.map(r => new Date(r.t).toISOString());
    const peak = rows.reduce((a, b) => Math.abs(b.hz) > Math.abs(a.hz) ? b : a), maxRate = rows.reduce((a, b) => Math.abs(b.rate) > Math.abs(a.rate) ? b : a);
    let tca = null; for (let i = 1; i < rows.length; i++) if (rows[i - 1].hz > 0 && rows[i].hz <= 0) { const k = rows[i - 1].hz / (rows[i - 1].hz - rows[i].hz); tca = rows[i - 1].t + k * (rows[i].t - rows[i - 1].t); }
    const span = rows.at(-1).t - rows[0].t, fixedSpan = (() => { const mid = tca ?? (rows[0].t + span / 2); let lo = mid, hi = mid; for (const r of rows) if (Math.abs(r.hz) <= bw / 2) { lo = Math.min(lo, r.t); hi = Math.max(hi, r.t); } return hi - lo; })();
    kpis('dpKpi', [['Carrier', fx(f, 4) + ' MHz', cleanName(p.name)], ['Doppler span', fx(rows[0].hz / 1000, 2) + ' → ' + fx(rows.at(-1).hz / 1000, 2) + ' kHz', 'peak ' + fx(Math.abs(peak.hz) / 1000, 2) + ' kHz'],
      ['Steepest rate', fx(Math.abs(maxRate.rate), 1) + ' Hz/s', 'at ' + hms(maxRate.t) + ' UTC'], ['Zero crossing', tca ? hms(tca) + ' UTC' : 'none in pass', 'closest approach'],
      ['Fixed tune inside ±' + fx(bw / 2000, 2) + ' kHz', fx(fixedSpan / 1000, 0) + ' s', 'of ' + fx(span / 1000, 0) + ' s'], ['Retunes needed', String(plan.length), 'every ≥ ' + fx(+$('dpStep').value || 5, 0) + ' s, tol ' + fx(+$('dpTol').value || 500, 0) + ' Hz']]);
    $('dpNote').textContent = `${cleanName(p.name)} · ${isoS(p.aos)} → ${hms(p.los)} UTC · max ${fx(p.maxEl, 0)}°${p.recorded ? p.sat.frozen ? ' · recorded pass, capture-time elements' : ' · recorded pass, elements loaded here' : ''}`;
    const shade = [{ type: 'rect', xref: 'paper', x0: 0, x1: 1, yref: 'y', y0: -bw / 2, y1: bw / 2, fillcolor: THEME.accent, opacity: .12, line: { width: 0 } }];
    const meas = Dop.measured.filter(m => m.t >= rows[0].t && m.t <= rows.at(-1).t);
    plot('dpCurve', [{ type: 'scatter', mode: 'lines', name: 'Predicted', x, y: rows.map(r => r.hz), line: { color: THEME.accent, width: 2 } },
      { type: 'scatter', mode: 'markers', name: 'Tuning plan', x: plan.map(r => new Date(r.t).toISOString()), y: plan.map(r => r.hz), marker: { color: THEME.text, size: 5 } },
      ...(meas.length ? [{ type: 'scatter', mode: 'markers', name: 'Measured', x: meas.map(m => new Date(m.t).toISOString()), y: meas.map(m => m.hz), marker: { color: '#ff7a59', size: 5 } }] : [])],
      { margin: { l: 62, r: 12, t: 10, b: 36 }, xaxis: axis('UTC', { type: 'date', tickformat: '%H:%M:%S' }), yaxis: axis('Hz'), shapes: shade, showlegend: true, legend: { orientation: 'h', y: 1.12, font: { color: THEME.text } } });
    plot('dpRate', [{ type: 'scatter', mode: 'lines', x, y: rows.map(r => r.rate), line: { color: THEME.accent, width: 2 } }], { margin: { l: 62, r: 12, t: 10, b: 36 }, xaxis: axis('UTC', { type: 'date', tickformat: '%H:%M:%S' }), yaxis: axis('Hz/s') });
    plot('dpEl', [{ type: 'scatter', mode: 'lines', x: rows.map(r => r.el), y: rows.map(r => r.hz), line: { color: THEME.accent, width: 2 } }], { margin: { l: 62, r: 12, t: 10, b: 36 }, xaxis: axis('Elevation °'), yaxis: axis('Hz') });
    if (meas.length) {
      const res = meas.map(m => ({ t: m.t, d: m.hz - Dop.at(rows, m.t) })).filter(r => fin(r.d)), rms = Math.sqrt(res.reduce((a, r) => a + r.d * r.d, 0) / (res.length || 1));
      plot('dpResid', [{ type: 'scatter', mode: 'markers', x: res.map(r => new Date(r.t).toISOString()), y: res.map(r => r.d), marker: { color: '#ff7a59', size: 5 } }], { margin: { l: 62, r: 12, t: 26, b: 36 }, xaxis: axis('UTC', { type: 'date', tickformat: '%H:%M:%S' }), yaxis: axis('Hz'), title: { text: `${res.length} points · RMS ${fx(rms, 1)} Hz`, font: { size: 12, color: THEME.sub } } });
    } else emptyPlot('dpResid', 'Load a measured carrier CSV to compare');
    const tbl = document.createElement('table'), head = tbl.createTHead().insertRow();
    for (const h of ['UTC', 'Offset Hz', 'Tune MHz']) head.insertCell().textContent = h;
    const body = tbl.createTBody(); for (const r of plan.slice(0, 400)) { const row = body.insertRow(); row.insertCell().textContent = hms(r.t); row.insertCell().textContent = fx(r.hz, 0); row.insertCell().textContent = fx(f + r.hz / 1e6, 6); }
    $('dpPlan').replaceChildren(tbl);
  }
});
view({ id: 'terrain', name: 'Terrain', icon: '▲',
  html: () => card('Kartverket terrain (DTM) and surface (DOM)', `<div class="toolbar"><button id="tLoad" class="primary" title="Cached rasters from the receiver host; downloaded there when missing">Load real terrain</button><button id="tFetch" title="The receiver host downloads fresh Kartverket rasters (≈15 MB)">Download again</button><button id="tPublish" title="soapy_power recomputes this horizon from the same rasters and uses it for predictions and reports">Publish terrain mask</button>${fields('obs.agl', 'obs.datum', 'mask.domExclude', 'mask.refraction', 'mask.source')}</div><p class="status" id="tStatus" role="status"></p>`, { full: false }) +
    card('3D scene', `<div class="toolbar">${sel('tRadius', 'Radius', [['250', '250 m'], ['1000', '1 km'], ['5000', '5 km'], ['20000', '20 km'], ['50000', '50 km']], '5000')}${sel('tQuality', 'Mesh per axis', [['160', '160'], ['256', '256'], ['384', '384'], ['512', '512'], ['768', '768'], ['1024', '1024 (heavy)']], '256')}${sel('tEx', 'Vertical ×', [['1', '1'], ['2', '2'], ['5', '5'], ['10', '10']], '2')}${sel('tLayer', 'Surface', [['both', 'DTM + DOM'], ['dtm', 'DTM only']], 'both')}${sel('tHeight', 'Height', [['620', 'Normal'], ['900', 'Tall'], ['1200', 'Extra tall']], '620')}<label class="f inline chk"><input id="tRays" type="checkbox" checked><span>Satellite rays</span></label><label class="f inline chk"><input id="tHor" type="checkbox" checked><span>Horizon obstacles</span></label></div>${plotDiv('tScene', 620)}<p class="note" id="tNote"></p>`) +
    card('360° terrain horizon', `<div class="toolbar"><button id="tSectors">Copy into 8-sector profile</button><button id="tCsv">Horizon CSV</button></div>${plotDiv('tHorizon', 340)}${plotDiv('tDist', 220)}`) +
    card('Terrain profile and first Fresnel zone', `<div class="toolbar"><label class="f"><span>Azimuth <output id="tAzOut">0</output>°</span><input id="tAz" type="range" min="0" max="359" value="0"></label><label class="f inline chk"><input id="tFollow" type="checkbox" checked><span>Follow selected satellite</span></label>${sel('tPr', 'Distance', [['300', '300 m'], ['2000', '2 km'], ['10000', '10 km'], ['50000', '50 km']], '10000')}</div>${plotDiv('tProfile', 400)}<p class="note" id="tProfNote"></p>`),
  init() {
    $('tLoad').onclick = guard(async () => { if (!observer() && !Soapy.observer) await geocode(); await loadTerrain(); });
    $('tFetch').onclick = guard(async () => { await loadTerrain(true); });
    $('tPublish').onclick = guard(async () => { await publishMask('terrain'); });
    for (const i of ['tRadius', 'tQuality', 'tEx', 'tLayer', 'tRays', 'tHor']) $(i).onchange = () => this.scene();
    $('tHeight').onchange = () => { $('tScene').style.height = $('tHeight').value + 'px'; this.scene(); };
    $('tAz').oninput = () => { $('tFollow').checked = false; this.profile(); }; $('tFollow').onchange = $('tPr').onchange = () => this.profile();
    $('tSectors').onclick = guard(() => { const h = App.terrain.horizon; if (!h) throw Error('Load terrain first'); S.mask.sectors = [0, 45, 90, 135, 180, 225, 270, 315].map(a => { let m = 0; for (let k = -22; k <= 22; k++) m = Math.max(m, h.el[mod(a + k, 360)]); return +clamp(m, 0, 89).toFixed(1); }); saveSettings(); Bus.emit('settings'); setK('mask.source', 'manual'); invalidate(); toast('Sector maxima copied; mask source set to 8-sector profile', 'good'); });
    $('tCsv').onclick = guard(() => { const h = App.terrain.horizon; if (!h) throw Error('Load terrain first'); download('terrain-horizon.csv', toCSV([['azimuth_deg', 'horizon_deg', 'obstacle_distance_m', 'data_coverage'], ...Array.from(h.el, (e, a) => [a, e, h.dist[a], h.cover[a]])])); });
    Bus.on('terrain-status', () => { $('tStatus').textContent = App.terrain.status; $('tLoad').disabled = $('tFetch').disabled = App.terrain.busy; });
  },
  render() { $('tStatus').textContent = App.terrain.status; this.scene(); this.horizon(); this.profile(); },
  scene() {
    const T = App.terrain, s = T.site; if (!s) { $('tNote').textContent = ''; return emptyPlot('tScene', T.busy ? T.status : 'No terrain loaded. No synthetic fallback is shown here.'); }
    const range = +$('tRadius').value, mesh = mergedMesh(range, +$('tQuality').value, $('tLayer').value), z0 = s.ground + S.obs.agl;
    if (!mesh.tiles.length) return emptyPlot('tScene', 'No DTM covers this radius');
    const traces = mesh.tiles.map((t, i) => ({ type: 'surface', x: t.x, y: t.y, z: t.z, colorscale: GROUND, cmin: mesh.low, cmax: Math.max(mesh.low + 1, mesh.high), showscale: i === 0, colorbar: { title: { text: 'm' }, thickness: 12, tickfont: { color: THEME.sub } }, connectgaps: false, name: `Terrain ${fx(t.spacing, 1)} m`, lighting: { ambient: .6, diffuse: .9, roughness: .9, specular: .05 }, hovertemplate: 'E %{x:.0f} m N %{y:.0f} m<br>Height %{z:.1f} m<extra></extra>' }));
    traces.push(line3([[0, 0, s.ground], [0, 0, z0]], '#fbb315', 'Mast'), { type: 'scatter3d', mode: 'markers', x: [0], y: [0], z: [z0], name: 'Antenna', marker: { size: 5, color: '#fbb315' } });
    if ($('tHor').checked && T.horizon) { const pts = [], cd = []; for (let a = 0; a < 360; a += 2) { const d = T.horizon.dist[a]; if (!fin(d) || d > range) continue; const [X, Y] = siteXY(a * D, d); pts.push([X - s.x, Y - s.y, z0 + d * Math.tan(T.horizon.el[a] * D) + d * d / (2 * R_E * S.mask.refraction)]); cd.push([a, T.horizon.el[a], d]); }
      traces.push({ type: 'scatter3d', mode: 'markers', name: 'Horizon-defining points', x: pts.map(p => p[0]), y: pts.map(p => p[1]), z: pts.map(p => p[2]), marker: { size: 3.5, color: '#e24d8b' }, customdata: cd, hovertemplate: 'Az %{customdata[0]}°: %{customdata[1]:.2f}° at %{customdata[2]:.0f} m<extra></extra>' }); }
    if ($('tRays').checked) { const l = App.now.filter(x => x.el > 0); for (const k of Object.keys(STATE)) { const v = l.filter(x => x.state === k).flatMap(x => [...rayPoints(x.az, x.el, range, z0).filter(p => p[2] < mesh.high + range * .25), null]); if (v.length) traces.push(line3(v, STATE[k].color, 'Rays · ' + STATE[k].short, { line: { color: STATE[k].color, width: 3 } })); }
      const me = l.find(x => x.id === App.selected); if (me) { const p = rayPoints(me.az, me.el, range, z0).filter(p => p[2] < mesh.high + range * .25), e = p.at(-1); if (e) traces.push({ type: 'scatter3d', mode: 'lines+text', x: p.map(q => q[0]), y: p.map(q => q[1]), z: p.map(q => q[2]), text: p.map((q, i) => i === p.length - 1 ? me.name : ''), textfont: { color: '#fff' }, line: { color: '#fff', width: 6 }, name: me.name }); } }
    const zr = Math.max(60, mesh.high - mesh.low) * 1.35, zlo = mesh.low - 5, ratio = clamp(zr / (2 * range) * +$('tEx').value, .02, 1.2);
    plot('tScene', traces, { margin: { l: 0, r: 0, t: 0, b: 0 }, legend: { x: 0, y: 1, font: { color: THEME.sub, size: 11 } }, scene: { bgcolor: '#07101b', aspectmode: 'manual', aspectratio: { x: 1, y: 1, z: ratio }, xaxis: axis3('UTM east m', { range: [-range, range] }), yaxis: axis3('UTM north m', { range: [-range, range] }), zaxis: axis3('Height m', { range: [zlo, zlo + zr], nticks: 3 }), camera: { eye: { x: .1, y: -1.25, z: .85 } } }, uirevision: 't' + range });
    $('tNote').textContent = `${mesh.used.toLocaleString()} mesh points · spacing ${mesh.tiles.map(t => fx(t.spacing, 1) + ' m').join(' / ')} · vertical ×${$('tEx').value} · grid north differs from true north by ${fx(-s.convergence / D, 2)}°.`;
  },
  horizon() {
    const h = App.terrain.horizon; if (!h) { emptyPlot('tHorizon', 'Load terrain to compute the real horizon'); return emptyPlot('tDist', 'Obstacle distance appears after terrain load'); }
    const a = Array.from({ length: 360 }, (_, i) => i), up = App.now.filter(s => s.el > -.05), sp = selectedPass();
    const traces = [{ type: 'scatter', mode: 'lines', x: a, y: Array.from(h.el), fill: 'tozeroy', fillcolor: 'rgba(0,168,136,.25)', line: { color: '#00a888', width: 2 }, name: 'Computed DTM/DOM', hovertemplate: 'Az %{x}°: %{y:.2f}°<extra></extra>' },
      { type: 'scatter', mode: 'lines', x: a, y: a.map(i => sectorAt(S.mask.sectors, i * D)), line: { color: '#fbb315', width: 2, dash: 'dot' }, name: 'Assumed sectors' }];
    if (App.grid?.horizon) traces.push({ type: 'scatter', mode: 'lines', x: a, y: Array.from(App.grid.horizon), line: { color: '#9887ef', width: 1.5 }, name: 'Grid lab' });
    if (Soapy.mask) traces.push({ type: 'scatter', mode: 'lines', x: a, y: a.map(i => Soapy.maskDeg(i)), line: { color: '#e24d8b', width: 1.5, dash: 'dash' }, name: 'soapy_power published' });
    if (sp) traces.push({ type: 'scatter', mode: 'lines', x: sp.samples.map((s, i, l) => i && Math.abs(s.az - l[i - 1].az) > Math.PI ? null : s.az / D), y: sp.samples.map(s => s.el / D), line: { color: THEME.accent, width: 3 }, name: sp.name + ' pass', connectgaps: false });
    if (up.length) traces.push({ type: 'scatter', mode: 'markers', x: up.map(s => s.az / D), y: up.map(s => s.el / D), text: up.map(s => s.name), marker: { size: 9, color: up.map(s => STATE[s.state].color), line: { color: '#fff', width: 1 } }, name: 'Satellites now', hovertemplate: '%{text}<br>Az %{x:.1f}° El %{y:.1f}°<extra></extra>' });
    const top = Math.max(20, ...h.el, ...S.mask.sectors, sp?.maxEl || 0) + 5;
    plot('tHorizon', traces, { legend: { orientation: 'h', y: 1.1, font: { color: THEME.sub } }, xaxis: axis('Azimuth °', { range: [0, 360], dtick: 45 }), yaxis: axis('Elevation °', { range: [Math.min(-2, ...h.el), Math.min(90, top)] }) });
    plot('tDist', [{ type: 'bar', x: a, y: Array.from(h.dist), marker: { color: Array.from(h.cover), colorscale: SEQ, cmin: 0, cmax: 1, showscale: true, colorbar: { title: { text: 'coverage' }, thickness: 10, tickfont: { color: THEME.sub } } }, customdata: Array.from(h.cover, c => c * 100), hovertemplate: 'Az %{x}°: obstacle at %{y:.0f} m<br>data coverage %{customdata:.0f}%<extra></extra>' }], { showlegend: false, bargap: 0, xaxis: axis('Azimuth °', { range: [0, 360], dtick: 45 }), yaxis: axis('Obstacle distance m', { type: 'log' }) });
  },
  profile() {
    const T = App.terrain, h = T.horizon; if (!h) { $('tProfNote').textContent = ''; return emptyPlot('tProfile', 'Load terrain to see profiles'); }
    const cur = App.now.find(s => s.id === App.selected); let el = null;
    if ($('tFollow').checked && cur && cur.el > 0) { $('tAz').value = Math.round(cur.az / D) % 360; el = cur.el; }
    const a = +$('tAz').value; $('tAzOut').textContent = a;
    const r = h.rays[a], max = +$('tPr').value, s = T.site, z0 = s.ground + S.obs.agl, curv = d => d * d / (2 * R_E * S.mask.refraction), dtm = rastersByRes('dtm'), x = [], surf = [], bare = [];
    for (let i = 0; i < r.n && r.d[i] <= max; i++) { const d = r.d[i], [X, Y] = siteXY(a * D, d); x.push(d); surf.push(r.h[i] + z0 + curv(d)); bare.push(layerHeight(dtm, X, Y)); }
    const lam = C / (S.rf.freq * 1e6), horiz = h.el[a] * D, ang = el ?? horiz, ray = x.map(d => z0 + d * Math.tan(ang) + curv(d));
    plot('tProfile', [{ type: 'scatter', mode: 'lines', x, y: bare, name: 'Ground (DTM)', line: { color: '#a8906a', width: 2 } }, { type: 'scatter', mode: 'lines', x, y: surf, name: 'Surface used (DTM/DOM)', line: { color: '#00a888', width: 1.5 } },
      { type: 'scatter', mode: 'lines', x, y: ray, name: el !== null ? `Ray to ${cur.name} (${fx(el / D, 1)}°)` : `Grazing horizon ray (${fx(h.el[a], 2)}°)`, line: { color: THEME.accent, width: 2 } },
      { type: 'scatter', mode: 'lines', x, y: ray.map((v, i) => v - Math.sqrt(lam * x[i]) / Math.cos(ang)), name: 'Lower first Fresnel edge', line: { color: THEME.accent, width: 1, dash: 'dash' } }], { legend: { orientation: 'h', y: 1.12, font: { color: THEME.sub } }, hovermode: 'x unified', xaxis: axis('Ground distance m'), yaxis: axis('Source height m', surf.length ? { range: [Math.min(...surf, z0) - 5, Math.max(...surf, ...ray.filter((_, i) => x[i] < Math.max(200, h.dist[a] * 1.5 || 0)), z0) + 15] } : {}) });
    $('tProfNote').textContent = `Azimuth ${a}° ${compass(a)}: horizon ${fx(h.el[a], 2)}° set at ${fx(h.dist[a], 0)} m · data coverage ${fx(h.cover[a] * 100, 0)}%. Unknown coverage is never treated as verified clear.`;
  },
  tickEvery: 3000, tick() { this.scene(); this.horizon(); if ($('tFollow').checked) this.profile(); }
});

/* ===== Space-to-terrain propagation ===== */
const LAYERS = [['Troposphere top', 12e3], ['Stratosphere top', 50e3], ['D region', 90e3], ['E region', 150e3], ['F1 region', 250e3], ['F2 region', 500e3], ['Upper ionosphere', 1000e3]];
function shellDistance(o, u, h) { if(typeof SceneModel!=='undefined')return SceneModel.shellDistance(o,u,h)??Infinity; const ax = [WGS_A + h, WGS_A + h, WGS_B + h], v = o.map((x, i) => x / ax[i]), w = u.map((x, i) => x / ax[i]), a = dot(w, w), b = dot(v, w), c = dot(v, v) - 1, disc = b * b - a * c; return disc < 0 ? Infinity : Math.max(0, (-b + Math.sqrt(disc)) / a); }
function propProfile(s, radius) {
  if(window.SceneViews)return SceneViews.profile(s,radius);
  const T = App.terrain, h = T.horizon; if (!h || !T.site) return [];
  const a = Math.round(mod(s.az / D, 360)) % 360, r = h.rays[a], z0 = T.site.ground + S.obs.agl, k = Math.max(1, S.mask.refraction), lam = C / (s.f * 1e6), Dm = s.range * 1000, out = [];
  for (let i = 0; i < r.n && r.d[i] <= radius; i++) { const d = r.d[i], curv = d * d / (2 * R_E * k); out.push({ d, z: r.h[i] + z0 + curv, ray: z0 + d * Math.tan(s.el) + curv, fr: Math.sqrt(lam * d * Math.max(0, Dm - d) / Dm), x: d * Math.sin(s.az), y: d * Math.cos(s.az) }); }
  return out;
}
function propSample() { let s = App.now.find(s => s.id === App.selected), when = 'now'; if (!s || s.el <= 0) { const p = selectedPass(); if (p) { s = p.samples.reduce((a, b) => b.el > a.el ? b : a); when = 'at culmination of the selected pass'; } } return s ? { s, when } : null; }
view({ id: 'prop', name: 'Propagation', icon: '➶',
  html: () => card('Space-to-antenna geometry', `<div class="toolbar">${sel('pView', 'Scene', [['all', 'All satellites + atmosphere'], ['one', 'Selected satellite + atmosphere'], ['local', 'Local Fresnel volume + terrain']], 'one')}${sel('pRadius', 'Local radius', [['250', '250 m'], ['1000', '1 km'], ['5000', '5 km'], ['20000', '20 km']], '1000')}<label class="f inline chk"><input id="pShells" type="checkbox" checked><span>Atmospheric surfaces</span></label><label class="f inline chk"><input id="pLog" type="checkbox" checked><span>Radially compressed (all layers visible)</span></label><button id="pExport">Export ray CSV</button></div>${fields('noise.tec', 'noise.mag', 'noise.atmos', 'noise.iono')}<p class="status" id="pStatus"></p>${plotDiv('pSpace', 780)}`) +
    `<div class="grid two">${card('Terrain profile along the ray', plotDiv('pProfile', 420))}${card('Atmospheric & ionospheric crossings', '<div class="scroll" id="pLayers" style="height:420px"></div>', { full: false })}</div>${card('Fresnel radius and cumulative loss along the whole path', plotDiv('pAlong', 380))}${card('All satellites', '<div class="scroll" id="pTable" style="max-height:420px"></div>', { full: false })}`,
  init() {
    for (const i of ['pView', 'pRadius', 'pShells', 'pLog']) $(i).onchange = () => this.render();
    $('pExport').onclick = guard(() => { const c = propSample(); if (!c) throw Error('No ray to export'); const radius = +$('pRadius').value, p = propProfile(c.s, radius);
      const rows = p.length ? p : Array.from({ length: 200 }, (_, i) => { const d = radius * (i + 1) / 200, Dm = c.s.range * 1000; return { d, z: null, ray: observer().height + d * Math.tan(c.s.el), fr: Math.sqrt(C / (c.s.f * 1e6) * d * (Dm - d) / Dm), x: d * Math.sin(c.s.az), y: d * Math.cos(c.s.az) }; });
      download('propagation-profile.csv', toCSV([['distance_m', 'ray_height_m', 'surface_height_m', 'fresnel_radius_m', 'east_m', 'north_m'], ...rows.map(r => [r.d, r.ray, r.z, r.fr, r.x, r.y])])); });
  },
  render() {
    const c = propSample(), obs = observer();
    if (!c || !obs) { $('pStatus').textContent = 'Needs an observer position and orbital data.'; for (const i of ['pSpace', 'pProfile', 'pAlong']) emptyPlot(i, 'No ray'); table('pTable', LIVE_COLS, []); table('pLayers', [], []); return; }
    const { s, when } = c, o = [obs.ecf.x, obs.ecf.y, obs.ecf.z].map(v => v * 1000), toU = x => { const u = dirENU(x.az, x.el); return [0, 1, 2].map(k => u[0] * obs.east[k] + u[1] * obs.north[k] + u[2] * obs.up[k]); };
    $('pStatus').textContent = `${s.name} ${when} · ${isoS(s.t)} UTC · ${STATE[s.state].label} · ${App.terrain.horizon ? 'DTM/DOM profile' : 'terrain not loaded'} · straight-ray scenario atmosphere`;
    this.space(s, obs, o, toU); this.profile(s);
    const u = toU(s), Dm = s.range * 1000;
    table('pLayers', [{ h: 'Boundary', v: r => r[0] }, { h: 'Altitude km', num: 1, v: r => r[1] / 1000, f: r => fx(r[1] / 1000, 0) }, { h: 'Slant distance km', num: 1, v: r => r[2], f: r => r[2] === null ? 'above satellite / no crossing' : fx(r[2] / 1000, 1) }, { h: 'Time of flight µs', num: 1, v: r => r[2], f: r => r[2] === null ? '—' : fx(r[2] / C * 1e6, 1) }, { h: 'FSPL there dB', num: 1, v: r => r[2], f: r => r[2] === null ? '—' : fx(fsplDb(r[2] / 1000, s.f), 1) }],
      LAYERS.map(([n, h]) => { const d = s.el < 0 ? Infinity : shellDistance(o, u, h); return [n, h, d < Dm ? d : null]; }).concat([['Satellite', s.alt * 1000, Dm]]));
    const d = Array.from({ length: 240 }, (_, i) => Math.max(1, Dm * (i / 239) ** 2.5)), lam = C / (s.f * 1e6);
    plot('pAlong', [{ type: 'scatter', mode: 'lines', x: d.map(v => v / 1000), y: d.map(v => Math.sqrt(lam * v * Math.max(0, Dm - v) / Dm)), name: 'Fresnel radius m', line: { color: THEME.accent, width: 2 } },
      { type: 'scatter', mode: 'lines', x: d.map(v => v / 1000), y: d.map(v => fsplDb(v / 1000, s.f)), name: 'Free-space loss dB', xaxis: 'x2', yaxis: 'y2', line: { color: '#e76624', width: 2 } }], { showlegend: false, grid: { rows: 1, columns: 2, pattern: 'independent' }, xaxis: axis('Distance from antenna km'), yaxis: axis('First Fresnel radius m'), xaxis2: axis('Distance from antenna km', { type: 'log' }), yaxis2: axis('Free-space loss dB') });
    table('pTable', [...LIVE_COLS.slice(0, 4), { h: 'FSPL dB', num: 1, v: x => x.fspl, f: x => fx(x.fspl, 2) }, { h: 'Air dB', num: 1, v: x => x.atm, f: x => fx(x.atm, 3) }, { h: 'Diff dB', num: 1, v: x => x.diff, f: x => fx(x.diff, 2) }, { h: 'Fresnel ratio', num: 1, v: x => x.fres, f: x => fin(x.fres) ? fx(clamp(x.fres, -99, 99), 2) : '—' }, { h: 'Obstacle m', num: 1, v: x => x.obstacle, f: x => fx(x.obstacle, 0) }, { h: 'Faraday °', num: 1, v: x => x.far, f: x => fx(x.far, 1) }, { h: 'Delay ns', num: 1, v: x => x.delay, f: x => fx(x.delay, 1) }, { h: 'SNR dB', num: 1, v: x => x.snr, f: x => fx(x.snr, 1) }],
      App.now.filter(x => x.state !== 'earth').sort((a, b) => b.el - a.el), { onRow: x => selectSat(x.id), selected: x => x.id === App.selected, empty: 'No satellites above the Earth limb' });
  },
  space(s, obs, o, toU) {
    const mode = $('pView').value, local = mode === 'local', compress = $('pLog').checked && !local, traces = [], radius = +$('pRadius').value;
    if (local) {
      const lam = C / (s.f * 1e6), Dm = s.range * 1000, u = dirENU(s.az, s.el), v = [Math.cos(s.az), -Math.sin(s.az), 0], w = [-Math.sin(s.el) * Math.sin(s.az), -Math.sin(s.el) * Math.cos(s.az), Math.cos(s.el)], X = [], Y = [], Z = [], len = radius / Math.max(.15, Math.cos(s.el));
      for (let i = 0; i <= 60; i++) { const d = len * i / 60, fr = Math.sqrt(lam * d * (Dm - d) / Dm), ring = Array.from({ length: 33 }, (_, j) => u.map((k, l) => d * k + fr * (v[l] * Math.cos(j * Math.PI / 16) + w[l] * Math.sin(j * Math.PI / 16)))); X.push(ring.map(p => p[0])); Y.push(ring.map(p => p[1])); Z.push(ring.map(p => p[2])); }
      traces.push({ type: 'surface', x: X, y: Y, z: Z, opacity: .35, showscale: false, colorscale: [[0, '#61dfff'], [1, '#61dfff']], name: 'First Fresnel volume', showlegend: true, hoverinfo: 'name' });
      traces.push(line3([[0, 0, 0], u.map(k => k * len)], STATE[s.state].color, s.name + ' ray', { line: { color: STATE[s.state].color, width: 6 } }));
      const T = App.terrain;
      if (T.site) { const N = 121, z0 = T.site.ground + S.obs.agl, dtm = rastersByRes('dtm'), dom = rastersByRes('dom'), gx = Array.from({ length: N }, (_, i) => radius * (2 * i / (N - 1) - 1)), gz = gx.map(y => gx.map(x => { const d = Math.hypot(x, y), [E, Nn] = siteXY(Math.atan2(x, y), d); let z = layerHeight(dtm, E, Nn); if (d >= S.mask.domExclude) { const m = layerHeight(dom, E, Nn); if (m !== null) z = z === null ? m : Math.max(z, m); } return z === null ? null : z - z0 - d * d / (2 * R_E * S.mask.refraction); }));
        traces.push({ type: 'surface', x: gx, y: gx, z: gz, colorscale: GROUND, name: 'DTM/DOM relative to antenna', connectgaps: false, showscale: false, showlegend: true, hovertemplate: 'E %{x:.0f} N %{y:.0f}<br>Rel. height %{z:.1f} m<extra></extra>' }); }
      traces.push({ type: 'scatter3d', mode: 'markers', x: [0], y: [0], z: [0], name: 'Antenna', marker: { size: 5, color: '#fbb315' } });
      return plot('pSpace', traces, { margin: { l: 0, r: 0, t: 0, b: 0 }, legend: { x: 0, y: 1, font: { color: THEME.sub } }, scene: scene3('East m', 'North m', 'Up m (relative)', { camera: { eye: { x: .5, y: -1.5, z: .6 } } }), uirevision: 'loc' + radius });
    }
    /* radial compression: altitude h km -> log(1 + h/50) so thin layers stay readable */
    const k0 = 50, map = p => { if (!compress) return p.map(v => v / 1000); const e = p.map((v, i) => v + o[i]), r = Math.hypot(...e), h = Math.max(0, r - R_E), r2 = R_E + 900000 * Math.log1p(h / (k0 * 1000)); return e.map((v, i) => (v / r * r2 - o[i] * (R_E / Math.hypot(...o))) / 1000); };
    const enuOf = rel => [dot(rel, obs.east), dot(rel, obs.north), dot(rel, obs.up)];
    const pt = (u, d) => { const m = map(u.map(v => v * d)); return enuOf(m); };
    const list = mode === 'all' ? App.now.filter(x => x.state !== 'earth') : [s];
    if (mode === 'all' && !list.some(x => x.id === s.id)) list.push(s);
    for (const q of list) { const u = toU(q), Dm = q.range * 1000, path = Array.from({ length: 61 }, (_, i) => pt(u, Dm * (i / 60) ** 2)), me = q.id === s.id;
      traces.push({ type: 'scatter3d', mode: 'lines+text', x: path.map(p => p[0]), y: path.map(p => p[1]), z: path.map(p => p[2]), text: path.map((_, i) => i === 60 ? q.name : ''), textfont: { size: me ? 13 : 10, color: me ? '#fff' : THEME.sub }, name: q.name + ' · ' + STATE[q.state].short, line: { width: me ? 7 : 3, color: STATE[q.state].color }, showlegend: me, hoverinfo: 'name' }); }
    const u = toU(s), Dm = s.range * 1000;
    if (!compress) { const lam = C / (s.f * 1e6), ud = dirENU(s.az, s.el), v = [Math.cos(s.az), -Math.sin(s.az), 0], w = [-Math.sin(s.el) * Math.sin(s.az), -Math.sin(s.el) * Math.cos(s.az), Math.cos(s.el)], X = [], Y = [], Z = [];
      for (let i = 0; i <= 48; i++) { const d = Dm * i / 48, fr = Math.sqrt(lam * d * (Dm - d) / Dm), ring = Array.from({ length: 25 }, (_, j) => ud.map((k, l) => (d * k + fr * (v[l] * Math.cos(j * Math.PI / 12) + w[l] * Math.sin(j * Math.PI / 12))) / 1000)); X.push(ring.map(p => p[0])); Y.push(ring.map(p => p[1])); Z.push(ring.map(p => p[2])); }
      traces.push({ type: 'surface', x: X, y: Y, z: Z, opacity: .35, showscale: false, colorscale: [[0, '#61dfff'], [1, '#61dfff']], name: 'First Fresnel volume (true width)', showlegend: true, hoverinfo: 'name' }); }
    const marks = LAYERS.map(([n, h]) => [n, h, shellDistance(o, u, h)]).filter(m => s.el > 0 && m[2] < Dm).map(m => [m, pt(u, m[2])]);
    if (marks.length) traces.push({ type: 'scatter3d', mode: 'markers+text', x: marks.map(m => m[1][0]), y: marks.map(m => m[1][1]), z: marks.map(m => m[1][2]), text: marks.map(m => compress || m[0][1] >= 90e3 ? m[0][0] + ' · ' + m[0][1] / 1000 + ' km' : ''), textposition: marks.map((_, i) => i % 2 ? 'middle left' : 'middle right'), hovertext: marks.map(m => `${m[0][0]} · ${m[0][1] / 1000} km · slant ${fx(m[0][2] / 1000, 1)} km`), hoverinfo: 'text', textfont: { size: 10, color: '#a9ccff' }, marker: { size: 5, color: '#83bfff' }, name: 'Layer crossings' });
    if ($('pShells').checked) {
      /* spherical caps around the observer, sized to the scene */
      /* central angle to the farthest sub-satellite point shown, so the cap is sized to the rays */
      const gamma = q => Math.acos(clamp((o[0] * q.ecf.x + o[1] * q.ecf.y + o[2] * q.ecf.z) / (Math.hypot(...o) * Math.hypot(q.ecf.x, q.ecf.y, q.ecf.z)), -1, 1)), reach = clamp(Math.max(...list.map(gamma)) * 1.35, .1, Math.PI), up = obs.up, e = obs.east, n = obs.north, oo = Math.hypot(...o);
      for (const [name, h, op] of [['Earth', 0, .95], ['Troposphere 12 km', 12e3, .16], ['D region 90 km', 90e3, .12], ['F1 250 km', 250e3, .09], ['F2 500 km', 500e3, .07]]) {
        const X = [], Y = [], Z = [], rr = compress ? R_E + 900000 * Math.log1p(h / (k0 * 1000)) : oo + h - (obs.height);
        for (let j = 0; j <= 24; j++) { const x = [], y = [], z = [], g = reach * j / 24; for (let i = 0; i <= 48; i++) { const b = TWO_PI * i / 48, p = [0, 1, 2].map(k => rr * (up[k] * Math.cos(g) + Math.sin(g) * (e[k] * Math.sin(b) + n[k] * Math.cos(b))) - (compress ? o[k] * R_E / oo : o[k])); const q = enuOf(p.map(v => v / 1000)); x.push(q[0]); y.push(q[1]); z.push(q[2]); } X.push(x); Y.push(y); Z.push(z); }
        const col = h === 0 ? '#2c5570' : '#75b9ff'; traces.push({ type: 'surface', x: X, y: Y, z: Z, opacity: op, showscale: false, colorscale: [[0, col], [1, col]], name, showlegend: true, hoverinfo: 'name' });
      }
    }
    traces.push({ type: 'scatter3d', mode: 'markers', x: [0], y: [0], z: [0], name: 'Antenna', marker: { size: 5, color: '#fbb315' } });
    plot('pSpace', traces, { margin: { l: 0, r: 0, t: 0, b: 0 }, legend: { x: 0, y: 1, font: { color: THEME.sub } }, scene: scene3(...(compress ? ['East (compressed)', 'North (compressed)', 'Up (compressed)'] : ['East km', 'North km', 'Up km']), { camera: { eye: { x: 1.15, y: -.95, z: .45 } } }), uirevision: 'p' + mode + compress });
  },
  profile(s) {
    const p = propProfile(s, +$('pRadius').value);
    if (!p.length) return emptyPlot('pProfile', 'Terrain profile unavailable · no fabricated terrain');
    const cos = Math.max(.05, Math.cos(s.el)), nearTop = Math.max(...p.map(q => q.z)) + 30;
    plot('pProfile', [{ type: 'scatter', mode: 'lines', name: 'DTM/DOM', x: p.map(x => x.d), y: p.map(x => x.z), line: { color: '#00a888', width: 2 }, fill: 'tozeroy', fillcolor: 'rgba(0,168,136,.15)' }, { type: 'scatter', mode: 'lines', name: 'Direct ray', x: p.map(x => x.d), y: p.map(x => x.ray), line: { color: THEME.accent, width: 2 } }, { type: 'scatter', mode: 'lines', name: 'Lower Fresnel edge', x: p.map(x => x.d), y: p.map(x => x.ray - x.fr / cos), line: { color: THEME.accent, width: 1, dash: 'dash' } }],
      { legend: { orientation: 'h', y: 1.12, font: { color: THEME.sub } }, hovermode: 'x unified', xaxis: axis('Ground distance m'), yaxis: axis('Source height m', { range: [Math.min(...p.map(x => x.z)) - 5, nearTop + 60] }) });
  },
  tickEvery: 3000, tick() { this.render(); }
});

/* ===== Grid lab: imported terrain, placement and mounting-height optimisation ===== */
const LAB = { results: null, horizons: null, heights: null, cache: null };
/* geometric samples independent of the active mask, so candidate sites can be compared fairly */
async function geomSamples(maxN = 20000) {
  const obs = observer(); if (!obs) throw Error('Set the observer position first'); const sats = activeSats(); if (!sats.length) throw Error('Load orbital elements first');
  const t0 = App.t0, span = S.time.hours * 3600000; let step = Math.max(20, S.time.step) * 1000; step = Math.max(step, Math.ceil(sats.length * span / 600000 / 1000) * 1000);
  const out = []; let slice = performance.now(), total = 0;
  for (const sat of sats) for (let t = t0; t <= t0 + span; t += step) {
    const g = geometry(sat, t, obs); total++; if (g && g.el >= Math.max(0, S.mask.minEl * D) && !earthBlocked(obs.ecf, g.ecf)) out.push({ az: g.az, el: g.el, range: g.range, f: satFreq(sat.id), t, id: sat.id });
    if (performance.now() - slice > 40) { await sleep(); slice = performance.now(); }
  }
  return { list: thin(out, maxN), visible: out.length, total, step: step / 1000 };
}
const elevAt = (el, az) => profileAt(el, az) * D;
function raysLoss(r, s) { const lam = C / (s.f * 1e6), te = Math.tan(s.el), ce = Math.cos(s.el); let f = Infinity; for (const [d, h] of r) { const q = (d * te - h) * ce / Math.sqrt(lam * d); if (q < f) f = q; } return fin(f) ? { loss: knifeLoss(-Math.SQRT2 * f), fres: f } : { loss: 0, fres: Infinity }; }
const parseList = (text, n) => text.trim().split(/\n/).filter(x => x.trim()).map(l => { const v = l.split(',').map(Number); if (v.length !== n || !v.every(fin)) throw Error('Each candidate line needs ' + n + ' numbers: ' + l); return v; });
async function runLab() {
  const g = App.grid?.data; if (!g) throw Error('Import a grid or load the synthetic test terrain first');
  const cs = parseList($('gCand').value, 3); if (!cs.length || cs.length > 20) throw Error('Give 1–20 candidates');
  for (const c of cs) if (gridHeight(g, c[0], c[1]) === null || !(c[2] > 0)) throw Error(`Candidate ${c.join(', ')} must lie inside the grid with height above surface > 0`);
  const base = await geomSamples(8000); if (!base.list.length) throw Error('No geometric passes in the window');
  const status = s => $('gStatus').textContent = s, kappas = [0, 1, 2, 3, 4], heads = [0, 45, 90, 135, 180, 225, 270, 315], results = [], model = antennaModel(), obs = observer();
  const ts = systemTemp(S.noise.taMode === 'manual' ? S.noise.ta : antennaTemp(App.t, obs, S.rf.freq, model)), nd = noiseDbm(ts);
  for (let ci = 0; ci < cs.length; ci++) {
    const [e, n, agl] = cs[ci], ground = gridHeight(g, e, n), z = ground + agl, { el, rays } = gridRays(g, e, n, z);
    status(`Candidate ${ci + 1}/${cs.length}: obstruction…`); await sleep();
    const q = base.list.map(s => raysLoss(rays[Math.round(mod(s.az / D, 360)) % 360], s)), vis = base.list.filter(s => s.el >= elevAt(el, s.az)).length;
    const clear = q.filter(x => x.fres >= .6).length;
    for (const k of kappas) for (const h of heads) {
      const m = antennaModel({ kappa: k, heading: h }); let score = 0, power = 0;
      base.list.forEach((s, i) => { const G = m.gain(dirENU(s.az, s.el)), snr = S.rf.eirp + db(G) + db(polFactor(S.pol.ar, S.pol.tx, S.pol.hand, S.pol.angle * D + faradayRad(s.f))) - fsplDb(s.range, s.f) - S.noise.atmos * airmass(s.el) - S.noise.iono - q[i].loss - nd; score += decodeProxy(snr); if (s.el >= elevAt(el, s.az)) power += G / (s.range * s.range); });
      results.push({ i: ci, e, n, agl, z, ground, k, h, score: 100 * score / base.list.length, power, clear: 100 * clear / base.list.length, vis: 100 * vis / base.list.length, hmax: Math.max(...el), el, rays });
    }
    await sleep();
  }
  results.sort((a, b) => b.score - a.score); LAB.results = results; LAB.samples = base;
  const first = results.filter(r => r.i === 0).reduce((m, r) => Math.max(m, r.power), 0); results.forEach(r => r.rel = r.power && first ? db(r.power / first) : null);
  App.grid.horizon = results[0].el; clearCaches(); if (maskSource() === 'grid') invalidate();
  status(`Ranked ${results.length} combinations from ${base.list.length} geometric samples (${base.visible} visible of ${base.total}). Beyond the grid edge is unknown. Best candidate P${results[0].i + 1} supplies the “grid” horizon.`);
}
async function runHeights() {
  const hs = $('gHeights').value.split(',').map(Number); if (!hs.length || hs.length > 12 || !hs.every(v => fin(v) && v >= .5 && v <= 500)) throw Error('Give up to 12 heights between 0.5 and 500 m');
  const base = await geomSamples(); const real = !!App.terrain.site, out = [];
  for (const h of hs) {
    $('gHStatus').textContent = `Height ${h} m…`; await sleep();
    const hor = real ? horizonFromRasters(h).el : null;
    let n = 0, power = 0; const dirs = [], model = antennaModel();
    for (const s of base.list) { const m = Math.max(S.mask.minEl * D, real ? elevAt(hor, s.az) : sectorAt(S.mask.sectors, s.az) * D); if (s.el < m) continue; n++; power += model.gain(dirENU(s.az, s.el)) / (s.range * s.range); dirs.push(s); }
    out.push({ h, n, pct: 100 * n / base.list.length, power, hor, dirs: thin(dirs, 1500) });
  }
  out.forEach(o => o.rel = o.power && out[0].power ? db(o.power / out[0].power) : null); LAB.heights = { out, real };
  $('gHStatus').textContent = real ? 'Computed against the real DTM/DOM horizon for each height.' : 'Terrain not loaded: heights share the fixed 8-sector mask, so only terrain data can show a real height benefit.';
}
view({ id: 'lab', name: 'Grid lab', icon: '▦',
  html: () => card('Local grid', `<div class="toolbar"><label class="f"><span>CSV east_m,north_m,height_m or JSON {x,y,dx,dy,w,h,z}</span><input id="gFile" type="file" accept=".csv,.txt,.json"></label><button id="gDemo">Synthetic test terrain</button></div><p class="status" id="gInfo">No grid loaded. Same origin as the observer; heights in one consistent datum.</p><div class="grid side"><div><label class="f"><span>Candidates: east, north, height above surface (m), one per line</span><textarea id="gCand" rows="6">0,0,3
0,0,6
20,0,3
-20,0,3</textarea></label><button id="gRun" class="primary">Optimise position, κ and heading</button><button id="gUse">Use best horizon as mask</button><p class="status" id="gStatus"></p></div>${plotDiv('gScene', 520)}</div>`, { full: false }) +
    `<div class="grid two">${card('Candidate horizons', plotDiv('gHorizon', 340))}${card('Best score per candidate and κ', plotDiv('gScore', 340))}</div>${card('Ranked combinations', '<div class="scroll" id="gTable" style="max-height:420px"></div>', { full: false })}` +
    card('Mounting height comparison at the observer position', `<div class="toolbar"><label class="f"><span>Heights above ground (m)</span><input id="gHeights" value="3,6,10,15,20,30"></label><button id="gHRun" class="primary">Compare heights</button></div><p class="status" id="gHStatus"></p><div class="grid two">${plotDiv('gHPlot', 360)}${plotDiv('gHSky', 360)}</div><div class="scroll" id="gHTable"></div>`, { full: false }),
  init() {
    const setGrid = g => { App.grid = { data: g, horizon: null }; LAB.results = null; $('gInfo').textContent = `${g.label} · ${g.w} × ${g.h} points · spacing ${g.dx} × ${g.dy} m`; this.render(); invalidate(); };
    $('gFile').onchange = guard(async e => { const f = e.target.files[0]; if (f) setGrid(parseGrid(await f.text(), cleanName(f.name))); });
    $('gDemo').onclick = () => setGrid(syntheticGrid());
    $('gRun').onclick = guard(async () => { $('gRun').disabled = true; try { await runLab(); this.render(); } finally { $('gRun').disabled = false; } });
    $('gUse').onclick = guard(() => { if (!App.grid?.horizon) throw Error('Run the optimisation first'); setK('mask.source', 'grid'); invalidate(); toast('Mask now uses the best candidate’s grid horizon', 'good'); });
    $('gHRun').onclick = guard(async () => { $('gHRun').disabled = true; try { await runHeights(); this.render(); } finally { $('gHRun').disabled = false; } });
  },
  render() {
    const g = App.grid?.data, R = LAB.results;
    if (!g) { emptyPlot('gScene', 'Import a grid or load the synthetic test terrain'); }
    else {
      const st = Math.max(1, Math.ceil(Math.max(g.w, g.h) / 220)), x = [], y = [], z = [];
      for (let i = 0; i < g.w; i += st) x.push(g.x + i * g.dx);
      for (let j = 0; j < g.h; j += st) { y.push(g.y + j * g.dy); z.push(x.map((_, i) => g.z[j * g.w + i * st])); }
      const traces = [{ type: 'surface', x, y, z, colorscale: GROUND, showscale: false, name: g.label, lighting: { ambient: .65, diffuse: .8 } }];
      let cs = []; try { cs = parseList($('gCand').value, 3).map((c, i) => [c[0], c[1], gridHeight(g, c[0], c[1]) + c[2], 'P' + (i + 1)]); } catch { }
      const b = R?.[0];
      if (cs.length) traces.push({ type: 'scatter3d', mode: 'markers+text', x: cs.map(c => c[0]), y: cs.map(c => c[1]), z: cs.map(c => c[2]), text: cs.map(c => c[3]), textfont: { color: '#fff' }, marker: { size: cs.map((_, i) => b?.i === i ? 9 : 5), color: cs.map((_, i) => b?.i === i ? '#fbb315' : '#e24d8b') }, name: 'Candidates' });
      if (b) { const span = Math.min(500, Math.max(g.w * g.dx, g.h * g.dy) / 2), pick = thin(LAB.samples.list, 60); for (const [ok, color, name] of [[true, '#0aac23', 'Fresnel ≥ 0.6'], [false, '#dc3c3d', 'Obstructed']]) { const v = pick.filter(s => (raysLoss(b.rays[Math.round(mod(s.az / D, 360)) % 360], s).fres >= .6) === ok).flatMap(s => { const d = span, dz = Math.min(span, d * Math.tan(s.el)), dd = dz / Math.tan(s.el); return [[b.e, b.n, b.z], [b.e + dd * Math.sin(s.az), b.n + dd * Math.cos(s.az), b.z + dz], null]; }); if (v.length) traces.push(line3(v, color, name, { line: { color, width: 2 } })); } }
      plot('gScene', traces, { margin: { l: 0, r: 0, t: 0, b: 0 }, legend: { x: 0, y: 1, font: { color: THEME.sub } }, scene: scene3('East m', 'North m', 'Height m'), uirevision: g.label });
    }
    if (!R) { emptyPlot('gHorizon', 'Run the optimisation'); emptyPlot('gScore', 'Run the optimisation'); table('gTable', [], [], { empty: 'No results yet' }); }
    else {
      const per = [...new Map(R.map(r => [r.i, r])).keys()].sort((a, b) => a - b).map(i => R.find(r => r.i === i)), az = Array.from({ length: 361 }, (_, i) => i);
      /* categorical hues in fixed order; beyond 8 candidates, only the top 8 are drawn */
      const shown = R.reduce((l, r) => l.includes(r.i) ? l : [...l, r.i], []).slice(0, 8);
      plot('gHorizon', per.filter(r => shown.includes(r.i)).map(r => ({ type: 'scatter', mode: 'lines', x: az, y: az.map(a => r.el[a % 360]), name: 'P' + (r.i + 1), line: { color: THEME.cat[r.i % 8], width: 2 } })), { legend: { orientation: 'h', y: 1.15, font: { color: THEME.sub } }, hovermode: 'x unified', xaxis: axis('Azimuth °', { dtick: 45 }), yaxis: axis('Horizon °') });
      const ids = per.map(r => r.i), ks = [0, 1, 2, 3, 4];
      plot('gScore', [{ type: 'heatmap', x: ids.map(i => 'P' + (i + 1)), y: ks, z: ks.map(k => ids.map(i => Math.max(...R.filter(r => r.i === i && r.k === k).map(r => r.score)))), colorscale: SEQ, colorbar: { title: { text: 'decode %', side: 'right' }, thickness: 12, tickfont: { color: THEME.sub } }, texttemplate: '%{z:.1f}', hovertemplate: '%{x} κ %{y}: %{z:.2f}%<extra></extra>' }], { xaxis: axis('Candidate'), yaxis: axis('κ') });
      table('gTable', [['Site', r => r.i, r => 'P' + (r.i + 1)], ['East m', r => r.e], ['North m', r => r.n], ['Above surface m', r => r.agl], ['Antenna height m', r => r.z, r => fx(r.z, 2)], ['κ', r => r.k], ['Heading °', r => r.h], ['Decode proxy %', r => r.score, r => fx(r.score, 2)], ['0.6 Fresnel %', r => r.clear, r => fx(r.clear, 1)], ['Above horizon %', r => r.vis, r => fx(r.vis, 1)], ['Max horizon °', r => r.hmax, r => fx(r.hmax, 2)], ['Rel. power dB', r => r.rel, r => fx(r.rel, 2)]].map(([h, v, f]) => ({ h, v, f, num: 1 })), R.slice(0, 60));
    }
    const H = LAB.heights;
    if (!H) { emptyPlot('gHPlot', 'Compare heights'); emptyPlot('gHSky', 'Visible sky directions appear here'); table('gHTable', [], [], { empty: '' }); return; }
    plot('gHPlot', [{ type: 'bar', x: H.out.map(o => o.h + ' m'), y: H.out.map(o => o.pct), marker: { color: THEME.accent, cornerradius: 4 }, text: H.out.map(o => fx(o.pct, 1) + '%'), textposition: 'outside', cliponaxis: false }], { showlegend: false, xaxis: axis('Height above ground'), yaxis: axis('Geometric samples above horizon %') });
    const last = H.out.at(-1), low = H.out[0];
    plot('gHSky', [low, last].filter((v, i, a) => a.indexOf(v) === i).map((o, i) => ({ type: 'scatterpolar', mode: 'markers', theta: o.dirs.map(s => s.az / D), r: o.dirs.map(s => 90 - s.el / D), name: i ? `Added by ${o.h} m` : `Visible at ${o.h} m`, marker: { size: 4, color: i ? '#e76624' : THEME.accent, opacity: .8 } })).reverse(), { margin: { l: 30, r: 30, t: 20, b: 30 }, legend: { orientation: 'h', y: -.05, font: { color: THEME.sub } }, polar: { bgcolor: '#0d1928', angularaxis: { rotation: 90, direction: 'clockwise', gridcolor: THEME.grid, tickfont: { color: THEME.text } }, radialaxis: { range: [0, 90], tickvals: [0, 30, 60, 90], ticktext: ['90°', '60°', '30°', '0°'], gridcolor: THEME.grid, tickfont: { color: THEME.muted, size: 9 } } } });
    table('gHTable', [['Height m', o => o.h], ['Visible samples', o => o.n], ['Visible %', o => o.pct, o => fx(o.pct, 3)], ['Relative received power dB', o => o.rel, o => fx(o.rel, 4)]].map(([h, v, f]) => ({ h, v, f, num: 1 })), H.out);
  }
});

/* ===== Setup & Method ===== */
const SECTOR_NAMES = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'];
view({ id: 'setup', name: 'Setup', icon: '⚙',
  html: () => `<div class="grid two">${card('Observer', '<p class="note">soapy_power’s observer (sessions/qth.json) is used here. A new address or coordinates are saved there after confirmation.</p>' + fields('obs.address') + '<button id="sGeo" class="primary">Look up address</button>' + fields('obs.lat', 'obs.lon', 'obs.altMode', 'obs.alt', 'obs.agl', 'obs.datum') + '<p class="status" id="sObs"></p>', { full: false })}
  ${card('Prediction window', `<div class="fields"><label class="f"><span>Window start (UTC)</span><input id="sStart" type="datetime-local" step="1"></label></div><button id="sStartSet">Set start</button><button id="sStartNow">Start = now − 10 min</button>${fields('time.hours', 'time.step')}<p class="status" id="sWin"></p>`, { full: false })}</div>
  ${card('Orbital elements', `${fields('tle.group')}<button id="sFetch" class="primary">Load from soapy_power cache</button><button id="sUpdate" title="The receiver host fetches SatNOGS DB and fresh element sets">Update all sources</button><label class="f"><span>Open file (TLE, 3LE or OMM JSON)</span><input id="sFile" type="file" accept=".txt,.tle,.3le,.2le,.json,.omm"></label><label class="f wide"><span>Or paste here</span><textarea id="tle" rows="7" spellcheck="false" placeholder="NAME&#10;1 …&#10;2 …&#10;— or an OMM JSON array"></textarea></label><button id="sApply">Use pasted elements</button><p class="status" id="sCat"></p><div class="scroll" id="sRej" style="max-height:120px"></div><div class="scroll" id="sSats" style="max-height:340px"></div>`, { full: false })}
  <div class="grid two">${card('Transmitters & band', fields('rf.band', 'rf.freq', 'rf.lo', 'rf.hi', 'rf.filter', 'rf.perSat') + '<label class="f"><span>Transmitter CSV: norad,low_mhz,high_mhz</span><input id="sTx" type="file" accept=".csv"></label><button id="sSatnogs">Load SatNOGS downlinks (soapy_power cache)</button><p class="status" id="sTxInfo"></p>', { full: false })}
  ${card('Horizon mask', fields('mask.source', 'mask.minEl', 'mask.domExclude', 'mask.refraction') + `<p class="note">Assumed 8-sector profile (degrees) — an assumption, not terrain verification.</p><div class="sectors">${SECTOR_NAMES.map((n, i) => `<label class="f"><span>${n}</span><input type="number" min="0" max="90" step="any" data-sector="${i}"></label>`).join('')}</div><button id="sNorth">North-favouring scenario</button><button id="sFlat">All zero</button><h3>soapy_power</h3><p class="note">Predictions, pass lists, sky views and reports in soapy_power use the published mask with the minimum elevation as floor. Publishing the computed terrain asks the receiver host to recompute it from the same rasters.</p><div class="toolbar"><button id="sPublish" class="primary">Publish current source</button><button id="sUnpublish" class="danger">Remove published mask</button></div><p class="status" id="sSoapy" role="status"></p>${plotDiv('sMask', 220)}`, { full: false })}</div>
  ${card('Settings', '<button id="sExport">Export settings</button><label class="f inline"><span>Import settings JSON</span><input id="sImport" type="file" accept=".json"></label><button id="sReset" class="danger">Reset to defaults</button><p class="note">Settings and the last element set are kept in this browser only.</p>', { full: false })}`,
  init() {
    $('sGeo').onclick = guard(async () => { await geocode(); loadTerrain().catch(e => toast(e.message, 'warning')); });
    $('sStartSet').onclick = guard(() => { const v = Date.parse($('sStart').value + 'Z'); if (!fin(v)) throw Error('Enter a UTC date and time'); App.t0 = v; Clock.set(v, true); invalidate(); });
    $('sStartNow').onclick = () => { Clock.live(); App.t0 = Date.now() - 600000; invalidate(); };
    $('sFetch').onclick = guard(async () => { $('sFetch').disabled = true; try { await fetchElements(true); } finally { $('sFetch').disabled = false; } });
    $('sUpdate').onclick = guard(async () => { $('sUpdate').disabled = true; try { await Soapy.satnogsRefresh(); toast('The receiver host is updating SatNOGS data; load the cache again in a minute', 'good'); } finally { setTimeout(() => $('sUpdate').disabled = false, 30000); } });
    $('sPublish').onclick = guard(async () => { await publishMask(maskSource()); });
    $('sUnpublish').onclick = guard(async () => { if (confirm('Remove the published mask? soapy_power then uses only the minimum elevation.')) await publishMask('flat'); });
    Soapy.on(() => { if (current === this) this.render(); });
    $('sFile').onchange = guard(async e => { const f = e.target.files[0]; if (f) setCatalog(await f.text(), cleanName(f.name)); });
    $('sApply').onclick = guard(() => setCatalog($('tle').value, 'pasted'));
    $('sTx').onchange = guard(async e => { const f = e.target.files[0]; if (f) setTransmitters(parseTxCSV(await f.text()), cleanName(f.name)); });
    $('sSatnogs').onclick = guard(async () => { $('sSatnogs').disabled = true; $('sTxInfo').textContent = 'Loading SatNOGS…'; try { await fetchSatnogs(); } catch (e) { $('sTxInfo').textContent = 'Catalogue unavailable: ' + e.message + '; import CSV instead.'; throw e; } finally { $('sSatnogs').disabled = false; } });
    const setSectors = v => { S.mask.sectors = v; saveSettings(); this.sectors(); invalidate(); };
    document.querySelectorAll('[data-sector]').forEach(el => el.onchange = () => { const v = +el.value; if (el.value === '' || !(v >= 0 && v <= 90)) { toast('Sector angles must be 0–90°', 'warning'); return this.sectors(); } const s = S.mask.sectors.slice(); s[+el.dataset.sector] = v; setSectors(s); });
    $('sNorth').onclick = () => setSectors(DEFAULTS.mask.sectors.slice()); $('sFlat').onclick = () => setSectors(Array(8).fill(0));
    $('sExport').onclick = () => download('geoqfh-settings.json', JSON.stringify(S, null, 2), 'application/json');
    $('sImport').onchange = guard(async e => { const f = e.target.files[0]; if (!f) return; const m = mergeSettings(DEFAULTS, JSON.parse(await f.text())); for (const g in m) Object.assign(S[g], m[g]); sanitiseSettings(); saveSettings(); location.reload(); });
    $('sReset').onclick = () => { if (confirm('Reset all settings to defaults? Stored elements are kept.')) { Store.del('settings'); location.reload(); } };
    Bus.on('catalog', () => this.render()); Bus.on('settings', () => { syncFields(); this.render(); });
  },
  sectors() { document.querySelectorAll('[data-sector]').forEach(el => { if (el !== document.activeElement) el.value = S.mask.sectors[+el.dataset.sector]; }); },
  soapy() {
    const m = Soapy.state?.mask, j = Soapy.job;
    const text = !Soapy.online ? 'soapy_power unreachable: ' + (Soapy.error || 'not loaded')
      : !m || m.state === 'none' ? `No mask published; soapy_power uses a flat ${fx(m?.min_elevation_deg ?? 0, 1)}° floor.`
      : m.state === 'stale' ? `Published ${m.source} mask belongs to a position ${fx(m.offset_m, 0)} m away and is not applied.`
      : m.state === 'invalid' ? 'Stored mask is invalid: ' + m.error
      : `${m.label} · published ${m.generated_utc || '—'} · max ${fx(m.summary.max_el_deg, 1)}° at ${m.summary.max_az_deg}° · open sky ${fx(m.summary.open_sky_fraction * 100, 0)}%` + (fin(m.verified_fraction) ? ` · ${fx(m.verified_fraction * 100, 0)}% of azimuths terrain-verified` : '');
    $('sSoapy').textContent = text + (Soapy.busy ? ' · host job: ' + (j.step || j.state) : j.state === 'failed' ? ' · last host job failed: ' + j.error : '');
    $('sUnpublish').disabled = !Soapy.mask;
    const a = Array.from({ length: 361 }, (_, i) => i);
    if (!Soapy.mask && !App.terrain.horizon) return emptyPlot('sMask', 'No published or computed profile');
    const traces = [];
    if (Soapy.mask) traces.push({ type: 'scatter', mode: 'lines', x: a, y: a.map(i => Soapy.maskDeg(i)), fill: 'tozeroy', fillcolor: 'rgba(226,77,139,.18)', line: { color: '#e24d8b', width: 2 }, name: 'Published (soapy_power)' });
    traces.push({ type: 'scatter', mode: 'lines', x: a, y: a.map(i => maskAt(i * D) / D), line: { color: '#00a888', width: 1.5, dash: 'dot' }, name: 'Current source here' });
    plot('sMask', traces, { margin: { l: 44, r: 8, t: 8, b: 34 }, legend: { orientation: 'h', y: 1.18, font: { color: THEME.sub } }, xaxis: axis('Azimuth °', { range: [0, 360], dtick: 45 }), yaxis: axis('Mask °', { rangemode: 'tozero' }) });
  },
  render() {
    this.sectors(); const o = observer(); this.soapy();
    $('sObs').textContent = o ? `Antenna ${fx(o.height, 2)} m above ellipsoid (${o.fromTerrain ? 'terrain ground + AGL + datum offset' : 'manual / assumed'}).` : 'No position yet — look up the address or type coordinates.';
    if (document.activeElement !== $('sStart')) $('sStart').value = new Date(App.t0).toISOString().slice(0, 19);
    $('sWin').textContent = App.window ? `${isoS(App.window.t0)} → ${isoS(App.window.t1)} UTC · step ${App.window.step} s · ${App.passes.length} passes · ${App.samples.length.toLocaleString()} samples` : '';
    $('sCat').textContent = App.sats.length ? `${App.sats.length} satellites (${activeSats().length} after filter) · source ${App.catalogInfo} · ${App.rejected.length} rejected` : 'No elements loaded';
    $('sTxInfo').textContent = App.txInfo || 'Element sets carry no frequency data.';
    $('sRej').hidden = !App.rejected.length; table('sRej', [{ h: 'Rejected element sets', v: r => r }], App.rejected, { empty: '' });
    table('sSats', [{ h: 'Satellite', v: s => s.name }, { h: 'NORAD', v: s => s.id }, { h: 'Epoch UTC', v: s => s.epoch, f: s => isoS(s.epoch) }, { h: 'Age d', num: 1, v: s => (App.t - s.epoch) / 86400000, f: s => fx((App.t - s.epoch) / 86400000, 1), title: 'Signed; old elements give uncertain tracks' }, { h: 'Incl °', num: 1, v: s => s.incl, f: s => fx(s.incl, 2) }, { h: 'Ecc', num: 1, v: s => s.ecc, f: s => fx(s.ecc, 4) }, { h: 'Period min', num: 1, v: s => s.periodMin, f: s => fx(s.periodMin, 1) }, { h: 'Downlinks MHz', v: s => (App.transmitters.get(s.id) || []).length, f: s => (App.transmitters.get(s.id) || []).slice(0, 4).map(t => fx(t[0], 3)).join(', ') || '—' }], App.sats, { onRow: s => selectSat(s.id), selected: s => s.id === App.selected, empty: 'No satellites' });
  }
});
view({ id: 'method', name: 'Method', icon: 'ⓘ',
  html: () => `<section class="card prose"><h2>Models, assumptions and limits</h2>
<h3>Orbits and geometry</h3><p>SGP4 via satellite.js 6.0.1 from TLE or CCSDS OMM JSON (OMM is requested first because catalogue numbers above 99 999 do not fit TLE). Look angles on WGS84. Earth blocking is an ellipsoid segment test. Range rate is the Earth-fixed relative velocity projected on the line of sight; Doppler = −f·ṙ/c. Pass edges are bisected to under 1 s; the search step is at most 60 s, so a contact shorter than that can be missed.</p>
<h3>Horizon</h3><p>The mask is max(minimum elevation, horizon source). The computed horizon marches 360 azimuths over Kartverket DTM (1, 10, 100 m) and DOM (1, 4 m) rasters with curvature d²/2kR. Surface heights inside the exclusion radius are ignored. Missing data is reported as coverage and never counted as verified clear. Diffraction is a single dominant knife edge (ITU-R P.526 approximation) on the nearest 1° azimuth ray; no multipath, no multiple edges.</p>
<h3>Antenna</h3><p>Analytic: G = η·exp(κ·u·n + β·u·a)·(1 − h·e^−(θ/w)²) / ⟨…⟩, normalised numerically over the sphere. Constant axial ratio. It is a scenario model, not an electromagnetic simulation or a measurement of a QFH. An imported linear realised-gain pattern replaces it; unknown values suppress SNR (including linear TX, which needs phase data).</p>
<h3>Link and noise</h3><p>SNR = EIRP + G − L_pol − FSPL − L_atm − L_iono − L_diff − 10·log₁₀(kT_sys·B). T_sys = T_a + (L_c − 1)T_ground + L_c·290(F − 1) + T_RFI. T_a integrates a Galactic-latitude sky proxy, atmosphere and the local horizon over the pattern. Atmospheric loss = zenith value × slant length through a 12 km shell. Faraday = 2.36·10⁴·TEC·B/f². Group delay = 40.3·TEC/(c·f²). All atmosphere values are your inputs, not measurements.</p>
<h3>soapy_power integration</h3><p>Elements and downlinks come from soapy_power’s SatNOGS cache, terrain rasters from Kartverket via the receiver host’s private cache, and the observer from soapy_power. A published mask is stored with the observer (sessions/qth.json), frozen into each acquisition’s reference and applied by every soapy_power prediction, pass list, sky view and report as max(minimum elevation, profile). The host recomputes a published terrain mask with the same ray march from the same rasters; a mask computed for another position is never applied. Terrain © Kartverket (CC BY 4.0) · SatNOGS DB (CC BY-SA).</p>
<h3>Datum</h3><p>Kartverket heights are in the source vertical datum. “Ellipsoid − source” must come from a verified geoid model. Terrain geometry is self-consistent with 0; the satellite look-angle error from the offset is negligible.</p>
<h3>Decode proxy</h3><p>1 / (1 + e^−(SNR − threshold)/2). It ranks options; it is not a verified decoder model.</p>
<h3>Keyboard</h3><p>Space play/pause · L live · ← → step 10 s (Shift: 1 min) · 1–9 switch view.</p></section>`
});
function sanitiseSettings() {
  for (const k in FIELDS) { const [, type, o] = FIELDS[k], [g, n] = k.split('.'), v = S[g][n];
    if (type === 'sel' && !o.some(x => x[0] === v)) S[g][n] = DEFAULTS[g][n];
    if ((type === 'num' || type === 'range') && !(v === null && o.nullable) && !(fin(v) && v >= o.min && v <= o.max)) S[g][n] = DEFAULTS[g][n]; }
  S.mask.sectors = S.mask.sectors.map(v => clamp(v, 0, 90)); S.time.speed = [1, 10, 60, 600].includes(S.time.speed) ? S.time.speed : 60;
}

/* ===== application shell: clock, navigation, scheduling, boot ===== */
let current = null; const dirty = new Set();
const Clock = {
  last: performance.now(),
  live() { App.mode = 'live'; this.apply(Date.now()); },
  play() { App.mode = App.mode === 'play' ? 'pause' : 'play'; this.last = performance.now(); this.ui(); },
  pause() { App.mode = 'pause'; this.ui(); },
  set(t, keepWindow = false) { App.mode = 'pause'; this.apply(t, keepWindow); },
  apply(t, keepWindow = false) {
    App.t = t; const span = S.time.hours * 3600000;
    /* roll the window when the clock leaves it (live mode keeps at least an hour of look-ahead) */
    const out = t < App.t0 || t > App.t0 + span, stale = App.mode === 'live' && t > App.t0 + span - Math.min(3600000, span / 4);
    if (!keepWindow && (out || stale)) { App.t0 = t - 600000; invalidate(100); }
    this.ui(); if (observer()) { refreshNow(); Bus.emit('tick'); }
  },
  step() { const now = performance.now(), dt = now - this.last; if (App.mode === 'live') { if (dt >= 1000) { this.last = now; this.apply(Date.now()); } } else if (App.mode === 'play' && dt >= (S.time.speed > 1 ? 500 : 1000)) { this.last = now; this.apply(App.t + Math.min(dt, 3000) * S.time.speed); } },
  ui() {
    $('clkUtc').textContent = isoS(App.t) + ' UTC'; $('clkLocal').textContent = 'Local ' + new Date(App.t).toLocaleString('en-GB', { hour12: false });
    $('bLive').classList.toggle('on', App.mode === 'live'); $('bPlay').classList.toggle('on', App.mode === 'play'); $('bPlay').textContent = App.mode === 'play' ? '❚❚' : '▶';
    const sl = $('scrub'); sl.max = S.time.hours * 3600; if (!sl.matches(':active')) sl.value = clamp((App.t - App.t0) / 1000, 0, +sl.max);
    $('scrubA').textContent = hms(App.t0).slice(0, 5); $('scrubB').textContent = '+' + S.time.hours + ' h';
    if (document.activeElement !== $('clkSet')) $('clkSet').value = new Date(App.t).toISOString().slice(0, 19);
  }
};
function densityStrip() {
  const c = $('density'), W = c.width = Math.max(100, c.clientWidth), H = c.height = 18, g = c.getContext('2d'); g.clearRect(0, 0, W, H);
  if (!App.window) return;
  const { t0, t1 } = App.window, n = new Float32Array(W), hi = new Float32Array(W);
  for (const p of App.passes) { const a = clamp(Math.floor((p.aos - t0) / (t1 - t0) * W), 0, W - 1), b = clamp(Math.ceil((p.los - t0) / (t1 - t0) * W), 0, W - 1); for (let i = a; i <= b; i++) { n[i]++; hi[i] = Math.max(hi[i], p.maxEl); } }
  const m = Math.max(1, ...n); for (let i = 0; i < W; i++) if (n[i]) { const h = Math.max(2, n[i] / m * H); g.fillStyle = seqColor(.25 + hi[i] / 90 * .75); g.fillRect(i, H - h, 1, h); }
  const p = selectedPass(); if (p) { g.strokeStyle = '#e76624'; g.lineWidth = 2; g.strokeRect((p.aos - t0) / (t1 - t0) * W, 1, Math.max(2, p.dur * 1000 / (t1 - t0) * W), H - 2); }
}
function header() {
  const s = $('satSel'), key = App.sats.length + ':' + S.rf.filter + ':' + App.catalogInfo + ':' + App.transmitters.size;
  if (s._key !== key) { s._key = key; s.replaceChildren(new Option('— select satellite —', ''), ...activeSats().map(x => new Option(x.name, x.id))); }
  s.value = App.selected || '';
  const ps = $('passSel'), list = [...(App.recorded?.id === App.selected ? [App.recorded] : []), ...App.passes.filter(p => p.id === App.selected)];
  ps.replaceChildren(...list.map(p => new Option(`${p.recorded ? 'recorded ' : ''}${isoS(p.aos).slice(5, 16)} · ${fx(p.maxEl, 0)}°`, p.key))); if (!list.length) ps.append(new Option('no pass in window', '')); ps.value = App.selPass || '';
  const chip = (id, text, kind) => { const e = $(id); e.textContent = text; e.className = 'chip ' + kind; };
  const age = App.sats.length ? App.sats.map(x => (App.t - x.epoch) / 86400000).sort((a, b) => a - b)[App.sats.length >> 1] : null;
  chip('cTle', App.sats.length ? `◍ ${activeSats().length} sats · ${fx(age, 1)} d` : '✕ no elements', !App.sats.length ? 'bad' : Math.abs(age) > 14 ? 'warn' : 'ok');
  chip('cObs', observer() ? `⌖ ${fx(S.obs.lat, 4)}, ${fx(S.obs.lon, 4)}` : '✕ no position', observer() ? 'ok' : 'bad');
  chip('cTer', App.terrain.busy ? '… terrain' : App.terrain.horizon ? '▲ terrain ✓' : '▲ no terrain', App.terrain.horizon ? 'ok' : 'warn');
  chip('cMask', 'Mask: ' + { soapy: 'soapy_power', flat: 'flat', manual: 'assumed', terrain: 'terrain', grid: 'grid' }[maskSource()], ['terrain', 'soapy'].includes(maskSource()) ? 'ok' : 'warn');
  const ms = Soapy.state?.mask?.state;
  chip('cSoapy', !Soapy.online ? '⇄ soapy_power offline' : Soapy.busy ? '⇄ host job…' : ms === 'active' ? '⇄ mask published' : ms === 'stale' ? '⇄ mask stale' : '⇄ no mask published', !Soapy.online ? 'bad' : ms === 'active' && !Soapy.busy ? 'ok' : 'warn');
}
function renderView(v) {
  dirty.delete(v.id); v.lastTick = performance.now();
  try { v.render?.(); } catch (e) { console.error(v.id, e); toast(v.name + ': ' + e.message, 'critical'); }
}
function show(id) {
  const v = Views.find(v => v.id === id) || Views[0]; if (current === v) return;
  if (document.fullscreenElement) document.exitFullscreen().catch(() => { });
  if (current) { const old = $('v-' + current.id); purgePlots(old); old.hidden = true; dirty.add(current.id); }
  current = v; $('v-' + v.id).hidden = false;
  document.querySelectorAll('nav button').forEach(b => { const on = b.dataset.view === v.id; b.classList.toggle('on', on); b.setAttribute('aria-current', on ? 'page' : 'false'); if (on) b.scrollIntoView({ block: 'nearest', inline: 'nearest' }); });
  if (location.hash !== '#' + v.id) history.replaceState(null, '', '#' + v.id);
  window.scrollTo(0, 0); renderView(v);
}
let renderQueued = false;
function queueRender() { if (renderQueued) return; renderQueued = true; requestAnimationFrame(() => { renderQueued = false; if (current) renderView(current); }); }
function applySharedAntenna(p,label='Draft · not published') {
  App.sharedAntenna=p;window.SceneViews?.syncGeometry(p);
  Object.assign(S.ant,p.scenario,{source:p.mode});Object.assign(S.pol,{hand:p.hand,tx:p.tx_polarization,ar:p.axial_ratio_db,angle:p.linear_angle_deg});
  Object.assign(S.rf,{freq:p.reference_frequency_hz/1e6,lo:p.frequency_min_hz/1e6,hi:p.frequency_max_hz/1e6,band:'0,0,0',cable:p.cable_loss_db,nf:p.receiver_nf_db,bw:p.bandwidth_hz});
  Object.assign(S.noise,{ta:p.antenna_temp_k,taMode:'manual',ground:p.physical_temp_k});
  App.pattern=p.mode==='imported'?p.pattern:null;saveSettings();syncFields();invalidate();
  $('aHostStatus').textContent=`${label}: ${p.name} · fixed temperature scenario. Model gain does not calibrate SDR power.`;
  queueRender();
}
async function loadSharedAntenna() {
  const data=await Soapy.get('/api/antenna');App.antennaTemplate=data.template;
  if(!data.profile){$('aHostStatus').textContent='No shared model configured. Local scenarios remain unsaved.';return;}
  applySharedAntenna(data.profile,'Shared profile '+data.sha256.slice(0,16));
}
async function saveSharedAntenna() {
  const data=await Soapy.get('/api/antenna'),p=structuredClone(App.sharedAntenna||data.profile||data.template);
  Object.assign(p,{mode:S.ant.source,hand:S.pol.hand,tx_polarization:S.pol.tx,axial_ratio_db:S.pol.ar,linear_angle_deg:S.pol.angle,
    scenario:{...S.ant},reference_frequency_hz:S.rf.freq*1e6,cable_loss_db:S.rf.cable,receiver_nf_db:S.rf.nf,bandwidth_hz:S.rf.bw,antenna_temp_k:S.noise.ta,physical_temp_k:S.noise.ground});
  delete p.scenario.source;
  if(p.mode==='imported'){
    if(!App.pattern)throw Error('Import a gain grid first');p.pattern=App.pattern;p.source=App.pattern===App.sharedAntenna?.pattern?App.sharedAntenna.source:App.pattern.source;
    p.frequency_min_hz=App.pattern.bands[0].mhz*1e6;p.frequency_max_hz=App.pattern.bands.at(-1).mhz*1e6;
    if(App.pattern===App.sharedAntenna?.pattern&&App.sharedAntenna.geometry)p.geometry=App.sharedAntenna.geometry;else delete p.geometry;
  }else{delete p.pattern;delete p.geometry;p.source='User-defined analytic QFH scenario';p.frequency_min_hz=S.rf.lo*1e6;p.frequency_max_hz=S.rf.hi*1e6;}
  await Soapy.post('/api/antenna',{action:'save',profile:p});await loadSharedAntenna();
  $('aHostStatus').textContent+=' Saved for future scan references and reports. Satellite targets require review again.';
}

function boot() {
  sanitiseSettings();
  setTimeout(()=>loadSharedAntenna().catch(e=>{if($('aHostStatus'))$('aHostStatus').textContent=e.message;}),0);
  $('nav').replaceChildren(...Views.map((v, i) => { const b = document.createElement('button'); b.dataset.view = v.id; b.title = v.name + (i < 9 ? ` (${i + 1})` : ''); const a = document.createElement('i'); a.textContent = v.icon; const s = document.createElement('span'); s.textContent = v.name; b.append(a, s); b.onclick = () => show(v.id); return b; }));
  $('main').innerHTML = Views.map(v => `<div class="view" id="v-${v.id}" hidden>${v.html()}</div>`).join('');
  bindFields(); for (const v of Views) v.init?.();
  $('bLive').onclick = () => Clock.live(); $('bPlay').onclick = () => Clock.play();
  $('bBack').onclick = () => Clock.set(App.t - 60000); $('bFwd').onclick = () => Clock.set(App.t + 60000);
  $('speed').value = S.time.speed; $('speed').onchange = e => { S.time.speed = +e.target.value; saveSettings(); };
  $('clkSet').onchange = e => { const v = Date.parse(e.target.value + 'Z'); if (fin(v)) Clock.set(v); };
  $('scrub').oninput = e => Clock.set(App.t0 + e.target.value * 1000, true);
  $('satSel').onchange = e => selectSat(e.target.value || null); $('passSel').onchange = e => selectSat(App.selected, e.target.value);
  $('bAos').onclick = () => { const p = selectedPass(); if (p) Clock.set(p.tca); else toast('No pass selected', 'warning'); };
  $('bNext').onclick = () => { const p = App.passes.find(p => p.aos > App.t + 1000); if (!p) return toast('No later pass in the window', 'warning'); selectSat(p.id, p.key); Clock.set(p.aos); };
  for (const [id, to] of [['cTle', 'setup'], ['cObs', 'setup'], ['cTer', 'terrain'], ['cMask', 'setup'], ['cSoapy', 'setup']]) $(id).onclick = () => show(to);
  Soapy.on(() => { header(); });
  document.addEventListener('click', e => { const b = e.target.closest('[data-full]'); if (!b) return; const c = b.closest('.card'); (document.fullscreenElement ? document.exitFullscreen() : c.requestFullscreen()).catch(err => toast('Fullscreen unavailable: ' + err.message, 'warning')); });
  document.addEventListener('fullscreenchange', () => setTimeout(() => { document.querySelectorAll('.view:not([hidden]) .js-plotly-plot').forEach(p => { if (p.offsetParent) Plotly.Plots.resize(p).catch(() => { }); }); povDraw(); }, 60));
  document.addEventListener('keydown', e => {
    if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || /^(INPUT|SELECT|TEXTAREA|BUTTON)$/.test(e.target.tagName)) return;
    if (e.key === ' ') { e.preventDefault(); Clock.play(); } else if (e.key.toLowerCase() === 'l') Clock.live();
    else if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { e.preventDefault(); Clock.set(App.t + (e.key === 'ArrowLeft' ? -1 : 1) * (e.shiftKey ? 60000 : 10000)); }
    else if (/^[1-9]$/.test(e.key) && Views[+e.key - 1]) show(Views[+e.key - 1].id);
  });
  window.addEventListener('hashchange', () => show(location.hash.slice(1)));
  let rt; window.addEventListener('resize', () => { clearTimeout(rt); rt = setTimeout(densityStrip, 200); });
  Bus.on('progress', p => { $('progress').style.width = p >= 1 ? '0' : Math.max(2, p * 100) + '%'; $('computing').hidden = p >= 1; });
  Bus.on('passes', () => { header(); densityStrip(); Views.forEach(v => dirty.add(v.id)); queueRender(); });
  Bus.on('select', () => { header(); densityStrip(); queueRender(); });
  Bus.on('terrain', () => { meshCache = null; header(); });
  Bus.on('terrain-status', header);
  Bus.on('catalog', header);
  Bus.on('param', k => { if (k.startsWith('mask.') || k.startsWith('obs.')) header(); if (k === 'ant.source') queueRender(); });
  Bus.on('tick', () => {
    const v = current; if (!v?.tick || App.computing || document.hidden) return;
    /* heavy 3-D views refresh less often on slow renderers: keep redraw cost near 10 % of wall time */
    const now = performance.now(); if (v.tickEvery && App.mode !== 'pause' && now - (v.lastTick || 0) < Math.max(v.tickEvery, Math.min(15000, (v.cost || 0) * 10))) return;
    const a = document.activeElement; if (a && a.tagName === 'SELECT' && $('v-' + v.id).contains(a)) return;
    v.lastTick = now; try { v.tick(); } catch (e) { console.error(v.id, e); }
    if (v.tickEvery) requestAnimationFrame(() => requestAnimationFrame(() => v.cost = performance.now() - now));
  });
  setInterval(() => Clock.step(), 250);
  const tx = Store.get('tx'); if (tx?.list) { App.transmitters = new Map(tx.list); App.txInfo = `${tx.source} (stored): ${App.transmitters.size} NORAD IDs`; }
  Clock.ui(); header(); show(location.hash.slice(1) || 'mission');
  autoload();
}
async function autoload() {
  /* soapy_power first: observer, floor, terrain parameters and the published mask */
  try { await Soapy.refresh(); syncObserver(); } catch (e) { toast('soapy_power unreachable (' + e.message + ') — reload when the console runs', 'critical'); }
  const cached = Store.get('tle');
  if (cached?.text) try { setCatalog(cached.text, cached.source);App.satelliteMetadata=cached.satellite_metadata||{};App.metadataSources=cached.metadata_sources||[]; } catch (e) { Store.del('tle'); }
  if (!observer()) toast('No observer yet: set it in soapy_power or look up an address in Setup', 'warning');
  else invalidate();
  /* refresh host-cache elements when stale; user-supplied element sets are never overwritten silently */
  const stored = Store.get('tle');
  if (!stored?.text || (stored.source?.startsWith('soapy_power') && Date.now() - stored.at > 600000)) try { await fetchElements(true); } catch (e) { toast(e.message, 'warning'); }
  if (observer() && Soapy.terrain.cached && Soapy.terrain.current) loadTerrain().catch(e => toast('Terrain: ' + e.message, 'warning'));
  else if (observer()) { App.terrain.status = 'Terrain not cached on the receiver host yet — Load real terrain downloads it there (≈15 MB).'; Bus.emit('terrain-status'); }
  setInterval(() => { if (!document.hidden) Soapy.refresh().catch(() => { }); }, 30000);
}
/* publish a mask source to soapy_power; terrain is recomputed by the host from its cached rasters */
async function publishMask(src) {
  const floor = S.mask.minEl;
  if (src === 'soapy') return toast('The soapy_power mask is already the active source', 'info');
  await Soapy.refresh();
  if (Soapy.busy) throw Error('A terrain job is running on the receiver host; publish again when it has finished');
  if (src === 'terrain') {
    if (!Soapy.terrain.cached || !Soapy.terrain.current) throw Error('Load real terrain first');
    await Soapy.publish({ action: 'apply', min_elevation_deg: floor, params: { agl_m: S.obs.agl, dom_exclude_m: S.mask.domExclude, refraction_k: S.mask.refraction } });
    const job = await Soapy.waitJob(text => { App.terrain.status = 'Receiver host: ' + text; Bus.emit('terrain-status'); });
    if (job.state !== 'finished') throw Error(job.error || 'host job ' + job.state);
  } else if (src === 'manual') await Soapy.publish({ action: 'manual', min_elevation_deg: floor, sectors: S.mask.sectors.map(Number) });
  else if (src === 'grid') { if (!App.grid?.horizon) throw Error('Compute a grid horizon in Grid lab first'); await Soapy.publish({ action: 'grid', min_elevation_deg: floor, el_deg: Array.from(App.grid.horizon, v => +clamp(v, -15, 90).toFixed(3)), label: cleanName(App.grid.data?.label || 'Grid lab') }); }
  else await Soapy.publish({ action: 'clear', min_elevation_deg: floor });
  setK('mask.source', 'soapy'); clearCaches(); invalidate(); Bus.emit('settings');
  toast(src === 'flat' ? 'Published mask removed; soapy_power uses the minimum elevation only' : 'Mask published to soapy_power', 'good');
}
window.GeoQFH = { App, S, Views, show, Clock, invalidate, observer, linkSample, geometry, parseCatalog, setCatalog, loadTerrain, publishMask, horizonFromRasters, maskAt, Soapy, math: { rawPattern, antennaModel, polFactor, systemTemp, knifeLoss, fsplDb, skyTemp, faradayRad, rangeRate, airmass, parseGrid, shellDistance } };
boot();
