# Satellite superscan

The superscan is a B200/B200mini receive-only survey of satellite downlink bands. It hops the receiver
across every band once per sweep, so each band is revisited every few seconds. It then tracks
Doppler-shifted carriers and compares what it saw with predicted passes from the SatNOGS database and
SGP4 orbits. Everything is computed from the power spectral density (PSD): nothing is demodulated or
decoded, levels are relative, and a satellite "identification" is a match between the observed frequency
and the Doppler curve predicted for that satellite.

The workflow runs on macOS through the launchd runner (`tools/macos_runner`). You can start it from the
command line or from the local GUI ([GUI.md](GUI.md)). The analysis and report tools run on any POSIX host
(macOS or Linux) that has the optional analysis dependencies.

## Quick start

```sh
# one-time: install the runner (see the script header) and write sessions/qth.json
tools/macos_runner/install.sh
printf '%s\n' '{"lat_deg": 59.91, "lon_deg": 10.75, "alt_m": 20, "source": "map"}' > sessions/qth.json

# satellite database (SatNOGS transmitters + satellites + TLEs) and sgp4 in the runner venv
bash tools/macos_runner/queue.sh scan --satdb-refresh 1 --wait 600

# 30-minute scan of the default band set at 8 MS/s, automatic gain, two LO views per frequency
bash tools/macos_runner/queue.sh scan --seconds 1800 --superscan 1 --superscan-plan sat-full \
  --superscan-rate 8 --superscan-gain auto --superscan-dither 300
```

The command prints a request id. The run creates `sessions/superscan-YYYYMMDD-HHMMSS/`. When it
finishes, `analysis/index.html` and `analysis/full-analysis.pdf` contain the report.

To rebuild the report from saved data without opening the SDR, run:

```sh
bash tools/macos_runner/queue.sh scan --reanalyze superscan-YYYYMMDD-HHMMSS
```

## Request options

| `queue.sh` flag | Request key | Values (default) | Meaning |
| --- | --- | --- | --- |
| `--superscan 1` | `superscan` | 1 | Run the superscan workflow (B200 only). |
| `--seconds N` | `scan_seconds` | 5–14400 (30) | Credited scan time requested from the supervisor (other workflows: 5–3600). |
| `--superscan-plan` | `superscan_plan` | a preset below or `custom` (`sat-full`) | Band preset, see below. |
| `--superscan-bands` | `superscan_bands` | MHz ranges, with `custom` only | Custom bands, e.g. `137-138,435-438,1698` (a single frequency means ±50 kHz). |
| `--dwell` | `dwell` | 0.25, 0.5, 1, 2 s (0.5) | Integration per hop. The sweep period is about hops × (dwell + 0.16 s). |
| `--superscan-rate` | `superscan_rate` | 2, 4, 8 MS/s (8) | Planned sample rate; the pilot may lower it. |
| `--superscan-gain` | `superscan_gain` | `auto` or 0–76 dB (`auto`) | Fixed gain, or automatic selection. |
| `--superscan-dither` | `superscan_dither` | 0–9999 kHz (0) | Second hop grid shifted by this amount. |
| `--antenna` | `antenna` | `RX2`, `TX/RX` (`RX2`) | Receive port. |
| `--input` | `input` | `antenna`, `terminated` (`antenna`) | What is connected; recorded with the data. |
| `--satdb-refresh 1` | `satdb_refresh` | 1 | Refresh the satellite cache only. |
| `--reanalyze NAME` | `reanalyze` | session name | Re-run the report without hardware. |

`--gain` is the gain for the other workflows (0–70 dB). A superscan uses `--superscan-gain`.

### Band presets

| Preset | Bands (MHz) | Hops without / with 300 kHz dither at 2, 4, 8 MS/s |
| --- | --- | --- |
| `sat` | 137–138, 145.8–146, 435–438 | 6/15, 4/11, 3/9 |
| `sat-full` | 137–138, 144–146, 399.9–403, 430–440 | 20/44, 11/26, 5/14 |
| `sat-s` | 2200–2290, 2400–2450 | 185/372, 87/176, 42/86 |
| `sat-wx` | 137–138, 1690–1710 (APT/LRPT, HRPT/AHRPT/HRIT) | 28/58, 13/28, 6/14 |
| `sat-l` | 1525–1559, 1616–1626.5, 1690–1710 (MSS, Iridium, met-sat) | 84/171, 39/81, 18/39 |
| `sat-amateur` | 145.8–146, 435–438, 2400–2450 | 70/143, 34/71, 17/37 |
| `sat-gnss` | 1164–1240, 1559–1610 (GNSS; an RFI survey, the signals are below the noise floor) | 168/338, 78/158, 37/76 |
| `sat-all` | all of `sat-full`, `sat-l` and `sat-s` | 289/587, 137/283, 65/139 |
| `custom` | `superscan_bands`, up to 24 ranges and 1000 MHz in total, 70–6000 MHz | depends on the bands |

