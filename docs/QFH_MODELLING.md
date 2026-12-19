# QFH receive-antenna modelling

Open **Satellite operations → QFH antenna model**, or **GeoQFH → Antenna**.
The profile is shared by the main GUI, GeoQFH, scan references, sky readouts,
spectrum candidate metadata, recording-time orbital exports and automatic 3D
reports. Saving a profile describes your receive setup; it does not detect the
connected antenna, retune the receiver or modify measured spectrum levels.

## Model choices

| Model | Inputs | What it establishes |
| --- | --- | --- |
| Analytic envelope | Heading, tilt, north/axial focus, axial depression/width, assumed efficiency and axial ratio | Normalized scenario gain and polarization overlap; no construction or impedance prediction |
| Measured/solver grid | Source, frequency anchors, installed ENU RHCP/LHCP realised power gain | Interpolated user-supplied gain; provenance remains a source assertion |
| QFH prescribed-current wires | Loop diameter/height, turns, second-loop scale, winding, orientation, feed amplitude/phase, uniform/cosine loop currents and efficiency | Far field of explicitly declared wire currents; not a solved feed, match or self-phasing design |

The two bifilar loops each contain two helical legs and top/bottom diametric
bridges. `loop_ratio` scales both diameter and height of the second loop.
Loop wire length is approximately
`2 sqrt(height² + (π diameter turns)²) + 2 diameter`.
The generated paths are retained in metres in installed east/north/up coordinates.
The default geometry is exploratory, not a manufacturing specification.

The filament calculation sums
`I Δl exp(+j k n·r)` at segment midpoints and removes the longitudinal
component. Two loop excitations have the selected amplitude ratio and phase.
The `cosine` current is `cos(2π s / loop_length)` around each closed loop;
`uniform` is spatially constant. Neither is inferred from wire diameter,
conductivity, feed impedance or resonant behaviour. The fields are normalized
using equal-solid-angle quadrature, with a user-assumed total efficiency.
Generated circular-component powers below `1e-12` of the peak are set to zero
as a numerical floor; this is not a predicted cross-polar isolation measurement.

The phasor convention is `exp(+jωt)`; for an outward wave RHCP is
`(eθ − j eφ) / √2`. Feed phase sign, winding and observation direction affect
the radiated hand. The generated profile's display hand is selected from the
stronger zenith component at its reference frequency. Changing a label does not
change the computed polarization. Currents, orientation and geometry do.

