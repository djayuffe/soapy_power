#!/usr/bin/env python3
"""Session synthesis: one view of a whole run across its partitions (used by analyze_scan_set.py).

Reads only what the partition reports already published (summary JSON, Doppler trace, pass az/el, locator); the
raw capture is not read again. Writes <stage>/synthesis/: five pages (PNG + synthesis.pdf), atlas.html (interactive
timeline and sky), synthesis.json, sky.csv and lines.csv.

  1. Census: every track, event, persistent line, satellite detection and locator verdict on one UTC axis per band.
  2. Where in the sky satellites are heard: for satellites detected at least once in the run (so their transmitter
     was on), the fraction of their in-scan sweeps above the horizon that found them, by azimuth and elevation,
     against elevation and slant range; per pass, heard against maximum elevation (logistic fit).
  3. Link budget: SNR in the detection bin (from the level over the floor) against slant range with one offset per
     satellite; with free space fixed, the rest is the receive pattern up to a constant, on the sky and against
     elevation; relative strength per satellite. Range and elevation move together on a pass, so a free slope
     absorbs the elevation pattern, and censoring of weak far points flattens it too.
  4. Orbits and transmitters: TLE timing error against element age, transmitter offsets (kHz, ppm) and drift,
     locator verdicts and the blind check.
  5. Persistent lines across partitions: recurrence and a gain-step test (a receiver spur rises over the floor when
     the gain drops, an antenna signal does not; same-gain neighbours give the time scatter); events per hour.

Attributions by orbit shape that the unknown-downlink locator rejects stay on the census but out of every statistic.
Levels are dB over the band floor (uncalibrated); every map shows its counts; nothing here is an absolute power."""

import csv, datetime, json, math
from pathlib import Path
import numpy as np

AZ_STEP, EL_STEP = 30, 10
MIN_CELL = 24  # samples (5 s each, about four sweeps) before a sky cell is shown
NULL_CLASSES = ((0.0, 1.5), (1.5, 4.0), (4.0, 999.0))  # excess classes (dB) with their own time-scatter scale
NULL_FLOOR_DB = 0.1
ATLAS_VERSION = 1  # atlas.json layout, read by the receiver console (soapypower/web/atlas.js)
LINE_CLASSES = ('rises as gain drops', 'falls as gain drops', 'mixed', 'no clear response', 'untested')
VERDICT_COLOR = {
    'located': '#59a14f',
    'ambiguous': '#edc948',
    'uncatalogued': '#e15759',
    'unexplained': '#b07aa1',
    'not a satellite pass': '#8fa0bd',
    'not testable': '#5b6b88',
}
KIND_COLOR = dict(
    listed='#59a14f',
    orbit='#76b7b2',
    unknown='#f28e2b',
    common='#5b6b88',
    event='#8fa0bd',
    line='#3b4a66',
    point='#9be37a',
    weak='#9be37a66',
)


# ------------------------------------------------------------------------------------------------- loading
def _rows(path):
    if not Path(path).exists():
        return []
    with open(path, newline='', encoding='utf-8') as fh:
        return list(csv.DictReader(fh))


def _f(x, default=float('nan')):
    try:
        v = float(x)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def _t0(part):
    """Unix time of the partition's first record (the zero of its t_s columns)."""
    if part.get('first_unix') is not None:
        return float(part['first_unix'])
    s = str((part.get('analysis') or {}).get('start', '')).replace(' UTC', '')
    return datetime.datetime.strptime(s, '%Y-%m-%d %H:%M:%S').replace(tzinfo=datetime.timezone.utc).timestamp()


def collect(stage, parts):
    """Every partition's published findings on one absolute time axis."""
    stage = Path(stage)
    D = dict(
        parts=[],
        bands={},
        tracks=[],
        events=[],
        lines=[],
        points=[],
        samples=[],
        passes=[],
        cands=[],
        locator=[],
        blind=[],
        doubtful=set(),
    )
    for n, p in enumerate(parts, 1):
        s = p.get('analysis') or {}
        d = stage / p['report_dir']
        t0 = _t0(p)
        span = float((s.get('timing') or {}).get('span_s') or p.get('record_span_s') or 0.0)
        period = float((s.get('timing') or {}).get('sweep_period_s') or 30.0)
        g = p.get('gain')
        gain = ' '.join(f'{k} {v:g}' for k, v in g.items()) if isinstance(g, dict) else str(g)
        try:
            gain_db = float(sum(g.values())) if isinstance(g, dict) else float(g)
        except (TypeError, ValueError):
            gain_db = None
        step = float(s.get('step_hz') or p.get('step_hz') or 0.0)
        D['parts'].append(
            dict(
                n=n,
                t0=t0,
                t1=t0 + span,
                gain=gain,
                gain_db=gain_db,
                step_hz=step,
                rate_hz=p.get('sample_rate_hz'),
                period_s=period,
            )
        )
        for b in s.get('bands', []):
            B = D['bands'].setdefault(b['name'], dict(name=b['name'], lo_hz=b['lo_hz'], hi_hz=b['hi_hz']))
            B['lo_hz'], B['hi_hz'] = min(B['lo_hz'], b['lo_hz']), max(B['hi_hz'], b['hi_hz'])
            for ln in b.get('lines', []):
                D['lines'].append(
                    dict(
                        part=n,
                        band=b['name'],
                        t0=t0,
                        t1=t0 + span,
                        f_hz=ln['f_mhz'] * 1e6,
                        excess_db=ln.get('excess_db'),
                    )
                )
            for e in b.get('events', []):
                i = e.get('id') or {}
                D['events'].append(
                    dict(
                        part=n,
                        band=b['name'],
                        t0=t0 + e['t_start_s'],
                        t1=t0 + e['t_end_s'],
                        f_hz=e['f_mhz'] * 1e6,
                        width_hz=e.get('width_khz', 0) * 1e3,
                        peak_db=e.get('peak_db'),
                        name=i.get('name'),
                        wideband=bool(e.get('during_wideband')),
                    )
                )
            for t in b.get('tracks', []):
                if t.get('kind') == 'stable' and not t.get('id'):
                    continue
                i = t.get('id') or {}
                if not i:
                    cls = 'common' if t['kind'] == 'common-mode drift' else 'unknown'
                else:
                    cls = 'orbit' if i.get('transmitter') == '(not in the transmitter list)' else 'listed'
                if i.get('locator') and i.get('norad') is not None:  # an orbit-shape attribution the locator rejects
                    D['doubtful'].add((n, int(i['norad'])))
                D['tracks'].append(
                    dict(
                        part=n,
                        band=b['name'],
                        kind=t['kind'],
                        t0=t0 + t['t_start_s'],
                        t1=t0 + t['t_end_s'],
                        f0=t['f_first_hz'],
                        f1=t['f_last_hz'],
                        fm=t.get('f_median_hz'),
                        level_db=t.get('mean_level_db'),
                        name=i.get('name'),
                        norad=i.get('norad'),
                        cls=cls,
                        locator=i.get('locator'),
                    )
                )
        for r in _rows(d / 'superscan_doppler_trace.csv'):
            D['points'].append(
                dict(
                    part=n,
                    norad=int(r['norad']),
                    name=r['name'],
                    kind=r['kind'],
                    source=r.get('source', 'detected'),
                    t=t0 + _f(r['t_s']),
                    f_hz=_f(r['f_obs_hz']),
                    az=_f(r['az_deg']),
                    el=_f(r['el_deg']),
                    mask=_f(r['mask_deg']),
                    range_km=_f(r['range_km']),
                    level_db=_f(r['level_db']),
                    residual_hz=_f(r['residual_hz']),
                )
            )
        for r in _rows(d / 'superscan_pass_azel.csv'):
            if r.get('in_scan') == '1':
                D['samples'].append(
                    (
                        n,
                        int(r['norad']),
                        t0 + _f(r['t_s']),
                        _f(r['az_deg']),
                        _f(r['el_deg']),
                        _f(r['range_km']),
                        _f(r['mask_deg']),
                    )
                )
        for q in s.get('passes', []):
            D['passes'].append(
                dict(
                    part=n,
                    norad=q['norad'],
                    name=q['name'],
                    max_el=q.get('max_el'),
                    t_max=t0 + (q.get('t_max_el_s') or 0),
                    t_rise=t0 + q['t_rise_s'] if q.get('t_rise_s') is not None else None,
                    t_set=t0 + q['t_set_s'] if q.get('t_set_s') is not None else None,
                    heard=bool(q.get('heard')),
                    age_days=q.get('tle_age_days_at_scan_midpoint'),
                    f_mhz=[
                        x['f_mhz']
                        for x in q.get('transmitters', [])
                        if x.get('alive') and x.get('status', '') in ('active', '')
                    ],
                )
            )
        for c in (s.get('doppler_post') or {}).get('candidates', []):
            fit = c.get('fit') or {}
            to = fit.get('time_offset') or {}
            D['cands'].append(
                dict(
                    part=n,
                    norad=c['norad'],
                    name=c['name'],
                    f_tx_hz=c.get('f_tx_hz'),
                    f_ref_hz=c.get('f_ref_hz'),
                    offset_hz=fit.get('offset_hz'),
                    drift_hz_s=fit.get('drift_hz_s'),
                    rms_hz=fit.get('rms_hz'),
                    points=fit.get('points'),
                    dt_s=to.get('dt_s'),
                    constrained=bool(to.get('constrained')),
                    lvr=c.get('level_vs_range'),
                    max_el=(c.get('pass') or {}).get('max_el_deg'),
                )
            )
        L = s.get('locator') or {}
        for r in L.get('signals', []):
            D['locator'].append(
                dict(
                    part=n,
                    t0=t0 + r['t_start_s'],
                    t1=t0 + r['t_end_s'],
                    f_mhz=r['f_mhz'],
                    band=r['band'],
                    verdict=r['verdict'],
                    why=r.get('why', ''),
                )
            )
        for e in (L.get('blind') or {}).get('entries', []):
            D['blind'].append(
                dict(
                    part=n,
                    name=e['known']['name'],
                    norad=e['known']['norad'],
                    outcome=e['outcome'],
                    dt_s=e.get('truth_dt_s'),
                    f_mhz=e['f_mhz'],
                )
            )
    for p in D['points']:
        p['doubtful'] = (p['part'], p['norad']) in D['doubtful']
    for t in D['tracks']:  # the locator's verdict on an unattributed track (same partition, band, start and frequency)
        t['verdict'] = None
        if t['cls'] == 'unknown':
            fm = t['fm'] if t.get('fm') is not None else (t['f0'] + t['f1']) / 2
            for v in D['locator']:
                if (
                    v['part'] == t['part']
                    and v['band'] == t['band']
                    and abs(v['t0'] - t['t0']) < 2
                    and abs(v['f_mhz'] * 1e6 - fm) < 5e3
                ):
                    t['verdict'] = v['verdict']
    ages = {}
    for q in D['passes']:
        if q['age_days'] is not None:
            ages.setdefault(q['norad'], q['age_days'])
    for c in D['cands']:
        c['age_days'] = ages.get(c['norad'])
        c['doubtful'] = (c['part'], c['norad']) in D['doubtful']
    D['t0'] = min((p['t0'] for p in D['parts']), default=0.0)
    D['t1'] = max((p['t1'] for p in D['parts']), default=0.0)
    return D


