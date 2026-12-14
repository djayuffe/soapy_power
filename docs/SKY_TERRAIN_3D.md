# Terrain, celestial overlays and physical receive geometry

GeoQFH **Sky POV** uses the cached Kartverket DTM/DOM rasters as a projected
ENU terrain mesh, with a separate 360-degree computed raster horizon to retain
ridges missed by the display mesh. Missing raster cells remain missing. The
operational elevation mask is an independent overlay; it is not used to invent
terrain. The view uses the receiver observer, declared source-to-ellipsoid datum
offset, installed height and shared UTC/playback clock. Nighttime terrain colors
are height/slope shading, not aerial imagery or a live camera image.

The terrain toggle, radius selector, operational-mask toggle and gain overlay
are independent. **Load cached / real terrain** uses the receiver's existing
terrain workflow and downloads through the host when the cache is unavailable.
The mesh is bounded to 120 angular by 30 radial subdivisions and cached until
rasters, height, radius or geometry settings change. The detailed horizon is
retained separately from this display level of detail. Coverage in the readout
is the fraction of sampled mesh nodes, not a guarantee of a clear RF path.

Celestial overlays use an offline extract of 285 Hipparcos stars with Johnson
V magnitude < 3.5 and Astronomy Engine 2.1.19 for Sun, Moon and planets. The
catalogue retains source hashes, epoch and proper-motion units. Star vectors
advance from ICRS epoch J1991.25 using tangent-plane proper motion and transform
to the equator of date with precession/nutation. Stellar parallax and annual
aberration are omitted; this is a sky-orientation overlay, not a precision
astrometric pointing solution. Solar-system bodies use topocentric apparent
ephemerides. Magnitudes and marker sizes are symbolic; Moon illumination is
reported numerically, not represented as a camera image.

Standard optical refraction is an explicit optional atmosphere assumption. It
does not bend the RF geometry or change the operational terrain mask. Daylight
stars are hidden by default, with a separate educational overlay option. All
positions follow the same UTC clock. Click a celestial marker for catalogue
metadata or a satellite marker for radio/catalogue data. PNG and JSON exports
retain model scope, time, camera, source provenance and assumptions. Observer
coordinates are not explicitly included in these exports.

## Antenna controls

The GeoQFH **Antenna** page now contains the complete QFH wire editor: diameter,
height, turns, second-loop scaling, winding, feed phase/amplitude, installed
orientation, efficiency, current model, segmentation and frequency anchors.
Starting scenarios scale with frequency and are not validated build drawings.
Generated profiles are drafts until **Publish model to scans & reports**.
Loading a saved profile restores its geometry fields. Full profile JSON and raw
measured/solver gain grids can be imported and validated before publication.

Lobe modes include co-polar, cross-polar, both, total power, incoming-polarization
scenario and axial ratio. Radius represents square-root power gain; axial ratio
is a color dimension on the total-power lobe. Pattern bounds follow the data,
so high-gain lobes are not clipped to the old fixed cube. Wire overlays are
independently scaled and identified as such. The declared-current calculation
still does not solve impedance, coupling, self-phasing, mast or ground currents;
see [QFH modelling](QFH_MODELLING.md).

## Space-to-antenna geometry

Physical scale is the default. The antenna is the origin of a WGS84 ENU frame;
positions and atmospheric-height intersections use the ellipsoid and geodetic
heights. All objects in a scene use one UTC epoch, including when the selected
pass is shown at culmination. Scenario atmospheric layers are constant geodetic
height surfaces, not measured ionospheric or weather boundaries.

The optional nonlinear altitude display uses
`h_display = 200000 asinh(h / 50000)` in metres and transforms the observer and
all scene points consistently. It preserves a zero antenna origin at every
latitude. Its altered scale is explicitly shown and exported. It must not be
used to measure physical distances from the rendered image.

The local view is bounded by slant radius, including 5 m and 25 m antenna-reference
views. The observer origin is declared, not a measured electromagnetic phase centre. It shows real raster heights relative to the antenna, declared QFH wire
paths in physical metres and a bounded first Fresnel volume. The Fresnel mesh
never extends beyond the satellite. Cross-sections use line-of-sight distance
rather than horizontal distance. Clearance is perpendicular to the LOS.
The standard paraxial first-zone formula is `sqrt(lambda s (D − s) / D)`;
this remains a free-space approximation, not a diffraction/full-wave solver.
Optional width exaggeration is a display scale and never changes radio loss.
Exports retain scales, axes, UTC, source metadata, layer heights/slant distances
in metres and model assumptions. Unknown terrain or receiver parameters remain
unavailable; no measured SNR or satellite attitude is inferred.

## Radio Deep Field / automatic reports

Selected RF traces and predicted satellite objects have a structured satellite
metadata panel alongside full embedded JSON. It exposes NORAD/COSPAR, aliases,
operator/country, catalogue status and dates, reported RF/modulation, source
hashes/citations and provisional GCAT associations. Same-data links connect raw
traces to their saved conditional candidates. A raw trace without such a link
is not assigned a satellite just because its frequency looks plausible.

The panel resolves the report's frozen dossier registry, never a live identity
lookup. A historical report without GCAT data retains that absence. Scene and
metadata exports keep complete source records and conditional evidence labels.
Regenerated report generations preserve the original capture and frozen inputs.

## Roads, buildings and local map context

