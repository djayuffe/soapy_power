'use strict';
// Raw IQ recordings: plan -> confirm -> queue the recorder, list saved recordings, decode them offline.
(() => {
  if (typeof document === 'undefined') return;
  const el = id => document.getElementById(id);
  if (!el('iq-panel')) return;
  const state = {busy: false, rows: []};
  const say = text => { el('iq-status').textContent = text; };
  const cell = (row, text) => { const td = document.createElement('td'); td.textContent = text; row.append(td); return td; };
  function target() {
    const selected = globalThis.SatelliteRadioUI?.state?.selected;
    const tx = selected?.tx;
    return tx && Number.isFinite(tx.f_hz) ? {norad: selected.norad, tx} : null;
  }
  function sync() { el('iq-record').disabled = state.busy || !target(); }
  function render() {
    const body = el('iq-rows');
    body.replaceChildren();
    if (!state.rows.length) { const r = body.insertRow(); const td = cell(r, 'No recordings yet.'); td.colSpan = 7; return; }
    for (const rec of state.rows) {
      const r = body.insertRow();
      cell(r, rec.id).title = rec.sha256 ? 'SHA-256 ' + rec.sha256 : '';
      cell(r, rec.center_hz ? (rec.center_hz / 1e6).toFixed(4) + ' MHz' : '—');
      cell(r, rec.sample_rate_hz ? (rec.sample_rate_hz / 1e3).toFixed(1) + ' kS/s' : '—');
      cell(r, rec.duration_s ? rec.duration_s.toFixed(1) + ' s' : '—');
      cell(r, rec.norad || '—');
      cell(r, rec.decoded ? String(rec.decoded.packet_count) + (rec.decoded.crc_failed_candidates ? ' (+' + rec.decoded.crc_failed_candidates + ' CRC-failed)' : '') : 'not decoded');
      const actions = r.insertCell();
      const decode = document.createElement('button');
      decode.className = 'small'; decode.textContent = rec.decoded ? 'Decode again' : 'Decode'; decode.disabled = state.busy;
      decode.addEventListener('click', () => decodeRecording(rec, decode));
      actions.append(decode);
      if (rec.report) {
        const link = document.createElement('a');
        link.href = '/artifacts/' + encodeURIComponent(rec.id) + '/iq-report.html'; link.target = '_blank'; link.rel = 'noopener';
        link.textContent = ' Report'; actions.append(link);
      }
    }
  }
  async function refresh() {
    try { const data = await (await fetch('/api/iq/recordings', {cache: 'no-store'})).json(); state.rows = data.recordings || []; render(); }
    catch (error) { say('Could not list recordings: ' + error.message); }
  }
  async function record() {
    const t = target(); if (!t || state.busy) return;
    state.busy = true; sync();
    try {
      const seconds = Number(el('iq-seconds').value);
      const plan = await request('/api/iq/plan', {freq_hz: t.tx.f_hz, baud: Number.isFinite(t.tx.baud) ? t.tx.baud : 9600,
        modulation: /PSK/i.test(t.tx.mode || '') ? 'bpsk' : 'fsk', seconds, norad: t.norad, transmitter_id: t.tx.id || undefined,
        label: t.tx.name || undefined});
      const text = 'Record ' + seconds + ' s of raw IQ at ' + (plan.values.freq / 1e6).toFixed(4) + ' MHz?\n' +
        (plan.output_rate_hz / 1e3).toFixed(1) + ' kS/s, ' + (plan.output_samples * 8 / 1e6).toFixed(1) + ' MB. The receiver is held for the whole recording.';
      if (!confirm(text)) { say('Cancelled; nothing queued.'); return; }
      await request('/api/expert', {command: plan.command, values: plan.values, runtime: plan.runtime, seconds: plan.seconds, anti_spur: false});
      say('Recording queued. It appears below when the job finishes.');
    } catch (error) { say(error.message); }
    finally { state.busy = false; sync(); }
  }
  async function decodeRecording(rec, button) {
    if (state.busy) return;
    state.busy = true; button.disabled = true; say('Decoding ' + rec.id + '…');
    try {
      const result = await request('/api/iq/decode', {id: rec.id});
      say(result.packet_count + ' CRC-valid frame(s)' + (result.recording_intact ? '' : ' · WARNING: file differs from its recorded hash'));
      await refresh();
    } catch (error) { say(error.message); }
    finally { state.busy = false; sync(); render(); }
  }
  el('scan-iq-link')?.addEventListener('click', event => {
    event.preventDefault();
    el('scan-dialog')?.close?.();
    if (typeof setConsoleView === 'function') setConsoleView('satellites');
    requestAnimationFrame(() => el('iq-panel').scrollIntoView({block: 'start'}));
  });
  el('iq-record').addEventListener('click', record);
  el('iq-refresh').addEventListener('click', refresh);
  setInterval(() => { if (!document.hidden) sync(); }, 1000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
  refresh(); sync();
  globalThis.IqRecordings = {refresh, state};
})();
