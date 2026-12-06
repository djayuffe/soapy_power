# Visualization and report integration audit — 2026-12-05

This audit fixes reproducible integration defects across the existing console,
published visual catalog, PDF renderer, capture previews and full-range automatic
report generator. It preserves the previous Overview and stop-phase changes.

| Gap | Implemented behavior |
| --- | --- |
| Linked file lost during session transition | Pending selection survives catalog loading; stale responses cannot replace another session |
| Pagination reset or stale empty final page | Refresh retains the page; server clamps removed pages |
| Regenerated report stays stale | Publication revision, per-file timestamp/size and bounded visible-catalog rechecks |
| Hidden reports continue animation | Leaving Visuals unloads its iframe and cancels pending previews; returning restores selection |
| Preview errors leave a blank stage | Inline retry, first-page recovery for PDFs and original-file access |
| PDF navigation resets zoom or accepts clicks while loading | Zoom persists; page controls enable only after valid metadata/image response |
| PDF cache and metadata overhead | Six pages / 32 MiB aggregate raster cache; 32 revision-keyed page-count entries |
| Image types misclassified or absent in Workbench | JPEG, WebP and SVG classified as figures in all file inventories |
| Supported text artifacts absent in catalog | JSONL, TXT and LOG indexed and served with bounded preview |
| Truncated Session export list has no continuation | Explicit Browse all report files action |
| Report index omits GIF and nested outputs | Generated files grouped by media type, with safe relative URLs |
| Measured-dwell figures absent from merged full-range PDF | Capture previews now save PDF siblings, included in combined report |
| Repeated preview generation duplicates sections | Managed block replaced, retaining unrelated report content |
| Empty requested PDF can appear successful | Publication fails when no PDF pages are produced |

Validation uses deterministic deferred-request browser tests, temporary catalogs,
real synthetic PDF rendering and synthetic report generation. Browser checks use
saved scans: PDF page zoom, interactive timeline/sky atlas, iframe unload/re-entry
and browser error logs. Existing raw captures and published historical reports
remain unchanged. Changes apply to the next report generation.

Limits remain explicit: the GUI catalog indexes at most 5,000 assets, file previews
read 256 KiB, orbital geometry remains prediction, PSD cannot recover complex
phase, and PDF page rasters are display previews rather than vector originals.
This audit does not claim that every possible issue or hardware condition is proven
absent. Final suite counts and deployment evidence accompany this document.