Cost. On this receiver a hop takes the dwell plus 0.157 s (2,740 records in 1,800 s at 2 MS/s and 0.5 s dwell)
and a JSON record holds 23.8 bytes per bin (194,690 bytes at 8,192 bins). So 30 minutes of `sat-full` at
2 MS/s write about 0.5 GB and revisit each band every 29 s, while `sat-s` at 2 MS/s with dither needs 4 minutes
per sweep (about 7 looks in 30 minutes) and `sat-s` at 8 MS/s 56 s, at four times the data rate. `satplan.py
--summary PRESET` prints the plan, the per-band LO coverage and these estimates; the GUI shows them live
(see [GUI.md](GUI.md)), calibrated from the completed sessions. Before RF starts, `run_session.sh` estimates the
raw data (`satplan.py --need-mb`) and refuses the scan (`RESULT=low_disk;NEED_MB=…`) when it and the
`SPR_MIN_FREE_MB` reserve (2048 MB) do not fit on the sessions disk.

`tools/satplan.py` places the hops so that the outer 0.425 × rate of each hop is flat and every band
frequency stays at least 100 kHz from a hop centre (the DC/LO-leak skirt). With `--dither`, the planner
adds a second grid and repairs any remaining interval so that every band frequency is seen from two
different LOs. An RF signal stays at the same frequency from both LOs. A receiver spur stays at the same
offset from each LO, so it moves in RF from one view to the other (see "Line origin" below). More hops
means a slower revisit. At 8 MS/s with 14 hops, each band is revisited about every 9 s.

## What a run does

1. **Plan and reference.** `satplan.py` writes `bands.json`. The shared satellite cache
   (`sessions/satdb`) is refreshed when it is older than 24 h. The cache is then frozen together with
   `sessions/qth.json` into `SESSION/reference`. This immutable snapshot (`satdb.py snapshot`) is what
   every later analysis uses, so a reanalysis next month still uses the orbital elements from capture
   time. If the snapshot fails, RF capture continues, but attribution is disabled.
2. **Rate pilot.** A 30 s capture runs at 50 dB at the planned rate. The rate is halved (8 → 4 → 2)
   and the band plan is rebuilt if a measurement fails or if there are more than 3 overflows during
   settling. The device string sets the USB ring:
   - `num_recv_frames = 256 × rate`, capped at 1024. macOS libusb rejects 2048.
   - `recv_frame_size = 16360` at 8 MS/s, so the ring holds about 0.5 s.
   - The analog bandwidth is 1.25 × the rate.
3. **Gain selection (`auto`).** One guarded sweep runs per gain: 30, 40, 50, 60, 70 and 76 dB.
   - The raw-IQ headroom guard watches each sweep.
   - A USB overflow or read timeout is measured again, up to 3 tries. The first real headroom rejection
     ends the sweep.
   - `gaincal.py` then picks the smallest gain whose input-referred noise is within 1 dB of the best one.
     That gain must also keep max |I|,|Q| < 0.5 and p99.9 < 0.2 of full scale with a 12 dB burst reserve
     (both multiplied by 3.98).
   - If no gain qualifies, the scan is not started.
   - The result is `gaincal.json` and `gaincal.png`.
4. **Supervised acquisition** (`superscan_run.py`) repeats attempts until the requested time has been
   credited. Each attempt is a `soapy_power` child process.
   - **What is kept:** the raw output (`attempt-NNN.jsonl` and `.log`) is never modified. Only validated
     complete records are copied to `capture-NNN.jsonl`. A record must be complete, timestamp-verified,
     headroom-accepted and RF-state-valid, with the expected gain and an unchanged receiver context.
   - **What is credited:** record durations plus retune gaps up to 5 s. Setup, outages, pauses and
     larger gaps are not credited.
   - **Transport faults** (overflow, read timeout, libusb/UHD USB errors, device absent) are retried with
     backoff. The supervisor stops after 5 consecutive attempts without new records, or after 20
     automatic attempts.
   - **Stalls:** a file-growth watchdog kills a child process group that stops writing for 60 s.
   - **Headroom:** a rejection must leave hash-verified retained IQ. The gain is then lowered by 6 dB,
     not below 20 dB, and continues in a new capture partition. Gains are never mixed in one file.
   - **Other failures** are fatal.
   - **Bookkeeping:** `captures.json` records every attempt, its failure class, credited time and the
     operator controls.
   - **Operator controls** (pause, resume, retry, abort) come from the GUI. They do not spend the
     automatic retry budget.
   - **Sleep:** on macOS the supervisor holds `caffeinate -i -s` while it runs.
5. **Report.** `analyze_scan_set.py` analyses every capture partition separately and publishes
   `SESSION/analysis` as an atomic bundle. Each partition report has a **Plan and coverage** page
   (`superscan_p2_plan.png`, `superscan_plan.csv`, `plan` in `superscan_summary.json`): per band the planned
   LO views as exact intervals (≥2, one, none), the hops planned, recorded and used, the share of the band with
   data, the measured revisit and longest gap, and the duty cycle above the band detection threshold.

## Session folder

