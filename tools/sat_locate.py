#!/usr/bin/env python3
"""Locate the satellite behind an unknown downlink (used by analyze_superscan.py; also runs standalone).

For every moving signal that no listed transmitter explains, two independent answers:

1. Pass inversion, no catalogue. A circular orbit over a spherical Earth gives
       f(t) = f0 · (1 − ρ̇(t − t0)/c),   ρ² = R² + Re² − 2·R·Re·cos β·cos ω(t − t0),   R = Re + h,  ω = k·√(μ/R³),
   fitted over altitude h, maximum elevation (which fixes the cross-track angle β), time of closest approach t0
   and the carrier f0; k = 0.94 … 1.06 absorbs the Earth's rotation, whose share depends on the unknown
   inclination. χ² over (h, maximum elevation) is where the satellite can have been: altitude, closest range,
   maximum elevation and TCA, with joint confidence regions. A constant and a linear drift are the terrestrial
   alternatives (BIC). Every pass falls in frequency: a rising track is not a satellite downlink.
2. Catalogue search. Every catalogued orbit above the horizon during the signal is fitted with a free carrier, a
   transmitter drift (prior 0.5 Hz/s) and an along-track timing error (prior from the element age). Candidates
   are ranked by χ² and weighted by frequency plausibility: a listed downlink near the carrier counts for an
   orbit; a constellation whose documented downlinks lie elsewhere (Starlink, OneWeb, GNSS, …) counts against it.

Verdict per signal: located (one orbit), ambiguous (several orbits fit: same plane or constellation),
uncatalogued (a pass that no catalogued orbit reproduces: the pass inversion is the location), unexplained (a pass
or a drift, no catalogued orbit), not a satellite pass (rises), or not testable (wideband: the tracked peak
wanders inside the signal).

  sat_locate.py rerun SIGNALS.json --session SESSION_DIR [--catalog DIR] [--out DIR]
      re-run on the signals an analysis saved (<tag>_locator_signals.json), e.g. days later, when the catalogue has
      learned a new launch; prints the verdicts and, with --out, writes the pages and the CSV there."""

import csv, datetime, json, math, sys
from pathlib import Path
import numpy as np
import satdb as sd

MU = 3.986004418e14
RE = 6371.0e3
C = sd.C
H_KM = np.geomspace(250.0, 12000.0, 52)  # LEO through MEO (Skif, O3b class); a GEO carrier barely moves
EL_DEG = np.linspace(1.0, 89.0, 45)
# Earth rotation: ±(ω_E·Re·cos φ)/v, any inclination or latitude
K_ROT = tuple(np.round(np.linspace(0.93, 1.07, 15), 4))
K_COARSE = (0.93, 0.965, 1.0, 1.035, 1.07)
# model error and degeneracy floor, a fraction of the Doppler amplitude: 96 % of 84 simulated SGP4 passes
# (4–10 min windows, 437.5 MHz, σ 30 Hz) fall inside the 95 % ranges; without it about two thirds
SYSTEMATIC = 0.008
DCHI2 = (2.30, 6.18, 11.83)  # joint 68.3 / 95.4 / 99.73 % regions for two parameters
FIT_DCHI2 = 11.83  # a catalogued orbit fits when its χ² is within this of the free pass
UNIQUE_SHARE = 0.9  # ... and is the location when it carries this share of the fitting orbits
ORBITAL_DBIC = 10.0  # pass preferred over a linear drift (very strong on the BIC scale)
DATA_MARGIN = 6.0  # Δχ² by which the data alone must prefer the orbit when the pass shape is not decisive
DRIFT_PRIOR_HZ_S = 0.5  # cubesat oscillators drift by tenths of a Hz per second (FUNcube-1: 0.4) over a pass
MIN_POINTS, MIN_SPAN_S = 6, 60.0
WIDEBAND_HZ = 20e3
SIGMA_FLOOR_BINS = 0.12  # a clean carrier's interpolated peak scatters by about a tenth of a bin
TESTABLE_SCATTER = 0.15  # scatter above this fraction of the largest LEO Doppler shift hides any pass shape
ADEQUATE = 3.0  # a pass leaving residuals this many times the local point scatter does not describe the curve
MAX_POINTS = 110
MAX_SIGNALS = 40
MAX_BLIND = 20
BLIND_OUTCOMES = ('correct', 'ambiguous, truth among them', 'ambiguous, truth missing', 'wrong', 'missed')
MAX_PAGES = 8
BLIND_PAGES = 3
# documented downlink bands of large constellations: a carrier outside them is very unlikely to be theirs
CONSTELLATIONS = (
    ('STARLINK', ((10.7e9, 12.75e9), (17.8e9, 20.2e9))),
    ('ONEWEB', ((10.7e9, 12.75e9),)),
    ('KUIPER', ((17.7e9, 20.2e9),)),
    ('O3B', ((17.7e9, 20.2e9),)),
    ('IRIDIUM', ((1616e6, 1626.5e6), (19.4e9, 19.6e9))),
    ('GLOBALSTAR', ((2483.5e6, 2500e6), (6.875e9, 7.055e9))),
    ('ORBCOMM', ((137e6, 138e6), (149.9e6, 150.05e6))),
    ('NAVSTAR', ((1164e6, 1610e6),)),
    ('GPS ', ((1164e6, 1610e6),)),
    ('GLONASS', ((1164e6, 1610e6),)),
    ('GALILEO', ((1164e6, 1610e6),)),
    ('GSAT0', ((1164e6, 1610e6),)),
    ('BEIDOU', ((1164e6, 1610e6),)),
)
VERDICT_COLOR = {
    'located': '#59a14f',
    'ambiguous': '#edc948',
    'uncatalogued': '#e15759',
    'unexplained': '#b07aa1',
    'not a satellite pass': '#8fa0bd',
    'not testable': '#5b6b88',
}


# ------------------------------------------------------------------------------------------------ signals
def signals(A, known=False):
    """Moving signals that no listed transmitter explains; attributions by orbit shape alone are re-examined.
    known=True: the tracks a listed transmitter did explain, for the blind check."""
    t_ref = A['t_ref']
    step = float(A['info']['step_hz'])
    out = []
    for Bd in A['bands']:
        for tr in Bd['tracks']:
            if tr['kind'] not in ('doppler', 'drift', 'common-mode drift'):
                continue
            i = tr.get('id') or {}
            listed = bool(i) and i.get('transmitter') != '(not in the transmitter list)'
            if listed != known:
                continue
            t, f = (np.asarray(x, float) for x in tr['points'])
            ok = np.isfinite(t) & np.isfinite(f)
            t, f = t[ok], f[ok]
            if len(t) < MIN_POINTS or np.ptp(t) < MIN_SPAN_S:
                continue
            k = np.argsort(t)
            fmt = tr.get('format') or {}
            out.append(
                dict(
                    band=Bd['band']['name'],
                    kind=tr['kind'],
                    t=t[k] + t_ref,
                    f=f[k],
                    step_hz=step,
                    fmt=fmt.get('cls', ''),
                    bw_hz=fmt.get('bw_hz'),
                    level_db=tr.get('mean_level_db'),
                    prior=None if known or not i else dict(name=i['name'], norad=i['norad']),
                    known=dict(name=i['name'], norad=int(i['norad'])) if known else None,
                    _track=tr,
                )
            )
    out.sort(key=lambda s: (s['t'][0], s['f'][0]))
    out = out[: (MAX_BLIND if known else MAX_SIGNALS)]
    for n, s in enumerate(out, 1):
        s['n'] = n
    return out


def dump(sigs, t_ref, out, tag, known=()):
    """The signals as the locator saw them (and the known ones of the blind check): enough to re-run it later
    with a newer catalogue."""

    def rows(ss):
        return [
            dict(
                {k: v for k, v in s.items() if k not in ('t', 'f') and not k.startswith('_')},
                t=[round(float(x), 3) for x in s['t']],
                f=[round(float(x), 1) for x in s['f']],
            )
            for s in ss
        ]

    name = f'{tag}_locator_signals.json'
    (Path(out) / name).write_text(
        json.dumps(dict(version=1, t_ref=t_ref, signals=rows(sigs), known=rows(known)), default=float), encoding='utf-8'
    )
    return name


