'use strict';
// Console glue for the shared spacecraft models: load once, redraw the canvases that stamp them, and a rotatable viewer.
(() => {
  if (typeof document === 'undefined' || !globalThis.SatModel) return;
  const canvas = document.getElementById('satmodel-canvas');
  const view = {norad: null, name: '', yaw: 0.7, pitch: 0.4, drag: null};
  function paint() {
    if (!canvas || !view.norad || !SatModel.data) return;
    const cls = SatModel.classify(view.norad, view.name);
    // the buffer follows the displayed size and pixel ratio, so the model is neither blurred nor stretched
    const w = canvas.clientWidth || canvas.width, h = canvas.clientHeight || canvas.height, dpr = canvas.clientWidth ? Math.min(3, globalThis.devicePixelRatio || 1) : 1;
    const W = Math.round(w * dpr), H = Math.round(h * dpr), ctx = canvas.getContext('2d');
    if (canvas.width !== W || canvas.height !== H) { canvas.width = W; canvas.height = H; }
    ctx.setTransform?.(dpr, 0, 0, dpr, 0, 0);
    const label = SatModel.draw(ctx, cls, w, h, view.yaw, view.pitch, undefined, true);
    document.getElementById('satmodel-caption').textContent = 'Generic ' + label + ' model for ' + (view.name || 'NORAD ' + view.norad) +
      ' (chosen from the catalog name; not the actual spacecraft). Drag to rotate.';
  }
  function show(norad, name) { view.norad = norad; view.name = name || ''; paint(); }
  if (canvas) {
    canvas.addEventListener('pointerdown', e => { view.drag = {x: e.clientX, y: e.clientY}; canvas.setPointerCapture(e.pointerId); });
    canvas.addEventListener('pointermove', e => {
      if (!view.drag) return;
      view.yaw += (e.clientX - view.drag.x) * 0.012; view.pitch = Math.max(-1.2, Math.min(1.2, view.pitch + (e.clientY - view.drag.y) * 0.012));
      view.drag = {x: e.clientX, y: e.clientY}; paint();
    });
    for (const end of ['pointerup', 'pointercancel']) canvas.addEventListener(end, () => { view.drag = null; });
    if (typeof ResizeObserver === 'function') new ResizeObserver(paint).observe(canvas);
    canvas.addEventListener('keydown', e => {
      const step = {ArrowLeft: [-0.12, 0], ArrowRight: [0.12, 0], ArrowUp: [0, 0.1], ArrowDown: [0, -0.1]}[e.key];
      if (step) { e.preventDefault(); view.yaw += step[0]; view.pitch = Math.max(-1.2, Math.min(1.2, view.pitch + step[1])); paint(); }
      else if (e.key === 'Home') { view.yaw = 0.7; view.pitch = 0.4; paint(); }
    });
  }
  const radio = globalThis.SatelliteRadioUI;
  if (radio) {
    const original = radio.selected;
    radio.selected = function (pass, ...rest) {
      const result = original.call(this, pass, ...rest);
      if (pass) show(pass.norad, pass.name);
      return result;
    };
  }
  SatModel.load().then(() => {
    paint();
    for (const redraw of ['scheduleSkyDraw', 'scheduleDraw', 'atlasResize']) if (typeof globalThis[redraw] === 'function') try { globalThis[redraw](); } catch (e) { /* canvas not ready */ }
  }).catch(() => { /* models are decorative; the console works without them */ });
  globalThis.SatModelUI = {show, view};
})();
