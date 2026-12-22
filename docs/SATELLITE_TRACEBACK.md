# Satellite traceback and source evidence

Open **Satellite operations → Satellite traceback** and enter a NORAD ID or
COSPAR designation, including unknown objects without reported transmitters.
The dossier exposes catalog records, all cached element epochs, co-launched
objects, transmitter reports, imported assertions, source SHA-256 digests and
snapshot dates. Sibling buttons open their dossiers. Export evidence JSON for
reproducibility. This lookup reads local files and never starts reception or
fetches an arbitrary URL. The endpoint is
`GET /api/satellites/traceback?object=2026-106E`; optional `session=SESSION`
uses that session's frozen reference when available and labels the scope.

## Reproducible offline report

```sh
python -m soapypower.satellite_traceback 69101 \
  --reference sessions --out sessions/satellite-69101/analysis
```

Outputs self-contained `index.html` and `traceback.json`. Add
`--frequency-hz 401500000` for RF geometry at the chosen frequency. Derived
perigee/apogee, period, inclination and RAAN use SGP4 mean elements. Free-space
loss uses `20 log10(4πdf/c)`. Circular speed and ideal zenith pass duration are
explicit approximations, not local predictions, link budgets or RF calibrations.
Alternate TLE epochs remain separate; no cached epoch is silently called current.

For an explicit primary-source GCAT refresh, add `--refresh-gcat`; this downloads
only the fixed official HTTPS TSV, with a 30-second timeout and 64 MiB limit.
Or use `--gcat-tsv /path/to/satcat.tsv` for an offline import. Exact NORAD and
COSPAR launch-cohort rows are saved under `REFERENCE/gcat/objects.json`, together
with the full TSV SHA-256, acquisition timestamp and GCAT attribution. Imports
preserve source fields, NNA and uncertainty markers. A COSPAR-only crosswalk
is labeled provisional, independently of direct SATCAT matches. Failed imports
preserve the previous file. Data: GCAT, J. McDowell, CC-BY-4.0,
<https://planet4589.org/space/gcat/>. A source assertion is not decoded identity.

Optional `REFERENCE/satellite-claims.json` is an array of records with `norad`,
`field`, `value`, `source`, and optional `source_url`, `status`, `note`. See
`examples/satellite-traceback/satellite-claims.json`. Imported assertions always
retain an independent-verification warning, even if their input says confirmed.
The example records the supplied research assessment; it is not an authoritative
identity mapping. Keep it separate from live catalogs.

## Compare an observed RF trace against all cached launch siblings

```sh
python -m soapypower.satellite_traceback 69101 \
  --reference sessions/CAPTURE/reference \
  --trace /path/to/trace.json --qth sessions/CAPTURE/reference/qth.json \
  --max-age-days 7 --out sessions/satellite-69101/analysis
```

`trace.json` must be an array of `[UTC Unix seconds, observed Hz]`, 8–20000
finite points, strictly increasing, spanning 30–7200 seconds. Supply one coherent
resolved trace; do not concatenate unrelated peaks or use masked/estimated PSD
bins. The tool evaluates every cached same-launch orbit, including objects
without transmitters. Coverage can be incomplete. A maximum of 256 objects bounds
work. Each object uses its nearest eligible epoch; stale TLEs, propagation errors
and any below-mask points exclude that candidate. Terrain masks use the existing
satellite geometry implementation. There is no interpolation across data gaps.

The model is `received = fitted_carrier × (1 − range_rate / c)`. Exactly one
constant carrier is fitted; no free time shift or frequency drift can absorb an
incorrect orbit. Output includes observed/predicted/residual Hz, azimuth,
elevation, range, RMS, constant-carrier baseline, source element set, capture-time
age check, input trace digest, observer and largest sampling gap. Rankings are
descriptive RMS, not probabilities or confirmed attributions. Close launch
siblings can remain indistinguishable. Receiver oscillator drift, LO/DC spurs,
clock errors, intermittent transmission and unknown modulation remain independent
checks. Repeat passes, LO-offset controls, disciplined clocks and decoded payload
identifiers can supply additional evidence; this feature does not claim them.

## Automatic reports and 3D exports

Automatic observatory reports embed dossiers from their native candidates’
frozen capture references. The 3D object's resolved metadata and JSON
and scene exports retain this context alongside the original fit metadata.
Reference files and the traceback code enter the atomic report publication input
hashes. Historical reports do not silently enrich their fits with the current
catalog. Combined reports retain source-specific dossier references rather than applying one capture’s identity context to another.