# --------------------------------------------------------------------------------------------- pass model
def beta(el_deg, R, ro=RE):
    """Cross-track central angle of a pass with maximum elevation el_deg on an orbit of radius R (observer at ro)."""
    e = np.radians(el_deg)
    return np.arccos(np.clip(ro * np.cos(e) / R, -1, 1)) - e


def pass_curve(tau, R, cb, w, ro=RE):
    """Range (m), range rate (m/s) and sin(elevation) at tau = t − TCA (circular orbit, spherical Earth)."""
    c, s = np.cos(w * tau), np.sin(w * tau)
    rho = np.sqrt(np.maximum(R * R + ro * ro - 2 * R * ro * cb * c, 1.0))
    return rho, R * ro * cb * w * s / rho, (R * cb * c - ro) / rho


def _rss_pass(t, y, fc, t0, h_km, el_deg, k, ro=RE):
    R = RE + h_km * 1e3
    w = k * math.sqrt(MU / R**3)
    _, rr, se = pass_curve(t - t0, R, math.cos(float(beta(el_deg, R, ro))), w, ro)
    r = y + fc * rr / C
    d = float(r.mean())
    return float(np.sum((r - d) ** 2)), d, float(np.min(se))


def _grid_rss(t, y, fc, R, w, cbs, tau, ro):
    """RSS (offset solved) and the lowest sin(elevation) for broadcast tau / cos β / ω."""
    c, s = np.cos(w * tau), np.sin(w * tau)
    rho = np.sqrt(np.maximum(R * R + ro * ro - 2 * R * ro * cbs * c, 1.0))
    m = y + fc * (R * ro * cbs * w * s / rho) / C
    m = m - m.mean(-1, keepdims=True)
    return np.sum(m * m, -1), np.min((R * cbs * c - ro) / rho, -1)


def local_scatter(t, f):
    """Point scatter from each point's distance to the line through its neighbours (robust MAD): independent of any
    model, insensitive to the smooth Doppler curve and to a single jump."""
    if len(t) < 5:
        return float('nan')
    a, b = t[2:] - t[1:-1], t[1:-1] - t[:-2]
    e = f[1:-1] - (f[:-2] * a + f[2:] * b) / (a + b)
    return float(1.4826 * np.median(np.abs(e - np.median(e))) / math.sqrt(1.5))


def invert(t, f, step, ro=RE):
    """Pass inversion and the terrestrial alternatives. ro: the observer's geocentric radius (m) when known.
    Returns the public result and the private maps."""
    n = len(t)
    fc = float(np.median(f))
    y = f - fc
    tm = float(t.mean())
    x = t - tm
    X = np.vstack([np.ones(n), x]).T
    coef = np.linalg.lstsq(X, y, rcond=None)[0]
    rss_l = float(np.sum((y - X @ coef) ** 2))
    rss_c = float(np.sum((y - y.mean()) ** 2))
    sxx = float(x @ x)
    slope = float(coef[1])
    slope_err = math.sqrt(rss_l / max(n - 2, 1) / sxx) if sxx > 0 else float('inf')
    span = float(np.ptp(t))
    ne = len(EL_DEG)
    rss = np.full((len(H_KM), ne), np.inf)
    t0m = np.full_like(rss, np.nan)
    km = np.ones_like(rss)
    sin_floor = math.sin(math.radians(-1.0))
    kf = np.asarray(K_ROT)
    for ih, h in enumerate(H_KM):
        R = RE + h * 1e3
        w0 = math.sqrt(MU / R**3)
        cbs = np.cos(beta(EL_DEG, R, ro))
        half = math.acos(min(1.0, ro / R)) / w0  # horizon to TCA of an overhead pass
        d0 = max(2.0, (span + 2 * half) / 160)
        t0s = np.arange(t[0] - half, t[-1] + half + d0, d0)
        # coarse: every TCA on a grid, a few rotation factors
        bq = np.full(ne, np.inf)
        bt = np.full(ne, tm)
        for k in K_COARSE:
            q, se = _grid_rss(t, y, fc, R, w0 * k, cbs[:, None, None], (t[None, :] - t0s[:, None])[None], ro)
            q[se < sin_floor] = np.inf  # every point must be above the horizon
            j = np.argmin(q, 1)
            qj = q[np.arange(ne), j]
            better = qj < bq
            bq[better] = qj[better]
            bt[better] = t0s[j][better]
        # fine: TCA around the coarse minimum × the full rotation profile
        t0f = bt[:, None] + np.linspace(-d0, d0, 13)[None, :]  # (ne, 13)
        tau = t[None, None, None, :] - t0f[:, None, :, None]  # (ne, 1, 13, n)
        q, se = _grid_rss(t, y, fc, R, (w0 * kf)[None, :, None, None], cbs[:, None, None, None], tau, ro)
        q[se < sin_floor] = np.inf
        flat = q.reshape(ne, -1)
        j = np.argmin(flat, 1)
        rss[ih] = flat[np.arange(ne), j]
        ki, ti = np.unravel_index(j, q.shape[1:])
        t0m[ih] = t0f[np.arange(ne), ti]
        km[ih] = kf[ki]
    out = dict(
        n=n,
        fc_hz=fc,
        slope_hz_s=slope,
        slope_err_hz_s=slope_err,
        rss_linear=rss_l,
        rss_constant=rss_c,
        r_obs_km=ro / 1e3,
        local_scatter_hz=local_scatter(t, f),
    )
    floor2 = (SIGMA_FLOOR_BINS * step) ** 2
    if not np.isfinite(rss).any():
        s2 = max(rss_l / max(n - 2, 1), floor2)
        out.update(available=False, sigma_hz=math.sqrt(s2), verdict='no pass fits', dbic=float('-inf'))
        return out, None
    ih, ie = np.unravel_index(int(np.argmin(rss)), rss.shape)
    p0 = [float(t0m[ih, ie]), float(np.log(H_KM[ih])), float(EL_DEG[ie]), float(km[ih, ie])]
    try:  # continuous refinement of the best cell
        from scipy.optimize import minimize

        def obj(p):
            if not (np.log(200) <= p[1] <= np.log(14000) and 0.2 <= p[2] <= 89.8 and kf[0] <= p[3] <= kf[-1]):
                return 1e30
            q, _, se = _rss_pass(t, y, fc, p[0], math.exp(p[1]), p[2], p[3], ro)
            return q if se >= sin_floor else 1e30

        r = minimize(obj, p0, method='Nelder-Mead', options=dict(xatol=1e-4, fatol=1e-6, maxiter=1200))
        p = list(r.x) if r.fun <= rss[ih, ie] else p0
    except Exception:
        p = p0
    t0, h, el, kb = p[0], math.exp(p[1]), p[2], p[3]
    rss_p, d, _ = _rss_pass(t, y, fc, t0, h, el, kb, ro)
    s2 = max(rss_p / max(n - 4, 1), floor2)
    # one pass cannot separate altitude from elevation well and the model is a circular orbit: the map's χ² adds a
    # systematic term (calibrated on simulated SGP4 passes) so the regions cover where the satellite can have been
    amp = fc * 7.5e3 / C
    s2m = s2 + (SYSTEMATIC * amp) ** 2
    chi = (np.minimum(rss, 1e30) - float(np.min(rss))) / s2m
    hp, ep = chi.min(1), chi.min(0)

    def rng(v, grid, lim):
        g = grid[v <= lim]
        return [float(g.min()), float(g.max())] if len(g) else None

    tca_ok = t0m[chi <= 4.0]
    R = RE + h * 1e3
    cb = math.cos(float(beta(el, R, ro)))
    dbic = (rss_l - rss_p) / s2 - 2 * math.log(n)
    rises = slope > 3 * slope_err and slope * span > 2 * step
    out.update(
        available=True,
        sigma_hz=math.sqrt(s2),
        systematic_hz=SYSTEMATIC * amp,
        f0_hz=fc + d,
        tca=t0,
        tca_range=[float(tca_ok.min()), float(tca_ok.max())] if len(tca_ok) else None,
        h_km=h,
        h68=rng(hp, H_KM, 1.0),
        h95=rng(hp, H_KM, 4.0),
        el_max_deg=el,
        el68=rng(ep, EL_DEG, 1.0),
        el95=rng(ep, EL_DEG, 4.0),
        r_min_km=math.sqrt(R * R + ro * ro - 2 * R * ro * cb) / 1e3,
        k_rot=kb,
        dbic=dbic,
        chi2_pass=rss_p / s2,
        chi2_linear=rss_l / s2,
        tca_observed=bool(t[0] <= t0 <= t[-1]),
        verdict='rises'
        if rises
        else ('orbital' if dbic >= ORBITAL_DBIC else ('drift' if dbic <= -ORBITAL_DBIC else 'compatible')),
    )
    priv = dict(chi=chi, t0m=t0m, km=km, kb=kb, d=d)
    return out, priv


