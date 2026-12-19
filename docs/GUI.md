# Local receiver workspace

Start the optional browser GUI with Python 3.9 or newer:

```sh
python -m soapypower.gui --repo /path/to/soapy_power --sessions /path/to/soapy_power/sessions
# Installed package entry point:
soapy_power_gui --repo /path/to/soapy_power
```

On macOS the installed runner can start it detached from any shell or remote session: `bash tools/macos_runner/queue.sh scan --gui start --wait 60` (and `--gui stop`; `--gui-port N` for another port). It runs the repository's GUI with the runner's Python, writes `sessions/gui.pid` and `sessions/gui.log`, reports an already running server instead of starting a second one, and never opens the SDR.

The server binds only to `127.0.0.1:8765`. Use `--port` to change the port or `--no-browser` to avoid opening a browser. Viewing saved sessions needs no native SDR bindings and does not probe a device. The frontend uses bundled assets, with no network service or frontend build dependency.

Acquisition and report generation use the existing macOS launchd runner. Install it using `tools/macos_runner/install.sh` as described in the runner documentation. If it is unavailable, the GUI remains a report viewer. Choose **Probe receiver** to explicitly queue a hardware probe. Do not run another capture process concurrently outside the runner.

**Runner queue** lists pending and scheduled requests (start time, series occurrence), the running job and recent results with a readable outcome, for example "B200 not found on USB. Check the USB cable, hub and power" or "Stopped at the 7200 s time limit". A failed, expired or interrupted job from the last six hours is also shown as an alert above the workspace until dismissed. **Cancel** removes a pending request (or every remaining occurrence of a series); for a running job it asks the runner to stop it, gracefully for supervised satellite captures.

