# Overview instrument audit — 2026-12-02

## Findings and implementation

- A grouped FFT preview previously labelled the group's maximum at the group's
  centre. The raw-bin peak frequency is now exported separately and used for
  inspection and peak annotations. Bucket centres remain the envelope geometry.
- Added explicit raw resolution, preview stride/masking, source file, unit/context
  isolation and display-age information. Context hashing now includes units.
- Added cursor inspection, bounded zoom, local peak markers, selected downlink
  highlight, guarded max hold and browser-local freeze with a reference snapshot.
- The IF history retains full-frame geometry and actual acquisition gaps when
  only the spectrum is zoomed.
- Added an interactive east/north/up unit dome with explicit live/frame clocks,
  keyboard and pointer controls, horizon masking, selection, az/el, range/range
  rate, transmitter-specific Doppler and predicted receive centre.
- Frame prediction scope no longer inherits an unrelated satellite browsing
  filter. Current catalog filtering and recorded-frame scope remain separate.
  A targeted regression caught and corrected an initial over-broad catalog filter.
- Exported positive, finite frame slant ranges; added scope to prediction cache
  identity. Existing frozen-reference integrity and TLE-age rules remain in use.
- Current/frozen references, interpolation intervals and missing geometry remain
  explicit. No extrapolation or satellite-identification claim is introduced.

## Verification

Synthetic tests check peak-frequency correctness, masks and estimated bins,
context/unit changes, independent catalog/frame scopes, range export, clock
selection, missing timezone handling, max-hold resets and frozen-state isolation.
Existing GUI, satellite, atlas and navigation tests run alongside them. Browser
checks use saved and ongoing captures without issuing receiver control requests:
freeze, max hold, keyboard zoom, live dome and acquisition-time candidate selection.
Full regression and final focused results are saved with the task validation.

## Bounds

The preview is capped at 600 points. Its maxima/median are display summaries, not
raw-resolution fitting, calibrated noise estimates or SNR. Sky drawing shows at
most 48 returned objects at up to four updates/second and sleeps when not visible.
Propagation keeps the existing 4096-candidate, 512-world-object and response-size
limits. A missing/expired reference leaves geometry unavailable. Display freeze
uses the prediction snapshot available at the instant it was requested.