def model_curve(P, tt):
    """Frequency (Hz) and elevation (deg) of the fitted pass at unix times tt."""
    R = RE + P['h_km'] * 1e3
    ro = P.get('r_obs_km', RE / 1e3) * 1e3
    w = P['k_rot'] * math.sqrt(MU / R**3)
    _, rr, se = pass_curve(np.asarray(tt) - P['tca'], R, math.cos(float(beta(P['el_max_deg'], R, ro))), w, ro)
    return P['f0_hz'] - P['fc_hz'] * rr / C, np.degrees(np.arcsin(np.clip(se, -1, 1)))


# ---------------------------------------------------------------------------------------------- catalogue
class Catalogue:
    """Every eligible element set: the SatNOGS cache (names, status, listed transmitters) merged with the wide
    catalogue (CelesTrak active + last 30 days); one entry per NORAD number, the newest epoch wins."""

    def __init__(self, satdb_dir=None, catalog_paths=(), t0=None, t1=None, max_age_days=sd.DEFAULT_MAX_TLE_AGE_DAYS):
        from sgp4.api import Satrec

        rows = {}
        sources = dict(satnogs=0, catalogue=0)
        if satdb_dir and Path(satdb_dir, 'tle.json').exists():
            for x in sd.load_tles(satdb_dir):
                rows[int(x['norad'])] = dict(x, group='satnogs')
            sources['satnogs'] = len(rows)
        names = {k: v['name'] for k, v in rows.items()}
        status = {k: v.get('sat_status', 'unknown') for k, v in rows.items()}
        for p in catalog_paths or ():
            got = sd.load_catalog(p)
            sources['catalogue'] += len(got)
            for x in got:
                old = rows.get(x['norad'])
                if old is None or x['l1'][18:32] > old['l1'][18:32]:  # newer epoch (YYDDD.dddddddd, same century)
                    rows[x['norad']] = dict(x, name=names.get(x['norad']) or x['name'], group=x.get('group', ''))
        self.db = sd.load(satdb_dir) if satdb_dir and Path(satdb_dir, 'tle.json').exists() else {}
        self.rows, self.sats, self.age = [], [], []
        mid = (t0 + t1) / 2 if t0 is not None else None
        self.excluded = 0
        for norad in sorted(rows):
            x = rows[norad]
            if t0 is not None and not sd.tle_eligibility(x['l1'], x['l2'], t0, t1, max_age_days)['eligible']:
                self.excluded += 1
                continue
            try:
                s = Satrec.twoline2rv(x['l1'], x['l2'])
            except Exception:
                continue
            epoch = (s.jdsatepoch + s.jdsatepochF - 2440587.5) * 86400
            self.rows.append(dict(x, sat_status=status.get(norad, x.get('sat_status', 'unknown'))))
            self.sats.append(s)
            self.age.append(abs((mid if mid is not None else epoch) - epoch) / 86400)
        self.age = np.asarray(self.age)
        # along-track timing prior: a fresh element set is good to a few seconds, the error grows with age
        self.sigma_dt = np.clip(3.0 + 4.0 * self.age, 3.0, 40.0)
        self.sources = sources

    def __len__(self):
        return len(self.rows)


def topo_many(sats, t, qth):
    """Elevation, azimuth (deg), range (m), range rate (m/s) and altitude (km) of many satellites at unix times t:
    arrays (satellites, times). TEME → ECEF by GMST and the WGS84 observer, as satdb.topo."""
    from sgp4.api import SatrecArray

    t = np.atleast_1d(np.asarray(t, float))
    jd = t / 86400.0 + 2440587.5
    ji = np.floor(jd)
    e, r, v = SatrecArray(list(sats)).sgp4(ji, jd - ji)
    r = r * 1e3
    v = v * 1e3
    th = sd._gmst(jd)
    c, s = np.cos(th), np.sin(th)
    re = np.stack([c * r[..., 0] + s * r[..., 1], -s * r[..., 0] + c * r[..., 1], r[..., 2]], -1)
    ve = np.stack([c * v[..., 0] + s * v[..., 1], -s * v[..., 0] + c * v[..., 1], v[..., 2]], -1)
    ve[..., 0] += sd.OMEGA_E * re[..., 1]  # − ω × r: velocity relative to the rotating Earth
    ve[..., 1] -= sd.OMEGA_E * re[..., 0]
    la, lo = math.radians(qth['lat_deg']), math.radians(qth['lon_deg'])
    o = sd.observer_ecef(qth['lat_deg'], qth['lon_deg'], qth.get('alt_m', 0.0))
    d = re - o
    rng = np.linalg.norm(d, axis=-1)
    E = np.array([-math.sin(lo), math.cos(lo), 0])
    N = np.array([-math.sin(la) * math.cos(lo), -math.sin(la) * math.sin(lo), math.cos(la)])
    U = np.array([math.cos(la) * math.cos(lo), math.cos(la) * math.sin(lo), math.sin(la)])
    el = np.degrees(np.arcsin(np.clip(d @ U / rng, -1, 1)))
    az = np.degrees(np.arctan2(d @ E, d @ N)) % 360
    rr = np.sum(d * ve, -1) / rng
    alt = np.linalg.norm(r, axis=-1) / 1e3 - RE / 1e3
    bad = e != 0
    for a in (el, az, rr, alt):
        a[bad] = np.nan
    return el, az, rng, rr, alt


def prior(row, f0, db):
    """Frequency plausibility of an orbit for a carrier at f0: (class, weight)."""
    name = str(row.get('name') or '').upper()
    for prefix, bands in CONSTELLATIONS:
        if name.startswith(prefix):
            if any(lo - 1e6 <= f0 <= hi + 1e6 for lo, hi in bands):
                return 'constellation band', 1.0
            return 'documented downlinks elsewhere', 0.02
    weight = 0.3 if str(row.get('sat_status', '')).lower() in ('dead', 're-entered', 'decayed') else 1.0
    tx = (db.get(int(row['norad'])) or {}).get('transmitters', [])
    if tx:
        near = min(abs(x['f_hz'] - f0) for x in tx)
        if near <= 30e3:
            return f'listed downlink {near / 1e3:.1f} kHz away', 30.0 * weight
        return 'listed downlinks elsewhere', 0.5 * weight
    return 'no listing', weight


def search(t, f, cat, qth, sigma):
    """Fit every catalogued orbit above the horizon: free carrier, drift (ridge prior), timing (age prior)."""
    if not len(cat):
        return [], 0
    fc = float(np.median(f))
    y = f - fc
    tm = float(t.mean())
    x = t - tm
    sxx = float(x @ x)
    tc = np.array([t[0], tm, t[-1]])
    el0 = np.concatenate([topo_many(cat.sats[i : i + 4000], tc, qth)[0] for i in range(0, len(cat), 4000)])
    keep = np.flatnonzero(np.all(np.nan_to_num(el0, nan=-90.0) > -4.0, 1))
    if not len(keep):
        return [], 0
    dtmax = 4 * cat.sigma_dt[keep]
    tg = np.arange(t[0] - dtmax.max() - 4, t[-1] + dtmax.max() + 6, 2.0)
    el, az, rng_, rr, alt = topo_many([cat.sats[i] for i in keep], tg, qth)
    lam = sigma**2 / DRIFT_PRIOR_HZ_S**2
    out = []
    for q, i in enumerate(keep):
        if not np.isfinite(rr[q]).all():
            continue
        sdt = float(cat.sigma_dt[i])
        dts = np.arange(-4 * sdt, 4 * sdt + 0.25, 0.5)
        tt = t[None, :] + dts[:, None]
        r = y[None, :] + fc * np.interp(tt, tg, rr[q]) / C
        delta = r.mean(1)
        rc = r - delta[:, None]
        dr = (rc @ x) / (sxx + lam)
        res = rc - dr[:, None] * x[None, :]
        chi = np.sum(res * res, 1) / sigma**2 + (dr / DRIFT_PRIOR_HZ_S) ** 2 + (dts / sdt) ** 2
        j = int(np.argmin(chi))
        ev = np.interp(t + dts[j], tg, el[q])
        if np.min(ev) < -2.0:  # a downlink cannot be received from below the horizon
            continue
        out.append(
            dict(
                i=int(i),
                chi2=float(chi[j]),
                dt_s=float(dts[j]),
                f0_hz=fc + float(delta[j]),
                drift_hz_s=float(dr[j]),
                rms_hz=float(np.sqrt(np.mean(res[j] ** 2))),
                el_obs=[float(ev.min()), float(ev.max())],
                alt_km=float(np.nanmean(alt[q])),
            )
        )
    out.sort(key=lambda c: c['chi2'])
    return out, int(len(keep))