The scan dialog can start a scan now, at a time (this Mac's local time) or after a delay, and repeat it every 1–24 hours for a number of occurrences. A one-off scheduled scan is skipped if it cannot start within 30 minutes; an occurrence of a series is skipped if it cannot start within one interval. Scheduled scans can be added while the runner is busy; immediate scans still wait for an idle runner. Scheduling needs runner v2 (see [EXPERIMENTS.md](EXPERIMENTS.md#macos-hardware-runner-launchd)).

The configuration dialog supports Ettus satellite, hopscan, full-range, baseline and experiment-suite workflows, and the bladeRF + XB-200 survey profile. Its settings map to the existing queue interface. RTL-SDR acquisition is not exposed by this runner. Some workflows run multiple captures: the dialog explains duration semantics. Antenna and termination selections document the actual physical connection; they do not switch physical loads.

### Scan options and the plan preview

| Workflow | Options |
| --- | --- |
| Satellite bands | Band plan: eight presets (VHF/UHF, narrow, weather, amateur, L-band, S-band, GNSS, all) or **Custom bands** (MHz ranges such as `137-138, 435-438, 1698`; a single frequency means ±50 kHz). Sample rate 2/4/8 MS/s, LO dither 0/150/300/500 kHz, dwell 0.25/0.5/1/2 s per hop, gain automatic or 0–76 dB, 30 s to 4 h. |
| Range hop scan | Any range within 70–6000 MHz (presets: 140–150 reference, FM, aeronautical, weather satellites, 2 m, marine VHF, 70 cm, SRD 868, L-band MSS, 2.4 GHz ISM) at 2/4/8 MS/s, dwell 0.25–2 s, gain 0–70 dB, 30 s to 4 h. The raw file is `scan_LO_HI.jsonl` (`scan_140_150.jsonl` for the reference range). |
| Full range, baseline, suite, bladeRF | As before, up to 1 h. |

For satellite and hop scans the dialog shows a **plan preview** that updates as the settings change (`POST /api/scan-plan`, nothing is queued): the number of hops, the revisit time per band, the sweeps the run will see, the covered bandwidth and the minimum number of LO views, the raw data, the free disk space and the wall time including automatic gain. A strip draws every band with its trusted hop windows and colours each frequency by its LO views (two or more, one, none); a table lists width, hops and the share of each band seen from two LOs. The timing and size are measured on the completed scans at the same sample rate (median over up to 40 sessions) and modelled otherwise. The dialog warns when a band would be seen fewer than twice, when a pass would get fewer looks than Doppler tracking needs, and when a series of repeats will not fit on the disk; it refuses a scan whose raw data plus the 2 GB reserve exceed the free space. The runner applies the same estimate again before RF starts.

**GeoQFH hand-off.** In GeoQFH (`/geoqfh/`), *Scan the selected pass with soapy_power…* (Mission) or *Scan selected pass…* (Passes) opens this dialog prefilled: a custom satellite band around the satellite's catalogued downlinks with the pass's maximum Doppler shift plus 10 kHz, a start 2 minutes before AOS and a duration that ends 1 minute after LOS. A banner names the pass. Nothing is queued until the operator reviews the settings and starts the scan.

Saved session history links to original reports and can queue reanalysis for superscan/hopscan sessions. Receiver quality shows the latest frame's delivered-IQ headroom, RFIC temperature, LO lock, continuity and RF validity. Unknown evidence remains unknown. These values do not establish calibrated absolute power, noise figure, or phase calibration.

The spectrum is a max-pooled relative PSD preview of the latest saved LO visit. Masked or missing samples remain gaps. The IF waterfall collects up to 60 visits while the page is open, preserves their actual acquisition time intervals and leaves unsampled time blank. Different rows may have different RF centers. It is not a full RF waterfall or a reconstruction of an entire historical scan; open the generated report for that analysis. The history resets when sample rate, bin count or gain changes. RF bin spacing is displayed separately from the FFT window's effective noise bandwidth.

Confirmed credited time and records come from saved manifests/reports. During acquisition a separate live span estimate may be shown; it is not yet qualified and may contain outages. Abort is offered only for supervisors that advertise stop-request support. An abort request terminates the child capture, validates and preserves its accepted prefix, and lets the runner generate a partial report. Aborting does not imply the requested duration was completed. Other workflow versions must finish through their existing controls.

The satellite workflow behind the scan dialog (band plans, rate pilot, gain selection, supervision, analysis and identification rules) is described in [SUPERSCAN.md](SUPERSCAN.md).

Keep the GUI local. Its actions use typed validation, a per-process request token and local Host/Origin checks; report HTML runs in a sandbox. No transmit or firmware-writing controls are provided. Close the server with Ctrl-C; this does not terminate independently queued runner jobs.

## Session atlas

**Atlas** in the toolbar, or **Atlas** next to a report in the session list, opens the selected run's
[session synthesis](SUPERSCAN.md#session-synthesis-the-whole-run) inside the console. It is read-only: it
never queues, tunes or changes anything.

- **Heads-up tiles:** run length, satellites heard, how often a sweep found them, passes heard, the
  range slope, the receive-pattern dip, TLE timing, persistent lines (receiver spurs or antenna) and the
  unknown-downlink verdicts. Each tile opens its synthesis page.
- **Timeline:** frequency against UTC per band, with partitions and gains marked. It shows tracks
  coloured by attribution or locator verdict, events, persistent lines, and satellite detections and weak
  peaks. Attributions the locator rejects are drawn hollow.
  - A crosshair readout shows the cursor time, partition, band and frequency.
  - Hovering a mark shows its details; clicking pins it in the readout.
  - Drag to zoom (a tall box also zooms that band's frequency). ⌘/Ctrl + wheel zooms, Shift + wheel pans,
    and a double-click shows the whole run.
  - With the timeline focused, the keys are ← → (pan), + and − (zoom), 0 (whole run), N and P (the
    selected satellite's passes) and Esc (clear).
- **Overview strip:** the whole run, with detection density and the visible window. Drag it to move the
  window.
- **Sky:** the passes in the visible window, with the elevation mask. Rings mark where each satellite was
  at the cursor time, so sweeping the timeline moves them across the sky.
- **Satellites heard:** click a satellite to highlight it and step through its passes. **Find** takes a
  satellite name, a NORAD number or a frequency in MHz (which marks that frequency in its band).

Band and layer chips filter the view; the layer choice is remembered in the browser. The atlas follows
the selected session. A regenerated report reloads it and keeps the zoom. Reports made before the
synthesis show why there is no atlas and offer **Generate report**. `GET /api/atlas?id=SESSION` returns
the atlas (`atlas.json`, or the data in `atlas.html` for older reports) with the synthesis summary; the
console fetches it once per report generation.

## Pause, resume, abort and retry

Controls are driven by the selected session's advertised capabilities. Updating this checkout does not retrofit controls into a supervisor already running. New supervised satellite captures advertise `control_version: 1`; older stop-aware supervisors offer Abort only. Pilots/calibration before the supervisor starts, and other workflows, do not offer live pause/retry. Abort is a capture operation; closing the GUI server is not an abort.

| State | Available operation | Result |
| --- | --- | --- |
| Running, control v1 | Pause | Terminate and reap the RX child, validate its accepted prefix, acknowledge the request and enter Paused. |
| Paused, control v1 | Resume | Reopen RX in a new attempt, preserving current gain and remaining accepted-time budget. |
| Running or Paused, control v1 | Retry attempt | Preserve accepted records and reopen RX in a new attempt. A paused session becomes Running. |
| Running or Paused, stop-aware | Abort | End capture with `cancelled` state, preserve accepted records and run available partial reporting. The job is shown as *Aborted from the GUI at hh:mm:ss UTC after n of m min; accepted data kept*, not as a failure. |
| Finished, idle runner, supported original request | Repeat scan | Queue a fresh session using the original requested settings and duration. No previous evidence is overwritten. |
| Finished superscan/hopscan, idle runner | Generate report | Rebuild analysis from the saved data, without acquiring RF. |

Pause closes the acquisition stream rather than suspending a process with live USB buffers. The supervisor stays alive and reserves the runner. Time spent paused is recorded separately and does not count toward qualified scan time. Resume starts a new partition; it cannot guarantee phase continuity or a coherent RF timeline across the interruption. Automatic gain backoff already applied by the supervisor is preserved on resume/active retry. Repeat scan instead uses the original **requested** configuration and reruns the normal pilots/gain selection where configured.

Pause, Resume and Retry requests have unique IDs and are acknowledged in `captures.json`. The GUI shows a pending message and disables conflicting requests until acknowledgment. Expand Control history to inspect acknowledged operations and their accepted-time totals. Abort takes priority even when another request is pending. The supervisor checks requests while acquiring, while paused and during retry backoff; terminating a nonresponsive child can require the bounded five-second termination grace period. Prefix validation and reporting may take longer with large files. Do not infer that a click has completed the transition until the acknowledged state appears.

The accepted prefix of every interrupted attempt remains separate, with original raw/log files preserved. Complete but malformed or unqualified records still fail validation. Manual boundaries do not spend the automatic attempt budget, do not lower gain automatically, and do not credit unsampled gaps. A trailing interrupted JSON fragment is retained in the raw file and excluded from the accepted partition.

For new runner sessions, `request.plist` records the typed acquisition request. For older sessions, Repeat scan can recover a matching archived runner request through its status record. Custom plan arguments, overflow experiments, unsupported options, missing requests and unsafe paths are rejected rather than approximated. Repeat uses the full requested duration, not the previous remaining duration. Check the confirmation summary and physical RF connection before starting it. The backend refuses new queued work while the runner is busy.

## Troubleshooting

- **Read-only view:** verify the runner installation and selected `--repo` / `--sessions` paths. Hardware probing is explicit.
- **No Pause or Retry attempt:** the selected capture does not advertise the new protocol, or it has finished. Start a new supervised satellite scan to use these controls.
- **Waiting for acknowledgement:** the supervisor is closing/validating an attempt, or may no longer be alive. Inspect the acquisition log and runner status; the GUI never kills an arbitrary PID to force a transition.
- **No Repeat scan:** original supported settings are unavailable. Use New scan to configure an explicit request.
- **Report failed after Abort:** there may be no qualified records to report. Inspect the retained log and evidence; cancellation does not turn an empty capture into a valid measurement.
- **Browser kept open across a server restart:** reload for updated assets. Existing frontend versions may have an expired request token; the current frontend can refresh a changed token before retrying a request rejected with HTTP 403.

## Developer/API contract

All POST endpoints require the local Host, a matching Origin when provided, `Content-Type: application/json` (except the ZIP import documented below) and the per-process `X-CSRF-Token` from the workspace page. `/api/pause`, `/api/resume`, `/api/retry`, `/api/abort` and the compatibility alias `/api/stop` accept exactly `{"session":"superscan-YYYYMMDD-HHMMSS"}`. Only `/api/retry` can queue a fresh acquisition for a finished session; pause/resume/abort never enqueue hardware work. Validation errors use HTTP 400; pending/busy conflicts use 409. A successful control response means the request is durably written, not that the hardware transition has already finished.

The supervisor reads an atomically published `control-request.json` with version 1, a 32-character lowercase hexadecimal ID and action `pause`, `resume` or `retry`. `captures.json.control_ack` identifies the last acknowledged command, and `controls` records acknowledgments and credited time, including the final abort event. The abort event names who asked (`requested_by`: `gui`, `runner`, or `unknown` for an older or empty `stop-request.json`) and when (`requested_utc`); the scan-set report lists it under failure findings. The supervisor still exits 130 after an honoured stop request; `run_session.sh` reports that as `RESULT=superscan_stopped;BY=…;AT=…;KEPT_S=…;REQ_S=…` with exit 0 when the report was built, and exit 130 without a stop request as `superscan_interrupted`. Every acquisition control request (abort, pause, resume, retry, cancel, scan, report, probe) is logged in `gui.log` with the session or job and the client's User-Agent. Abort events have a null request ID; `control_ack` continues to identify the last protocol command. Abort uses the existing sticky `stop-request.json`, which takes priority. These files are local operator control, not an API for unrelated programs to modify during a scan.


## Process ownership, buffering and failure recovery

See [the GUI and runner audit](audits/GUI_AUDIT.md) for corrected findings, exact buffer/concurrency bounds, crash recovery and deployment instructions. The console shows runner job state and distinguishes an interrupted supervisor from the immutable recorded acquisition status. Disconnected or stale snapshots disable mutations. A submitted action may remain pending while the supervisor closes and validates an attempt.

The interface is a local instrument console: acquisition totals, latest qualified/unqualified record, sampled IF history, receiver evidence and a session/control log. Preview masks and missing time remain blank. The display history is bounded and remains in the server while sessions are being polled; it is not the full raw archive.

Daemon-managed runtime diagnostics rotate in `gui.log`, with startup failures in `gui-startup.log`. Metadata in `gui-service.json` verifies the process instance; `gui.pid` is a compatibility file, not sufficient authority for signalling a process. Install/update the launch agent with `tools/macos_runner/install.sh --no-probe` while the runner is idle. Existing queued GUI lifecycle requests run serially; use `python -m soapypower.gui_service` for independent GUI start/status/stop.

## Expert workbench

The **Workbench** button opens the advanced interface described in
[GUI_WORKBENCH.md](GUI_WORKBENCH.md). It exposes acquisition, calibration,
telemetry, experiments, phase/noise analysis and measured spur diagnostics
through typed controls generated from the actual CLI parsers. Validate and
review the plan before queuing it. Outputs go into new `expert-*` sessions.

Satellite catalog, pass planning, target preparation and frame-time spectrum/waterfall predictions are documented in [SATNOGS_GUI.md](SATNOGS_GUI.md).

## Satellite tracking

Open **SatNOGS** for the shared UTC clock, azimuth/elevation plot and offline world
map. **Live UTC** tracks current predicted geometry; select a pass, play/pause,
change speed or scrub to simulate it in both views. Pass-table times are UTC.
The header labels simulation explicitly. Receiver controls and recorded spectra
keep their acquisition time. See [the satellite guide](SATNOGS_GUI.md) for clock
synchronization, observer setup, stale geometry, orbit limits and map attribution.

The satellite view adds per-downlink selection, configurable target duration,
pass search/pagination and connection recovery status. Catalog **Track live**
prioritizes a selected NORAD in the bounded world map. Observer changes invalidate
a reviewed target, so prepare it again before queuing. See the
[selection and review workflow](SATNOGS_GUI.md#selection-reconnect-and-review-workflow).

**GeoQFH** in the toolbar opens the integrated observatory in a new tab, and
**Elevation mask · terrain horizon** in the SatNOGS panel downloads Kartverket
terrain on this host, computes the 360° horizon and publishes it with the
observer. Changing the mask, like moving the observer, invalidates reviewed
targets. See [terrain horizon mask and GeoQFH](HORIZON_GEOQFH.md).

Automatic reports now include all-record telemetry exports, feature inventories,
telemetry plots and measured-dwell waterfall previews. Full-range sessions support
GUI report regeneration without reception. See [automatic report and waterfall
behavior](audits/AUTO_REPORT_AUDIT.md).

Automatic JSONL acquisition paths use `.jsonl.gz`; plain `.jsonl` files remain
supported. Readers resolve legacy manifest names to compressed evidence when
needed, and raw evidence checksums refer to decompressed JSONL bytes. Report
retries search the installed versioned scan environments as well as the legacy
`.venv`. A successful later report for the same session resolves the old report
alert while preserving its original failed job, exit code and recovery link.
Acquisition failures remain failures even when a partial report succeeds.


## Session library and transport

The Sessions panel now manages the same session directories used by the runner and
reports. Search by ID, label or status; choose Current, Archived or All sessions.
The snapshot indexes the latest 1,000 sessions. Archiving sets a metadata flag; it
does not move captures or change report URLs. Label and notes are saved atomically
in `session-info.json`, separately from acquisition manifests.

**Move to trash** moves the whole session into `.session-trash/<operation-id>/`.
Restore returns it to its original name and refuses collisions. **Empty trash**
requires confirmation, rejects links and unexpected entries before deleting
anything, and permanently removes all trashed sessions under the same admission,
guard and lease checks as other maintenance actions. No purge runs automatically.
Session maintenance refuses active captures, report
leases and busy runner/receiver leases. File operations run in a background
worker with persistent progress and failure status, without opening a receiver.
Package/import jobs support cooperative cancellation before publication. Completed
publications remain valid if cancellation arrives too late. Interrupted operations
are identified after a server restart; retry them explicitly.

**Pack selected** produces a ZIP in `.session-packages/` with a versioned
`session-package.json` inventory and a SHA-256 checksum for every file. Download
uses normal HTTP range support. Raw captures, reports, metadata and internal
linked files are included; lock files and pending control requests are omitted.
External links and cyclic links fail packaging explicitly rather than exporting
unrelated host files or making an incomplete package. Packaging verifies that
source files did not change while being read. Historical report generations are
included, so disk estimates count those files and dereferenced links.

**Import package** uploads a ZIP, verifies its inventory, sizes and checksums in a
staging directory, and publishes only after every file passes. Existing sessions
are never overwritten. Only version-1 soapy_power packages are accepted; arbitrary
ZIP reports are not imported as sessions. Absolute/traversing paths, duplicate
members, links, encrypted or special files and inventory mismatches are rejected.
Limits: 16 GiB compressed package/upload, 256 GiB expanded data, 100,000 files, and a 256 MiB free-space
reserve. Imported sessions become ordinary saved sessions with their reports and
visualizations. Local observer information is included if it belongs to the
exported session.

The **Visuals** workspace opens the selected session's published images, animations,
PDF pages, interactive HTML reports and data exports. It works across scan modes,
legacy sessions and Workbench artifacts. File search and type filters cover the
whole indexed catalog before pagination, with 200 files per page and a 5,000-file
catalog bound (a visible `+` indicates truncation). Regular session polling still
includes only the first 200 assets. Hidden report generations and unpublished
drafts are excluded; their published aliases remain accessible.

Report publication revisions invalidate stale catalogs and refresh changed files.
Visible catalogs recheck at most every 15 seconds even when the session status
stays unchanged. Refresh preserves the current page; removed pages clamp to a
valid page. Session changes cancel pending previews and linked file selection
survives the transition. **Browse all report files** opens the complete catalog
from the Session library.

Only the selected file loads. Image controls provide fit, 1:1, 10–800% zoom and
native fullscreen where supported. Left/right keys select adjacent files;
plus/minus zoom and zero fits when the stage has focus. Normal polling retains
the selected file and zoom. Atlas figure links and Session exports open this
viewer; Ctrl/Meta-click and **Open original** preserve direct access.

PDF previews render one page on demand through optional Poppler (`pdfinfo` and
`pdftoppm`), including browsers without a native PDF plugin. Page controls select
any page; fit and zoom apply to its raster preview. The original PDF preserves
vector content and full print resolution. Limits are 512 MiB input, 2 simultaneous
renders, 10 s metadata / 30 s page deadlines, 2,400 px longest edge, 32 MiB output
per page and a six-page / 32 MiB aggregate memory cache. Document page counts
are cached for up to 32 document revisions. Rendering uses temporary files and never
writes into a capture or report. If Poppler is absent, the UI explains how to open
the original. PDF zoom persists between pages, failures show a retry action, and
page controls wait for a valid response. Interactive HTML stays sandboxed and
unloads when leaving Visuals. CSV/JSON/JSONL/text/log previews read at most
256 KiB; NPZ/NPY artifacts offer original download and Workbench access.
An atlas appears when synthesis data exists; modes without synthesis retain their
own reports and plots. Main scan controls reflect actual supervisor capability;
unsupported pause/retry operations remain unavailable. Saved-frame previews use
mode-specific raw files and hide both masked and estimated bins.

Scan configuration offers **Save setup** and **Load setup**. This is a browser-local
setup, including device, workflow, bands/range, gain and bladeRF procedure. Old
start times and repeating schedules are intentionally omitted; loading settings
never queues acquisition. Workbench continues to expose the CLI command catalog,
including receiver-specific procedures and offline analyses.

All session mutations use authenticated, CSRF-protected POST requests:
`/api/sessions/save`, `/api/sessions/action`, `/api/sessions/cancel` and
`/api/sessions/import`.
The first two accept JSON; import is the explicit `application/zip` exception to
the JSON API and requires a bounded Content-Length. Package downloads use
`/api/sessions/package?id=<operation-id>`. Operation status and trash entries are
included in `/api/state.storage`. Maintenance never deletes queued requests or
implicitly resumes imported acquisitions.

## Front-page workspaces

The front page opens on **Overview**, with acquisition totals, the selected
session's controls, the spectrum/waterfall and receiver quality. **Sessions**,
**Queue**, **Atlas** and **SatNOGS** each have a dedicated view rather than sharing
one long scrolling page. The navigation indicates the current view; browser
Back/Forward and `?view=sessions`, `?view=queue`, `?view=atlas` and
`?view=satellites` work without queuing anything or changing the receiver.
Workbench and GeoQFH remain available from the toolbar. Canvas views redraw when
opened after being hidden. The global clock keeps its existing live/playback
meaning across views.

Static report figures are available through explicit original-resolution links,
not cropped thumbnail strips. Session files are grouped into Reports, Figures
and Data exports, with PNG/PDF alternatives paired where they share a filename.
Links stay stable during polling. The Atlas figure list is collapsed by default;
opening the Atlas does not automatically download the static PNG pages. Saved
image files and report artifacts are unchanged. Empty instruments use a more
compact layout until a complete saved frame is available.

Spectrum prediction labels use collision checks and bounded label lanes. Additional
predicted positions retain their marker lines with a count directing operators to
SatNOGS; names do not overlap each other or extend past the plot boundary.

## Spectrum inspection and Overview sky model

Overview now has display-only controls for peak markers, predicted downlinks,
max hold, freeze/resume and frequency zoom. Drag horizontally to select a zoom;
Ctrl/Command + wheel or +/− changes its width. Double-click, 0 or Escape resets.
The pointer readout describes a bounded preview bucket, not a new acquisition.
The API retains the original raw-bin frequency of each bucket's maximum, so peak
annotations are not incorrectly assigned the bucket centre frequency.

The preview still has at most 600 points; its line is a peak-preserving overview,
not a replacement for the original FFT. Every bucket containing a masked,
estimated or nonfinite bin stays unavailable. Shaded gaps remain gaps. The
median is the median of preview maxima, not a calibrated noise-floor estimate,
and local maxima are labelled preview peaks, not identified transmitters or a
measured SNR. Level units remain those of the saved record. The raw resolution,
raw/preview bin counts, source filename and frame age are displayed explicitly.

Max hold is limited to compatible session, frequency axis, qualification, unit
and receiver/DSP context. A context change resets it. An unavailable current bin
cannot be filled from an older held value. Spectrum zoom does not crop or relabel
the full-width IF waterfall. Freeze holds only this browser's spectrum,
waterfall, associated receiver readout and the prediction reference available at
the time; acquisition and confirmed session totals continue normally. Resume
returns to the latest record. Changing session clears the frozen state. An active
scan whose latest record is more than ten seconds old gets a stale-record badge;
completed captures are labelled recorded frames rather than stale live streams.

The new interactive unit sky dome is available directly in Overview. Drag or use
arrow keys to rotate it; Home/Reset view restores the camera. Select a point or
use the keyboard-accessible satellite selector. Readouts include azimuth,
elevation, slant range, range rate, transmitter-specific predicted Doppler and
receive-centre frequency. The dome radius represents direction only, not range
or orbital altitude; below-mask geometry is not counted as visible. Drawing is
bounded to 48 objects and pauses offscreen, in another workspace or while the
browser is hidden. Native propagation remains in the bounded SGP4 worker.

The geometry clock is explicit. **Live UTC** uses the synchronized host UTC,
current observer and rolling current catalog geometry, even if the separate full
tracking view has a playback clock. **Recorded frame** uses the midpoint of the
displayed acquisition and its reference/horizon. Clicking a frame prediction
selects its satellite/transmitter and switches the dome to Recorded frame.
Selecting or rotating the model never queues, pauses or retunes RX. The full
tracking workspace remains available through Open full tracking.

Recorded-frame curves cover the receiver's 1 MHz–10 GHz GUI envelope independently
of the SatNOGS browsing frequency filter, with the existing orbit/response budgets.
The cache key includes that scope. Frame curves include slant range and are
rejected if propagation is nonfinite. Geometry is interpolated only inside its
exported interval; expiry, unknown/naive timestamps, missing observers/references
and budget limits are reported rather than extrapolated or silently substituted.
Frequency proximity, PSD peaks and predicted satellite positions do not establish
reception, identity or measured antenna pointing. Original capture files and
report/calibration data are unchanged by all Overview controls.

## Stop acknowledgement and report phases

The queue distinguishes **stopping**, **finalizing** and **reporting**. A stop
request stays visible while RX preserves accepted records. Once the supervised
capture acknowledges closure, the UI says RX stopped and identifies partial
report generation. Acquisition, paused and setup phases are also explicit.
Completed job results retain their actual exit and stop outcome; viewing a
legacy job never rewrites persisted status or assumes a report completed.

The runner gives acquisition shutdown `SPR_RUNNER_GRACE` seconds (default 900),
then starts one separate `SPR_RUNNER_REPORT_GRACE` budget (default 1800) once a
supervised capture is closed. This avoids spending report time on capture
finalization. Both budgets remain bounded and retain TERM/KILL escalation.
Runner status records phase, session, stop acknowledgement, accepted/requested
time and report timing. A new runner invocation reads updated runner code;
restarting the GUI does not interrupt an existing runner or RF process.

## Automatic report file coverage

Full-range automatic reports group links to generated interactive pages, PDFs,
animations, figures and data/diagnostics, including nested telemetry and spur
exports. Only existing files are linked, and filenames are HTML-escaped and
URL-encoded. Raw-input reports also produce PDF versions of measured-dwell
waterfalls and merge these into the combined report. Requested PDF generation
fails publication if no PDF pages were produced. Summary metadata lists available
animations and capture-preview PDFs separately from the request flags.

Capture-preview regeneration replaces its managed section, preserving unrelated
report content. Historical saved reports are not rewritten when the GUI updates;
new report generations use the new links and figure coverage.

## Execution diagnostics and tracing

Open **Diagnostics** in the footer to inspect recent HTTP requests. The dialog
shows route, UTC completion time, HTTP status, elapsed milliseconds, trace ID and
job/operation ID where applicable. Errors, disconnects and requests taking at
least one second are highlighted. Turn off **Live updates** to inspect a fixed
snapshot; **Refresh** still reads one snapshot. The dialog refreshes at most once
every five seconds while open, and stops requesting data when closed or hidden.
**Copy diagnostic summary** copies the diagnostic snapshot with the selected event filter applied.

Every handled response includes `X-Trace-ID`. A valid client-supplied 32-character
lowercase hexadecimal ID is honored; otherwise the server generates one. This is
separate from `X-Request-ID`, which continues to govern POST deduplication.
Client errors include the trace ID when available. A timed-out request may still
complete later; its trace may appear later or be absent if it never reached the
server. Worker-capacity rejections
also carry a generated trace ID, without parsing the rejected request. Unexpected
handler exceptions return a correlated 500 response where no headers have been
sent; interrupted responses remain marked as disconnected. No failed action is
automatically retried: refresh job state before deciding what to do next.

`GET /api/diagnostics?limit=256&session=<id>` exposes the same local diagnostic
snapshot. Retention is 256 events in memory; counters cover the current web-service
instance. Successful health and diagnostic reads are excluded, but failed reads
remain traceable. Query values, request bodies, tokens, observer coordinates,
User-Agent strings and report file paths are absent from this trace data. Request
IDs and job IDs are execution references, not authentication secrets. Failed,
slow and POST requests also emit `http_trace` records to the existing rotating
GUI log (2 MiB per file, two backups when service logging is configured).

The selected report publication is shown separately. New manifests record a
random generation ID, build start/completion UTC, build duration, hashed-output
file count and logical byte total. The duration includes input/output hashing and
rendering after writer-lock acquisition, and excludes final fsync/publication.
Counts exclude the root manifest itself. `report_bundle.py verify` validates the
new counts against the output inventory; older manifests remain supported. The
GUI displays recorded metadata without rehashing a large report during polling.
Historical reports gain this metadata only when regenerated.

Visualization discovery now bounds directory enumeration before sorting: 50,000
visited entries, depth 64 and 5,000 indexed files. Reaching a bound is reported in
the catalog and subtitle, including when fewer than 5,000 supported files were
found. Cyclic and external links remain excluded. Preview requests have a
45-second deadline with an explicit retry action. Loading uses an accessible busy
state and a subtle progress line; reduced-motion preferences disable its movement.
Changing PDF pages preserves zoom and starts at the top of the new page.
