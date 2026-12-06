# GUI visualization and stop-phase audit — 2026-12-03

The stop requested for `scan-20261202-225755-85899-F6lbja` completed normally.
RX closure acknowledged at 2026-12-02 22:28:43 UTC; reporting finished at
22:32:27 UTC. The session retained 3,943 records and 1,739.22 accepted seconds
of 1,800 requested. Job exit was 0 with `REPORT=0`; its report bundle verified.
The delay after RX closure was partial-report generation. No historical capture,
manifest, stop marker or final status was modified by this audit.

The runner now publishes capture/report phases and allows a separate bounded
report budget after supervised shutdown. The GUI derives phases for compatible
legacy running jobs only when heartbeat/request/session identity agrees. It
retains raw job state for lease and busy checks. Repeated single-job cancel is
hidden during stop/report; cancelling future series occurrences remains available.

Visualizations are integrated into a lazy inspector with server-side catalog
search, type filters and pagination. Report aliases appear once; hidden internal
generations and external links are excluded. Images, animations, HTML, PDF pages,
CSV/JSON and numerical artifacts each have appropriate viewing/download paths.
PDF raster previews use optional local Poppler with concurrency, input, output,
time and cache bounds. Original PDF resolution remains available separately.
No external asset requests or RF controls are introduced by the inspector.

Validation includes simulated graceful cancellation with an acquisition grace
shorter than report generation, phase identity checks, file traversal/sandbox
checks, catalogs beyond 200 entries, offscreen lazy loading and real multipage
PDF rendering. Browser checks use saved sessions only. The interactive atlas,
3,600 × 2,025 waterfall, 1:1 image zoom and bounded JSON preview were verified.
Native PDF embedding failed in the embedded browser, prompting the page renderer.
See the accompanying validation logs for final counts and deployment checks.