def sky(cat, idx, t0, t1, qth, step=10.0):
    """Az/el and range rate of candidates over their whole pass around [t0, t1] (±15 min)."""
    tp = np.arange(t0 - 900, t1 + 900 + step, step)
    el, az, rng_, rr, alt = topo_many([cat.sats[i] for i in idx], tp, qth)
    return tp, el, az, rr, alt


# ------------------------------------------------------------------------------------------------ locate
def locate_one(sig, cat, qth, blind=False):
    """blind: the transmitter listings are hidden from the frequency prior (the blind check on known satellites)."""
    t, f = sig['t'], sig['f']
    if len(t) > MAX_POINTS:  # even thinning keeps the shape and bounds the cost
        k = np.linspace(0, len(t) - 1, MAX_POINTS).round().astype(int)
        t, f = t[k], f[k]
    ro = float(np.linalg.norm(sd.observer_ecef(qth['lat_deg'], qth['lon_deg'], qth.get('alt_m', 0.0)))) if qth else RE
    P, priv = invert(t, f, sig['step_hz'], ro)
    keep = np.ones(len(t), bool)
    if P.get('available'):  # one robust pass: points far off the fitted pass are another signal the tracker took
        fm, _ = model_curve(P, t)
        bad = np.abs(f - fm) > 4 * P['sigma_hz']
        if 0 < bad.sum() <= 0.15 * len(t) and len(t) - bad.sum() >= MIN_POINTS:
            keep = ~bad
            P, priv = invert(t[keep], f[keep], sig['step_hz'], ro)
    t, f = t[keep], f[keep]
    res = dict(
        n=sig['n'],
        band=sig['band'],
        kind=sig['kind'],
        f_mhz=float(np.median(f)) / 1e6,
        t_start=float(t[0]),
        t_end=float(t[-1]),
        points=int(len(t)),
        dropped=int((~keep).sum()),
        format=sig.get('fmt', ''),
        bw_hz=sig.get('bw_hz'),
        previous=sig.get('prior'),
        physics=P,
        candidates=[],
        searched=len(cat) if cat is not None else 0,
        above_horizon=0,
    )
    priv = dict(priv or {}, t=t, f=f)
    wide = (sig.get('bw_hz') or 0) > WIDEBAND_HZ
    if wide:
        res.update(
            verdict='not testable',
            why='wideband signal: the tracked peak wanders inside it, so its curve is not the Doppler of one carrier',
        )
        return res, priv
    if P.get('verdict') == 'rises':
        res.update(
            verdict='not a satellite pass',
            why=f"the frequency rises ({P['slope_hz_s']:+.2f} ± {P['slope_err_hz_s']:.2f} Hz/s); every satellite pass falls",
        )
        return res, priv
    loc = max(P.get('local_scatter_hz') or 0.0, SIGMA_FLOOR_BINS * sig['step_hz'])
    if (
        P.get('available')
        and P['sigma_hz'] > ADEQUATE * loc
        and math.sqrt(P['rss_linear'] / max(len(t) - 2, 1)) > ADEQUATE * loc
    ):
        res.update(
            verdict='not a satellite pass',
            why=f"neither a pass nor a drift: the points sit {loc:.0f} Hz from their neighbours but {P['sigma_hz']:.0f} Hz from the best pass "
            f"(the frequency jumps or switches, which orbital Doppler never does)",
        )
        return res, priv
    amp = float(np.median(f)) * 7.5e3 / C  # largest LEO Doppler shift at this carrier
    if P.get('sigma_hz', 0) > TESTABLE_SCATTER * amp:
        res.update(
            verdict='not testable',
            why=f"the points scatter by {P['sigma_hz']:.0f} Hz, {100 * P['sigma_hz'] / amp:.0f} % of the largest LEO Doppler shift "
            f"({amp / 1e3:.1f} kHz): bursts or FSK tones, so the curve cannot tell an orbit from a drift",
        )
        return res, priv
    if P.get('verdict') == 'drift':
        res.update(
            verdict='not a satellite pass',
            why=f"a linear drift fits better than any pass (ΔBIC {P['dbic']:+.0f}): a drifting transmitter, not orbital Doppler",
        )
        return res, priv
    if cat is None or not len(cat) or qth is None:
        res.update(
            verdict='uncatalogued' if P.get('verdict') == 'orbital' else 'unexplained',
            why='no element catalogue available',
        )
        return res, priv
    cands, vis = search(t, f, cat, qth, P['sigma_hz'])
    res['above_horizon'] = vis
    chi_pass = P.get('chi2_pass', float(len(t) - 4))
    for c in cands:
        row = cat.rows[c['i']]
        cls, w = prior(row, c['f0_hz'], {} if blind else cat.db)
        c.update(
            norad=int(row['norad']),
            name=row['name'],
            group=row.get('group', ''),
            age_days=float(cat.age[c['i']]),
            prior_class=cls,
            prior=w,
            dchi2_pass=c['chi2'] - chi_pass,
        )
    fits = [c for c in cands if c['dchi2_pass'] <= FIT_DCHI2]
    pool = fits or cands[:8]
    if pool:
        best = min(c['chi2'] for c in pool)
        ws = np.array([c['prior'] * math.exp(-0.5 * (c['chi2'] - best)) for c in pool])
        for c, w in zip(pool, ws / ws.sum()):
            c['share'] = float(w)
        pool.sort(key=lambda c: -c['share'])
    res['candidates'] = [{k: v for k, v in c.items() if k != 'i'} for c in pool[:8]]
    priv['cand_idx'] = [c['i'] for c in pool[:5]]
    if fits:
        top = pool[0]
        # the data must separate the orbit from every other plausible one, unless the pass shape itself is decisive:
        # a short or low segment that a drift fits as well leaves the choice to the priors, which is not a location
        plaus = sorted(
            (c for c in fits if c['prior_class'] != 'documented downlinks elsewhere'), key=lambda c: c['chi2']
        )
        margin = plaus[1]['chi2'] - plaus[0]['chi2'] if len(plaus) > 1 else float('inf')
        decisive = P.get('verdict') == 'orbital' or margin >= DATA_MARGIN
        res['data_margin'] = margin
        if top['share'] >= UNIQUE_SHARE and decisive:
            res.update(
                verdict='located',
                why=f"{top['name']} ({top['norad']}): Δχ² {top['dchi2_pass']:+.1f} against the free pass, "
                f"{100 * top['share']:.0f} % of the fitting orbits, timing {top['dt_s']:+.1f} s, {top['prior_class']}",
            )
        elif top['share'] >= UNIQUE_SHARE:
            names = ', '.join(c['name'] for c in plaus[:4])
            res.update(
                verdict='ambiguous',
                why=f"{len(fits)} orbits fit and the Doppler separates {plaus[0]['name']} from {plaus[1]['name']} by only "
                f"Δχ² {margin:.1f} (a short or low segment, ΔBIC {P.get('dbic', float('nan')):+.0f} over a drift): {names}",
            )
        else:
            names = ', '.join(c['name'] for c in pool[:4])
            res.update(
                verdict='ambiguous', why=f'{len(fits)} orbits fit equally well (same plane or constellation): {names}'
            )
    elif P.get('verdict') == 'orbital':
        res.update(
            verdict='uncatalogued',
            why=f"a pass (ΔBIC {P['dbic']:+.0f} over a drift) that none of {vis} catalogued orbits above the horizon "
            f"reproduces: TCA {P['tca'] - sig['t'][0]:+.0f} s from the first point, altitude ≈ {P['h_km']:.0f} km, "
            f"maximum elevation ≈ {P['el_max_deg']:.0f}°",
        )
    else:
        res.update(
            verdict='unexplained',
            why=f"fits a pass as well as a linear drift (ΔBIC {P.get('dbic', float('nan')):+.0f}); no catalogued orbit reproduces it",
        )
    return res, priv


