# soapy_power 1.16.0

Released 22 December 2026.

![All sessions](https://raw.githubusercontent.com/djayuffe/soapy_power/v1.16.0/docs/images/all-sessions.webp)

## Highlights

- **All sessions.** A meta-analysis of every analysed session. Each measured trace is refitted blind and then again at up
  to 999 random wrong times, so a match comes with a probability of chance. Passes are pooled per downlink to show
  carrier offsets, how stable the receiver is between sessions, and pass timing. The passes are shown in 3D.
  [Method and limits](https://github.com/djayuffe/soapy_power/blob/v1.16.0/docs/META_ANALYSIS.md)
- **Satellite traceback.** Picks up the traces a report has already measured, ranks candidate orbits, and says plainly
  whether the trace settles the question. It can ask SatNOGS Network what other stations heard at the time.
- **More data sources behind one button.** CelesTrak elements and SATCAT, and GFZ space weather, next to the SatNOGS DB.
  Each has its own refetch interval and keeps earlier data when a fetch fails.
- **One workspace.** GeoQFH, Doppler studio, the interactive waterfall and the atlas open inside the console, and the
  overview lists every feature. Light, dark and automatic themes.
- **Raw IQ recording and decoding** for a selected satellite (receive only, through the hardware queue).
- **Clearer scan reports** that start with the findings and separate Doppler matches from mere possibilities.
- **Session upkeep.** Permanent delete, empty trash, ZIP removal and an audit trail.

[Screenshots](https://github.com/djayuffe/soapy_power/blob/v1.16.0/docs/SCREENSHOTS.md) use synthetic data.

## Important fixes

- Objects with catalogue numbers from 100000 up (new since July 2026) were missing from the search for unknown signals.
  Press **Update all sources** once after upgrading, and generate a report again to include them.
- Doppler tracks could be drawn on an incomplete last sweep, which hid most measured traces.
- The console now finds a Python that has the science packages, so predictions work after a standard macOS setup.
- On Windows a report could be published once but not updated.

The full list is in the [changelog](https://github.com/djayuffe/soapy_power/blob/v1.16.0/CHANGELOG.md).

## Install and upgrade

Install SoapySDR, its Python bindings and your receiver driver separately. Then, in the Python that can import them:

```sh
python -m pip install 'soapy_power[radio] @ git+https://github.com/djayuffe/soapy_power.git@v1.16.0'
```

The attached wheel and source archive are alternatives. Restart the console and the runner when idle. Existing captures,
profiles and reports need no migration.

## Known limits

- Raw IQ recording has been tested in software only, not on a receiver.
- Packet decoding is experimental. A Doppler match or a frequency match is not a decoded identity.
- Power levels are relative. Absolute calibration needs reference equipment; see the
  [measurement roadmap](https://github.com/djayuffe/soapy_power/blob/v1.16.0/docs/MEASUREMENT_ROADMAP.md).

## Checksums

`shasum -a 256 -c SHA256SUMS.txt` (macOS) or `sha256sum -c SHA256SUMS.txt` (Linux).