# ---------------------------------------------------------------------------------------------- statistics
def wilson(k, n, z=1.96):
    """Wilson score interval of a binomial proportion (well behaved at 0 and n)."""
    if n <= 0:
        return float('nan'), float('nan'), float('nan')
    p = k / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return p, min(p, max(0.0, mid - half)), max(p, min(1.0, mid + half))  # rounding can put p a hair outside at 0 and n


def logistic(x, y, iters=50):
    """Maximum-likelihood logistic regression P = 1 / (1 + exp(−(a + b·x))) by IRLS; (a, b, covariance) or None."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    if len(x) < 8 or y.min() == y.max():
        return None
    X = np.vstack([np.ones_like(x), x]).T
    w = np.zeros(2)
    for _ in range(iters):
        p = 1 / (1 + np.exp(-np.clip(X @ w, -30, 30)))
        W = np.maximum(p * (1 - p), 1e-9)
        H = X.T @ (W[:, None] * X) + 1e-6 * np.eye(2)  # a tiny ridge keeps separable data finite
        step = np.linalg.solve(H, X.T @ (y - p))
        w = w + step
        if np.max(np.abs(step)) < 1e-8:
            break
    p = 1 / (1 + np.exp(-np.clip(X @ w, -30, 30)))
    cov = np.linalg.inv(X.T @ (np.maximum(p * (1 - p), 1e-9)[:, None] * X) + 1e-6 * np.eye(2))
    return float(w[0]), float(w[1]), cov


def band_group(f_hz):
    return 'VHF' if f_hz < 300e6 else ('UHF' if f_hz < 1e9 else 'L/S')


def _trusted(D):
    """Satellite points whose attribution stands (not an orbit-shape guess the unknown-downlink locator rejected)."""
    return [p for p in D['points'] if not p.get('doubtful')]


def _hits(times, t, tol):
    """For each sample time, is a detection within tol seconds?"""
    if times is None or not len(times):
        return np.zeros(len(t), bool)
    j = np.clip(np.searchsorted(times, t), 1, len(times) - 1) if len(times) > 1 else np.zeros(len(t), int)
    near = np.minimum(np.abs(t - times[np.maximum(j - 1, 0)]), np.abs(t - times[j]))
    return near <= tol


def _profile(x, h, edges):
    out = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (x >= lo) & (x < hi)
        p, a, b = wilson(int(h[m].sum()), int(m.sum()))
        out.append(dict(lo_edge=float(lo), hi_edge=float(hi), n=int(m.sum()), k=int(h[m].sum()), p=p, lo=a, hi=b))
    return out


def sky_detection(D):
    """Every in-scan sample above the horizon of a satellite heard at least once (activity at other times is unknown): was it found
    by the sweep that passed within half a sweep period? 'detected' = above the detection threshold; 'weak' adds the
    per-sweep peaks along the fitted Doppler curve (lower threshold, only where a curve was fitted)."""
    strong, weak = {}, {}
    for p in _trusted(D):
        key = (p['part'], p['norad'])
        weak.setdefault(key, []).append(p['t'])
        if p['source'] == 'detected':
            strong.setdefault(key, []).append(p['t'])
    strong = {k: np.sort(v) for k, v in strong.items()}
    weak = {k: np.sort(v) for k, v in weak.items()}
    active = {p['norad'] for p in _trusted(D) if p['source'] == 'detected'}
    period = {p['n']: p['period_s'] for p in D['parts']}
    by = {}
    for part, norad, t, az, el, rng, mask in D['samples']:
        if norad in active and el >= 0:
            by.setdefault((part, norad), []).append((t, az, el, rng, mask))
    cols = [[], [], [], [], [], [], []]
    for (part, norad), rows in by.items():
        A = np.array(rows, float)
        tol = period[part] / 2 + 3
        for c, v in zip(
            cols, (*A.T, _hits(strong.get((part, norad)), A[:, 0], tol), _hits(weak.get((part, norad)), A[:, 0], tol))
        ):
            c.append(v)
    if not cols[0]:
        return dict(samples=0)
    t, az, el, rng, mask, h, hw = (np.concatenate(c) for c in cols)
    h, hw = h.astype(bool), hw.astype(bool)
    out = dict(
        samples=int(len(h)),
        hits=int(h.sum()),
        hits_weak=int(hw.sum()),
        satellites=len(active),
        az=az,
        el=el,
        range_km=rng,
        mask=mask,
        hit=h,
    )
    ae, ee = np.arange(0, 361, AZ_STEP), np.arange(0, 91, EL_STEP)
    n, _, _ = np.histogram2d(az % 360, el, [ae, ee])
    k, _, _ = np.histogram2d(az[h] % 360, el[h], [ae, ee])
    out.update(az_edges=ae, el_edges=ee, n=n, k=k)
    out['by_el'] = _profile(el, h, np.arange(0, 91, 5))
    out['by_el_weak'] = _profile(el, hw, np.arange(0, 91, 5))
    out['by_range'] = _profile(rng, h, np.arange(0, 4001, 250))
    out['by_range_weak'] = _profile(rng, hw, np.arange(0, 4001, 250))
    # the horizon mask the predictions used, as a profile over azimuth (median per 5 degrees)
    hz = []
    for a in range(0, 360, 5):
        m = (az % 360 >= a) & (az % 360 < a + 5) & np.isfinite(mask)
        hz.append(float(np.median(mask[m])) if m.any() else float('nan'))
    out['mask_profile'] = hz
    return out


def _pass_fit(P):
    x = np.array([q['max_el'] for q in P], float)
    y = np.array([q['heard'] for q in P], float)
    bins = []
    for lo in range(0, 90, 10):
        m = (x >= lo) & (x < lo + 10)
        p, a, b = wilson(int(y[m].sum()), int(m.sum()))
        bins.append(dict(el_lo=lo, n=int(m.sum()), k=int(y[m].sum()), p=p, lo=a, hi=b))
    r = dict(
        passes=len(P),
        heard=int(y.sum()),
        bins=bins,
        scope='sampled mask-visible windows; peak elevation within recorded interval; group by first listed live downlink',
    )
    fit = logistic(x, y)
    if fit:
        a, b, cov = fit
        r.update(a=a, b=b, b_se=float(math.sqrt(max(cov[1, 1], 0))))
        if b > 0 and 0 <= -a / b <= 90:
            r['el50_deg'] = -a / b
    return r


def visibility_windows(D):
    """Merge continuous sampled visibility across adjacent capture boundaries.

    Peak times of a truncated pass need not land in the same rounding bucket.
    Gaps over 30 s remain separate observed windows: visibility during the gap
    is unknown. A sampled mask-visible window is not a full AOS-to-LOS orbit pass.
    """
    parts = {p['n']: p for p in D['parts']}
    result, legacy = [], {}
    rows = sorted(D['passes'], key=lambda q: (q['norad'], _f(q.get('t_rise'), q['t_max'])))
    for q in rows:
        if q['max_el'] is None or not q['f_mhz']:
            continue
        start, stop = q.get('t_rise'), q.get('t_set')
        if start is None or stop is None or not np.isfinite([start, stop]).all() or stop < start:
            # Older external summaries may have no visibility intervals. Preserve
            # their historical grouping, explicitly without implying exact deduplication.
            key = (q['norad'], round(q['t_max'] / 120))
            previous = legacy.get(key)
            if previous is None:
                previous = dict(q, interval_basis='legacy peak-time grouping')
                legacy[key] = previous
            else:
                previous['heard'] = previous['heard'] or q['heard']
                if q['max_el'] > previous['max_el']:
                    previous.update(max_el=q['max_el'], t_max=q['t_max'])
            continue
        current = dict(q, parts=[q['part']], interval_basis='sampled visibility')
        old = result[-1] if result and result[-1]['norad'] == q['norad'] else None
        merge = False
        if old is not None:
            prev = parts.get(old['parts'][-1])
            new = parts.get(q['part'])
            merge = start <= old['t_set']
            if not merge and prev and new and new['n'] == prev['n'] + 1:
                gap = max(0.0, new['t0'] - prev['t1'])
                merge = (
                    gap <= 30
                    and old['t_set'] >= prev['t1'] - 10
                    and start <= new['t0'] + 10
                    and start - old['t_set'] <= gap + 20
                )
        if merge:
            old['t_set'] = max(old['t_set'], stop)
            old['heard'] = old['heard'] or q['heard']
            old['f_mhz'] = sorted(set(old['f_mhz']) | set(q['f_mhz']))
            old['parts'].append(q['part'])
            if q['max_el'] > old['max_el']:
                old.update(max_el=q['max_el'], t_max=q['t_max'])
        else:
            result.append(current)
    return result + list(legacy.values())


def pass_detection(D):
    """Per predicted pass with a listed live downlink: heard against maximum elevation, per band group; once for every
    such pass ('all': many listed transmitters are silent or too weak) and once for satellites heard in this run
    ('active': heard at some point in the run; transmitter activity at each missed pass remains unknown)."""
    seen = visibility_windows(D)
    active = {p['norad'] for p in _trusted(D) if p['source'] == 'detected'}
    out = {}
    for g in ('VHF', 'UHF', 'L/S'):
        P = [q for q in seen if band_group(q['f_mhz'][0] * 1e6) == g]
        if not P:
            continue
        out[g] = dict(all=_pass_fit(P))
        A = [q for q in P if q['norad'] in active]
        if A:
            out[g]['active'] = _pass_fit(A)
    return out


def snr_db(level_db):
    """Level over the floor (signal + noise over noise, dB) to SNR in the detection bin: 10·log10(10^(L/10) − 1).
    The level saturates towards 0 dB for weak signals, so range trends must be read in SNR, not in level."""
    L = np.asarray(level_db, float)
    # log(exp(x)-1) = x + log(1-exp(-x)): stable for both tiny
    # positive excess and large levels, without overflow or a clipping floor.
    with np.errstate(invalid='ignore', divide='ignore', over='ignore'):
        return np.where(np.isfinite(L) & (L > 0), L + 10 / np.log(10) * np.log(-np.expm1(-L * np.log(10) / 10)), np.nan)


def link_budget(D):
    """SNR against slant range with one offset per satellite; what remains after free space is the receive pattern.
    Only points above the detection threshold: at long range only the upward fluctuations are detected, which biases
    the fitted slope shallow (censoring); the free-space line is the reference, not a fit target."""
    P = [
        p
        for p in _trusted(D)
        if p['source'] == 'detected'
        and np.isfinite(p['level_db'])
        and np.isfinite(p['range_km'])
        and p['range_km'] > 0
        and np.isfinite(p['el'])
    ]
    y = snr_db([p['level_db'] for p in P])
    keep = np.isfinite(y)
    P = [p for p, k in zip(P, keep) if k]
    y = y[keep]
    if len(P) < 10:
        return dict(points=len(P))
    norad = np.array([p['norad'] for p in P])
    x = np.log10(np.array([p['range_km'] for p in P]))
    el = np.array([p['el'] for p in P])
    az = np.array([p['az'] for p in P]) % 360
    xs, ys = [], []
    for n in np.unique(norad):
        m = norad == n
        if m.sum() >= 4 and np.ptp(x[m]) >= 0.15:
            xs.append(x[m] - x[m].mean())
            ys.append(y[m] - y[m].mean())
    out = dict(
        points=len(P),
        satellites=int(len(np.unique(norad))),
        snr_basis='proxy from level over estimated residual floor, not independently measured noise',
        interpretation='range-adjusted received-bin strength; not calibrated antenna gain or satellite EIRP',
    )
    if xs:
        xd, yd = np.concatenate(xs), np.concatenate(ys)
        b = float(xd @ yd / (xd @ xd))
        res = yd - b * xd
        dof = max(len(xd) - len(xs) - 1, 1)
        out.update(
            slope_db_per_decade=b,
            slope_se=float(math.sqrt(res @ res / dof / (xd @ xd))),
            slope_sats=len(xs),
            slope_points=int(len(xd)),
        )
    g = y + 20 * x  # free space removed
    off = {int(n): float(np.median(g[norad == n])) for n in np.unique(norad)}
    resid = g - np.array([off[int(n)] for n in norad])
    names = {p['norad']: p['name'] for p in P}
    ref = float(np.median(list(off.values())))
    out['eirp_rel_db'] = sorted(
        ((names[n], round(v - ref, 2), int((norad == n).sum())) for n, v in off.items()), key=lambda r: -r[1]
    )
    prof = []
    for lo in range(0, 90, 10):
        m = (el >= lo) & (el < lo + 10)
        if m.sum() >= 3:
            md = float(np.median(resid[m]))
            prof.append(
                dict(
                    el_lo=lo,
                    n=int(m.sum()),
                    median_db=md,
                    err_db=float(1.2533 * 1.4826 * np.median(np.abs(resid[m] - md)) / math.sqrt(m.sum())),
                )
            )
        else:
            prof.append(dict(el_lo=lo, n=int(m.sum()), median_db=None, err_db=None))
    out['by_el'] = prof
    ae, ee = np.arange(0, 361, AZ_STEP), np.arange(0, 91, EL_STEP)
    G = np.full((len(ae) - 1, len(ee) - 1), np.nan)
    N = np.zeros_like(G)
    for i in range(len(ae) - 1):
        for j in range(len(ee) - 1):
            m = (az >= ae[i]) & (az < ae[i + 1]) & (el >= ee[j]) & (el < ee[j + 1])
            N[i, j] = m.sum()
            if m.sum() >= 3:
                G[i, j] = float(np.median(resid[m]))
    # the per-pass fits from the Doppler analysis: level against path loss, 1 = free space
    lv = [c['lvr'] for c in D['cands'] if c.get('lvr') and c['lvr'].get('slope') is not None]
    if lv:
        out['per_pass_level_slope'] = dict(passes=len(lv), median=float(np.median([v['slope'] for v in lv])))
    out.update(az_edges=ae, el_edges=ee, G=G, N=N, _x=x, _y=y, _norad=norad, _el=el, _az=az, _resid=resid, _off=off)
    return out


def orbit_stats(D):
    C_ = [c for c in D['cands'] if c.get('dt_s') is not None and not c['doubtful']]
    out = dict(candidates=len(D['cands']), with_timing=len(C_))
    dts = np.array([c['dt_s'] for c in C_ if c['constrained']], float)
    if len(dts):
        out.update(
            dt_median_s=float(np.median(dts)),
            dt_mad_s=float(1.4826 * np.median(np.abs(dts - np.median(dts)))),
            dt_constrained=int(len(dts)),
        )
    ok = [c for c in D['cands'] if not c['doubtful']]
    off = np.array([c['offset_hz'] for c in ok if c.get('offset_hz') is not None], float)
    ppm = np.array(
        [c['offset_hz'] / c['f_tx_hz'] * 1e6 for c in ok if c.get('offset_hz') is not None and c.get('f_tx_hz')], float
    )
    if len(ppm):
        out.update(offset_ppm_median=float(np.median(ppm)), offset_ppm_abs_p90=float(np.percentile(np.abs(ppm), 90)))
    if len(off):
        out.update(offset_median_hz=float(np.median(off)), offset_abs_p90_hz=float(np.percentile(np.abs(off), 90)))
    dr = np.array([c['drift_hz_s'] for c in ok if c.get('drift_hz_s') is not None], float)
    if len(dr):
        out.update(drift_abs_median_hz_s=float(np.median(np.abs(dr))))
    out['locator'] = {v: sum(r['verdict'] == v for r in D['locator']) for v in VERDICT_COLOR}
    out['blind'] = {}
    for e in D['blind']:
        out['blind'][e['outcome']] = out['blind'].get(e['outcome'], 0) + 1
    return out


def line_census(D):
    """Persistent lines matched across partitions (same band, within 1.5 bins): how often they recur, and how their
    excess over the floor answers a gain step. A line generated after the gain stage (a receiver spur) rises when the
    gain is lowered, because the floor falls under it; a signal from the antenna keeps or loses its excess. Adjacent
    partitions at the same gain give the null scatter (time variation alone)."""
    parts = sorted(D['parts'], key=lambda p: p['t0'])
    G = {p['n']: p['gain_db'] for p in parts}
    step = {p['n']: p['step_hz'] or 1e3 for p in parts}
    clusters = []
    for band in sorted({ln['band'] for ln in D['lines']}):
        L = sorted((ln for ln in D['lines'] if ln['band'] == band), key=lambda ln: ln['f_hz'])
        cur = []
        for ln in L:
            if cur and ln['f_hz'] - cur[-1]['f_hz'] > 1.5 * step[ln['part']]:
                clusters.append((band, cur))
                cur = []
            cur.append(ln)
        if cur:
            clusters.append((band, cur))
    C = []
    for band, members in clusters:
        ex = {}
        for ln in members:
            if ln.get('excess_db') is not None:
                ex[ln['part']] = max(ex.get(ln['part'], -99.0), float(ln['excess_db']))
        if ex:
            C.append(dict(band=band, f_hz=float(np.median([ln['f_hz'] for ln in members])), ex=ex, n_parts=len(ex)))
    pairs = [
        (a['n'], b['n'], None if a['gain_db'] is None or b['gain_db'] is None else b['gain_db'] - a['gain_db'])
        for a, b in zip(parts[:-1], parts[1:])
    ]
    null, steps = [], {}
    for c in C:
        c['steps'] = []
        for a, b, dg in pairs:
            if a in c['ex'] and b in c['ex'] and dg is not None:
                d = c['ex'][b] - c['ex'][a]
                e = (c['ex'][a] + c['ex'][b]) / 2
                if abs(dg) < 0.5:
                    null.append((e, d))
                else:
                    c['steps'].append((d, dg, e))
                    steps.setdefault(f'{G[a]:g} → {G[b]:g} dB', []).append(d)
    N = np.array(null, float).reshape(-1, 2)

    def mad(v):
        return float(1.4826 * np.median(np.abs(v - np.median(v)))) if len(v) else float('nan')

    sig = mad(N[:, 1]) if len(N) >= 8 else None
    # the time scatter grows with the line's strength: one scale per strength class where there are enough neighbours
    scale = []
    for lo, hi in NULL_CLASSES:
        m = (N[:, 0] >= lo) & (N[:, 0] < hi)
        scale.append(max(NULL_FLOOR_DB, mad(N[m, 1])) if m.sum() >= 6 else (max(NULL_FLOOR_DB, sig) if sig else None))

    def sigma(e):
        for (lo, hi), v in zip(NULL_CLASSES, scale):
            if lo <= e < hi:
                return v
        return sig

    for c in C:
        cls = 'untested'
        if c['steps'] and sig:
            z = [
                (-d * np.sign(dg)) / sigma(e) for d, dg, e in c['steps']
            ]  # > 0: rises when the gain drops (falls when it is raised)
            big = [v for v in z if abs(v) > 3]
            if not big:
                cls = 'no clear response'
            elif all(v > 0 for v in big):
                cls = 'rises as gain drops'
            elif all(v < 0 for v in big):
                cls = 'falls as gain drops'
            else:
                cls = 'mixed'
            c['z'] = [round(float(v), 2) for v in z]
        c['class'] = cls
        c['response_db_per_db'] = float(np.mean([-d / dg for d, dg, _ in c['steps']])) if c['steps'] else None
    n = len(parts)
    out = dict(
        lines=len(C),
        partitions=n,
        recurrence=dict(
            all=sum(c['n_parts'] == n for c in C),
            some=sum(1 < c['n_parts'] < n for c in C),
            once=sum(c['n_parts'] == 1 for c in C),
        ),
        null_sigma_db=sig,
        null_sigma_by_excess=[
            dict(excess_lo_db=lo, excess_hi_db=None if hi > 900 else hi, sigma_db=v)
            for (lo, hi), v in zip(NULL_CLASSES, scale)
        ],
        null_pairs=len(null),
        classes={k: sum(c['class'] == k for c in C) for k in LINE_CLASSES},
        _C=sorted(C, key=lambda c: -max(c['ex'].values())),
        _null=N[:, 1],
        _steps={k: np.array(v, float) for k, v in steps.items()},
    )
    return out


def event_rate(D, bin_s=900.0):
    """Events per hour per band in fixed UTC bins, over the time a partition was recording."""
    if not D['parts']:
        return dict(edges=[], rate={})
    edges = np.arange(D['t0'], D['t1'] + bin_s, bin_s)
    expo = np.zeros(len(edges) - 1)
    for p in D['parts']:
        expo += np.clip(np.minimum(edges[1:], p['t1']) - np.maximum(edges[:-1], p['t0']), 0, None)
    rate = {}
    for band in sorted(D['bands'], key=lambda b: D['bands'][b]['lo_hz']):
        t = np.array([e['t0'] for e in D['events'] if e['band'] == band and not e['wideband']], float)
        k, _ = np.histogram(t, edges)
        with np.errstate(invalid='ignore', divide='ignore'):
            rate[band] = np.where(expo > 60, k / expo * 3600, np.nan)
    return dict(edges=edges, rate=rate, exposure=expo)


def totals(D):
    T = [p for p in _trusted(D) if p['source'] == 'detected']
    heard = {p['norad'] for p in T}
    names = {}
    for p in T:
        names[p['name']] = names.get(p['name'], 0) + 1
    return dict(
        partitions=len(D['parts']),
        duration_h=(D['t1'] - D['t0']) / 3600,
        bands=len(D['bands']),
        tracks=len(D['tracks']),
        events=len(D['events']),
        lines=len(D['lines']),
        satellites_heard=len(heard),
        satellite_points=len(T),
        weak_points=sum(p['source'] != 'detected' for p in _trusted(D)),
        rejected_attributions=sorted({p['name'] for p in D['points'] if p.get('doubtful')}),
        passes_predicted=len({(q['norad'], round(q['t_max'] / 120)) for q in D['passes']}),
        top=sorted(names.items(), key=lambda kv: -kv[1])[:12],
    )


def analyse(D):
    return dict(
        totals=totals(D),
        sky=sky_detection(D),
        passes=pass_detection(D),
        link=link_budget(D),
        orbits=orbit_stats(D),
        lines=line_census(D),
        events=event_rate(D),
    )


def _clean(v):
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items() if not str(k).startswith('_') and not isinstance(x, np.ndarray)}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    if isinstance(v, np.ndarray):
        return None
    if isinstance(v, (np.floating, float)):
        return None if not math.isfinite(float(v)) else round(float(v), 6)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.bool_,)):
        return bool(v)
    return v


def public(R):
    """JSON-safe numbers (maps as lists, no per-point arrays)."""
    out = _clean(R)
    S, L = R['sky'], R['link']
    if S.get('samples'):
        out['sky'].update(
            n=S['n'].tolist(), k=S['k'].tolist(), az_edges=S['az_edges'].tolist(), el_edges=S['el_edges'].tolist()
        )
    if 'G' in L:
        out['link'].update(
            gain_map_db=[[None if not np.isfinite(v) else round(float(v), 2) for v in row] for row in L['G']],
            counts=L['N'].tolist(),
            az_edges=L['az_edges'].tolist(),
            el_edges=L['el_edges'].tolist(),
        )
    E = R['events']
    out['events'] = dict(
        bin_s=900,
        t0_unix=float(E['edges'][0]) if len(E['edges']) else None,
        per_hour={k: [None if not np.isfinite(x) else round(float(x), 2) for x in v] for k, v in E['rate'].items()},
    )
    out['lines']['strongest'] = [line_row(c) for c in R['lines']['_C'][:40]]
    return out


def line_row(c):
    return dict(
        band=c['band'],
        f_mhz=round(c['f_hz'] / 1e6, 6),
        partitions=c['n_parts'],
        max_excess_db=round(max(c['ex'].values()), 2),
        response_db_per_db=None if c['response_db_per_db'] is None else round(c['response_db_per_db'], 3),
        cls=c['class'],
    )


def write_lines_csv(R, D, path):
    parts = [p['n'] for p in sorted(D['parts'], key=lambda p: p['t0'])]
    with open(path, 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(
            ['band', 'f_mhz', 'partitions_present']
            + [f'excess_db_p{n}' for n in parts]
            + ['response_db_per_db_gain_drop', 'class']
        )
        for c in R['lines']['_C']:
            w.writerow(
                [c['band'], f"{c['f_hz'] / 1e6:.6f}", c['n_parts']]
                + ['' if n not in c['ex'] else f"{c['ex'][n]:.2f}" for n in parts]
                + ['' if c['response_db_per_db'] is None else f"{c['response_db_per_db']:.3f}", c['class']]
            )


def write_sky_csv(R, path):
    S, L = R['sky'], R['link']
    with open(path, 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(
            [
                'az_lo_deg',
                'az_hi_deg',
                'el_lo_deg',
                'el_hi_deg',
                'samples',
                'found',
                'p_found',
                'p_lo95',
                'p_hi95',
                'level_points',
                'receive_pattern_db',
            ]
        )
        if not S.get('samples'):
            return
        for i in range(len(S['az_edges']) - 1):
            for j in range(len(S['el_edges']) - 1):
                n, k = int(S['n'][i, j]), int(S['k'][i, j])
                p, a, b = wilson(k, n)
                g = L['G'][i, j] if 'G' in L else float('nan')
                w.writerow(
                    [
                        S['az_edges'][i],
                        S['az_edges'][i + 1],
                        S['el_edges'][j],
                        S['el_edges'][j + 1],
                        n,
                        k,
                        '' if n == 0 else f'{p:.4f}',
                        '' if n == 0 else f'{a:.4f}',
                        '' if n == 0 else f'{b:.4f}',
                        int(L['N'][i, j]) if 'N' in L else 0,
                        '' if not np.isfinite(g) else f'{g:.2f}',
                    ]
                )


# ------------------------------------------------------------------------------------------------- pages
def _utc(t):
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc)


def _time_axis(ax, D):
    import matplotlib.dates as mdates

    ax.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M', tz=datetime.timezone.utc))
    ax.set_xlim(_utc(D['t0']), _utc(D['t1']))


def _polar(fig, rect, title):
    ax = fig.add_axes(rect, projection='polar')
    ax.set_theta_zero_location('N')
    ax.set_theta_direction(-1)
    ax.set_ylim(0, 90)
    ax.set_yticks([30, 60])
    ax.set_yticklabels(['60°', '30°'], fontsize=6.5, color='#8fa0bd')
    ax.set_xticks(np.radians([0, 90, 180, 270]), ['N', 'E', 'S', 'W'])
    ax.tick_params(labelsize=7)
    ax.set_title(title, fontsize=9.5, loc='left', pad=12)
    return ax


def census_page(D, R, pdf, out):
    import analyze_hopscan as ah
    import matplotlib.patheffects as pe
    import matplotlib.pyplot as plt

    T = R['totals']
    fig = ah.page(
        pdf,
        'Session census · every finding on one clock',
        f"{T['partitions']} partitions over {T['duration_h']:.2f} h · {T['satellites_heard']} satellites heard ({T['satellite_points']} points) · "
        f"{T['tracks']} moving or attributed tracks · {T['events']} events · {T['lines']} persistent lines · {T['passes_predicted']} predicted passes",
    )
    bands = sorted(D['bands'].values(), key=lambda b: b['lo_hz'])[:6]
    nb = max(len(bands), 1)
    H = 0.78 / nb
    for k, b in enumerate(bands):
        ax = fig.add_axes([0.06, 0.86 - (k + 1) * H + 0.012, 0.66, H - 0.03])
        for p in D['parts']:  # partitions alternate in shade
            ax.axvspan(_utc(p['t0']), _utc(p['t1']), color='#ffffff' if p['n'] % 2 else '#7fd1ff', alpha=0.035, lw=0)
        for ln in [x for x in D['lines'] if x['band'] == b['name']]:
            ax.plot(
                [_utc(ln['t0']), _utc(ln['t1'])],
                [ln['f_hz'] / 1e6] * 2,
                color=KIND_COLOR['line'],
                lw=0.45,
                alpha=0.45,
                zorder=1,
            )
        if k == 0:
            for p in D['parts']:
                ax.text(
                    _utc((p['t0'] + p['t1']) / 2),
                    1.0,
                    f"P{p['n']} · {p['gain']}",
                    transform=ax.get_xaxis_transform(),
                    ha='center',
                    va='bottom',
                    fontsize=7.2,
                    color='#8fa0bd',
                    clip_on=False,
                )
        for e in [x for x in D['events'] if x['band'] == b['name']]:
            ax.add_patch(
                plt.Rectangle(
                    (_utc(e['t0']), (e['f_hz'] - e['width_hz'] / 2) / 1e6),
                    _utc(max(e['t1'], e['t0'] + 30)) - _utc(e['t0']),
                    max(e['width_hz'], 2e3) / 1e6,
                    color=KIND_COLOR['event'] if not e['name'] else KIND_COLOR['listed'],
                    alpha=0.35 if not e['wideband'] else 0.12,
                    lw=0,
                )
            )
        for t in [x for x in D['tracks'] if x['band'] == b['name']]:
            col = '#8fa0bd' if t.get('locator') else VERDICT_COLOR.get(t['verdict'], KIND_COLOR[t['cls']])
            ax.plot(
                [_utc(t['t0']), _utc(t['t1'])],
                [t['f0'] / 1e6, t['f1'] / 1e6],
                color=col,
                lw=2.4,
                solid_capstyle='round',
                zorder=3,
                ls=(0, (2, 1.5)) if t.get('locator') else '-',
                path_effects=[pe.Stroke(linewidth=4, foreground='#070b14'), pe.Normal()],
            )
        pts = [p for p in D['points'] if b['lo_hz'] - 25e3 <= p['f_hz'] <= b['hi_hz'] + 25e3]
        for sel, kw in (
            (lambda p: p['doubtful'], dict(s=9, facecolors='none', edgecolors='#8fa0bd', lw=0.6)),
            (lambda p: not p['doubtful'] and p['source'] != 'detected', dict(s=5, color=KIND_COLOR['weak'], lw=0)),
            (lambda p: not p['doubtful'] and p['source'] == 'detected', dict(s=6, color=KIND_COLOR['point'], lw=0)),
        ):
            q = [p for p in pts if sel(p)]
            if q:
                ax.scatter([_utc(p['t']) for p in q], [p['f_hz'] / 1e6 for p in q], zorder=4, **kw)
        ax.set_ylim(b['lo_hz'] / 1e6, b['hi_hz'] / 1e6)
        ax.text(
            0.006,
            0.93,
            b['name'].split(' (')[0],
            transform=ax.transAxes,
            fontsize=9,
            fontweight='bold',
            va='top',
            zorder=6,
            bbox=dict(boxstyle='round,pad=0.25', fc='#070b14cc', ec='none'),
        )
        ax.tick_params(labelsize=7)
        ax.set_ylabel('MHz', fontsize=7.5)
        _time_axis(ax, D)
        if k < nb - 1:
            ax.set_xticklabels([])
        else:
            ax.set_xlabel('UTC', fontsize=8)
    # legend and totals
    y = 0.84
    for lab, col in [
        ('satellite detection (Doppler trace)', KIND_COLOR['point']),
        ('weak peak along a fitted curve', '#6f9e5a'),
        ('○ attribution the locator rejects', '#8fa0bd'),
        ('track attributed to a listed transmitter', KIND_COLOR['listed']),
        ('track attributed by orbit shape (dashed grey: locator rejects it)', KIND_COLOR['orbit']),
        ('unattributed track (locator verdict colours)', KIND_COLOR['unknown']),
        ('receiver common-mode drift', KIND_COLOR['common']),
        ('event (bright: attributed)', KIND_COLOR['event']),
        ('persistent line', '#5b6b88'),
    ]:
        fig.text(0.75, y, lab if lab.startswith('○') else '■ ' + lab, color=col, fontsize=8.4)
        y -= 0.026
    y -= 0.02
    fig.text(0.75, y, 'Locator verdicts', fontsize=9.5, fontweight='bold', color='#c9d4e6')
    for v, col in VERDICT_COLOR.items():
        y -= 0.024
        fig.text(0.75, y, f"■ {v}  {R['orbits']['locator'].get(v, 0)}", color=col, fontsize=8.4)
    y -= 0.04
    fig.text(0.75, y, 'Most heard satellites (points)', fontsize=9.5, fontweight='bold', color='#c9d4e6')
    for name, n in T['top'][:10]:
        y -= 0.023
        fig.text(0.75, y, f'{name[:28]:<28} {n:4d}', fontsize=8.2, family='monospace', color='#c9d4e6')
    name = 'synthesis_1_census.png'
    fig.savefig(out / name, dpi=110)
    pdf.savefig(fig)
    plt.close(fig)
    return name


def sky_page(D, R, pdf, out):
    import analyze_hopscan as ah
    import matplotlib.pyplot as plt

    S, P = R['sky'], R['passes']
    fig = ah.page(
        pdf,
        'Where in the sky are satellites heard?',
        'satellites detected at least once (transmission at missed times is unknown): fraction of their in-scan sweeps above the horizon that found them '
        '(bursty transmitters cap this below 1)\nper sampled visibility span: heard vs recorded peak elevation; first live-downlink band · conditional logistic / Wilson 95 % intervals · '
        'not heard is not proof of silence',
    )
    if not S.get('samples'):
        fig.text(0.5, 0.5, 'No satellite was heard in this run.', ha='center', fontsize=16, color='#8fa0bd')
    else:
        ax = _polar(fig, [0.03, 0.1, 0.3, 0.68], f"Found per look · {S['hits']} of {S['samples']} samples")
        n, k = S['n'], S['k']
        with np.errstate(invalid='ignore', divide='ignore'):
            frac = np.where(n >= MIN_CELL, k / n, np.nan)
        th = np.radians(S['az_edges'])
        r = 90 - S['el_edges']
        m = ax.pcolormesh(
            th,
            r,
            np.ma.masked_invalid(frac.T),
            cmap='viridis',
            vmin=0,
            vmax=max(0.2, float(np.nanmax(frac)) if np.isfinite(frac).any() else 1),
            shading='flat',
        )
        hz = np.array(S['mask_profile'])
        a = np.radians(np.arange(0, 360, 5) + 2.5)
        ok = np.isfinite(hz)
        ax.plot(np.append(a[ok], a[ok][:1]), np.append(90 - hz[ok], 90 - hz[ok][:1]), color='#ffb000', lw=1.2, ls='--')
        cb = fig.colorbar(m, ax=ax, fraction=0.04, pad=0.08)
        cb.set_label('fraction found', fontsize=8)
        cb.ax.tick_params(labelsize=7)
        fig.text(
            0.04,
            0.07,
            f'dashed amber: horizon mask used by the predictions · cells with fewer than {MIN_CELL} samples (5 s each) blank',
            fontsize=7.8,
            color='#8fa0bd',
        )
        # against elevation and range: detected (filled) and with the weaker peaks along fitted curves (open)
        for rect, key, xl in (
            ([0.4, 0.55, 0.25, 0.28], 'by_el', 'elevation (°)'),
            ([0.4, 0.12, 0.25, 0.28], 'by_range', 'slant range (km)'),
        ):
            ax = fig.add_axes(rect)
            ax2 = ax.twinx()
            for k_, mfc, lab in (
                (key + '_weak', 'none', 'incl. weak peaks along fitted curves'),
                (key, '#7fd1ff', 'detected'),
            ):
                rows = [x for x in S[k_] if x['n'] > 0]
                xs = np.array([(x['lo_edge'] + x['hi_edge']) / 2 for x in rows], float)
                ax.errorbar(
                    xs,
                    [x['p'] for x in rows],
                    yerr=[[x['p'] - x['lo'] for x in rows], [x['hi'] - x['p'] for x in rows]],
                    fmt='o',
                    ms=4.5,
                    mfc=mfc,
                    mec='#7fd1ff',
                    color='#7fd1ff',
                    ecolor='#7fd1ff66',
                    capsize=2,
                    label=lab,
                )
            rows = [x for x in S[key] if x['n'] > 0]
            xs = np.array([(x['lo_edge'] + x['hi_edge']) / 2 for x in rows], float)
            ax.legend(fontsize=7, loc='upper left', framealpha=0.3)
            ax2.bar(xs, [x['n'] for x in rows], width=4 if key == 'by_el' else 200, color='#ffffff14')
            ax2.set_ylabel('samples', fontsize=7.5, color='#8fa0bd')
            ax2.tick_params(labelsize=7, colors='#8fa0bd')
            ax2.grid(False)
            ax.set_ylim(0, 1)
            ax.set_zorder(ax2.get_zorder() + 1)
            ax.patch.set_visible(False)
            ax.set_xlabel(xl, fontsize=8.5)
            ax.set_ylabel('found per look (95 % Wilson)', fontsize=8)
            ax.tick_params(labelsize=7.5)
            ax.set_title('Against ' + xl.split(' (')[0], fontsize=9.5, loc='left')
    # pass level
    ax = fig.add_axes([0.72, 0.27, 0.25, 0.56])
    palette = {'VHF': '#f28e2b', 'UHF': '#4e79a7', 'L/S': '#e15759'}
    lines = []
    xx = np.linspace(0, 90, 200)
    for g, G in P.items():
        col = palette[g]
        r = G['all']
        if 'b' in r:
            ax.plot(xx, 1 / (1 + np.exp(-(r['a'] + r['b'] * xx))), color=col, lw=1.0, ls=':', alpha=0.8)
        lines.append((f"{g}, every listed live downlink: {r['heard']} of {r['passes']} spans", col, 0.75))
        r = G.get('active')
        if r:
            bins = [x for x in r['bins'] if x['n'] > 0]
            ax.errorbar(
                [x['el_lo'] + 5 for x in bins],
                [x['p'] for x in bins],
                yerr=[[x['p'] - x['lo'] for x in bins], [x['hi'] - x['p'] for x in bins]],
                fmt='o',
                ms=4.5,
                color=col,
                capsize=2,
            )
            if 'b' in r:
                ax.plot(xx, 1 / (1 + np.exp(-(r['a'] + r['b'] * xx))), color=col, lw=1.6)
            el50 = f", 50 % at {r['el50_deg']:.0f}°" if r.get('el50_deg') is not None else ''
            lines.append((f"{g}, satellites heard in the run: {r['heard']} of {r['passes']} spans{el50}", col, 1.0))
    ax.set_xlim(0, 90)
    ax.set_ylim(0, 1.02)
    ax.set_xlabel('recorded peak elevation (°)', fontsize=8.5)
    ax.set_ylabel('passes heard (95 % Wilson)', fontsize=8.5)
    ax.tick_params(labelsize=7.5)
    ax.set_title('Recorded visibility spans, by band', fontsize=9.5, loc='left')
    fig.text(
        0.72,
        0.165,
        'solid + dots: satellites heard in the run · dotted: every listed live downlink',
        fontsize=7.8,
        color='#8fa0bd',
    )
    for k, (t, col, al) in enumerate(lines):
        fig.text(0.72, 0.14 - 0.022 * k, t, fontsize=7.8, color=col, alpha=al)
    name = 'synthesis_2_sky.png'
    fig.savefig(out / name, dpi=110)
    pdf.savefig(fig)
    plt.close(fig)
    return name


def link_page(D, R, pdf, out):
    import analyze_hopscan as ah
    import matplotlib.pyplot as plt

    L = R['link']
    slope = (
        f"fitted {L['slope_db_per_decade']:+.1f} ± {L['slope_se']:.1f} dB per decade over {L['slope_sats']} satellites"
        if 'slope_db_per_decade' in L
        else 'too few points for a slope'
    )
    fig = ah.page(
        pdf,
        'Relative link strength and sky residuals from satellite candidates',
        f"Bin SNR proxy (estimated residual-floor assumption) against slant range, one offset per satellite: free space predicts −20 dB per decade, "
        f"{slope}\nthe fit runs shallow when weak far points go undetected or the antenna favours low elevation (range and elevation move together on a pass) · "
        'range-adjusted residual also includes noise, transmitter activity and propagation; not calibrated antenna gain',
    )
    if '_x' not in L:
        fig.text(
            0.5,
            0.5,
            'Fewer than 10 satellite points with a level and a range.',
            ha='center',
            fontsize=16,
            color='#8fa0bd',
        )
    else:
        x, y, nor, el, az, res, off = L['_x'], L['_y'], L['_norad'], L['_el'], L['_az'], L['_resid'], L['_off']
        ax = fig.add_axes([0.05, 0.12, 0.3, 0.7])
        cm = plt.get_cmap('tab20')
        order = sorted(off, key=lambda n: -(nor == n).sum())
        for k, n in enumerate(order):
            m = nor == n
            ax.scatter(
                10 ** x[m], y[m] - off[n] + np.median(list(off.values())), s=9, color=cm(k % 20), lw=0, alpha=0.85
            )
        rr = np.geomspace(max(150, 10 ** x.min() * 0.9), 10 ** x.max() * 1.1, 50)
        base = float(np.median(list(off.values())))
        ax.plot(rr, base - 20 * np.log10(rr), color='#ffffff', lw=1.0, ls='--', label='free space, −20 dB/decade')
        if 'slope_db_per_decade' in L:
            xm = float(np.median(x))
            ax.plot(
                rr,
                base - 20 * xm + L['slope_db_per_decade'] * (np.log10(rr) - xm),
                color='#ffb000',
                lw=1.2,
                label=f"fit {L['slope_db_per_decade']:+.1f} ± {L['slope_se']:.1f} dB/decade",
            )
        ax.set_xscale('log')
        ticks = [t for t in (300, 500, 1000, 2000, 3000, 5000) if rr[0] <= t <= rr[-1]]
        ax.set_xticks(ticks, [str(t) for t in ticks])
        ax.xaxis.set_minor_formatter(plt.NullFormatter())
        ax.set_xlabel('slant range (km)', fontsize=8.5)
        ax.set_ylabel('Bin SNR proxy, aligned per satellite (dB)', fontsize=8.5)
        ax.legend(fontsize=7.5, framealpha=0.3)
        ax.tick_params(labelsize=7.5)
        ax.set_title(
            f"{L['points']} points, {L['satellites']} satellites (colour = satellite)", fontsize=9.5, loc='left'
        )
        # receive pattern against elevation
        ax = fig.add_axes([0.42, 0.55, 0.25, 0.27])
        ax.scatter(el, res, s=6, color='#7fd1ff55', lw=0)
        pr = [p for p in L['by_el'] if p['median_db'] is not None]
        ax.errorbar(
            [p['el_lo'] + 5 for p in pr],
            [p['median_db'] for p in pr],
            yerr=[p['err_db'] for p in pr],
            fmt='o-',
            color='#ffb000',
            ms=4,
            capsize=2,
        )
        ax.axhline(0, color='#ffffff44', lw=0.7)
        ax.set_xlim(0, 90)
        ax.set_xlabel('elevation (°)', fontsize=8.5)
        ax.set_ylabel('relative sky residual (dB)', fontsize=8.5)
        ax.set_title('Relative residual against elevation (median per 10°)', fontsize=9.5, loc='left')
        ax.tick_params(labelsize=7.5)
        # relative EIRP
        ax = fig.add_axes([0.42, 0.12, 0.25, 0.32])
        E = [e for e in L['eirp_rel_db'] if e[2] >= 4]
        E = E if len(E) <= 14 else E[:7] + E[-7:]
        yy = np.arange(len(E))[::-1]
        ax.barh(yy, [e[1] for e in E], color=['#59a14f' if e[1] >= 0 else '#e15759' for e in E], height=0.65)
        ax.set_yticks(yy, [f'{e[0][:18]} ({e[2]})' for e in E], fontsize=7)
        ax.axvline(0, color='#ffffff55', lw=0.7)
        ax.set_xlabel('strength after free space (dB, median satellite = 0)', fontsize=8)
        ax.tick_params(labelsize=7)
        ax.set_title('How loud each satellite is (detections; 4 or more)', fontsize=9.5, loc='left')
        # sky map of the receive pattern
        ax = _polar(fig, [0.71, 0.14, 0.26, 0.62], 'Relative sky residual (dB)')
        G = L['G']
        lim = max(3.0, float(np.nanmax(np.abs(G))) if np.isfinite(G).any() else 3.0)
        m = ax.pcolormesh(
            np.radians(L['az_edges']),
            90 - L['el_edges'],
            np.ma.masked_invalid(G.T),
            cmap='RdBu_r',
            vmin=-lim,
            vmax=lim,
            shading='flat',
        )
        ax.scatter(np.radians(az), 90 - el, s=2, color='#ffffff55', lw=0)
        cb = fig.colorbar(m, ax=ax, fraction=0.04, pad=0.08)
        cb.set_label('dB relative (median per cell, ≥ 3 points)', fontsize=7.5)
        cb.ax.tick_params(labelsize=7)
        fig.text(
            0.71,
            0.08,
            'dots: every detection · red: stronger than the satellite\'s own median\nuncalibrated, relative dB',
            fontsize=7.8,
            color='#8fa0bd',
        )
    name = 'synthesis_3_link.png'
    fig.savefig(out / name, dpi=110)
    pdf.savefig(fig)
    plt.close(fig)
    return name


def orbits_page(D, R, pdf, out):
    import analyze_hopscan as ah
    import matplotlib.pyplot as plt

    O = R['orbits']
    fig = ah.page(
        pdf,
        'Orbits and transmitters',
        'TLE timing error from the Doppler fits against element age (shaded: the locator\'s 1σ/2σ timing prior) · transmitter offsets from the listed '
        'frequency\nand oscillator drift per satellite (attributions the locator rejects are left out of the numbers) · the unknown-downlink locator over the run',
    )
    Cs = D['cands']
    ax = fig.add_axes([0.05, 0.12, 0.3, 0.7])
    aa = np.linspace(0, 14, 50)
    for k, a in ((2, 0.08), (1, 0.12)):
        ax.fill_between(aa, -k * (3 + 4 * aa), k * (3 + 4 * aa), color='#7fd1ff', alpha=a, lw=0)
    for c in Cs:
        if c.get('dt_s') is None or c.get('age_days') is None or c['doubtful']:
            continue
        ax.plot(
            c['age_days'],
            c['dt_s'],
            'o',
            ms=6,
            mfc='#59a14f' if c['constrained'] else 'none',
            mec='#59a14f',
            mew=1.2,
            alpha=1 if c['constrained'] else 0.6,
        )
    for e in D['blind']:
        if e.get('dt_s') is not None:
            age = next((c['age_days'] for c in Cs if c['norad'] == e['norad'] and c.get('age_days') is not None), None)
            if age is None:
                age = next(
                    (q['age_days'] for q in D['passes'] if q['norad'] == e['norad'] and q['age_days'] is not None), None
                )
            if age is not None:
                ax.plot(age, e['dt_s'], 'D', ms=5, mfc='none', mec='#ffb000', mew=1.1)
    ax.axhline(0, color='#ffffff44', lw=0.7)
    ax.set_xlim(0, max(2.0, max([c['age_days'] for c in Cs if c.get('age_days') is not None] or [1]) * 1.2))
    ax.set_ylim(-40, 40)
    ax.set_xlabel('element age at the scan (days)', fontsize=8.5)
    ax.set_ylabel('timing error Δt (s)', fontsize=8.5)
    ax.set_title('TLE timing: ● constrained fit  ○ not constrained  ◇ blind locator', fontsize=9.5, loc='left')
    ax.tick_params(labelsize=7.5)
    # offsets per satellite
    ax = fig.add_axes([0.45, 0.12, 0.22, 0.7])
    by = {}
    for c in Cs:
        if c.get('offset_hz') is not None:
            by.setdefault(c['name'], []).append(c)
    names = sorted(by, key=lambda n: np.median([c['offset_hz'] for c in by[n]]))[-24:]
    palette = {'VHF': '#f28e2b', 'UHF': '#4e79a7', 'L/S': '#e15759'}
    for k, n in enumerate(names):
        v = [c['offset_hz'] / 1e3 for c in by[n]]
        bad = all(c['doubtful'] for c in by[n])
        f = next((c['f_tx_hz'] for c in by[n] if c.get('f_tx_hz')), None)
        col = '#8fa0bd' if bad else palette[band_group(f or by[n][0].get('f_ref_hz') or 400e6)]
        ax.plot(v, [k] * len(v), 'o', ms=5, color=col, mfc='none' if bad else col)
        ax.plot([min(v), max(v)], [k, k], color=col, lw=1)
        if f and not bad:
            ax.text(
                1.01,
                k,
                f'{np.median(v) * 1e3 / f * 1e6:+.1f} ppm',
                transform=ax.get_yaxis_transform(),
                fontsize=6.8,
                va='center',
                color='#8fa0bd',
            )
    ax.set_yticks(range(len(names)), [n[:20] for n in names], fontsize=7)
    ax.axvline(0, color='#ffffff44', lw=0.7)
    ax.set_xlabel('transmitter offset from the listed frequency (kHz)', fontsize=8.5)
    ax.set_title('Offsets (each pass a dot; orange VHF, blue UHF; ○ rejected)', fontsize=9.2, loc='left')
    ax.tick_params(labelsize=7.5)
    # drift histogram + locator tallies
    ax = fig.add_axes([0.75, 0.55, 0.22, 0.27])
    dr = [c['drift_hz_s'] for c in Cs if c.get('drift_hz_s') is not None and not c['doubtful']]
    if dr:
        ax.hist(np.clip(dr, -5, 5), bins=21, color='#b07aa1', alpha=0.85)
    ax.set_xlabel('oscillator drift over the pass (Hz/s, clipped ±5)', fontsize=8)
    ax.set_title('Drift', fontsize=9.5, loc='left')
    ax.tick_params(labelsize=7.5)
    y = 0.42
    fig.text(0.75, y, 'Unknown downlinks (locator)', fontsize=9.5, fontweight='bold', color='#c9d4e6')
    for v, col in VERDICT_COLOR.items():
        y -= 0.024
        fig.text(0.75, y, f"■ {v:<22} {O['locator'].get(v, 0):3d}", color=col, fontsize=8.4, family='monospace')
    y -= 0.04
    fig.text(
        0.75, y, 'Blind check (listed satellites, listings hidden)', fontsize=9.5, fontweight='bold', color='#c9d4e6'
    )
    for k, v in sorted(O['blind'].items(), key=lambda kv: -kv[1]):
        y -= 0.024
        fig.text(
            0.75,
            y,
            f'{k:<28} {v:3d}',
            fontsize=8.2,
            family='monospace',
            color='#59a14f' if k == 'correct' else '#c9d4e6',
        )
    if 'dt_median_s' in O:
        y -= 0.04
        fig.text(
            0.75,
            y,
            f"constrained timing: median {O['dt_median_s']:+.1f} s, spread {O['dt_mad_s']:.1f} s ({O['dt_constrained']} passes)",
            fontsize=8.2,
            color='#c9d4e6',
        )
    name = 'synthesis_4_orbits.png'
    fig.savefig(out / name, dpi=110)
    pdf.savefig(fig)
    plt.close(fig)
    return name


LINE_CLASS_COLOR = {
    'rises as gain drops': '#e15759',
    'falls as gain drops': '#59a14f',
    'mixed': '#edc948',
    'no clear response': '#8fa0bd',
    'untested': '#3b4a66',
}


def lines_page(D, R, pdf, out):
    import analyze_hopscan as ah
    import matplotlib.pyplot as plt

    L, E = R['lines'], R['events']
    rec = L['recurrence']
    sig = (
        (
            f"{L['null_pairs']} same-gain neighbours, "
            + ', '.join(f"{x['sigma_db']:.2f}" for x in L['null_sigma_by_excess'] if x['sigma_db'] is not None)
            + ' dB for weak/medium/strong lines'
        )
        if L['null_sigma_db']
        else 'no same-gain neighbours, so no test'
    )
    fig = ah.page(
        pdf,
        'Persistent lines and band activity',
        f"{L['lines']} distinct persistent lines over {L['partitions']} partitions: {rec['all']} in every partition, {rec['some']} in some, {rec['once']} once · "
        'gain-step test: a receiver spur rises when the gain drops, a line from the antenna does not\n'
        f"a step counts beyond 3× the time scatter between same-gain partitions ({sig}) · events per hour per band",
    )
    parts = sorted(D['parts'], key=lambda p: p['t0'])
    C = L['_C'][:34]
    if C:
        ax = fig.add_axes([0.13, 0.1, 0.3, 0.69])
        M = np.full((len(C), len(parts)), np.nan)
        for i, c in enumerate(C):
            for j, p in enumerate(parts):
                if p['n'] in c['ex']:
                    M[i, j] = c['ex'][p['n']]
        cm = plt.get_cmap('cividis').with_extremes(bad='#05070c')
        im = ax.imshow(
            np.ma.masked_invalid(M),
            aspect='auto',
            cmap=cm,
            interpolation='nearest',
            vmin=0,
            vmax=max(3.0, float(np.nanpercentile(M, 95))),
        )
        for i, j in zip(*np.nonzero(~np.isfinite(M))):
            ax.text(j, i, '–', ha='center', va='center', fontsize=7, color='#3b4a66')
        ax.set_xticks(range(len(parts)), [f"P{p['n']}\n{p['gain']}" for p in parts], fontsize=7)
        ax.set_yticks(
            range(len(C)),
            [f"{c['band'].split()[0]} {c['f_hz'] / 1e6:.4f}" for c in C],
            fontsize=6.8,
            family='monospace',
        )
        ax.xaxis.tick_top()
        ax.grid(False)
        for i, c in enumerate(C):
            ax.text(len(parts) - 0.4, i, '●', color=LINE_CLASS_COLOR[c['class']], fontsize=8, va='center')
        ax.set_xlim(-0.5, len(parts) + 0.2)
        cb = fig.colorbar(im, ax=ax, fraction=0.05, pad=0.02, location='bottom', aspect=40)
        cb.set_label('excess over the floor (dB; blank: absent)', fontsize=7.5)
        cb.ax.tick_params(labelsize=7)
        fig.text(
            0.02,
            0.845,
            f'The {len(C)} strongest lines by partition (● class; – absent)',
            fontsize=9.5,
            fontweight='bold',
            color='#c9d4e6',
        )
    else:
        fig.text(0.2, 0.5, 'No persistent lines.', fontsize=14, color='#8fa0bd')
    # gain-step response against the null
    ax = fig.add_axes([0.53, 0.55, 0.26, 0.27])
    bins = np.linspace(-8, 8, 41)
    if len(L['_null']):
        ax.hist(
            np.clip(L['_null'], -8, 8),
            bins=bins,
            color='#8fa0bd',
            alpha=0.45,
            density=True,
            label=f"same gain, next partition ({len(L['_null'])})",
        )
    pal = ['#e15759', '#f28e2b', '#edc948', '#76b7b2']
    for k, (lab, v) in enumerate(L['_steps'].items()):
        ax.hist(
            np.clip(v, -8, 8),
            bins=bins,
            histtype='step',
            lw=1.6,
            color=pal[k % 4],
            density=True,
            label=f'gain {lab} ({len(v)})',
        )
    ax.set_xlabel('change in excess between adjacent partitions (dB, clipped ±8)', fontsize=8.2)
    ax.set_ylabel('density', fontsize=8)
    if ax.get_legend_handles_labels()[0]:
        ax.legend(fontsize=7, framealpha=0.3)
    else:
        ax.text(
            0.5,
            0.5,
            'one partition: no neighbours to compare',
            transform=ax.transAxes,
            ha='center',
            fontsize=10,
            color='#8fa0bd',
        )
    ax.tick_params(labelsize=7.5)
    ax.set_title('Gain-step response against time scatter', fontsize=9.5, loc='left')
    y = 0.8
    fig.text(0.82, y, 'Line classes', fontsize=9.5, fontweight='bold', color='#c9d4e6')
    for k_, v in L['classes'].items():
        y -= 0.026
        fig.text(0.82, y, f'● {k_:<21} {v:3d}', fontsize=8.2, family='monospace', color=LINE_CLASS_COLOR[k_])
    y -= 0.035
    for t in (
        'rises as gain drops: generated after the',
        'gain stage (receiver spur, clock harmonic)',
        'falls as gain drops: arrives through the',
        'antenna, or the floor is ADC-limited',
        'mixed: significant steps disagree',
        '(non-monotonic gain table, or the',
        'line itself changed)',
    ):
        fig.text(0.82, y, t, fontsize=7.6, color='#8fa0bd')
        y -= 0.022
    # event rate per band
    ax = fig.add_axes([0.53, 0.1, 0.44, 0.33])
    edges = E['edges']
    if len(edges) > 1:
        for p in parts:
            ax.axvspan(_utc(p['t0']), _utc(p['t1']), color='#ffffff' if p['n'] % 2 else '#7fd1ff', alpha=0.035, lw=0)
        pal = plt.get_cmap('tab10')
        for k, (band, r) in enumerate(E['rate'].items()):
            ax.step([_utc(t) for t in edges[:-1]], r, where='post', color=pal(k), lw=1.5, label=band.split(' (')[0])
        _time_axis(ax, D)
        ax.legend(fontsize=7.2, framealpha=0.3, ncol=2)
    ax.set_ylabel('events per hour (not in wideband transients)', fontsize=8)
    ax.set_xlabel('UTC (15-minute bins)', fontsize=8.5)
    ax.tick_params(labelsize=7.5)
    ax.set_title('Band activity over the run', fontsize=9.5, loc='left')
    name = 'synthesis_5_lines.png'
    fig.savefig(out / name, dpi=110)
    pdf.savefig(fig)
    plt.close(fig)
    return name


# ------------------------------------------------------------------------------------------------- atlas
ATLAS = r'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Session atlas</title>
<style>
:root{--bg:#070b14;--panel:#0b1222;--fg:#c9d4e6;--dim:#8fa0bd;--grid:#24324f}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 system-ui,-apple-system,Segoe UI,sans-serif}
header{padding:18px 26px 6px}h1{margin:0;font-size:24px}header p{margin:4px 0 0;color:var(--dim)}
main{display:grid;grid-template-columns:minmax(0,1fr) 380px;gap:16px;padding:12px 26px 26px}
.card{background:var(--panel);border:1px solid #1b2742;border-radius:10px;padding:12px}
.card h2{margin:0 0 8px;font-size:14px}canvas{width:100%;display:block}
.bar{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:6px 0 10px;color:var(--dim);font-size:13px}
.bar label{display:flex;gap:4px;align-items:center;cursor:pointer}
#tip{position:fixed;pointer-events:none;background:#101b31ee;border:1px solid #2e4470;border-radius:6px;padding:6px 9px;font-size:12px;display:none;max-width:360px;white-space:pre-line;z-index:3}
.legend span{display:inline-block;margin-right:10px;font-size:12px}
input[type=range]{width:100%}
</style>
<header><h1>Session atlas</h1><p id="sub"></p></header>
<main>
 <div>
  <div class="card"><h2>Timeline: frequency against UTC per band</h2>
   <div class="bar" id="bands"></div>
   <div class="bar"><label><input type="checkbox" id="showEv" checked>events</label><label><input type="checkbox" id="showLn" checked>persistent lines</label>
   <label><input type="checkbox" id="showPt" checked>satellite points</label><span>drag to zoom in time · double-click to reset</span></div>
   <canvas id="tl" height="560"></canvas>
   <div class="legend" id="leg"></div></div>
 </div>
 <div>
  <div class="card"><h2>Sky: passes in the visible window</h2><canvas id="sky" height="360"></canvas>
   <div class="bar"><span>window</span><span id="win"></span></div>
   <div class="bar"><label><input type="checkbox" id="onlyHeard" checked>heard satellites only</label></div></div>
  <div class="card" style="margin-top:16px"><h2>Satellites heard</h2><div id="sats" style="max-height:300px;overflow:auto;font-size:12.5px"></div></div>
 </div>
</main><div id="tip"></div>
<script>
const D = __DATA__;
const $ = id => document.getElementById(id), tip = $('tip');
const COL = {listed:'#59a14f', orbit:'#76b7b2', unknown:'#f28e2b', common:'#5b6b88', event:'#8fa0bd', line:'#3b4a66', point:'#9be37a'};
const ptCol = p => p.doubtful ? '#8fa0bd' : (p.weak ? '#9be37a77' : COL.point);
const VC = {'located':'#59a14f','ambiguous':'#edc948','uncatalogued':'#e15759','unexplained':'#b07aa1','not a satellite pass':'#8fa0bd','not testable':'#5b6b88'};
let view = [D.t0, D.t1], hover = [], drag = null, active = new Set(D.bands.map(b => b.name));
const fmt = t => new Date(t * 1000).toISOString().slice(11, 19);
$('sub').textContent = `${D.parts.length} partitions · ${((D.t1 - D.t0) / 3600).toFixed(2)} h · ${D.points.length} satellite points · ${D.tracks.length} tracks · ${D.events.length} events · levels relative`;
D.bands.forEach(b => { const l = document.createElement('label'); l.innerHTML = `<input type="checkbox" checked> ${b.name.split(' (')[0]}`;
  l.querySelector('input').onchange = e => { e.target.checked ? active.add(b.name) : active.delete(b.name); draw(); }; $('bands').appendChild(l); });
$('leg').innerHTML = [['detection', COL.point], ['weak peak along a fit', '#9be37a77'], ['rejected attribution', '#8fa0bd'], ['listed transmitter', COL.listed], ['orbit shape', COL.orbit],
  ['unattributed', COL.unknown], ['common-mode drift', COL.common], ['event', COL.event]]
  .map(([a, c]) => `<span style="color:${c}">■ ${a}</span>`).join('') + Object.entries(VC).map(([a, c]) => `<span style="color:${c}">■ ${a}</span>`).join('');
function canvas(cv) { const d = devicePixelRatio || 1, h = +(cv.dataset.h || (cv.dataset.h = cv.getAttribute('height'))); cv.style.height = h + 'px';
  const w = cv.getBoundingClientRect().width; cv.width = Math.round(w * d); cv.height = Math.round(h * d); const g = cv.getContext('2d'); g.setTransform(d, 0, 0, d, 0, 0); return [g, w, h]; }
function draw() {
  const [g, w, h] = canvas($('tl')); hover = [];
  const B = D.bands.filter(b => active.has(b.name)), L = 70, R = 10, T = 8, gap = 18, ph = (h - T - 26 - gap * (B.length - 1)) / Math.max(B.length, 1);
  const X = t => L + (t - view[0]) / (view[1] - view[0]) * (w - L - R);
  g.font = '11px system-ui'; g.fillStyle = '#8fa0bd';
  D.parts.forEach(p => { g.fillStyle = p.n % 2 ? '#ffffff08' : '#7fd1ff0c'; g.fillRect(X(p.t0), T, X(p.t1) - X(p.t0), h - T - 26); });
  B.forEach((b, k) => {
    const y0 = T + k * (ph + gap), Y = f => y0 + ph - (f - b.lo_hz) / (b.hi_hz - b.lo_hz) * ph;
    g.strokeStyle = '#24324f'; g.strokeRect(L, y0, w - L - R, ph);
    g.fillStyle = '#8fa0bd'; g.textAlign = 'right'; g.fillText((b.hi_hz / 1e6).toFixed(1), L - 4, y0 + 9); g.fillText((b.lo_hz / 1e6).toFixed(1), L - 4, y0 + ph); g.textAlign = 'left';
    g.save(); g.beginPath(); g.rect(L, y0, w - L - R, ph); g.clip();
    if ($('showLn').checked) D.lines.filter(x => x.band === b.name).forEach(x => { g.strokeStyle = COL.line; g.lineWidth = 1; g.beginPath(); g.moveTo(X(x.t0), Y(x.f_hz)); g.lineTo(X(x.t1), Y(x.f_hz)); g.stroke();
      hover.push({x: X(x.t0), x1: X(x.t1), y: Y(x.f_hz), t: `persistent line ${(x.f_hz / 1e6).toFixed(5)} MHz\n+${(x.excess_db || 0).toFixed(1)} dB · part ${x.part}`}); });
    if ($('showEv').checked) D.events.filter(x => x.band === b.name).forEach(x => { g.fillStyle = x.name ? '#59a14f66' : (x.wideband ? '#8fa0bd22' : '#8fa0bd66');
      const x0 = X(x.t0), x1 = Math.max(X(x.t1), x0 + 2), y1 = Y(x.f_hz + Math.max(x.width_hz, 2e3) / 2), y2 = Y(x.f_hz - Math.max(x.width_hz, 2e3) / 2); g.fillRect(x0, y1, x1 - x0, Math.max(y2 - y1, 2));
      hover.push({x: x0, x1, y: (y1 + y2) / 2, t: `event ${(x.f_hz / 1e6).toFixed(5)} MHz, ${(x.width_hz / 1e3).toFixed(1)} kHz\n${fmt(x.t0)}–${fmt(x.t1)} UTC · peak ${(x.peak_db || 0).toFixed(1)} dB${x.name ? '\n' + x.name : ''}${x.wideband ? '\n(inside a wideband transient)' : ''}`}); });
    D.tracks.filter(x => x.band === b.name).forEach(x => { g.strokeStyle = x.verdict ? VC[x.verdict] : COL[x.cls]; g.lineWidth = 2.2; g.beginPath(); g.moveTo(X(x.t0), Y(x.f0)); g.lineTo(X(x.t1), Y(x.f1)); g.stroke();
      hover.push({x: X(x.t0), x1: X(x.t1), y: (Y(x.f0) + Y(x.f1)) / 2, t: `${x.kind} track ${(x.f0 / 1e6).toFixed(5)} → ${(x.f1 / 1e6).toFixed(5)} MHz\n${fmt(x.t0)}–${fmt(x.t1)} UTC${x.name ? '\n' + x.name + ' (' + x.cls + ')' : ''}${x.verdict ? '\nlocator: ' + x.verdict : ''}${x.locator ? '\n' + x.locator : ''}`}); });
    if ($('showPt').checked) D.points.filter(p => p.f_hz >= b.lo_hz - 25e3 && p.f_hz <= b.hi_hz + 25e3).forEach(p => { g.beginPath(); g.arc(X(p.t), Y(p.f_hz), 2.4, 0, 7);
      if (p.doubtful) { g.strokeStyle = ptCol(p); g.lineWidth = 1; g.stroke(); } else { g.fillStyle = ptCol(p); g.fill(); }
      hover.push({x: X(p.t), x1: X(p.t), y: Y(p.f_hz), t: `${p.name} (${p.norad})${p.doubtful ? ' · attribution rejected by the locator' : (p.weak ? ' · weak peak along the fit' : '')}\n${fmt(p.t)} UTC · ${(p.f_hz / 1e6).toFixed(5)} MHz\naz ${p.az.toFixed(0)}° el ${p.el.toFixed(0)}° · ${p.range_km.toFixed(0)} km · ${p.level_db.toFixed(1)} dB over floor`}); });
    g.restore();
    const lab = b.name.split(' (')[0], lw = g.measureText(lab).width; g.fillStyle = '#070b14dd'; g.fillRect(L + 1, y0 + 1, lw + 8, 15); g.fillStyle = '#c9d4e6'; g.fillText(lab, L + 4, y0 + 12);
  });
  g.fillStyle = '#8fa0bd'; g.textAlign = 'center'; const n = 8; for (let i = 0; i <= n; i++) { const t = view[0] + i * (view[1] - view[0]) / n; g.fillText(fmt(t).slice(0, 5), X(t), h - 8); } g.textAlign = 'left';
  if (drag && drag.x1 !== undefined) { g.fillStyle = '#7fd1ff22'; g.fillRect(Math.min(drag.x0, drag.x1), T, Math.abs(drag.x1 - drag.x0), h - T - 26); }
  drawSky();
}
function drawSky() {
  const [g, w, h] = canvas($('sky')), cx = w / 2, cy = h / 2, R = Math.min(w, h) / 2 - 18, P = (az, el) => [cx + R * (90 - el) / 90 * Math.sin(az * Math.PI / 180), cy - R * (90 - el) / 90 * Math.cos(az * Math.PI / 180)];
  g.strokeStyle = '#24324f'; [0, 30, 60].forEach(e => { g.beginPath(); g.arc(cx, cy, R * (90 - e) / 90, 0, 7); g.stroke(); });
  g.fillStyle = '#8fa0bd'; g.font = '11px system-ui'; [['N', 0], ['E', 90], ['S', 180], ['W', 270]].forEach(([s, a]) => { const [x, y] = P(a, -7); g.fillText(s, x - 4, y + 4); });
  if (D.mask.length) { g.strokeStyle = '#ffb000'; g.setLineDash([4, 3]); g.beginPath(); D.mask.forEach((m, i) => { if (m === null) return; const [x, y] = P(i * 5 + 2.5, m); i ? g.lineTo(x, y) : g.moveTo(x, y); }); g.closePath(); g.stroke(); g.setLineDash([]); }
  const heardOnly = $('onlyHeard').checked; let shown = 0;
  D.passes.forEach(p => { if (p.t1 < view[0] || p.t0 > view[1] || (heardOnly && !p.heard)) return; shown++;
    g.strokeStyle = p.heard ? '#59a14f' : '#5b6b8866'; g.lineWidth = p.heard ? 1.8 : 1; g.beginPath();
    p.az.forEach((a, i) => { const t = p.t0 + i * p.step; if (t < view[0] || t > view[1]) return; const [x, y] = P(a, Math.max(p.el[i], 0)); i ? g.lineTo(x, y) : g.moveTo(x, y); }); g.stroke(); });
  D.points.forEach(p => { if (p.t < view[0] || p.t > view[1] || p.doubtful) return; const [x, y] = P(p.az, Math.max(p.el, 0)); g.fillStyle = ptCol(p); g.beginPath(); g.arc(x, y, 2.4, 0, 7); g.fill(); });
  $('win').textContent = `${fmt(view[0])}–${fmt(view[1])} UTC · ${shown} passes`;
}
const sats = {}; D.points.filter(p => !p.doubtful && !p.weak).sort((a, b) => a.t - b.t).forEach(p => { const s = sats[p.norad] = sats[p.norad] || {name: p.name, n: 0, passes: [], next: 0};
  s.n++; const last = s.passes[s.passes.length - 1]; if (last && p.t - last[1] < 1200) last[1] = p.t; else s.passes.push([p.t, p.t]); });
$('sats').innerHTML = Object.entries(sats).sort((a, b) => b[1].n - a[1].n).map(([n, s]) => `<div data-norad="${n}" style="cursor:pointer;padding:2px 0"><b>${s.name}</b> <span style="color:#8fa0bd">${n} · ${s.n} pts · ${s.passes.length} pass${s.passes.length > 1 ? 'es' : ''} · ${fmt(s.passes[0][0])}</span></div>`).join('');
$('sats').title = 'click: zoom to the next pass of that satellite';
$('sats').onclick = e => { const d = e.target.closest('div[data-norad]'); if (!d) return; const s = sats[d.dataset.norad], [a, b] = s.passes[s.next % s.passes.length]; s.next++;
  const pad = Math.max(300, (b - a) * 0.3); view = [Math.max(a - pad, D.t0), Math.min(b + pad, D.t1)]; draw(); };
const tl = $('tl');
tl.onmousedown = e => { const r = tl.getBoundingClientRect(); drag = {x0: e.clientX - r.left}; };
tl.onmousemove = e => { const r = tl.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
  if (drag) { drag.x1 = x; draw(); return; }
  let best = null, bd = 9; hover.forEach(o => { const dx = x < o.x ? o.x - x : (x > o.x1 ? x - o.x1 : 0), d = Math.hypot(dx, y - o.y); if (d < bd) { bd = d; best = o; } });
  if (best) { tip.style.display = 'block'; tip.style.left = (e.clientX + 14) + 'px'; tip.style.top = (e.clientY + 12) + 'px'; tip.textContent = best.t; } else tip.style.display = 'none'; };
tl.onmouseup = e => { if (drag && drag.x1 !== undefined && Math.abs(drag.x1 - drag.x0) > 6) { const r = tl.getBoundingClientRect(), w = r.width, L = 70, R = 10,
  T = x => view[0] + (x - L) / (w - L - R) * (view[1] - view[0]); const a = T(Math.min(drag.x0, drag.x1)), b = T(Math.max(drag.x0, drag.x1)); view = [Math.max(a, D.t0 - 600), Math.min(b, D.t1 + 600)]; } drag = null; draw(); };
tl.onmouseleave = () => { tip.style.display = 'none'; };
tl.ondblclick = () => { view = [D.t0, D.t1]; draw(); };
['showEv', 'showLn', 'showPt', 'onlyHeard'].forEach(id => $(id).onchange = draw);
addEventListener('resize', draw); draw();
</script></html>
'''


def atlas(D, R, out):
    """Self-contained interactive timeline + sky of the whole run."""
    tracks = [
        {k: t[k] for k in ('band', 'kind', 't0', 't1', 'f0', 'f1', 'name', 'cls', 'locator', 'verdict')}
        for t in D['tracks']
    ]
    # pass sky tracks from the samples, one per satellite and partition, thinned to 20 s
    passes = {}
    for part, norad, t, az, el, rng, mask in D['samples']:
        passes.setdefault((part, norad), []).append((t, az, el))
    heard = {(p['part'], p['norad']) for p in _trusted(D) if p['source'] == 'detected'}
    names = {q['norad']: q['name'] for q in D['passes']}
    names.update({p['norad']: p['name'] for p in D['points']})
    P = []
    for (part, norad), rows in passes.items():
        rows.sort()
        rows = rows[:: 4 if (part, norad) in heard else 12]  # 20 s for satellites heard, 60 s for the background
        segs, cur = [], [rows[0]]
        for r in rows[1:]:
            if r[0] - cur[-1][0] > 60:
                segs.append(cur)
                cur = []
            cur.append(r)
        segs.append(cur)
        for sg in segs:
            if len(sg) < 2 or max(x[2] for x in sg) < 0:
                continue
            P.append(
                dict(
                    norad=norad,
                    name=names.get(norad, str(norad)),
                    part=part,
                    heard=(part, norad) in heard,
                    t0=sg[0][0],
                    t1=sg[-1][0],
                    step=(sg[-1][0] - sg[0][0]) / max(len(sg) - 1, 1),
                    az=[round(x[1], 1) for x in sg],
                    el=[round(x[2], 1) for x in sg],
                )
            )
    S = R['sky']
    data = dict(
        version=ATLAS_VERSION,
        t0=D['t0'],
        t1=D['t1'],
        parts=D['parts'],
        bands=sorted(D['bands'].values(), key=lambda b: b['lo_hz']),
        lines=D['lines'],
        events=D['events'],
        tracks=tracks,
        points=[
            dict(
                {k: p[k] for k in ('norad', 'name', 't', 'f_hz', 'az', 'el', 'range_km', 'level_db', 'part')},
                weak=p['source'] != 'detected',
                doubtful=p['doubtful'],
            )
            for p in D['points']
        ],
        passes=P,
        mask=[None if not np.isfinite(m) else round(m, 1) for m in S.get('mask_profile', [])],
    )
    raw = json.dumps(_clean(data), separators=(',', ':'), allow_nan=False)
    (out / 'atlas.json').write_text(raw, encoding='utf-8')  # the receiver console reads this; the page embeds the same
    (out / 'atlas.html').write_text(ATLAS.replace('__DATA__', raw.replace('</', '<\\/')), encoding='utf-8')
    return 'atlas.html'


def build(stage, parts):
    """Everything above into <stage>/synthesis/. Returns the public summary (pages, files, numbers)."""
    import matplotlib

    matplotlib.use('Agg')
    from matplotlib.backends.backend_pdf import PdfPages

    out = Path(stage) / 'synthesis'
    out.mkdir(parents=True, exist_ok=True)
    D = collect(stage, parts)
    R = analyse(D)
    pages = []
    with PdfPages(out / 'synthesis.pdf') as pdf:
        for fn in (census_page, sky_page, link_page, orbits_page, lines_page):
            try:
                pages.append(fn(D, R, pdf, out))
            except Exception:  # one page never costs the report
                import traceback

                traceback.print_exc()
    pub = public(R)
    pub['pages'] = pages
    try:
        pub['atlas'] = atlas(D, R, out)
    except Exception:
        import traceback

        traceback.print_exc()
    write_sky_csv(R, out / 'sky.csv')
    write_lines_csv(R, D, out / 'lines.csv')
    pub['files'] = ['synthesis.pdf', 'sky.csv', 'lines.csv', 'synthesis.json'] + (
        ['atlas.html', 'atlas.json'] if pub.get('atlas') else []
    )
    (out / 'synthesis.json').write_text(json.dumps(pub, indent=1, allow_nan=False), encoding='utf-8')
    return pub