def _failed(s, error):
    return dict(
        n=s['n'],
        band=s['band'],
        kind=s['kind'],
        f_mhz=float(np.median(s['f'])) / 1e6,
        t_start=float(s['t'][0]),
        t_end=float(s['t'][-1]),
        points=len(s['t']),
        physics={},
        candidates=[],
        verdict='not testable',
        why=f'locator failed: {type(error).__name__}: {error}',
    )


def blind_entry(s, r):
    """How the locator, without transmitter listings, did on a satellite the transmitter list identified."""
    truth = s['known']['norad']
    cands = r.get('candidates') or []
    rank = next((k for k, c in enumerate(cands) if c['norad'] == truth), None)
    top = cands[0] if cands else {}
    if r['verdict'] == 'located':
        outcome = 'correct' if top.get('norad') == truth else 'wrong'
    elif r['verdict'] == 'ambiguous':
        outcome = 'ambiguous, truth among them' if rank is not None else 'ambiguous, truth missing'
    else:
        outcome = 'missed'
    c = cands[rank] if rank is not None else {}
    return dict(
        n=s['n'],
        band=s['band'],
        f_mhz=float(np.median(s['f'])) / 1e6,
        t_start=float(s['t'][0]),
        t_end=float(s['t'][-1]),
        points=r['points'],
        known=s['known'],
        verdict=r['verdict'],
        outcome=outcome,
        top=dict(name=top.get('name'), norad=top.get('norad'), share=top.get('share')) if top else None,
        truth_rank=rank,
        truth_share=c.get('share'),
        truth_dt_s=c.get('dt_s'),
        truth_dchi2=c.get('dchi2_pass'),
        why=r.get('why', ''),
    )


def annotate(sigs, results, ids):
    """An attribution by orbit shape that the locator rejects, or locates elsewhere, says so where it is reported."""
    for s, r in zip(sigs, results):
        prev, tr = s.get('prior'), s.get('_track')
        if not prev or tr is None or not tr.get('id'):
            continue
        top = (r.get('candidates') or [{}])[0]
        if r['verdict'] in ('not a satellite pass', 'not testable'):
            note = f"rejected by the unknown-downlink locator: {r['verdict']}"
        elif r['verdict'] == 'located' and top.get('norad') != prev['norad']:
            note = f"the unknown-downlink locator prefers {top.get('name')} ({top.get('norad')})"
        else:
            continue
        tr['id']['locator'] = note
        for i in ids:
            if (
                i.get('kind') == 'orbit'
                and i.get('norad') == prev['norad']
                and abs(i.get('t_start_s', -1e9) - tr['t_start_s']) < 1
            ):
                i['locator'] = note
                i['confidence'] = f"{i['confidence']} · {note}"


def run(A, satdb_dir=None, qth_path=None, catalog_paths=(), basis=''):
    """Locate every unknown signal of an analysis, and run the blind check: the satellites the transmitter list
    identified, located from their Doppler alone. A['_locator'] keeps the private arrays for the pages."""
    sigs, known = signals(A), signals(A, known=True)
    t0, t1 = A['t_ref'], A['t_ref'] + A['timing']['span_s']
    out = dict(available=True, reason='', signals=[], blind=dict(tested=0, entries=[]), catalogue=None, basis=basis)
    priv = []
    cat = qth = None
    A['_locator'] = dict(cat=None, qth=None, priv=[], sigs=sigs, known=known)
    A['locator'] = out
    if not sigs and not known:
        return out
    try:
        import sgp4  # noqa: F401

        if qth_path and Path(qth_path).exists():
            qth = sd.validate_qth(json.loads(Path(qth_path).read_text(encoding='utf-8')))
        if qth is not None:
            cat = Catalogue(satdb_dir, [p for p in catalog_paths if Path(p).exists()], t0, t1)
            out['catalogue'] = dict(objects=len(cat), excluded_by_age=cat.excluded, **cat.sources)
    except ImportError:
        out['reason'] = 'sgp4 not installed: pass inversion only'
    if qth is None and not out['reason']:
        out['reason'] = 'no observer position: pass inversion only'
    for s in sigs:
        try:
            r, p = locate_one(s, cat, qth)
        except Exception as error:  # one signal never costs the rest
            r, p = _failed(s, error), {}
        out['signals'].append(r)
        priv.append(p)
    annotate(sigs, out['signals'], (A.get('id') or {}).get('ids', []))
    blind = []
    if cat is not None and len(cat):
        for s in known:
            try:
                r, p = locate_one(s, cat, qth, blind=True)
            except Exception as error:
                r, p = _failed(s, error), {}
            e = blind_entry(s, r)
            out['blind']['entries'].append(e)
            blind.append((r, p, e))
    E = out['blind']['entries']
    out['blind'].update(tested=len(E), **{k: sum(e['outcome'] == k for e in E) for k in BLIND_OUTCOMES})
    A['_locator'].update(cat=cat, qth=qth, priv=priv, blind=blind)
    return out


def _clean(v):
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    if isinstance(v, (np.floating, float)):
        return None if not math.isfinite(float(v)) else float(v)
    if isinstance(v, np.integer):
        return int(v)
    return v


def public(res, t_ref):
    """JSON-safe summary: times relative to the scan start, no arrays."""
    out = dict({k: v for k, v in res.items() if k != 'signals'}, signals=[])
    for r in res.get('signals', []):
        r = dict(r)
        r['t_start_s'] = r.pop('t_start') - t_ref
        r['t_end_s'] = r.pop('t_end') - t_ref
        P = dict(r.get('physics') or {})
        if P.get('tca') is not None:
            P['tca_s'] = P.pop('tca') - t_ref
            if P.get('tca_range'):
                P['tca_range_s'] = [x - t_ref for x in P.pop('tca_range')]
        r['physics'] = P
        out['signals'].append(r)
    out['totals'] = {v: sum(s['verdict'] == v for s in res.get('signals', [])) for v in VERDICT_COLOR}
    if res.get('blind'):
        b = dict(res['blind'])
        b['entries'] = [
            dict(
                {k: v for k, v in e.items() if k not in ('t_start', 't_end')},
                t_start_s=e['t_start'] - t_ref,
                t_end_s=e['t_end'] - t_ref,
            )
            for e in b['entries']
        ]
        out['blind'] = b
    return _clean(out)


