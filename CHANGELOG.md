# Changelog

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
