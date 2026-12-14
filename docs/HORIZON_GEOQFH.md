# Terrain horizon mask and the GeoQFH observatory

soapy_power hides satellites behind the local terrain, not only below a
constant minimum elevation. The mask applied everywhere is

    mask(az) = max(min_elevation_deg, horizon(az))

where `horizon` is a 360-sample, one-degree elevation profile, interpolated
linearly with wrap-around through North. Pass search, AOS/LOS refinement, the
live/playback sky view, spectrum annotations, superscan identification,
Doppler stacking, the pass timeline page and the orbital report pages all use
this mask. Orbit-shape matching of an observed carrier does not apply it,
because a received signal is evidence of a path. The match instead reports
`below_mask_fraction`, for example when diffraction is suspected.

## Where the mask lives

The profile is stored inside the private observer file `sessions/qth.json`
under `horizon`:

```json
{"lat_deg": …, "lon_deg": …, "alt_m": …, "min_elevation_deg": 0,
 "horizon": {"version": 1, "source": "terrain", "label": "…",
             "el_deg": [360 values], "dist_m": [360], "cover": [360],
             "params": {"agl_m": 6, "dom_exclude_m": 15, "refraction_k": 1, …},
             "position": {"lat_deg": …, "lon_deg": …}, "generated_utc": "…"}}
```

* **Frozen with every acquisition.** Session references copy `qth.json`, so a
  report regenerated later uses the mask that was in force at capture time.
* **Bound to prepared targets.** The observer identity includes a digest of the
  applied profile. Changing the mask invalidates a reviewed target, as moving
  the observer does. Observers without a profile keep their previous identity.
* **Never applied for another position.** A profile records the point it was
  computed for. If the observer moves more than 25 m, the profile becomes
  *stale*: it is shown, but not applied, until it is recomputed.
* **Private.** A horizon profile is a location fingerprint. It stays in
  `sessions/` (git-ignored), report bundles record `qth.json` by name only and
  public report data contain the profile and its summary, never the position,
  ground height or obstacle distances.
* **Validated.** Malformed profiles are rejected loudly. Predictions fail
  instead of silently falling back to a flat mask.

Sources: `terrain` (computed from Kartverket rasters), `manual` (the GeoQFH
eight-sector profile, sector *i* centred on azimuth 45·*i*) and `grid` (an
imported 360-sample profile, for example from the GeoQFH grid lab).

## Computing the terrain profile

The receiver host computes the profile itself, so the browser needs no
external network access:

```bash
# download Kartverket DTM/DOM around sessions/qth.json, compute, publish
python -m soapypower.terrain refresh --sessions sessions --agl 6 --dom-exclude 15 --refraction 1
python -m soapypower.terrain apply   --sessions sessions --agl 8   # recompute from the cache
python -m soapypower.terrain download --sessions sessions           # cache only; mask unchanged
python -m soapypower.terrain status  --sessions sessions
```

The console offers the same actions in **SatNOGS → Elevation mask · terrain
horizon**. Jobs run as detached workers. A file lock lets only one job run at
a time, and `terrain-job.json` records each job's state. The stored mask
changes only when a job succeeds. An interrupted worker is reported as such.

Rasters (Kartverket WCS 1.0, EPSG:25833 GeoTIFF, about 15 MB) are cached in
`sessions/terrain/` (mode 0700) with a manifest of SHA-256 digests:

| Layer | Radius | Resolution |
| --- | --- | --- |
| DTM (bare earth) | ±250 m | 1 m |
| DOM (surface, buildings, trees) | ±250 m | 1 m |
| DTM | ±5 km | 10 m |
| DOM | ±2 km | 4 m |
| DTM | ±50 km | 100 m |

Downloads are all or nothing, like the SatNOGS cache. If any layer fails, the
job fails and names every failed layer, and the previous cache and mask stay
in place. Hillshade (`skyggerelieff`) coverages are never selected.

Kartverket omits blocks that contain no data, such as open sea, and writes them
as sparse GeoTIFF tiles. These are read as missing data, never as zeros. The
ray march then falls back to the next coarser layer, so a fjord is sampled from
the 100 m model instead of being counted as a gap.

Cached rasters are rewritten in one normalised form (uncompressed float32 with
NaN for no data). The host and the browser therefore decode identical numbers.
The original response digests are kept in the manifest.