| Path | Content |
| --- | --- |
| `request.plist` | The typed request (used by Repeat scan in the GUI). |
| `bands.json`, `telemetry-policy.json` | Band plan and sensor policy used for the capture. |
| `reference/` | Frozen satellite database and observer position (bundle, see below). |
| `pilot-*M.jsonl/.log`, `gaincal/`, `gaincal.json`, `gaincal.png` | Rate pilot and gain calibration evidence. |
| `attempt-NNN.jsonl/.log` | Raw child output, unchanged. |
| `capture-NNN.jsonl` | Validated records of each attempt (one gain context each). |
| `rejected-main-N/` | Retained IQ and metadata of rejected acquisitions (hash-indexed). |
| `captures.json` | Supervisor manifest: status, attempts, credited/dwell/paused seconds, controls. |
| `scan.log`, `result.txt` | Supervisor log and one-line step summary. |
| `analysis/` → generation | Published report bundle (`index.html`, `full-analysis.pdf`, `summary.json`, `telemetry.csv/png`, `part-NN/`). |
| `analysis.log`, `analysis-failure.txt` | Report log, and the traceback if the last report failed. |

Each `analysis/part-NN/` is one capture partition analysed by `analyze_superscan.py`:

- `superscan_analysis.pdf`, with one page per band plus Doppler, identification, passes and timing pages
- PNGs of each page
- an interactive `superscan_waterfall_*.html` per band, written by `soapypower/waterfall_view.py` and listed per session in the console's Waterfall view
- `superscan_{tracks,lines,events,passes}.csv`
- `superscan_summary.json`

## Analysis

`analyze_superscan.py` builds one waterfall per band:

1. **Levelling and stitching.** Each hop record is levelled by its own noise floor: the 30th-percentile
   filter of the 20th time-percentile. Each band bin is then taken from the hop that sees it closest to
   that hop's centre, outside the DC skirt.
2. **Tracks.** Peaks above 5σ (3-bin power average) are linked from sweep to sweep. The linking gate is
   3 bins plus the largest Doppler rate a LEO satellite can produce over the sweep interval, and a track
   may miss up to 5 sweeps. Each track is fitted with a constant, a line and a Doppler S-curve
   f₀ − A·tanh((t − tca)/τ). Wide signals are re-centred on their spectral centroid and merged.
3. **Classification.** A track is **LEO-Doppler-like** when all of these hold:
   - it falls in frequency by more than 2.5 bins;
   - the total shift and the peak rate stay within what a LEO pass can produce at that frequency
     (|Δf| ≤ 2.2·f·8 km/s/c, rate ≤ 1.15·f·v²/(c·300 km));
   - the fit explains more than 60 % of the variance;
   - the residual is at most 1.5 bins.

   Other moving tracks are **drift**. A drift that most long tracks of the same hop share is
   **common-mode drift** (receiver LO). The rest are **stable**.
4. **Persistent lines** are run-mean excesses of at least 0.5 dB that are present in at least 25 % of
   sweeps and are not the footprint of a moving track. **Events** are intermittent emissions: connected
   regions more than 8σ above the floor, shorter than half the run. **Wideband transients** are sweeps
   in which more than 2 % of a hop's bins are above 3σ.
5. **Line origin.** With two LO views (dither), each line is classified as follows:
   - **RF**: seen at the same RF frequency from both LOs.
   - **LO spur**: both views cover it but only one shows it, or it appears at the same LO offset in
     several hops.
   - **Not decided**: covered by one LO view only.

   Lines at exact 10 MHz multiples are also flagged as a possible reference harmonic (the B200's 40 MHz
   clock).

## Identification

The reference snapshot supplies SatNOGS transmitters (downlink, mode, baud, status), satellites and
TLEs. Orbital elements older than 14 days at either end of the capture are excluded; this is an
engineering limit, not an accuracy guarantee. Passes are predicted with SGP4 (TEME → ECEF via GMST,
WGS84 observer), and the Doppler is f_rx = f_tx·(1 − ṙ/c). The checks below run in this order.

| Method | Reported as | Requirement |
| --- | --- | --- |
| Track match | strong / probable | An observed track follows a predicted in-band curve within 4 / 8 kHz of the listed downlink. A constant transmitter offset is allowed, but the predicted shift must exceed 1 kHz and the observed shift must follow it. |
| Orbit-only | orbit match | A narrow (≤ 7 bins), clean (rms < 200 Hz) LEO track that no listed downlink explains, attributed only when exactly one satellite's orbit fits clearly best. Wide signals are never attributed by orbit. |
| Guided search | guided (N sweeps) | Searches ±6 kHz around a predicted curve, sweep by sweep, with persistent lines masked. It needs ≥ 3 consistent hits that follow the curve. **The prediction must move at least 2 bins across the hits, and the offsets must scatter less than 0.6× the observed frequencies.** Otherwise a fixed ground station on the satellite's simplex frequency fits just as well, and the result is downgraded to frequency-only. One signal is attributed to one satellite. |
| Doppler-corrected stack | stacked z | Rows are aligned on the predicted curve and averaged (top 10 % trimmed). A detection needs z ≥ 7, a Doppler excursion of at least 6 bins, and must be sharper along the curve than at any fixed frequency the curve crosses. |
| Frequency coincidence | frequency-only | An event near a predicted downlink whose bandwidth does not contradict the transmitter's mode/baud. Events inside a broadband transient are not offered. **This is not an identification.** |

**False-alarm controls.** Every guided search and stack is repeated ±45 kHz off the curve. The report
gives the number of control detections on noise. A control that crosses an already detected signal is
counted separately. **Format** compares the observed −10 dB width with the width expected from the
transmitter's mode and baud, down to the resolution limit (7 bins).

Satellites that passed above 10° with an active in-band downlink and were not heard are listed. Their
absence is evidence about this receiver and antenna, not about the satellite.

