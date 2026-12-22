"""Diagnostics for a Doppler comparison: how good a fit is in absolute terms, and how firmly the ranking holds.

The ranking itself stays the plain RMS with one fitted carrier (soapypower.satellite_traceback.compare). Everything here is
computed next to it and never changes the order: a free timing offset or a resampled trace is a question about the fit, not
extra freedom for a candidate to win with."""
import math

import numpy as np

C = 299792458.0
TIMING_RANGE_S = 30.0
MAX_TIMING_SAMPLES = 1500
RESAMPLES = 2000


def point_scatter(t, f):
    """Hz scatter of single points, from each point's distance to the line through its neighbours (robust MAD).

    Independent of every orbit model and insensitive to the smooth Doppler curve. None when fewer than 8 points."""
    t, f = np.asarray(t, float), np.asarray(f, float)
    if len(t) < 8:
        return None
    a, b = t[2:] - t[1:-1], t[1:-1] - t[:-2]
    e = f[1:-1] - (f[:-2] * a + f[2:] * b) / (a + b)
    weight = np.sqrt(1 + (a ** 2 + b ** 2) / (a + b) ** 2)      # exact variance factor for uneven spacing
    e = e / weight
    return float(1.4826 * np.median(np.abs(e - np.median(e))))


def carrier_fit(factor, f):
    """Least-squares carrier for f = carrier * factor, and the residual."""
    carrier = float(np.dot(factor, f) / np.dot(factor, factor))
    return carrier, f - carrier * factor


def timing(topo, l1, l2, t, f, qth, sigma):
    """The along-track timing offset that would fit best, with the carrier refitted at each step.

    Positive: the satellite passes later than its elements say. Uncertainty comes from the scatter; `constrained` is False
    when the trace is too straight to separate a timing offset from the carrier, or the best offset is at the search edge."""
    if len(t) > MAX_TIMING_SAMPLES:
        keep = np.unique(np.linspace(0, len(t) - 1, MAX_TIMING_SAMPLES).astype(int))
        t, f = t[keep], f[keep]

    def rms(dt):
        _, r = carrier_fit(1 - topo(l1, l2, t - dt, qth)[3] / C, f)
        return float(np.sqrt(np.mean(r ** 2))) if np.isfinite(r).all() else math.inf

    grid = np.arange(-TIMING_RANGE_S, TIMING_RANGE_S + .5, 1.0)
    values = np.array([rms(d) for d in grid])
    if not np.isfinite(values).any():
        return None
    k = int(np.nanargmin(values))
    edge = k in (0, len(grid) - 1)
    best = float(grid[k])
    if not edge:                                                   # golden-section inside the bracketing second
        lo, hi, ratio = grid[k - 1], grid[k + 1], (math.sqrt(5) - 1) / 2
        x1, x2 = hi - ratio * (hi - lo), lo + ratio * (hi - lo)
        y1, y2 = rms(x1), rms(x2)
        for _ in range(24):
            if y1 < y2:
                hi, x2, y2 = x2, x1, y1
                x1 = hi - ratio * (hi - lo)
                y1 = rms(x1)
            else:
                lo, x1, y1 = x1, x2, y2
                x2 = lo + ratio * (hi - lo)
                y2 = rms(x2)
        best = float((lo + hi) / 2)
    out = dict(offset_s=best, rms_hz=rms(best), sigma_s=None, constrained=False)
    g = 1 - topo(l1, l2, t - best, qth)[3] / C
    slope = ((1 - topo(l1, l2, t - best + .5, qth)[3] / C) - (1 - topo(l1, l2, t - best - .5, qth)[3] / C)) * float(np.median(f))
    slope = slope - g * np.dot(g, slope) / np.dot(g, g)             # the part a carrier change cannot imitate
    power = float(np.dot(slope, slope))
    noise = max(sigma or 0.0, out['rms_hz'])
    if power > 0 and noise > 0:
        out['sigma_s'] = noise / math.sqrt(power)
        out['constrained'] = bool(not edge and out['sigma_s'] < TIMING_RANGE_S / 6)
    return out


