# 3D radio observatory

The GUI's **Visuals → 3D observatory** button loads the selected session's published 3D report inside the existing sandboxed report preview. The selected-session summary also links to the standalone viewer. Files load on demand; leaving Visuals releases its iframe and GPU context. Original-resolution files and downloads remain available from the preview. Older `uber-3d` archive viewers are recognized as well.

Automatic superscan, hopscan, multi-part scan, full-range and expert JSON-capture reports publish `observatory/index.html` and `observatory/data-manifest.json`. Generation runs inside the existing report transaction, before hashing and publication. A failure preserves the previous published report. The bundle tracks the Python builder and both browser assets as inputs; the manifest hashes the packed coordinates. No browser, network service or GPU is needed to generate a report. Viewing and PNG rendering require WebGL 2, gzip DecompressionStream and a modern browser.

## Evidence and modes

- **Doppler cathedral:** retained moving linkages, logarithmic observed frequency, recorded UTC and signed asinh carrier-relative excursion in native FFT bins. The reference is each saved track median, not a satellite identity claim.
- **Spectral light:** retained track points with their local-floor excess in dB as height, rather than native-bin excursion. Neither view is calibrated absolute RF power.
- **Sampled PSD:** a fallback for report types without retained moving traces. Systematically selected source rows and native bins are shown without interpolation, pooling or reconstructed masks. The default budget is 512 rows across the input files (at least one per file), up to 128 selected bins per row. These are display samples, not Doppler tracks or a complete signal census. Height is dB relative to the median of all finite, unmasked, unestimated bins of the original row. Timestamps use recorded UTC interval midpoints; records without valid timezone-aware UTC or frequency metadata are omitted. Acquisition extents retain all valid recorded intervals, including unsampled rows.
- **Doppler evidence:** observed and saved fitted-model offsets from each candidate reference, plus recomputed observed-minus-model residuals in signed asinh Hz; missing models are omitted. These conditional offsets include oscillator/transmitter effects.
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

`PLAYWRIGHT_MODULE` can specify an installed module path; `CHROME_PATH` selects a browser binary. Set `ANGLE_BACKEND=metal` on a supported Mac to verify hardware rendering, otherwise the script tests software rendering. The script checks seven modes against source-derived counts, selection CSV, per-mode PNG, the actual 8K download button, filters, graphics sliders/presets, camera interaction, mobile controls, and browser errors. `GUI_URL` additionally enables the GUI shortcut and sandboxed CSV-download test against a synthetic validation session containing sampled PSD data. Keep validation fixtures separate from scientific scans.


## Satellite silhouettes and model presets

Predicted sky now includes one schematic 3D marker for each candidate with finite saved UTC/azimuth/elevation. Choose a solar-panel bus, CubeSat schematic or station schematic, then apply the preset to the selected candidate or all candidates. Models have solid shaded surfaces, panel cells, structural members and antennas; a solid-silhouette option is also available. Visibility can include all models, only the selection, or paths alone. **Inspect selected model** centers a close-up of that model; regular **Focus selection** centers its current saved anchor.

The marker is anchored to an actual saved sample: highest saved elevation, first sample or last sample. It does not interpolate or extrapolate a live position. Different candidates' markers can represent different UTC epochs; they are not a simultaneous constellation snapshot. Candidate selection shows the marker's recorded UTC. Model size, design, lighting and attitude are illustrative; preset choice supplies no evidence of a spacecraft's physical design or decoded identity. Below-horizon points remain below the horizon, source coordinates remain unchanged, and selecting a mesh selects its candidate evidence. Presets are in-memory presentation settings and are honored by PNG exports; generated reports start with generic bus schematics.


## Embedded metadata, scan links and Doppler

Each selected evidence object exposes its embedded source snapshot and saved fit metadata, with **Metadata → Export metadata + points JSON**. Satellite candidates include available NORAD/name, transmitter and listed mode/frequency, saved pass AOS/TCA/LOS and elevation, fitted drift/timing status, geometry warnings, evidence tiers and source SHA-256. Schematic 3D objects carry the candidate ID and the same metadata reference. Source context is a saved capture snapshot; the telemetry inventory is aggregate. Neither supplies time-aligned per-point sensor readings or waveform phase. Missing fields remain unavailable.

