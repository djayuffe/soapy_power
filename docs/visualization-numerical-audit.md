# Visualization and numerical audit — 2026-12-07

Scope: production superscan analysis, Doppler post-analysis and interactive explorer,
session synthesis, spectrum/telemetry report generation, phase diagnostics, GUI
satellite geometry, heatmap calculations, PSD normalization and their regression suites.
This is a numerical/software validation, not a traceable RF calibration certificate.
Historical one-off report scripts are not blanket-certified by this audit.

## Corrected defects

- De-Doppler stacking now evaluates the model at each spectral cell's actual hop
  timestamp. A sweep median is not a simultaneous observation of the whole band.
- Static Doppler crops show measured hop dwell intervals and gaps. De-Dopplered
  columns are explicitly indexed by captured sweep: their source bins may have
  different observation times. The browser raw crop retains dwell gaps too.
- Frequency smoothing does not mix sequential hop blocks. The residual-floor
  percentile and smoothing windows scale with actual bin spacing (50 and 10 kHz),
  and the Doppler caption reports the actual resolution.
- Timing contributes a fitted parameter only when the timing fit was accepted.
  TCA markers, rate-at-TCA and extension distances use the same fitted time shift;
  the explorer explicitly distinguishes predicted and model-aligned TCA.
- Covariance uses a column-scaled SVD; rank-deficient fits have unavailable errors,
  rather than deceptively finite uncertainties from normal-matrix inversion.
- Exact zero-residual fits do not divide by zero or fabricate noise/confidence regions.
- Profile regions use estimated full-profile variance and finite-sample F thresholds,
  rather than known-variance chi-square thresholds. They remain approximate for the
  nonlinear timing model and assume IID Gaussian frequency errors. They exclude
  orbital, oscillator, association, and selection systematics.
- Reduced chi-square is unavailable when sigma is estimated from the same residuals:
  the resulting forced value of one is not independent goodness-of-fit evidence.
- The stack is a noncoherent power average. Its robust off-centre contrast is not a
  matched-filter detection probability or Gaussian sigma significance. The browser's
  residual profile is likewise descriptive, not a sigma confidence test.
- The browser exports full-range 16-bit measured levels for calculations. Percentile
  colour limits no longer clip the tails before power averaging. Model timestamps,
  per-bin timing offsets and range rates retain their numerical precision; the model
  grid is not decimated. Browser/Python stack agreement is tested within level
  quantization tolerance, with identical out-of-ephemeris behaviour.
- SNR conversion uses a stable log/expm1 identity without overflow, weak-level
  truncation, or an arbitrary minimum SNR. Invalid/nonpositive excess stays unavailable.
- The LO-origin check correctly centers its peak window when clipped by an FFT edge.
- A satellite heard earlier is not assumed to be transmitting at every later missed
  pass. Link and sky-residual plots explicitly disclose their estimated-floor basis.

- Visibility counts merge contiguous intervals at partition boundaries instead of
  rounding clipped peak times. Peaks are explicitly sampled within the recording,
  not necessarily the complete physical pass maximum. Long unobserved gaps remain
  separate windows. Historical summaries without intervals retain a labelled legacy
  fallback. Band groups use the first listed live downlink, not a per-band detection
  probability for multi-band transmitters.

## Formula and unit checks

| Quantity | Expression and validity |
| --- | --- |
| Complex two-sided PSD | Mean windowed FFT magnitude squared / (sample rate × sum of squared window); density integrates with bin spacing to input power. FFT bins and window ENBW are distinct. |
| Window ENBW | sample rate × sum(window²) / sum(window)²; periodic Hann ENBW is 1.5 bin spacings. |
| Power levels | 10 log10(power ratio); averaging powers occurs in linear units. Max pooling is a display operator, not integration. |
| One-way Doppler | Δf ≈ −f_ref × range_rate / c, with c = 299792458 m/s; approaching (negative range rate) raises received frequency. This is a first-order, simultaneous-geometry model, not relativistic precision radiometry. |
| Doppler rate | −f_ref × range_acceleration / c plus fitted frequency drift; Hz/s. |
| Carrier-derived range rate | −c × (f − offset − drift × (t − t_mid) − f_ref) / f_ref; oscillator terms and association errors remain confounded. |
| Timing Jacobian | −f_ref × range_acceleration(t + dt) / c. Local linear covariance is residual variance times the inverse information matrix only when identifiable. |
| Profile regions | (RSS(dt,offset) − RSS_min) / [RSS_min/(n − p_profile)] ≤ 2 F_quantile(2,n − p_profile), with drift profiled when fitted. Conditional/local approximation, not an absolute error budget. |
| SNR from excess | 10 log10(exp(L ln(10)/10) − 1), evaluated as L + 10/ln(10) × log(−expm1(−L ln(10)/10)). Physically valid only if L is (S+N)/N. Here N is an estimated residual floor, so displayed values are proxies. |
| Range dependence | Free-space received power varies as range⁻²: −20 dB per decade of range. Receiver/transmitter patterns, variable transmissions, polarization, noise and censoring prevent interpreting the residual as calibrated antenna gain. |
| IQ phase | Cross spectrum E[conj(I_fft) Q_fft], squared coherence; complementary spectrum E[Z(f) Z(−f)]. Local ellipse orientation is modulo 180°. Descriptive coherence gates are not significance thresholds. |
| Sky projection | Azimuth clockwise from North, elevation to radial distance (90° − elevation)/90°. World-map footprint uses a disclosed spherical-Earth approximation; satellite propagation uses recorded observer/reference geometry. |

## Limits that software cannot remove

Uncalibrated PSD is not dBm/Hz. A room-temperature termination with unknown
frequency response and cable loss does not establish a traceable amplitude or
noise-figure calibration. Absolute gain, EIRP, antenna pattern, receiver noise
figure, clock accuracy and absolute phase/group delay require appropriate known
references and uncertainty budgets. TLE predictions and PSD pattern matches do
not prove satellite identity. Sequential hops do not establish simultaneous
wideband emission, and phase across retunes is not phase coherent.

Confidence regions and residual summaries are conditional on model assumptions.
Overlapping FFT windows, frequency smoothing, repeated sweeps, selection by a
threshold and repeated observations of a satellite can create correlation.
A percentile residual floor is not an independently measured mean noise density.
Wilson/logistic and link-regression error bars therefore remain descriptive or
conditional; their nominal coverage is not an RF accuracy guarantee.

## Primary references

- [SciPy Welch density scaling and ENBW](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.welch.html)
- [SciPy cross-spectral convention](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.csd.html)
- [SciPy covariance scaling and Jacobian rank caveats](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.curve_fit.html)
- [SciPy F distribution and quantiles](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.f.html)
- [NASA DSN one-way Doppler and range-rate measurement](https://deepspace.jpl.nasa.gov/dsndocs/810-005/202/202D.pdf)

Final test counts, report hashes, render checks and dataset reconciliation are stored
with the workspace audit evidence. Passing tests establish the stated cases and
invariants; they cannot prove that every possible input and physical condition is correct.
