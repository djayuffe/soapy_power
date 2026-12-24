'use strict';
// Viewer of the meta-analysis page: one 3D scene, four charts and a table that share a selected satellite.
const $ = id => document.getElementById(id), css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const embedded = parent !== window, still = matchMedia('(prefers-reduced-motion: reduce)').matches;
const theme = /theme=(dark|light)/.exec(location.hash)?.[1] || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
document.documentElement.dataset.theme = theme;
const num = (v, d = 1) => v == null || !Number.isFinite(v) ? '—' : v.toFixed(d), sign = (v, d = 2) => v == null ? '—' : (v >= 0 ? '+' : '−') + Math.abs(v).toFixed(d);
const plural = (n, one, many = one + 's') => `${n.toLocaleString('en')} ${n === 1 ? one : many}`;
const utc = s => new Date(s * 1000).toISOString().slice(0, 16).replace('T', ' ');
const shortSession = s => { const m = /(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})/.exec(s); return m ? `${m[3]}.${m[2]} ${m[4]}:${m[5]}` : s.slice(-14); };
const BANDS = [{id: 'vhf', label: 'VHF, 137 to 146 MHz', to: 300, color: '#3987e5', v: '--vhf'}, {id: 'uhf4', label: '400 MHz', to: 420, color: '#25b884', v: '--uhf4'}, {id: 'uhf', label: '70 cm, 435 to 438 MHz', to: 1e9, color: '#ee7440', v: '--uhf'}];
const bandOf = mhz => BANDS.find(b => mhz < b.to);
const GRADES = {matched: 'Matched', shared: 'Several satellites fit', chance: 'Could be chance', untested: 'Nothing to test against'};
const el = (tag, attrs = {}, ...kids) => { const e = document.createElement(tag); for (const [k, v] of Object.entries(attrs)) if (k === 'text') e.textContent = v; else if (k.startsWith('on')) e[k] = v; else if (v != null) e.setAttribute(k, v); e.append(...kids); return e; };
const svgEl = (tag, attrs = {}, text) => { const e = document.createElementNS('http://www.w3.org/2000/svg', tag); for (const [k, v] of Object.entries(attrs)) if (v != null) e.setAttribute(k, v); if (text != null) e.textContent = text; return e; };
const state = {norad: DATA.satellites[0]?.norad ?? null, mode: 'sky', spin: !still, extra: false, grade: 'matched', find: ''};
const sessions = DATA.sessions.map(s => s.session), used = DATA.sessions.filter(s => s.passes).map(s => s.session);

// ------------------------------------------------------------------------------------------------ tooltip
function tip(event, lines) {
  const box = $('tip'); if (!lines) { box.style.display = 'none'; return; }
  box.replaceChildren(...lines.map((line, i) => el(i ? 'div' : 'strong', {text: line}))); box.style.display = 'block';
  const r = box.getBoundingClientRect();
  box.style.left = Math.max(6, Math.min(innerWidth - r.width - 6, event.clientX + 14)) + 'px'; box.style.top = Math.max(6, event.clientY - r.height - 12 < 6 ? event.clientY + 16 : event.clientY - r.height - 12) + 'px';
}
function hover(node, lines, norad) {
  node.classList.add('hit'); node.addEventListener('pointermove', e => tip(e, lines)); node.addEventListener('pointerleave', () => tip());
  if (norad != null) node.addEventListener('click', () => select(norad));
}

