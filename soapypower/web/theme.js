'use strict';
/* Light / dark theme. Loaded synchronously in <head> so the page never flashes the wrong scheme.
   Mode is Auto (follow the OS), Light or Dark; the choice is a per-browser convenience only. */
(function () {
  const KEY = 'soapy-theme', MODES = ['auto', 'light', 'dark'];
  const query = window.matchMedia ? matchMedia('(prefers-color-scheme: dark)') : null;
  let mode = 'auto';
  try { const v = localStorage.getItem(KEY); if (MODES.includes(v)) mode = v; } catch (e) { /* storage unavailable */ }
  const effective = () => (mode === 'auto' ? (query && query.matches ? 'dark' : 'light') : mode);
  function apply() {
    const root = document.documentElement;
    root.dataset.theme = effective();
    root.dataset.themeMode = mode;
    const button = document.getElementById('theme-toggle');
    if (button) {
      button.textContent = 'Theme: ' + mode[0].toUpperCase() + mode.slice(1);
      button.title = 'Switch between automatic, light and dark colours (now ' + effective() + ')';
    }
    window.dispatchEvent(new CustomEvent('soapy-theme', { detail: { theme: effective(), mode } }));
  }
  function set(next) {
    if (!MODES.includes(next)) return;
    mode = next;
    try { localStorage.setItem(KEY, mode); } catch (e) { /* ignore */ }
    apply();
  }
  window.soapyTheme = { get mode() { return mode; }, get theme() { return effective(); }, set, cycle() { set(MODES[(MODES.indexOf(mode) + 1) % MODES.length]); } };
  document.documentElement.dataset.theme = effective();
  document.documentElement.dataset.themeMode = mode;
  if (query && query.addEventListener) query.addEventListener('change', () => { if (mode === 'auto') apply(); });
  document.addEventListener('DOMContentLoaded', () => {
    const button = document.getElementById('theme-toggle');
    if (button) button.addEventListener('click', () => window.soapyTheme.cycle());
    apply();
  });
})();
