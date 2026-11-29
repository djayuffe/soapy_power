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