The standalone traceback CLI offers catalog research and capture-time comparison.
The GUI exposes dossiers and bounded detached comparison workers; CPU-heavy fitting runs outside HTTP handlers. A reported downlink, catalog status or visualized spacecraft
model does not prove identity, mission, operator, encryption or reception.

## GUI controls and capture-time jobs

**Satellite operations → Satellite traceback** provides current-cache or frozen
capture lookup. Enter a capture directory, or leave the field blank to use the
selected session. Identity lookup labels its actual reference scope. A comparison
requires a verified frozen `reference/` with observer and orbital elements; it
never falls back to today's elements or position.

1. In a 3D report, select a retained RF trace or satellite candidate and choose
   **Export trace for traceback**. This exports the observed RF samples, not the
   fitted Doppler curve. The JSON retains a claimed capture hash.
2. Import that file in the traceback comparison controls, select its capture,
   choose NORAD/COSPAR and the element-age limit, then **Compare frozen capture**.
   Plain `[UTC Unix seconds, Hz]` JSON arrays are also accepted. Association of an
   imported trace with a capture remains user supplied; the tool does not prove
   that an arbitrary uploaded trace came from a named receiver.
3. Watch job status; **Cancel traceback job** requests cancellation, and **Retry
   in new job** preserves the original evidence and starts a new ID. Reloading
   the page recovers the last job ID from session storage. Workers survive GUI
   restarts, and interrupted workers are reported rather than left running.
4. Open the atomic HTML report, JSON, per-sample CSV or PNG/PDF comparison plot.
   All rejected orbits retain their reasons; a chart with no eligible orbit is
   an explicit negative result. Raw timestamps and sample gaps are preserved.

**Refresh official GCAT for object** is an explicit background operation against
one fixed official HTTPS TSV. It changes the current research cache and publishes
its own public reference snapshot/report. It never edits a capture's frozen
identity evidence. Network failures retain the previous cache; cancelling during
network I/O may wait for its timeout. Only one traceback worker runs at a time.
Comparison jobs are capped at 90 seconds, 256 launch objects, 20000 points and
250000 sample-object evaluations. Age controls accept >0 to 30 days. No receiver
lease or tuning action is performed.

New orbital snapshots include GCAT rows, source provenance and imported claim
records, plus the wide catalog even when the cache uses atomic generations.
Automatic 3D reports preserve distinct dossier references per capture and NORAD.
Identical capture hashes with conflicting reference contexts remain ambiguous.
The embedded selected-object metadata and scene exports resolve those dossier
references locally; historical reports do not silently use a later GCAT update.
Observer coordinates remain in private frozen references and are withheld from
published Doppler-comparison metadata.

## Evidence from outside the capture

With **Ask SatNOGS Network what other stations heard** ticked, a comparison also sends the NORAD number and the
dates (three days either side of the trace) to `network.satnogs.org`. Nothing about your station or signal is sent.
Untick it to keep the comparison offline. The dossier then adds a section with:

- receptions by other stations: rated good, confirmed by decoded data or a marked waterfall, and attempts that heard nothing;
- the fitted carrier against the frequency those stations tuned to;
- the best orbit refitted with the elements those stations used closest to the capture;
- SATCAT status of the launch cohort, and Kp and F10.7 around the capture, when those sources have been updated.

These data are fetched after the capture. They never enter the frozen reference and never change the ranking. A
reception elsewhere shows that a satellite was transmitting, not that your trace is that satellite.

| Source | Updated by | Minimum interval | Stored in |
|---|---|---|---|
| SatNOGS DB | Update all sources | none | `sessions/satdb` |
| CelesTrak GP elements | Update all sources | 2 hours | `sessions/catalog` |
| CelesTrak SATCAT | Update all sources | 20 hours | `sessions/external/satcat.json` |
| GFZ Kp and F10.7 | Update all sources | 3 hours | `sessions/external/space-weather.json` |
| SatNOGS Network | Traceback comparison | 1 hour per object and time | `sessions/external/receptions/` |
| GCAT | Refresh official GCAT for object | none | `sessions/gcat` |

After a refusal (301, 403, 404 or 429) a source is left alone for two hours, after a server error for 15 minutes.
