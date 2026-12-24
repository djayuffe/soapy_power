'use strict';

// Feature hub: one place on the overview that reaches every console view, panel, dialog and GeoQFH view.
// tests/test_feature_hub.py checks this list against the markup so no feature is left without an entry.
const HUB = [
  ['Acquire', [
    ['New scan', 'Configure and queue a spectrum scan or superscan', {click: 'new-scan'}],
    ['Probe receiver', 'Check the B200 through the runner queue', {click: 'probe-button'}],
    ['Raw IQ recording', 'Record bounded IQ for a satellite and decode it', {view: 'satellites', anchor: 'iq-panel'}],
    ['Queue', 'Scheduled requests, running work and recent outcomes', {view: 'queue'}, 'queue'],
    ['Workbench', 'Every command-line tool with validated options', {click: 'workbench-nav'}, 'commands']
  ]],
  ['Satellites', [
    ['Satellite operations', 'SatNOGS passes, transmitters and predictions', {view: 'satellites'}],
    ['Satellite radio', 'Measured Doppler and packet decoding', {view: 'satellites', anchor: 'satellite-radio-panel'}],
    ['Orbit theatre', 'Live 3D view of every cached satellite, with a ride along and your own sky', {view: 'theatre'}],
    ['Sky and world tracking', 'Sky dome, ground tracks and the spacecraft model', {view: 'satellites', anchor: 'sky-title'}],
    ['Doppler studio', 'Doppler curve, rate and tuning plan for a pass, with measured overlay', {geoqfh: 'doppler'}],
    ['Traceback dossier', 'Match an observed trace to candidate orbits', {view: 'satellites', anchor: 'traceback-title'}]
  ]],
  ['Analyse', [
    ['All sessions', 'Meta-analysis: every trace tested against chance and pooled per satellite, in 3D', {view: 'meta'}],
    ['Evidence observatory', 'Seven recorded-radio 3D views', {view: 'observatory'}],
    ['Doppler evidence', 'Recorded carrier tracks against saved orbit geometry', {view: 'observatory', mode: 'doppler'}],
    ['Waterfall', 'Interactive waterfall per recorded band: zoom, pan, candidates, tracks', {view: 'waterfall'}],
    ['Session atlas', 'Frequency, time and sky position on one clock', {view: 'atlas'}],
    ['Visualizations', 'Figures, interactive reports and exports', {view: 'visuals'}]
  ]],
  ['Library', [
    ['Sessions', 'Browse, label, pack, trash and purge captures', {view: 'sessions'}, 'sessions'],
    ['Diagnostics', 'Recent requests, trace ids and report publication', {click: 'diagnostics-open'}]
  ]],
  ['GeoQFH site', [
    ['Mission', 'Next acquisition and link summary', {geoqfh: 'mission'}],
    ['Passes', 'Pass list and timeline', {geoqfh: 'passes'}],
    ['Dimensions', 'Dimension explorer', {geoqfh: 'dims'}],
    ['Sky POV', 'View from the antenna', {geoqfh: 'pov'}],
    ['Local 3D', 'Passes in local ENU space', {geoqfh: 'orbit'}],
    ['Globe and map', 'Ground tracks on a globe', {geoqfh: 'globe'}],
    ['Doppler studio', 'Predicted Doppler, rate and tuning plan', {geoqfh: 'doppler'}],
    ['Antenna', 'QFH pattern and gain', {geoqfh: 'antenna'}],
    ['Link and noise', 'Link budget and system noise', {geoqfh: 'link'}],
    ['Terrain', 'Horizon and terrain mask', {geoqfh: 'terrain'}],
    ['Propagation', 'Fresnel clearance and path', {geoqfh: 'prop'}],
    ['Grid lab', 'Grid experiments', {geoqfh: 'lab'}],
    ['Setup', 'Observer and mask settings', {geoqfh: 'setup'}],
    ['Method', 'How the numbers are made', {geoqfh: 'method'}]
  ]]
];

function hubGo(target) {
  if (target.click) { document.getElementById(target.click)?.click(); return; }
  if (target.geoqfh) { setConsoleView('geoqfh'); geoqfhLoad(target.geoqfh); return; }
  setConsoleView(target.view);
  if (target.mode && typeof observatorySetMode === 'function') observatorySetMode(target.mode);
  if (target.anchor) requestAnimationFrame(() => document.getElementById(target.anchor)?.scrollIntoView({block: 'start'}));
}

function hubBuild() {
  const root = document.getElementById('feature-hub-groups');
  if (!root) return;
  for (const [group, items] of HUB) {
    const section = document.createElement('section');
    section.className = 'hub-group';
    const heading = document.createElement('h3');
    heading.textContent = group;
    const grid = document.createElement('div');
    grid.className = 'hub-grid';
    for (const [title, text, target, badge] of items) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'hub-card';
      if (badge) button.dataset.hubBadge = badge;
      const name = document.createElement('strong'); name.textContent = title;
      const note = document.createElement('span'); note.textContent = text;
      button.title = text;
      button.append(name, note);
      button.addEventListener('click', () => hubGo(target));
      grid.append(button);
    }
    section.append(heading, grid);
    root.append(section);
  }
}

// Small live counts on the cards; failures are silent because the hub only navigates.
async function hubCounts() {
  const counts = {};
  try {
    const state = await (await fetch('/api/state')).json();
    counts.queue = state.pending?.length || 0;
    counts.sessions = state.sessions?.length || 0;
  } catch (error) { /* offline */ }
  try {
    counts.commands = (await (await fetch('/api/options')).json()).commands?.length || 0;
  } catch (error) { /* offline */ }
  for (const card of document.querySelectorAll('[data-hub-badge]')) {
    const value = counts[card.dataset.hubBadge];
    card.querySelector('em')?.remove();
    if (value === undefined) continue;
    const badge = document.createElement('em'); badge.textContent = String(value);
    card.append(badge);
  }
}

hubBuild();
hubCounts();
setInterval(() => { if (document.body.dataset.view === 'overview') hubCounts(); }, 30000);
