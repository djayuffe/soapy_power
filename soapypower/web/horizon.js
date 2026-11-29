'use strict';
/* Observer elevation mask panel: state, profile and terrain jobs (POST /api/horizon). */
const horizonUI = {data: null, timer: null, busy: false, signature: ''};

function horizonText(data) {
  const mask = data?.mask, job = data?.job || {}, terrain = data?.terrain || {};
  if (!data) return 'Mask state unavailable';
  if (!data.observer) return 'Save an observer position first.';
  let text = !mask || mask.state === 'none' ? `No horizon profile: a flat ${format(mask?.min_elevation_deg ?? 0, 1)}° minimum elevation applies.`
    : mask.state === 'stale' ? `The stored ${mask.source} profile was computed ${format(mask.offset_m, 0)} m from the current observer and is not applied; recompute it.`
    : mask.state === 'invalid' ? `Stored profile rejected: ${mask.error}`
    : `${mask.label} · max ${format(mask.summary.max_el_deg, 1)}° at ${mask.summary.max_az_deg}° · mean ${format(mask.summary.mean_el_deg, 1)}° · open sky ${format(100 * mask.summary.open_sky_fraction, 0)}%`
      + (finite(mask.verified_fraction) ? ` · ${format(100 * mask.verified_fraction, 0)}% of azimuths fully terrain-sampled` : '')
      + ` · floor ${format(mask.min_elevation_deg, 1)}° · ${mask.generated_utc ? stamp(mask.generated_utc) : ''}`;
  if (['running', 'starting'].includes(job.state)) text += ` · Host job: ${job.step || job.state}`;
  else if (job.state === 'failed' || job.state === 'interrupted') text += ` · Last terrain job ${job.state}: ${job.error || ''}`;
  if (terrain.cached && !terrain.current) text += ' · Cached terrain belongs to another position.';
  if ((terrain.errors || []).length) text += ` · Missing layers: ${terrain.errors.join('; ')}`;
  return text;
}

function drawHorizonProfile(data) {
  const canvas = $('horizon-profile'); if (!canvas || !canvas.getContext) return;
  const box = canvas.getBoundingClientRect(), ratio = window.devicePixelRatio || 1;
  if (box.width < 10) return;
  canvas.width = Math.round(box.width * ratio); canvas.height = Math.round(box.height * ratio);
  const c = canvas.getContext('2d'); c.setTransform(ratio, 0, 0, ratio, 0, 0);
  const w = box.width, h = box.height, left = 34, right = w - 8, top = 8, bottom = h - 20;
  c.fillStyle = '#121a23'; c.fillRect(0, 0, w, h);
  const mask = data?.mask, floor = mask?.min_elevation_deg ?? 0;
  const profile = mask?.state === 'active' && Array.isArray(mask.el_deg) && mask.el_deg.length === 360 ? mask.el_deg : null;
  const at = az => horizonMaskAt(profile ? mask : null, floor, az);
  let peak = floor; for (let az = 0; az < 360; az++) peak = Math.max(peak, at(az));
  const ceiling = Math.min(90, Math.max(10, Math.ceil((peak + 3) / 5) * 5));
  const x = az => left + az / 360 * (right - left), y = el => bottom - Math.max(0, Math.min(ceiling, el)) / ceiling * (bottom - top);
  c.font = '10px ui-monospace,monospace'; c.strokeStyle = '#344251'; c.fillStyle = '#96a9bc'; c.lineWidth = .7;
  for (let el = 0; el <= ceiling; el += ceiling > 30 ? 15 : 5) { c.beginPath(); c.moveTo(left, y(el)); c.lineTo(right, y(el)); c.stroke(); c.textAlign = 'right'; c.fillText(`${el}°`, left - 4, y(el) + 3); }
  [['N', 0], ['E', 90], ['S', 180], ['W', 270], ['N', 360]].forEach(([name, az]) => { c.textAlign = 'center'; c.fillText(name, x(az), h - 6); c.beginPath(); c.moveTo(x(az), top); c.lineTo(x(az), bottom); c.stroke(); });
  c.beginPath(); c.moveTo(x(0), y(0));
  for (let az = 0; az <= 360; az += 1) c.lineTo(x(az), y(at(az % 360)));
  c.lineTo(x(360), y(0)); c.closePath(); c.fillStyle = 'rgba(186,147,85,.35)'; c.fill();
  c.beginPath(); for (let az = 0; az <= 360; az += 1) { const p = [x(az), y(at(az % 360))]; if (az) c.lineTo(...p); else c.moveTo(...p); }
  c.strokeStyle = '#ba9355'; c.lineWidth = 1.4; c.setLineDash(profile ? [] : [5, 4]); c.stroke(); c.setLineDash([]);
  if (profile && Array.isArray(mask.cover)) {
    // Azimuths with incomplete terrain samples: marked along the base, never shown as verified clear.
    c.fillStyle = '#d4706c';
    mask.cover.forEach((value, az) => { if (value < .98) c.fillRect(x(az), bottom - 3, Math.max(1, (right - left) / 360), 3); });
  }
}