// ------------------------------------------------------------------------------------------------ 3D scene
const space = $('space'), cam = {yaw: -.6, pitch: .5, zoom: 1, drag: null}, HOME = {...cam};
let W = 0, H = 0, clock = 0, last = 0, morph = 1, from = 'sky', visible = true, pending = false, hot = null;
const arcs = DATA.traces.filter(t => t.best?.track?.length > 1).map((t, i) => {
  const layer = used.indexOf(t.session), mhz = t.f_median_mhz, band = bandOf(mhz), order = BANDS.indexOf(band);
  const same = DATA.traces.filter(x => x.best && bandOf(x.f_median_mhz) === band).map(x => x.f_median_mhz), lo = Math.min(...same), hi = Math.max(...same);
  const rad = Math.PI / 180, flat = ([az, e]) => [(90 - e) / 90 * Math.sin(az * rad), (90 - e) / 90 * Math.cos(az * rad)];
  const place = {
    sky: t.best.track.map(([az, e]) => [Math.cos(e * rad) * Math.sin(az * rad), Math.cos(e * rad) * Math.cos(az * rad), Math.sin(e * rad) - .35]),
    sessions: t.best.track.map(p => [...flat(p), used.length > 1 && layer >= 0 ? layer / (used.length - 1) * 1.5 - .75 : 0]),
    frequency: t.best.track.map(p => [...flat(p), -.75 + order * .75 + (hi > lo ? (mhz - lo) / (hi - lo) - .5 : 0) * .4])};
  return {t, band, place, phase: (i * .618) % 1, firm: t.grade === 'matched'};
});
let seed = 7; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
const stars = Array.from({length: 420}, () => { const z = rnd() * 2 - 1, a = rnd() * 6.283, r = Math.sqrt(1 - z * z); return [r * Math.cos(a) * 6, r * Math.sin(a) * 6, z * 6, .25 + rnd() * .75, rnd() * 6.28]; });
function project([x, y, z]) {
  const cy = Math.cos(cam.yaw), sy = Math.sin(cam.yaw), cp = Math.cos(cam.pitch), sp = Math.sin(cam.pitch);
  const a = x * cy - y * sy, b = x * sy + y * cy, depth = 4.2 + b * cp - z * sp, k = Math.min(W * .92, H * 1.25) * (1.62 - .42 * (1 - weight('sky'))) * cam.zoom / depth;
  return [W * (W > 900 ? .43 : .5) + a * k, H * (.54 - .05 * (1 - weight('sky'))) - (b * sp + z * cp) * k, depth, k];
}
const ease = m => m * m * (3 - 2 * m), mix = (a, b, m) => a.map((v, i) => v + (b[i] - v) * m);
const shape = arc => { if (morph >= 1) return arc.place[state.mode]; const m = ease(morph); return arc.place[from].map((p, i) => mix(p, arc.place[state.mode][i], m)); };
const weight = mode => morph >= 1 ? +(state.mode === mode) : state.mode === mode ? ease(morph) : from === mode ? 1 - ease(morph) : 0;
function path(ctx, points) { ctx.beginPath(); points.forEach((p, i) => i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1])); }
function ring(ctx, radius, z, alpha, dash) { ctx.globalAlpha = alpha; ctx.setLineDash(dash || []); path(ctx, Array.from({length: 73}, (_, i) => project([radius * Math.sin(i * Math.PI / 36), radius * Math.cos(i * Math.PI / 36), z]))); ctx.stroke(); ctx.setLineDash([]); }
function label(ctx, text, at, alpha, align = 'center') { const p = project(at); ctx.globalAlpha = alpha; ctx.textAlign = align; ctx.fillText(text, p[0], p[1]); }
// The same camera as project(), on the GPU. Without WebGL 2 the 2D drawing below does everything.
let G = null; try { const r = globalThis.Gpu3D?.create($('space-gl')); if (r) { G = {r, stars: r.points(Gpu3D.starSprites(null, 1400)), lines: r.ribbon(), bold: r.ribbon(), heads: r.points(), craft: new Map()}; $('space-gl').addEventListener('webglcontextlost', () => { G = null; $('space-gl').hidden = true; wake(); }); } } catch (error) { console.warn('GPU scene unavailable:', error.message); G = null; }
if (!G) $('space-gl').hidden = true;
function paintGpu(dpr, list) {
  const {r} = G, cy = Math.cos(cam.yaw), sy = Math.sin(cam.yaw), cp = Math.cos(cam.pitch), sp = Math.sin(cam.pitch), F = [sy * cp, cy * cp, -sp], eye = F.map(v => -4.2 * v), lens = Math.min(W * .92, H * 1.25) * (1.62 - .42 * (1 - weight('sky'))) * cam.zoom;
  const m = Gpu3D.math, w = Math.max(2, Math.round(W * dpr)), h = Math.max(2, Math.round(H * dpr)), hex = c => [1, 3, 5].map(i => (parseInt(c.slice(i, i + 2), 16) / 255) ** 1.6), sun = m.norm([-F[0] + .5 * cy, -F[1] - .5 * sy, .9]);      // over the viewer's shoulder
  r.begin(w, h, m.lookAt(eye, m.add(eye, F), [0, 0, 1]), m.perspective(2 * Math.atan(H / 2 / lens), W / H, .05, 200, W > 900 ? -.14 : 0, 1 - 2 * (.54 - .05 * (1 - weight('sky')))), eye);
  r.sky({low: [.012, .032, .062], high: [.0015, .004, .010], galaxy: .55, sun}); r.drawPoints(G.stars, {dpr, gain: .9});
  const faint = [], bold = [], heads = [], crafts = []; const put = (to, points, c, a) => { points.forEach((p, i) => to.push(...p, i / points.length * 2, ...c, a)); to.push(0, 0, 0, 0, 0, 0, 0, -1); };
  for (const {a, at} of list) {
    const on = a.firm && a.t.best.norad === state.norad, c = a.firm ? hex(a.band.color) : [.22, .27, .33]; put(on ? bold : faint, at, on ? c.map(v => v * .8 + .15) : c, a.firm ? 1 : .55); if (!a.firm) continue;
    const u = still ? .5 : (clock * .11 + a.phase) % 1, x = u * (at.length - 1), i = Math.min(at.length - 2, Math.floor(x)), p = mix(at[i], at[i + 1], x - i), fade = Math.min(1, u * 8, (1 - u) * 8); heads.push(...p, on ? 44 : 20, ...c, fade * (on ? .7 : 1), ...p, 0, 0, 0); if (on) crafts.push([a, p, fade]);
  }
  const time = clock; for (const [buffer, v, width, gain] of [[G.lines, faint, 9, .16], [G.lines, faint, 2.6, 1.15], [G.bold, bold, 15, .13], [G.bold, bold, 4, 1.5]]) if (v.length) r.drawRibbon(buffer.set(new Float32Array(v)), {width: width * dpr, gain, flow: width < 9 && !still ? 14 : 0, time});
  if (heads.length) r.drawPoints(G.heads.set(new Float32Array(heads)), {dpr, spike: .15});
  for (const [a, p, fade] of crafts) { const cls = SatModel.classify(a.t.best.norad, a.t.best.name, MODELS); if (!G.craft.has(cls)) G.craft.set(cls, r.craft(Gpu3D.craftData(cls, MODELS))); const t = clock * .5; r.drawCraft(G.craft.get(cls), {model: m.rotation([Math.cos(t), Math.sin(t), 0], [-Math.sin(t), Math.cos(t), 0], [0, 0, 1], .075 * fade + .001, p), sun, down: [0, 0, -1]}); }
  r.end({exposure: 1.1, bloom: .8, vignette: .3});
}
function paint() {
  const ctx = space.getContext('2d'), dpr = Math.min(2, devicePixelRatio || 1);
  if (space.width !== Math.round(W * dpr) || space.height !== Math.round(H * dpr)) { space.width = Math.round(W * dpr); space.height = Math.round(H * dpr); }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.globalCompositeOperation = 'source-over'; ctx.globalAlpha = 1;
  const gpu = G; if (gpu) ctx.clearRect(0, 0, W, H);
  if (!gpu) { const sky = ctx.createRadialGradient(W * .43, H * 1.05, 20, W * .43, H * .75, Math.max(W, H) * .8); sky.addColorStop(0, '#16324f'); sky.addColorStop(.45, '#0a1626'); sky.addColorStop(1, '#05090f');
  ctx.fillStyle = sky; ctx.fillRect(0, 0, W, H);
  ctx.fillStyle = '#dbe9f7';
  for (const s of stars) { const p = project(s); if (p[2] < .4) continue; ctx.globalAlpha = s[3] * (still ? .6 : .5 + .3 * Math.sin(clock * 1.3 + s[4])); ctx.fillRect(p[0], p[1], s[3] * 1.7, s[3] * 1.7); } }
  ctx.strokeStyle = '#6d90b0'; ctx.fillStyle = '#a9bccd'; ctx.lineWidth = 1; ctx.font = '12px system-ui,sans-serif'; ctx.textBaseline = 'middle';
  const dome = weight('sky');
  if (dome > .01) {
    const g = project([0, 0, -.35]); ctx.globalAlpha = .5 * dome; const floor = ctx.createRadialGradient(g[0], g[1], 0, g[0], g[1], g[3]); floor.addColorStop(0, 'rgba(48,104,150,.5)'); floor.addColorStop(1, 'rgba(48,104,150,0)');
    ctx.fillStyle = floor; path(ctx, Array.from({length: 73}, (_, i) => project([Math.sin(i * Math.PI / 36), Math.cos(i * Math.PI / 36), -.35]))); ctx.fill(); ctx.fillStyle = '#a9bccd';
    ring(ctx, 1, -.35, .7 * dome); for (const e of [30, 60]) { ring(ctx, Math.cos(e * Math.PI / 180), Math.sin(e * Math.PI / 180) - .35, .28 * dome, [3, 5]); label(ctx, e + '°', [Math.cos(e * Math.PI / 180) * .7071, -Math.cos(e * Math.PI / 180) * .7071, Math.sin(e * Math.PI / 180) - .35], .7 * dome); }
    for (let a = 0; a < 180; a += 45) { ctx.globalAlpha = .18 * dome; path(ctx, Array.from({length: 37}, (_, i) => { const e = i * Math.PI / 36, c = Math.cos(e); return project([c * Math.sin(a * Math.PI / 180), c * Math.cos(a * Math.PI / 180), Math.sin(e) - .35]); })); ctx.stroke(); }
    for (const [text, x, y] of [['N', 0, 1.1], ['E', 1.1, 0], ['S', 0, -1.1], ['W', -1.1, 0]]) label(ctx, text, [x, y, -.35], .95 * dome);
  }
  const layers = (mode, rows) => { const w = weight(mode); if (w < .01) return; for (const [z, text] of rows) { ring(ctx, 1, z, .38 * w); ring(ctx, .5, z, .14 * w, [3, 5]); const side = [Math.cos(cam.yaw) * 1.06, -Math.sin(cam.yaw) * 1.06, z]; label(ctx, text, side, .95 * w, 'left'); } };
  layers('sessions', used.map((s, i) => [used.length > 1 ? i / (used.length - 1) * 1.5 - .75 : 0, shortSession(s)]));
  layers('frequency', BANDS.map((b, i) => [-.75 + i * .75, b.label.split(',')[0]]));
  ctx.lineCap = 'round'; ctx.lineJoin = 'round'; hot = [];
  const drawn = arcs.filter(a => a.firm || state.extra).map(a => { const at = shape(a); return {a, at, line: at.map(project)}; }).sort((p, q) => (p.a.t.best.norad === state.norad) - (q.a.t.best.norad === state.norad));
  if (gpu) { for (const {a, line} of drawn) hot.push({a, line}); ctx.globalAlpha = 1; paintGpu(dpr, drawn); return; }
  for (const {a, line} of drawn) {
    const on = a.firm && a.t.best.norad === state.norad, strength = !a.firm ? .3 : on ? 1 : .55; hot.push({a, line});
    ctx.globalCompositeOperation = 'lighter'; ctx.strokeStyle = a.firm ? a.band.color : '#8496a8';
    for (const [width, alpha] of on ? [[16, .1], [8, .2], [3, .95]] : [[8, .07], [1.8, .8]]) { ctx.globalAlpha = alpha * strength; ctx.lineWidth = width; path(ctx, line); ctx.stroke(); }
    if (on) { ctx.strokeStyle = '#fff'; ctx.globalAlpha = .75; ctx.lineWidth = 1; path(ctx, line); ctx.stroke(); }
    if (!a.firm) continue;
    const u = still ? .5 : (clock * .11 + a.phase) % 1, x = u * (line.length - 1), i = Math.min(line.length - 2, Math.floor(x)), m = x - i, head = mix(line[i], line[i + 1], m), fade = Math.min(1, u * 8, (1 - u) * 8), r = on ? 17 : 8;
    const glow = ctx.createRadialGradient(head[0], head[1], 0, head[0], head[1], r); glow.addColorStop(0, '#fff'); glow.addColorStop(.22, a.band.color); glow.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.globalAlpha = fade * strength; ctx.fillStyle = glow; ctx.beginPath(); ctx.arc(head[0], head[1], r, 0, 7); ctx.fill();
    if (on) { ctx.globalCompositeOperation = 'source-over'; ctx.globalAlpha = fade; SatModel.stamp(ctx, SatModel.classify(a.t.best.norad, a.t.best.name, MODELS), head[0], head[1], 15, clock * .5 + .7, .4, MODELS); }
  }
  ctx.globalCompositeOperation = 'source-over'; ctx.globalAlpha = 1;
}
function frame(now) {
  pending = false; const dt = Math.min(.05, (now - last) / 1000 || 0); last = now;
  if (morph < 1) morph = still ? 1 : Math.min(1, morph + dt / 1.1);
  if (state.spin) { clock += dt; if (!cam.drag) cam.yaw += dt * .09; }
  paint(); if (state.spin) model(); if (visible && !document.hidden && (state.spin || morph < 1)) wake();
}
function wake() { if (!pending) { pending = true; requestAnimationFrame(frame); } }
function arrange(mode) { if (mode === state.mode) return; from = state.mode; state.mode = mode; morph = 0; controls(); wake(); }
function near(event) {
  const box = space.getBoundingClientRect(), x = event.clientX - box.left, y = event.clientY - box.top; let best = null, d = 15;
  for (const h of hot || []) for (let i = 1; i < h.line.length; i++) {
    const [ax, ay] = h.line[i - 1], [bx, by] = h.line[i], l = (bx - ax) ** 2 + (by - ay) ** 2, m = l ? Math.max(0, Math.min(1, ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / l)) : 0, q = Math.hypot(x - ax - m * (bx - ax), y - ay - m * (by - ay));
    if (q < d) { d = q; best = h.a; }
  }
  return best;
}
space.addEventListener('pointerdown', e => { cam.drag = {x: e.clientX, y: e.clientY, moved: 0}; space.setPointerCapture(e.pointerId); space.classList.add('drag'); });
space.addEventListener('pointermove', e => {
  if (cam.drag) { const dx = e.clientX - cam.drag.x, dy = e.clientY - cam.drag.y; cam.drag.moved += Math.abs(dx) + Math.abs(dy); cam.yaw -= dx * .007; cam.pitch = Math.max(-.2, Math.min(1.5, cam.pitch + dy * .006)); cam.drag.x = e.clientX; cam.drag.y = e.clientY; tip(); wake(); return; }
  const a = near(e); space.style.cursor = a ? 'pointer' : ''; if (!a) return tip();
  const b = a.t.best; tip(e, [b.name, `${num(a.t.f_median_mhz, 4)} MHz, ${utc(a.t.t_start_unix)} UTC`, `${num(b.rms_hz, 0)} Hz error, up to ${num(b.max_el, 0)}° high`, a.firm ? `Chance: ${a.t.p.toFixed(3)}` : GRADES[a.t.grade]]);
});
for (const end of ['pointerup', 'pointercancel']) space.addEventListener(end, e => { const d = cam.drag; cam.drag = null; space.classList.remove('drag'); if (end === 'pointerup' && d && d.moved < 5) { const a = near(e); if (a?.firm) select(a.t.best.norad); } });
space.addEventListener('pointerleave', () => tip());
space.addEventListener('wheel', e => { if (!e.ctrlKey && !e.metaKey) return; e.preventDefault(); cam.zoom = Math.max(.6, Math.min(3, cam.zoom * Math.exp(-e.deltaY * .003))); wake(); }, {passive: false});
space.addEventListener('keydown', e => {
  const move = {ArrowLeft: [.12, 0], ArrowRight: [-.12, 0], ArrowUp: [0, .1], ArrowDown: [0, -.1]}[e.key];
  if (move) { cam.yaw += move[0]; cam.pitch = Math.max(-.2, Math.min(1.5, cam.pitch + move[1])); } else if (e.key === '+' || e.key === '=') cam.zoom = Math.min(3, cam.zoom * 1.15); else if (e.key === '-') cam.zoom = Math.max(.6, cam.zoom / 1.15); else if (e.key === 'Home') Object.assign(cam, HOME); else return;
  e.preventDefault(); wake();
});
function controls() {
  const modes = [['sky', 'Sky'], ['sessions', 'By session'], ['frequency', 'By frequency']];
  $('modes').replaceChildren(...modes.map(([id, text]) => el('button', {text, 'aria-pressed': state.mode === id, onclick: () => arrange(id)})),
    el('button', {text: state.spin ? 'Pause' : 'Play', onclick: () => { state.spin = !state.spin; controls(); wake(); }}), el('button', {text: 'Reset view', onclick: () => { Object.assign(cam, HOME); wake(); }}));
  const box = el('input', {type: 'checkbox', onchange: e => { state.extra = e.target.checked; wake(); }}); box.checked = state.extra;
  $('legend').replaceChildren(...BANDS.map(b => { const s = el('span'), i = el('i'); i.style.background = b.color; s.append(i, b.label); return s; }), el('label', {}, box, ' Show unproven traces'));
}

