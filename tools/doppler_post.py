#!/usr/bin/env python3
"""Doppler post-analysis for analyze_superscan.py (imported, not run directly).

run(A) after superscan_id.identify(A) returns (and stores in A['doppler_post']):

candidates  every Doppler-consistent candidate (track, orbit, guided, stacked). SGP4 at the exact time of every
            measured point gives azimuth, elevation, slant range, range rate, the predicted Doppler and its rate.
            Model: f_obs(t) = f_ref * (1 - rr(t + dt) / c) + offset + drift * (t - t_mid)
              offset   transmitter frequency offset (Hz); drift: oscillator drift during the pass (Hz/s)
              dt       along-track timing of the satellite against its TLE: positive = it is dt seconds ahead
                       (events happen earlier: observed TCA = predicted TCA - dt); x orbital speed = along-track km.
                       Reported only when the data constrain it (rms rises >= 25 % 10 s away and the predicted
                       Doppler moves >= 4 bins across the points); otherwise it trades against the offset.
            The full az/el trace runs from AOS to LOS (geometric horizon, 1 s) with the scanned part, the
            terrain/elevation mask and every measured point. Points along the prediction: with the fitted model,
            each sweep is searched within the Doppler smear of one dwell plus 1 s of timing error (>= 4.5 sigma);
            this follows the steep part near TCA that the rate-gated tracker can lose. Fits use detected points
            only; extremes are reported for both sets. Level against slant range: slope k of level vs
            -20 log10(range) (k = 1 is free-space spreading; antenna pattern, polarisation and fading move it).
extremes    every predicted in-band pass (all eligible downlinks): largest Doppler shift and rate over the whole
            pass and over the scanned part above the mask, the Doppler smear inside one dwell (bins), the
            frequency step between two looks, the tracker gate, the looks in the steep part (|rate| >= half
            its maximum) and a verdict on whether this plan can follow the pass.
fast_tracks observed drifting tracks faster or wider than any LEO pass could produce at their carrier
            (aircraft scatter, LO or interference, not satellites) and the steepest LEO-Doppler-like tracks.
"""

import datetime
import math

import numpy as np

import satdb as sd
import superscan_id as sid
from soapypower import doppler_evidence as de

C = sd.C
V_LEO, R_MIN = 7.6e3, 300e3  # rate bound f v^2 / (c r_min), as analyze_superscan.classify
SEARCH_S = 1500.0  # AOS/LOS search half-window around a pass (LEO passes last < 25 min)
DT_SPAN_S, DT_STEP_S = 90.0, 0.25
EXT_SIGMA = 4.5
MAX_EXTREME_PASSES = 400
STEEP_SWING_BINS = 4  # undersampling of the steep part matters once it spans this many bins
GM = 3.986004418e14