## Doppler post-analysis

`tools/doppler_post.py` runs after identification on every Doppler-consistent candidate (track, orbit,
guided, stacked). Frequency-only coincidences are not analysed.

**Geometry at every point.** SGP4 gives azimuth, elevation, slant range, range rate, the predicted
Doppler and its rate at the exact time of each measured point (the dwell midpoint of its hop), and the
elevation mask at that azimuth.

**Model.** f_obs(t) = f_ref·(1 − ṙ(t + dt)/c) + offset + drift·(t − t_mid), with f_ref the listed
downlink (or, for an orbit-only match, the observed centre). For every trial dt in ±90 s (0.25 s steps)
the offset and drift are solved by least squares. A timing error changes the Doppler shape in proportion
to the Doppler rate, which is largest at TCA, so it separates from a linear drift.

| Result | Meaning |
| --- | --- |
| offset | transmitter frequency offset at t_mid (Hz) |
| drift | oscillator drift during the pass (Hz/s, and Hz over the measured span) |
| dt, along-track km | the satellite runs dt seconds ahead of its TLE (observed TCA = predicted TCA − dt); × mean orbital speed from the TLE mean motion. Reported only when the data constrain it: the rms must rise ≥ 25 % 10 s away and the predicted Doppler must move ≥ 4 bins across the points. Otherwise timing trades against the offset ("not constrained"). |
| TCA | predicted (range rate through zero), observed (from dt) and from the S-curve fit of a track |
| extremes | largest observed Doppler and Doppler rate (local straight-line fit over ±1.6 sweeps) with the azimuth/elevation where they occur, next to the predicted values there and over the whole pass |
| level vs range | slope k of the level against −20·log10(range); 1 is free-space spreading. Antenna pattern, polarisation and fading move it. Needs ≥ 8 points over ≥ 3 dB of range. |

**Full az/el trace.** Every candidate's pass is computed from AOS to LOS above the geometric horizon at
1 s, with TCA, the highest point and the azimuth/elevation at AOS, TCA and LOS. The candidate page
draws it on a sky plot (north up, east right, zenith at the centre, the mask shaded), with the scanned
part and every measured point coloured by level. The overview page draws every in-band pass of the run.

**Points along the prediction.** With the fitted model, each sweep is searched within the Doppler smear
of one dwell plus 1 s of timing error (≥ 4.5 σ, persistent lines masked). This follows the steep part
near TCA that the rate-gated tracker can lose. The fits use the detected points only; the extremes are
reported for both sets.

**Extreme Doppler.** For every predicted in-band pass and every eligible downlink: the largest Doppler
shift and rate over the pass and over its scanned part above the mask, the Doppler smear inside one
dwell (bins, and the loss on a carrier), the frequency step between two looks, the tracker gate, the
looks during the steep part (|rate| ≥ half its maximum) and a verdict: *trackable*, *exceeds the
tracker gate*, *smeared*, or *steep part sampled n times*. Sparse sampling of the steep part is flagged
only when it moves the carrier by at least four bins; below that the S-curve shape is not at risk
(a slow VHF pass on a long revisit stays *trackable*). The CSV adds the Doppler swing across the steep
part (`steep_swing_khz`) and the short verdict shown in the table (`verdict_short`). A zenith pass at 2.2 GHz reaches about
800 Hz/s, so `sat-s` at 2 MS/s (one look every four minutes) cannot follow it and even a 3 s revisit
exceeds the gate; the guided and stacked searches follow the prediction and do not need it. Observed
drifting tracks faster or wider than any LEO pass at their carrier are listed as not satellites
(aircraft scatter, LO or interference).

**Doppler mathematics** (`tools/doppler_viz.py`, page `p10_doppler_<n>_math.png` after each candidate page):

| Panel | What it shows |
| --- | --- |
| Waterfall around the curve | Residual dB over the floor of every sweep in a window of ± (maximum Doppler + offset + 4 kHz), with the fitted model, the measured points and the points found along the prediction. |
| De-Dopplered waterfall and stack | Each sweep shifted by the model frequency at its own time: a correct model turns the satellite into a vertical line at 0 Hz. The linear mean over the sweeps is the Doppler-corrected matched filter. Its z is measured against the spread off the centre, so a carrier under the noise in every sweep shows up as a peak. A 40 s timing error smears it flat. |
| χ²(Δt, Δf) | Chi-square over timing and offset with the drift solved exactly at every cell, and the joint 68.3 / 95.4 / 99.7 % regions (Δχ² 2.30 / 6.18 / 11.83). The window scales with the uncertainties. A closed ellipse is a constrained Δt. A long valley is the offset-timing trade-off of a low pass. |
| Uncertainties and correlations | Covariance σ²(JᵀJ)⁻¹ at the solution, with σ² = RSS/(n − p) and the Jacobian ∂f/∂Δf = 1, ∂f/∂ḟ = t − t_m, ∂f/∂Δt = −f_ref·r̈(t + Δt)/c. Δt is also converted to km along track. |
| Line-of-sight velocity | v_r = −c·(f − Δf − ḟ·(t − t_m) − f_ref)/f_ref from every point, against SGP4 ṙ(t + Δt). |
| Doppler rate | Model rate against local straight-line fits of the points, with the jerk at TCA. |
| Residuals | Histogram against the Gaussian of the fit σ. Skewness, excess kurtosis and the Durbin–Watson statistic: about 2 for white residuals, well below 2 when the model leaves structure (a wrong orbit, a missed drift). |