Sky POV has independent roads/paths, buildings, water, green-area and name-label
layers. **Load / refresh roads & buildings** starts a bounded host-side
OpenStreetMap Overpass request around the configured receiver (500 m, 1 km or
2 km). This sends the query region to the map provider. Downloads run outside
the GUI action lock; the browser polls job state. Cache-only reads work offline,
retain source SHA-256 and database/download UTC, and mark caches older than a day.
Moving the receiver invalidates the displayed context. Failed refreshes retain
the prior cache. Map-source failures do not stop sky rendering or scans.

Footprints are extruded in metres above cached DTM ground. `height` tags take
precedence, including metre/foot units; otherwise `building:levels` uses the
explicit assumed storey height. Buildings without either use the adjustable
unknown-height assumption (initially 6 m). `min_height` is supported. Multipolygon
outer and courtyard rings are assembled; roof shapes are simplified flat surfaces.
DTM is used instead of DOM inside the mapped region when buildings are enabled,
to avoid adding a second building over a DOM rooftop. Outside that region the
existing DTM/DOM rendering remains. Missing ground heights skip context geometry.
Road strips use tagged widths or display assumptions and follow sampled DTM;
tunnels are omitted, bridges are draped without an invented deck height. Water
and green polygons are cartographic overlays, not surface classifications derived
from the raster. Painter depth sorting is a visualization approximation, not a
survey-quality occlusion solver.

The same map geometry appears in the local space-to-antenna 3D view. Metadata
exports retain OSM feature IDs, tags, source hashes/dates and height assumptions;
PNG attribution is painted in the view. Map layers never alter the computed RF
horizon, Fresnel clearance or link budget. Public map completeness and tagged
heights are not guaranteed. Data © OpenStreetMap contributors, ODbL 1.0:
<https://www.openstreetmap.org/copyright>.

## Sea and inland-water appearance

Sky POV includes an **offline sea surface** using the bundled Natural Earth
land topology (world-atlas 2.0.2). The underlying map scale is **1:50,000,000**;
it is not a 50 m shoreline survey. Small islands, narrow fjords, quays and tidal
shorelines may be unresolved. Available raster relief above the configured sea
level constrains the ocean mask so coarse coast data does not flood positive
local terrain. Negative terrain height alone never classifies inland land as sea.
Antimeridian, polar-cap and polygon-hole handling are tested. No new external
requests or location disclosure is needed for this layer.

**Sea surface**, **Coastline**, **Sun glint**, appearance and **Sea level / tide
scenario** are separate controls. Sea level is in metres in the declared terrain
source datum, initially zero. The existing ellipsoid/source-datum offset remains
in effect. The apparent sea surface uses the same distance-curvature correction
and configured effective-Earth-radius factor as the terrain display. The sea can
remain visible with raster terrain hidden; missing raster cells over classified
open ocean use this declared surface, while unknown land remains unknown.
The displayed shoreline is a mesh approximation, constrained by sampled raster
heights, rather than the full-resolution coast of a hydrographic chart.

Calm water has distance haze and daylight-dependent color. Animated shimmer is a
cosmetic color modulation tied to the shared UTC clock; pause/playback/export
therefore refer to the same instant. Sun glint uses an analytic flat-water
reflection lobe. Neither setting represents measured waves, wind or weather.
There is no bathymetry, measured tide feed, wave displacement, RF sea reflection
or sea-path propagation model. The existing RF mask, clearance and link budget
are unchanged by these controls.

Cached inland-water polygons use a constant level estimated from median DTM
shoreline heights, plus the display curvature correction. This avoids painting
the lake surface over every bump in the height grid, but is still an estimate,
not a water-level observation. Streams remain draped context lines. These local
polygons need an existing map cache; the offline ocean layer does not fetch one.
Sky metadata JSON includes the coast asset SHA-256, scale, license, sea settings,
water-node fraction and visualization scope. PNGs retain the approximate-coast
and level-scenario label.

### Finding layers in the camera

Sky POV places map download state and sea projection state above the canvas.
Enabled road/building checkboxes do not imply a downloaded map cache. Provider
refusals, service errors and missing data remain explicit. Gateway errors get
one equivalent GET retry at the same provider; a refusal is not bypassed.

**Face sea** points the camera at a sampled ocean direction, preferring a target
without a nearer horizon-defining obstacle. It changes only the camera; it does
not remove terrain. Projected water counts exclude polygons outside the canvas
but are not a pixel-level occlusion measurement. A DTM-ground display avoids
turning sampled tree/roof surfaces into a foreground landscape; the DOM display
remains selectable. Both display choices leave the RF mask unchanged.
**Bright map water** is the default visualization contrast. **Natural water
lighting** restores the sun/daylight coloring; neither is an RF model.

**Refine ocean from DTM** connects mesh nodes within 0.5 m of the sea-level scenario (source datum)
to existing coarse ocean seeds through adjacent near-zero nodes. This recovers
some coastal water omitted by the world coastline. Isolated near-zero patches,
unknown heights and negative inland basins are not new ocean seeds. The coarse
mesh may miss narrow barriers, so this is explicitly labeled a DTM-connected
visual inference, not a measured land/water classification. The control and
assumption are retained in metadata. It does not alter the RF terrain mask.

Map job errors persist across GUI restarts. A permanent provider refusal blocks
further retries to that provider instead of being treated as an empty map result.
