# GeoQFH observatory: third-party components

The GeoQFH V18 observatory page (app.js) is integrated from the author's
single-file application. These libraries are vendored unmodified (minified
builds, as they were embedded in that file):

| File | Component | License |
| --- | --- | --- |
| vendor/plotly-3.3.1.min.js | plotly.js 3.3.1 (bundles d3, MapLibre GL JS and others; notices kept in the file) | MIT; bundled parts BSD/ISC/MIT as noted inline |
| vendor/satellite-6.0.1.min.js | satellite.js 6.0.1 (SGP4/SDP4) | MIT |
| vendor/proj4-2.12.1.min.js | proj4js 2.12.1 | MIT |
| vendor/geotiff-2.1.3.min.js | geotiff.js 2.1.3, with the bundled Esri LERC decoder | MIT; LERC Apache-2.0 (notice kept in the file) |
| vendor/topojson-client-3.1.0.min.js | topojson-client 3.1.0 | ISC |
| vendor/world-atlas-2.0.2.js | world-atlas 2.0.2 land topology from Natural Earth | ISC; Natural Earth data public domain |

Data served by the receiver host, not bundled:

* Terrain: Kartverket DTM/DOM (hoydedata.no), CC BY 4.0, via wcs.geonorge.no.
* Satellites: SatNOGS DB, CC BY-SA 4.0; orbital elements from SatNOGS / CelesTrak.
* Address lookup (optional): Kartverket address register (ws.geonorge.no).

Added scene components:

* `vendor/astronomy-2.1.19.min.js`: Astronomy Engine 2.1.19, Don Cross,
  MIT. Unmodified official release; full notice in `astronomy-LICENSE.txt`.
  SHA-256 `f41139a87941ea017ab902b954c9389fa27ea72083d7fab4971756d7769d14e6`.
  Source: https://github.com/cosinekitty/astronomy/tree/v2.1.19/source/js
* `bright-stars.json`: numeric bright-star astrometry derived from ESA 1997,
  Hipparcos Main Catalogue I/239, Johnson V < 3.5, via CDS VizieR's Harvard
  mirror. Epoch J1991.25, ICRS; proper motions in mas/year, RA includes cos(dec).
  Display designations cross-matched to Hoffleit & Warren 1991, V/50, within
  0.02 degrees; HIP remains the primary identifier. This factual data extract
  is attributed separately from the software MIT license. Full source hashes,
  selection and retrieval date are embedded in the JSON.
  https://vizier.cfa.harvard.edu/viz-bin/VizieR?-source=I/239/hip_main
  https://vizier.cfa.harvard.edu/viz-bin/VizieR?-source=V/50/catalog
  CDS data-use policy: https://cds.unistra.fr/vizier-org/licences_vizier.html

Optional local roads, building footprints, water and green-area context:
© OpenStreetMap contributors, Open Database License 1.0 (ODbL).
https://www.openstreetmap.org/copyright
Downloaded feature caches retain source hashes and timestamps; map images retain
visible attribution. The OSM database is separately licensed from application code.