**Interactive explorer** (`superscan_doppler_explorer.html`, self-contained, linked from the top of the
report index). It holds every candidate's waterfall crop (16-bit levels), the SGP4 range-rate and sky
grids, and the points. Moving Δt, Δf and ḟ redraws the model, the de-Dopplered view and its stack, the
residuals (rms, Δχ²), the line-of-sight velocity and the √Δχ² profile over Δt (offset and drift
re-solved at every Δt) live. *Fitted values* and *Δt = 0* reset the sliders. Hover the waterfall for time, frequency, level,
model and the satellite's azimuth and elevation, marked on the sky track.

Outputs per partition: `superscan_p10_doppler_post.png` (overview and all-pass sky plot),
`superscan_p10_doppler_<n>.png` (one page per candidate), `superscan_p10_doppler_<n>_math.png`,
`superscan_doppler_explorer.html`, `superscan_p11_extreme_doppler.png`,
`superscan_doppler_trace.csv` (every point: geometry, model, residual, level),
`superscan_pass_azel.csv` (every pass AOS to LOS: 1 s for candidates, 5 s otherwise; azimuth,
elevation, range, range rate, mask, in scan, heard), `superscan_doppler_extremes.csv`, and
`doppler_post` in `superscan_summary.json`. The observer coordinates are not written, but azimuth,
elevation and range of known satellites over time locate the observer as well as the pass tables do:
keep session reports private.

## Below the noise floor

One look detects a carrier only when it lifts a PSD bin by about five times the per-look scatter: about
−4 dB SNR per bin for a 245-segment Welch estimate. Raising the RF gain does not move that limit, because the noise
rises with the signal, and it costs headroom: the full-range survey's headroom rejections at 60 dB came from this.
Integration does move it. Every superscan and hopscan report now runs three searches on the levelled residual
(`tools/deep_search.py`, page `p12_subnoise.png`, `subnoise.csv`, `subnoise` in the summary JSON):

| Search | What it finds | Guard against false alarms |
|---|---|---|
| Integrated lines | Steady carriers in the trimmed time-mean of every bin (top 10 % of looks dropped, so a burst cannot fake a carrier). The noise of the mean is measured locally: running MAD over ~200 kHz, scaled by the looks per bin. | Each half of the run must show the line (≥ 2 σ). The threshold is at least 5 σ and above the deepest dip the same spectrum shows below its baseline. Every line is checked from each LO that covers it: present from all LOs means RF-consistent, from some means LO spur candidate. |
| Drift search | Carriers whose frequency moves linearly over 6–16 looks (≤ 240 s), drift within the LEO bound of the carrier. A blind de-Doppler search over every bin and trial drift. | Per-look contributions are capped at 5 σ, so one burst (APRS, ISM) cannot build a track. A hit must beat the largest drift-sum of the sign-flipped residual over the same trials. A non-drifting path through the same bins must stay below 60 % of it, which rejects FM voice and data on a fixed channel. Hits the tracker, a track's bandwidth or an event already explains are dropped. |
| Guided-stack limits | For every predicted pass not heard, the weakest carrier the Doppler-corrected stack along its predicted curve would have detected. | z ≥ 7 over the other offsets, as in identification. |

Each candidate gives its SNR per bin (negative means under the noise), z of the integration, and z per look. A
z per look under 5 means no single sweep shows it. Drift candidates that a single look would show but the
tracker missed are marked `·vis`; they are reported, not counted as below the floor. Drift candidates are
matched to predicted Doppler curves.

On the 2026-11-30 08:56 run (63 looks per hop), the integrated mean reached −9.7 to −13.6 dB SNR per bin
against −3.4 to −4.2 dB for one look, a processing gain of 6–9 dB with no RF gain. The drift search reached
−6.3 to −8.3 dB. It found KINEIS-2E's Doppler in looks at 3.3–3.8 σ, below the per-sweep threshold, with no orbit
input. The guided stack reached −10.4 dB (median) to −14.8 dB.

A second page, `p12_subnoise_planes.png`, shows the search itself.

- **De-Doppler plane per band.** The best z over all chunks for every trial drift (y) and frequency cell (x),
  max-pooled to 700 cells. A carrier drifting at r Hz/s is a compact bright spot at y = r. A steady
  carrier sits near 0 Hz/s, the band left blank here because the integrated search covers it. Noise and
  bursts spread thin. The red contour is the threshold set by the sign-flipped control. Circles mark
  candidates, amber when one matches a predicted pass.
- **Depth ladder.** One bar per band and search: one look, integrated, drift search and the median
  guided stack. Each bar is the weakest SNR per bin that search reaches, on one dB axis, with no RF gain.

The planes are kept for the page only; the summary JSON does not carry them.

The drift search is skipped, with the reason recorded, when the revisit is too slow for a linear model: six looks
must fit in 8 minutes, and the fastest LEO drift must stay under 48 bins per look. That excludes, for example,
`sat-all` (≈ 6 min per look) and S-band at 2 MS/s. The integrated search always runs.