function renderHorizon() {
  const data = horizonUI.data, job = data?.job || {}, running = ['running', 'starting'].includes(job.state);
  const text = horizonText(data); put('horizon-state', text);
  $('horizon-state').className = data?.mask?.state === 'stale' || job.state === 'failed' ? 'warning' : '';
  const badge = data?.mask?.state === 'active' ? (data.mask.source === 'terrain' ? 'TERRAIN' : data.mask.source.toUpperCase()) : data?.mask?.state === 'stale' ? 'STALE' : 'FLAT';
  put('horizon-badge', running ? 'WORKING' : badge);
  for (const id of ['horizon-refresh', 'horizon-apply', 'horizon-clear']) $(id).disabled = running || horizonUI.busy || !data?.observer;
  $('horizon-apply').disabled ||= !(data?.terrain?.cached && data.terrain.current);
  $('horizon-clear').disabled ||= !data?.mask || data.mask.state === 'none';
  const form = $('horizon-form'), params = data?.mask?.params;
  if (params && document.activeElement?.form !== form) {
    for (const key of ['agl_m', 'dom_exclude_m', 'refraction_k']) if (finite(params[key])) form.elements.namedItem(key).value = String(params[key]);
  }
  drawHorizonProfile(data);
}

async function pollHorizon() {
  clearTimeout(horizonUI.timer);
  try {
    horizonUI.data = await request('/api/horizon');
    const signature = JSON.stringify([horizonUI.data.mask?.generated_utc, horizonUI.data.mask?.state, horizonUI.data.job?.state]);
    if (horizonUI.signature && signature !== horizonUI.signature && typeof pollSatellites === 'function') pollSatellites();
    horizonUI.signature = signature;
  } catch (error) { horizonUI.data = horizonUI.data || null; put('horizon-state', `Mask state unavailable: ${error.message}`); }
  renderHorizon();
  const running = ['running', 'starting'].includes(horizonUI.data?.job?.state);
  horizonUI.timer = setTimeout(pollHorizon, running ? 2000 : $('horizon-panel').open ? 15000 : 60000);
}

async function horizonAction(payload, message) {
  if (horizonUI.busy) return;
  horizonUI.busy = true; renderHorizon();
  try { await request('/api/horizon', payload); notify(message); }
  catch (error) { notify(`Horizon mask: ${error.message}`); }
  finally { horizonUI.busy = false; pollHorizon(); }
}

function horizonParams() {
  const form = $('horizon-form'), out = {};
  for (const key of ['agl_m', 'dom_exclude_m', 'refraction_k']) out[key] = Number(form.elements.namedItem(key).value);
  return out;
}

$('horizon-form').addEventListener('submit', event => {
  event.preventDefault();
  if (!event.target.reportValidity()) return;
  horizonAction({action: 'refresh', params: horizonParams()}, 'Terrain download started on this host; the mask is published when it finishes.');
});
$('horizon-apply').addEventListener('click', () => {
  if (!$('horizon-form').reportValidity()) return;
  horizonAction({action: 'apply', params: horizonParams()}, 'Recomputing the horizon from cached terrain.');
});
$('horizon-clear').addEventListener('click', () => {
  if (!confirm('Remove the horizon profile? Predictions then use only the minimum elevation.')) return;
  horizonAction({action: 'clear'}, 'Horizon profile removed.');
});
$('horizon-panel').addEventListener('toggle', () => { if ($('horizon-panel').open) pollHorizon(); });
window.addEventListener('resize', () => drawHorizonProfile(horizonUI.data));
pollHorizon();