The **Doppler evidence** view (`?mode=doppler`) shows observed RF and the saved fitted model relative to each candidate's saved reference frequency, with an observed-median fallback explicitly labeled when no reference exists. The vertical coordinate is signed asinh Hz. These are apparent carrier offsets, including oscillator/transmitter effects; they are not an isolated measurement of orbital Doppler. Separate observed/model layer controls are available. **Observed − saved model** recomputes residuals directly from the two saved frequencies; missing model samples stay absent. Native lines obey bounded cadence gaps. Metadata JSON and Doppler CSV retain original numeric values, reference provenance and recomputed residuals. Fitted models and historical association labels remain conditional, not decoded identity or calibrated false-alarm probabilities.

A **Saved sky track & range inset** (enabled by default in Doppler mode) overlays the candidate's saved capture-time azimuth/elevation points as a horizon sky track and its saved slant ranges as a UTC range profile. Selecting a satellite candidate highlights that candidate's track and marks saved pass AOS/TCA/LOS azimuth/elevation points and UTC times; without a selection all candidates with saved az/el geometry are drawn faintly and the longest saved range series is plotted. The inset is composited into exported PNGs and can be toggled in the controls or scene JSON (`doppler_orbit`). Every coordinate comes from saved per-point `az`, `el` and `range_km` fields and saved pass metadata; no live position, orbital elements or measured pointing is fabricated, and candidates may refer to different saved epochs.

Recorded same-data corroboration supplies bidirectional **scan ↔ candidate ↔ Doppler ↔ sky** navigation. Links must resolve to a retained track in the same source capture or report publication fails. No new satellite associations are inferred from frequency proximity. Previous-view navigation restores RF/time filters, camera and selected evidence. Unlinked candidates explicitly show the absence of a recorded scan link.

The scan overview displays logarithmic stored-coordinate counts by RF/UTC cell, not RF power or all original PSD bins. Click a cell region to focus; the previous-view control restores the prior window. Selection isolation and adjustable context brightness improve crowded trace views without changing source data. When isolation is enabled, counts and exports explicitly describe the filtered dataset rather than claiming every retained point is visible. Pinned selection actions keep scan, satellite, Doppler and metadata navigation accessible while scrolling the controls.


## Frequency-locked multidimensional scan

**Locked band / dimensions** is an independent display view. Set its own MHz limits and click **Lock band**; focus, reset and satellite/Doppler navigation preserve those limits. The general RF fields are hidden in this view to avoid two competing settings. A reproducible entry URL is `observatory/index.html?mode=band&band_min=137&band_max=138.5`. This changes the display, never the receiver tuning.

The RF axis is linear inside the locked interval. Choose relative excess, signed carrier-relative native-bin excursion, or observed interval frequency rate vertically. Depth can be recorded UTC or the source capture's ledger index. Color encodes diagnostic class, excess, UTC, interval rate or receiver; glyph size can encode excess. Axis labels and metadata state each dimension and its scale. Receiver colors and ledger spacing are display categories, not a controlled sensitivity comparison or physical distance. Level ranges adapt to displayed values; signed rate/excursion use asinh scaling. Rates use backward differences within the existing cadence gap limit. First points, nonpositive intervals and outages have unavailable rates; no orbital velocity is inferred. PSD rows support excess only and remain separate from moving traces.

## Complete portable object metadata

Recorded public track fields, candidate fields, additional saved point attributes, source snapshots, native report descriptors and the full local-IQ statistical/format ledger are embedded. Repeated source contexts use validated references to a registry inside the same file. Private Python model objects, waveform IQ and unrecorded per-point telemetry are not fabricated. The selected-object metadata export resolves its context and native-report references, and includes the derived interval-rate values with their method and missing-value scope.

**Export 3D scene JSON** packages the compressed lossless RF/time/excess coordinates, their SHA-256, all dataset metadata, metadata references for every object, source/context references, current dimensions/camera/render settings, satellite mesh geometry and actual instances/transforms. The renderer source is included for interpreting the display mappings. Metadata references resolve within this one export, without network access or external metadata files. Geometry units are schematic display units. This is the documented observatory scene format, not glTF or a calibrated physical-space model.