## Unknown downlinks: where is the satellite?

`tools/sat_locate.py` takes every moving signal that no listed transmitter explains. These are the doppler,
drift and common-mode drift tracks without a transmitter attribution; tracks attributed by orbit shape alone are
examined again. Each one gets two independent answers.

**1. Pass inversion, without any catalogue.** A circular orbit over a spherical Earth gives

f(t) = f0·(1 − ρ̇(t − t0)/c), with ρ² = R² + r_o² − 2·R·r_o·cos β·cos ω(t − t0), R = Re + h and ω = k·√(μ/R³).

The parameters:

- **h** is the altitude and **t0** the time of closest approach (TCA). **f0** is the carrier at TCA.
- **β** is the cross-track angle. It is set by the maximum elevation.
- **r_o** is the observer's geocentric radius.
- **k** runs from 0.93 to 1.07 and is profiled out. It absorbs the Earth's rotation, whose share depends on
  the unknown inclination.

χ² over altitude and maximum elevation shows where the satellite can have been. The fit also gives the
closest range, the TCA and the carrier.

A single pass constrains TCA and carrier well, but altitude and maximum elevation trade against each
other. To keep the ranges honest, the map adds a systematic term of 0.8 % of the Doppler amplitude. On 84
simulated SGP4 passes (4–10 min windows, 437.5 MHz, σ 30 Hz), 96 % of the true altitudes and elevations fall
inside the reported 95 % ranges; without the term only about two thirds do. The TCA is typically within a
few seconds. The altitude grid runs from 250 km to 12,000 km (LEO through MEO).

The terrestrial alternatives are a constant and a linear drift, compared with the pass by BIC:

- **A rising track is not a satellite downlink.** Every pass falls in frequency.
- **A linear drift that fits better than any pass** (ΔBIC ≤ −10) is a drifting transmitter.
- **ΔBIC ≥ +10** is orbital Doppler.

**2. Catalogue search.** The search covers every element set that is eligible by age. These come from the
SatNOGS cache (names, status, listed transmitters) and the wide catalogue (CelesTrak *active* and
*last-30-days*, which holds the recent launches that are the usual source of an unlisted downlink).

The wide catalogue is refreshed with the SatNOGS cache into its own bundle, `sessions/catalog`. It is
frozen into each reference snapshot when present. Sessions captured before it existed use the live cache,
and the report says *retrospective*.

Each orbit above the horizon during the signal is fitted on the SGP4 range rate with:

- a free carrier,
- a transmitter drift (prior 0.5 Hz/s),
- an along-track timing error (prior 3 s + 4 s per day of element age).

An orbit fits when its χ² is within 11.8 of the free pass. Fitting orbits share a probability weighted
by frequency plausibility:

- a listed downlink within 30 kHz of the carrier counts ×30;
- listed downlinks only elsewhere count ×0.5;
- constellations whose documented downlinks lie elsewhere (Starlink, OneWeb, Kuiper, O3b, GNSS, Iridium
  outside L-band, Globalstar outside S-band, Orbcomm outside 137/150 MHz) count ×0.02.

| Verdict | Meaning |
| --- | --- |
| located | One orbit fits and carries ≥ 90 % of the share, and the data separate it on their own. Either the pass shape is decisive (ΔBIC ≥ 10 over a drift), or the next plausible orbit is Δχ² ≥ 6 worse. Priors alone never locate. The page gives its timing error, carrier and drift. |
| ambiguous | Several orbits fit (same plane or constellation), or a short or low segment that the priors would decide. All are listed. |
| uncatalogued | Orbital Doppler that no catalogued orbit above the horizon reproduces. The pass inversion is the location: TCA, altitude and maximum-elevation ranges, closest range and carrier. |
| unexplained | Fits a pass and a drift equally well, and no catalogued orbit reproduces it. |
| not a satellite pass | Rises, or a linear drift fits better than any pass. |
| not testable | Wideband (> 20 kHz): the tracked peak wanders inside the signal. |

**Blind check.** Every run also locates the satellites that the transmitter list identified, from their Doppler
alone, with the listings hidden from the frequency prior. The result is printed on the overview page and
stored in `summary.json` under `locator.blind`.

On the 4-hour run `superscan-20261202-001016` (16,162 catalogued orbits), 14 listed satellites went
through the blind check:

- **10 located correctly**, with timing errors within ±2 s: Kinéis 4A, 4E, 5A and 5E, the 62081 object and
  Ionosfera-M №3.
- **FUNcube-1 ambiguous**, with the truth among the candidates: 9 points at 1–7° elevation.
- **3 Kinéis tracks rejected as jumps.**
- **None wrong.**

An attribution by orbit shape alone that the locator rejects, or locates elsewhere, is annotated in the
identification table. In that run, a stepped 439.685 MHz carrier attributed to Skif-D by orbit shape is
not a pass.

Pages: `p13_locator.png` shows every signal's trace coloured by verdict, with a table. One page per
located, uncatalogued, ambiguous or unexplained signal (up to 8) contains:

- the measured Doppler against the free pass and the catalogued orbits, with residuals;
- the χ²(altitude, maximum elevation) map with 68/95/99.7 % regions and the candidates marked;
- elevation against time, and the sky track (bold while heard);
- the ranking of orbits.