def write_csv(res, out, tag, t_ref):
    name = f'{tag}_locator.csv'
    with open(Path(out) / name, 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(
            [
                'n',
                'band',
                'f_mhz',
                't_start_s',
                't_end_s',
                'points',
                'verdict',
                'best_norad',
                'best_name',
                'best_share',
                'best_dchi2_vs_pass',
                'best_dt_s',
                'best_f0_mhz',
                'pass_f0_mhz',
                'pass_tca_s',
                'pass_alt_km',
                'pass_alt_95_km',
                'pass_max_el_deg',
                'pass_max_el_95_deg',
                'pass_r_min_km',
                'dbic_pass_vs_drift',
                'scatter_hz',
                'why',
            ]
        )
        for r in res.get('signals', []):
            P = r.get('physics') or {}
            b = (r.get('candidates') or [{}])[0]

            def g(d, k, fmt):
                v = d.get(k)
                return '' if v is None or (isinstance(v, float) and not math.isfinite(v)) else fmt.format(v)

            rng = lambda v: '' if not v else f'{v[0]:.0f}-{v[1]:.0f}'
            w.writerow(
                [
                    r['n'],
                    r['band'],
                    f"{r['f_mhz']:.6f}",
                    f"{r['t_start'] - t_ref:.1f}",
                    f"{r['t_end'] - t_ref:.1f}",
                    r['points'],
                    r['verdict'],
                    b.get('norad', ''),
                    b.get('name', ''),
                    g(b, 'share', '{:.3f}'),
                    g(b, 'dchi2_pass', '{:.1f}'),
                    g(b, 'dt_s', '{:.1f}'),
                    '' if 'f0_hz' not in b else f"{b['f0_hz'] / 1e6:.6f}",
                    '' if 'f0_hz' not in P else f"{P['f0_hz'] / 1e6:.6f}",
                    '' if P.get('tca') is None else f"{P['tca'] - t_ref:.1f}",
                    g(P, 'h_km', '{:.0f}'),
                    rng(P.get('h95')),
                    g(P, 'el_max_deg', '{:.1f}'),
                    rng(P.get('el95')),
                    g(P, 'r_min_km', '{:.0f}'),
                    g(P, 'dbic', '{:.1f}'),
                    g(P, 'sigma_hz', '{:.0f}'),
                    r.get('why', ''),
                ]
            )
    return name


# ------------------------------------------------------------------------------------------------- pages
def _order(res):
    rank = {
        'located': 0,
        'uncatalogued': 1,
        'ambiguous': 2,
        'unexplained': 3,
        'not a satellite pass': 4,
        'not testable': 5,
    }
    return sorted(
        range(len(res['signals'])),
        key=lambda i: (rank.get(res['signals'][i]['verdict'], 9), -res['signals'][i]['points']),
    )


def overview_page(A, res, pdf, out, tag):
    import textwrap

    import analyze_hopscan as ah
    import matplotlib.pyplot as plt

    t_ref = A['t_ref']
    S = res.get('signals', [])
    tot = {v: sum(s['verdict'] == v for s in S) for v in VERDICT_COLOR}
    cat = res.get('catalogue') or {}
    fig = ah.page(
        pdf,
        'Unknown downlinks · where is the satellite?',
        f"{len(S)} moving signals no listed transmitter explains · pass inversion (altitude, maximum elevation, TCA, carrier) and a search of "
        f"{cat.get('objects', 0)} catalogued orbits · " + ' · '.join(f'{v} {n}' for v, n in tot.items() if n),
    )
    bands = sorted({s['band'] for s in S}, key=lambda b: min(x['f_mhz'] for x in S if x['band'] == b))[:4]
    if not S:
        fig.text(
            0.5,
            0.5,
            'Every moving signal in this run is explained by a listed transmitter.',
            ha='center',
            va='center',
            fontsize=16,
            color='#8fa0bd',
        )
    priv = (A.get('_locator') or {}).get('priv') or [{}] * len(S)
    for k, b in enumerate(bands):
        ax = fig.add_axes(
            [0.05, 0.86 - (k + 1) * (0.76 / max(len(bands), 1)) + 0.05, 0.42, 0.76 / max(len(bands), 1) - 0.08]
        )
        for s, pv in zip(S, priv):
            if s['band'] != b:
                continue
            col = VERDICT_COLOR.get(s['verdict'], '#8fa0bd')
            if pv and pv.get('t') is not None:  # the measured trace itself: a pass bends, a drift does not
                ax.plot(pv['t'] - t_ref, pv['f'] / 1e6, '.', ms=2.2, color=col)
                ax.text(pv['t'][-1] - t_ref, pv['f'][-1] / 1e6, f" {s['n']}", fontsize=7.5, color=col, va='center')
            else:
                ax.plot(
                    [s['t_start'] - t_ref, s['t_end'] - t_ref],
                    [s['f_mhz']] * 2,
                    color=col,
                    lw=3,
                    solid_capstyle='round',
                )
                ax.text(s['t_end'] - t_ref, s['f_mhz'], f" {s['n']}", fontsize=7.5, color=col, va='center')
        ax.set_title(b.split(' (')[0], fontsize=9.5, loc='left')
        ax.set_xlim(0, A['timing']['span_s'])
        ax.tick_params(labelsize=7.5)
        ax.set_ylabel('MHz', fontsize=8)
        if k == len(bands) - 1:
            ax.set_xlabel('seconds since scan start', fontsize=8.5)
    x = 0.05
    for v, col in VERDICT_COLOR.items():
        fig.text(x, 0.045, '■ ' + v, color=col, fontsize=8.2)
        x += 0.02 + 0.0052 * len(v)
    # verdict table
    y = 0.85
    fig.text(
        0.52,
        y,
        f"{'#':>3}  {'MHz':>11}  {'start':>7}  verdict / best orbit",
        fontsize=8.6,
        family='monospace',
        color='#8fa0bd',
    )
    B = res.get('blind') or {}
    rows = 30 if not B.get('tested') else 16
    for i in _order(res)[:rows]:
        s = S[i]
        y -= 0.026
        c = (s.get('candidates') or [{}])[0]
        best = (
            f"{c['name']} ({c['norad']}) {100 * c.get('share', 0):.0f} %"
            if c and s['verdict'] in ('located', 'ambiguous')
            else ''
        )
        if s['verdict'] == 'uncatalogued' and (s.get('physics') or {}).get('h_km'):
            best = f"h ≈ {s['physics']['h_km']:.0f} km, el ≈ {s['physics']['el_max_deg']:.0f}°"
        fig.text(
            0.52,
            y,
            f"{s['n']:>3}  {s['f_mhz']:>11.5f}  {s['t_start'] - t_ref:>7.0f}  {s['verdict']:<21} {best}"[:118],
            fontsize=8.2,
            family='monospace',
            color=VERDICT_COLOR.get(s['verdict'], '#c9d4e6'),
        )
    if len(S) > rows:
        y -= 0.026
        fig.text(0.52, y, f'… {len(S) - rows} more in the CSV', fontsize=8.2, color='#8fa0bd')
    if B.get('tested'):  # the same method on the satellites whose answer is known
        y -= 0.05
        fig.text(
            0.52,
            y,
            'Blind check (listed satellites, listings hidden)',
            fontsize=9.5,
            fontweight='bold',
            color='#c9d4e6',
        )
        y -= 0.006
        for e in B['entries'][: max(0, int((y - 0.2) / 0.024))]:
            y -= 0.024
            top = e.get('top') or {}
            dt = '' if e.get('truth_dt_s') is None else f"Δt {e['truth_dt_s']:+.1f} s"
            col = {'correct': '#59a14f', 'ambiguous, truth among them': '#edc948'}.get(e['outcome'], '#8fa0bd')
            fig.text(
                0.52,
                y,
                f"{e['f_mhz']:>11.5f}  {e['known']['name'][:16]:<16} {e['outcome']:<28} {dt or 'best ' + str(top.get('name') or '—')[:16]}"[
                    :118
                ],
                fontsize=8.0,
                family='monospace',
                color=col,
            )
        ok = B.get('correct', 0) + B.get('ambiguous, truth among them', 0)
        fig.text(
            0.52,
            0.13,
            textwrap.fill(
                f"Blind check: {B['tested']} satellites the transmitter list identified, located again from their Doppler alone (listings "
                f"hidden): {B.get('correct', 0)} located correctly, {B.get('ambiguous, truth among them', 0)} ambiguous with the truth among "
                f"them, {B.get('wrong', 0)} wrong, {B.get('missed', 0) + B.get('ambiguous, truth missing', 0)} missed.",
                105,
            ),
            fontsize=8.6,
            color='#59a14f' if ok == B['tested'] else '#edc948',
        )
    if res.get('reason'):
        fig.text(0.52, 0.09, res['reason'], fontsize=9, color='#ffd166')
    name = f'{tag}_p13_locator.png'
    fig.savefig(Path(out) / name, dpi=110)
    pdf.savefig(fig)
    plt.close(fig)
    return name


def signal_page(A, r, pv, pdf, out, name, title=None):
    """One signal: Doppler against the free pass and the orbits, where it can have been, elevation, sky, ranking."""
    import textwrap

    import analyze_hopscan as ah
    import matplotlib.pyplot as plt
    from matplotlib import colors

    t_ref = A['t_ref']
    L = A.get('_locator') or {}
    pv = pv or {}
    P = r.get('physics') or {}
    t, f = pv.get('t'), pv.get('f')
    if t is None:
        return None
    col = VERDICT_COLOR.get(r['verdict'], '#c9d4e6')
    fig = ah.page(
        pdf,
        title or f"Unknown downlink {r['n']} · {r['f_mhz']:.5f} MHz · {r['verdict']}",
        textwrap.fill(r.get('why', ''), 175),
    )
    fig.texts[-1].set_color(col)
    f0 = P.get('f0_hz', float(np.median(f)))
    cat = L.get('cat')
    qth = L.get('qth')
    cidx = pv.get('cand_idx') or []
    cands = r.get('candidates') or []
    palette = ['#59a14f', '#4e79a7', '#f28e2b', '#b07aa1', '#76b7b2']
    tt = np.linspace(t[0] - 60, t[-1] + 60, 400)
    tracks = None
    if cat is not None and qth is not None and cidx:
        tracks = sky(cat, cidx, t[0], t[-1], qth)
    # --- frequency against time ------------------------------------------------------------------------------
    ax = fig.add_axes([0.05, 0.56, 0.40, 0.29])
    ax.scatter(t - t_ref, (f - f0) / 1e3, s=14, color='w', zorder=5, label='measured')
    if P.get('available'):
        fm, _ = model_curve(P, tt)
        ax.plot(tt - t_ref, (fm - f0) / 1e3, color='#ffffff', lw=1.0, ls='--', label='free pass (inversion)')
    if tracks is not None:
        tp, el, az, rr, alt = tracks
        for k, c in enumerate(cands[: len(cidx)]):
            fc = float(np.median(f))
            fk = c['f0_hz'] - fc * np.interp(tt + c['dt_s'], tp, rr[k]) / C + c['drift_hz_s'] * (tt - t.mean())
            ax.plot(tt - t_ref, (fk - f0) / 1e3, color=palette[k], lw=1.1, label=f"{c['name']} ({c['norad']})"[:30])
    ax.set_ylabel(f'kHz from {f0 / 1e6:.5f} MHz', fontsize=8.5)
    ax.set_xlabel('seconds since scan start', fontsize=8.5)
    ax.set_title('Frequency: measured, free pass, catalogued orbits', fontsize=9.5, loc='left')
    ax.legend(fontsize=7, loc='upper right', framealpha=0.3)
    ax.tick_params(labelsize=7.5)
    # --- residuals --------------------------------------------------------------------------------------------
    ax = fig.add_axes([0.05, 0.08, 0.40, 0.30])
    if P.get('available'):
        fm, _ = model_curve(P, t)
        ax.plot(t - t_ref, f - fm, 'o', ms=3.5, mfc='none', mec='#ffffff', label=f"free pass, σ {P['sigma_hz']:.0f} Hz")
    if tracks is not None and cands:
        tp, el, az, rr, alt = tracks
        c = cands[0]
        fc = float(np.median(f))
        fk = c['f0_hz'] - fc * np.interp(t + c['dt_s'], tp, rr[0]) / C + c['drift_hz_s'] * (t - t.mean())
        ax.plot(t - t_ref, f - fk, 'o', ms=3.5, color=palette[0], label=f"{c['name']}, rms {c['rms_hz']:.0f} Hz"[:40])
    ax.axhline(0, color='#ffffff44', lw=0.7)
    ax.set_title('Residuals', fontsize=9.5, loc='left')
    ax.set_ylabel('Hz', fontsize=8.5)
    ax.set_xlabel('seconds since scan start', fontsize=8.5)
    ax.legend(fontsize=7, framealpha=0.3)
    ax.tick_params(labelsize=7.5)
    # --- where: χ² over altitude and maximum elevation -------------------------------------------------------
    ax = fig.add_axes([0.5, 0.56, 0.22, 0.29])
    chi = pv.get('chi')
    if chi is not None and P.get('available'):
        Z = np.clip(chi, 0, 100)
        ax.pcolormesh(H_KM, EL_DEG, Z.T, cmap='cividis_r', norm=colors.PowerNorm(0.35, 0, 100), shading='nearest')
        ax.contour(
            H_KM,
            EL_DEG,
            chi.T,
            levels=list(DCHI2),
            colors=['#ffffff', '#ffffffaa', '#ffffff55'],
            linewidths=[1.4, 1.0, 0.8],
        )
        ax.plot(P['h_km'], P['el_max_deg'], '+', color='#ff6b6b', ms=11, mew=1.8)
        if tracks is not None:
            tp, el, az, rr, alt = tracks
            for k, c in enumerate(cands[: len(cidx)]):
                ax.plot(np.nanmean(alt[k]), np.nanmax(el[k]), 'o', ms=7, mfc='none', mec=palette[k], mew=1.6)
        ax.set_xscale('log')
        from matplotlib.ticker import NullFormatter

        ax.set_xticks([300, 500, 1000, 2000, 5000, 10000])
        ax.set_xticklabels(['300', '500', '1k', '2k', '5k', '10k'])
        ax.xaxis.set_minor_formatter(NullFormatter())
        ax.grid(False)
    else:
        ax.text(0.5, 0.5, 'no pass fits', transform=ax.transAxes, ha='center', color='#8fa0bd')
    ax.set_xlabel('altitude (km)', fontsize=8.5)
    ax.set_ylabel('maximum elevation (°)', fontsize=8.5)
    ax.set_title('Where: χ²(altitude, max elevation) · 68/95/99.7 %', fontsize=9.5, loc='left')
    ax.tick_params(labelsize=7.5)
    # --- elevation against time ---------------------------------------------------------------------------------
    ax = fig.add_axes([0.5, 0.08, 0.22, 0.30])
    ax.axvspan(t[0] - t_ref, t[-1] - t_ref, color='#ffffff14')
    tw = np.linspace(t[0] - 900, t[-1] + 900, 600)
    if P.get('available'):
        _, ev = model_curve(P, tw)
        ax.plot(tw - t_ref, ev, color='#ffffff', lw=1.0, ls='--', label='free pass')
    if tracks is not None:
        tp, el, az, rr, alt = tracks
        for k, c in enumerate(cands[: len(cidx)]):
            ax.plot(tp - c['dt_s'] - t_ref, el[k], color=palette[k], lw=1.1)  # real time = propagation time − Δt
    ax.set_ylim(0, 90)
    ax.set_xlim(tw[0] - t_ref, tw[-1] - t_ref)
    ax.set_title('Elevation (shaded: signal heard)', fontsize=9.5, loc='left')
    ax.set_xlabel('seconds since scan start', fontsize=8.5)
    ax.set_ylabel('elevation (°)', fontsize=8.5)
    ax.tick_params(labelsize=7.5)
    # --- sky ----------------------------------------------------------------------------------------------------
    ax = fig.add_axes([0.775, 0.56, 0.19, 0.27], projection='polar')
    ax.set_theta_zero_location('N')
    ax.set_theta_direction(-1)
    ax.set_ylim(90, 0)
    ax.set_yticks([0, 30, 60, 90])
    ax.set_yticklabels(['0', '30', '60', '90'], fontsize=6.5)
    ax.tick_params(labelsize=7)
    if tracks is not None:
        tp, el, az, rr, alt = tracks
        for k, c in enumerate(cands[: len(cidx)]):
            up = el[k] > 0
            ax.plot(np.radians(az[k][up]), el[k][up], color=palette[k], lw=0.8, alpha=0.6)
            on = up & (tp - c['dt_s'] >= t[0]) & (tp - c['dt_s'] <= t[-1])
            ax.plot(np.radians(az[k][on]), el[k][on], color=palette[k], lw=2.6)
    else:
        ax.text(0, 90, 'no catalogued orbit\n(azimuth unknown)', ha='center', va='center', fontsize=8, color='#8fa0bd')
    ax.set_title('Sky track (bold: while heard)', fontsize=9.5, loc='left', pad=10)
    # --- ranking and numbers --------------------------------------------------------------------------------------
    ax = fig.add_axes([0.85, 0.08, 0.12, 0.30])
    fitting = r['verdict'] in ('located', 'ambiguous')
    if cands:
        y = max(len(cands), 5) - 1 - np.arange(len(cands))  # best on top
        cc = [palette[k] if k < len(palette) else '#5b6b88' for k in range(len(cands))]
        if fitting:
            ax.barh(y, [100 * c.get('share', 0) for c in cands], color=cc, height=0.6)
            ax.set_xlim(0, 100)
            ax.set_xlabel('share of fitting orbits (%)', fontsize=8)
        else:  # none fits: how far the nearest orbits are from the free pass
            ax.barh(y, [max(c['dchi2_pass'], 1.0) for c in cands], color=cc, height=0.6)
            ax.set_xscale('log')
            ax.axvline(FIT_DCHI2, color='#ffd166', lw=1, ls='--')
            ax.set_xlabel('Δχ² against the free pass (dashed: fits)', fontsize=8)
        ax.set_yticks(y, [f"{c['name'][:15]} {c['dchi2_pass']:+.0f}" for c in cands], fontsize=7)
        ax.set_ylim(-0.7, max(len(cands), 5) - 0.3)
    else:
        ax.set_axis_off()
        ax.text(0, 0.5, 'no catalogued orbit\nabove the horizon', fontsize=8.5, color='#8fa0bd', transform=ax.transAxes)
    ax.tick_params(labelsize=7)
    ax.set_title('Catalogued orbits' if fitting else 'Nearest catalogued orbits', fontsize=9.5, loc='left')
    lines = [f"{r['points']} points over {r['t_end'] - r['t_start']:.0f} s"]
    if P.get('available'):
        lines += [
            f"free pass: TCA {P['tca'] - t_ref:.0f} s"
            + (' (observed)' if P.get('tca_observed') else ' (outside the track)'),
            'altitude ' + (f"{P['h95'][0]:.0f}–{P['h95'][1]:.0f} km (95 %)" if P.get('h95') else '—'),
            'max elevation ' + (f"{P['el95'][0]:.0f}–{P['el95'][1]:.0f}° (95 %)" if P.get('el95') else '—'),
            f"closest range ≈ {P['r_min_km']:.0f} km",
            f"carrier at TCA {P['f0_hz'] / 1e6:.6f} MHz",
            f"ΔBIC pass − drift {P['dbic']:+.0f}, σ {P['sigma_hz']:.0f} Hz",
        ]
    lines.append(f"{r.get('above_horizon', 0)} of {r.get('searched', 0)} catalogued orbits above the horizon")
    if r.get('previous'):
        lines.append(f"earlier attribution by orbit shape: {r['previous']['name']}")
    for k in range(0, len(lines), 3):
        fig.text(0.5, 0.475 - 0.021 * (k // 3), '   ·   '.join(lines[k : k + 3]), fontsize=8.2, color='#c9d4e6')

    fig.savefig(Path(out) / name, dpi=110)
    pdf.savefig(fig)
    plt.close(fig)
    return name


def pages(A, res, pdf, out, tag):
    """Overview, one page per unknown signal worth one, then up to BLIND_PAGES pages of the blind check: listed
    satellites located from their Doppler alone, the same method on signals whose answer is known."""
    L = A.get('_locator') or {}
    names = [overview_page(A, res, pdf, out, tag)]
    priv = L.get('priv') or []
    shown = [
        i
        for i in _order(res)
        if res['signals'][i]['verdict'] in ('located', 'uncatalogued', 'ambiguous', 'unexplained')
    ]
    jobs = [
        (res['signals'][i], priv[i] if i < len(priv) else {}, f"{tag}_p13_locator_{res['signals'][i]['n']}.png", None)
        for i in shown[:MAX_PAGES]
    ]
    blind = L.get('blind') or []
    good = sorted((b for b in blind if b[2]['outcome'] == 'correct'), key=lambda b: -b[0]['points'])[:BLIND_PAGES]
    for k, (r, pv, e) in enumerate(good, 1):
        title = f"Blind check {k} · {e['known']['name']} found again from its Doppler alone · {r['f_mhz']:.5f} MHz"
        jobs.append((r, pv, f'{tag}_p13_locator_blind_{k}.png', title))
    for r, pv, name, title in jobs:
        try:
            if signal_page(A, r, pv, pdf, out, name, title):
                names.append(name)
        except Exception:  # a page never costs the report
            import traceback

            traceback.print_exc()
    return names


# -------------------------------------------------------------------------------------------------- rerun
def _session_paths(session, catalog=None):
    session = Path(session)
    ref = session / 'reference'
    qth = ref / 'qth.json' if (ref / 'qth.json').exists() else session.parent / 'qth.json'
    db = ref / 'satdb' if (ref / 'satdb').is_dir() else session.parent / 'satdb'
    found = [p for p in (ref / 'satdb' / 'catalog.json', session.parent / 'catalog' / 'catalog.json') if p.exists()]
    cats = [Path(catalog)] if catalog else found[:1]
    return qth, db, cats


def rerun(signals_json, session, catalog=None, out=None):
    D = json.loads(Path(signals_json).read_text(encoding='utf-8'))
    load = lambda rows: [dict(s, t=np.asarray(s['t'], float), f=np.asarray(s['f'], float)) for s in rows]
    sigs, known = load(D['signals']), load(D.get('known', []))
    t_ref = float(D['t_ref'])
    span = max([float(s['t'][-1]) for s in sigs + known] or [t_ref]) - t_ref
    qth_path, db, cats = _session_paths(session, catalog)
    A = dict(
        t_ref=t_ref,
        timing=dict(span_s=span),
        info=dict(step_hz=(sigs + known)[0]['step_hz'] if sigs + known else 244.0),
        bands=[],
    )
    qth = sd.validate_qth(json.loads(Path(qth_path).read_text(encoding='utf-8')))
    cat = Catalogue(db, cats, t_ref, t_ref + span)
    res = dict(
        available=True,
        reason='',
        signals=[],
        blind=dict(tested=0, entries=[]),
        catalogue=dict(objects=len(cat), excluded_by_age=cat.excluded, **cat.sources),
        basis='re-run ' + datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M UTC'),
    )
    priv = []
    for s in sigs:
        r, p = locate_one(s, cat, qth)
        res['signals'].append(r)
        priv.append(p)
    blind = []
    for s in known:
        r, p = locate_one(s, cat, qth, blind=True)
        e = blind_entry(s, r)
        res['blind']['entries'].append(e)
        blind.append((r, p, e))
    E = res['blind']['entries']
    res['blind'].update(tested=len(E), **{k: sum(e['outcome'] == k for e in E) for k in BLIND_OUTCOMES})
    A['_locator'] = dict(cat=cat, qth=qth, priv=priv, sigs=sigs, known=known, blind=blind)
    if out:
        import matplotlib

        matplotlib.use('Agg')
        from matplotlib.backends.backend_pdf import PdfPages

        out = Path(out)
        out.mkdir(parents=True, exist_ok=True)
        with PdfPages(out / 'locator.pdf') as pdf:
            pages(A, res, pdf, out, 'rerun')
        write_csv(res, out, 'rerun', t_ref)
        (out / 'rerun_locator.json').write_text(json.dumps(public(res, t_ref), indent=1), encoding='utf-8')
    return res, t_ref


def main():
    a = sys.argv[1:]
    if len(a) < 2 or a[0] != 'rerun' or '--session' not in a:
        print(__doc__)
        return 2
    opt = lambda k: a[a.index(k) + 1] if k in a else None
    res, t_ref = rerun(a[1], opt('--session'), opt('--catalog'), opt('--out'))
    print(f"catalogue: {res['catalogue']}")
    B = res['blind']
    print(
        f"blind check: {B['tested']} known satellites, " + ', '.join(f'{k} {B[k]}' for k in BLIND_OUTCOMES if B.get(k))
    )
    for e in B['entries']:
        top = e['top'] or {}
        dt = e['truth_dt_s'] if e['truth_dt_s'] is not None else float('nan')
        print(
            f"   {e['f_mhz']:11.5f} MHz {e['t_start'] - t_ref:7.0f} s {e['points']:4d} pts  known {e['known']['name'][:18]:18s} -> {e['outcome']:28s} "
            f"top {str(top.get('name'))[:18]:18s} truth rank {e['truth_rank']}  share {e['truth_share'] or 0:.2f}  dt {dt:+.1f} s | {e['why'][:90]}"
        )
    for r in res['signals']:
        c = (r.get('candidates') or [{}])[0]
        P = r.get('physics') or {}
        print(
            f"{r['n']:3d} {r['f_mhz']:11.5f} MHz {r['t_start'] - t_ref:7.0f}-{r['t_end'] - t_ref:6.0f} s {r['points']:4d} pts  {r['verdict']:20s} "
            f"{c.get('name', '')[:22]:22s} {100 * c.get('share', 0):5.1f} %  Δχ² {c.get('dchi2_pass', float('nan')):+7.1f}  dt {c.get('dt_s', float('nan')):+6.1f} s  "
            f"σ {P.get('sigma_hz', float('nan')):6.0f} Hz  ΔBIC {P.get('dbic', float('nan')):+7.1f}  | {r.get('why', '')[:110]}"
        )
    return 0


if __name__ == '__main__':
    sys.exit(main())
