# Changelog

## Unreleased

### Added

- **Orbit theatre**: every cached satellite in real time in 3D. Watch the globe, ride along with a satellite, or look at the sky from your station with your horizon mask. It shows day and night, the true Sun and bright stars, footprints, links and Doppler, runs up to 300 times faster within six hours of now, and marks the satellites matched in your own scans. The aurora is a sketch from the Kp index.
- A shared WebGL 2 renderer (HDR, antialiasing, bloom) with no dependencies. The All sessions scene and every large spacecraft picture use it, and fall back to the earlier 2D drawing without WebGL 2.
- All sessions and the sky view can open the selected satellite in Orbit theatre.

### Fixed

- The Evidence observatory draws its scene in the part of the window that its title and panel leave free, and on short windows the saved sky track no longer covers the status text. Lines also have faint sheets down to the floor.

### CI

- Remove Ubuntu package-build and backend-validation jobs. The build matrix retains macOS ARM and Intel; the separate Ubuntu lint/syntax job remains.

## 1.16.0 - 2026-12-22

See the [release notes](docs/RELEASE_1.16.0.md).

### Added

- **All sessions** view: a meta-analysis of every analysed session. Each measured trace is refitted blind against the satellites listed near its frequency, with that session's own frozen elements, and then again at up to 999 random wrong times. The share of wrong times that fit as well is the probability of a chance match, corrected for the number of traces. Matches are grouped into passes and pooled with random effects: carrier offset per downlink, how well a downlink repeats between sessions, pass timing, and a lower bound for satellites not yet heard. Also `python -m soapypower.meta_analysis`. It reads published reports only and never changes them.
- Its page shows the passes in 3D as a sky dome, stacked by session or by frequency, with linked charts and a table; each trace opens in Satellite traceback. The page works offline.
- Spacecraft models have more detail (solar cell grids, foil, booms, antennas, shaded faces, the Earth's limb behind the large view) and four new shapes: 1U and 16U CubeSat, messaging and science satellites. They are still generic shapes, not the actual spacecraft.
- More data sources, all updated from one button (**Update all sources** on the satellite page) and listed there with record count, age and any problem: the CelesTrak SATCAT (object type, status, owner, launch, decay), GFZ Potsdam space weather (Kp, F10.7) and the wide CelesTrak element catalogue, which until now could only be updated from the command line. Each source has its own minimum interval, waits after a refusal, and keeps its earlier data when a fetch fails.
- Traceback asks SatNOGS Network what other ground stations heard within three days of the capture, compares the fitted carrier with the frequency they used, and refits the best orbit with the elements they used closest to the capture. The dossier also shows SATCAT status for the launch cohort and space weather around the capture. This is context fetched after the capture: it is kept out of the frozen reference and never changes the ranking.
- Traceback uses the traces a report has already measured, ranks the candidate orbits with timing and resampling checks, and states a plain conclusion with its sources. The report opens with that conclusion.
- Scan reports open with the findings, and count only strong or probable Doppler tracks as matches.
- The scan report shows the highest Kp during the scan when it is known.
- Universal waterfall: the interactive waterfall viewer is now one shared module (`soapypower/waterfall_view.py` and `web/waterfall/viewer.html`) used by every analyser, instead of a template copied into each tool. A new Waterfall view in the console (main menu, Selected session and the hub) lists every band a session has published, such as "VHF 137-138 MHz (weather sats, Orbcomm, CubeSat)", as one tab per band with zoom, pan, candidates and tracks, through `/api/waterfalls`. Existing pages work without regeneration. `python -m soapypower.waterfall_view SESSION_DIR` prints the same listing.
- Atlas: Focus, Wide and Fullscreen layouts; an action row that carries the selected satellite into the Doppler studio, Sky POV, radio, traceback and IQ panels; and optional effects (animated sky with a sweep, star field and comet tail on the selected satellite, count-up tiles, glow). Effects can be turned off and are off for reduced-motion systems.
- Doppler studio: a main-menu button that opens a GeoQFH page with the predicted Doppler curve, Doppler rate, Doppler against elevation and a tuning plan for the selected pass, with CSV export of both and an optional measured-carrier overlay showing the residual and its RMS. The carrier, receiver bandwidth, allowed tuning error and plan step are adjustable.
- `soapy_power_iq` console script for the raw IQ recorder, and `docs/TOOLS.md` listing every script in `tools/` by role, with a test that fails when a script is added without an entry.
- "All features" hub on the overview. It groups every console view, the scan, probe, workbench and diagnostics dialogs, the IQ, radio and traceback panels, and all 13 GeoQFH pages, with live queue, session and command counts. A test fails if a view or GeoQFH page has no entry.
- Receive-only raw IQ recording (`iq` command, hardware queue only) with a manifest and SHA-256, plus decoding of a recording to frames and an HTML report. Available from the satellite panel and as "Record IQ…" beside the scan buttons in GeoQFH.
- Generic spacecraft models (cubesat, smallsat, weather, comms, station) chosen per NORAD id from one data file, `satmodel.json`. Shown as a rotatable viewer in the satellite panel, as markers in the sky, overview and atlas, in GeoQFH Local 3D, Globe and antenna scenes, and in the IQ report, traceback dossier and orbit report. These are nominal bus shapes, not the actual spacecraft, and not to scale.
- GeoQFH opens inside the console workspace, next to Overview, SatNOGS and the other views (`?view=geoqfh`), instead of a separate tab. It loads on first use; "Open in new tab" remains. Picking a pass there still hands it to the scan form.
- Light, dark and automatic (follows the system) console themes, chosen with the header toggle and remembered per browser. GeoQFH keeps its dark scheme.
- Permanently delete a single trashed scan, delete one or all packed ZIPs, and empty the trash from the Sessions tab, each behind a confirmation. Trash entries show their size.
- Append-only audit trail (`sessions/.session-audit.jsonl`, mode 0600) for delete, restore, purge, empty-trash, ZIP deletion and sweeps. It records ids and counts only, never paths.
- Startup sweep that removes leftovers of interrupted maintenance operations (staging copies, partial ZIPs, session-less trash entries) without touching live work.
- Screenshots of the workspace, made from synthetic data ([docs/SCREENSHOTS.md](docs/SCREENSHOTS.md)).

### Fixed

- Objects with catalogue numbers from 100000 up (new objects since July 2026) were missing from the locator's CelesTrak catalogue because CelesTrak does not publish them as TLE text. The catalogue is now read as CSV. GeoQFH also reads their Alpha-5 numbers, so they match their transmitters.
- `/api/satellites/photo` answers 404 when a satellite has no catalog photo and 502 only when the upstream fetch fails (it returned 502 for both). The satellite radio panel text now says "generic spacecraft model" instead of "illustrative icon".
- Permanent delete and Empty trash no longer refuse scans that contain internal generation links (`analysis`, `reference`, `part-NN`). Links that leave the trash entry are still rejected.
- Doppler tracks are no longer drawn on an incomplete last sweep, which hid most measured traces.
- The console finds a Python that has the science packages, so predictions and traceback work after a standard macOS setup.
- Report publication works more than once on Windows. Windows cannot rename over a directory link, so every update of a report, a satellite cache or the meta-analysis failed there.
- Moving a scan to the trash or restoring it no longer fails when another program holds one of its files for a moment (seen on Windows), and a finished restore is not reported as failed because of leftover cleanup.
- The oversized-request test now sends the token and really reaches the size limit.

## 1.15.1 - 2026-12-19

Recommended patch release for v1.15.0. Includes every satellite-radio, QFH,
observatory and compressed-capture improvement from 1.15.0, plus the maintenance
and CI fixes below. See the [full release notes](docs/RELEASE_1.15.1.md).

### Fixed

- Serialize session-maintenance snapshots with worker completion and reservation release. Finished trash/package operations no longer appear interrupted or briefly reject the next operation with HTTP 409.
- Finish staging cleanup before publishing completion; cleanup failures are reported and no longer leave session maintenance permanently reserved.

### CI

- Cancel superseded branch and pull-request validation runs automatically, while keeping release tags in independent concurrency groups.

### Validation

- Three deterministic maintenance regressions cover cleanup ordering, terminal publication and cleanup-error recovery; the two race tests fail against the pre-fix implementation.
- The corrective commit passed all seven hosted jobs across Linux, Windows and both macOS architectures, including configured FFT backends, numerical fuzzing, builds and console smoke tests.
- Local fix validation: 1,161 tests and 112 subtests passed, one optional skip; 114 focused lifecycle/GUI tests and 50 Python 3.9.6 maintenance handoffs also passed.
- Release packages are built as a source archive and wheel, checked with Twine and installed separately for smoke testing; SHA-256 checksums accompany the assets.

## 1.15.0 - 2026-12-19

Feature release: satellite radio tools, integrated QFH previews, expanded observatory views and compressed scan recovery.
See the [full release notes](docs/RELEASE_1.15.0.md) for installation, compatibility and validation details.

### Added

- Receive-only experimental saved-IQ 2FSK/BPSK AX.25 packet decoding, NRZ/NRZI hypotheses,
  optional G3RUH descrambling, CRC-16/X.25 validation and JSON/KISS exports.
- NORAD-labeled illustrative satellite icons and optional catalog-derived photos with bounded caching and source metadata.
- Measured carrier-offset to radial-velocity calculator, including sign conventions, fixed-bias correction,
  acquisition timestamps and frequency uncertainty; optional tracking of a selected measured spectral line.
- Structured QFH geometry controls, exploratory 137.5/435 MHz starting scenarios and interactive draft
  wire and receive-lobe previews using the shared antenna profile.
- Main-GUI access to all seven recorded-evidence observatory views and direct links in automatic reports.
- Expanded Doppler evidence visualization with saved azimuth/elevation and range context, bounded gap handling
  and explicit distinctions between measured RF, fitted frequencies and predicted orbit geometry.
- Confirmed Empty trash operation with maintenance leases and validation of all entries before removal.

### Changed

- Automatic JSONL acquisition paths now use `.jsonl.gz`. Plain JSONL and legacy logical filenames remain supported.
- Gzip streams use bounded members for efficient live tail previews; GUI reads are cached against file identity and size.
- Calibration, experiments, spur analysis, telemetry, reports and frozen antenna associations share decompressed
  raw-evidence checksums so compression does not change the logical capture identity.
- Receiver discovery prioritizes the configured patched SoapyUHD module and refreshes stale native-telemetry caches.

### Fixed

- Superscan report generation no longer attempts to decode gzip bytes as UTF-8.
- Reanalysis discovers versioned scan virtual environments instead of overlooking their installed report packages.
- A later successful report for the same session resolves old report alerts without rewriting failed-job history
  or hiding acquisition failures. Resolved rows are labeled in the GUI.
- Gain qualification exposes the underlying receiver error when no gain qualifies.
- Removed unused imports and bindings and applied the CI-pinned Ruff formatting.

### Validation and limits

- Full local suite: 1,158 tests and 112 subtests passed, one skipped; 145 affected-path tests passed after lint cleanup.
- Static CI commands pass locally: Ruff 0.16.9 E9/F, required formatting, ShellCheck and JavaScript syntax.
- A retained two-hour, 18,331-record scan was regenerated into a 92-page report; 189 published artifacts verified.
- Packet decoding remains experimental: fixed declared baud, no FEC or spacecraft-specific telemetry parser,
  and no claim of on-air packet validation. Radial velocity is not orbital speed. QFH previews are receive-model
  scenarios, not impedance/coupling solutions or build-certified designs.

## 1.14.0 — 2026-12-14

The first tagged release of this fork since upstream 1.6.1. It covers everything since 1.13.0 (2026-11-15).

### Receiver console and runner

- Local browser workspace (`soapy_power_gui`): scan configuration, receiver probing, live spectrum and sampled
  IF waterfall, telemetry evidence, session history, report links and queued reanalysis.
- Supervised scans with pause, resume, retry, abort and repeat; the stop origin is reported, not `exit 130`.
- macOS launchd runner v2: scheduling, FIFO queue, cancel, time limits, heartbeat, runner and receiver leases,
  B200 USB diagnostics, satellite-database refresh without the receiver, GUI start and stop through the queue.
- Scan planner: band presets, custom bands, range hop scans over 70–6000 MHz, a plan preview with revisit time,
  LO coverage and disk checks.
- Expert measurement workbench, Visuals workspace with PDF page previews, 3D radio observatory, session atlas,
  session library (labels, archive, reversible trash, verified ZIP packages and import), request tracing and
  diagnostics.
- SatNOGS integration with a shared UTC clock, sky plot and offline world map; satellite traceback with GCAT
  imports; terrain horizon mask from Kartverket DTM/DOM and the GeoQFH observatory; QFH receive models; terrain,
  map context and sea surface in the sky view.

### Analysis and reports

- Satellite superscan: full-band plans at 2/4/8 MS/s with LO dither, automatic gain calibration, identification
  from SatNOGS and SGP4 Doppler, signal-format analysis, partitioned analysis of interrupted runs.
- Doppler post-analysis per candidate with mathematics pages and an interactive explorer; shared Doppler
  evidence gates and linked PDF navigation.
- Searches below the noise floor (trimmed means, blind de-Doppler search, guided stacks).
- Unknown-downlink locator: pass inversion and catalogue search with a blind check on listed satellites.
- Session synthesis across partitions: census, sky detection, link budget and receive pattern, transmitter
  statistics, persistent-line gain-step test, interactive atlas.
- Automatic reports for full-range, hop and superscan sessions with telemetry exports, 3D waterfalls,
  orbital context and atomic, hash-verified publication.

### Receivers and measurement

- bladeRF x40 + XB-200 receive support with dense per-center DC calibration.
- Typed telemetry, UHD chain metadata and reference-bound receiver models; receiver-quality guards.
- Direct-conversion spur model with inference, LO-harmonic mixing identification and a before/after demo;
  bias-free floor estimates and FDR peak detection.
- Automated 100–300 MHz experiments with SCPI source control and held-out model validation; terminated-input
  sessions and input comparisons.

### Release audit

See the [1.14.0 audit](docs/audits/RELEASE_1.14_AUDIT.md). In short:

- CI was red on `master` since 2026-12-02: lint and format errors, one Python 3.9 failure and 20 Windows test failures.
  All are fixed and every job passes.
- All text files are read and written as UTF-8 explicitly (675 call sites); report manifests use `/`
  separators and never record absolute paths, also for inputs on another drive; vendored browser assets keep
  their line endings so their pinned SHA-256 holds on every checkout.
- PDF contents links work with pypdf 6.17 and earlier.
- Map context: a provider refusal is reported as such and survives restarts; DTM ocean refinement follows the
  sea-level scenario.
- Documentation consolidated under [`docs/`](docs/README.md) with an [audit index](docs/audits/README.md);
  the old reStructuredText README became the [command-line reference](docs/CLI_REFERENCE.md).

## Earlier versions

Versions 1.7.0 to 1.13.0 are recorded section by section in the
[SDR architecture audit](docs/audits/SDR_ARCHITECTURE_AUDIT.md), with the
[execution](docs/audits/EXECUTION_AUDIT.md) and [runtime](docs/audits/RUNTIME_AUDIT.md) audits for 1.12.1 and
1.12.2. Versions up to 1.6.1 are the [upstream releases](https://github.com/xmikos/soapy_power/releases).

### Accuracy
- Doppler tracks in waterfall pages were drawn on the last sweep when that sweep was incomplete (`argmin` over a missing time). New reports place them correctly.
- Traceback reads the tracks a report measured (`observatory-source.json`): exact time at the middle of each dwell and unrounded frequency. Existing reports gain the traces the drawing error had hidden.
- Each candidate orbit now shows its error against the trace's own scatter, the best timing offset with its uncertainty, how often it stays first when the trace is resampled, and the offset from its listed downlink. None of these changes the order. Checked against simulated passes.

### Presentation
- Scan report opens with the satellites matched and a table of every signal, then the run, the parts, receiver health and files.
- Traceback report rebuilt: finding with reasons, figure, candidate table, sources and method; light, dark and print.
- Summary page shows what was found when; the passes page has an aligned table and labels that do not overlap.
- Console: receiver state before the feature list, compact feature list, satellite list under the atlas timeline, section links on the satellite page, larger small print.

### Audit: fixes
- Satellite predictions, traceback, terrain and preflight failed with "No module named 'numpy'" when the receiver setup had created `.venv-<python>` instead of `.venv`. Every worker now probes for a Python that has the modules.
- Waterfall parts are listed by their published link; hidden and superseded report generations no longer show up.
- Traceback evidence plot never drew: it read the candidates from the wrong level of `traceback.json`. It now shows offsets, residuals and the sky track with hover and keyboard readout.
- GeoQFH Sun position was up to 1° off (satellite.js `sunPos`), which affected the terminator, sunlit flags, Sun separation and solar noise. Replaced and checked against Astronomy Engine (0.01°).
- Atlas to GeoQFH hand-over failed once GeoQFH was open; it is now acknowledged and repeated until received.
- Atlas Traceback stopped comparing after the first job, and could compare a satellite against another satellite's trace. It now uses the trace the satellite's own detections fall on, or says there is none.
- Changing session kept the previous session's trace; importing a file kept the previous trace's origin; bands sharing a file name in different parts were confused.
- A picked trace's origin is now verified by the server against the capture instead of being repeated from the browser.
- Waterfall pages: left arrow widened the window instead of panning (new pages). Interrupted drags no longer stick in the waterfall, atlas and spacecraft viewer.
- A zero-RMS best fit reported "no eligible orbit".

### Audit: visualisation
- Doppler studio can show a recorded pass from the capture's own elements with the measured trace on top, and samples curves about once a second.
- World map: night and twilight shading, Sun position, tracks that run to the map edge at the dateline.
- Observatory: selected evidence no longer clips to white, axis labels keep clear of panels, range-plot times sit under the plot (new reports).
- Spacecraft viewer renders at display resolution without stretching; atlas mask gaps stay gaps.

### Traceback: measured traces, ranking, sources
- Traceback can use Doppler tracks measured in the session's own waterfalls (`GET /api/satellites/observed-traces`); each trace records its origin and the SHA-256 of the page it came from.
- Comparisons now return a descriptive ranking (rank, RMS ratio to best, separation tier). It is a fit-quality measure, not an identity probability.
- Dossiers and exported reports carry a source register (provider, role, link, snapshot, SHA-256) and method references.
- The Atlas "Traceback" action pre-fills the object and session and lists the traces.
- New waterfall pages store the exact time origin (`t_ref_unix`).
- Finished comparisons plot the observed trace against the three lowest-RMS candidates, with a table, residual CSV download and a Doppler studio link; the Waterfall view has a Traceback button for the band on screen.
- Automatic: opening Satellites for a session lists its measured traces and loads the longest; the Atlas Traceback action loads it and runs the comparison.