This model does **not** solve mutual coupling, input impedance, S11/VSWR,
self-phasing from unequal resonances, matching, cable common-mode currents,
ground, support dielectric or mast interaction. Import a measured or EM-solver
realised-gain pattern to characterize those effects. Relevant primary research:
[NASA/JPL quadrifilar synthesis](https://ntrs.nasa.gov/citations/20020068968),
[NASA antenna configuration study](https://ntrs.nasa.gov/citations/19770024410).

## Editing, previewing and publishing

The main editor exposes the analytic parameters, polarization scenario,
frequency coverage, cable loss, noise figure, temperature assumptions and noise
bandwidth. The complete JSON editor exposes every profile field. Import a full
profile or a GeoQFH-style power grid, validate with **Preview model**, then
**Save receive model**. **Generate QFH field preview** runs a bounded CPU-only
child. Generation and preview do not save the model or access an SDR.

GeoQFH loads the saved profile at startup and offers explicit reload/publish
buttons. Its pattern, cuts, sky map, optimiser inputs, local 3D and link budget
use the shared pattern. Generated QFH wire paths overlay the radiation plot;
the wire overlay is independently scaled and does not share the lobe's gain
radius. A loaded profile uses the declared fixed antenna temperature, cable
loss, receiver noise figure and bandwidth. Local GeoQFH sky/ground temperature
exploration remains available; publishing stores the declared **fixed** antenna
temperature and reloading selects that mode. The analytic optimiser explores
scenario focus/heading, not physical wire dimensions or a calibrated decoder.

Unknown incoming polarization uses an **unpolarized ensemble mean** (half the
sum of the circular components). It is not a verified satellite polarization.
For a circular wave the corresponding RHCP/LHCP realised gain applies. A
particular linear wave requires relative complex phase; power-only imported
grids return unavailable and linear-gain bounds rather than inventing phase.
The analytic ellipse accepts an explicit linear-angle scenario; its axial
ratio is an assumed constant, not a measured direction-dependent property.
See the [polarization overlap equations](https://antenna-theory.com/basics/polarization.php).

Power-grid format:

```json
{"source":"Lab or solver description", "kind":"measured",
 "bands":[{"mhz":435, "na":36, "ne":19,
           "rhcp":["684 nonnegative linear realised gains"],
           "lhcp":["684 nonnegative linear realised gains"]}]}
```

Replace the illustrative string entries with numeric arrays. Azimuth is north,
clockwise, with endpoint 360° excluded. Elevation runs from −90° to +90°,
inclusive; row-major order indexes `elevation * na + azimuth`. Grids are already
in their installed ENU orientation. Analytic tilt/efficiency/axial ratio are not
applied a second time to imported grids. Source efficiency and mismatch must
already be reflected in the realised gain.

Angular interpolation wraps through north and is bilinear in **linear power**.
Frequency anchors are unique and ascending; interpolation between them is also
in linear power. Outside the anchor range or declared coverage the response is
unavailable. A single-frequency grid supports that frequency only. There is no
implicit ±0.5 MHz validity window. This changes the earlier browser-only import
behaviour. Missing samples, unsupported linear polarization and model nulls are
not replaced with zero dBi.

Noise temperature is referred to the antenna terminal:

`Tsys = Ta + (L − 1) Tphysical + L × 290 × (10^(NF/10) − 1)`

where `L = 10^(cable_loss_dB/10)`. `G/T` uses effective antenna gain and this
antenna-referred temperature. Net signal gain separately subtracts cable loss.
Noise power is `k Tsys B`. Temperature, NF, efficiency and polarization remain
assumptions; no absolute received SNR is asserted without transmitter EIRP and
propagation evidence. The antenna model never levels spectra, removes spurs,
changes measured phase or alters anti-spur acceptance thresholds.

## Acquisition and historical evidence

The profile lives under `antenna` in private `sessions/qth.json`; saving preserves
observer coordinates and horizon data and uses the existing atomic observer
history. Clearing removes only the active antenna profile.

* The macOS runner and expert GUI acquisitions freeze an independent
  `antenna-reference.json` before RX, including the profile hash, input kind and
  timestamp. Interrupted/resumed captures keep the first frozen model.
* Runner captures explicitly marked `terminated` retain model context but do
  not apply gain estimates. The expert acquisition assumes the user-configured
  antenna connection; it does not verify a physical connection.
* Orbital snapshots retain the profile in frozen `reference/qth.json` too.
  Antenna changes alter prepared-target identity and require a new review.
* Main sky playback uses its saved prediction snapshot. Spectrum marker model
  responses use the selected capture's frozen antenna, frequency and timestamp.
  Antenna gain does not decide whether a satellite exists or a signal matches.
* Report generation uses frozen model context, never today's profile to change
  a historical capture. Combined reports retain a registry of distinct models,
  bind candidate estimates by source SHA-256, and offer a displayed-profile
  selector. Identical capture bytes with conflicting antenna contexts remain
  ambiguous rather than receiving an invented association.
* When present, automatic reports add `antenna-model.png`, a vector PDF and
  complete profile JSON. The 3D sky view embeds the lobe and physical wire paths;
  a checkbox controls this non-pickable layer. Its model frequency, normalization
  and wire scaling are recorded in scene exports.
* Native candidate metadata includes aligned model gain/G/T values at saved
  predicted azimuth/elevation and observed RF. Missing directions and
  out-of-coverage samples stay unavailable. Raw PSD without direction has no
  invented pointing correction. JSON/scene exports retain model assumptions.
* Recording-time orbital JSON and `orbital-antenna.csv` carry the same estimates
  for each retained reported downlink. Masked points remain geometry samples;
  model gain is not proof of a viable terrain path or reception.

For manual capture workflows, freeze the model explicitly before starting RX:

```sh
python -m soapypower.antenna freeze --sessions sessions \
  --session sessions/MY_CAPTURE --input-kind antenna
```

The session directory must already exist. For a stand-alone wire model:

```sh
python -m soapypower.qfh examples/qfh/435mhz-geometry.json \
  --out /tmp/qfh-profile.json
```

GET `/api/antenna` returns the saved profile, hash and preview; optional
`?session=SESSION` selects its independent antenna snapshot or frozen observer reference. POST `/api/antenna`
accepts `save`, `preview` or `clear`. POST `/api/antenna/compile` accepts only the
bounded geometry schema and generates a draft. Writes require the GUI's local
CSRF token; no arbitrary network URL or external solver command is accepted.
The general POST budget remains 16 KiB; only these two pattern endpoints allow
up to 4 MiB. Profiles have a 3 MiB limit and imported grids a 32768-cell budget.

The main panel also includes structured geometry fields, 137.5/435 MHz starting
scenarios and interactive draft wire/lobe canvases. See
[Satellite radio tools](SATELLITE_RADIO.md) for the integrated workflow.
