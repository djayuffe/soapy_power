# Meta-analysis of all sessions

Open **All sessions** in the console and press **Combine all sessions**, or run
`python -m soapypower.meta_analysis --sessions sessions`. The result is published in `sessions/meta-analysis/analysis/`
(`index.html`, `meta-analysis.json`, `traces.csv`). Sessions that have not changed are reused from a cache.

A session takes part when it has a report and a frozen reference (`reference/qth.json` and `reference/satdb`).

## What is tested

1. Every usable trace (at least 8 points over 30 s) is fitted against each satellite that has a listed downlink near its
   frequency, was above the horizon, and has usable elements in that session's own reference. One carrier is fitted. It
   must lie within 20 ppm of the listed downlink.
2. The orbit must explain the frequency change. A fit hardly better than a flat line is left out.
3. The same trace is fitted at up to 999 random wrong times within a day, stopping early once 10 of them fit as well.
   The probability of chance is `(hits + 1) / (wrong times + 1)`, or `hits / wrong times` after an early stop
   (Besag and Clifford, Biometrika 78, 1991).
4. The Benjamini-Hochberg procedure keeps the expected share of false matches at 5%.
5. If another satellite fits within 1.5 times the error, the trace is marked "Several satellites fit" and is not pooled.

## What is pooled

Traces of one satellite within 25 minutes are one pass and count once. Offsets are pooled with a DerSimonian-Laird
random-effects model and Hartung-Knapp 95% intervals.

| Result | Meaning |
|---|---|
| Carrier offset per downlink | Fitted carrier against the listed frequency; both oscillators and any error in the listing |
| Same downlink repeats within | Spread when a downlink is heard in several passes; an upper limit for receiver drift |
| Average offset | Mean over satellites, one vote each; the receiver alone only if transmitter errors average to zero |
| Average pass timing | Seconds later than the elements predict; a common shift points to the computer clock |
| Not yet heard, at least | Chao1 lower bound from satellites heard in one and in two passes; a rough guide |

## Limits

- A match is not a decoded identity.
- Only satellites with a listed downlink in the frozen SatNOGS cache are tested.
- The tracker follows the strongest feature. For wide or two-tone signals that can be a sideband, several ppm off.
- Published files contain azimuth and elevation of the passes, but no observer position or horizon profile.
