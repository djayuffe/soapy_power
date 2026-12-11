"""Descriptive saved-trace evidence gates. These are not identity probabilities.

Shared-motion and trajectory agreement use the same PSD observations. Time-shift
controls are dependent, scene-specific checks, not a calibrated false-alarm rate.
"""

import collections
import json
import math

import numpy as np

GATES = dict(
    maximum_gap_s=90.0,
    gap_multiplier=3.0,
    anchor_s=0.25,
    minimum_points=4,
    minimum_fraction=0.6,
    minimum_span_s=30.0,
    tolerance_bins=3.0,
)
CONTROL_OFFSETS_S = (-600.0, -300.0, 300.0, 600.0)
CONFIDENCE_BASIS = 'historical association label; no calibrated identity probability'


def json_ready(value):
    """Strict JSON export: nonfinite diagnostics are missing, never numeric zero."""
    if isinstance(value, np.ndarray):
        return json_ready(value.tolist())
    if isinstance(value, np.generic):
        return json_ready(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: json_ready(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [json_ready(item) for item in value]
    return value


def bounded_interpolate(times, values, query):
    """Interpolate observed traces without extrapolating or bridging outages."""
    t, f, x = np.asarray(times, float), np.asarray(values, float), np.asarray(query, float)
    if (
        t.ndim != 1
        or f.shape != t.shape
        or len(t) < 2
        or not np.isfinite(t).all()
        or not np.isfinite(f).all()
        or not np.all(np.diff(t) > 0)
    ):
        raise ValueError('finite, strictly increasing trace required')
    dt = float(np.median(np.diff(t)))
    gap, anchor = min(GATES['maximum_gap_s'], GATES['gap_multiplier'] * dt), min(GATES['anchor_s'], 0.1 * dt)
    out = np.full(x.shape, np.nan)
    for i, v in enumerate(x.flat):
        if not np.isfinite(v) or v < t[0] or v > t[-1]:
            continue
        j = int(np.searchsorted(t, v))
        near = min((k for k in (j - 1, j) if 0 <= k < len(t)), key=lambda k: abs(t[k] - v))
        if abs(t[near] - v) <= anchor:
            out.flat[i] = f[near]
        elif 0 < j < len(t) and t[j] - t[j - 1] <= gap:
            out.flat[i] = np.interp(v, t[j - 1 : j + 1], f[j - 1 : j + 1])
    return out


def common_motion(tracks):
    """Two distinct peers, matching state/hop/grid, each with three shared epochs.

    This is a pairwise shared-motion hypothesis, not a simultaneous three-way
    clique or causal proof of an LO spur. The original shape label is retained.
    """
    groups = collections.defaultdict(list)
    for q in tracks:
        q.setdefault('shape_kind', q['kind'])
        q['kind'] = q['shape_kind']
        q['common_motion_partners'] = 0
        q['common_motion_basis'] = (
            'same saved receiver state, hop/grid, distinct carriers and shared epochs; diagnostic only'
        )
        key = (
            q.get('source_sha256'),
            q.get('hop'),
            q.get('center_hz'),
            q.get('step_hz'),
            json.dumps(q.get('receiver_state') or {}, sort_keys=True, allow_nan=False),
        )
        groups[key].append(q)
    for group in groups.values():
        epochs = [set(np.asarray(q['points'][0], float).tolist()) for q in group]
        for i, q in enumerate(group):
            for j in range(i + 1, len(group)):
                v = group[j]
                if q['shape_kind'] == 'stable' or v['shape_kind'] == 'stable':
                    continue
                if abs(q['f_median_hz'] - v['f_median_hz']) <= 3 * max(q.get('step_hz', 0), v.get('step_hz', 0)):
                    continue
                if abs(q['rate_peak_hz_s'] - v['rate_peak_hz_s']) > max(
                    0.5, 0.3 * max(abs(q['rate_peak_hz_s']), abs(v['rate_peak_hz_s']))
                ):
                    continue
                if len(epochs[i] & epochs[j]) < 3:
                    continue
                q['common_motion_partners'] += 1
                v['common_motion_partners'] += 1
        for q in group:
            if q['shape_kind'] != 'stable' and q['common_motion_partners'] >= 2:
                q['kind'] = 'common-mode drift'
    return tracks


def residual_summary(residual, parameters):
    r = np.asarray(residual, float)
    ok = np.isfinite(r)
    rss = float(r[ok] @ r[ok])
    n = int(ok.sum())
    pairs = ok[1:] & ok[:-1]
    return dict(
        residual_points=n,
        fitted_parameters=int(parameters),
        residual_scale_hz=math.sqrt(rss / (n - parameters)) if n > parameters else None,
        durbin_watson=float(np.sum((r[1:][pairs] - r[:-1][pairs]) ** 2) / rss) if rss > 0 and pairs.any() else None,
        residual_scope='conditional selected-model residuals; correlated/systematic errors excluded',
    )


def geometry_summary(elevation):
    x = np.asarray(elevation, float)
    x = x[np.isfinite(x)]
    n = int((x < 0).sum())
    return dict(
        below_horizon_prediction_points=n,
        minimum_predicted_elevation_deg=float(x.min()) if len(x) else None,
        geometry_warning='stored model predicts below-horizon points; association requires review' if n else None,
    )


def elevation_limits(*arrays, polar=False):
    lo = min(
        [0.0]
        + [
            float(np.min(x[np.isfinite(x)]))
            for a in arrays
            if (x := np.asarray(a, float)).size and np.isfinite(x).any()
        ]
    )
    return (0.0, 90.0 - lo + 3.0) if polar else (lo - 3.0 if lo < 0 else 0.0, 90.0)


def trace_tier(points, span_bins, residual_bins, locator_flagged=False):
    if locator_flagged:
        return 'locator flagged'
    if points == 0:
        return 'metadata only'
    if points < 4:
        return 'insufficient trace'
    if points < 8:
        return 'limited sampling'
    if span_bins is not None and span_bins >= 4 and residual_bins is not None and residual_bins <= 1:
        return 'resolved trace'
    return 'trace needs review'


def match_trace(times, frequency, tracks, step, offset_s=0.0):
    t, f = np.asarray(times, float), np.asarray(frequency, float)
    if (
        t.ndim != 1
        or f.shape != t.shape
        or not np.isfinite(t).all()
        or not np.isfinite(f).all()
        or not np.isfinite(step)
        or step <= 0
    ):
        raise ValueError('finite candidate trace and positive bin spacing required')
    t, index = np.unique(t, return_index=True)
    f = f[index]
    t = t + offset_s
    result = dict(matched=False, temporal_opportunity=False, points=0, fraction=None, rms_hz=None)
    if len(t) < GATES['minimum_points']:
        return result
    best = None
    for i, q in enumerate(tracks):
        qt, qf = q['points']
        qf = np.asarray(qf, float)
        tolerance = GATES['tolerance_bins'] * step
        if len(qf) < 2 or not np.isfinite(qf).all() or qf.max() + tolerance < f.min() or qf.min() - tolerance > f.max():
            continue
        pred = bounded_interpolate(qt, qf, t)
        ok = np.isfinite(pred)
        n = int(ok.sum())
        if (
            n < GATES['minimum_points']
            or n / len(t) < GATES['minimum_fraction']
            or np.ptp(t[ok]) < min(GATES['minimum_span_s'], np.ptp(t))
        ):
            continue
        result['temporal_opportunity'] = True
        rms = float(np.sqrt(np.mean((pred[ok] - f[ok]) ** 2)))
        if rms <= tolerance and (best is None or (n, -rms) > best):
            best = (n, -rms)
            result.update(
                matched=True,
                points=n,
                fraction=n / len(t),
                rms_hz=rms,
                rms_bins=rms / step,
                track_index=i,
                span_s=float(np.ptp(t[ok])),
            )
    return result


def assess_candidate(c, tracks, step):
    p = c.get('_points') or {}
    t, f = np.asarray(p.get('t', []), float), np.asarray(p.get('f', []), float)
    if t.shape != f.shape:
        raise ValueError('candidate time/frequency arrays differ')
    finite = np.isfinite(t) & np.isfinite(f)
    t, unique = np.unique(t[finite], return_index=True)
    f = f[finite][unique]
    params = (c.get('_fitctx') or {}).get('free', 1)
    residual = p.get('resid_drift')
    if residual is None:
        obs = np.asarray(p.get('f', []), float)
        model = p.get('f_model')
        residual = obs - np.asarray(model, float) if model is not None else np.full(obs.shape, np.nan)
    r = np.asarray(residual, float)
    stats = residual_summary(r, params)
    span = float(np.ptp(f) / step) if len(f) else None
    scale = stats['residual_scale_hz']
    stats.update(
        measured_points=len(t),
        observed_frequency_span_bins=span,
        residual_scale_bins=scale / step if scale is not None else None,
        historical_confidence_label=c.get('historical_confidence_label', c.get('confidence')),
        confidence_basis=CONFIDENCE_BASIS,
        **geometry_summary(p.get('el', [])),
    )
    stats['evidence_tier'] = trace_tier(len(t), span, stats['residual_scale_bins'], bool(c.get('rejected_by_locator')))
    stats['raw_corroboration'] = match_trace(t, f, tracks, step)
    stats['time_shift_controls'] = [dict(offset_s=o, **match_trace(t, f, tracks, step, o)) for o in CONTROL_OFFSETS_S]
    return stats


def sample_duration(record):
    """RF sample span when count/rate is explicit; never infer it from host bounds."""
    m = record.get('metadata') or {}
    n = m.get('acquired_samples', record.get('samples'))
    rate = m.get('sample_rate_hz')
    if (
        isinstance(n, (bool, str))
        or not isinstance(n, (int, float))
        or isinstance(rate, bool)
        or not isinstance(rate, (int, float))
    ):
        return None
    return float(n / rate) if np.isfinite(n) and np.isfinite(rate) and n > 0 and n % 1 == 0 and rate > 0 else None