// ------------------------------------------------------------------------------------------------ selected satellite
function model() {
  const s = DATA.satellites.find(x => x.norad === state.norad), c = $('model'); if (!s) return;
  const ctx = c.getContext('2d'); ctx.setTransform(2, 0, 0, 2, 0, 0); SatModel.draw(ctx, SatModel.classify(s.norad, s.name, MODELS), c.width / 2, c.height / 2, clock * .35 + .7, .42, MODELS, true);
}
function select(norad, chosen = true) { state.norad = norad; state.chosen = chosen; pick(); matrix(); forest(); timing(); table(); wake(); }
function pick() {
  const s = DATA.satellites.find(x => x.norad === state.norad); if (!s) { $('pick').hidden = true; return; }
  $('pick-name').textContent = s.name; const heard = s.passes.map(p => p.start_unix), dl = el('dl');
  for (const [k, v] of [['NORAD', s.norad], ['Passes', s.passes.length], ['Sessions', s.sessions], ['Traces', s.traces], ['Highest', num(Math.max(...s.passes.map(p => p.max_el)), 0) + '°'], ['Best error', num(Math.min(...s.passes.map(p => p.rms_hz)), 0) + ' Hz'], ['Carrier offset', sign(s.offset?.mean) + ' ppm'], ['Last heard', utc(Math.max(...heard)).slice(0, 10)]]) dl.append(el('dt', {text: k}), el('dd', {text: v}));
  const nodes = [dl];
  if (embedded) nodes.push(el('button', {text: 'Trace this satellite', onclick: () => { const t = DATA.traces.filter(x => x.grade === 'matched' && x.best.norad === s.norad).sort((a, b) => b.samples - a.samples)[0]; trace(t); }}));
  if (embedded) nodes.push(el('button', {text: 'See it in orbit', style: 'margin-left:6px', onclick: () => parent.postMessage({type: 'soapy-meta-orbit', norad: s.norad}, '*')}));
  $('pick-body').replaceChildren(...nodes, el('div', {class: 'legend', style: 'position:static;margin-top:8px;font-size:12px;max-width:none', text: 'Generic spacecraft shape, not this satellite.'})); model();
}
const trace = t => parent.postMessage({type: 'soapy-meta-trace', session: t.session, trace: t.id, norad: t.best?.norad ?? null}, '*');

