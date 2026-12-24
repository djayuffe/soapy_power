# Orbit theatre

Open **Orbit theatre** in the console. It draws every satellite in the local SatNOGS cache whose elements are at most 14
days old. It works offline and never touches the receiver. It needs WebGL 2; without it the page says so, and the other
satellite views still work.

| Control | What it does |
|---|---|
| Globe, Ride along, From your station | Camera. Double-click a satellite to ride along |
| All, Above horizon, Matched by you | Which satellites are drawn. The last one uses the [meta-analysis](META_ANALYSIS.md) |
| Colour by | Downlink band, sunlight, height, or your matches |
| Speed, slider, Now | Up to 300 times real time, within six hours of now |
| Tour | Changes satellite and camera every 13 seconds |
| Save picture | PNG of the current view. It can show your station, so check it before you share it |

Drag to turn, use the wheel to zoom. With the keyboard: arrow keys, plus, minus, and space to pause.

## What is real and what is not

- Positions, range, Doppler, rise and set times are SGP4 predictions from cached elements. Nothing shown is a reception.
- The Sun, day and night, Earth's shadow (a simple cylinder) and the stars (Hipparcos, brighter than magnitude 3.5) are
  in their computed places. Land is Natural Earth 1:110m; its colours and texture are invented, and there are no clouds.
- "Above horizon" and the links use the geometric horizon. The station view also draws your saved horizon profile.
- Spacecraft are generic shapes drawn far larger than life. The aurora is a sketch whose size follows the Kp index.
- Tails and "All orbits" assume near-circular orbits, so they are left out for eccentric ones. The selected orbit is exact.

## Renderer

`soapypower/web/gpu3d.js` is a small WebGL 2 renderer without dependencies. Satellites are propagated a few times per
second and moved in between on the GPU. If the machine cannot keep up, the resolution drops before the frame rate.