`locator.csv` lists every signal. `locator_signals.json` keeps the signals, so a later catalogue that has
learned a new launch can be applied without the raw capture:

```sh
python tools/sat_locate.py rerun SESSION/analysis/part-02/superscan_locator_signals.json --session SESSION --out /tmp/relocate
```

## Session synthesis: the whole run

`tools/session_synthesis.py` looks at a run across all its partitions. It reads only what the partition
reports published (summary, Doppler trace, pass az/el, locator), so it adds seconds, not a second pass over
the capture. It writes `analysis/synthesis/`, and the index shows it above the parts. The synthesis pages
follow the overview in `full-analysis.pdf`.

| Page | What it shows |
| --- | --- |
| Census | Every track, event, persistent line, satellite detection and locator verdict on one UTC axis per band, with partitions and their gains marked. |
| Sky | For each satellite detected at least once in the run (so its transmitter was on): the fraction of its in-scan sweeps above the horizon that found it, by azimuth and elevation, against elevation and against slant range, with Wilson 95 % intervals. Per pass: heard against maximum elevation with a logistic fit, once for every listed live downlink and once for the satellites heard. |
| Link budget | SNR in the detection bin (the level over the floor, converted: SNR = 10^(L/10) − 1) against slant range with one offset per satellite. With free space fixed, what remains is the receive pattern, shown against elevation and on the sky, together with each satellite's relative strength. |
| Orbits and transmitters | TLE timing error against element age, with the locator's timing prior. Transmitter offsets in kHz and ppm, oscillator drift, and the locator and blind-check tallies. |
| Persistent lines | Lines matched across partitions: how often they recur, their excess per partition, the gain-step test, and events per hour per band. |

The gain-step test separates receiver spurs from antenna signals. A line made after the gain stage rises
over the floor when the gain is lowered, because the floor falls under it. A signal from the antenna does
not. Adjacent partitions at the same gain give the time scatter, one scale each for weak, medium and strong
lines. A step counts when it exceeds 3× that scatter. Each line is classed as rises, falls, mixed (the
significant steps disagree), no clear response, or untested (no gain step).

Points from an orbit-shape attribution that the locator rejects stay on the census. They are left out of
every statistic.

Outputs:

- `atlas.html` is a single-file interactive view. It has the timeline with hover details, drag-to-zoom
  and band filters, linked to the sky tracks of the passes in view. Clicking a satellite steps through its
  passes.