// ------------------------------------------------------------------------------------------------ charts
const lookup = norad => DATA.satellites.find(s => s.norad === norad), dim = norad => state.chosen && norad !== state.norad ? .38 : 1;
function matrix() {
  const left = 170, top = 62, row = 26, width = Math.max(820, left + used.length * 66 + 90), col = (width - left - 90) / Math.max(1, used.length), rows = DATA.satellites, height = top + rows.length * row + 8;
  const s = svgEl('svg', {viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': 'Matched traces per satellite and session'});
  used.forEach((name, i) => { const [day, time] = shortSession(name).split(' '); s.append(svgEl('text', {x: left + (i + .5) * col, y: 24, 'text-anchor': 'middle', class: 'v'}, day), svgEl('text', {x: left + (i + .5) * col, y: 40, 'text-anchor': 'middle'}, time || '')); });
  s.append(svgEl('text', {x: width - 12, y: 40, 'text-anchor': 'end'}, 'Passes'));
  rows.forEach((sat, r) => {
    const y = top + r * row, g = svgEl('g'), band = bandOf(sat.passes[0].listed_hz / 1e6);
    g.append(svgEl('rect', {x: 0, y: y - row / 2 + 4, width, height: row, fill: sat.norad === state.norad ? css('--accent') : 'transparent', 'fill-opacity': .12}), svgEl('text', {x: 6, y: y + 8, class: 'v'}, sat.name.slice(0, 24)), svgEl('line', {x1: left, x2: width - 80, y1: y + 4, y2: y + 4, stroke: css('--grid')}), svgEl('text', {x: width - 12, y: y + 8, 'text-anchor': 'end', class: 'v'}, sat.passes.length));
    used.forEach((name, i) => { const mine = sat.passes.filter(p => p.session === name), n = mine.reduce((a, p) => a + p.traces.length, 0); if (!n) return; g.append(svgEl('circle', {cx: left + (i + .5) * col, cy: y + 4, r: 4 + 2.6 * Math.sqrt(n), fill: css(band.v), stroke: css('--card'), 'stroke-width': 2})); });
    hover(g, [sat.name, `${plural(sat.passes.length, 'pass', 'passes')} in ${plural(sat.sessions, 'session')}`, `${plural(sat.traces, 'matched trace')}`], sat.norad); s.append(g);
  });
  $('matrix').replaceChildren(s);
}
const ticks = (a, b, n = 7) => { const raw = (b - a) / n, p = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 5, 10].map(m => m * p).find(v => v >= raw), out = []; for (let v = Math.ceil(a / step) * step; v <= b + 1e-9; v += step) out.push(+v.toFixed(6)); return out; };
function forest() {
  const rows = DATA.lines, all = rows.flatMap(l => l.passes.map(p => p.offset_ppm)).concat(0), lo = Math.floor(Math.min(...all)) - 1, hi = Math.ceil(Math.max(...all)) + 1;
  const width = 1100, left = 260, right = 130, top = 30, row = 25, height = top + rows.length * row + 74, x = v => left + (v - lo) / (hi - lo) * (width - left - right), bottom = top + rows.length * row;
  const s = svgEl('svg', {viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': 'Carrier offset per downlink in parts per million'}), c = DATA.clock;
  if (c?.low != null) s.append(svgEl('rect', {x: x(Math.max(lo, c.low)), y: top - 6, width: x(Math.min(hi, c.high)) - x(Math.max(lo, c.low)), height: bottom - top + 40, fill: css('--accent'), 'fill-opacity': .1}));
  for (const t of ticks(lo, hi, 9)) s.append(svgEl('line', {x1: x(t), x2: x(t), y1: top - 6, y2: bottom + 34, stroke: t === 0 ? css('--sub') : css('--grid')}), svgEl('text', {x: x(t), y: bottom + 52, 'text-anchor': 'middle'}, t));
  s.append(svgEl('text', {x: x((lo + hi) / 2), y: height - 4, 'text-anchor': 'middle'}, 'ppm above the listed frequency'), svgEl('text', {x: width - 6, y: 14, 'text-anchor': 'end'}, 'Mean, ppm'));
  rows.forEach((l, r) => {
    const y = top + r * row + 8, g = svgEl('g', {opacity: dim(l.norad)}), color = css(bandOf(l.listed_hz / 1e6).v), v = l.passes.map(p => p.offset_ppm);
    g.append(svgEl('rect', {x: 0, y: y - 12, width, height: row, fill: 'transparent'}), svgEl('text', {x: 6, y: y + 4, class: 'v'}, l.name.slice(0, 22)), svgEl('text', {x: left - 14, y: y + 4, 'text-anchor': 'end'}, (l.listed_hz / 1e6).toFixed(3)));
    if (v.length > 1) g.append(svgEl('line', {x1: x(Math.min(...v)), x2: x(Math.max(...v)), y1: y, y2: y, stroke: color, 'stroke-width': 2}));
    for (const p of l.passes) { const e = 1.96 * p.offset_sigma_ppm; if (e * (width - left - right) / (hi - lo) > 6) g.append(svgEl('line', {x1: x(Math.max(lo, p.offset_ppm - e)), x2: x(Math.min(hi, p.offset_ppm + e)), y1: y, y2: y, stroke: color, 'stroke-opacity': .5, 'stroke-width': 1.5})); g.append(svgEl('circle', {cx: x(p.offset_ppm), cy: y, r: 5, fill: color, stroke: css('--card'), 'stroke-width': 1.5})); }
    g.append(svgEl('text', {x: width - 6, y: y + 4, 'text-anchor': 'end', class: 'v'}, sign(l.offset?.mean)));
    hover(g, [`${l.name}, ${(l.listed_hz / 1e6).toFixed(4)} MHz`, ...l.passes.map(p => `${utc(p.start_unix)}: ${sign(p.offset_ppm)} ppm`)], l.norad); s.append(g);
  });
  if (c) { const y = bottom + 20, a = c.low ?? c.mean, b = c.high ?? c.mean; s.append(svgEl('path', {d: `M${x(Math.max(lo, a))} ${y}L${x(c.mean)} ${y - 8}L${x(Math.min(hi, b))} ${y}L${x(c.mean)} ${y + 8}Z`, fill: css('--accent')}), svgEl('text', {x: 6, y: y + 4, class: 'v'}, 'All satellites, equal weight'), svgEl('text', {x: width - 6, y: y + 4, 'text-anchor': 'end', class: 'v'}, sign(c.mean))); }
  $('forest').replaceChildren(s);
}
function chance() {
  const rows = DATA.traces.filter(t => t.controls).sort((a, b) => a.p - b.p), width = 560, height = 330, left = 58, top = 14, bottom = 44, floor = 5e-4;
  const x = i => left + (i + .5) / rows.length * (width - left - 12), y = p => top + (Math.log10(1) - Math.log10(Math.max(floor, p))) / -Math.log10(floor) * (height - top - bottom);
  const s = svgEl('svg', {viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': 'Probability of a chance match for each tested trace'});
  for (const p of [1, .1, .01, .001]) s.append(svgEl('line', {x1: left, x2: width - 12, y1: y(p), y2: y(p), stroke: css('--grid')}), svgEl('text', {x: left - 8, y: y(p) + 4, 'text-anchor': 'end'}, p));
  const all = DATA.traces.length; s.append(svgEl('path', {d: rows.map((_, i) => `${i ? 'L' : 'M'}${x(i)} ${y(DATA.method.false_discovery_rate * (i + 1) / all)}`).join(''), fill: 'none', stroke: css('--sub'), 'stroke-dasharray': '5 4'}));
  rows.forEach((t, i) => { const c = svgEl('circle', {cx: x(i), cy: y(t.p), r: 5, fill: t.grade === 'matched' ? css(bandOf(t.f_median_mhz).v) : css('--card'), stroke: t.grade === 'matched' ? css('--card') : css('--off'), 'stroke-width': t.grade === 'matched' ? 1.5 : 2}); hover(c, [t.best.name, `${num(t.f_median_mhz, 4)} MHz, ${shortSession(t.session)}`, `${t.controls_as_good} of ${t.controls} wrong times fit as well`, GRADES[t.grade]], t.grade === 'matched' ? t.best.norad : null); s.append(c); });
  s.append(svgEl('text', {x: (left + width) / 2, y: height - 8, 'text-anchor': 'middle'}, 'Tested traces, best first'), svgEl('text', {x: 14, y: (top + height - bottom) / 2, transform: `rotate(-90 14 ${(top + height - bottom) / 2})`, 'text-anchor': 'middle'}, 'Probability of chance')); $('chance').replaceChildren(s);
}
function timing() {
  const rows = DATA.satellites.flatMap(s => s.passes.filter(p => p.timing).map(p => ({s, p}))), box = $('timing'); if (!rows.length) { box.replaceChildren(el('p', {class: 'sub', text: 'No pass was curved enough to separate a timing offset from the carrier.'})); return; }
  const width = 560, height = 330, left = 58, top = 14, bottom = 44, ages = rows.map(r => Math.abs(r.p.element_age_days)), xm = Math.max(1, ...ages) * 1.06, reach = Math.min(12, Math.max(2, ...rows.map(r => Math.abs(r.p.timing.offset_s) + 1.96 * r.p.timing.sigma_s)));
  const x = v => left + v / xm * (width - left - 12), y = v => top + (reach - Math.max(-reach, Math.min(reach, v))) / (2 * reach) * (height - top - bottom), s = svgEl('svg', {viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': 'Timing offset of each pass against element age'}), c = DATA.timing;
  if (c?.low != null) s.append(svgEl('rect', {x: left, width: width - left - 12, y: y(c.high), height: y(c.low) - y(c.high), fill: css('--accent'), 'fill-opacity': .12}));
  for (const t of ticks(-reach, reach, 6)) s.append(svgEl('line', {x1: left, x2: width - 12, y1: y(t), y2: y(t), stroke: t === 0 ? css('--sub') : css('--grid')}), svgEl('text', {x: left - 8, y: y(t) + 4, 'text-anchor': 'end'}, t));
  for (const t of ticks(0, xm, 5)) s.append(svgEl('text', {x: x(t), y: height - bottom + 18, 'text-anchor': 'middle'}, t));
  for (const {s: sat, p} of rows) { const g = svgEl('g', {opacity: dim(sat.norad)}), X = x(Math.abs(p.element_age_days)), e = 1.96 * p.timing.sigma_s, color = css(bandOf(p.listed_hz / 1e6).v); g.append(svgEl('line', {x1: X, x2: X, y1: y(p.timing.offset_s - e), y2: y(p.timing.offset_s + e), stroke: color, 'stroke-width': 1.5, 'stroke-opacity': .6}), svgEl('circle', {cx: X, cy: y(p.timing.offset_s), r: 5, fill: color, stroke: css('--card'), 'stroke-width': 1.5})); hover(g, [sat.name, `${sign(p.timing.offset_s, 1)} s, ± ${num(e)} s`, `Elements ${num(Math.abs(p.element_age_days))} days old`], sat.norad); s.append(g); }
  s.append(svgEl('text', {x: (left + width) / 2, y: height - 8, 'text-anchor': 'middle'}, 'Age of the elements, days'), svgEl('text', {x: 14, y: (top + height - bottom) / 2, transform: `rotate(-90 14 ${(top + height - bottom) / 2})`, 'text-anchor': 'middle'}, 'Seconds late')); box.replaceChildren(s);
}
function table() {
  const need = state.find.trim().toLowerCase(), rows = DATA.traces.filter(t => (state.grade === 'all' || t.grade === state.grade) && (!need || `${t.best?.name || ''} ${t.best?.norad || ''} ${t.session} ${t.f_median_mhz} ${t.report_name || ''}`.toLowerCase().includes(need)));
  $('filters').replaceChildren(...[['all', 'All'], ...Object.entries(GRADES)].map(([id, text]) => { const n = id === 'all' ? DATA.traces.length : DATA.traces.filter(t => t.grade === id).length; const b = el('button', {text: `${text} ${n}`, 'aria-pressed': state.grade === id, onclick: () => { state.grade = id; table(); }}); b.style.marginRight = '6px'; return b; }));
  $('count').textContent = plural(rows.length, 'trace'); const head = el('tr'); for (const [t, n] of [['Start, UTC'], ['MHz', 1], ['Length', 1], ['Best orbit'], ['Error', 1], ['Chance', 1], ['Verdict'], ['Report said'], ...(embedded ? [['']] : [])]) head.append(el('th', {text: t, class: n ? 'n' : null}));
  const body = rows.slice(0, 250).map(t => { const b = t.best, r = el('tr', {class: b && b.norad === state.norad && t.grade === 'matched' ? 'sel' : null}), who = el('td', {text: b ? b.name : '—'}); if (b) who.append(el('small', {text: `NORAD ${b.norad}, ${sign(b.offset_ppm, 1)} ppm`}));
    r.append(el('td', {text: utc(t.t_start_unix)}), el('td', {class: 'n', text: num(t.f_median_mhz, 4)}), el('td', {class: 'n', text: num(t.span_s, 0) + ' s'}), who, el('td', {class: 'n', text: b ? num(b.rms_hz, 0) + ' Hz' : '—'}), el('td', {class: 'n', text: b ? t.p.toFixed(3) : '—'}), el('td', {text: t.grade === 'untested' && t.reason ? t.reason[0].toUpperCase() + t.reason.slice(1) : GRADES[t.grade]}), el('td', {text: t.report_name ? t.report_name + (t.agrees ? '' : ' (differs)') : '—'}));
    if (embedded) r.append(el('td', {}, el('button', {text: 'Trace', title: 'Open this trace in Satellite traceback', onclick: () => trace(t)}))); return r; });
  $('traces').replaceChildren(el('thead', {}, head), el('tbody', {}, ...body)); if (rows.length > 250) $('count').textContent += ', first 250 shown'; size();
}
function words() {
  const t = DATA.totals, c = DATA.clock, g = DATA.stability, m = DATA.timing, v = DATA.coverage;
  $('lead').textContent = `${plural(t.satellites, 'satellite')} matched over ${plural(t.passes, 'pass', 'passes')} in ${used.length} of ${plural(t.sessions, 'session')}`;
  $('lead-more').textContent = `${plural(t.matched, 'trace')} of ${t.traces.toLocaleString('en')} fit an orbit far better than ${t.controls.toLocaleString('en')} control fits at wrong times did. At this threshold, about ${Math.max(1, Math.round(t.matched * DATA.method.false_discovery_rate))} of them may still be false.` + (t.named ? ` The session reports had already named ${t.named} of them, and this blind test ${t.disputed ? `disagrees on ${t.disputed}` : 'agrees on every one'}.` : '') + (t.unsupported ? ` ${plural(t.unsupported, 'other name')} in the reports ${t.unsupported === 1 ? 'is' : 'are'} not backed up here.` : '');
  const facts = [['Matched traces', t.matched], ['Returned in another pass', DATA.satellites.filter(s => s.passes.length > 1).length], ['Same downlink repeats within', g ? num(g.sd_ppm, 2) + ' ppm' : '—'], ['Average offset', c ? sign(c.mean) + ' ppm' : '—'], ['Average pass timing', m ? sign(m.mean, 1) + ' s' : '—'], ['Not yet heard, at least', v && v.twice ? Math.round(v.unseen_at_least) : '—']];
  $('facts').replaceChildren(...facts.map(([k, x]) => el('div', {}, el('dt', {text: k}), el('dd', {text: x}))));
  $('offset-text').textContent = (c?.low != null ? `Averaged over satellites the carriers sit ${sign(c.mean)} ppm from their listed frequencies (95% interval ${sign(c.low)} to ${sign(c.high)}, shaded). ` : '') + (c?.low != null ? c.low <= 0 && c.high >= 0 ? 'That is compatible with no receiver error. ' : 'That suggests a receiver error, unless the transmitters share one. ' : '')
    + (g ? `When the same downlink was heard again it differed by ${num(g.sd_ppm, 2)} ppm (${plural(g.lines, 'downlink')}, ${plural(g.passes, 'pass', 'passes')}), so your receiver drifts no more than about that between sessions. Satellites differ from each other by about ${num(c?.tau, 1)} ppm.` : '');
  $('chance-text').textContent = `Each dot is a tested trace. Filled dots below the dashed line are accepted. ${plural(t.untested, 'trace')} had nothing to be tested against.`;
  $('time-text').textContent = m?.low != null ? `On average passes came ${num(Math.abs(m.mean), 1)} s ${m.mean >= 0 ? 'later' : 'earlier'} than predicted (95% interval ${sign(m.low, 1)} to ${sign(m.high, 1)} s). ${m.low <= 0 && m.high >= 0 ? 'The clock and the elements show no common error.' : 'A common shift points to the computer clock.'}` : 'Few passes are curved enough to measure timing.';
  $('limits').replaceChildren(...DATA.limitations.concat(v?.twice ? [`"Not yet heard" is the Chao1 lower bound from ${v.once} satellites heard in one pass and ${v.twice} in two. It assumes similar listening conditions, so treat it as a rough guide.`] : []).map(x => el('li', {text: x}))); $('made').textContent = `Made ${DATA.generated_utc.slice(0, 16).replace('T', ' ')} UTC.` + (DATA.problems?.length ? ` Left out: ${DATA.problems.map(p => `${p.session} (${p.error})`).join('; ')}.` : '');
}
function size() { if (embedded) parent.postMessage({type: 'soapy-meta-height', height: Math.ceil(document.querySelector('main').getBoundingClientRect().height)}, '*'); }
$('find').addEventListener('input', e => { state.find = e.target.value; table(); });
new ResizeObserver(() => { W = space.clientWidth; H = space.clientHeight; wake(); size(); }).observe(space.parentElement);
new ResizeObserver(size).observe(document.querySelector('main'));
new IntersectionObserver(e => { visible = e[0].isIntersecting; if (visible) wake(); }).observe(space);
document.addEventListener('visibilitychange', () => { wake(); size(); });
// a page loaded in a background tab gets no resize notices, so its first (narrow) height would stick
for (const ms of [250, 1000, 3000]) setTimeout(size, ms);
W = space.clientWidth; H = space.clientHeight; words(); controls(); chance(); select(state.norad, false); size();
