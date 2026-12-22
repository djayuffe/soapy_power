# Scripts in `tools/`

Every script in `tools/` is listed here with how it is used. `tests/test_tools_inventory.py` fails when a script is added without a line below, so nothing sits in the tree unclassified.

The console's Workbench exposes the packaged command-line tools (`soapy_power`, `_calibration`, `_analysis`, `_telemetry`, `_spurs`, `_experiment`, `_noise_audit`, `_iq`, and the scan report and scan spur tools). The scripts below are run from a checkout with `python tools/<name>.py`.

## Supervised capture (hardware)

- `superscan_run` — supervises guarded receive captures; started through the runner queue.
- `gaincal` — automatic gain selection from a short sweep over the scan's hop centres.
- `satplan` — DC-free hop plans for satellite bands.
- `scpi_source_hook` — source hook for a SCPI CW generator.

## Superscan and hop-scan analysis (offline)

- `analyze_superscan`, `analyze_hopscan`, `analyze_scan_set` — full analysis of a capture or set of captures.
- `scan_index`: front page of the scan report (used by `analyze_scan_set`): satellites matched, every signal, then parts and files.
- `deep_search`, `doppler_post`, `doppler_viz`, `superscan_id`, `sat_locate`, `hopscan_waterfall`, `waterfall_geometry`, `session_synthesis` — stages and helpers used by the three analysers above.
- `satdb` — satellite database, pass and Doppler prediction; also used by the console's satellite views.

## Report generation (offline)

- `report_auto` — generates the full report for a full-range session; it drives `fullrange_compare`, `fullrange_waterfall`, `report_waterfalls3d` and `report_orbits`.
- `report_bundle` — publishes report generations through one atomic symlink; used by the console and the traceback jobs.
- `report_orbits` — acquisition-time orbital context for 3D reports, with the generic spacecraft model inset.
- `fullrange_compare`, `fullrange_waterfall`, `fullrange_telemetry`, `report_hero`, `report_versus`, `report_cellular`, `report_modulation` — standalone command-line reports for a full-range session.
- `report_3d_overview`, `report_dashboard`, `report_effects`, `report_infogram`, `report_intermittent`, `report_pages` — one-off figure scripts for the 2026-11-17/18 full-range reports (`docs/results/fullrange-*`). Kept for reproducibility; not part of any pipeline.
- `spur_report` — runs the synthetic signal/spur demo without the console script.

## Checks

- `validate` — mathematical and simulated-device suite per installed FFT backend.
- `fuzz_integration` — fractional integration against exact rational intervals.
- `benchmark_floor_spur` — legacy against new floor and peak estimators.
- `validate_observatory.cjs` — observatory page validation.
