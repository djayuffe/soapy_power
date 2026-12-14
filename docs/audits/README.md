# Audits

Each audit records the defects it found, what changed, and the limits that software cannot remove. Findings
marked fixed are covered by the listed regression modules, which run on every CI job; the 1.14.0 audit
re-ran the whole suite on Linux, macOS and Windows with Python 3.9 and 3.12 and spot-checked numeric bounds
in the newer audits against the code (trace IDs, catalog and PDF-cache budgets, launch-agent backstop, SNR
conversion).

| Audit | Date / version | Scope | Status | Regression tests |
| --- | --- | --- | --- | --- |
| [Release 1.14.0](RELEASE_1.14_AUDIT.md) | 2026-12-14 | Whole repository before the 1.14.0 release: CI, portability, code, docs, packaging | Fixed; open items below | whole suite |
| [Visualization and numerics](VISUALIZATION_NUMERICAL_AUDIT.md) | 2026-12-07 | De-Doppler stacking, fits, covariance, SNR conversion, visibility merging | Fixed; stated limits | `test_visual_math_audit`, `test_doppler_viz`, `test_session_synthesis` |
| [Runtime diagnostics](RUNTIME_DIAGNOSTICS_AUDIT.md) | 2026-12-06 | Request tracing, overload responses, bounded catalogs, report build metadata | Fixed | `test_runtime_diagnostics` |
| [Visualization integration](VISUALIZATION_INTEGRATION_AUDIT.md) | 2026-12-05 | Visuals workspace, PDF previews, report indexes | Fixed | `test_visual_browser`, `test_report_auto` |
| [GUI visuals and stop phase](GUI_VISUALS_STOP_AUDIT.md) | 2026-12-03 | Stop/report phases after supervised shutdown | Fixed | `test_scan_supervisor_controls`, `test_gui_resilience` |
| [Overview instrument](OVERVIEW_AUDIT.md) | 2026-12-02 | Overview spectrum, IF history and unit dome | Fixed; stated bounds | `test_overview_instrument` |
| [Session lifecycle](SESSION_LIFECYCLE_AUDIT.md) | 2026-12-02 | Session library, archive, trash, packages, leases | Fixed; stated bounds | `test_session_store` |
| [Automatic reports](AUTO_REPORT_AUDIT.md) | 2026-11-30 | Automatic reports, waterfalls, regeneration without reception, orbital context | Fixed | `test_report_auto`, `test_reference_publication`, `test_report_feature_inventory`, `test_report_orbits` |
| [GUI and runner](GUI_AUDIT.md) | 2026-11-29 | Launch agent, queue, controls, leases, SatNOGS selection | Fixed; stated limits | `test_gui*`, `test_runner_resilience`, `test_macos_runner`, `test_satellite_gui` |
| [Implementation gaps](IMPLEMENTATION_GAPS.md) | 2026-11-17 | Campaign findings integrated into the program | Software fixed; physical experiments open | `test_program_integration`, `test_spur_*`, `test_telemetry`, `test_experiments` |
| [Runtime](RUNTIME_AUDIT.md) | v1.12.2 | Timing, execution order, numerical ranges | Fixed; soft real-time limits | `test_realtime_audit` |
| [Execution](EXECUTION_AUDIT.md) | v1.12.1 | Async input ownership, file and concurrency contracts | Fixed | `test_execution_audit` |
| [Report remediation](REPORT_REMEDIATION.md) | 2026-10-28 | Measurement contracts, JSON v2, binary v3 | Fixed; calibration scope stated | `test_remediation`, `test_audit` |
| [SDR architecture](SDR_ARCHITECTURE_AUDIT.md) | 2026-10-28 – v1.12.2 | Architecture, integrity and calibration across devices | Fixed; physical limits stated | `test_architecture`, `test_audit`, `test_radio_math`, device tests |

The [noise calibration audit](../NOISE_CALIBRATION_AUDIT.md) is the user guide of the `soapy_power_noise_audit`
tool, not a code audit; it lives with the guides.

## Open items

These remain after 1.14.0. None is a known software defect in a tested path.

- **Physical measurements.** Absolute power and response, noise figure/ENR, path and mismatch, analog linearity
  and sustained device throughput need hardware references. The software can only record and check them; see
  [implementation gaps](IMPLEMENTATION_GAPS.md#physical-experiments-still-required) and
  [SDR architecture limits](SDR_ARCHITECTURE_AUDIT.md#limits-of-this-audit).
- **Campaign outputs in `docs/results/`.** 213 MB of November 2026 report outputs are tracked, including pass
  timing tables (`superscan_passes.csv`) and sky plots. Pass times and elevations for many satellites can
  approximate the observer's location. They are kept out of the Python packages; removing them from the tree is
  recommended, and removing them from history needs a rewrite of published commits.
- **Map provider retry.** After a 502/503/504 to the POST interface, the map download retries once with GET at the
  same provider. The query, which contains the receiver area, is then in the request URL, where provider access
  logs keep it more readily than a request body.
- **Declared Python minimum.** Package metadata keeps Python 3.6 for the core CLI by policy; CI validates 3.9 and
  later only, and the GUI and reports need 3.9.
- **macOS arm64 CI** is often not acquired by a hosted runner within its window; a cancelled job there is not
  evidence. The Intel macOS job and the real runner host (arm64) are.
