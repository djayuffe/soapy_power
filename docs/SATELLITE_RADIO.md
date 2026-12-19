# Satellite radio tools

Open **SatNOGS → Satellite radio**. All transmitter cards and pass rows have
locally generated NORAD-labeled satellite icons. These are illustrations, not
physical spacecraft models. The selected-object card can explicitly load a
SatNOGS catalog photo via a bounded host cache; unavailable photos retain an
icon. Photo source claims and names do not establish a received identity.
GeoQFH's satellite inspection panel exposes the same icon/photo controls.

## Measured Doppler and radial velocity

The calculator uses one-way, nonrelativistic radio Doppler:

`v_radial = -299792458 × (f_observed - f_reference - fixed_bias) / f_reference`

Positive means receding, negative approaching. This is line-of-sight relative
velocity, **not orbital speed**. It is not the factor-of-two radar formula.
A reference error or receiver oscillator error is indistinguishable from
Doppler unless independently calibrated. Optional frequency uncertainty is
converted using `sigma_v = c sigma_f / f_reference`. No confidence level is
inferred for an unspecified uncertainty.

**Use selected transmitter** copies the catalog reference frequency and known
baud, leaving the estimator unarmed. **Follow measured line** explicitly enables
updates from the selected spectrum frame every second. Its frequency window is
±30 ppm (at least ±25 kHz); it requires at least five bins, a peak exceeding the
window median by 6 dB and a peak away from the window boundary. A three-bin
parabolic interpolation estimates its frequency. Bin quantization contributes
`bin_spacing / sqrt(12)` as a descriptive uncertainty lower bound; oscillator
and transmitter uncertainties remain unknown unless provided. The display
retains the acquisition UTC and treats archived frames as archived measurements.
A spectral line or modulated sideband is not necessarily a transmitter carrier.
The separate SGP4 readout remains explicitly a prediction.

## FSK/BPSK saved-IQ packet decoding

Install the optional dependency with `pip install 'soapy_power[radio]'` when
SciPy is not already present. The decoder accepts a finite complex NPY vector
(version 1/2), or interleaved little-endian float32 I,Q (CF32), up to 1,000,000
samples / about 8 MB. Enter the actual sample rate, baud, frequency correction,
Doppler rate and optional G3RUH choice. Averaged PSD and phase statistics are
not continuous IQ and cannot be decoded as packets.

The native experimental path supports two-level FSK frequency discrimination
and BPSK square-law frequency/phase estimation, then a bounded eight-phase
symbol-timing search. Declared sample rate is resampled to eight samples per
symbol. NRZ/NRZI hypotheses are explicit, with optional G3RUH self-synchronizing
`x^17 + x^12 + 1` descrambling **after NRZI decoding**, matching the gr-satellites
AX.25 chain. HDLC flags and bit stuffing are removed, CRC-16/X.25 is checked,
and AX.25 destination, source, repeaters, control and UI information are exposed.
Repeated timing/polarity detections of one packet are merged. JSON and KISS
exports contain CRC-valid frames only; KISS strips FCS and escapes C0/DB.

No FEC, adaptive baud tracking, AFSK audio modem, GMSK guarantee, higher-order
PSK, encrypted payload handling or spacecraft-specific telemetry parser is
included. Real signals with unsupported coding can legitimately produce no
packets. CRC establishes frame integrity, not satellite identity. This is not a
replacement for the full gr-satellites protocol library. No on-air reception is
claimed from synthetic validation vectors.

The CPU worker has a 45 s timeout, a single-worker lock independent of receiver
controls and bounded file/sample counts. It does not tune a receiver, save
profiles, upload decoded data, write to published report generations or start
scans. Raw IQ remains transient in the local process. Save/export results
explicitly when needed; automatic RF reports retain their existing evidence.

Primary framing reference:
[gr-satellites AX.25 deframer](https://github.com/daniestevez/gr-satellites/blob/master/python/components/deframers/ax25_deframer.py).
The native implementation is independent code; that reference documents chain
ordering rather than supplying copied decoder code.

## Integrated QFH generator and receive simulator

The shared antenna panel now exposes editable geometry fields and frequency
anchors alongside the complete JSON editor, with scalable 137.5 and 435 MHz
starting scenarios. These are exploratory dimensions, not build specifications.
Generation updates the **draft** wire and net receive-lobe canvases and existing
azimuth/elevation gain map. Frequency, view yaw and pitch are interactive. Wire
coordinates are physical installed ENU metres; the separate lobe radius is
normalized field amplitude with an explicitly stated peak net gain.

**Save receive model** publishes the validated profile to future planning and
frozen scan references. Preview/generation does not publish it or modify RF
measurements. The same saved profile is used by GeoQFH's richer 3D views.
See [QFH model scope](QFH_MODELLING.md) for current, efficiency, polarization,
impedance/coupling and ground-model limitations.
