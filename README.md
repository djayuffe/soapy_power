# soapy_power

Receive spectrum measurements with SoapySDR, inspect receiver telemetry, and generate reproducible reports. This fork adds guarded acquisition, calibration tools, artifact analysis, a recovery supervisor and a local browser workspace.

Supported SoapySDR devices include RTL-SDR, bladeRF, Ettus/USRP, Airspy, SDRplay, HackRF and LimeSDR. Features depend on the device and driver. The **macOS GUI runner currently exposes Ettus B200/B200mini and bladeRF + XB-200 workflows**; it does not expose every CLI device or calibration command.

Changes per release are in the [changelog](CHANGELOG.md); every guide and audit is listed in the [documentation index](docs/README.md).

Latest release: **[v1.16.0](https://github.com/djayuffe/soapy_power/releases/tag/v1.16.0)** ([release notes](docs/RELEASE_1.16.0.md)).

![All sessions: matched satellite passes in 3D](docs/images/all-sessions.webp)

| Session atlas | Interactive waterfall |
|---|---|
| ![Session atlas](docs/images/atlas.webp) | ![Interactive waterfall](docs/images/waterfall.webp) |

The pictures show synthetic data. There are more in [screenshots](docs/SCREENSHOTS.md).

## Install

Install SoapySDR, its Python bindings and the driver for your receiver separately, then install this checkout in the Python environment that can import those bindings:

```sh
python -m pip install .
# Optional FFT backends:
python -m pip install '.[fft]'
# or: python -m pip install '.[fftw]'   # not on Intel Macs: the pyFFTW 0.15.1 x86_64 wheel crashes on import
```

Core CLI metadata requires Python 3.6+. The GUI and the validation matrix require **Python 3.9+**. Automated reports have additional dependencies documented in [development](docs/DEVELOPMENT.md) and the runner scripts. The source GUI's saved-result viewer uses the Python standard library and bundled browser assets; viewing results does not open an SDR.

## Open the local workspace

From the checkout:

```sh
python -m soapypower.gui --repo /absolute/path/to/soapy_power
# Installed entry point:
soapy_power_gui --repo /absolute/path/to/soapy_power
# Separate data location; leave browser opening to the user:
soapy_power_gui --repo /absolute/path/to/soapy_power \
  --sessions /absolute/path/to/sessions --no-browser
```

With the runner installed, it can also start the workspace in the background (no SDR access; log in `sessions/gui.log`):

```sh
bash tools/macos_runner/queue.sh scan --gui start --wait 60   # --gui stop ends it; --gui-port N for another port
bash tools/macos_runner/queue.sh list                         # queue, schedule and recent results; cancel <id|series|all>
```

Open **http://127.0.0.1:8765**. The server binds only to loopback; `--port` selects another port. On macOS, install the existing launchd runner with `tools/macos_runner/install.sh` to enable queued acquisition. Read that script's setup instructions before installation. Without a loaded runner, the GUI remains a saved-result viewer. Update legacy launch-agent installations with `bash tools/macos_runner/install.sh --no-probe` while idle.

The workspace provides scan configuration, receiver probing, latest spectrum and sampled IF waterfall, headroom/temperature/LO-lock/continuity evidence, session history, report links and queued reanalysis. Defaults are starting points, not universal optimum settings. Select the input that actually matches the connected antenna or termination.

The scan dialog offers focused 137/435 MHz and broader satellite plans plus custom bands, range hop scans anywhere in 70–6000 MHz, 2/4/8 MS/s, LO dither, dwell per hop, gain 0–76 dB or automatic, and runs of 30 s to 4 h. A live plan preview shows hops, revisit time, LO coverage, raw data and free disk before anything is queued, and refuses scans the disk cannot hold. GeoQFH can hand a selected pass to the dialog. See [scan options](docs/GUI.md#scan-options-and-the-plan-preview) and [band presets](docs/SUPERSCAN.md#band-presets).

### Scan controls

| Control | Behavior |
| --- | --- |
| **Pause** | Close the supervised RX child, validate its complete records, then hold the session with the receiver stream closed. |
| **Resume** | Reopen acquisition in a new partition, using the remaining accepted-time budget and current supervisor gain. |
| **Retry attempt** | Preserve the current accepted prefix and immediately reopen the supervised receiver. It does not reset credited time. |
| **Abort** | End acquisition, retain qualified data and let the runner generate an available partial report. |
| **Repeat scan** | Queue a fresh session using the original supported request settings. Confirm the physical input still matches. |
| **Generate report** | Reanalyze a finished superscan/hopscan session without acquiring new RF data. |

Pause, resume and active retry require a **new supervised satellite scan** advertising control protocol v1. They are not offered for older supervisors, setup/gain pilots, unsupervised hopscan or full-range/bladeRF workflows. Abort also works with the earlier stop-aware supervisor. Repeat scan requires recoverable typed request settings and an idle runner. Unsupported/custom requests require configuring a new scan explicitly.

Requests remain pending until the supervisor acknowledges them. Abort takes priority over pending pause/resume/retry. The runner stays reserved during a pause; it does not start another hardware job. Manual control boundaries retain separate attempt files and do not spend the automatic retry budget. Do not run an independent capture concurrently outside the runner.

See [the GUI guide](docs/GUI.md) for exact state transitions, supported workflows, telemetry interpretation and troubleshooting.

## What the console and reports provide

### Reports and analysis

- **Superscan Doppler post-analysis** per candidate: transmitter offset, oscillator drift and TLE timing fitted on SGP4 geometry, the full az/el trace from AOS to LOS, observed against predicted extremes, an extreme-Doppler page, a mathematics page (de-Dopplered waterfall and matched-filter stack, χ² landscape with confidence regions, residual tests) and an interactive Doppler explorer. See [Doppler post-analysis](docs/SUPERSCAN.md#doppler-post-analysis).
- **Unknown-downlink locator**: moving signals that no listed transmitter explains get a pass inversion of the Doppler curve (TCA, altitude, maximum elevation, carrier) and a search of the whole element catalogue, with verdicts from located to uncatalogued. See [Unknown downlinks](docs/SUPERSCAN.md#unknown-downlinks-where-is-the-satellite).
- **Session synthesis** of a whole run across partitions: a census on one clock, where in the sky satellites are heard, a link budget and receive pattern from satellite signals, transmitter offsets, a gain-step test that separates receiver spurs from antenna signals, and an interactive atlas. See [Session synthesis](docs/SUPERSCAN.md#session-synthesis-the-whole-run).
- **Below the noise floor**: superscan and hopscan reports integrate without extra RF gain. They run a trimmed time-mean of every bin, a blind drift (de-Doppler) search and the guided-stack limit of every predicted pass, with thresholds set by controls in the same data. Each line is checked from every LO that covers it. See [Below the noise floor](docs/SUPERSCAN.md#below-the-noise-floor).
- **Doppler evidence gates** shared by native and automatic reports: receiver-state and shared-look common-motion gates, gap-bounded trajectory corroboration, explicit trace tiers and time-shift control eligibility. Below-horizon predictions remain visible and flagged. Merged PDFs have linked contents and global page numbers. See [evidence fields, timing and report navigation](docs/DOPPLER_EVIDENCE.md).
- **Automatic reports** include all-record telemetry exports, feature inventories, telemetry plots and measured-dwell waterfall previews. Full-range sessions support report regeneration without reception. 3D reports add acquisition-time satellite azimuth/elevation trajectories, predicted downlink overlays and CSV exports from verified archived references. See [automatic report behavior](docs/audits/AUTO_REPORT_AUDIT.md) and its [orbital context and limits](docs/audits/AUTO_REPORT_AUDIT.md#orbital-azimuthelevation-in-3d-reports).
- **3D radio observatory** (**Visuals → 3D observatory**): retained Doppler tracks, bounded PSD samples, saved sky geometry and available local IQ statistics, with scientific/cinematic graphics controls, selected-source CSV and 8K PNG export. Empty modes identify unavailable evidence; no phase or satellite identity is inferred from PSD. The locked-band view adds selectable spatial, color and size dimensions; portable scene JSON embeds object metadata and lossless coordinate data. See [3D radio observatory](docs/OBSERVATORY.md).

### Receiver console

- **Session atlas**: the selected run's synthesis in the console, with heads-up result tiles, a zoomable timeline of every finding with a crosshair readout, the sky at the cursor time and the satellites heard. See [session atlas](docs/GUI.md#session-atlas).
- **Visuals** browses published figures, animations, interactive reports, PDF pages and data exports across scan modes. Search covers the indexed catalog; fit, zoom, page controls and original downloads load on demand. PDF page previews use optional Poppler. See [visualization controls and bounds](docs/GUI.md).
- **Expert measurement workbench** for custom acquisition, calibration, telemetry, phase/noise and non-destructive spur diagnostics. CLI-derived controls, plan preflight, partitioned pause/retry and automatic high-resolution reports share the local runner. See [workbench](docs/GUI_WORKBENCH.md).
- **Session library**: label, search and archive sessions, move them to reversible trash, permanently empty trash after confirmation, pack verified ZIPs and import them without overwriting saved captures. Published visuals are linked across scan modes. See [session lifecycle](docs/GUI.md#session-library-and-transport) and its [audit and limits](docs/audits/SESSION_LIFECYCLE_AUDIT.md).
- **Diagnostics** in the footer: a bounded request trace, error/latency filtering, job and operation correlation, and report build metadata. Failed requests carry trace IDs; copying the diagnostic snapshot omits request bodies, tokens and observer coordinates. See [diagnostic controls and limits](docs/GUI.md#execution-diagnostics-and-tracing).
- **Reliability**: bounded request workers and display buffers, streamed report downloads, fresh-state controls and typed queue validation. Runner and receiver leases prevent cooperating jobs from overlapping after a process failure. See the [GUI/runner audit](docs/audits/GUI_AUDIT.md) for findings, runtime bounds and recovery limits.

### Satellites, terrain and antenna models

- **SatNOGS integration**: pass planning, transmitter-based scan preparation and reference-aware live spectrum/waterfall predictions. A server-synchronized UTC prediction clock drives an animated azimuth/elevation sky plot and an offline flat world map with ground tracks, observer position and an approximate visibility footprint. Live tracking and 1–300× pass playback share one clock; recorded RF timestamps remain unchanged. Pass search and pagination, downlink-specific Doppler/readout selection, target-duration controls and explicit connection recovery are included; reviewed target plans bind both catalog and observer geometry before RX. See [SatNOGS integration](docs/SATNOGS_GUI.md), [shared UTC and world map](docs/SATNOGS_GUI.md#shared-utc-and-flat-world-map) and [selection and review](docs/SATNOGS_GUI.md#selection-reconnect-and-review-workflow).
- **Satellite traceback**: search NORAD/COSPAR in **Satellite operations** to inspect source hashes, element history, launch siblings and reported transmitters. The [traceback workflow](docs/SATELLITE_TRACEBACK.md) includes primary-source GCAT imports, offline dossiers and capture-time Doppler comparisons without promoting provisional identities to confirmed RF reception.
- **Terrain horizon mask**: a 360° profile computed on this host from Kartverket DTM/DOM rasters replaces the constant minimum elevation. Predictions, the sky view, identification and reports use it, and every acquisition reference freezes it. The **GeoQFH** observatory (`/geoqfh/`) adds 3D terrain, Fresnel profiles, a QFH antenna model, a link budget, mask publishing on the receiver's own data and a prefilled scan of any selected pass. See [horizon and GeoQFH](docs/HORIZON_GEOQFH.md) and [sky, terrain and sea in 3D](docs/SKY_TERRAIN_3D.md).
- **Satellite radio tools**: NORAD-labeled icons with optional catalog photos, measured Doppler-to-radial-velocity calculations, and receive-only saved-IQ FSK/BPSK AX.25 decoding with CRC-validated JSON/KISS exports. Structured QFH generation and interactive draft wire/lobe previews share the receive profile. See [radio tools and supported decoding scope](docs/SATELLITE_RADIO.md).
- **QFH receive models** shared by the main GUI and GeoQFH: analytic scenarios, measured/solver gain grids and declared-current wire geometry. Profiles freeze with captures and feed live gain readouts, orbital exports and automatic 3D reports. Model gain never changes measured PSD or RF calibration. See [QFH modelling](docs/QFH_MODELLING.md).

## Command-line acquisition

```sh
soapy_power --help
# Example receive capture; choose gain and RF connection for your receiver:
soapy_power -d driver=rtlsdr -f 100M:110M -r 2M -b 8192 \
  -g 20 -e 30 -F json -O scan.jsonl
```

Consult the [command-line reference](docs/CLI_REFERENCE.md) and [device guide](docs/SDR_DEVICE_GUIDE.md) for other drivers and options. Hardware availability, usable tuning range, sustained sample rate, gain stages, sensors and calibration support vary by receiver.

## Reports and measurement meaning

- Saved manifests distinguish requested duration, qualified sequential scan time, summed RF dwell and excluded outages. A live span estimate is provisional.
- Latest-frame PSD is a max-pooled display preview. The IF waterfall samples visits while the GUI is open; its RF center can change between rows. Missing time and masked bins remain blank. Use the original reports for historical RF waterfalls and complete analysis.
- Changing gain, rate or receiver context creates separate measurement partitions. Pause/retry preserves these boundaries and raw evidence.
- Antenna scans and room-temperature terminations alone do not establish absolute dBm, noise figure, analog linearity, sensitivity or phase calibration. PSD does not contain recoverable waveform phase; phase diagnostics require retained IQ and an appropriate reference.
- LO/DC/spur diagnostics compare evidence and controls. Candidate classifications are not proof of signal origin, and this UI does not silently delete suspicious lines.

## Calibration, operation and algorithms

| Topic | Documentation |
| --- | --- |
| Satellite-band survey, Doppler tracking and identification | [Superscan](docs/SUPERSCAN.md), [GUI](docs/GUI.md) |
| Capability discovery and guided calibration | [Automatic calibration](docs/AUTO_CALIBRATION.md), [measurement steps](docs/CALIBRATION_STEPS.md) |
| RF limits, gain and device architecture | [Device guide](docs/SDR_DEVICE_GUIDE.md), [Ettus](docs/ETTUS.md), [bladeRF](docs/BLADERF.md) |
| Terminations, hot/cold and measured references | [Calibration](docs/CALIBRATION.md), [noise audit](docs/NOISE_CALIBRATION_AUDIT.md) |
| Response, equalization and passive references | [Characterization](docs/RECEIVER_CHARACTERIZATION.md), [equalization](docs/EQUALIZATION.md), [flattening](docs/FLATTENING.md), [passive references](docs/PASSIVE_REFERENCES.md) |
| LO/DC, images and controlled spur experiments | [Spurs](docs/SPURS.md), [experiments](docs/EXPERIMENTS.md) |
| Mathematical contracts and evidence integrity | [Radio theory](docs/RADIO_THEORY.md), [remediation](docs/audits/REPORT_REMEDIATION.md) |
| Operations, timing and development | [Operations](docs/OPERATIONS.md), [runtime audit](docs/audits/RUNTIME_AUDIT.md), [development](docs/DEVELOPMENT.md) |
| Audits and their status | [Audit index](docs/audits/README.md) |
| Worked receiver examples | [Ettus](examples/ettus/README.md), [bladeRF](examples/bladerf/README.md), [RTL-SDR](examples/rtlsdr/README.md) |

## Validation

```sh
python -m pip install pytest matplotlib sgp4 reportlab pypdf   # analysis/report tests skip without them
python -m pytest -q tests
# Focused GUI/control and recovery fault injection; no SDR is opened:
python -m pytest -q tests/test_gui.py tests/test_superscan_recovery.py tests/test_scan_controls.py tests/test_scan_supervisor_controls.py
```

`python tools/validate.py` repeats the suite once per installed FFT backend (NumPy, SciPy, pyFFTW), as CI does. HTTP tests need permission to bind a loopback socket. Runner, supervisor and report-publication tests are POSIX-only and skip on Windows. Recovery tests use synthetic records and fake receiver processes. They validate software behavior; they do not substitute for RF calibration or hardware qualification.

## License

MIT licensed. Original project: [xmikos/soapy_power](https://github.com/xmikos/soapy_power). Fork: [djayuffe/soapy_power](https://github.com/djayuffe/soapy_power).
