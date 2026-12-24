'use strict';
/* Orbit theatre: every cached satellite in real time on the shared GPU renderer (gpu3d.js).
   World frame: true-equator inertial axes, Earth radii. The Earth turns, orbits stay put, and Sun and stars are where they
   belong. Orbits are SGP4 predictions; spacecraft shapes are generic and enlarged. Nothing here reads or tunes the receiver. */
(() => {
  if (typeof document === 'undefined' || !document.getElementById('theatre-panel')) return;
  const M = Gpu3D.math, {sub, add, dot, cross, len, norm} = M, node = id => document.getElementById(id);
  const RE = 6378.137, FLAT = 298.257 / 299.257, C_KM = 299792.458, RAD = Math.PI / 180, OMEGA = 7.292115e-5, still = matchMedia('(prefers-reduced-motion: reduce)');
  const RATES = [1, 10, 60, 300], SPAN = 6 * 3600, MAX_AGE = 14 * 86400;
  const T = {state: 'new', r: null, sats: [], byId: new Map(), selected: null, mode: 'globe', filter: 'all', colour: 'band', on: {tails: true, orbits: false, beams: true, labels: true, aurora: true, grid: true}, offset: 0, playing: true, rate: 1, tour: false, tourAt: 0,
    cam: {yaw: .6, pitch: .45, dist: 3.6}, pose: null, from: null, blend: 1, drag: null, step: null, heard: new Map(), kp: null, last: 0, raf: 0, frames: 0, slow: 0, quality: 1, hover: null, old: 0};
  const BANDS = [['VHF', 300, [.30, .62, 1]], ['400 MHz', 420, [.20, .95, .62]], ['70 cm', 1000, [1, .52, .24]], ['S-band and up', Infinity, [.80, .50, 1]]];
  const HEARD = [1, .88, .45];

  // -------------------------------------------------------------------------------------------- data
  const script = src => new Promise((ok, no) => { const s = document.createElement('script'); s.src = src; s.onload = ok; s.onerror = () => no(Error('Could not load ' + src)); document.head.append(s); });
  const json = async url => { const r = await fetch(url); if (!r.ok) { let m = 'HTTP ' + r.status; try { m = (await r.json()).error || m; } catch { /* keep the status */ } throw Error(m); } return r.json(); };
  function readCatalog(data) {
    const lines = data.elements.split(/\r?\n/), tx = new Map(), now = Date.now() / 1000; T.sats = []; T.byId.clear(); T.old = 0;
    for (const [id, meta] of Object.entries(data.satellite_metadata || {})) tx.set(Number(id), (meta.transmitters || []).filter(t => t.alive !== false && t.downlink_low > 0).map(t => ({hz: t.downlink_low, mode: t.mode, baud: t.baud})).sort((a, b) => a.hz - b.hz));
    for (let i = 0; i + 1 < lines.length; i++) {
      if (!lines[i].startsWith('1 ') || !lines[i + 1].startsWith('2 ')) continue;
      const rec = satellite.twoline2satrec(lines[i], lines[i + 1]), text = lines[i].slice(2, 7).trim(), a5 = /^([A-HJ-NP-Z])(\d{4})$/.exec(text), id = a5 ? (10 + 'ABCDEFGHJKLMNPQRSTUVWXYZ'.indexOf(a5[1])) * 10000 + Number(a5[2]) : Number(text);
      const epoch = (rec.jdsatepoch + (rec.jdsatepochF || 0) - 2440587.5) * 86400; if (rec.error || T.byId.has(id)) continue; if (Math.abs(now - epoch) > MAX_AGE) { T.old++; continue; }
      const s = {id, name: (lines[i - 1] || '').replace(/^0 /, '').trim() || 'NORAD ' + id, rec, epoch, tx: tx.get(id) || [], ecc: rec.ecco}; const band = BANDS.find(b => (s.tx[0]?.hz ?? 1e12) / 1e6 < b[1]); s.band = band; T.sats.push(s); T.byId.set(id, s);
    }
  }
  const teme = (s, t) => { const q = satellite.sgp4(s.rec, (t - s.epoch) / 60); return q?.position && Number.isFinite(q.position.x) ? q : null; };
  const place = p => [p.x / RE, p.y / RE, p.z / RE], gmst = t => satellite.gstime(t / 86400 + 2440587.5);
  const spin = (v, a) => [v[0] * Math.cos(a) - v[1] * Math.sin(a), v[0] * Math.sin(a) + v[1] * Math.cos(a), v[2]];
  const now = () => globalClock.liveNow() + T.offset;
  const site = () => { const o = satelliteUI?.data?.observer; return o && Number.isFinite(o.lat_deg) && Number.isFinite(o.lon_deg) ? o : null; };
  function observer(t) {
    const o = site(); if (!o) return null; const la = o.lat_deg * RAD, lo = o.lon_deg * RAD, e2 = 1 - FLAT * FLAT, n = 1 / Math.sqrt(1 - e2 * Math.sin(la) ** 2), h = (o.alt_m || 0) / 1000 / RE, g = gmst(t);
    const p = spin([(n + h) * Math.cos(la) * Math.cos(lo), (n + h) * Math.cos(la) * Math.sin(lo), (n * (1 - e2) + h) * Math.sin(la)], g), up = spin([Math.cos(la) * Math.cos(lo), Math.cos(la) * Math.sin(lo), Math.sin(la)], g), east = norm(cross([0, 0, 1], up)); return {p, up, east, north: cross(up, east)};
  }
  function sunAt(t) { const q = subsolarPoint(t); return spin([Math.cos(q.lat * RAD) * Math.cos(q.lon * RAD), Math.cos(q.lat * RAD) * Math.sin(q.lon * RAD), Math.sin(q.lat * RAD)], gmst(t)); }
  /* Azimuth, elevation, range and range rate from the observer. */
  function look(s, o, t) {
    const q = teme(s, t); if (!q || !o) return null; const p = place(q.position), d = sub(p, o.p), r = len(d), u = norm(d), v = [q.velocity.x + OMEGA * q.position.y, q.velocity.y - OMEGA * q.position.x, q.velocity.z], own = [0, 0, 0];
    return {el: Math.asin(dot(u, o.up)) / RAD, az: (Math.atan2(dot(u, o.east), dot(u, o.north)) / RAD + 360) % 360, range: r * RE, rate: dot(u, sub(v, own)), alt: (len(p) - 1) * RE, speed: Math.hypot(q.velocity.x, q.velocity.y, q.velocity.z)};
  }
  const lit = (p, sun) => { const a = dot(p, sun); return a > 0 || len(sub(p, sun.map(x => x * a))) > 1; };
  const mask = az => { const d = satelliteUI?.data; return typeof horizonMaskAt === 'function' ? horizonMaskAt(d?.horizon, d?.observer?.min_elevation_deg ?? 0, az) : 0; };

  // -------------------------------------------------------------------------------------------- one propagation step
  /* All satellites at two times; the GPU moves them in between, so the frame rate does not depend on the catalogue. */
  function propagate(t) {
    const warp = T.playing ? T.rate : 0, dt = Math.max(.25, .12 * warp + .25), o = observer(t), sun = sunAt(t), out = new Float32Array(T.sats.length * 14); let up = 0, shown = 0; T.beams = [];
    T.sats.forEach((s, i) => {
      const a = teme(s, t), b = teme(s, t + dt); s.p = null; if (!a || !b) return; const p = place(a.position), q = place(b.position), v = [a.velocity.x, a.velocity.y, a.velocity.z], h = s.ecc > .03 ? [9, 0, 0] : norm(cross(p, v));
      s.p = p; s.q = q; s.el = o ? Math.asin(dot(norm(sub(p, o.p)), o.up)) / RAD : null; const visible = s.el > 0; if (visible) up++;
      s.show = s.id === T.selected || (T.filter === 'all' || T.filter === 'up' && visible || T.filter === 'heard' && T.heard.has(s.id)); if (!s.show) return; shown++;
      let c = s.band[2]; if (T.colour === 'light') c = lit(p, sun) ? [1, .86, .55] : [.32, .42, .75]; else if (T.colour === 'height') { const k = Math.max(0, Math.min(1, Math.log(Math.max(1, (len(p) - 1) * RE / 300)) / Math.log(120))); c = [.25 + .75 * k, .85 - .55 * k, 1 - .55 * k]; } else if (T.colour === 'heard') c = T.heard.has(s.id) ? HEARD : [.26, .33, .42];
      const strong = s.id === T.selected ? 1 : visible ? .95 : T.filter === 'up' ? 0 : .55; out.set([...p, (s.id === T.selected ? 30 : visible ? 15 : 10) + (T.heard.has(s.id) ? 4 : 0), ...c, strong, ...q, ...h], i * 14); s.colour = c;
      if (visible && T.on.beams) T.beams.push(s);
    });
    if (T.auto && o) { T.auto = false; const best = T.sats.filter(s => s.el > 0).sort((a, b) => b.el - a.el)[0]; if (best) { select(best.id); return propagate(t); } }
    T.step = {t, dt, o, sun}; T.up = up; T.shown = shown; T.points.set(out); T.tails.set(out);
  }
  function path(s, t) {                                             // one full revolution of the selected satellite
    const period = 2 * Math.PI / s.rec.no * 60, n = 260, v = []; for (let i = 0; i <= n; i++) { const q = teme(s, t - period / 2 + period * i / n); if (!q) { v.push(0, 0, 0, 0, 0, 0, 0, -1); continue; } const k = i / n; v.push(...place(q.position), k * 6, .55, .85, 1, .25 + .75 * Math.exp(-(((k - .5) * 5) ** 2))); }
    T.orbit.set(new Float32Array(v)); T.orbitKey = s.id + ':' + Math.round(t / 60);
  }

  // -------------------------------------------------------------------------------------------- camera
  const between = (s, k) => s?.p ? add(s.p, sub(s.q, s.p), k) : null;
  function wanted(o, k) {
    const {yaw, pitch, dist} = T.cam, s = T.byId.get(T.selected), at = between(s, k);
    if (T.mode === 'station' && o) { const d = add(add(o.north.map(x => x * Math.cos(pitch) * Math.cos(yaw)), o.east, Math.cos(pitch) * Math.sin(yaw)), o.up, Math.sin(pitch)); const eye = add(o.p, o.up, .0004); return {eye, target: add(eye, d), up: Math.abs(pitch) > 1.5 ? o.north : o.up, fov: 1.2 / Math.min(2.5, Math.max(.75, 3.6 / dist)), near: .0002, shift: 0}; }
    if (T.mode === 'chase' && at) { const z = norm(at), h = norm(cross(s.p, sub(s.q, s.p))), x = cross(h, z), far = .013 * dist / 3.6; const e = add(add(add(at, x, -Math.cos(yaw) * Math.cos(pitch) * far), h, Math.sin(yaw) * Math.cos(pitch) * far), z, Math.sin(pitch) * far); return {eye: e, target: add(at, z, -.0012), up: z, fov: .85, near: .0008, shift: .22}; }
    const spinning = gmst(T.t); const a = yaw + (T.free ? 0 : spinning), eye = [Math.cos(pitch) * Math.cos(a) * dist, Math.cos(pitch) * Math.sin(a) * dist, Math.sin(pitch) * dist]; return {eye, target: [0, 0, 0], up: [0, 0, 1], fov: .72, near: .02, shift: .22};
  }
  function camera(o, k, dt) {
    const w = wanted(o, k); if (T.blend < 1 && T.from) {
      T.blend = Math.min(1, T.blend + dt / 1.6); const m = T.blend * T.blend * (3 - 2 * T.blend), f = T.from, a = len(f.eye), b = len(w.eye), dir = norm(add(norm(f.eye).map(x => x * (1 - m)), norm(w.eye), m)), eye = dir.map(x => x * (a + (b - a) * m));
      const aim = norm(add(norm(sub(f.target, f.eye)).map(x => x * (1 - m)), norm(sub(w.target, w.eye)), m)); return {eye, target: add(eye, aim), up: norm(add(f.up.map(x => x * (1 - m)), w.up, m)), fov: f.fov + (w.fov - f.fov) * m, near: Math.min(f.near, w.near), shift: f.shift + (w.shift - f.shift) * m};
    } return w;
  }
  function go(mode) {
    if (mode === 'station' && !site()) return say('Set an observer position under SatNOGS first.'); if (mode === 'chase' && !T.byId.get(T.selected)?.p) return say('Pick a satellite first.'); if (mode === T.mode) return;
    T.from = T.pose; T.blend = T.pose && !still.matches ? 0 : 1; T.mode = mode; T.cam = mode === 'station' ? {yaw: 0, pitch: .36, dist: 3.6} : mode === 'chase' ? {yaw: .55, pitch: .28, dist: 3.6} : {yaw: homeYaw(), pitch: .5, dist: 3.6};
    if (mode === 'station') { const s = T.byId.get(T.selected), l = s && look(s, observer(now()), now()); if (l?.el > 0) Object.assign(T.cam, {yaw: l.az * RAD, pitch: Math.max(.15, l.el * RAD)}); } controls(); wake();
  }
  const homeYaw = () => (site()?.lon_deg ?? 10) * RAD + .25;

  // -------------------------------------------------------------------------------------------- drawing
  function paint(ms) {
    const dt = Math.max(0, Math.min(1, (ms - T.last) / 1000 || 0)); T.last = ms; if (T.playing) { T.offset += dt * (T.rate - 1); T.hold = null; } else { T.hold ??= now(); T.offset = T.hold - globalClock.liveNow(); } T.offset = Math.max(-SPAN, Math.min(SPAN, T.offset)); const t = T.t = now();
    if (!T.step || t < T.step.t || t > T.step.t + T.step.dt) propagate(t); const {sun} = T.step, o = observer(t), k = Math.max(0, Math.min(1, (t - T.step.t) / T.step.dt)), g = gmst(t), s = T.byId.get(T.selected), at = between(s, k), anim = still.matches ? 0 : ms / 1000;
    if (s && T.orbitKey !== s.id + ':' + Math.round(t / 60)) path(s, t);
    const box = node('theatre-stage').getBoundingClientRect(), dpr = Math.min(2, devicePixelRatio || 1) * T.quality, w = Math.max(2, Math.round(box.width * dpr)), h = Math.max(2, Math.round(box.height * dpr)), r = T.r; if (box.width < 2) return;
    const p = T.pose = camera(o, k, dt), aspect = w / h, wide = box.width > 900 ? p.shift : 0, vp = r.begin(w, h, M.lookAt(p.eye, p.target, p.up), M.perspective(p.fov, aspect, p.near, 130, -wide, box.width > 900 ? .09 : 0), p.eye); T.vp = vp; T.box = box; T.k = k;
    const ground = T.mode === 'station' && T.blend >= 1, high = o ? dot(o.up, sun) : -1, day = ground ? Math.max(0, Math.min(1, (high + .12) / .3)) : 0;
    r.sky({sun, up: o?.up || [0, 0, 1], day, galaxy: 1}); r.drawPoints(T.stars, {dpr, gain: 1.5 * (1 - .92 * day)});
    r.drawPoints(sunSprite(sun), {dpr, gain: ground ? 3 : 6, spike: .5, scale: Math.min(1.4, box.height / 700)});
    const model = M.rotation([Math.cos(g), Math.sin(g), 0], [-Math.sin(g), Math.cos(g), 0], [0, 0, FLAT]), pass = s && o && at ? look(s, o, t) : null, near = pass?.el > 0, hue = near ? shift(pass.rate) : [.35, .75, 1];
    r.globe({model, sun, land: T.land, time: anim, grid: T.on.grid && !ground ? .8 : 0, rim: ground ? 0 : 1, foot: at ? {dir: norm(at), angle: Math.acos(Math.min(1, 1 / len(at)))} : null, footColor: hue, air: !ground});
    if (T.on.aurora && T.kp != null) for (const pole of [[.0480, -.1548, .9868], [-.0480, .1548, -.9868]]) r.aurora({model, pole, angle: (23 + 2.1 * T.kp) * RAD, strength: .35 + .32 * T.kp, sun, time: anim});
    if (T.on.orbits) r.drawTails(T.tails, {mix: k, arc: 6.2832, steps: 90, gain: T.sats.length > 400 ? .045 : .16}); if (T.on.tails) r.drawTails(T.tails, {mix: k, arc: T.mode === 'station' ? .16 : .34, steps: 26, gain: .55});
    if (s && at) r.drawRibbon(T.orbit, {width: 7 * dpr, gain: .5}), r.drawRibbon(T.orbit, {width: 2.2 * dpr, gain: 1.1, flow: 26, time: anim});
    if (o) links(r, o, k, s, near, hue, anim, dpr); if (ground) dome(r, o, dpr);
    r.drawPoints(T.points, {mix: k, dpr, scale: T.mode === 'station' ? 1.25 : 1, gain: T.sats.length > 800 ? .75 : 1.05, spike: .12});
    if (at) craft(r, s, at, sun, p);
    r.end({exposure: 1.12, bloom: .75, vignette: .38}); overlay(box, o, k, s, at, ground); if (++T.frames % 8 === 1) readout(s, o, t, pass, sun, at); pace(dt);
  }
  const shift = rate => rate < 0 ? [.35, .72, 1] : [1, .48, .30];                   // approaching blue, receding red
  function sunSprite(sun) { const d = sun.map(x => x * 70); T.sunBuffer ??= T.r.points(); return T.sunBuffer.set(new Float32Array([...d, 260, 1, .90, .72, 1, ...d, 0, 0, 0])); }
  function links(r, o, k, s, near, hue, time, dpr) {
    const v = [], line = (a, b, c, alpha) => { const n = 14; for (let i = 0; i <= n; i++) { const m = i / n; v.push(...add(a, sub(b, a), m), m * 3, ...c, alpha * (.35 + .65 * m)); } v.push(...b, 0, 0, 0, 0, -1); };
    if (T.on.beams) for (const q of T.beams) if (q.id !== T.selected && q.show) line(o.p, between(q, k), q.colour, T.beams.length > 60 ? .05 : .13); T.link.set(new Float32Array(v.length ? v : 8)); if (v.length) r.drawRibbon(T.link, {width: 2 * dpr, gain: 1});
    if (s && near) { v.length = 0; line(between(s, k), o.p, hue, 1); T.main.set(new Float32Array(v)); r.drawRibbon(T.main, {width: 16 * dpr, gain: .16}); r.drawRibbon(T.main, {width: 4 * dpr, gain: 1.2, flow: 40, time}); }
    const size = T.mode === 'station' ? 0 : 1; if (size) { T.home ??= r.points(); const p = add(o.p, o.up, .002); r.drawPoints(T.home.set(new Float32Array([...p, 26 + 5 * Math.sin(time * 3), 1, .72, .25, 1, ...p, 0, 0, 0])), {dpr, gain: 1.4}); }
  }
  function dome(r, o, dpr) {                                         // elevation rings, compass lines and the real horizon mask
    const v = [], R = .05, at = (az, el) => add(add(add(o.p, o.north, Math.cos(el) * Math.cos(az) * R), o.east, Math.cos(el) * Math.sin(az) * R), o.up, Math.sin(el) * R), stop = () => v.push(0, 0, 0, 0, 0, 0, 0, -1);
    for (const [el, a] of [[0, .55], [30, .16], [60, .16]]) { for (let i = 0; i <= 120; i++) v.push(...at(i * 3 * RAD, el * RAD), 0, .35, .65, .9, a); stop(); } for (let az = 0; az < 360; az += 45) { for (let i = 0; i <= 30; i++) v.push(...at(az * RAD, i * 3 * RAD), 0, .35, .65, .9, .10); stop(); }
    let rough = false; const m = []; for (let i = 0; i <= 360; i++) { const e = Math.max(0, mask(i % 360) || 0); rough ||= e > .1; m.push(...at(i * RAD, e * RAD), 0, 1, .66, .28, .9); } if (rough) v.push(...m); T.grid.set(new Float32Array(v)); r.drawRibbon(T.grid, {width: 3 * dpr, gain: .8, through: true});
  }
  function craft(r, s, at, sun, p) {
    if (!SatModel.data || T.mode === 'station') return; const cls = SatModel.classify(s.id, s.name); if (!T.meshes.has(cls)) T.meshes.set(cls, r.craft(Gpu3D.craftData(cls, SatModel.data)));
    const z = norm(at), h = norm(cross(s.p, sub(s.q, s.p))), x = cross(h, z), size = T.mode === 'chase' && T.blend >= 1 ? .0034 : Math.min(.05, Math.max(.0034, len(sub(at, p.eye)) * .017)); r.drawCraft(T.meshes.get(cls), {model: M.rotation(x, h, z, size, at), sun, down: z.map(q => -q), light: lit(at, sun) ? 1 : .06});
  }
  const hidden = (p, eye) => { const d = sub(p, eye), a = dot(d, d), b = 2 * dot(eye, d), c = dot(eye, eye) - .996, q = b * b - 4 * a * c; if (q < 0) return false; const m = (-b - Math.sqrt(q)) / (2 * a); return m > 0 && m < 1; };
  function overlay(box, o, k, s, at, ground) {
    const c = node('theatre-labels'), dpr = Math.min(2, devicePixelRatio || 1), W = Math.round(box.width * dpr), H = Math.round(box.height * dpr); if (c.width !== W || c.height !== H) { c.width = W; c.height = H; } const x = c.getContext('2d'); x.setTransform(dpr, 0, 0, dpr, 0, 0); x.clearRect(0, 0, box.width, box.height); T.hits = [];
    x.font = '12px system-ui,sans-serif'; x.textBaseline = 'middle'; x.shadowColor = '#02060c'; x.shadowBlur = 4; const taken = box.width > 900 ? [[0, 0, 430, 132], [box.width - 300, 0, 300, 380], [0, box.height - 100, box.width, 100]] : [], eye = T.pose.eye;
    const write = (text, p, colour, bold) => { const w = x.measureText(text).width, b = [p[0] + 9, p[1] - 17, w, 16]; if ((!bold || p[1] > box.height - 90) && taken.some(q => b[0] < q[0] + q[2] && b[0] + b[2] > q[0] && b[1] < q[1] + q[3] && b[1] + b[3] > q[1])) return; taken.push(b); x.fillStyle = colour; x.fillText(text, p[0] + 9, p[1] - 9); };
    if (s && at && !hidden(at, eye)) { const p = M.project(T.vp, at, box.width, box.height); if (p) { x.font = '600 13px system-ui,sans-serif'; if (T.mode !== 'chase') write(s.name, p, '#fff', true); x.font = '12px system-ui,sans-serif'; if (T.mode === 'station') { x.strokeStyle = '#fff'; x.lineWidth = 1.2; x.beginPath(); x.arc(p[0], p[1], 14, 0, 7); x.stroke(); } } }
    if (o && !ground && !hidden(add(o.p, o.up, .002), eye)) { const p = M.project(T.vp, add(o.p, o.up, .002), box.width, box.height); if (p) write('Your station', p, '#ffd28a', true); }
    for (const q of T.sats) { if (!q.show || !q.p || q.id === T.selected) continue; const w = between(q, k); if (ground ? q.el <= 0 : hidden(w, eye)) continue; const p = M.project(T.vp, w, box.width, box.height); if (!p || p[0] < 0 || p[0] > box.width || p[1] < 0 || p[1] > box.height) continue; T.hits.push([p[0], p[1], q]); if (T.on.labels && (q.el > 0 || T.heard.has(q.id)) && taken.length < 26) write(q.name.slice(0, 22), p, T.heard.has(q.id) ? '#ffe3a0' : 'rgba(205,224,240,.85)'); }
    if (ground) for (const [text, az] of [['N', 0], ['NE', 45], ['E', 90], ['SE', 135], ['S', 180], ['SW', 225], ['W', 270], ['NW', 315]]) { const d = add(o.north.map(q => q * Math.cos(az * RAD)), o.east, Math.sin(az * RAD)), p = M.project(T.vp, add(T.pose.eye, d, .05), box.width, box.height); if (p) { x.textAlign = 'center'; x.fillStyle = '#e9f3fb'; x.font = '600 14px system-ui,sans-serif'; x.fillText(text, p[0], p[1] + 15); x.textAlign = 'left'; } }
    x.shadowBlur = 0;
  }

  // -------------------------------------------------------------------------------------------- panel and controls
  const el = (tag, text, cls) => { const e = document.createElement(tag); if (text != null) e.textContent = text; if (cls) e.className = cls; return e; }, fx = (v, d = 0) => Number.isFinite(v) ? v.toFixed(d) : '—';
  function say(text) { node('theatre-status').textContent = text; }
  function readout(s, o, t, pass, sun, at) {
    node('theatre-clock').textContent = new Date(t * 1000).toISOString().slice(0, 19).replace('T', ' ') + ' UTC' + (Math.abs(T.offset) < 1.5 ? ' · live' : ` · ${T.offset > 0 ? '+' : '−'}${duration(Math.abs(T.offset))}`); const seek = node('theatre-seek'); if (document.activeElement !== seek || T.playing) seek.value = String(Math.round(T.offset / 60));
    say(`${T.shown.toLocaleString('en')} of ${T.sats.length.toLocaleString('en')} satellites shown${o ? ` · ${T.up} above your horizon` : ''}${T.old ? ` · ${T.old} left out, elements older than 14 days` : ''}${T.kp != null && T.on.aurora ? ` · aurora drawn for Kp ${fx(T.kp, 1)}` : ''}`);
    const card = node('theatre-card'); card.hidden = !s; if (!s) return; node('theatre-name').textContent = s.name; const f = s.tx[0], heard = T.heard.get(s.id), rows = [['NORAD', s.id]]; const q = teme(s, t); if (q) rows.push(['Height', fx((len(place(q.position)) - 1) * RE) + ' km'], ['Speed', fx(Math.hypot(q.velocity.x, q.velocity.y, q.velocity.z), 2) + ' km/s'], ['Light', lit(at || place(q.position), sun) ? 'In sunlight' : 'In Earth’s shadow']);
    if (pass) { rows.push(['Azimuth', fx(pass.az, 1) + '°'], ['Elevation', fx(pass.el, 1) + '°'], ['Distance', fx(pass.range) + ' km']); if (f) rows.push(['Listed downlink', fx(f.hz / 1e6, 4) + ' MHz']); if (f && pass.el > 0) rows.push(['Doppler', (pass.rate < 0 ? '+' : '−') + fx(Math.abs(pass.rate / C_KM * f.hz) / 1000, 2) + ' kHz'], ['Received at', fx(f.hz * (1 - pass.rate / C_KM) / 1e6, 4) + ' MHz']); const next = coming(s, t); if (next) rows.push([next[0], next[1]]); }
    if (heard) rows.push(['Matched in your scans', heard + (heard === 1 ? ' pass' : ' passes')]); const list = node('theatre-facts'); list.replaceChildren(...rows.flatMap(([a, b]) => [el('dt', a), el('dd', b)]));
  }
  /* Next rise or set, scanned in 30 s steps and refined; cached for ten seconds of display time. */
  function coming(s, t) {
    const c = T.next; if (!c || c.id !== s.id || Math.abs(t - c.t) > 60 || (c.at && t > c.at)) { const e = x => { const l = look(s, observer(x), x); return l ? l.el : NaN; }, up = e(t) > 0; let at = null; for (let x = t; x < t + 43200; x += 30) if ((e(x + 30) > 0) !== up) { let a = x, b = x + 30; for (let i = 0; i < 8; i++) { const m = (a + b) / 2; if ((e(m) > 0) === up) a = m; else b = m; } at = b; break; } T.next = {id: s.id, t, up, at}; }
    const n = T.next; return n.at ? [n.up ? 'Sets in' : 'Rises in', duration(Math.max(0, n.at - t))] : [n.up ? 'Sets' : 'Rises', 'not within 12 h'];
  }
  function chips(id, items, value, pick) { node(id).replaceChildren(...items.map(([key, text]) => { const b = el('button', text); b.type = 'button'; b.setAttribute('aria-pressed', String(typeof value === 'function' ? value(key) : value === key)); b.onclick = () => { pick(key); controls(); wake(); }; return b; })); }
  function controls() {
    chips('theatre-modes', [['globe', 'Globe'], ['chase', 'Ride along'], ['station', 'From your station']], T.mode, go);
    chips('theatre-filter', [['all', 'All'], ['up', 'Above horizon'], ['heard', `Matched by you (${T.heard.size})`]], T.filter, v => { T.filter = v; T.step = null; });
    chips('theatre-layers', [['tails', 'Tails'], ['orbits', 'All orbits'], ['beams', 'Links'], ['labels', 'Names'], ['aurora', 'Aurora'], ['grid', 'Grid']], k => T.on[k], k => { T.on[k] = !T.on[k]; T.step = null; });
    chips('theatre-rates', RATES.map(v => [v, v + '×']), T.rate, v => { T.rate = v; T.playing = true; T.step = null; });
    node('theatre-play').textContent = T.playing ? 'Pause' : 'Play'; node('theatre-tour').setAttribute('aria-pressed', String(T.tour)); const key = {band: BANDS.map(b => [b[0], b[2]]), light: [['In sunlight', [1, .86, .55]], ['In shadow', [.32, .42, .75]]], height: [['Low', [.25, .85, 1]], ['High', [1, .3, .45]]], heard: [['Matched in your scans', HEARD], ['Others', [.26, .33, .42]]]}[T.colour];
    node('theatre-key').replaceChildren(...key.map(([text, c]) => { const e = el('span', text), i = el('i'); i.style.background = `rgb(${c.map(v => Math.round(Math.min(1, v) * 255)).join()})`; e.prepend(i); return e; }));
  }
  function select(id, focus = false) { if (focus) T.auto = false; const s = T.byId.get(Number(id)); if (!s) return false; T.selected = s.id; T.step = null; T.next = null; T.orbitKey = null; T.frames = 0; node('theatre-find').value = s.name; if (focus && T.mode === 'globe') { propagate(now()); if (s.p) { const p = spin(s.p, -gmst(now())); T.from = T.pose; T.blend = T.pose && !still.matches ? 0 : 1; T.cam.yaw = Math.atan2(p[1], p[0]) + .35; T.cam.pitch = Math.max(-.9, Math.min(.9, Math.asin(p[2] / len(p)) * .8 + .15)); T.cam.dist = Math.max(3, Math.min(9, len(p) * 1.9)); } } wake(); return true; }
  function tour(ms) { if (!T.tour || ms < T.tourAt) return; const up = T.sats.filter(s => s.p && s.el > 5), pool = up.length ? up : T.sats.filter(s => s.p); if (!pool.length) return; T.tourAt = ms + 13000; const s = pool[Math.floor(Math.random() * pool.length)], modes = site() && s.el > 5 ? ['globe', 'chase', 'station'] : ['globe', 'chase'], next = modes[(modes.indexOf(T.mode) + 1) % modes.length]; select(s.id, next === 'globe'); go(next); }
  /* Drop resolution instead of frames when the machine cannot keep up. */
  function pace(dt) {
    if (document.hidden || dt <= 0 || T.steady) return; T.slow = T.slow * .95 + (dt > .034 ? 1 : 0) * .05; T.mean = (T.mean || dt) * .95 + dt * .05; if (T.slow <= .75) return;
    if (T.before && T.mean > T.before * .9) { T.quality = 1; T.steady = true; return; }      // fewer pixels did not help: the browser limits the rate
    if (T.quality > .5) { T.before = T.mean; T.quality -= .25; T.slow = .3; }
  }
  const active = () => document.body.dataset.view === 'theatre' && !document.hidden && T.state === 'ready';
  function frame(ms) { T.raf = 0; if (!active()) return; try { tour(ms); paint(ms); } catch (error) { T.state = 'failed'; fail(error); return; } wake(); }
  function wake() { if (!T.raf && active()) T.raf = requestAnimationFrame(frame); }
  function fail(error) { const e = node('theatre-empty'); e.hidden = false; e.textContent = error.message; say('Not running'); }

  function buffers() { const r = T.r; T.points = r.points(); T.tails = r.tails(); T.orbit = r.ribbon(); T.link = r.ribbon(); T.main = r.ribbon(); T.grid = r.ribbon(); T.meshes = new Map(); T.sunBuffer = T.home = null; T.step = null; T.orbitKey = null; T.stars = r.points(T.starData); T.land = r.landTexture(T.landImage); }
  async function start() {
    if (T.state === 'loading' || T.state === 'ready') { if (T.state === 'ready') wake(); return; } T.state = 'loading'; const empty = node('theatre-empty'); empty.hidden = false; empty.textContent = 'Loading satellites…';
    try {
      T.r ||= Gpu3D.create(node('theatre-canvas')); if (!T.r) throw Error('This view needs WebGL 2, which this browser does not offer. Satellite operations and GeoQFH show the same predictions without it.');
      if (!globalThis.satellite) await script('/geoqfh/vendor/satellite-6.0.1.min.js'); const [catalog, land, stars] = await Promise.all([json('/api/geoqfh/catalog'), json('/world-land.json'), json('/geoqfh/bright-stars.json').catch(() => null), SatModel.load().catch(() => null)]);
      readCatalog(catalog); if (!T.sats.length) throw Error('No satellite in the cache has elements newer than 14 days. Press "Update all sources" under SatNOGS.');
      T.landImage = Gpu3D.landCanvas(land, 4096); const years = (Date.now() / 31557600000 + 1970) - (stars?.epoch_jyear ?? 1991.25);
      T.starData = Gpu3D.starSprites((stars?.stars || []).map(s => { const de = (s.dec_deg + (s.pm_dec_mas_yr || 0) / 3.6e6 * years) * RAD, ra = (s.ra_deg + (s.pm_ra_cosdec_mas_yr || 0) / 3.6e6 / Math.cos(de) * years) * RAD; return {dir: [Math.cos(de) * Math.cos(ra), Math.cos(de) * Math.sin(ra), Math.sin(de)], mag: s.mag}; })); buffers();
      const sky = satelliteUI?.data?.space_weather; T.kp = Number.isFinite(sky?.kp_max) ? sky.kp_max : null;
      json('/files/meta-analysis/analysis/meta-analysis.json').then(m => { for (const s of m.satellites || []) if (T.byId.has(s.norad)) T.heard.set(s.norad, s.passes.length); T.step = null; controls(); }).catch(() => { /* no meta-analysis yet */ });
      node('theatre-names').replaceChildren(...T.sats.slice().sort((a, b) => a.name.localeCompare(b.name)).map(s => { const e = document.createElement('option'); e.value = s.name; e.label = 'NORAD ' + s.id; return e; }));
      T.cam.yaw = homeYaw(); T.state = 'ready'; propagate(now()); const first = T.byId.get(satelliteUI?.focus) || T.sats.filter(s => s.p && s.el > 0).sort((a, b) => b.el - a.el)[0] || T.sats[0]; T.blend = 1; T.auto = !T.asked && !satelliteUI?.focus; select(first.id); if (T.asked) { select(T.asked, true); T.asked = null; } empty.hidden = true; controls(); T.last = performance.now(); wake();
    } catch (error) { T.state = 'failed'; fail(error); }
  }
  // the satellite list or the observer may arrive after this view opened
  setInterval(() => { if (!active()) return; const d = satelliteUI?.data; if (T.kp == null && Number.isFinite(d?.space_weather?.kp_max)) T.kp = d.space_weather.kp_max; }, 4000);

  const canvas = node('theatre-canvas'), stage = node('theatre-stage');
  const near = e => { const b = canvas.getBoundingClientRect(), x = e.clientX - b.left, y = e.clientY - b.top; let best = null, d = 16; for (const h of T.hits || []) { const q = Math.hypot(h[0] - x, h[1] - y); if (q < d) { d = q; best = h[2]; } } return best; };
  canvas.addEventListener('pointerdown', e => { T.drag = {x: e.clientX, y: e.clientY, moved: 0}; canvas.setPointerCapture(e.pointerId); });
  canvas.addEventListener('pointermove', e => { if (!T.drag) { const s = near(e); canvas.style.cursor = s ? 'pointer' : 'grab'; canvas.title = s ? `${s.name} · NORAD ${s.id}` : ''; return; } const dx = e.clientX - T.drag.x, dy = e.clientY - T.drag.y, ground = T.mode === 'station', k = ground ? .0024 : .0052; T.drag.moved += Math.abs(dx) + Math.abs(dy); T.cam.yaw -= dx * k; T.cam.pitch = Math.max(ground ? -.1 : -1.5, Math.min(1.5, T.cam.pitch + dy * k)); T.drag.x = e.clientX; T.drag.y = e.clientY; T.tour = false; });
  for (const end of ['pointerup', 'pointercancel']) canvas.addEventListener(end, e => { const d = T.drag; T.drag = null; if (end === 'pointerup' && d && d.moved < 5) { const s = near(e); if (s) { T.auto = false; select(s.id); } } });
  canvas.addEventListener('dblclick', e => { const s = near(e); if (s) { select(s.id); go('chase'); } });
  const zoom = f => { T.cam.dist = Math.max(T.mode === 'globe' ? 1.35 : 1.6, Math.min(T.mode === 'globe' ? 40 : 12, T.cam.dist * f)); };
  canvas.addEventListener('wheel', e => { e.preventDefault(); zoom(Math.exp(e.deltaY * .0012)); }, {passive: false});
  canvas.addEventListener('keydown', e => { const m = {ArrowLeft: [-.09, 0], ArrowRight: [.09, 0], ArrowUp: [0, .07], ArrowDown: [0, -.07]}[e.key]; if (m) { T.cam.yaw += m[0]; T.cam.pitch = Math.max(-1.5, Math.min(1.5, T.cam.pitch + m[1])); } else if (e.key === '+' || e.key === '=') zoom(.87); else if (e.key === '-') zoom(1.15); else if (e.key === ' ') node('theatre-play').click(); else return; e.preventDefault(); });
  canvas.addEventListener('webglcontextlost', e => { e.preventDefault(); T.state = 'lost'; }); canvas.addEventListener('webglcontextrestored', () => { T.r = Gpu3D.create(canvas); buffers(); T.state = 'ready'; wake(); });
  node('theatre-play').onclick = () => { T.playing = !T.playing; T.step = null; controls(); wake(); };
  node('theatre-live').onclick = () => { T.offset = 0; T.rate = 1; T.playing = true; T.step = null; controls(); wake(); };
  node('theatre-seek').oninput = e => { T.offset = Number(e.target.value) * 60; T.hold = null; T.step = null; T.next = null; wake(); };
  node('theatre-colour').onchange = e => { T.colour = e.target.value; T.step = null; controls(); wake(); };
  node('theatre-find').onchange = e => { const q = e.target.value.trim().toLowerCase(), s = T.sats.find(x => x.name.toLowerCase() === q || String(x.id) === q) || T.sats.find(x => x.name.toLowerCase().includes(q)); if (!q) return; if (s) select(s.id, true); else say(`No satellite matches "${e.target.value}".`); };
  node('theatre-tour').onclick = () => { T.tour = !T.tour; T.tourAt = 0; controls(); wake(); };
  node('theatre-full').onclick = () => { if (document.fullscreenElement) document.exitFullscreen(); else stage.requestFullscreen?.().catch(() => say('This browser does not allow full screen here.')); };
  node('theatre-photo').onclick = () => { if (T.state !== 'ready') return; paint(performance.now()); const c = document.createElement('canvas'); c.width = canvas.width; c.height = canvas.height; const x = c.getContext('2d'); x.drawImage(canvas, 0, 0); x.drawImage(node('theatre-labels'), 0, 0, c.width, c.height); c.toBlob(b => { if (!b) return; const a = document.createElement('a'); a.href = URL.createObjectURL(b); a.download = `orbit-theatre-${new Date(T.t * 1000).toISOString().slice(0, 19).replace(/[:T]/g, '-')}.png`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000); }); };
  node('theatre-trace').onclick = () => { const id = T.selected; setConsoleView('satellites'); if (typeof tracebackReveal === 'function') tracebackReveal(); node('traceback-object').value = String(id); };
  node('sky-theatre')?.addEventListener('click', () => { const id = typeof skySelected === 'function' ? skySelected()?.norad : null; if (id) open(id); else setConsoleView('theatre'); });
  document.addEventListener('visibilitychange', () => { T.last = performance.now(); wake(); });
  /* Entry point for the other views: open here with this satellite. */
  function open(id) { T.asked = Number(id); T.auto = false; setConsoleView('theatre'); if (T.state === 'ready') { if (!select(T.asked, true)) say(`NORAD ${T.asked} has no elements newer than 14 days in the cache.`); T.asked = null; } }
  globalThis.Theatre = {open, show: start, select, go, paint, state: T};
})();