- `atlas.json` holds the same data for the receiver console's
  [session atlas](GUI.md#session-atlas).
- `synthesis.json` holds the numbers.
- `sky.csv` holds the found-per-look and receive-pattern cells.
- `lines.csv` holds every persistent line with its class.

In the 4-hour run of 2 December 2026 (five partitions at PGA 65, 59 and 53):

- **Detections:** 22 satellites were heard in 305 detections. A sweep found them 14 % of the time below
  5° elevation, about half the time at 15–40°, and 80 % or more above 60°. Nothing was found beyond
  3,000 km of slant range.
- **Passes:** for satellites heard in the run, 29 of 38 UHF passes and 4 of 9 VHF passes were heard.
  Across every listed live downlink, the figures are 31 of 787 and 4 of 79.
- **Link budget:** SNR fell by 11.1 ± 1.2 dB per decade of range, against 20 for free space. The fit runs
  shallow for two reasons. Weak far points go undetected. And on a pass, range and elevation move
  together, so the slope also absorbs the antenna's elevation pattern. With free space fixed, the
  pattern is about 3 dB down at 30–50° (34 detections) relative to low elevations. Above 50° there are
  too few detections, 5 to 8 per 10° bin, to say more.
- **TLE timing:** −0.2 s median, with a spread of 1.1 s, over 11 constrained passes.
- **Persistent lines:** 170 lines, 35 of them present in every partition. Of the lines with a gain step,
  26 behave as receiver spurs and 2 as antenna signals. The 400.000 MHz line went from 12 to 30 dB over
  the floor when the gain went from 59 to 53.

## Reports and publication

All reports and references are published through `tools/report_bundle.py`:

- **Building:** the output is built in a private generation directory, `bundle-manifest.json` records the
  SHA-256 hashes of the inputs and outputs, and then `DEST` is switched to it with one atomic symlink
  replacement.
- **Failures:** if a render fails, or an input changes during the build, the previous report is kept and
  the command exits nonzero. Readers that need a consistent set of files resolve the symlink once.
- **Old generations** are kept for audit. To prune or check a bundle:

```sh
python tools/report_bundle.py verify SESSION/analysis          # recompute and compare all hashes
python tools/report_bundle.py prune SESSION/analysis --keep 2  # keep the published + newest previous
```

`analyze_scan_set.py OUTPUT SESSION [SESSION ...]` builds one combined report from any number of
sessions. Gain and rate contexts stay in separate parts, and detection counts must not be added across
parts as unique transmitters.

## Observer position

`sessions/qth.json` (`lat_deg`, `lon_deg`, `alt_m`, optional `source`, `min_elevation_deg`) stays inside
the sessions folder, which git ignores. Published summaries record only the `source` text. Reference
provenance lists file names without local paths, and the hash of `qth.json` is withheld, because a short
structured file's digest would let someone confirm a guessed location. Do not commit `sessions/` or a
`reference/` folder.

## Limits

- A PSD match is evidence for a candidate, not a decoded identity. Orbit predictions depend on TLE age.
  Satellites on shared frequencies (for example Kinéis, Orbcomm) are reported with their alternatives.
- Levels are uncalibrated dB(input power/Hz). Gain changes, pauses and retries produce separate
  partitions, and nothing is pooled across them as calibrated power.
- A 12 dB pilot reserve is an engineering margin. It cannot guarantee future burst levels or analog
  linearity.
- Sustained 8 MS/s depends on the host USB controller. The pilot and the supervisor handle overflows,
  but they do not certify a cable or a controller.

## Tools

| Tool | Purpose |
| --- | --- |
| `tools/satplan.py` | Hop plan for a preset or a custom `bands.json` (`--rate`, `--dither`). |
| `tools/satdb.py` | `refresh` the SatNOGS/CelesTrak cache, `catalog` the wide element catalogue, `snapshot` a frozen reference, `passes` for a window. |
| `tools/sat_locate.py` | Unknown-downlink locator, used by the analysis; `rerun` applies a newer catalogue to saved signals. |
| `tools/session_synthesis.py` | Run-level synthesis across partitions (census, sky detection, link budget, transmitters, line gain-step test, atlas), used by `analyze_scan_set.py`. |
| `tools/gaincal.py` | Select the automatic gain from the guarded gain sweep. |
| `tools/superscan_run.py` | Supervise attempts, credit time, recover, and answer operator controls. |
| `tools/analyze_superscan.py` | Analyse one capture partition (waterfalls, tracks, lines, identification). |
| `tools/superscan_id.py` | Identification module used by the analysis. |
| `tools/doppler_post.py` | Doppler post-analysis, full az/el traces and extreme Doppler, used by the analysis. |
| `tools/doppler_viz.py` | Doppler mathematics pages (de-Dopplered stack, χ² landscape, uncertainties, residual tests) and the interactive explorer. |
| `tools/analyze_scan_set.py` | Combined report over sessions and partitions, telemetry and retained IQ. |
| `tools/report_bundle.py` | Atomic publication, `verify` and `prune` of report/reference bundles. |

Install the analysis dependencies with
`python -m pip install numpy scipy matplotlib sgp4 reportlab pypdf`. The runner installs them into its
own virtual environment.


## Evidence audit and automatic-report navigation

See [Doppler evidence](DOPPLER_EVIDENCE.md) for trace tiers, same-data corroboration,
time-shift eligibility, uncalibrated label provenance, below-horizon warnings,
sample versus host timing, strict JSON and linked PDF navigation. These checks
run in the native analyzer and automatic report pipeline.

### Focused 137 MHz and 435–438 MHz modes

The scan dialog has **137 MHz**, **435–438 MHz** and **Both bands** buttons.
These select `sat-137`, `sat-435` and `sat-137-435`. Each includes 25 kHz on
both sides of each nominal band: 136.975–138.025 MHz and/or
434.975–438.025 MHz. Edge guards retain signals Doppler-shifted across nominal
band boundaries; they are not a substitute for correct receiver frequency calibration.

The GUI starting setup is 4 MS/s, 16,384 FFT bins (244.140625 Hz bin spacing),
0.25 s dwell, 300 kHz LO dither and automatic guarded gain. It preserves the
selected duration, RX input and schedule. All controls remain adjustable after
selecting a mode. FFT spacing is not the window's equivalent noise bandwidth.
The API uses these same defaults when a focused plan omits these settings.
The band-plan selector also applies the starting setup when the user selects
one of the focused plans. Loading a saved scan retains its explicit settings.

| Mode | Nominal coverage | Hops at starting setup | Estimated revisit |
| --- | --- | --- | --- |
| `sat-137` | 137–138 MHz | 3 | 1.22 s |
| `sat-435` | 435–438 MHz | 5 | 2.04 s |
| `sat-137-435` | both bands, interleaved | 8 | 3.26 s |

These are modeled revisits using 0.157 s hop overhead; the GUI substitutes
measured history where available. Pilots, gain calibration, faults and report
generation add wall time. The existing transport pilot can fall back to 2 MS/s
and rebuild the plan. Every frequency, including guard edges, has at least two
trusted LO views with the starting dither and remains outside the 100 kHz LO/DC
exclusion. Disabling dither removes that guarantee. No unique satellite identity
is inferred solely from receiving these bands.

These modes use the existing supervised B200 acquisition, telemetry policy,
gain/headroom guard, partitioned retries, pause/resume and automatic reports,
including the standard anti-spur pipeline and frozen satellite evidence.
They produce averaged spectra and the existing configured diagnostics; these
buttons do not enable continuous full-band raw IQ recording or demodulation.

Equivalent CLI requests (queue one of these, after reviewing the physical input):

```sh
tools/macos_runner/queue.sh scan --seconds 600 --superscan 1 \
  --superscan-plan sat-137 --superscan-rate 4 --superscan-dither 300 \
  --superscan-gain auto --dwell 0.25 --antenna RX2 --input antenna
# Replace sat-137 with sat-435 or sat-137-435 for the other modes.
```

Preview without hardware or queueing:

```sh
python tools/satplan.py --summary sat-435 --rate 4 --dither 300 --dwell 0.25 --seconds 600
```
