# soapy_power 1.15.1

Released 19 December 2026. **This is the recommended patch release for v1.15.0.**
It includes all v1.15.0 features and fixes session-maintenance races exposed by
cross-platform CI. The original v1.15.0 tag and assets remain unchanged.

## Maintenance fixes

### Consistent snapshots and operation completion

A completed trash/package operation could appear interrupted if a snapshot read
its older running state just as the worker released ownership. Conversely, a
worker could publish completion before releasing its reservation, causing an
immediate follow-up import to return HTTP 409 even though the previous operation
looked finished.

Snapshots, progress updates and terminal ownership transitions now share the
store lock. Staging cleanup finishes before completion is published, and the
terminal state and reservation release form one consistent transition. Seeing a
completed operation therefore means its reservation has been released and the
next request can be admitted, subject to the normal runner and storage guards.

### Cleanup failure recovery

A staging-cleanup exception could previously leave session maintenance reserved
indefinitely. Cleanup failures now produce a failed operation with an explicit
error and still release ownership. They do not silently turn a failed operation
into a success or remove its diagnostic history.

These are production state-management fixes, not longer test timeouts or retries
that conceal a race. Deterministic event-gated regression tests reproduce the
premature-completion and publication gaps. A third test covers cleanup failure
and subsequent operation admission. The existing runner-lease and HTTP package
roundtrip tests remain enabled.

## CI reliability

Per-reference concurrency automatically cancels superseded runs on the same
branch or pull request. Tags have independent groups, so a newer master push
cannot cancel a release tag's validation. This avoids obsolete branch checks
occupying runners while a release waits. The configured platform and backend
coverage is retained.

The v1.15.0 failure was found in the Ubuntu/Python 3.9 SciPy run and traced to
maintenance scheduling, not a numerical FFT defect. Its corrective source commit
[f5eccc9](https://github.com/djayuffe/soapy_power/commit/f5eccc96436c41ef6c77bd43db0a557f4d100a67)
passed [all seven hosted jobs](https://github.com/djayuffe/soapy_power/actions/runs/50521814722).
The v1.15.1 tagged workflow must also complete successfully before this release
is published; its final result is linked in the GitHub release description.

## Included v1.15 feature set

All earlier improvements remain available:

- Experimental saved-IQ 2FSK/BPSK AX.25 decoding, explicit NRZ/NRZI hypotheses,
  optional G3RUH descrambling, CRC-validated frames and JSON/KISS exports.
- NORAD-labeled illustrative icons and optional catalog photos with source metadata.
- Measured carrier-offset to radial-velocity calculations, fixed-bias correction,
  optional uncertainty and acquisition-time readouts.
- Structured QFH geometry controls, exploratory 137.5/435 MHz starting scenarios
  and interactive draft wire/lobe previews sharing the receive profile.
- All seven recorded-evidence observatory views in the GUI and automatic reports,
  with expanded saved Doppler, azimuth/elevation and range context.
- Gzip JSONL acquisition, bounded-member live tail previews, plain/legacy input
  compatibility and compression-independent logical raw-evidence checksums.
- Report retries that discover versioned scan environments, read compressed
  captures correctly and resolve old report alerts after successful regeneration.
- Patched SoapyUHD discovery, native-telemetry cache refresh and clearer gain
  qualification failures.
- Explicit confirmed Empty trash, alongside archive, restore and verified ZIP
  package/import workflows with maintenance leases.

## Install and upgrade

Install SoapySDR, its Python bindings and your receiver driver separately. Use
the Python environment that can import those bindings. To install the tagged
source with the optional packet decoder dependency:

```sh
python -m pip install 'soapy_power[radio] @ git+https://github.com/djayuffe/soapy_power.git@v1.15.1'
```

The attached wheel and source archive are alternatives. The wheel includes the
browser assets; it does not replace the native SoapySDR stack. Automated reports
need their documented optional analysis dependencies. The GUI and supported CI
require Python 3.9+; individual optional dependencies may have higher minima.

Restart the local GUI and runner when idle after upgrading, so they load the new
maintenance implementation. Existing captures, calibration profiles, frozen
references and report bundles require no migration or rescanning. Keep session
files together; plain `.jsonl` and compressed `.jsonl.gz` inputs remain supported.

## Validation and release assets

- The corrective source passed all seven hosted jobs on Ubuntu and Windows with
  Python 3.9/3.12, macOS ARM with Python 3.13 and Intel macOS with Python 3.12.
- Configured NumPy, SciPy and FFTW suites, 10,000-case numerical integration
  checks, package metadata checks and console entry-point smoke tests are retained.
  FFTW remains excluded on Intel macOS because of the documented pyFFTW wheel issue.
- Complete local SciPy regression run: **1,161 tests and 112 subtests passed**, with
  one optional FFTW skip. **114 lifecycle/GUI tests** and **50 maintenance handoffs
  under Python 3.9.6** also passed.
- Release-specific checks include the CI-pinned Ruff lint/format commands,
  ShellCheck, browser-script syntax, source/wheel builds, Twine validation and an
  installed-wheel smoke test outside the checkout.
- Assets include the source archive, Python wheel and `SHA256SUMS.txt`. Verify with
  `shasum -a 256 -c SHA256SUMS.txt` or `sha256sum -c SHA256SUMS.txt`.
  Local captures, observer coordinates and session reports are not release assets.

## Feature scope

Packet decoding remains experimental: declared fixed baud, bounded saved IQ, no
FEC or spacecraft-specific telemetry parser, and no claim of on-air packet
validation. CRC validates frame integrity, not satellite identity. Doppler-derived
velocity is radial relative velocity, not orbital speed. QFH previews are receive
model scenarios, not impedance/coupling solutions or certified build plans. Model
changes do not recalibrate measured RF power, and saved phase statistics do not
substitute for continuous IQ.

## Documentation and complete changes

- [Changelog](https://github.com/djayuffe/soapy_power/blob/v1.15.1/CHANGELOG.md)
- [Session lifecycle audit](https://github.com/djayuffe/soapy_power/blob/v1.15.1/docs/audits/SESSION_LIFECYCLE_AUDIT.md)
- [Receiver GUI](https://github.com/djayuffe/soapy_power/blob/v1.15.1/docs/GUI.md)
- [Satellite radio tools](https://github.com/djayuffe/soapy_power/blob/v1.15.1/docs/SATELLITE_RADIO.md)
- [QFH receive modelling](https://github.com/djayuffe/soapy_power/blob/v1.15.1/docs/QFH_MODELLING.md)
- [Recorded-evidence observatory](https://github.com/djayuffe/soapy_power/blob/v1.15.1/docs/OBSERVATORY.md)
- [Changes since v1.15.0](https://github.com/djayuffe/soapy_power/compare/v1.15.0...v1.15.1)
