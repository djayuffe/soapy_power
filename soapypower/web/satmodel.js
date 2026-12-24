'use strict';
/* Shared spacecraft bus models (satmodel.json). One data source for the console canvases, the GeoQFH Plotly scenes and,
   through soapypower/satellite_model.py, the SVG icons and reports. Generic nominal shapes, never the actual spacecraft. */
(() => {
  const state = {data: null, loading: null};
  const load = () => state.loading || (state.loading = fetch('/satmodel.json', {cache: 'force-cache'})
    .then(r => { if (!r.ok) throw Error('HTTP ' + r.status); return r.json(); }).then(d => { state.data = d; return d; }));
  function classify(norad, name, data = state.data) {
    if (!data) return 'cubesat';
    const text = String(name || '').toUpperCase();
    for (const rule of data.rules) {
      if ((rule.norad || []).includes(Number(norad))) return rule.class;
      if (rule.name && text && new RegExp(rule.name).test(text)) return rule.class;
    }
    return data.default;
  }
  const FACES = [[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3]];
  const NORMALS = [[0, 0, -1], [0, 0, 1], [0, -1, 0], [0, 1, 0], [-1, 0, 0], [1, 0, 0]];
  const norm = v => { const n = Math.hypot(...v) || 1; return v.map(x => x / n); };
  const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  function shade(hex, k) {
    const n = parseInt(hex.slice(1), 16), f = Math.max(0.25, Math.min(1.1, k));
    const c = [n >> 16, (n >> 8) & 255, n & 255].map(v => Math.max(0, Math.min(255, Math.round(v * f))));
    return '#' + c.map(v => v.toString(16).padStart(2, '0')).join('');
  }
  /* Rotate part vertices into the view basis (columns x,y,z of the body expressed in view space), scale, translate. */
  function boxes(cls, basis, scale, centre, data = state.data) {
    const model = data.classes[cls], k = scale / model.size_m, out = [];
    for (const part of model.parts) {
      const verts = [];
      for (let i = 0; i < 8; i++) {
        const l = [part.c[0] + (i & 1 ? 1 : -1) * part.s[0] / 2, part.c[1] + (i & 2 ? 1 : -1) * part.s[1] / 2, part.c[2] + (i & 4 ? 1 : -1) * part.s[2] / 2];
        verts.push([0, 1, 2].map(a => centre[a] + k * (basis[0][a] * l[0] + basis[1][a] * l[1] + basis[2][a] * l[2])));
      }
      out.push({material: part.m, verts, normals: NORMALS.map(n => [0, 1, 2].map(a => basis[0][a] * n[0] + basis[1][a] * n[1] + basis[2][a] * n[2]))});
    }
    return out;
  }
  /* Body z toward zenith (away from Earth), x along the ground track tangent, nadir-pointing. */
  function attitude(radial, tangentHint = [0, 0, 1]) {
    const z = norm(radial);
    let x = cross(tangentHint, z);
    if (Math.hypot(...x) < 1e-6) x = cross([1, 0, 0], z);
    x = norm(x);
    const y = cross(z, x);
    return [x, y, z];
  }
  /* Plotly mesh3d trace of the model at `centre` in view units; `size` is the length of the model's reference dimension. */
  function mesh3d(cls, {radial = [0, 0, 1], centre = [0, 0, 0], size = 0.1, name = 'Satellite model', data = state.data} = {}) {
    const parts = boxes(cls, attitude(radial), size, centre, data), colors = data.materials;
    const x = [], y = [], z = [], i = [], j = [], k = [], face = [];
    for (const part of parts) {
      const base = x.length;
      for (const v of part.verts) { x.push(v[0]); y.push(v[1]); z.push(v[2]); }
      FACES.forEach((f, n) => {
        const light = 0.62 + 0.38 * Math.max(0, part.normals[n][0] * 0.3 + part.normals[n][1] * -0.5 + part.normals[n][2] * 0.8);
        const col = shade(colors[part.material] || '#b9c3ce', light);
        i.push(base + f[0], base + f[0]); j.push(base + f[1], base + f[2]); k.push(base + f[2], base + f[3]); face.push(col, col);
      });
    }
    return {type: 'mesh3d', name, x, y, z, i, j, k, facecolor: face, flatshading: true, hoverinfo: 'name', showlegend: false,
      lighting: {ambient: 0.9, diffuse: 0.3, specular: 0.05}};
  }
  /* Orthographic painter's-algorithm render into a 2D canvas context; yaw/pitch in radians. View axes: x right, y into the
     screen, z up; the body's z (zenith) axis is drawn up. Shared geometry with satellite_model.py (SVG). */
  const LIGHT = norm([0.4, -0.5, 0.75]);
  function viewBasis(yaw, pitch) {
    const cy = Math.cos(yaw), sy = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
    const tilt = v => [v[0], v[1] * cp - v[2] * sp, v[1] * sp + v[2] * cp];
    return [tilt([cy, sy, 0]), tilt([-sy, cy, 0]), tilt([0, 0, 1])];
  }
  function polygons(cls, yaw, pitch, data = state.data) {
    const parts = boxes(cls, viewBasis(yaw, pitch), data.classes[cls].size_m, [0, 0, 0], data), polys = [];
    let extent = 1e-6;
    for (const part of parts) {
      for (const v of part.verts) extent = Math.max(extent, Math.abs(v[0]), Math.abs(v[2]));
      FACES.forEach((f, n) => {
        const nv = part.normals[n];
        if (nv[1] > 0) return; // faces turned away from the viewer
        const pts = f.map(v => part.verts[v]);
        polys.push({pts, depth: pts.reduce((t, p) => t + p[1], 0) / 4, light: 0.45 + 0.55 * Math.max(0, nv[0] * LIGHT[0] + nv[1] * LIGHT[1] + nv[2] * LIGHT[2]), material: part.material});
      });
    }
    polys.sort((p, q) => q.depth - p.depth);
    return {polys, extent};
  }
  /* One face: shaded metal with a soft highlight toward the light; solar panels get their cell grid. `size` is the drawn
     half-extent in pixels, so small stamps stay plain. */
  const DETAIL_PX = 26;
  function face(ctx, p, at, colour, size) {
    const q = p.pts.map(at);
    ctx.beginPath(); q.forEach((v, n) => n ? ctx.lineTo(v[0], v[1]) : ctx.moveTo(v[0], v[1])); ctx.closePath();
    const fill = shade(colour, p.light);
    if (size < DETAIL_PX || !ctx.createLinearGradient) { ctx.fillStyle = fill; ctx.fill(); ctx.stroke(); return; }
    const far = q.reduce((a, b) => b[0] - b[1] > a[0] - a[1] ? b : a), low = q.reduce((a, b) => b[0] - b[1] < a[0] - a[1] ? b : a);
    const g = ctx.createLinearGradient(low[0], low[1], far[0], far[1] + 0.01);
    g.addColorStop(0, shade(colour, p.light * 0.82)); g.addColorStop(0.62, fill); g.addColorStop(1, shade(colour, Math.min(1.1, p.light * 1.3)));
    ctx.fillStyle = g; ctx.fill();
    const a = Math.hypot(q[1][0] - q[0][0], q[1][1] - q[0][1]), b = Math.hypot(q[3][0] - q[0][0], q[3][1] - q[0][1]);
    if (p.material === 'panel' && Math.min(a, b) > 7) {
      const line = (u0, v0, u1, v1) => { const m = (u, v) => [0, 1].map(i => (q[0][i] * (1 - u) + q[1][i] * u) * (1 - v) + (q[3][i] * (1 - u) + q[2][i] * u) * v); ctx.moveTo(...m(u0, v0)); ctx.lineTo(...m(u1, v1)); };
      const save = [ctx.strokeStyle, ctx.lineWidth], na = Math.min(8, Math.max(2, Math.round(a / 9))), nb = Math.min(12, Math.max(2, Math.round(b / 9)));
      ctx.beginPath(); for (let i = 1; i < na; i++) line(i / na, 0, i / na, 1); for (let i = 1; i < nb; i++) line(0, i / nb, 1, i / nb);
      ctx.strokeStyle = 'rgba(190,215,245,.3)'; ctx.lineWidth = 0.6; ctx.stroke(); [ctx.strokeStyle, ctx.lineWidth] = save;
      ctx.beginPath(); q.forEach((v, n) => n ? ctx.lineTo(v[0], v[1]) : ctx.moveTo(v[0], v[1])); ctx.closePath();
    }
    ctx.stroke();
  }
  /* Space behind the large view: stars and the lit limb of the Earth below the spacecraft. */
  function backdrop(ctx, width, height) {
    if (!ctx.createRadialGradient) return;
    ctx.fillStyle = '#070d16'; ctx.fillRect(0, 0, width, height); let seed = 11;
    const next = () => (seed = seed * 16807 % 2147483647) / 2147483647;
    for (let i = 0; i < 70; i++) { ctx.fillStyle = `rgba(220,235,250,${(0.2 + next() * 0.6).toFixed(2)})`; const s = 0.6 + next(); ctx.fillRect(next() * width, next() * height, s, s); }
    const r = width * 1.7, y = height * 0.86 + r, g = ctx.createRadialGradient(width * 0.55, y, r * 0.97, width * 0.55, y, r * 1.045);
    g.addColorStop(0, '#14406a'); g.addColorStop(0.4, '#2f7fb8'); g.addColorStop(0.46, 'rgba(120,200,255,.55)'); g.addColorStop(1, 'rgba(60,140,220,0)');
    ctx.fillStyle = g; ctx.beginPath(); ctx.arc(width * 0.55, y, r * 1.045, 0, 7); ctx.fill();
  }
  function draw(ctx, cls, width, height, yaw = 0.7, pitch = 0.45, data = state.data, space = false) {
    ctx.clearRect(0, 0, width, height);
    if (space && data && globalThis.Gpu3D && ctx.getTransform) {   // lit on the GPU when there is one
      const scale = Math.min(3, Math.abs(ctx.getTransform().a) || 1), image = Gpu3D.spacecraft(cls, data, Math.round(width * scale), Math.round(height * scale), yaw, pitch);
      if (image) { ctx.drawImage(image, 0, 0, width, height); return data.classes[cls].label; }
    }
    if (space) backdrop(ctx, width, height);
    if (!data) return '';
    const {polys, extent} = polygons(cls, yaw, pitch, data), s = Math.min(width, height) * 0.46 / extent;
    ctx.lineWidth = 0.6; ctx.strokeStyle = 'rgba(10,18,29,.55)';
    const at = v => [width / 2 + v[0] * s, height / 2 - v[2] * s];
    for (const p of polys) face(ctx, p, at, data.materials[p.material] || '#b9c3ce', extent * s);
    return data.classes[cls].label;
  }
  /* Draw the model centred at (x, y) so that its largest half-extent spans `size` pixels. */
  function stamp(ctx, cls, x, y, size, yaw = 0.7, pitch = 0.35, data = state.data) {
    if (!data || !data.classes[cls]) return false;
    const {polys, extent} = polygons(cls, yaw, pitch, data), s = size / extent;
    ctx.save(); ctx.lineWidth = 0.5; ctx.strokeStyle = 'rgba(10,18,29,.7)';
    for (const p of polys) {
      ctx.beginPath();
      p.pts.forEach((v, n) => { const X = x + v[0] * s, Y = y - v[2] * s; if (n) ctx.lineTo(X, Y); else ctx.moveTo(X, Y); });
      ctx.closePath(); ctx.fillStyle = shade(data.materials[p.material] || '#b9c3ce', p.light); ctx.fill(); ctx.stroke();
    }
    ctx.restore();
    return true;
  }
  globalThis.SatModel = {load, classify, mesh3d, draw, stamp, polygons, viewBasis, boxes, attitude, get data() { return state.data; }, scope: () => state.data?.scope || ''};
})();