def first_place_share(factors, f, resamples=RESAMPLES, seed=1):
    """Share of block-resampled traces in which each candidate has the lowest RMS (carrier refitted every time).

    Blocks of about sqrt(n) neighbours keep the correlation between adjacent samples. Deterministic for a given trace."""
    f = np.asarray(f, float)
    G = np.asarray(factors, float)
    n = len(f)
    if len(G) < 2 or n < 8:
        return None
    size = max(1, int(round(math.sqrt(n))))
    rng = np.random.default_rng(seed)
    y = f - f.mean()                                               # model minus its mean carrier: keeps the sums well scaled
    base = f.mean()
    wins = np.zeros(len(G))
    for _ in range(resamples):
        index = (rng.integers(0, n, math.ceil(n / size))[:, None] + np.arange(size)).ravel()[:n] % n
        g, v = G[:, index], y[index] + base
        carrier = g @ v / np.einsum('ij,ij->i', g, g)
        wins[int(np.argmin(np.mean((v - carrier[:, None] * g) ** 2, axis=1)))] += 1
    return (wins / resamples).tolist()


def catalogue_carrier(transmitters, norad, carrier):
    """The object's listed downlink closest to the fitted carrier. Agreement also carries both oscillators' errors."""
    rows = []
    for x in transmitters:
        low = x.get('downlink_low')
        if x.get('norad_cat_id') == norad and isinstance(low, (int, float)) and not isinstance(low, bool) and low > 0:
            rows.append((abs(carrier - low), float(low), x))
    if not rows:
        return None
    _, low, x = min(rows, key=lambda r: r[0])
    return dict(listed_hz=low, offset_hz=carrier - low, offset_ppm=(carrier - low) / low * 1e6, mode=x.get('mode'),
                status=x.get('status'))


def conclusion(comparison):
    """(level, headline, reasons) in plain words. Levels: strong, moderate, weak, none. Never an identity claim."""
    r, m = comparison.get('ranking') or {}, comparison.get('measurement') or {}
    eligible = [c for c in comparison.get('candidates', []) if c.get('eligible')]
    if not eligible:
        return dict(level='none', headline='No candidate orbit could be tested against this trace.',
                    reasons=[f'{n} × {why}' for why, n in (r.get('rejection_reasons') or {}).items()])
    best, reasons, score = eligible[0], [], 0
    ratio, sigma = r.get('runner_up_ratio'), m.get('point_scatter_hz')
    if len(eligible) == 1:
        reasons.append('It is the only orbit that could be tested, so nothing rules out a different object.')
    elif ratio is None or ratio >= 2:
        score += 1
        reasons.append(f"The next orbit, NORAD {r['runner_up_norad']}, fits " + ('far worse.' if ratio is None else f'{ratio:.1f}× worse.'))
    else:
        reasons.append(f"NORAD {r['runner_up_norad']} fits almost as well ({ratio:.2f}× the error).")
    share = best.get('first_place_share')
    if share is not None and len(eligible) > 1:
        score += share >= .95
        reasons.append(f'It stays in first place in {share:.0%} of resampled traces.')
    excess = best.get('rms_over_scatter')
    if excess is not None:
        score += excess <= 2
        reasons.append(f"Its error, {best['rms_hz']:.0f} Hz, is {excess:.1f}× the trace's own scatter ({sigma:.0f} Hz)"
                       + ('.' if excess <= 2 else ', so this orbit does not explain everything in the trace.'))
    shift = best.get('timing')
    if shift and shift['constrained']:
        late = abs(shift['offset_s'])
        settled = late <= max(3 * shift['sigma_s'], 2.0)
        score += settled
        reasons.append(f"Its best timing offset is {shift['offset_s']:+.1f} ± {shift['sigma_s']:.1f} s"
                       + (', normal for elements of this age.' if settled else ', more than fresh elements should need.'))
    listed = best.get('catalogue_carrier')
    if listed:
        near = abs(listed['offset_ppm']) <= 10
        score += near
        reasons.append(f"None of its listed downlinks is near the fitted carrier; the closest is {listed['listed_hz'] / 1e6:.4f} MHz." if abs(listed['offset_ppm']) > 100 else f"The fitted carrier is {listed['offset_hz'] / 1e3:+.2f} kHz ({listed['offset_ppm']:+.1f} ppm) from its listed {listed['listed_hz'] / 1e6:.4f} MHz downlink"
                       + ('.' if near else ', a larger error than its oscillator should have.'))
    if len(eligible) == 1:
        level = 'weak'
    elif (ratio is None or ratio >= 2) and score >= 4:
        level = 'strong'
    elif score >= 2 and (ratio is None or ratio >= 1.25):
        level = 'moderate'
    else:
        level = 'weak'
    word = dict(strong='fits this trace clearly best', moderate='fits this trace best, with reservations', weak='has the lowest error, but the trace does not settle it')[level]
    return dict(level=level, headline=f"NORAD {best['norad']}{' (' + best['name'] + ')' if best.get('name') else ''} {word}.", reasons=reasons)