The ground height under the antenna must come from the 1 m DTM. If it is
missing, publishing is refused, because a coarse model can be metres off and
tilts every nearby obstacle.

The ray march is the GeoQFH V18 algorithm, ported exactly. The port matches the
browser implementation to floating-point precision on synthetic terrain. Each
of 360 rays steps from 2 m to 50 km (1.5 m steps to 300 m, 5 m to 2 km, 12 m to
5 km, then 100 m). The finest raster covering a point is used. Surface heights
are ignored within `dom_exclude_m`, so the observer's own roof or mast cannot
fill the sky. Earth curvature is d²/(2kR). The antenna is at DTM ground +
`agl_m`. Azimuths are true azimuths: the UTM meridian convergence and point
scale are applied. Missing data counts as missing coverage, never as clear sky.
`verified_fraction` reports how many azimuths were sampled to beyond 40 km
with over 98 % coverage.

The standard library and numpy do the work: a small GeoTIFF reader
(uncompressed, LZW, Deflate or PackBits; striped or tiled; horizontal and
floating-point predictors) and an ETRS89 / UTM 33 Krüger-series projection
(matches proj4 to under a millimetre). No GDAL is needed.

## The GeoQFH observatory page

**GeoQFH** in the console toolbar opens `/geoqfh/` in a new tab. It is the
complete V18 observatory: mission view, passes, dimensions explorer, sky POV,
local 3D, globe and map, QFH antenna pattern and optimiser, link and noise
budget, Kartverket 3D terrain with Fresnel profiles, space-to-terrain
propagation, the grid lab, setup and method notes. In the integrated page:

* **Observer.** The observer is soapy_power's. A new address (Kartverket
  address lookup through the host) or new coordinates are saved to
  `qth.json` after confirmation. Nothing location-specific is built into the
  page.
* **Satellites.** Elements and downlinks come from the host's SatNOGS cache.
  The default scope is satellites with a downlink in the selected RF band, for
  example about 300 satellites for 70 cm. The catalogue reloads when the band
  changes. Other scopes are all satellites with downlinks and every cached
  element set; larger sets make the 24-hour pass search proportionally slower.
  **Update SatNOGS data** asks the host to refresh the cache.
* **Terrain.** Rasters come from the host's cache. **Load real terrain** asks
  the host to download them when they are missing. **Download again**
  refreshes them.
* **Mask.** The default horizon source is *soapy_power published mask*.
  **Publish terrain mask** (Terrain view) or **Publish current source** (Setup)
  stores the selected source for soapy_power. For terrain, the host recomputes
  the profile from the same rasters. A comparison plot shows the published and
  the current source.
* **Scan a pass.** *Scan the selected pass with soapy_power…* (Mission) and
  *Scan selected pass…* (Passes) open the console's scan dialog prefilled with a
  custom satellite band around the pass's catalogued downlinks (maximum Doppler
  shift plus 10 kHz), a start 2 minutes before AOS and an end 1 minute after
  LOS. The operator reviews the plan preview and starts the scan there; the
  page queues nothing itself (see [GUI.md](GUI.md)).
* **Security.** The page runs under `connect-src 'self'`. Every remote source
  goes through the host. Plotly's WebGL traces need `'unsafe-eval'`, and this
  page alone gets it. Third-party notices are listed in
  `soapypower/web/geoqfh/LICENSES.md`.

## Reports

The orbital pages of automatic reports (`orbital-az-el-*.png/pdf`) draw the
terrain silhouette in the polar view and on the sky dome. A new azimuth panel
shows each track against the mask profile. Samples hidden by the mask are drawn
faint and dotted, so a cut by terrain does not read as a missing satellite. The
table gives the fraction of each track above the mask, and the subtitle states
the mask source, peak and open-sky fraction. `orbital-az-el.csv` has
`mask_deg` and `above_mask` columns. Superscan identification pages state the
mask and show the profile under the strongest tracks.

Terrain © Kartverket (hoydedata.no), CC BY 4.0. Satellite data © SatNOGS DB,
CC BY-SA 4.0.

Sky POV now projects real raster terrain and an offline astronomical sky, and
the antenna/propagation views expose QFH drafts and WGS84 geometry controls.
See [terrain and 3D scene modelling](SKY_TERRAIN_3D.md) for scales, source data,
physical assumptions and report metadata.
