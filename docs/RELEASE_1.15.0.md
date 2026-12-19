# soapy_power 1.15.0

Superseded by [v1.15.1](RELEASE_1.15.1.md), which includes the maintenance-state
race and CI fixes. The original v1.15.0 tag and release assets are unchanged.

Released 19 December 2026. This feature release builds on v1.14.0 with satellite radio tools,
integrated antenna previews and reliable reporting of compressed captures.

## Satellite radio tools

The SatNOGS workspace now includes a saved-IQ packet decoder for experimental two-level FSK and BPSK
AX.25 reception. It searches bounded symbol phases and explicit NRZ/NRZI hypotheses, optionally applies
G3RUH descrambling and accepts frames only after CRC-16/X.25 validation. Decoded addresses and UI
information can be exported as JSON or KISS. Complex NPY vectors and interleaved little-endian float32
IQ are supported, up to 1,000,000 samples. A separate bounded CPU worker keeps receiver controls available.

Satellite cards, pass rows and selected objects have locally generated NORAD-labeled icons. Where the
cached catalog supplies an image reference, an explicit action can load a catalog photo through a
bounded cache. Icons are illustrative; a catalog photo is a source assertion, not reception evidence.

The measured-Doppler calculator converts observed carrier offset into signed line-of-sight relative
velocity, with fixed-bias correction, optional uncertainty and the original acquisition time. An optional
measured-line follower reads the selected spectrum frame. SGP4 predictions remain separately labeled.

## Shared QFH generation and simulation

The antenna panel adds structured geometry controls, exploratory 137.5 and 435 MHz starting scenarios,
frequency anchors and interactive draft wire/lobe previews. The canvases use installed ENU wire
coordinates and a separately normalized field-amplitude lobe. Frequency, yaw and pitch controls update
the draft view. Generating a preview does not publish a profile or alter measured RF data. Saving the
receive model continues to feed GeoQFH, planning, frozen scan references and automatic reports.

## Observatory and saved evidence

All seven observatory modes are accessible from the main GUI and automatic report links:

- Doppler cathedral;
- sampled PSD;
- spectral light;
- locked band / dimensions;
- Doppler evidence;
- predicted sky;
- IQ / phase.

The Doppler evidence display adds saved azimuth/elevation and range context, handles sample gaps
explicitly and retains separate observed, modeled and residual frequencies. Missing evidence stays
unavailable. View changes and graphics controls do not change the stored RF measurements.

## Compressed acquisition and report recovery

Automatic JSONL paths now use `.jsonl.gz`. Plain `.jsonl` remains supported, and legacy manifest names
resolve to compressed captures when the plain file is absent. Bounded gzip members support efficient
live tail previews. Calibration, experiments, spur analysis, report telemetry and antenna associations
use the decompressed JSONL bytes for logical raw-evidence checksums.

This release fixes the report crash caused by reading gzip bytes as UTF-8 and fixes retry discovery of
versioned scan virtual environments. A successful later report for the same session marks older
report failures as resolved, retaining their original exit codes and recovery link. Acquisition failures
are not cleared just because a partial report succeeds. Reanalysis uses saved evidence and does not
start another RF acquisition.

Receiver discovery now prioritizes the configured patched SoapyUHD module, avoids stock-module
shadowing and refreshes caches lacking native telemetry. Gain qualification preserves the underlying
receiver error when no gain qualifies.

The session library also adds an explicit confirmed Empty trash operation. It validates entries,
rejects links and holds maintenance leases before permanent removal. It never runs automatically.

## Install and upgrade

Install SoapySDR, its Python bindings and your receiver driver separately. Use the Python environment
that can import those bindings. Install this tagged source with the optional packet decoder dependency:

```sh
python -m pip install 'soapy_power[radio] @ git+https://github.com/djayuffe/soapy_power.git@v1.15.0'
```

The attached wheel and source archive are alternatives. The wheel contains the browser assets;
its platform-independent packaging does not replace the native SoapySDR stack. Automated reports
also need SciPy, Matplotlib, SGP4, ReportLab and pypdf as described in the project guides.
Core package metadata retains Python 3.6+; the GUI and supported validation workflows require Python 3.9+.
Restart the local GUI and runner after upgrading so they load the new code.

Existing sessions do not need migration or rescanning. Keep their raw captures, manifests and frozen
references together. External scripts that assume every capture ends in `.jsonl` should also handle
`.jsonl.gz`. Session data, observer coordinates and historical capture files are not release assets.

## Validation

- Full local suite: **1,158 tests passed, 112 subtests passed, one skipped** on the Apple Silicon runner host.
- After the lint cleanup, **145 affected-path tests passed**.
- The CI-pinned Ruff 0.16.9 lint and format commands, ShellCheck and all 24 browser-script syntax checks passed locally.
- A retained **7,200-second, 18,331-record** scan was regenerated without new reception into a **92-page PDF**,
  and **189 published artifacts** passed bundle integrity verification.
- Release packaging is checked with `python -m build` and `python -m twine check`; SHA-256 checksums accompany the assets.

The hosted workflow separately validates its configured Linux, Windows and macOS matrix. Local results
are not a claim that every hosted platform has completed; consult the linked GitHub Actions run for its status.

## Scope and limitations

- The native packet path is experimental and uses a declared fixed baud. It does not include FEC,
  adaptive baud tracking, AFSK audio, a GMSK guarantee or spacecraft-specific telemetry parsers.
  Synthetic CRC-valid vectors validate the implementation; no on-air packet reception is claimed.
- CRC validates a frame, not the transmitting satellite's identity. Satellite associations remain conditional.
- Carrier-offset velocity is radial relative velocity, not total orbital speed. Oscillator and reference
  errors remain indistinguishable from Doppler without independent calibration.
- QFH starting dimensions and current/efficiency assumptions are exploratory. The previews do not solve
  impedance, mutual coupling or ground interaction and are not certified construction plans.
- Saved phase statistics are not continuous IQ and cannot substitute for an IQ recording in packet decoding.

## Further reading

- [Satellite radio tools](https://github.com/djayuffe/soapy_power/blob/v1.15.0/docs/SATELLITE_RADIO.md)
- [QFH receive modelling](https://github.com/djayuffe/soapy_power/blob/v1.15.0/docs/QFH_MODELLING.md)
- [Receiver GUI and report recovery](https://github.com/djayuffe/soapy_power/blob/v1.15.0/docs/GUI.md)
- [Recorded-evidence observatory](https://github.com/djayuffe/soapy_power/blob/v1.15.0/docs/OBSERVATORY.md)
- [Changelog](https://github.com/djayuffe/soapy_power/blob/v1.15.0/CHANGELOG.md)
- [Complete changes from v1.14.0](https://github.com/djayuffe/soapy_power/compare/v1.14.0...v1.15.0)