def utc(t):
    return datetime.datetime.fromtimestamp(float(t), datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


def _f(x, digits=3):
    """Finite float rounded for JSON, else None."""
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return round(x, digits) if math.isfinite(x) else None


def evidence(c):
    """Kind and confidence without repeating the kind ('guided (4 sweeps)', 'track strong')."""
    if 'evidence_tier' in c:
        return f"{c['kind']} / {c['evidence_tier']}" + (' / below-horizon model' if c.get('geometry_warning') else '')
    conf = str(c.get('historical_confidence_label', c.get('confidence')) or '')
    return conf if conf.startswith(c['kind']) else f"{c['kind']} {conf}".strip()


def _plural(n, word):
    return f"{n} {word}" if n == 1 else f"{n} {word}{'es' if word.endswith(('s', 'x', 'ch', 'sh')) else 's'}"


def orbital_speed_kms(l2):
    """Mean orbital speed from the TLE mean motion (rev/day): sqrt(GM/a); along-track conversion only."""
    try:
        n = float(l2[52:63]) * 2 * math.pi / 86400
        a = (GM / n**2) ** (1 / 3)
        return math.sqrt(GM / a) / 1e3
    except (ValueError, ZeroDivisionError):
        return float('nan')


def geometry(elements, qth, t):
    """az, el, range, range rate, its time derivative and the mask at unix times t (sorted, >= 2 samples)."""
    t = np.asarray(t, float)
    el, az, rng, rr = sd.topo(elements['l1'], elements['l2'], t, qth)
    drr = np.gradient(rr, t) if len(t) > 1 else np.zeros_like(rr)
    return dict(t=t, el=el, az=az, rng=rng, rr=rr, drr=drr, mask=np.asarray(sd.mask_deg(qth, az), float))


def full_pass(elements, qth, t_anchor):
    """The whole pass around t_anchor at 1 s: AOS to LOS above the geometric horizon, with TCA (range rate through
    zero), the highest point and az/el at AOS, TCA and LOS. None when the satellite is not up near t_anchor."""
    coarse = np.arange(t_anchor - SEARCH_S, t_anchor + SEARCH_S + 1, 10.0)
    el = np.nan_to_num(sd.topo(elements['l1'], elements['l2'], coarse, qth)[0], nan=-90.0)
    up = el > 0
    if not up.any():
        return None
    k0 = int(np.argmin(np.abs(coarse - t_anchor)))
    ups = np.flatnonzero(up)
    k = int(ups[np.argmin(np.abs(ups - k0))])
    if abs(coarse[k] - t_anchor) > 900:
        return None
    a = b = k
    while a > 0 and up[a - 1]:
        a -= 1
    while b < len(up) - 1 and up[b + 1]:
        b += 1
    g = geometry(elements, qth, np.arange(coarse[max(a - 1, 0)], coarse[min(b + 1, len(coarse) - 1)] + 0.5, 1.0))
    above = np.flatnonzero(np.nan_to_num(g['el'], nan=-90) >= 0)
    if len(above) < 2:
        return None
    sel = slice(int(above[0]), int(above[-1]) + 1)
    g = {k_: v[sel] for k_, v in g.items()}
    rr = g['rr']
    cross = np.flatnonzero((rr[:-1] <= 0) & (rr[1:] > 0))
    if len(cross):
        i = int(cross[0])
        tca = float(g['t'][i] + (g['t'][i + 1] - g['t'][i]) * (-rr[i]) / (rr[i + 1] - rr[i]))
    else:
        tca = float(g['t'][int(np.nanargmin(g['rng']))])
    j = int(np.nanargmax(g['el']))
    at = lambda x: dict(
        utc=utc(x),
        t=float(x),
        az=_f(np.interp(x, g['t'], np.unwrap(np.radians(g['az']))) * 180 / math.pi % 360, 1),  # noqa: E731
        el=_f(np.interp(x, g['t'], g['el']), 1),
    )
    g.update(
        aos=at(g['t'][0]),
        los=at(g['t'][-1]),
        tca=at(tca),
        max_el=_f(g['el'][j], 2),
        t_max_el=float(g['t'][j]),
        truncated=bool(a == 0 or b == len(up) - 1),
        tca_inside=bool(len(cross) > 0),
    )
    return g


def _track_points(A, item):
    for Bd in A['bands']:
        for tr in Bd['tracks']:
            i = tr.get('id')
            if (
                i
                and i.get('norad') == item['norad']
                and abs(tr['f_median_hz'] / 1e6 - item['f_mhz']) < 1e-6
                and abs(tr['t_start_s'] - item['t_start_s']) < 1e-6
            ):
                t, f = tr['points']
                lv = np.asarray(tr.get('levels', np.full(len(t), np.nan)), float)
                return np.asarray(t, float) + A['t_ref'], np.asarray(f, float), lv, tr
    return np.array([]), np.array([]), np.array([]), None


def points_for(A, item):
    """Measured (t_unix, f_hz, level_db) of one candidate and the source track (if any)."""
    if item['kind'] in ('track', 'orbit'):
        return _track_points(A, item)
    if item['kind'] == 'guided':
        h = item.get('hits') or []
        lv = item.get('hit_levels_db') or [np.nan] * len(h)
        return (
            np.array([x[0] for x in h], float) + A['t_ref'],
            np.array([x[1] for x in h], float),
            np.array(lv, float),
            None,
        )
    return np.array([]), np.array([]), np.array([]), None


def _model(fp, f_ref, offset, drift, dt, t_mid):
    """Predicted received frequency and its rate at t (unix), with the fitted transmitter terms."""

    def f(t):
        t = np.asarray(t, float)
        return (
            f_ref * (1 - np.interp(t + dt, fp['t'], fp['rr'], left=np.nan, right=np.nan) / C)
            + offset
            + drift * (t - t_mid)
        )

    def rate(t):
        return -f_ref * np.interp(np.asarray(t, float) + dt, fp['t'], fp['drr'], left=np.nan, right=np.nan) / C + drift

    return f, rate


def along_prediction(A, fp, model, rate, existing, f_center):
    """Per-sweep peaks along the fitted model (Doppler smear of one dwell + 1 s timing tolerance, >= EXT_SIGMA)."""
    dwell = A['timing'].get('dwell_s') or 0.5
    period = A['timing']['sweep_period_s']
    for Bd in A['bands']:
        b = Bd['band']
        if not (b['lo_hz'] - 20e3 <= f_center <= b['hi_hz'] + 20e3):
            continue
        c = sid._band_cache(Bd)
        m0, s0 = c['thr_base']
        thr = m0 + EXT_SIGMA * s0
        step = c['step']
        best = {}
        for cols, t in c['groups']:
            tt = np.nan_to_num(t, nan=-1.0)
            el = np.interp(tt, fp['t'], fp['el'], left=-90, right=-90)
            mask = np.interp(tt, fp['t'], fp['mask'], left=90, right=90)
            rows = np.flatnonzero(np.isfinite(t) & (el > np.maximum(mask, 0)))
            if not len(rows):
                continue
            fm = model(t[rows])
            tol = 3 * step + 0.5 * np.abs(rate(t[rows])) * dwell + np.abs(rate(t[rows])) * 1.0
            fsrc = c['fsrc'][cols]
            for r, f_, tl in zip(rows, fm, tol):
                if not np.isfinite(f_):
                    continue
                sel = cols[(fsrc >= f_ - tl) & (fsrc <= f_ + tl)]
                sel = sel[np.isfinite(c['D'][r, sel])]
                if not len(sel):
                    continue
                j = int(sel[np.argmax(c['D'][r, sel])])
                v = float(c['D'][r, j])
                if v > thr and (r not in best or v > best[r][2]):
                    best[r] = (float(t[r]), float(c['fsrc'][j]), v)
        hits = [best[r] for r in sorted(best)]
        if len(existing):
            hits = [h for h in hits if np.min(np.abs(existing - h[0])) > 0.5 * period]
        return hits, thr
    return [], None


def _fit_time_shift(t, f, fp, f_ref, step, t_mid):
    """Joint fit of timing dt, offset and drift: for every trial dt the offset and drift are solved by least squares.
    The Doppler-shape change from dt (proportional to the Doppler rate, largest at TCA) separates from a linear drift."""
    dts = np.arange(-DT_SPAN_S, DT_SPAN_S + DT_STEP_S / 2, DT_STEP_S)
    rms = np.full(len(dts), np.nan)
    sols = [None] * len(dts)
    X = np.vstack([np.ones_like(t), t - t_mid]).T if len(t) >= 4 and np.ptp(t) > 0 else np.ones((len(t), 1))
    for k, dt in enumerate(dts):
        p = f_ref * (1 - np.interp(t + dt, fp['t'], fp['rr'], left=np.nan, right=np.nan) / C)
        d = f - p
        if not np.isfinite(d).all():
            continue
        sol = np.linalg.lstsq(X, d, rcond=None)[0]
        rms[k] = float(np.sqrt(np.mean((d - X @ sol) ** 2)))
        sols[k] = sol
    if not np.isfinite(rms).any():
        return None
    k = int(np.nanargmin(rms))
    pred = f_ref * (1 - np.interp(t, fp['t'], fp['rr']) / C)
    span = float(np.ptp(pred))
    side = [
        rms[j] for j in (k - int(10 / DT_STEP_S), k + int(10 / DT_STEP_S)) if 0 <= j < len(rms) and np.isfinite(rms[j])
    ]
    constrained = bool(
        span >= 4 * step and 0 < k < len(rms) - 1 and side and min(side) >= 1.25 * max(rms[k], 0.25 * step)
    )
    sol = sols[k]
    return dict(
        dt_s=float(dts[k]),
        rms_hz=float(rms[k]),
        rms_at_zero_hz=float(rms[int(np.argmin(np.abs(dts)))]),
        constrained=constrained,
        curve=(dts, rms),
        predicted_span_hz=span,
        offset_hz=float(sol[0]),
        drift_hz_s=float(sol[1]) if len(sol) > 1 else 0.0,
    )


def _rates(t, f, period):
    """Observed Doppler rate (Hz/s): slope of a local straight-line fit over the points within +-1.6 sweeps of each
    point (3 looks when every sweep has one); where fewer than 3 points are that close, the slope between two
    neighbours no more than 2.5 sweeps apart. The local fit keeps one noisy frequency from posing as an extreme."""
    o = np.argsort(t)
    t, f = t[o], f[o]
    tm, r = [], []
    for k in range(len(t)):
        near = np.abs(t - t[k]) <= 1.6 * period
        if near.sum() >= 3 and np.ptp(t[near]) > 0:
            tm.append(float(np.mean(t[near])))
            r.append(float(np.polyfit(t[near] - t[k], f[near], 1)[0]))
    if not r:
        dt = np.diff(t)
        ok = (dt > 0.2 * period) & (dt <= 2.5 * period)
        return (t[:-1][ok] + dt[ok] / 2), (np.diff(f)[ok] / dt[ok])
    return np.array(tm), np.array(r)


def _level_vs_range(lv, rng):
    ok = np.isfinite(lv) & np.isfinite(rng)
    if ok.sum() < 8:
        return None
    x = -20 * np.log10(rng[ok] / 1e3)
    if np.ptp(x) < 3:
        return None
    A_ = np.vstack([x, np.ones_like(x)]).T
    sol, res, *_ = np.linalg.lstsq(A_, lv[ok], rcond=None)
    k, a = sol
    resid = lv[ok] - (a + k * x)
    se = float(np.sqrt(np.sum(resid**2) / max(1, ok.sum() - 2) / np.sum((x - x.mean()) ** 2)))
    return dict(
        slope=float(k),
        slope_se=float(se),
        intercept_db=float(a),
        points=int(ok.sum()),
        range_span_db=float(np.ptp(x)),
        corr=float(np.corrcoef(x, lv[ok])[0, 1]) if np.std(lv[ok]) > 0 else 0.0,
    )


def analyse_candidate(A, item):
    O = A['_orbit']
    elements = O['tles'].get(int(item['norad']))
    step = A['info']['step_hz']
    period = A['timing']['sweep_period_s']
    out = dict(
        norad=item['norad'],
        name=item['name'],
        kind=item['kind'],
        historical_confidence_label=item['confidence'],
        confidence_basis=de.CONFIDENCE_BASIS,
        band=item['band'],
        transmitter=item.get('transmitter'),
        mode=item.get('mode'),
        f_tx_hz=item.get('f_tx_hz'),
    )
    if not elements:
        out['note'] = 'no orbital elements for this satellite'
        return out, None
    t, f, lv, tr = points_for(A, item)
    o = np.argsort(t)
    t, f, lv = t[o], f[o], lv[o]
    anchor = float(np.median(t)) if len(t) else A['t_ref'] + (item['t_start_s'] + item['t_end_s']) / 2
    fp = full_pass(elements, O['qth'], anchor)
    if fp is None:
        out['note'] = 'satellite below the horizon at the measured times'
        return out, None
    f_ref = float(item['f_tx_hz']) if item.get('f_tx_hz') else float(np.median(f))
    out['f_ref_hz'] = f_ref
    out['f_ref_basis'] = 'listed downlink' if item.get('f_tx_hz') else 'observed centre (no listed downlink)'
    v_kms = orbital_speed_kms(elements['l2'])
    out['pass'] = dict(
        aos=fp['aos'],
        tca=fp['tca'],
        los=fp['los'],
        max_el_deg=fp['max_el'],
        duration_s=_f(fp['t'][-1] - fp['t'][0], 1),
        truncated=fp['truncated'],
        tca_inside=fp['tca_inside'],
        orbital_speed_kms=_f(v_kms, 3),
    )
    t_mid = float(np.median(t)) if len(t) else anchor
    offset = float(item.get('offset_hz') or 0.0)
    drift = 0.0
    dt_fit = None
    fit = dict(points=int(len(t)))
    if len(t):
        G = geometry(elements, O['qth'], t) if len(t) > 1 else None
        if G is None:
            G = {k_: np.interp(t, fp['t'], fp[k_]) for k_ in ('el', 'az', 'rng', 'rr', 'drr', 'mask')}
        pred0 = f_ref * (1 - G['rr'] / C)
        d = f - pred0
        offset = float(np.median(d))
        rms0 = float(np.sqrt(np.mean((d - offset) ** 2)))
        fit.update(offset_hz=offset, rms_offset_only_hz=rms0)
        if len(t) >= 4 and np.ptp(t) > 0:
            b, a = np.polyfit(t - t_mid, d, 1)
            r1 = d - (a + b * (t - t_mid))
            drift, offset = float(b), float(a)
            fit.update(
                offset_hz=offset,
                drift_hz_s=drift,
                drift_hz_per_pass=drift * float(np.ptp(t)),
                rms_hz=float(np.sqrt(np.mean(r1**2))),
            )
        if len(t) >= 5:
            dt_fit = _fit_time_shift(t, f, fp, f_ref, step, t_mid)
        if dt_fit and dt_fit['constrained']:
            fit.update(
                rms_without_timing_hz=fit.get('rms_hz', rms0),
                offset_hz=dt_fit['offset_hz'],
                drift_hz_s=dt_fit['drift_hz_s'],
                drift_hz_per_pass=dt_fit['drift_hz_s'] * float(np.ptp(t)),
                rms_hz=dt_fit['rms_hz'],
            )
            offset, drift = dt_fit['offset_hz'], dt_fit['drift_hz_s']
        model_t = _model(fp, f_ref, offset, drift, dt_fit['dt_s'] if dt_fit and dt_fit['constrained'] else 0.0, t_mid)[
            0
        ](t)
        out['_points'] = dict(
            t=t,
            f=f,
            level=lv,
            az=G['az'],
            el=G['el'],
            rng=G['rng'],
            rr=G['rr'],
            mask=G['mask'],
            f_model=model_t,
            resid=d - np.median(d),
            resid_drift=f - model_t,
            doppler=-f_ref * G['rr'] / C,
            rate_pred=-f_ref * G['drr'] / C,
        )
        out['measured'] = dict(
            t_first_utc=utc(t[0]),
            t_last_utc=utc(t[-1]),
            el_min_deg=_f(np.min(G['el']), 1),
            el_max_deg=_f(np.max(G['el']), 1),
            az_first_deg=_f(G['az'][0], 1),
            az_last_deg=_f(G['az'][-1], 1),
            range_min_km=_f(np.min(G['rng']) / 1e3, 1),
            range_max_km=_f(np.max(G['rng']) / 1e3, 1),
            below_mask_points=int(np.sum(G['el'] <= G['mask'])),
        )
    if dt_fit:
        fit['time_offset'] = dict(
            dt_s=_f(dt_fit['dt_s'], 2),
            rms_hz=_f(dt_fit['rms_hz'], 1),
            rms_at_zero_hz=_f(dt_fit['rms_at_zero_hz'], 1),
            constrained=dt_fit['constrained'],
            along_track_km=_f(dt_fit['dt_s'] * v_kms, 2) if dt_fit['constrained'] else None,
            predicted_span_hz=_f(dt_fit['predicted_span_hz'], 0),
        )
        if dt_fit['constrained']:
            fit['tca_observed_utc'] = utc(fp['tca']['t'] - dt_fit['dt_s'])
    if tr is not None and tr.get('tca_observed') and tr.get('tca_s') is not None:
        fit['tca_s_curve_utc'] = utc(tr['tca_s'] + A['t_ref'])
        fit['tca_s_curve_minus_predicted_s'] = _f(tr['tca_s'] + A['t_ref'] - fp['tca']['t'], 1)
    out['fit'] = {k_: (_f(v, 3) if isinstance(v, float) else v) for k_, v in fit.items()}
    dt_used = dt_fit['dt_s'] if dt_fit and dt_fit['constrained'] else 0.0
    model, rate = _model(fp, f_ref, offset, drift, dt_used, t_mid)
    ext, thr = along_prediction(A, fp, model, rate, t, float(np.nanmedian(model(fp['t']))))
    te = np.array([h[0] for h in ext], float)
    fe = np.array([h[1] for h in ext], float)
    le = np.array([h[2] for h in ext], float)
    if len(te):
        Ge = (
            geometry(elements, O['qth'], te)
            if len(te) > 1
            else {k_: np.interp(te, fp['t'], fp[k_]) for k_ in ('el', 'az', 'rng', 'rr', 'drr', 'mask')}
        )
        out['_extension'] = dict(
            t=te,
            f=fe,
            level=le,
            az=Ge['az'],
            el=Ge['el'],
            rng=Ge['rng'],
            rr=Ge['rr'],
            mask=Ge['mask'],
            f_model=model(te),
            resid=fe - model(te),
            doppler=-f_ref * Ge['rr'] / C,
            rate_pred=rate(te) - drift,
        )
    out['along_prediction'] = dict(
        points=int(len(te)),
        threshold_db=_f(thr, 3),
        sigma=EXT_SIGMA,
        rms_hz=_f(np.sqrt(np.mean((fe - model(te)) ** 2)), 1) if len(te) else None,
        tca_distance_s=_f(np.min(np.abs(te - (fp['tca']['t'] - dt_used))), 1) if len(te) else None,
    )
    out['extremes'] = _candidate_extremes(A, fp, f_ref, offset, out, period)
    lvr = None
    if len(t):
        lv_all = out['_points']['level']
        lvr = _level_vs_range(lv_all, out['_points']['rng'])
    out['level_vs_range'] = {k_: (_f(v, 3) if isinstance(v, float) else v) for k_, v in lvr.items()} if lvr else None
    out['_fp'] = fp
    out['_dt_curve'] = dt_fit['curve'] if dt_fit else None
    out['_model'] = (model, rate)
    out['_fitctx'] = dict(
        t_mid=t_mid,
        f_ref=f_ref,
        offset=offset,
        drift=drift,
        dt=dt_used,
        dt_best=dt_fit['dt_s'] if dt_fit else 0.0,
        free=3 if dt_fit and dt_fit['constrained'] else (2 if len(t) >= 4 and np.ptp(t) > 0 else 1),
    )
    return out, fp


def _candidate_extremes(A, fp, f_ref, offset, out, period):
    dop = -f_ref * fp['rr'] / C
    rate = -f_ref * fp['drr'] / C
    t0, t1 = A['t_ref'], A['t_ref'] + A['timing']['span_s']
    scan = (fp['t'] >= t0) & (fp['t'] <= t1) & (fp['el'] > np.maximum(fp['mask'], 0))
    res = dict(
        pass_max_doppler_hz=_f(np.max(np.abs(dop)), 0),
        pass_max_rate_hz_s=_f(np.max(np.abs(rate)), 2),
        pass_max_rate_utc=utc(fp['t'][int(np.argmax(np.abs(rate)))]),
        pass_max_rate_el_deg=_f(fp['el'][int(np.argmax(np.abs(rate)))], 1),
    )
    if scan.any():
        k = int(np.argmax(np.where(scan, np.abs(rate), -1)))
        res.update(
            scanned_max_doppler_hz=_f(np.max(np.abs(dop[scan])), 0),
            scanned_max_rate_hz_s=_f(abs(rate[k]), 2),
            scanned_max_rate_el_deg=_f(fp['el'][k], 1),
        )
    for key, src in (('detected', out.get('_points')), ('with_along_prediction', None)):
        if key == 'with_along_prediction':
            parts = [x for x in (out.get('_points'), out.get('_extension')) if x]
            if not parts:
                continue
            src = {k_: np.concatenate([p[k_] for p in parts]) for k_ in ('t', 'f', 'el', 'az')}
        if not src or not len(src['t']):
            continue
        d_obs = src['f'] - offset - f_ref
        j = int(np.argmax(np.abs(d_obs)))
        tm, r = _rates(src['t'], src['f'], period)
        e = dict(
            max_doppler_hz=_f(d_obs[j], 0),
            at_utc=utc(src['t'][j]),
            at_el_deg=_f(src['el'][j], 1),
            at_az_deg=_f(src['az'][j], 1),
            points=int(len(src['t'])),
            doppler_span_hz=_f(np.ptp(src['f']), 0),
        )
        if len(r):
            q = int(np.argmax(np.abs(r)))
            e.update(
                max_rate_hz_s=_f(r[q], 2),
                max_rate_utc=utc(tm[q]),
                max_rate_el_deg=_f(np.interp(tm[q], fp['t'], fp['el']), 1),
                predicted_rate_there_hz_s=_f(np.interp(tm[q], fp['t'], rate), 2),
            )
        res[key] = e
    return res


def extremes(A):
    """Doppler extremes and sampling of every predicted in-band pass (all eligible downlinks)."""
    O = A['_orbit']
    step = A['info']['step_hz']
    period = A['timing']['sweep_period_s']
    dwell = A['timing'].get('dwell_s') or 0.5
    t0, t1 = A['t_ref'], A['t_ref'] + A['timing']['span_s']
    heard = {p['norad'] for p in A['id'].get('passes', []) if p.get('heard')}
    rows = []
    for p in O['preds'][:MAX_EXTREME_PASSES]:
        if not sd.eligible_satellite(p):
            continue
        txs = []
        for x in p['transmitters']:
            if sd.eligible_transmitter(x) and all(abs(x['f_hz'] - y['f_hz']) > 5e3 for y in txs):
                txs.append(x)
        elements = O['tles'].get(int(p['norad']))
        if not txs or not elements:
            continue
        fp = full_pass(elements, O['qth'], p['t_max_el'])
        if fp is None:
            continue
        O.setdefault('full_passes', {})[int(p['norad'])] = fp
        scan = (fp['t'] >= t0) & (fp['t'] <= t1) & (fp['el'] > np.maximum(fp['mask'], 0))
        for x in txs[:4]:
            f = x['f_hz']
            dop = -f * fp['rr'] / C
            rate = -f * fp['drr'] / C
            bound = f * V_LEO**2 / (C * R_MIN)
            gate = 3 * step + bound * period * 0.35
            k = int(np.argmax(np.abs(rate)))
            row = dict(
                norad=p['norad'],
                name=p['name'],
                f_mhz=f / 1e6,
                mode=x.get('mode', ''),
                heard=p['norad'] in heard,
                max_el_deg=fp['max_el'],
                aos_utc=fp['aos']['utc'],
                tca_utc=fp['tca']['utc'],
                los_utc=fp['los']['utc'],
                pass_max_doppler_khz=float(np.max(np.abs(dop)) / 1e3),
                pass_max_rate_hz_s=float(abs(rate[k])),
                pass_max_rate_el_deg=float(fp['el'][k]),
                rate_bound_hz_s=float(bound),
                tracker_gate_hz=float(gate),
                scanned_s=float(scan.sum()),
            )
            if scan.any():
                rs = np.abs(rate[scan])
                q = int(np.argmax(rs))
                mx = float(rs[q])
                steep_mask = rs >= 0.5 * mx
                steep = float(np.sum(steep_mask))
                swing = float(np.sum(rs[steep_mask]))  # Doppler change across the steep part (1 s grid)
                row.update(
                    scanned_max_doppler_khz=float(np.max(np.abs(dop[scan])) / 1e3),
                    scanned_max_rate_hz_s=mx,
                    scanned_max_rate_el_deg=float(fp['el'][scan][q]),
                    smear_bins=mx * dwell / step,
                    smear_loss_db=10 * math.log10(max(1.0, mx * dwell / step)),
                    step_per_look_khz=mx * period / 1e3,
                    looks_in_steep_part=steep / period,
                    steep_swing_khz=swing / 1e3,
                    tca_scanned=bool(np.any(scan & (np.abs(fp['t'] - fp['tca']['t']) <= period))),
                )
                v, short = [], []
                if mx * period > gate:
                    v.append(f'exceeds the tracker gate ({mx * period / 1e3:.1f} kHz per look > {gate / 1e3:.1f} kHz)')
                    short.append(f'gate {mx * period / 1e3:.1f}>{gate / 1e3:.1f} kHz')
                if mx * dwell > step:
                    v.append(
                        f'smeared over {mx * dwell / step:.1f} bins in one dwell (-{10 * math.log10(mx * dwell / step):.1f} dB on a carrier)'
                    )
                    short.append(f'smear {mx * dwell / step:.1f} bins')
                # the S-curve shape is only at risk when the steep part moves the carrier by several bins
                if steep / period < 3 and swing >= STEEP_SWING_BINS * step:
                    v.append(f'steep part sampled {steep / period:.1f} times')
                    short.append(f'steep {steep / period:.1f} looks')
                row['verdict'] = '; '.join(v) if v else 'trackable'
                row['verdict_short'] = ' · '.join(short) if short else 'trackable'
            else:
                row['verdict'] = 'not above the mask during the scan'
                row['verdict_short'] = 'below mask'
            rows.append(row)
    rows.sort(key=lambda r: -r.get('scanned_max_rate_hz_s', -1))
    return rows


def fast_tracks(A):
    """Observed drifting tracks beyond the LEO bounds of their carrier, and the steepest LEO-Doppler-like tracks."""
    out = []
    for Bd in A['bands']:
        for tr in Bd['tracks']:
            if tr['kind'] == 'stable':
                continue
            over_rate = abs(tr['rate_peak_hz_s']) > 1.15 * tr['rate_bound_hz_s']
            over_shift = abs(tr['shift_hz']) > tr['shift_bound_hz']
            if tr['kind'] == 'doppler' or over_rate or over_shift:
                out.append(
                    dict(
                        band=Bd['band']['name'],
                        kind=tr['kind'],
                        f_mhz=tr['f_median_hz'] / 1e6,
                        t_start_s=tr['t_start_s'],
                        t_end_s=tr['t_end_s'],
                        shift_hz=tr['shift_hz'],
                        rate_peak_hz_s=tr['rate_peak_hz_s'],
                        rate_bound_hz_s=tr['rate_bound_hz_s'],
                        shift_bound_hz=tr['shift_bound_hz'],
                        beyond_leo=bool(over_rate or over_shift),
                        rising=bool(tr['shift_hz'] > 0),
                        identified=(tr.get('id') or {}).get('name'),
                    )
                )
    out.sort(key=lambda r: (not r['beyond_leo'], -abs(r['rate_peak_hz_s'])))
    return out


def run(A):
    res = dict(available=False, reason='', candidates=[], extremes=[], fast_tracks=fast_tracks(A))
    A['doppler_post'] = res
    I = A.get('id') or {}
    if not I.get('available') or '_orbit' not in A:
        res['reason'] = 'identification not available: ' + str(I.get('reason') or 'not run')
        return res
    res['available'] = True
    for item in I.get('ids', []):
        if item['confidence'] == 'frequency-only' or item['kind'] not in ('track', 'orbit', 'guided', 'stacked'):
            continue
        r, _ = analyse_candidate(A, item)
        res['candidates'].append(r)
    tracks = [
        dict(t, points=(np.asarray(t['points'][0]) + A['t_ref'], t['points'][1]))
        for b in A['bands']
        for t in b.get('tracks', [])
        if t.get('points') is not None
    ]
    for c in res['candidates']:
        c.update(de.assess_candidate(c, tracks, A['info']['step_hz']))
    res['evidence_gates'] = dict(de.GATES)
    res['control_scope'] = 'dependent time-shift checks; eligible comparisons only; no calibrated p-value or FDR'
    res['evidence_tiers'] = {
        tier: sum(c['evidence_tier'] == tier for c in res['candidates'])
        for tier in sorted({c['evidence_tier'] for c in res['candidates']})
    }
    res['extremes'] = extremes(A)
    return res


def public(res):
    """JSON-ready copy without arrays and private model objects."""
    return dict(
        {k: v for k, v in res.items() if k != 'candidates'},
        candidates=[{k: v for k, v in c.items() if not k.startswith('_')} for c in res['candidates']],
    )


# ------------------------------------------------------------------------------------------------ report pages
def _sky(ax, qth, fp, A, points, extension, cmap, vmin, vmax):
    """Polar sky plot: north up, east right, zenith at the centre; mask shaded; whole pass, scanned part, points."""
    import analyze_hopscan as ah

    ax.set_theta_zero_location('N')
    ax.set_theta_direction(-1)
    ax.set_ylim(
        *de.elevation_limits(fp['el'], (points or {}).get('el', []), (extension or {}).get('el', []), polar=True)
    )
    ax.set_yticks([0, 30, 60, 90])
    ax.set_yticklabels(['90°', '60°', '30°', '0°'], fontsize=8, color='#8fa0bd')
    ax.set_xticks(np.radians([0, 45, 90, 135, 180, 225, 270, 315]))
    ax.set_xticklabels(['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'], fontsize=9)
    ax.set_facecolor(ah.PANEL)
    ax.grid(color=ah.GRID, lw=0.6)
    azg = np.arange(0, 361, 1.0)
    mk = np.clip(np.asarray(sd.mask_deg(qth, azg), float), 0, 90)
    ax.fill_between(np.radians(azg), 90 - mk, 90, color='#5a4a2a', alpha=0.55, lw=0, label='mask')
    th = np.radians(fp['az'])
    ax.plot(th, 90 - fp['el'], color='#8fa0bd', lw=1.0, alpha=0.8)
    scan = (fp['t'] >= A['t_ref']) & (fp['t'] <= A['t_ref'] + A['timing']['span_s'])
    ax.plot(np.where(scan, th, np.nan), np.where(scan, 90 - fp['el'], np.nan), color=ah.C2, lw=2.4, alpha=0.9)
    for key, label in (('aos', 'AOS'), ('tca', 'TCA'), ('los', 'LOS')):
        e = fp[key]
        if e['az'] is not None and e['el'] is not None:
            ax.plot(np.radians(e['az']), 90 - e['el'], 'o' if key == 'tca' else 's', ms=5, color='w', mfc='none')
            ax.annotate(
                f"{label} {e['utc'][11:19]}",
                (np.radians(e['az']), 90 - e['el']),
                xytext=(4, 4),
                textcoords='offset points',
                fontsize=7.5,
                color='#c9d4e6',
            )
    if points is not None:
        sc = ax.scatter(
            np.radians(points['az']),
            90 - points['el'],
            c=np.nan_to_num(points['level'], nan=vmin),
            cmap=cmap,
            vmin=vmin,
            vmax=vmax,
            s=16,
            zorder=5,
            edgecolors='none',
        )
    else:
        sc = None
    if extension is not None:
        ax.scatter(
            np.radians(extension['az']),
            90 - extension['el'],
            s=18,
            facecolors='none',
            edgecolors=ah.C1,
            lw=0.8,
            zorder=4,
        )
    return sc


def candidate_page(A, c, pdf, out, tag, index):
    import analyze_hopscan as ah
    import matplotlib.pyplot as plt

    fp, pts, ext = c['_fp'], c.get('_points'), c.get('_extension')
    model, rate = c['_model']
    t_ref, span = A['t_ref'], A['timing']['span_s']
    P = c['pass']
    tx = ' '.join(x for x in (c.get('transmitter'), c.get('mode')) if x and x != 'UNKNOWN')
    fig = ah.page(
        pdf,
        f"Doppler post-analysis · {c['name']} ({c['norad']})",
        f"{evidence(c)} · {tx + ' · ' if tx else ''}reference {c['f_ref_hz'] / 1e6:.6f} MHz ({c['f_ref_basis']})",
    )
    fig.text(
        0.04,
        0.885,
        f"AOS {P['aos']['utc'][11:]} UTC az {P['aos']['az']}° · TCA {P['tca']['utc'][11:]} UTC az {P['tca']['az']}° el {P['tca']['el']}° · "
        f"LOS {P['los']['utc'][11:]} UTC az {P['los']['az']}° · max el {P['max_el_deg']}° · {P['duration_s']:.0f} s"
        + (' · pass truncated by the search window' if P.get('truncated') else ''),
        fontsize=10,
        color='#8fa0bd',
        va='top',
    )
    cmap = plt.get_cmap('plasma')
    lv = pts['level'] if pts is not None else np.array([])
    vmin, vmax = (float(np.nanmin(lv)), float(np.nanmax(lv))) if np.isfinite(lv).any() else (0.0, 1.0)
    if vmax - vmin < 0.5:
        vmax = vmin + 0.5
    ts = fp['t'] - t_ref
    ax = fig.add_axes([0.06, 0.55, 0.5, 0.31])
    ax.axvspan(0, span, color='#ffffff0d', lw=0)
    ax.plot(
        ts,
        (model(fp['t']) - c['f_ref_hz']) / 1e3,
        color='#8fa0bd',
        lw=1.0,
        label='SGP4 Doppler + fitted offset/drift (whole pass)',
    )
    if pts is not None:
        sc = ax.scatter(
            pts['t'] - t_ref,
            (pts['f'] - c['f_ref_hz']) / 1e3,
            c=np.nan_to_num(pts['level'], nan=vmin),
            cmap=cmap,
            vmin=vmin,
            vmax=vmax,
            s=14,
            zorder=5,
            label='detected',
        )
        cb = fig.colorbar(sc, cax=fig.add_axes([0.565, 0.55, 0.007, 0.31]))
        cb.ax.set_title('dB', fontsize=7, color='#8fa0bd')
        cb.ax.tick_params(labelsize=7)
    if ext is not None:
        ax.scatter(
            ext['t'] - t_ref,
            (ext['f'] - c['f_ref_hz']) / 1e3,
            s=18,
            facecolors='none',
            edgecolors=ah.C1,
            lw=0.8,
            zorder=4,
            label='along the prediction',
        )
    ax.axvline(P['tca']['t'] - t_ref, color=ah.C2, ls='--', lw=0.8, label='predicted TCA')
    if c['fit'].get('tca_observed_utc'):
        ax.axvline(
            P['tca']['t'] - t_ref - c['fit']['time_offset']['dt_s'], color=ah.C4, ls=':', lw=1.0, label='observed TCA'
        )
    ax.set_ylabel('received − reference (kHz)')
    ax.tick_params(labelbottom=False)
    ax.legend(fontsize=7.5, loc='upper right', framealpha=0.3)
    pad = max(20.0, 0.04 * (ts[-1] - ts[0]))
    ax.set_xlim(ts[0] - pad, ts[-1] + pad)  # the pass itself; the scan window is shaded
    ar = fig.add_axes([0.06, 0.32, 0.5, 0.2], sharex=ax)
    step = A['info']['step_hz']
    ar.axhspan(-step, step, color='#ffffff10', lw=0)
    if pts is not None:
        ar.scatter(pts['t'] - t_ref, pts['resid'], s=8, color='#8fa0bd', label='offset only, dt = 0')
        ar.scatter(pts['t'] - t_ref, pts['resid_drift'], s=10, color=ah.C1, label='full model')
    if ext is not None:
        ar.scatter(
            ext['t'] - t_ref,
            ext['resid'],
            s=14,
            facecolors='none',
            edgecolors=ah.C2,
            lw=0.7,
            label='along the prediction',
        )
    ar.set_ylabel('residual (Hz)')
    ar.tick_params(labelbottom=False)
    if ar.get_legend_handles_labels()[0]:
        ar.legend(fontsize=7, loc='upper right', ncol=3, framealpha=0.3)
    ag = fig.add_axes([0.06, 0.08, 0.5, 0.21], sharex=ax)
    ag.plot(ts, fp['el'], color=ah.C2, lw=1.3, label='elevation')
    ag.plot(ts, fp['mask'], color=ah.C2, lw=0.8, ls=':', label='mask')
    ag.set_ylim(*de.elevation_limits(fp['el'], pts['el'] if pts else [], ext['el'] if ext else []))
    ag.axhline(0, color='#ff9f43', lw=0.8)
    ag.set_ylabel('elevation (°)')
    ag.set_xlabel('seconds since scan start (shaded: scan window)')
    az2 = ag.twinx()
    az2.plot(ts, fp['az'], '.', ms=1.2, color=ah.C5)
    az2.set_ylim(0, 360)
    az2.set_yticks([0, 90, 180, 270, 360])
    az2.set_ylabel('azimuth (°)', color=ah.C5)
    az2.grid(False)
    ag.legend(fontsize=7.5, loc='upper left', framealpha=0.3)
    sky = fig.add_axes([0.6, 0.42, 0.24, 0.43], projection='polar')
    _sky(sky, A['_orbit']['qth'], fp, A, pts, ext, cmap, vmin, vmax)
    F = c['fit']
    T = F.get('time_offset') or {}
    X = c['extremes']
    lines = [
        f"Evidence: {c.get('evidence_tier', 'unassessed')} | {c.get('geometry_warning') or 'stored geometry; no identity verification'}",
        f"{_plural(F.get('points', 0), 'point')} detected · {c['along_prediction']['points']} along the prediction (≥{EXT_SIGMA}σ)",
    ]
    if 'offset_hz' in F:
        lines.append(
            f"offset {F['offset_hz']:+.0f} Hz · drift {F.get('drift_hz_s', 0):+.2f} Hz/s · rms {F.get('rms_hz', F.get('rms_offset_only_hz', 0)):.0f} Hz (offset only {F.get('rms_offset_only_hz', 0):.0f})"
        )
    if T:
        lines.append(
            f"timing dt {T['dt_s']:+.2f} s"
            + (
                f" → {T['along_track_km']:+.2f} km along track, TCA {F['tca_observed_utc'][11:]}"
                if T['constrained']
                else ' (not constrained by these points)'
            )
        )
    if F.get('tca_s_curve_utc'):
        lines.append(
            f"S-curve TCA {F['tca_s_curve_utc'][11:]} ({F['tca_s_curve_minus_predicted_s']:+.1f} s vs prediction)"
        )
    for key, label in (('detected', 'detected'), ('with_along_prediction', 'incl. along')):
        e = X.get(key)
        if e:
            lines.append(
                f"{label}: max Doppler {e['max_doppler_hz'] / 1e3:+.2f} kHz at el {e['at_el_deg']}°"
                + (
                    f" · max rate {e['max_rate_hz_s']:+.1f} Hz/s (pred {e['predicted_rate_there_hz_s']:+.1f})"
                    if e.get('max_rate_hz_s') is not None
                    else ''
                )
            )
    lines.append(
        f"pass: max Doppler ±{X['pass_max_doppler_hz'] / 1e3:.2f} kHz · max rate {X['pass_max_rate_hz_s']:.1f} Hz/s at el {X['pass_max_rate_el_deg']}°"
        + (
            f" · scanned max {X['scanned_max_rate_hz_s']:.1f} Hz/s"
            if X.get('scanned_max_rate_hz_s') is not None
            else ''
        )
    )
    L = c.get('level_vs_range')
    if L:
        lines.append(
            f"level vs −20·log10(range): slope {L['slope']:.2f} ± {L['slope_se']:.2f} (1 = free space), r = {L['corr']:.2f}, {L['points']} points over {L['range_span_db']:.1f} dB"
        )
    m = c.get('measured') or {}
    if m:
        lines.append(
            f"measured el {m['el_min_deg']}–{m['el_max_deg']}° · az {m['az_first_deg']}→{m['az_last_deg']}° · range {m['range_min_km']}–{m['range_max_km']} km"
            + (f" · {_plural(m['below_mask_points'], 'point')} below the mask" if m.get('below_mask_points') else '')
        )
    import textwrap

    fig.text(
        0.6,
        0.37,
        '\n'.join(x for line in lines for x in textwrap.wrap(line, 100)),
        fontsize=8.3,
        va='top',
        color='#c9d4e6',
        linespacing=1.4,
    )
    curve = c.get('_dt_curve')
    if curve is not None:
        ad = fig.add_axes([0.875, 0.67, 0.11, 0.17])
        ad.plot(curve[0], curve[1], color=ah.C1, lw=1)
        ad.axvline(T.get('dt_s', 0) or 0, color=ah.C2, lw=0.8, ls='--')
        ad.set_title('rms vs dt', fontsize=8)
        ad.tick_params(labelsize=7)
        ad.set_xlabel('dt (s)', fontsize=7)
    if L and pts is not None:
        al = fig.add_axes([0.875, 0.42, 0.11, 0.15])
        al.set_xlabel('−20·log10(range km)', fontsize=7)
        x = -20 * np.log10(pts['rng'] / 1e3)
        al.scatter(x, pts['level'], s=5, color=ah.C1)
        xx = np.linspace(np.nanmin(x), np.nanmax(x), 2)
        al.plot(xx, L['intercept_db'] + L['slope'] * xx, color=ah.C2, lw=1)
        al.plot(xx, np.nanmean(pts['level']) + (xx - np.nanmean(x)), color='#8fa0bd', lw=0.8, ls=':')
        al.set_title('level vs range', fontsize=8)
        al.set_ylim(np.nanmin(pts['level']) - 2, np.nanmax(pts['level']) + 2)
        al.tick_params(labelsize=7)
    name = f"{tag}_p10_doppler_{index + 1}.png"
    fig.savefig(out / name, dpi=110)
    pdf.savefig(fig)
    plt.close(fig)
    return name


def overview_page(A, res, pdf, out, tag):
    import analyze_hopscan as ah
    import matplotlib.pyplot as plt
    import textwrap

    fig = ah.page(
        pdf,
        'Doppler post-analysis',
        'SGP4 geometry at every measured point · offset, oscillator drift and TLE timing fitted · extremes observed vs predicted · '
        'full az/el traces in pass_azel.csv, per-point values in doppler_trace.csv',
    )
    C_ = res['candidates']
    y_top, below = 0.875, 0.875
    if not res['available']:
        fig.text(0.5, 0.5, res['reason'], ha='center', fontsize=16, color='#8fa0bd')
    elif not C_:
        fig.text(
            0.5,
            0.5,
            'No Doppler-consistent candidate in this run; the extreme-Doppler page covers every predicted pass.',
            ha='center',
            fontsize=16,
            color='#8fa0bd',
        )
    else:
        head = [
            'satellite',
            'evidence',
            'f ref MHz',
            'points',
            'offset Hz',
            'drift Hz/s',
            'rms Hz',
            'dt s\n(km)',
            'TCA\nobs − pred',
            'max Doppler kHz\nobs / pass',
            'max rate Hz/s\nobs / pred',
            'el °\nmeasured',
            'level\nslope',
        ]
        rows = []
        for c in C_[:12]:
            F, X = c.get('fit', {}), c.get('extremes', {})
            T = F.get('time_offset') or {}
            e = X.get('with_along_prediction') or X.get('detected') or {}
            m = c.get('measured') or {}
            rows.append(
                [
                    f"{c['name'][:22]} ({c['norad']})",
                    (evidence(c).split(' ambiguous:')[0] + (' · ambiguous' if ' ambiguous:' in evidence(c) else ''))[
                        :34
                    ],
                    f"{c.get('f_ref_hz', 0) / 1e6:.4f}",
                    f"{F.get('points', 0)}+{c.get('along_prediction', {}).get('points', 0)}",
                    f"{F['offset_hz']:+.0f}" if 'offset_hz' in F else '',
                    f"{F['drift_hz_s']:+.2f}" if 'drift_hz_s' in F else '',
                    f"{F.get('rms_hz', F.get('rms_offset_only_hz', 0)) or 0:.0f}" if 'offset_hz' in F else '',
                    (f"{T['dt_s']:+.1f} ({T['along_track_km']:+.1f})" if T.get('constrained') else 'n.c.') if T else '',
                    (
                        f"{-T['dt_s']:+.1f} s"
                        if T.get('constrained')
                        else (
                            f"{F['tca_s_curve_minus_predicted_s']:+.1f} s (fit)"
                            if F.get('tca_s_curve_minus_predicted_s') is not None
                            else ''
                        )
                    ),
                    (
                        f"{e['max_doppler_hz'] / 1e3:+.2f} / ±{X['pass_max_doppler_hz'] / 1e3:.2f}"
                        if e
                        else f"— / ±{X.get('pass_max_doppler_hz', 0) / 1e3:.2f}"
                    ),
                    (
                        f"{e['max_rate_hz_s']:+.1f} / {e['predicted_rate_there_hz_s']:+.1f}"
                        if e.get('max_rate_hz_s') is not None
                        else f"— / {X.get('pass_max_rate_hz_s', 0):.1f}"
                    ),
                    f"{m.get('el_min_deg', '')}–{m.get('el_max_deg', '')}" if m else '',
                    f"{c['level_vs_range']['slope']:.2f}±{c['level_vs_range']['slope_se']:.2f}"
                    if c.get('level_vs_range')
                    else '',
                ]
            )
        head_h, row_h = 0.05, 0.032
        h = head_h + row_h * len(rows)
        below = y_top - h
        ax = fig.add_axes([0.03, below, 0.94, h])
        ax.axis('off')
        widths = np.array([0.16, 0.15, 0.065, 0.045, 0.055, 0.055, 0.045, 0.07, 0.07, 0.09, 0.09, 0.06, 0.055])
        tb = ax.table(cellText=rows, colLabels=head, loc='upper left', cellLoc='left', colWidths=widths / widths.sum())
        tb.auto_set_font_size(False)
        tb.set_fontsize(8.3)
        for (r, _), cell in tb.get_celld().items():
            cell.set_facecolor(ah.PANEL if r else '#14203a')
            cell.set_edgecolor('#2b3a55')
            cell.set_text_props(color=ah.FG)
            cell.set_height((row_h if r else head_h) / h)
        if len(C_) > len(rows):
            fig.text(
                0.03,
                below - 0.012,
                f'{len(C_) - len(rows)} more in doppler_trace.csv and the summary JSON',
                fontsize=8,
                color='#8fa0bd',
                va='top',
            )
    O = A.get('_orbit') or {}
    if res['available'] and O.get('full_passes'):
        import matplotlib.pyplot as plt_
        import matplotlib.patheffects as pe

        sky_h = max(0.3, below - 0.12)
        sky = fig.add_axes([0.03, 0.05, 0.36, sky_h], projection='polar')
        sky.set_theta_zero_location('N')
        sky.set_theta_direction(-1)
        sky.set_ylim(*de.elevation_limits(*[(c.get('_points') or {}).get('el', []) for c in C_], polar=True))
        sky.set_yticks([0, 30, 60, 90])
        sky.set_yticklabels(['90°', '60°', '30°', '0°'], fontsize=7, color='#8fa0bd')
        sky.set_xticks(np.radians([0, 90, 180, 270]))
        sky.set_xticklabels(['N', 'E', 'S', 'W'], fontsize=8)
        sky.set_facecolor(ah.PANEL)
        sky.grid(color=ah.GRID, lw=0.5)
        azg = np.arange(0, 361, 1.0)
        mk = np.clip(np.asarray(sd.mask_deg(O['qth'], azg), float), 0, 90)
        sky.fill_between(np.radians(azg), 90 - mk, 90, color='#5a4a2a', alpha=0.55, lw=0)
        t0, t1 = A['t_ref'], A['t_ref'] + A['timing']['span_s']
        cand = {int(c['norad']): c for c in C_ if '_fp' in c}
        for norad, fp in O['full_passes'].items():
            if norad in cand:
                continue
            scan = (fp['t'] >= t0) & (fp['t'] <= t1)
            sky.plot(np.radians(fp['az']), 90 - fp['el'], color='#3a4660', lw=0.4, alpha=0.7, zorder=1)
            sky.plot(
                np.where(scan, np.radians(fp['az']), np.nan),
                np.where(scan, 90 - fp['el'], np.nan),
                color='#6b7a96',
                lw=0.6,
                alpha=0.55,
                zorder=2,
            )
        palette = plt_.get_cmap('tab10')
        for k, (norad, c) in enumerate(cand.items()):
            fp = c['_fp']
            sky.plot(np.radians(fp['az']), 90 - fp['el'], color=palette(k % 10), lw=2.4, zorder=4)
            if c.get('_points'):
                sky.scatter(
                    np.radians(c['_points']['az']),
                    90 - c['_points']['el'],
                    s=12,
                    color='w',
                    edgecolors=palette(k % 10),
                    lw=0.6,
                    zorder=5,
                )
            sky.annotate(
                c['name'][:16],
                (np.radians(fp['tca']['az'] or 0), 90 - (fp['tca']['el'] or 0)),
                fontsize=8.5,
                fontweight='bold',
                zorder=6,
                path_effects=[pe.withStroke(linewidth=2.5, foreground=ah.BG)],
                color=palette(k % 10),
                xytext=(3, 3),
                textcoords='offset points',
            )
        fig.text(
            0.42,
            below - 0.06,
            '\n'.join(
                textwrap.wrap(
                    f"Sky: {_plural(len(O['full_passes']), 'predicted in-band pass')} of the run from AOS to LOS (grey; brighter while "
                    'scanned), candidates in colour with their measured points (white), the elevation mask shaded. '
                    'North up, east right, zenith at the centre.',
                    120,
                )
            ),
            fontsize=9.5,
            color='#c9d4e6',
            va='top',
        )
    note = (
        'Model: f_obs = f_ref·(1 − rr(t + dt)/c) + offset + drift·(t − t_mid). dt > 0: the satellite runs ahead of its TLE (observed TCA earlier); '
        'n.c. = not constrained (the points do not separate timing from offset). Points "along the prediction" are per-sweep peaks inside the Doppler smear of one dwell '
        'plus 1 s of timing around the fitted model; fits use detected points only. Level slope against −20·log10(range): 1 = free-space spreading. '
        'Candidates remain PSD-based; no decoded identity.'
    )
    fig.text(0.42, below - 0.14, '\n'.join(textwrap.wrap(note, 120)), fontsize=9.5, va='top', color='#8fa0bd')
    fig.savefig(out / f'{tag}_p10_doppler_post.png', dpi=110)
    pdf.savefig(fig)
    plt.close(fig)


def extreme_page(A, res, pdf, out, tag):
    import analyze_hopscan as ah
    import matplotlib.pyplot as plt
    import textwrap

    rows = res['extremes']
    step = A['info']['step_hz']
    period = A['timing']['sweep_period_s']
    dwell = A['timing'].get('dwell_s') or 0.5
    nsat = len({r['norad'] for r in rows})
    fig = ah.page(
        pdf,
        'Extreme Doppler',
        f"every predicted in-band pass ({nsat} satellite{'' if nsat == 1 else 's'}, {len(rows)} downlink{'' if len(rows) == 1 else 's'}) · sweep period {period:.1f} s · dwell {dwell:.2f} s · "
        f"{step:.0f} Hz bins · can this plan follow the fastest Doppler?",
    )
    ax = fig.add_axes([0.06, 0.3, 0.44, 0.55])
    colors = dict(trackable=ah.C4, gate=ah.C3, smear=ah.C2, steep=ah.C5, none='#5b6b86')

    def colour(r):
        v = r['verdict']
        return (
            colors['none']
            if v.startswith('not above')
            else colors['gate']
            if 'gate' in v
            else colors['smear']
            if 'smeared' in v
            else colors['steep']
            if 'steep' in v
            else colors['trackable']
        )

    if rows:
        x = np.array([r['f_mhz'] for r in rows])
        y = np.array([r.get('scanned_max_rate_hz_s', r['pass_max_rate_hz_s']) for r in rows])
        size = np.array([8 + 0.6 * max(r['max_el_deg'] or 0, 0) for r in rows])
        ax.scatter(
            x,
            np.maximum(y, 0.01),
            s=size,
            c=[colour(r) for r in rows],
            alpha=0.85,
            edgecolors=['w' if r['heard'] else 'none' for r in rows],
            lw=0.8,
        )
        fx = np.geomspace(60, 6500, 60)
        ax.plot(
            fx, fx * 1e6 * V_LEO**2 / (C * R_MIN), color='#c9d4e6', ls='--', lw=0.9, label='LEO bound f·v²/(c·300 km)'
        )
        ax.plot(
            fx,
            (3 * step + fx * 1e6 * V_LEO**2 / (C * R_MIN) * period * 0.35) / period,
            color=ah.C3,
            ls=':',
            lw=1.0,
            label='tracker gate / sweep period',
        )
        ax.axhline(step / dwell, color=ah.C2, ls='-.', lw=0.9, label='one bin of smear per dwell')
    for t in res['fast_tracks']:
        ax.scatter(
            [t['f_mhz']],
            [max(abs(t['rate_peak_hz_s']), 0.01)],
            marker='x' if t['beyond_leo'] else 'D',
            s=40,
            color=ah.C3 if t['beyond_leo'] else ah.C1,
            zorder=6,
        )
    ax.set_xscale('log')
    ax.set_yscale('log')
    ax.set_xlim(60, 6500)
    ax.set_ylim(1, 5000)
    from matplotlib.ticker import FixedLocator, NullLocator, FuncFormatter

    ax.xaxis.set_major_locator(FixedLocator([70, 100, 200, 500, 1000, 2000, 5000]))
    ax.yaxis.set_major_locator(FixedLocator([1, 3, 10, 30, 100, 300, 1000, 3000]))
    for axis in (ax.xaxis, ax.yaxis):
        axis.set_minor_locator(NullLocator())
        axis.set_major_formatter(FuncFormatter(lambda v, _: f'{v:g}'))
    ax.set_xlabel('carrier (MHz)')
    ax.set_ylabel('largest Doppler rate while scanned (Hz/s)')
    from matplotlib.lines import Line2D

    handles = ax.get_legend_handles_labels()[0] + [
        Line2D([], [], marker='o', ls='', color=colors[k], label=l)
        for k, l in (
            ('trackable', 'trackable'),
            ('gate', 'beyond tracker gate'),
            ('smear', 'smeared in one dwell'),
            ('steep', 'steep part undersampled'),
            ('none', 'not above the mask while scanned'),
        )
    ]
    handles += [
        Line2D([], [], marker='D', ls='', color=ah.C1, label='observed LEO-like track'),
        Line2D([], [], marker='x', ls='', color=ah.C3, label='observed, beyond LEO bounds'),
    ]
    ax.legend(handles=handles, fontsize=7.3, loc='lower right', framealpha=0.35)
    at = fig.add_axes([0.53, 0.3, 0.45, 0.55])
    at.axis('off')
    top = [r for r in rows if 'scanned_max_rate_hz_s' in r][:16]
    if top:
        cells = [
            [
                f"{r['name'][:24]}",
                f"{r['f_mhz']:.3f}",
                f"{r['max_el_deg']:.0f}",
                f"{r['scanned_max_doppler_khz']:.1f}",
                f"{r['scanned_max_rate_hz_s']:.0f}",
                f"{r['smear_bins']:.1f}",
                f"{r['step_per_look_khz']:.1f}",
                f"{r['looks_in_steep_part']:.1f}",
                ('✓ ' if r['heard'] else '') + r.get('verdict_short', r['verdict'])[:40],
            ]
            for r in top
        ]
        tb = at.table(
            cellText=cells,
            colLabels=[
                'satellite',
                'MHz',
                'max\nel °',
                '|Δf|\nkHz',
                'rate\nHz/s',
                'smear\nbins',
                'kHz\n/look',
                'steep\nlooks',
                'verdict',
            ],
            loc='upper left',
            cellLoc='left',
            colWidths=[0.21, 0.08, 0.05, 0.06, 0.06, 0.06, 0.06, 0.06, 0.30],
        )
        tb.auto_set_font_size(False)
        tb.set_fontsize(7.6)
        for (r_, _), cell in tb.get_celld().items():
            cell.set_facecolor(ah.PANEL if r_ else '#14203a')
            cell.set_edgecolor('#2b3a55')
            cell.set_text_props(color=ah.FG)
            cell.set_height(0.055 if r_ else 0.08)
    else:
        at.text(0.5, 0.5, 'no predicted pass above the mask during the scan', ha='center', color='#8fa0bd', fontsize=13)
    scanned = [r for r in rows if 'scanned_max_rate_hz_s' in r]
    n_gate = sum('gate' in r['verdict'] for r in scanned)
    n_smear = sum('smeared' in r['verdict'] for r in scanned)
    n_steep = sum('steep' in r['verdict'] for r in scanned)
    beyond = [t for t in res['fast_tracks'] if t['beyond_leo']]
    lines = [
        f"{len(scanned)} downlink{'' if len(scanned) == 1 else 's'} above the mask while scanned: {len(scanned) - len([r for r in scanned if r['verdict'] != 'trackable'])} trackable, {n_gate} beyond the tracker gate, "
        f"{n_smear} smeared by more than one bin in one dwell, {n_steep} with the steep part (|rate| ≥ half its maximum, spanning ≥ {STEEP_SWING_BINS} bins) "
        'seen fewer than 3 times. ✓ = heard in this run.'
    ]
    if scanned:
        r = scanned[0]
        lines.append(
            f"Fastest: {r['name']} at {r['f_mhz']:.3f} MHz, {r['scanned_max_rate_hz_s']:.0f} Hz/s at el {r['scanned_max_rate_el_deg']:.0f}° "
            f"({r['step_per_look_khz']:.1f} kHz between looks, {r['smear_bins']:.1f} bins of smear per dwell)."
        )
    if beyond:
        lines.append(
            'Observed tracks beyond LEO bounds (not satellites: aircraft scatter, LO or interference): '
            + ', '.join(
                f"{t['f_mhz']:.4f} MHz {t['rate_peak_hz_s']:+.0f} Hz/s {t['shift_hz'] / 1e3:+.1f} kHz"
                for t in beyond[:6]
            )
        )
    lines.append(
        'Faster revisits (higher sample rate, narrower plan, no dither) raise the tracker capacity; a shorter dwell reduces smear at the cost of noise. '
        'Guided and stacked searches follow the prediction and do not need the tracker gate.'
    )
    fig.text(
        0.06,
        0.24,
        '\n'.join(x for line in lines for x in textwrap.wrap(line, 200)),
        fontsize=9.6,
        va='top',
        color='#c9d4e6',
        linespacing=1.45,
    )
    fig.savefig(out / f'{tag}_p11_extreme_doppler.png', dpi=110)
    pdf.savefig(fig)
    plt.close(fig)


def pages(A, res, pdf, out, tag, limit=8):
    import doppler_viz as dv

    overview_page(A, res, pdf, out, tag)
    names = []
    for k, c in enumerate([c for c in res['candidates'] if '_fp' in c][:limit]):
        names.append(candidate_page(A, c, pdf, out, tag, k))
        try:  # the mathematics page never costs the report
            m = dv.math_page(A, c, pdf, out, tag, k + 1)
            if m:
                names.append(m)
        except Exception:
            import traceback

            traceback.print_exc()
    extreme_page(A, res, pdf, out, tag)
    try:
        res['explorer'] = dv.explorer(A, res, out, tag)
    except Exception:
        import traceback

        traceback.print_exc()
    return names


def write_csvs(A, res, out, tag):
    import csv

    fields = [
        'norad',
        'name',
        'kind',
        'historical_confidence_label',
        'confidence_basis',
        'evidence_tier',
        'measured_points',
        'residual_points',
        'fitted_parameters',
        'residual_scale_hz',
        'residual_scale_bins',
        'observed_frequency_span_bins',
        'below_horizon_prediction_points',
        'minimum_predicted_elevation_deg',
        'geometry_warning',
        'raw_corroboration',
        'time_shift_controls',
    ]
    with open(out / f'{tag}_doppler_candidates.csv', 'w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for c in res['candidates']:
            row = {k: c.get(k) for k in fields}
            import json

            for key in ('raw_corroboration', 'time_shift_controls'):
                row[key] = json.dumps(row[key], allow_nan=False)
            writer.writerow(row)
    with open(out / f'{tag}_doppler_controls.csv', 'w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=[
                'norad',
                'name',
                'offset_s',
                'matched',
                'temporal_opportunity',
                'points',
                'fraction',
                'rms_hz',
                'rms_bins',
                'track_index',
                'span_s',
            ],
            extrasaction='ignore',
        )
        writer.writeheader()
        for c in res['candidates']:
            for control in c.get('time_shift_controls', []):
                writer.writerow(dict(norad=c['norad'], name=c['name'], **control))
    t_ref = A['t_ref']
    with open(out / f'{tag}_doppler_trace.csv', 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(
            [
                'norad',
                'name',
                'kind',
                'source',
                'utc',
                't_s',
                'f_obs_hz',
                'f_ref_hz',
                'f_model_hz',
                'residual_hz',
                'doppler_pred_hz',
                'rate_pred_hz_s',
                'az_deg',
                'el_deg',
                'mask_deg',
                'range_km',
                'range_rate_m_s',
                'level_db',
                'historical_confidence_label',
                'confidence_basis',
                'evidence_tier',
                'below_horizon_prediction_points',
                'geometry_warning',
            ]
        )
        for c in res['candidates']:
            for source, P in (('detected', c.get('_points')), ('along-prediction', c.get('_extension'))):
                if not P:
                    continue
                model = P['f_model']
                for k in range(len(P['t'])):
                    w.writerow(
                        [
                            c['norad'],
                            c['name'],
                            c['kind'],
                            source,
                            utc(P['t'][k]),
                            f"{P['t'][k] - t_ref:.2f}",
                            f"{P['f'][k]:.1f}",
                            f"{c['f_ref_hz']:.1f}",
                            f"{model[k]:.1f}",
                            f"{P['f'][k] - model[k]:.1f}",
                            f"{P['doppler'][k]:.1f}",
                            f"{P['rate_pred'][k]:.3f}",
                            f"{P['az'][k]:.3f}",
                            f"{P['el'][k]:.3f}",
                            f"{P['mask'][k]:.2f}",
                            f"{P['rng'][k] / 1e3:.3f}",
                            f"{P['rr'][k]:.3f}",
                            '' if not np.isfinite(P['level'][k]) else f"{P['level'][k]:.3f}",
                            c.get('historical_confidence_label', c.get('confidence')),
                            de.CONFIDENCE_BASIS,
                            c.get('evidence_tier'),
                            c.get('below_horizon_prediction_points'),
                            c.get('geometry_warning'),
                        ]
                    )
    with open(out / f'{tag}_pass_azel.csv', 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(
            [
                'norad',
                'name',
                'step_s',
                'utc',
                't_s',
                'az_deg',
                'el_deg',
                'range_km',
                'range_rate_m_s',
                'mask_deg',
                'above_mask',
                'in_scan',
                'heard',
            ]
        )
        heard = {p['norad'] for p in A['id'].get('passes', []) if p.get('heard')}
        names = {int(p['norad']): p['name'] for p in A['_orbit'].get('preds', [])}
        cand = {int(c['norad']): c for c in res['candidates'] if '_fp' in c}
        fps = dict(A['_orbit'].get('full_passes', {}))
        fps.update({k: c['_fp'] for k, c in cand.items()})
        t0, t1 = t_ref, t_ref + A['timing']['span_s']
        for norad, fp in sorted(fps.items()):
            every = 1 if norad in cand else 5
            name = cand[norad]['name'] if norad in cand else names.get(norad, str(norad))
            for k in range(0, len(fp['t']), every):
                tk = fp['t'][k]
                w.writerow(
                    [
                        norad,
                        name,
                        every,
                        utc(tk),
                        f"{tk - t_ref:.1f}",
                        f"{fp['az'][k]:.3f}",
                        f"{fp['el'][k]:.3f}",
                        f"{fp['rng'][k] / 1e3:.3f}",
                        f"{fp['rr'][k]:.3f}",
                        f"{fp['mask'][k]:.2f}",
                        int(fp['el'][k] > max(fp['mask'][k], 0)),
                        int(t0 <= tk <= t1),
                        int(norad in heard),
                    ]
                )
    keys = [
        'norad',
        'name',
        'f_mhz',
        'mode',
        'heard',
        'max_el_deg',
        'aos_utc',
        'tca_utc',
        'los_utc',
        'pass_max_doppler_khz',
        'pass_max_rate_hz_s',
        'pass_max_rate_el_deg',
        'scanned_s',
        'scanned_max_doppler_khz',
        'scanned_max_rate_hz_s',
        'scanned_max_rate_el_deg',
        'smear_bins',
        'smear_loss_db',
        'step_per_look_khz',
        'tracker_gate_hz',
        'looks_in_steep_part',
        'steep_swing_khz',
        'tca_scanned',
        'rate_bound_hz_s',
        'verdict',
        'verdict_short',
    ]
    with open(out / f'{tag}_doppler_extremes.csv', 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(keys)
        for r in res['extremes']:
            w.writerow(['' if r.get(k) is None else (f"{r[k]:.4f}" if isinstance(r[k], float) else r[k]) for k in keys])
