'use strict';
/* soapy_power bridge for GeoQFH.
   The standalone V18 app fetched CelesTrak, SatNOGS, Kartverket WCS and the address register from the
   browser. Inside soapy_power every source is served by the receiver host instead, so this page runs
   under connect-src 'self' and works offline once the host caches are filled:
     elements + downlinks  GET  /api/geoqfh/catalog       (sessions/satdb, SatNOGS cache)
     terrain rasters       GET  /api/geoqfh/terrain/<i>   (sessions/terrain, Kartverket GeoTIFF)
     observer + mask       GET  /api/horizon              (sessions/qth.json; the mask used by predictions)
     publish / recompute   POST /api/horizon
     observer position     POST /api/satellites/observer
   Optional address lookup (Kartverket) and explicit map-context downloads (Overpass) leave the host.
   GET /api/geoqfh/map reads cached map context; POST starts a bounded host-side download. */
const Soapy = {
  token: document.querySelector('meta[name="csrf-token"]')?.content || '',
  state: null,
  mask: null,
  online: false,
  error: '',
  handlers: [],
  on(f) { this.handlers.push(f); },
  emit() { for (const f of this.handlers) { try { f(this); } catch (e) { console.error('soapy', e); } } },
  async get(path, { binary = false, timeout = 30000 } = {}) {
    const r = await fetch(path, { cache: 'no-store', signal: AbortSignal.timeout(timeout) });
    if (binary) {
      if (!r.ok) { let m = 'HTTP ' + r.status; try { m = (await r.json()).error || m; } catch { } throw Error(m); }
      return r.arrayBuffer();
    }
    let body; try { body = await r.json(); } catch { throw Error('Invalid response from soapy_power (HTTP ' + r.status + ')'); }
    if (!r.ok) throw Error(body.error || 'HTTP ' + r.status);
    return body;
  },
  async post(path, data, retry = true) {
    const id = crypto.randomUUID().replaceAll('-', '');
    const r = await fetch(path, {
      method: 'POST', cache: 'no-store', signal: AbortSignal.timeout(20000),
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': this.token, 'X-Request-ID': id }, body: JSON.stringify(data)
    });
    if (r.status === 403 && retry) {
      /* the GUI restarted with a new token: read it from a fresh copy of this page and retry once */
      const html = await (await fetch('/geoqfh/', { cache: 'no-store' })).text();
      const next = new DOMParser().parseFromString(html, 'text/html').querySelector('meta[name="csrf-token"]')?.content;
      if (next && next !== this.token) { this.token = next; return this.post(path, data, false); }
    }
    let body; try { body = await r.json(); } catch { throw Error('Invalid response from soapy_power (HTTP ' + r.status + ')'); }
    if (!r.ok) throw Error(body.error || 'HTTP ' + r.status);
    return body;
  },
  async refresh() {
    try {
      this.state = await this.get('/api/horizon');
      this.online = true; this.error = '';
    } catch (e) { this.online = false; this.error = e.message; this.emit(); throw e; }
    this.mask = this.state.mask?.state === 'active' && Array.isArray(this.state.mask.el_deg) && this.state.mask.el_deg.length === 360 ? this.state.mask : null;
    this.emit();
    return this.state;
  },
  get job() { return this.state?.job || {}; },
  get busy() { return ['running', 'starting'].includes(this.job.state); },
  get observer() { const o = this.state?.observer; return o && Number.isFinite(o.lat_deg) && Number.isFinite(o.lon_deg) ? o : null; },
  get terrain() { return this.state?.terrain || { cached: false }; },
  catalog(scope, lo, hi) {
    const q = new URLSearchParams({ scope }); if (scope === 'band') { q.set('lo_mhz', lo); q.set('hi_mhz', hi); }
    return this.get('/api/geoqfh/catalog?' + q, { timeout: 60000 });
  },
  raster(i) { return this.get('/api/geoqfh/terrain/' + i, { binary: true, timeout: 120000 }); },
  geocode(q) { return this.get('/api/geoqfh/geocode?q=' + encodeURIComponent(q), { timeout: 20000 }); },
  async saveObserver(o) {
    const r = await this.post('/api/satellites/observer', { lat_deg: o.lat_deg, lon_deg: o.lon_deg, alt_m: o.alt_m, min_elevation_deg: o.min_elevation_deg });
    await this.refresh(); return r;
  },
  async publish(payload) { const r = await this.post('/api/horizon', payload); await this.refresh(); return r; },
  async satnogsRefresh() { return this.post('/api/satellites/refresh', {}); },
  /* poll the host's terrain job until it leaves running/starting; onStep receives the job text */
  async waitJob(onStep = () => { }, maxMs = 900000) {
    const end = Date.now() + maxMs;
    for (;;) {
      await this.refresh();
      const j = this.job; onStep(j.step || j.state || '');
      if (!['running', 'starting'].includes(j.state)) return j;
      if (Date.now() > end) throw Error('Terrain job still running on the receiver host; check again later');
      await new Promise(r => setTimeout(r, 2000));
    }
  },
  /* effective mask in degrees as soapy_power applies it: max(minimum elevation, published profile) */
  maskDeg(azDeg) {
    const floor = this.state?.mask?.min_elevation_deg ?? 0, p = this.mask?.el_deg;
    if (!p) return floor;
    const u = ((azDeg % 360) + 360) % 360, i = Math.floor(u) % 360, f = u - Math.floor(u);
    return Math.max(floor, p[i] + (p[(i + 1) % 360] - p[i]) * f);
  }
};
