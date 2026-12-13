# 3D radio observatory

The GUI's **Visuals → 3D observatory** button loads the selected session's published 3D report inside the existing sandboxed report preview. The selected-session summary also links to the standalone viewer. Files load on demand; leaving Visuals releases its iframe and GPU context. Original-resolution files and downloads remain available from the preview. Older `uber-3d` archive viewers are recognized as well.

Automatic superscan, hopscan, multi-part scan, full-range and expert JSON-capture reports publish `observatory/index.html` and `observatory/data-manifest.json`. Generation runs inside the existing report transaction, before hashing and publication. A failure preserves the previous published report. The bundle tracks the Python builder and both browser assets as inputs; the manifest hashes the packed coordinates. No browser, network service or GPU is needed to generate a report. Viewing and PNG rendering require WebGL 2, gzip DecompressionStream and a modern browser.

## Evidence and modes

- **Doppler cathedral:** retained moving linkages, logarithmic observed frequency, recorded UTC and signed asinh carrier-relative excursion in native FFT bins. The reference is each saved track median, not a satellite identity claim.
- **Spectral light:** retained track points with their local-floor excess in dB as height, rather than native-bin excursion. Neither view is calibrated absolute RF power.
- **Sampled PSD:** a fallback for report types without retained moving traces. Systematically selected source rows and native bins are shown without interpolation, pooling or reconstructed masks. The default budget is 512 rows across the input files (at least one per file), up to 128 selected bins per row. These are display samples, not Doppler tracks or a complete signal census. Height is dB relative to the median of all finite, unmasked, unestimated bins of the original row. Timestamps use recorded UTC interval midpoints; records without valid timezone-aware UTC or frequency metadata are omitted. Acquisition extents retain all valid recorded intervals, including unsampled rows.
- **Predicted sky:** finite saved capture-time azimuth/elevation directions. Below-horizon samples are retained. Unit directions are not physical orbit altitude, measured pointing, live positions or decoded identity.
- **IQ / phase:** available saved noncircularity, median squared I/Q coherence and circular resultant R1. Retained rejected acquisitions remain diagnostics. PSD cannot supply waveform phase. Reports without these metrics explicitly display an empty mode.

Source payloads retain float64 timestamps/frequencies/levels; only normalized GPU coordinates use float32. Every packed timestamp must pass exact restoration. The builder validates source indices, bin spacing and complete, disjoint point ranges. Input file SHA-256 values accompany trace and sampled-PSD CSV exports. Saved native candidates export their model coordinates and residuals separately. Source gaps and filters cannot be bridged by raw trace lines.

## Controls and exports

Drag to orbit, scroll to zoom, use the three camera angles, or focus selected evidence. RF range, recorded UTC day, evidence class and role filters apply where meaningful. Source counts are computed for each report. Search finds native trace IDs, source sessions, MHz, satellite names/NORAD or IQ products. Telemetry search exposes the recorded scalar inventory; absent sensors remain unknown.

The Scientific, Cinematic and Luminous presets control exposure, bloom, marker size and depth attenuation. Individual sliders override them. A coordinate compass follows the camera. A selected evidence card displays retained sample points or local IQ metric bars. Lighting and glyph sizes are presentation, not signal confidence, physical satellite size or calibrated power. Camera motion honors reduced-motion preferences.

**Selected data CSV** exports original coordinates. **Export 8K PNG** renders the current view and scientific scope at 8192 × 4608, subject to the actual GPU limit; it restores the interactive framebuffer afterward. All modes can be exported, including explicit empty frames. Unsupported sizes and GPU-context loss produce visible errors. Header counts and captions are report-specific. No static archive images, data files or external libraries are bundled with the program.

The shader pipeline is WebGL 2 / GLSL ES 3.00, RGBA16F when supported and RGBA8 otherwise, with two quarter-resolution Gaussian bloom passes. Chrome on this Mac was validated through ANGLE's Metal backend on Apple M1 Pro; another browser may select another backend. The graphics panel reports the actual renderer. There is no active WebGPU/WGSL or native Metal renderer.

## Archive regeneration and validation

From a source checkout with analysis dependencies:

```sh
python -m soapypower.observatory --archive sessions/doppler-archive-20261211 \
  --out sessions/doppler-archive-20261211/observatory
python -m pytest tests/test_observatory.py tests/test_visual_browser.py tests/test_report_auto.py
```

Archive inputs are `raw-results.json` and optional `native-catalog.json`, `local-iq-ledger.json`, and `feature-telemetry/inventory.json`. The output must be separate from input evidence. The CLI publishes atomically and preserves earlier output generations.

For optional real-browser checks, install Playwright and Chrome/Chromium, then:

```sh
node tools/validate_observatory.cjs http://127.0.0.1:8765/files/SESSION/analysis/observatory/index.html /tmp/observatory-validation
```

`PLAYWRIGHT_MODULE` can specify an installed module path; `CHROME_PATH` selects a browser binary. Set `ANGLE_BACKEND=metal` on a supported Mac to verify hardware rendering, otherwise the script tests software rendering. The script checks five modes against source-derived counts, selection CSV, per-mode PNG, the actual 8K download button, filters, graphics sliders/presets, camera interaction, mobile controls, and browser errors. `GUI_URL` additionally enables the GUI shortcut and sandboxed CSV-download test against a synthetic validation session containing sampled PSD data. Keep validation fixtures separate from scientific scans.
