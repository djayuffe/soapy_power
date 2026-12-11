# Doppler evidence in native and automatic reports

The native superscan analyzer, automatic partitioned analysis and automatic merged
reports share evidence gates in `soapypower/doppler_evidence.py`. The calculations
operate on recorded frequency estimates. They do not establish decoded satellite
identity, calibrated detection probability or absolute RF power.

## Shared motion and trajectory support

A common-motion label requires two distinct moving peers with matching saved
receiver state, source/hop/grid and at least three exactly shared record epochs
per peer. Carrier medians must differ by more than three FFT spacings. The rate
tolerance is symmetric: `max(0.5 Hz/s, 0.3 * max(abs(rate_a), abs(rate_b)))`.
Stable carriers cannot supply the moving-peer count. The original `shape_kind`
and `common_motion_partners` remain in the JSON. This is a pairwise diagnostic
hypothesis, not a simultaneous three-carrier clique or causal proof of an LO spur.
The native loader already rejects mixed receiver/grid contexts within one part.

A candidate's `raw_corroboration` requires:

- At least four distinct measured timestamps.
- Coverage of at least 60% of the candidate's distinct points.
- A supported span of at least `min(30 seconds, candidate span)`.
- RMS frequency disagreement no larger than three native FFT spacings.
- No extrapolation. Consecutive raw observations may be interpolated only across
  gaps no larger than `min(90 seconds, 3 * median raw spacing)`. An actual-sample
  anchor is permitted within `min(0.25 seconds, 0.1 * median spacing)`.

This compares candidate frequencies with retained source tracks from the **same
PSD data**. In particular, a track-based candidate may corroborate its source
track; the result is not an independent experiment. Four dependent time-shift
controls at -600, -300, +300 and +600 seconds use the same gates. Inspect
`temporal_opportunity` before counting controls: shifts with no supporting RF/time
coverage are ineligible. Zero control matches does not calibrate an FDR or p-value.

## Evidence fields and exports

Every post-analysis candidate has a descriptive `evidence_tier`:

| Tier | Meaning |
| --- | --- |
| metadata only | No exported measured points |
| insufficient trace | One to three distinct points |
| limited sampling | Four to seven distinct points |
| resolved trace | At least eight points, four-bin frequency span, residual scale at most one bin |
| trace needs review | Other measured traces |
| locator flagged | An explicit rejection flag supplied by the caller |

Geometry warnings are separate from trace quality. Negative predicted elevations
are counted in `below_horizon_prediction_points`; they remain visible in polar,
azimuth/elevation and browser sky views. `geometry_warning` requests association
review. Predicted geometry is not measured antenna telemetry. Explorer white
points retain saved capture-time geometry; timing sliders adjust the frequency
fit, not those stored point coordinates.

Post-analysis candidates retain the upstream classifier's uncalibrated label as
`historical_confidence_label` with `confidence_basis`. The upstream identification
JSON retains its existing `confidence` key for compatibility; it is not an identity
probability. The tracks CSV calls its legacy field `historical_id_confidence_label`.

In addition to the complete trace CSV, automatic native reports write:

- `superscan_doppler_candidates.csv`: one row per candidate, tiers, conditional
  residual statistics, geometry warnings, corroboration and controls.
- `superscan_doppler_controls.csv`: one row per candidate/time shift, including
  eligibility and matched status.

The summary JSON contains the gates and tier census, and the automatic index links
these exports. Nonfinite diagnostic values are exported as JSON `null`. Conditional
residual scale uses finite residuals and the fitted parameter count; Durbin-Watson
never differences across a missing residual. S-curve improvement uses the selected
S-curve RSS rather than the preceding linear fit's RSS.

## Time accounting

When recorded sample count and rate are available, native smear calculations use
`acquired_samples / sample_rate_hz` (or the explicit record sample count). The
reported `dwell_basis` identifies this nominal sample span. When unavailable, the
host/read interval fallback is explicitly labelled as RF integration unknown.

Partitioned reports provide `record_interval_sum_s` and `rf_sample_duration_s`.
For compatibility, the old `rf_dwell_s` key remains an alias of the stored host/read
interval sum, with `rf_dwell_basis` marking it deprecated and **not RF integration**.
Visible tables call it stored record intervals. RF sample time is `null` when not
known for every record; it is not inferred from short host reads. None of these
quantities calibrates the recording clock against a reference.

## PDF navigation

Standalone superscan PDFs have global page numbers and a Start link. Automatic
merged PDFs (`full-analysis.pdf` and `report.pdf`) have a linked contents index and
footer return links. Re-merging native PDFs reuses their reserved footer margin,
removes previous footer links and preserves destinations and plot labels.
`pdf_navigation` records availability. Navigation requires the optional `pypdf`
and `reportlab` report dependencies; a missing dependency is reported rather than
preventing an otherwise supported native Matplotlib report.

## Validation

Run `python tools/validate.py` to execute the full mathematical, simulated-device,
GUI and report suite across installed FFT backends. Focused regressions are in
`tests/test_doppler_evidence.py`, `tests/test_report_navigation.py`,
`tests/test_analyze_superscan.py` and `tests/test_doppler_viz.py`. These cover gaps,
repeated timestamps, controls, receiver-state separation, finite residual degrees
of freedom, below-horizon views, JSON missing values, sample/host timing, nested
PDF destinations and native synthetic orbit reports. Saved-data replay can verify
archive invariants without opening an SDR or replacing capture-time models.
