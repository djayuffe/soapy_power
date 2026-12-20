'use strict';

// Session files remain on the receiver host. Saving metadata never retunes the radio.
const sessionBrowser = {filter: 'current', search: '', job: null, saving: false, upload: false};
function sessionVisible(session) {
  const archived = session.archived === true;
  if (sessionBrowser.filter === 'current' && archived) return false;
  if (sessionBrowser.filter === 'archived' && !archived) return false;
  const query = sessionBrowser.search.toLowerCase();
  return !query || `${session.id} ${session.label || ''} ${session.status || ''}`.toLowerCase().includes(query);
}
function sessionsSync() {
  const row = model.state?.sessions?.find(s => s.id === model.selected);
  const storage = model.state?.storage || {jobs: [], trash: []};
  const running = storage.jobs.some(j => ['queued', 'running'].includes(j.state));
  const unavailable = !fresh() || !!model.action || running || sessionBrowser.upload;
  for (const action of ['edit', 'archive', 'pack', 'delete']) {
    const button = $('session-' + action);
    button.disabled = unavailable || !row || (action !== 'edit' && (active(row) || row.status === 'reporting' || model.state?.busy));
  }
  $('overview-delete').disabled = $('session-delete').disabled;
  const zips = storage.jobs.filter(job => job.action === 'pack' && job.package_available).length;
  $('session-packages-clear').disabled = unavailable || !!model.state?.busy || zips === 0;
  $('session-import').disabled = unavailable || !!model.state?.busy;
  $('session-archive').textContent = row?.archived ? 'Unarchive' : 'Archive';
  put('session-count', `${model.state?.sessions?.filter(sessionVisible).length || 0} shown · ${model.state?.sessions?.length || 0} indexed (latest 1,000)`);
  const jobs = $('session-maintenance'), fragment = document.createDocumentFragment();
  for (const job of storage.jobs.slice(0, 8)) {
    const item = document.createElement('div'); item.className = 'session-operation';
    const text = document.createElement('span');
    text.textContent = `${job.action}: ${job.session} · ${job.state}${job.files_total ? ` · ${job.files_done || 0}/${job.files_total} files` : ''}${Number.isInteger(job.trash_entries_total) ? ` · ${job.trash_entries_removed || 0}/${job.trash_entries_total} trash entries` : ''}${job.error ? ' · ' + job.error : ''}`;
    item.append(text);
    if (job.action === 'pack' && job.package_available) {
      const drop = document.createElement('button'); drop.textContent = 'Delete ZIP'; drop.className = 'danger small'; drop.disabled = unavailable;
      drop.onclick = () => { if (confirm('Delete this packed ZIP permanently? The scan itself is not affected.')) sessionOperation('delete-package', job.id); };
      item.append(drop);
    }
    if (job.download_url?.startsWith('/api/sessions/package?id=') && job.package_available !== false) {
      const link = document.createElement('a'); link.href = job.download_url; link.textContent = 'Download ZIP'; link.setAttribute('download', ''); item.append(link);
    }
    if (['queued', 'running'].includes(job.state) && ['pack', 'import'].includes(job.action)) {
      const cancel = document.createElement('button'); cancel.textContent = 'Cancel operation';
      cancel.onclick = async () => { cancel.disabled = true; try { await request('/api/sessions/cancel', {id: job.id}); notify('Cancellation requested; completed publications remain valid'); } catch (error) { notify(error.message); } finally { refresh(); } };
      item.append(cancel);
    }
    fragment.append(item);
    if (job.id === sessionBrowser.job && ['completed', 'failed', 'interrupted', 'cancelled'].includes(job.state)) {
      sessionBrowser.job = null;
      if (job.restored_session) { sessionBrowser.filter = 'all'; $('session-filter').value = 'all'; selectSession(job.restored_session); model.tableSignature = null; }
      notify(job.state === 'completed' ? `${job.action} completed` : `${job.action}: ${job.error || job.state}`);
    }
  }
  jobs.replaceChildren(fragment);
  const trash = $('session-trash'), entries = document.createDocumentFragment();
  for (const entry of storage.trash) {
    const row = document.createElement('div'); row.className = 'session-operation';
    const label = document.createElement('span');
    label.textContent = (entry.label || entry.session) + (Number.isFinite(entry.bytes) ? ` · ${(entry.bytes / 1048576).toFixed(entry.bytes < 1e8 ? 1 : 0)} MB` : '');
    const restore = document.createElement('button'); restore.textContent = 'Restore'; restore.disabled = unavailable || !!model.state?.busy;
    restore.onclick = () => sessionOperation('restore', entry.id);
    const purge = document.createElement('button'); purge.textContent = 'Delete permanently'; purge.className = 'danger small'; purge.disabled = restore.disabled;
    purge.onclick = () => { $('session-purge-dialog').dataset.entry = entry.id; put('session-purge-name', entry.label || entry.session); $('session-purge-dialog').showModal(); };
    row.append(label, restore, purge); entries.append(row);
  }
  trash.replaceChildren(entries);
  $('session-trash-empty').hidden = storage.trash.length > 0;
  const emptyTrash = $('session-trash-empty-button');
  if (emptyTrash) {
    emptyTrash.hidden = storage.trash.length === 0;
    emptyTrash.disabled = unavailable || !!model.state?.busy || storage.trash.length === 0;
  }
}
async function sessionOperation(action, session = model.selected) {
  if (sessionBrowser.saving) return;
  const payload = action === 'empty-trash' || action === 'delete-packages' ? {action} : session ? {action, session} : null;
  if (!payload) return;
  sessionBrowser.saving = true;
  try {
    const result = await request('/api/sessions/action', payload);
    sessionBrowser.job = result.maintenance_id;
    if (action === 'delete' && model.selected === session) {
      selectSession(null); model.tableSignature = null;
    }
    notify(action === 'empty-trash' ? 'Empty trash queued. Follow progress in Session operations.' : action === 'delete' ? 'Moved to trash queued. Restore it from Sessions → Trash.' : `${action} queued. Follow progress in Session operations.`);
  } catch (error) { notify(error.message); }
  finally { sessionBrowser.saving = false; refresh(); }
}
function sessionEdit() {
  const row = model.state?.sessions?.find(s => s.id === model.selected);
  if (!row) return;
  $('session-edit-form').dataset.session = row.id;
  put('session-edit-title', row.id);
  $('session-label').value = row.label || ''; $('session-notes').value = model.detail?.session?.id === row.id ? model.detail.session.notes || '' : row.notes || '';
  $('session-edit-dialog').showModal();
}
function sessionsVisuals(detail) {
  const root = $('session-visuals');
  const signature = JSON.stringify([detail.session?.id || null, detail.session?.expert || false, detail.visuals || []]);
  if (root.dataset.signature === signature) return;
  root.dataset.signature = signature; root.replaceChildren();
  if (detail.session?.expert && typeof openExpertSession === 'function') {
    const button = document.createElement('button'); button.textContent = 'Open workbench job';
    button.onclick = () => openExpertSession(detail.session.id); root.append(button);
  }
  const groups = new Map();
  const figureKeys = new Set((detail.visuals || []).filter(v => typeof v.name === 'string' && /\.(png|gif|jpg|jpeg|webp|svg)$/i.test(v.name)).map(v => v.name.replace(/\.[^.]+$/, '')));
  for (const visual of detail.visuals || []) {
    if (typeof visual.name !== 'string' || typeof visual.url !== 'string' || !visual.url.startsWith('/files/') && !visual.url.startsWith('/artifacts/')) continue;
    const dot = visual.name.lastIndexOf('.'), extension = visual.name.slice(dot + 1).toLowerCase();
    const key = visual.name.slice(0, dot), name = key.split('/').pop().replaceAll('_', ' ').replaceAll('-', ' ');
    const category = extension === 'html' || extension === 'pdf' && !figureKeys.has(key) ? 'Reports'
      : ['png', 'pdf', 'gif', 'jpg', 'jpeg', 'webp', 'svg'].includes(extension) ? 'Figures' : 'Data exports';
    const group = groups.get(category) || new Map();
    const row = group.get(key) || {name: name === 'index' ? key.split('/').slice(0, -1).join(' / ') + ' report' : name, files: []};
    if (!row.files.some(file => file.url === visual.url)) row.files.push({extension, url: visual.url});
    group.set(key, row); groups.set(category, group);
  }
  for (const category of ['Reports', 'Figures', 'Data exports']) {
    const rows = groups.get(category); if (!rows) continue;
    const section = document.createElement('section'), heading = document.createElement('h3');
    section.className = 'file-group'; heading.textContent = category; section.append(heading);
    for (const row of rows.values()) {
      const item = document.createElement('div'), title = document.createElement('span'), formats = document.createElement('span');
      item.className = 'file-row'; title.textContent = row.name; formats.className = 'file-formats';
      for (const file of row.files) {
        const link = document.createElement('a'); link.href = file.url; link.textContent = file.extension.toUpperCase();
        link.target = '_blank'; link.rel = 'noopener'; link.setAttribute('aria-label', row.name + ' · ' + file.extension.toUpperCase());
        link.onclick = event => { if (!event.metaKey && !event.ctrlKey && typeof openVisualization === 'function') {event.preventDefault();openVisualization(file.url);} }; formats.append(link);
      }
      item.append(title, formats); section.append(item);
    }
    root.append(section);
  }
  if (!root.childNodes.length) root.textContent = 'Report figures and exports appear here when analysis finishes.';
  const browse=document.createElement('button');browse.textContent='Browse all report files';browse.onclick=()=>setConsoleView('visuals');root.append(browse);
}
$('session-filter').onchange = event => {
  sessionBrowser.filter = event.target.value; model.tableSignature = null; renderSessions(); sessionsSync();
};
$('session-search').oninput = event => {
  sessionBrowser.search = event.target.value; model.tableSignature = null; renderSessions(); sessionsSync();
};
$('session-edit').onclick = sessionEdit;
$('session-edit-close').onclick = () => $('session-edit-dialog').close();
$('session-edit-form').onsubmit = async event => {
  event.preventDefault();
  const button = $('session-edit-save'); button.disabled = true;
  try {
    await request('/api/sessions/save', {session: event.target.dataset.session, label: $('session-label').value, notes: $('session-notes').value});
    $('session-edit-dialog').close(); notify('Session metadata saved'); refresh();
  } catch (error) { notify(error.message); }
  finally { button.disabled = false; }
};
$('session-archive').onclick = () => {
  const row = model.state?.sessions?.find(s => s.id === model.selected);
  sessionOperation(row?.archived ? 'unarchive' : 'archive');
};
$('session-pack').onclick = () => sessionOperation('pack');
$('session-purge-cancel').onclick = () => $('session-purge-dialog').close();
$('session-purge-confirm').onclick = () => {
  const id = $('session-purge-dialog').dataset.entry;
  $('session-purge-dialog').close(); if (id) sessionOperation('purge', id);
};
$('session-packages-clear').onclick = () => {
  if (confirm('Delete every packed ZIP permanently? The scans themselves are not affected; pack them again to recreate a ZIP.')) sessionOperation('delete-packages');
};
$('overview-delete').onclick = () => $('session-delete').click();
$('session-delete').onclick = () => {
  const row = model.state?.sessions?.find(s => s.id === model.selected); if (!row) return;
  $('session-delete-dialog').dataset.session = row.id;
  put('session-delete-name', row.label || row.id); $('session-delete-dialog').showModal();
};
$('session-delete-cancel').onclick = () => $('session-delete-dialog').close();
$('session-delete-confirm').onclick = () => {
  const id = $('session-delete-dialog').dataset.session;
  $('session-delete-dialog').close(); sessionOperation('delete', id);
};
$('session-trash-empty-button').onclick = () => {
  const count = model.state?.storage?.trash?.length || 0;
  if (!count) return;
  put('session-empty-trash-count', `${count} trashed session${count === 1 ? '' : 's'} will be permanently deleted.`);
  $('session-empty-trash-dialog').showModal();
};
$('session-empty-trash-cancel').onclick = () => $('session-empty-trash-dialog').close();
$('session-empty-trash-confirm').onclick = () => {
  $('session-empty-trash-dialog').close(); sessionOperation('empty-trash');
};
$('session-import').onclick = () => $('session-import-file').click();
$('session-import-file').onchange = async event => {
  const file = event.target.files[0]; if (!file) return;
  if (file.size > 16 * 1024 ** 3) { notify('Package exceeds the 16 GiB upload limit'); event.target.value = ''; return; }
  sessionBrowser.upload = true; sessionsSync();
  put('session-upload-status', 'Uploading package…');
  const xhr = new XMLHttpRequest();
  try {
    const result = await new Promise((resolve, reject) => {
      xhr.open('POST', '/api/sessions/import'); xhr.timeout = 30 * 60 * 1000;
      xhr.setRequestHeader('Content-Type', 'application/zip'); xhr.setRequestHeader('X-CSRF-Token', token);
      xhr.upload.onprogress = progress => { if (progress.lengthComputable) put('session-upload-status', `Uploading ${Math.round(100 * progress.loaded / progress.total)}%`); };
      xhr.onload = () => { let body; try { body = JSON.parse(xhr.responseText); } catch { reject(Error('Invalid upload response')); return; }
        if (xhr.status >= 200 && xhr.status < 300) resolve(body); else reject(Error(body.error || `HTTP ${xhr.status}`)); };
      xhr.onerror = xhr.ontimeout = () => reject(Error('Upload interrupted. Check operation status before retrying.'));
      xhr.send(file);
    });
    sessionBrowser.job = result.maintenance_id; notify('Package uploaded; verification and import queued');
  } catch (error) { notify(error.message); }
  finally { sessionBrowser.upload = false; put('session-upload-status', ''); event.target.value = ''; refresh(); }
};
// Scan setups are stored explicitly on this browser; schedules are omitted to avoid replaying an old start time.
$('scan-save-setup').onclick = () => {
  try {
    const payload = scanPayload();
    for (const key of ['start_at', 'start_in_s', 'repeat_count', 'repeat_every_s', 'max_late_s']) delete payload[key];
    localStorage.setItem('soapyScanSetup', JSON.stringify(payload)); notify('Scan setup saved in this browser');
  } catch (error) { notify('Setup could not be saved: ' + error.message); }
};
$('scan-load-setup').onclick = () => {
  try {
    const payload = JSON.parse(localStorage.getItem('soapyScanSetup') || 'null');
    if (!payload || typeof payload !== 'object' || Array.isArray(payload)) throw Error('No saved setup');
    for (const [key, id] of Object.entries({device:'device',workflow:'workflow',antenna:'antenna',input:'input',rate_msps:'rate',gain:'gain',plan:'plan',dither_khz:'dither',dwell_s:'dwell',bladerf_job:'bladerf-job'})) {
      if (payload[key] !== undefined && [...$(id).options].some(o => o.value === String(payload[key]))) $(id).value = String(payload[key]);
    }
    if (typeof payload.bands === 'string') $('bands').value = payload.bands;
    if (typeof payload.range_mhz === 'string' && /^\d+(\.\d+)?-\d+(\.\d+)?$/.test(payload.range_mhz)) {
      const [lo, hi] = payload.range_mhz.split('-'); $('range-lo').value = lo; $('range-hi').value = hi; $('range-preset').value = 'custom';
    }
    if (finite(payload.duration_s)) setDuration(payload.duration_s);
    $('start-mode').value = 'now'; $('repeat-every').value = '0'; configure(); notify('Saved setup loaded; review before starting');
  } catch (error) { notify('Setup could not be loaded: ' + error.message); }
};
