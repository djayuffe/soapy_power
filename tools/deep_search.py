"""Below the noise floor: processing gain instead of RF gain.

A single sweep detects a carrier only when it lifts one PSD bin by about five times the per-record scatter
(roughly -5 dB SNR per bin for a 245-segment Welch estimate). Raising the RF gain does not move that limit
(the noise rises with the signal) and costs headroom. Integration does: N looks at the same carrier reduce the
scatter by about sqrt(N). Three searches use that, on the levelled residual (dB over the local floor):

integrated_lines  steady carriers in the trimmed time-mean of every bin (top 10 % of looks dropped, so a burst
                  cannot fake a carrier). Noise is measured, not assumed: the robust scatter of the mean
                  spectrum around its running median, scaled per bin by the number of looks. Both halves of the
                  run must show it (a carrier, not one burst), and negative dips at the same threshold are
                  counted as an empirical false-alarm control.
drift_search      blind de-Doppler search: a carrier whose frequency moves linearly is summed along every trial
                  drift (within the LEO bound of the carrier) over short chunks of looks. Finds drifting carriers
                  that no single sweep shows. The same search on the sign-flipped residual is the control.
stack_limits      the prediction-guided Doppler stack (superscan_id.stacked) per unheard pass, expressed as the
                  weakest carrier it would have detected.

Levels stay relative (dB over the floor, SNR per bin); nothing here is a calibrated power.
"""

import math

import numpy as np
from scipy.ndimage import median_filter

Z_LINE = 5.0  # integrated-line threshold (about 0.1 false alarms per 40 k bins of Gaussian noise)
Z_DRIFT = 6.5  # drift-search threshold: ~1e7 trials per band
Z_HALF = 2.0  # each half of the run must show the line at this level
TRIM = 0.1  # fraction of the largest looks dropped per bin
CHUNK_S = 240.0  # time over which a drift is assumed linear
MAX_ROWS = 16  # looks per drift chunk (more gains little against Doppler curvature)
PLANE_COLS = 700  # frequency cells of the de-Doppler plane kept for the report
MIN_ROWS = 6
MAX_DRIFT_BINS = 48  # bins per look; beyond this the revisit is too slow for a linear search
Z_CLIP = 5.0  # per-look contribution cap: one strong burst cannot make a drifting carrier out of noise
Z_LOOK = 5.0  # a single look shows a carrier from here on (the per-sweep searches' own threshold)
DRIFT_CONTRAST = 0.6  # a non-drifting path through the same bins must stay below this share of the drift z
BASE_BINS = 101  # running-median baseline of the mean spectrum
LOCAL_BINS = 801  # running MAD of the integrated residual (local noise, ~200 kHz at 244 Hz bins)


def snr_db(excess_db):
    """Per-bin SNR of a carrier that lifts the PSD by excess_db over the noise (negative: below the floor)."""
    x = 10 ** (np.asarray(excess_db, float) / 10) - 1
    with np.errstate(divide='ignore', invalid='ignore'):
        return np.where(x > 0, 10 * np.log10(np.maximum(x, 1e-30)), -np.inf)


def _n(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def _f(x, digits=3):
    return None if x is None or not np.isfinite(x) else round(float(x), digits)


def robust_sigma(x):
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    if x.size < 8:
        return float('nan')
    m = np.median(x)
    return float(1.4826 * np.median(np.abs(x - m)))


def trimmed_mean(B, trim=TRIM):
    """Per-bin mean of the linear residual over looks after dropping the largest `trim` fraction; and the look count."""
    L = np.where(np.isfinite(B), 10 ** (np.asarray(B, float) / 10), np.nan)
    n = np.isfinite(L).sum(0)
    S = np.sort(L, axis=0)  # NaN last
    keep = np.maximum(1, np.floor(n * (1 - trim)).astype(int))
    C = np.nancumsum(S, axis=0)
    total = np.take_along_axis(C, (keep - 1)[None, :], axis=0)[0]
    with np.errstate(invalid='ignore', divide='ignore'):
        M = np.where(n > 0, total / keep, np.nan)
    return M, n


def _mean_residual(B, min_rows, trim=TRIM):
    """Mean spectrum (dB) minus its running median: what integration leaves of carriers, and its look counts."""
    M, n = trimmed_mean(B, trim)
    with np.errstate(divide='ignore', invalid='ignore'):
        mI = 10 * np.log10(M)
    valid = np.isfinite(mI) & (n >= min_rows)
    if valid.sum() < 32:
        return None, n, valid
    fill = np.where(valid, mI, np.nanmedian(mI[valid]))
    base = median_filter(fill, size=min(BASE_BINS, max(5, (valid.sum() // 4) * 2 + 1)), mode='reflect')
    R = np.where(valid, mI - base, np.nan)
    return R, n, valid


def _runs(mask):
    """[(a, b)] inclusive index ranges where mask is True."""
    d = np.diff(np.concatenate([[0], mask.astype(np.int8), [0]]))
    return list(zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1) - 1))


def _near(f, freqs, tol):
    return any(abs(f - x) <= tol for x in freqs)


def integrated_lines(B, f, step, sig_row, exclude_hz=(), z=Z_LINE, min_rows=MIN_ROWS, max_out=60):
    """Steady carriers in the integrated (time-mean) residual, with limits and a false-alarm control.

    B: looks x bins residual in dB over the floor; f: bin frequencies (Hz); sig_row: per-look scatter (dB).
    exclude_hz: carriers already reported by the per-sweep searches (not repeated here)."""
    B = np.asarray(B, float)
    rows = B.shape[0]
    R, n, valid = _mean_residual(B, min_rows)
    out = dict(
        looks=int(rows),
        sigma_look_db=_f(sig_row, 4),
        sigma_integrated_db=None,
        candidates=[],
        control_dips=0,
        bins=int(valid.sum()),
    )
    if R is None:
        out['reason'] = 'too few looks per bin'
        return out
    s_I = robust_sigma(R)
    if not np.isfinite(s_I) or s_I <= 0:
        out['reason'] = 'no measurable integrated noise'
        return out
    nm = float(np.median(n[valid]))
    # Local scatter (running MAD over LOCAL_BINS): band edges and busy stretches are noisier than the band as a
    # whole; a single global sigma would turn their ripple into candidates.
    A_ = np.where(valid, np.abs(R), np.nan)
    fillA = np.where(valid, A_, np.nanmedian(A_[valid]))
    # (reflect, not nearest: repeating the edge bin would make the edge scatter look like zero)
    s_loc = 1.4826 * median_filter(fillA, size=min(LOCAL_BINS, max(5, (valid.sum() // 2) * 2 + 1)), mode='reflect')
    s_loc = np.where(np.isfinite(s_loc) & (s_loc > 0), s_loc, s_I)
    s_j = np.maximum(s_loc, 0.8 * s_I) * np.sqrt(nm / np.maximum(n, 1))
    Z = R / s_j
    # Self-calibrating threshold: noise is symmetric, so a carrier must stand higher than the deepest dip the same
    # spectrum shows below its baseline (real data have heavier tails than Gaussian; this keeps false alarms ~0).
    deepest = 0.0
    for a, b in _runs(np.nan_to_num(-Z, nan=-9) >= z / 2):
        k = a + int(np.nanargmax(-Z[a : b + 1]))
        if not _near(f[k], exclude_hz, 3 * step):
            deepest = max(deepest, float(-Z[k]))
    zt = max(z, deepest + 0.25)
    half = rows // 2
    halves = [_mean_residual(B[:half], max(3, min_rows // 2))[0], _mean_residual(B[half:], max(3, min_rows // 2))[0]]
    s_h = [robust_sigma(h) if h is not None else float('nan') for h in halves]
    cands = []
    for a, b in _runs(np.nan_to_num(Z, nan=-9) >= z / 2):
        j = a + int(np.nanargmax(Z[a : b + 1]))
        if Z[j] < zt or _near(f[j], exclude_hz, 3 * step):
            continue
        zh = [
            float(h[j] / s) if h is not None and np.isfinite(h[j]) and np.isfinite(s) and s > 0 else float('nan')
            for h, s in zip(halves, s_h)
        ]
        persistent = all(np.isfinite(x) and x >= Z_HALF for x in zh)
        ex = float(R[j])
        cands.append(
            dict(
                f_mhz=float(f[j] / 1e6),
                excess_db=ex,
                snr_db=float(snr_db(ex)),
                z=float(Z[j]),
                z_per_look=float(ex / sig_row) if sig_row else None,
                z_halves=[_f(x, 2) for x in zh],
                persistent=bool(persistent),
                width_khz=float((b - a + 1) * step / 1e3),
                looks=int(n[j]),
                j=int(j),
            )
        )
    dips = sum(
        1
        for a, b in _runs(np.nan_to_num(-Z, nan=-9) >= z / 2)
        if np.nanmax(-Z[a : b + 1]) >= z and not _near(f[a + int(np.nanargmax(-Z[a : b + 1]))], exclude_hz, 3 * step)
    )
    cands.sort(key=lambda c: -c['z'])
    lim_look = 5 * sig_row if sig_row else float('nan')
    lim_int = zt * s_I
    out.update(
        sigma_integrated_db=_f(s_I, 5),
        looks_median=int(nm),
        candidates=cands[:max_out],
        found=len(cands),
        persistent=sum(c['persistent'] for c in cands),
        control_dips=int(dips),
        deepest_dip_z=_f(deepest, 2),
        threshold_z=_f(zt, 2),
        limit_look_db=_f(lim_look, 4),
        limit_look_snr_db=_f(snr_db(lim_look), 2),
        limit_integrated_db=_f(lim_int, 4),
        limit_integrated_snr_db=_f(snr_db(lim_int), 2),
        processing_gain_db=_f(float(snr_db(lim_look) - snr_db(lim_int)), 2),
        _Z=Z,
    )
    return out


def drift_search(B, f, step, period_s, rate_max_hz_s, exclude=None, z=Z_DRIFT, chunk_s=CHUNK_S, control=True):
    """Blind linear-drift search over chunks of looks (de-Doppler). exclude(t_index, f_hz) -> True skips a hit
    already explained by the per-sweep tracker or a steady line."""
    B = np.asarray(B, float)
    rows, nb = B.shape
    K = int(np.clip(round(chunk_s / period_s), MIN_ROWS, MAX_ROWS)) if period_s > 0 else 0
    dmax = rate_max_hz_s * period_s / step if period_s > 0 else float('inf')
    out = dict(
        ran=False, chunk_looks=K, chunk_s=_f(K * period_s, 1), drift_max_bins_per_look=_f(dmax, 2), candidates=[]
    )
    if rows < MIN_ROWS:
        out['reason'] = f'{rows} looks; at least {MIN_ROWS} are needed'
        return out
    if K * period_s > 2 * chunk_s:
        out['reason'] = (
            f'revisit {period_s:.0f} s is too slow: {MIN_ROWS} looks span {MIN_ROWS * period_s / 60:.0f} min, where LEO Doppler is not linear'
        )
        return out
    if dmax > MAX_DRIFT_BINS:
        out['reason'] = f'the fastest LEO drift moves {dmax:.0f} bins between looks; a linear search cannot follow it'
        return out
    K = min(K, rows)
    L = np.where(np.isfinite(B), 10 ** (B / 10), np.nan)
    L = L - np.nanmedian(L, axis=1, keepdims=True)
    s_r = np.array([robust_sigma(r) for r in L])
    s_r = np.where(np.isfinite(s_r) & (s_r > 0), s_r, np.nan)
    W = (L / s_r[:, None]).astype(np.float32)
    F = np.isfinite(W)
    Wraw = np.where(F, W, 0).astype(np.float32)
    W = np.clip(Wraw, -Z_CLIP, Z_CLIP)  # symmetric, so the sign-flipped control stays a fair copy of the noise
    F = F.astype(np.float32)
    drifts = np.arange(-math.ceil(dmax * K) / K, math.ceil(dmax * K) / K + 1e-9, 1.0 / K)
    starts = list(range(0, rows - K + 1, max(1, K // 2)))
    if starts and starts[-1] != rows - K:
        starts.append(rows - K)
    pad = int(math.ceil(dmax * (K - 1))) + 1

    # The de-Doppler plane for the report: best z per (trial drift, frequency cell) over all chunks, max-pooled to
    # at most PLANE_COLS cells so it stays small.
    pool = max(1, int(math.ceil(nb / PLANE_COLS)))
    ncell = int(math.ceil(nb / pool))
    plane = np.full((len(drifts), ncell), np.nan, np.float32)

    def pooled(v):
        x = np.full(ncell * pool, -np.inf, np.float32)
        x[:nb] = v
        return x.reshape(ncell, pool).max(1)

    def search(sign, thr, record=False):
        hits, zmax = [], -np.inf
        for c0 in starts:
            Wc = np.pad(sign * W[c0 : c0 + K], ((0, 0), (pad, pad)))
            Fc = np.pad(F[c0 : c0 + K], ((0, 0), (pad, pad)))
            best = np.full(nb, -np.inf, np.float32)
            bestd = np.zeros(nb, np.float32)
            for d in drifts:
                if abs(d) * (K - 1) < 1.0:  # does not move a bin over the chunk: the integrated search's job
                    continue
                acc = np.zeros(nb, np.float32)
                cnt = np.zeros(nb, np.float32)
                for r in range(K):
                    s = pad + int(round(d * r))
                    acc += Wc[r, s : s + nb]
                    cnt += Fc[r, s : s + nb]
                zz = np.where(cnt >= max(MIN_ROWS - 1, 0.75 * K), acc / np.sqrt(np.maximum(cnt, 1)), -np.inf)
                if record:
                    di = int(round((d - drifts[0]) * K))
                    pc = pooled(zz)
                    plane[di] = np.where(
                        np.isfinite(plane[di]), np.maximum(plane[di], pc), np.where(np.isfinite(pc), pc, np.nan)
                    )
                better = zz > best
                best[better] = zz[better]
                bestd[better] = d
            fin = np.isfinite(best)
            if fin.any():
                zmax = max(zmax, float(np.max(best[fin])))
            for a, b in _runs(best >= thr):
                j = a + int(np.argmax(best[a : b + 1]))
                hits.append((float(best[j]), c0, j, float(bestd[j])))
        return hits, zmax

    # The sign-flipped residual has the same noise and no carriers: its largest drift-sum sets the threshold, so a
    # candidate must beat everything noise produced over the same trials (heavier-than-Gaussian tails included).
    ctrl, ctrl_max = search(-1.0, z) if control else ([], -np.inf)
    zt = max(z, ctrl_max + 0.25) if np.isfinite(ctrl_max) else z
    found, _ = search(1.0, zt, record=True)
    hits = []

    def straight(c0, k):
        """z of a non-drifting path through bin k over the same looks."""
        if not 0 <= k < nb:
            return -np.inf
        n = float(F[c0 : c0 + K, k].sum())
        return float(W[c0 : c0 + K, k].sum() / math.sqrt(n)) if n else -np.inf

    rejected_static = 0
    for zz, c0, j, d in found:
        path = [(c0 + r, j + int(round(d * r))) for r in range(K) if 0 <= j + int(round(d * r)) < nb]
        if not path or (exclude is not None and any(exclude(r, f[k]) for r, k in path)):
            continue
        # a drifting carrier is selective in drift; a wide or modulated signal that sits still sums just as well
        # along a non-drifting path through the same bins (FM voice, data bursts on a fixed channel)
        z0 = max(straight(c0, path[0][1]), straight(c0, path[len(path) // 2][1]), straight(c0, path[-1][1]))
        if z0 >= DRIFT_CONTRAST * zz:
            rejected_static += 1
            continue
        hits.append(dict(z=zz, d=d, path=path, z_static=z0))
    # one carrier crosses several chunks (some below threshold): link hits whose paths continue each other
    parent = list(range(len(hits)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    order = sorted(range(len(hits)), key=lambda i: hits[i]['path'][0][0])
    for x, i in enumerate(order):
        a = hits[i]
        for k in order[x + 1 :]:
            b = hits[k]
            gap = b['path'][0][0] - a['path'][-1][0]
            if gap > 3 * K:
                break
            if abs(a['d'] - b['d']) > max(0.75, 0.25 * abs(a['d'])):
                continue
            r0, k0 = a['path'][0]
            rb, kb = b['path'][0]
            if abs(k0 + 0.5 * (a['d'] + b['d']) * (rb - r0) - kb) <= 3 + 0.1 * abs(rb - r0):
                parent[root(k)] = root(i)
    groups = {}
    for i in range(len(hits)):
        groups.setdefault(root(i), []).append(hits[i])
    cands = []
    for g in groups.values():
        pts = sorted({p for h in g for p in h['path']})
        rows_ = np.array([p[0] for p in pts], float)
        bins_ = np.array([p[1] for p in pts], float)
        slope, icpt = np.polyfit(rows_, bins_, 1) if np.ptp(rows_) > 0 else (g[0]['d'], bins_[0])
        best = max(g, key=lambda h: h['z'])
        vals = np.array([Wraw[r, k] for r, k in pts if F[r, k]])
        lin = np.array([L[r, k] for r, k in pts if np.isfinite(L[r, k])])
        mean_lin = float(np.mean(lin)) if lin.size else float('nan')
        first = int(rows_.min())
        cands.append(
            dict(
                f_mhz=float(f[int(np.clip(round(icpt + slope * first), 0, nb - 1))] / 1e6),
                first_look=first,
                last_look=int(rows_.max()),
                drift_bins_per_look=float(slope),
                drift_hz_s=float(slope * step / period_s),
                z=float(best['z']),
                z_per_look=float(np.mean(vals)) if vals.size else None,
                sub_noise=bool(vals.size and np.mean(vals) < Z_LOOK),
                snr_db=float(10 * math.log10(mean_lin)) if mean_lin > 0 else None,
                chunks=len(g),
            )
        )
    cands.sort(key=lambda c: -c['z'])
    out.update(
        ran=True,
        drifts=int(len(drifts)),
        chunks=len(starts),
        trials=int(len(drifts) * len(starts) * nb),
        threshold_z=_f(zt, 2),
        control_max_z=_f(ctrl_max, 2) if np.isfinite(ctrl_max) else None,
        candidates=cands[:60],
        found=len(cands),
        control_hits=len(ctrl),
        rejected_static=int(rejected_static),
        _plane=plane,
        _plane_drift_hz_s=(drifts * step / period_s).astype(np.float32),
        _plane_f_hz=np.array([f[min(nb - 1, k * pool + pool // 2)] for k in range(ncell)]),
        limit_snr_db=_f(
            10 * math.log10(zt / math.sqrt(K) * float(np.nanmedian(s_r))) if np.isfinite(np.nanmedian(s_r)) else None, 2
        ),
        limit_look_snr_db=_f(
            10 * math.log10(5 * float(np.nanmedian(s_r))) if np.isfinite(np.nanmedian(s_r)) else None, 2
        ),
    )
    return out


def stack_limit(r, z=7.0):
    """Weakest carrier (dB over the floor of the 3-bin smoothed residual, and per-bin SNR) the guided stack of one
    pass would have detected: z standard deviations of the off-peak offsets over their median."""
    base, spread = r.get('base_lin'), r.get('spread_lin')
    if not base or not spread or base <= 0:
        return None, None
    ex = 10 * math.log10((base + z * spread) / base)
    return ex, float(snr_db(ex))


# ------------------------------------------------------------------------------------------------- superscan
def lo_views(A, f_hz, half=60, z_present=3.0):
    """Integrated view of one frequency from every hop whose trusted window covers it: a carrier on the air is
    seen from every LO; a receiver spur moves with the LO and is seen from some only."""
    P, F, centers, step = A['P'], A['F'], A['centers'], A['info']['step_hz']
    dc, usable = A.get('dc_hz', 1e5), A.get('usable_hz', 8.5e5)
    n = P.shape[2]
    views = []
    for h, c in enumerate(centers):
        off = f_hz - c
        if not (dc <= abs(off) <= usable):
            continue
        j = int(round(off / step)) + n // 2
        a, b = max(0, j - half), min(n, j + half + 1)
        R, _, _ = _mean_residual((P[:, h, a:b] - F[h, a:b][None]).astype(float), MIN_ROWS)
        if R is None or not np.isfinite(R[j - a]):
            continue
        ring = np.concatenate([R[: max(0, j - a - 3)], R[j - a + 4 :]])
        s = robust_sigma(ring)
        zv = float(R[j - a] / s) if np.isfinite(s) and s > 0 else float('nan')
        views.append(
            dict(lo_mhz=float(c / 1e6), offset_khz=float(off / 1e3), z=_f(zv, 2), present=bool(zv >= z_present))
        )
    if len(views) < 2:
        origin = 'single LO (unverified)'
    elif all(v['present'] for v in views):
        origin = f'RF-consistent (all {len(views)} LOs)'
    elif any(v['present'] for v in views):
        origin = (
            'LO spur candidate (only '
            + ', '.join(f"{v['lo_mhz']:.2f}{v['offset_khz']:+.0f}k" for v in views if v['present'])
            + ')'
        )
    else:
        origin = 'not resolved per LO'
    return views, origin


def _row_times(S):
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter('ignore', RuntimeWarning)  # rows of an incomplete sweep have no time stamp
        return np.nanmedian(S['T'], axis=1)


def superscan(A, rate_bound):
    """Integrated-line and drift searches per band, guided-stack limits per unheard pass."""
    import superscan_id as sid

    out = dict(bands=[], stack=[], available=True)
    period = A['timing']['sweep_period_s']
    for Bd in A['bands']:
        S, step = Bd['S'], Bd['S']['step_hz']
        f = S['fsrc']
        steady = [x['f_mhz'] * 1e6 for x in Bd['lines']]
        steady += [t['f_median_hz'] for t in Bd['tracks'] if t['kind'] == 'stable']
        il = integrated_lines(S['B'], f, step, Bd['sig'], exclude_hz=steady)
        for c in il['candidates']:
            c['views'], c['origin'] = lo_views(A, c['f_mhz'] * 1e6)
            c['near_strong_line'] = bool(
                any(
                    abs(c['f_mhz'] - x['f_mhz']) * 1e6 < 25e3 and x['excess_db'] - c['excess_db'] > 10
                    for x in Bd['lines']
                )
            )
        tt = _row_times(S) - A['t_ref']
        # what the per-sweep searches already report: moving tracks (a wide signal is tracked by its centroid, so
        # its half-width counts) and time-frequency events
        moving = [
            (
                np.asarray(t['points'][0]),
                np.asarray(t['points'][1]),
                max(5 * step, 0.5 * (t.get('bw_hz') or 0) + 2 * step),
            )
            for t in Bd['tracks']
            if t['kind'] != 'stable'
        ]
        blobs = [
            (e['t_start_s'], e['t_end_s'], e['f_mhz'] * 1e6, 0.5 * e['width_khz'] * 1e3 + 5 * step)
            for e in Bd['events']
        ]

        def explained(r, fx, tt=tt, moving=moving, blobs=blobs, steady=steady, step=step):
            if _near(fx, steady, 3 * step):
                return True
            t = tt[r]
            if not np.isfinite(t):
                return False
            for ts, fs, half in moving:
                if ts[0] - period <= t <= ts[-1] + period and abs(np.interp(t, ts, fs) - fx) <= half:
                    return True
            return any(a - period <= t <= b + period and abs(fx - fe) <= half for a, b, fe, half in blobs)

        fmid = float(np.nanmean(f))
        dr = drift_search(S['B'], f, step, period, rate_bound(fmid), exclude=explained)
        curves = sid.predicted_curves(A, Bd['band']) if A.get('id', {}).get('available') else []
        for c in dr['candidates']:
            r0, r1 = c['first_look'], c['last_look']
            t0, t1 = tt[r0], tt[r1]
            c['t_start_s'], c['t_end_s'] = _f(t0, 1), _f(t1, 1)
            c['match'] = None
            if not (np.isfinite(t0) and np.isfinite(t1)):
                continue
            tm = 0.5 * (t0 + t1)
            fm = c['f_mhz'] * 1e6 + c['drift_hz_s'] * (tm - t0)
            for label, ts, fs, heard in curves:
                if len(ts) < 2 or not (ts[0] <= tm <= ts[-1]):
                    continue
                fp = float(np.interp(tm, ts, fs))
                rp = float(np.interp(tm, ts[1:], np.diff(fs) / np.diff(ts)))
                if abs(fp - fm) <= sid.GUIDE_HZ and abs(rp - c['drift_hz_s']) <= max(0.3 * abs(rp), 2 * step / period):
                    c['match'] = dict(
                        name=label, predicted_offset_hz=_f(fm - fp, 0), predicted_rate_hz_s=_f(rp, 2), heard=bool(heard)
                    )
                    break
        out['bands'].append(
            dict(
                band=Bd['band']['name'],
                lo_hz=Bd['band']['lo_hz'],
                hi_hz=Bd['band']['hi_hz'],
                tracker_threshold_db=_f(Bd['thr'], 3),
                integrated={k: v for k, v in il.items() if not k.startswith('_')},
                drift=dr,
                _Z=il.get('_Z'),
                _f=f,
                _excluded=np.array([_near(x, steady, 3 * step) for x in f]) if steady else np.zeros(len(f), bool),
            )
        )
        for c in out['bands'][-1]['integrated']['candidates']:
            c.pop('j', None)
    thr = {Bd['band']['name']: Bd['thr'] for Bd in A['bands']}
    seen = set()
    for r in (A.get('id') or {}).get('stacked', []):
        key = (r['norad'], round(r['f_mhz'], 4))
        if key in seen:  # the same downlink listed twice in the transmitter database
            continue
        seen.add(key)
        ex, snr = stack_limit(r, sid.STACK_Z)
        band = next(
            (b['band']['name'] for b in A['bands'] if b['band']['lo_hz'] <= r['f_mhz'] * 1e6 <= b['band']['hi_hz']),
            None,
        )
        out['stack'].append(
            dict(
                norad=r['norad'],
                name=r['name'],
                f_mhz=r['f_mhz'],
                looks=r.get('rows'),
                z=_f(r.get('z'), 2),
                hit=bool(r.get('hit')),
                excess_db=_f(r.get('excess_db'), 3),
                limit_db=_f(ex, 3),
                limit_snr_db=_f(snr, 2),
                tracker_threshold_db=_f(thr.get(band), 3),
                gain_over_tracker_db=_f(float(snr_db(thr[band]) - snr) if band in thr and snr is not None else None, 2),
            )
        )
    for b in out['bands']:  # one row per predicted downlink: chunks across TCA change drift too much to link
        merged, by = [], {}
        for c in b['drift'].get('candidates', []):
            key = (c.get('match') or {}).get('name')
            if key is None:
                merged.append(c)
            elif key in by:
                m = by[key]
                m['chunks'] += c['chunks']
                m['first_look'], m['last_look'] = (
                    min(m['first_look'], c['first_look']),
                    max(m['last_look'], c['last_look']),
                )
                m['t_start_s'], m['t_end_s'] = min(m['t_start_s'], c['t_start_s']), max(m['t_end_s'], c['t_end_s'])
                m.setdefault('drifts_hz_s', [m['drift_hz_s']]).append(c['drift_hz_s'])
            else:
                by[key] = c
                merged.append(c)
        b['drift']['candidates'] = merged
        b['drift']['found'] = len(merged)
    out['stack'].sort(key=lambda x: (x['limit_db'] is None, x['limit_db'] or 0))
    return out


def public(res):
    def clean(b):
        b = {k: v for k, v in b.items() if not k.startswith('_')}
        if isinstance(b.get('drift'), dict):
            b['drift'] = {k: v for k, v in b['drift'].items() if not k.startswith('_')}
        return b

    return {**{k: v for k, v in res.items() if k != 'bands'}, 'bands': [clean(b) for b in res.get('bands', [])]}


def planes_page(A, res, pdf, out, tag, rate_bound=None):
    """The de-Doppler planes (best z per trial drift and frequency cell) and the sensitivity ladder per band."""
    import analyze_hopscan as ah
    import matplotlib.pyplot as plt
    import textwrap

    B = [b for b in res.get('bands', []) if b['drift'].get('ran') and b['drift'].get('_plane') is not None]
    allb = res.get('bands', [])
    if not allb:
        return None
    fig = ah.page(
        pdf,
        'Below the noise floor · de-Doppler planes and depth',
        'each cell summed along each trial drift over a chunk of looks, z = Σ w / √n · a bright streak = a carrier drifting '
        'at that rate · ladder: weakest SNR per bin each search reaches',
    )
    n = len(B[:4])
    cols = 2 if n > 1 else 1
    rows = int(math.ceil(n / cols)) if n else 1
    W, H = 0.62 / cols, 0.74 / rows
    for k, b in enumerate(B[:4]):
        D = b['drift']
        P, dr, fz = D['_plane'], D['_plane_drift_hz_s'], D['_plane_f_hz'] / 1e6
        x0 = 0.04 + (k % cols) * W
        y0 = 0.86 - (k // cols + 1) * H
        ax = fig.add_axes([x0 + 0.03, y0 + 0.06, W - 0.075, H - 0.1])
        hi = max(
            float(D.get('threshold_z') or Z_DRIFT) + 3, float(np.nanpercentile(P, 99.9)) if np.isfinite(P).any() else 10
        )
        im = ax.imshow(
            np.clip(P, 0, hi),
            origin='lower',
            aspect='auto',
            extent=[fz[0], fz[-1], dr[0], dr[-1]],
            cmap='cividis',
            vmin=0,
            vmax=hi,
            interpolation='nearest',
        )
        try:
            ax.contour(
                fz, dr, np.nan_to_num(P, nan=0), levels=[float(D['threshold_z'])], colors=['#ff6b6b'], linewidths=0.8
            )
        except (ValueError, TypeError):
            pass
        for c in D.get('candidates', []):
            ax.plot(
                c['f_mhz'],
                c['drift_hz_s'],
                'o',
                ms=9,
                mfc='none',
                mec='#ffd166' if c.get('match') else '#ff6b6b',
                mew=1.4,
            )
            if c.get('match'):
                ax.annotate(
                    c['match']['name'][:18],
                    (c['f_mhz'], c['drift_hz_s']),
                    xytext=(6, 6),
                    textcoords='offset points',
                    color='#ffd166',
                    fontsize=7.5,
                )
        ax.set_title(
            f"{b['band'].split(' (')[0]} · {D['chunk_looks']} looks/chunk · threshold z {D.get('threshold_z')}",
            fontsize=8.6,
            loc='left',
        )
        ax.set_xlabel('MHz', fontsize=8)
        ax.set_ylabel('drift (Hz/s)', fontsize=8)
        ax.tick_params(labelsize=7)
        cb = fig.colorbar(im, ax=ax, fraction=0.04, pad=0.01)
        cb.ax.tick_params(labelsize=6.5)
        cb.set_label('z', fontsize=7.5)
    if B and n % 2 == 1 and n > 1:  # the free slot explains how to read the planes
        k = n
        x0 = 0.04 + (k % cols) * W
        y0 = 0.86 - (k // cols + 1) * H
        fig.text(
            x0 + 0.03,
            y0 + H - 0.08,
            '\n'.join(
                textwrap.wrap(
                    'How to read a plane: x is the frequency at the chunk start, y the trial drift. A carrier whose '
                    'frequency changes linearly by r Hz/s over a chunk lands at y = r as a compact bright spot; a steady '
                    'carrier lands near 0 Hz/s, the band the integrated search covers instead (blank here). Bursts and '
                    'noise spread thin along x. The red contour is the threshold set by the sign-flipped control: '
                    'everything noise produced over the same trials stayed below it. Contours hugging 0 Hz/s are steady '
                    'carriers seen at the smallest trial drifts; the static-path test rejects them. Circles mark '
                    'candidates, amber when matched to a satellite pass.',
                    58,
                )
            ),
            va='top',
            ha='left',
            fontsize=8.6,
            color='#8fa0bd',
            linespacing=1.45,
        )
    if not B:
        fig.text(
            0.3,
            0.5,
            'drift search not run in any band (see the reasons on the previous page)',
            ha='center',
            color='#8fa0bd',
            fontsize=12,
        )
    if B and not (n % 2 == 1 and n > 1):
        fig.text(
            0.07,
            0.045,
            'Red contour: threshold from the sign-flipped control. Contours hugging 0 Hz/s are steady carriers at the '
            'smallest trial drifts, rejected by the static-path test. Circles: candidates (amber = matched to a pass).',
            fontsize=8.4,
            color='#8fa0bd',
        )
    # depth ladder: one axis (SNR per bin, dB), one row per band and search; the band names head each group
    ax = fig.add_axes([0.765, 0.12, 0.205, 0.72])
    labels, vals, colors, groups = [], [], [], []
    palette = {
        'one look': '#8fa0bd',
        'integrated': '#4e79a7',
        'drift search': '#f28e2b',
        'guided stack': '#59a14f',
    }
    st = {}
    for x in res.get('stack', []):
        bn = next((b['band'] for b in allb if b['lo_hz'] <= x['f_mhz'] * 1e6 <= b['hi_hz']), None)
        if bn and x.get('limit_snr_db') is not None:
            st.setdefault(bn, []).append(x['limit_snr_db'])
    for b in allb[:6]:
        I, D = b['integrated'], b['drift']
        name = b['band'].split(' (')[0]
        first = len(vals)
        for lab, v in (
            ('one look', I.get('limit_look_snr_db')),
            ('integrated', I.get('limit_integrated_snr_db')),
            ('drift search', D.get('limit_snr_db') if D.get('ran') else None),
            ('guided stack', float(np.median(st[b['band']])) if st.get(b['band']) else None),
        ):
            if v is None or not np.isfinite(v):
                continue
            labels.append(lab)
            vals.append(v)
            colors.append(palette[lab])
        if len(vals) > first:
            groups.append((name, first, len(vals) - 1))
    if vals:
        # one gap row between bands, so each group reads as a block under its band name
        ypos, yy0 = [], 0.0
        for gi, (_, a, b_) in enumerate(groups):
            for _k in range(a, b_ + 1):
                ypos.append(yy0)
                yy0 += 1
            yy0 += 0.9
        y = -np.array(ypos)
        ax.barh(y, vals, color=colors, height=0.72)
        for yy, v in zip(y, vals):
            ax.text(v - 0.2, yy, f'{v:+.1f} dB', va='center', ha='right', fontsize=7.5, color='#c9d4e6')
        for name, a, _b in groups:
            ax.text(0.5, y[a] + 0.62, name, fontsize=7.8, color='#c9d4e6', fontweight='bold', va='bottom', ha='right')
        ax.set_yticks(y, labels, fontsize=7.2)
        ax.set_ylim(y.min() - 0.7, y.max() + 1.5)
        ax.axvline(0, color='#ffffff66', lw=0.8)
        ax.set_xlabel('weakest detectable SNR per bin (dB) — further left is deeper', fontsize=8)
        ax.set_title('Depth ladder (no RF gain added)', fontsize=10, loc='left')
        ax.tick_params(axis='x', labelsize=7.5)
        right = max(1.0, max(vals) + 1)
        ax.set_xlim(min(vals) - 0.3 * (right - min(vals)), right)  # room for the value labels left of the bars
    name = f'{tag}_p12_subnoise_planes.png'
    fig.savefig(out / name, dpi=110)
    pdf.savefig(fig)
    plt.close(fig)
    return name


def totals(res):
    B = res.get('bands', [])
    lines = [c for b in B for c in b['integrated']['candidates']]
    drifts = [c for b in B for c in b['drift'].get('candidates', [])]
    return dict(
        integrated_lines=len(lines),
        integrated_lines_persistent=sum(c['persistent'] for c in lines),
        integrated_lines_rf=sum(c.get('origin', '').startswith('RF') for c in lines),
        drift_candidates=len(drifts),
        drift_sub_noise=sum(bool(c.get('sub_noise')) for c in drifts),
        drift_matched=sum(bool(c.get('match')) for c in drifts),
        control_dips=sum(b['integrated'].get('control_dips', 0) for b in B),
        control_drift_hits=sum(b['drift'].get('control_hits', 0) for b in B),
        stack_passes=len(res.get('stack', [])),
        stack_hits=sum(x['hit'] for x in res.get('stack', [])),
    )


def page(A, res, pdf, out, tag, title_extra=''):
    """One page: integrated z-spectrum per band, candidates, limits and controls."""
    import analyze_hopscan as ah
    import matplotlib.pyplot as plt
    import textwrap

    B = res.get('bands', [])
    T = totals(res)
    fig = ah.page(
        pdf,
        'Below the noise floor' + title_extra,
        'processing gain instead of RF gain · integrated lines (trimmed time-mean), blind drift search, guided-stack limits · '
        'levels relative to the floor; SNR per bin, negative = under the noise',
    )
    nb = max(1, min(len(B), 4))
    for k, b in enumerate(B[:4]):
        h = 0.62 / nb
        ax = fig.add_axes([0.06, 0.86 - (k + 1) * h + 0.04, 0.5, h - 0.075])
        Z, f = b.get('_Z'), b.get('_f')
        if Z is not None:
            fm = f / 1e6
            Z = np.where(b.get('_excluded', np.zeros(len(Z), bool)), np.nan, Z)  # carriers the per-sweep search reports
            ax.plot(fm, np.clip(Z, -8, 25), color='#8fa0bd', lw=0.4)
            ax.axhline(Z_LINE, color=ah.C2, lw=0.8, ls='--')
            ax.axhline(-Z_LINE, color='#5b6b86', lw=0.6, ls=':')
            for c in b['integrated']['candidates']:
                ax.plot(
                    c['f_mhz'],
                    min(c['z'], 25),
                    'o',
                    ms=4,
                    color=ah.C4 if c['origin'].startswith('RF') else ah.C3,
                    zorder=4,
                )
            for c in b['drift'].get('candidates', []):
                ax.plot(c['f_mhz'], -6.5, '^', ms=5, color=ah.C1 if c.get('match') else ah.C5, zorder=4)
            ax.set_ylim(-8, 25)
            ax.set_xlim(np.nanmin(fm), np.nanmax(fm))
        I = b['integrated']
        if Z is None:
            ax.set_xticks([])
            ax.set_yticks([])
            ax.text(
                0.5,
                0.5,
                f"{I.get('looks', 0)} look{'' if I.get('looks') == 1 else 's'} per bin: no integration ({I.get('reason', '')})",
                transform=ax.transAxes,
                ha='center',
                va='center',
                color='#8fa0bd',
                fontsize=9,
            )
        ax.set_title(
            f"{b['band']} · {I.get('looks_median', I.get('looks', 0))} looks"
            + (
                f" · σ {I['sigma_look_db']:.3f} → {I['sigma_integrated_db']:.4f} dB"
                if I.get('sigma_integrated_db')
                else ''
            ),
            fontsize=8.5,
            loc='left',
        )
        ax.set_ylabel('z', fontsize=8)
        ax.tick_params(labelsize=7)
    if B:
        fig.axes[-1].set_xlabel(
            'MHz (o integrated line: green RF-consistent, red spur/unverified · ▲ drift candidate, blue = matches a prediction)',
            fontsize=8,
        )

    def short(origin):
        o = origin or ''
        if o.startswith('RF-consistent'):
            return 'RF, ' + o[o.find('all ') + 4 :].rstrip(')')
        if o.startswith('LO spur candidate'):
            return 'LO spur? ' + o[o.find('(') :][:20]
        return {
            'single LO (unverified)': '1 LO, unverified',
            'not resolved per LO': 'per-LO unresolved',
            'one LO per bin (retune to verify)': '1 LO, retune to verify',
        }.get(o, o[:24])

    drift_rows, line_rows = [], []
    for b in B:
        for c in b['drift'].get('candidates', [])[:6]:
            drift_rows.append(
                [
                    f"{c['f_mhz']:.5f}",
                    f"drift {c['drift_hz_s']:+.1f} Hz/s" + ('' if c.get('sub_noise') else ' ·vis'),
                    f"{c['snr_db']:+.1f}" if c.get('snr_db') is not None else '',
                    f"{c['z']:.1f}",
                    f"{c['z_per_look']:.1f}" if c.get('z_per_look') is not None else '',
                    f"{c.get('t_start_s') or 0:.0f}–{c.get('t_end_s') or 0:.0f} s"
                    + (f" ×{c['chunks']}" if c.get('chunks', 1) > 1 else ''),
                    (c['match']['name'][:24] if c.get('match') else 'unmatched'),
                ]
            )
        for c in b['integrated']['candidates'][:6]:
            line_rows.append(
                [
                    f"{c['f_mhz']:.5f}",
                    'line',
                    f"{c['snr_db']:+.1f}",
                    f"{c['z']:.1f}",
                    f"{c['z_per_look']:.1f}" if c.get('z_per_look') is not None else '',
                    ('both halves' if c['persistent'] else 'one half')
                    + (' · skirt' if c.get('near_strong_line') else ''),
                    short(c.get('origin')),
                ]
            )
    rows = drift_rows[:8] + line_rows[: 18 - min(len(drift_rows), 8)]  # drifting carriers first: the rarer find
    at = fig.add_axes([0.6, 0.38, 0.38, 0.48])
    at.axis('off')
    if rows:
        tb = at.table(
            cellText=rows[:18],
            colLabels=['MHz', 'kind', 'SNR dB', 'z', 'z/look', 'persistence · time', 'origin / match'],
            loc='upper left',
            cellLoc='left',
            colWidths=[0.13, 0.17, 0.09, 0.07, 0.08, 0.2, 0.26],
        )
        tb.auto_set_font_size(False)
        tb.set_fontsize(7.4)
        for (r_, _), cell in tb.get_celld().items():
            cell.set_facecolor(ah.PANEL if r_ else '#14203a')
            cell.set_edgecolor('#2b3a55')
            cell.set_text_props(color=ah.FG)
            cell.set_height(0.045)
    else:
        at.text(
            0.5,
            0.6,
            'no carrier below the per-sweep floor passed the searches'
            if any(not b['integrated'].get('reason') for b in B)
            else 'too few looks per bin for integration in this run',
            ha='center',
            color='#8fa0bd',
            fontsize=12,
        )
    lines = []
    short_looks = [b['band'].split(' (')[0] for b in B if b['integrated'].get('reason')]
    if short_looks:  # e.g. sat-all: one look per hop in a 10-minute run
        looks = max((b['integrated'].get('looks') or 0) for b in B)
        lines.append(
            f"No integration in {len(short_looks)} of {len(B)} bands ({', '.join(short_looks[:4])}{' …' if len(short_looks) > 4 else ''}): "
            f"{looks} look{'' if looks == 1 else 's'} per bin, at least {MIN_ROWS} are needed. A longer run or a narrower plan "
            'revisits each hop often enough; the per-sweep searches still ran.'
        )
    for b in B:
        I, D = b['integrated'], b['drift']
        if I.get('reason'):
            continue
        lim = (
            f"{b['band'].split(' (')[0]}: one look {I.get('limit_look_snr_db')} dB SNR/bin → integrated {I.get('limit_integrated_snr_db')} dB "
            f"(+{I.get('processing_gain_db')} dB, no RF gain)"
        )
        lim += (
            f" · drift {D.get('limit_snr_db')} dB ({D['chunk_looks']} looks, {D['drifts']} drifts)"
            if D.get('ran')
            else f" · drift search not run: {D.get('reason')}"
        )
        lines.append(lim)
    st = [x for x in res.get('stack', []) if x['limit_snr_db'] is not None]
    if st:
        med = float(np.median([x['limit_snr_db'] for x in st]))
        best = st[0]
        lines.append(
            f"Guided Doppler stack, {len(st)} downlinks of predicted passes: median limit {med:+.1f} dB SNR/bin (3-bin residual); "
            f"deepest {best['name']} {best['f_mhz']:.3f} MHz {best['limit_snr_db']:+.1f} dB over {best['looks']} looks; {T['stack_hits']} detected."
        )
    zl = [b['integrated']['threshold_z'] for b in B if b['integrated'].get('threshold_z')]
    zd = [b['drift']['threshold_z'] for b in B if b['drift'].get('ran')]
    ctl = (
        f"Controls set the thresholds: a candidate must beat the deepest dip below the baseline and the largest drift-sum of the "
        f"sign-flipped residual in its band (lines {min(zl):.1f}–{max(zl):.1f}σ"
        + (f", drift {min(zd):.1f}–{max(zd):.1f}σ). " if zd else '). ')
        if zl
        else 'Controls: negative dips and the sign-flipped residual set the thresholds. '
    )
    lines.append(
        ctl + f"{_n(T['integrated_lines'], 'integrated line')} ({T['integrated_lines_persistent']} in both halves, "
        f"{T['integrated_lines_rf']} seen from every LO), {_n(T['drift_candidates'], 'drift candidate')} "
        f"({T['drift_sub_noise']} under the per-look threshold"
        + (
            f", {T['drift_candidates'] - T['drift_sub_noise']} visible per look but missed by the tracker (·vis)"
            if T['drift_candidates'] > T['drift_sub_noise']
            else ''
        )
        + f"; {T['drift_matched']} on a predicted Doppler curve). Candidates are PSD evidence only."
    )
    fig.text(
        0.06,
        0.215,
        '\n'.join(x for line in lines for x in textwrap.wrap(line, 200)),
        fontsize=8.2,
        va='top',
        color='#c9d4e6',
        linespacing=1.35,
    )
    name = f'{tag}_p12_subnoise.png'
    fig.savefig(out / name, dpi=110)
    pdf.savefig(fig)
    plt.close(fig)
    return name


def write_csv(res, out, tag):
    import csv

    with open(out / f'{tag}_subnoise.csv', 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(
            [
                'band',
                'kind',
                'f_mhz',
                'snr_db',
                'excess_db',
                'z',
                'z_per_look',
                'looks',
                'persistent',
                'drift_hz_s',
                't_start_s',
                't_end_s',
                'origin_or_match',
                'views',
            ]
        )
        for b in res.get('bands', []):
            for c in b['integrated']['candidates']:
                w.writerow(
                    [
                        b['band'],
                        'integrated line',
                        f"{c['f_mhz']:.6f}",
                        f"{c['snr_db']:.2f}",
                        f"{c['excess_db']:.4f}",
                        f"{c['z']:.2f}",
                        '' if c.get('z_per_look') is None else f"{c['z_per_look']:.2f}",
                        c['looks'],
                        c['persistent'],
                        '',
                        '',
                        '',
                        c.get('origin', ''),
                        '; '.join(
                            f"LO {v['lo_mhz']:.2f} {v['offset_khz']:+.0f} kHz z {v['z']}" for v in c.get('views', [])
                        ),
                    ]
                )
            for c in b['drift'].get('candidates', []):
                w.writerow(
                    [
                        b['band'],
                        'drift',
                        f"{c['f_mhz']:.6f}",
                        '' if c.get('snr_db') is None else f"{c['snr_db']:.2f}",
                        '',
                        f"{c['z']:.2f}",
                        '' if c.get('z_per_look') is None else f"{c['z_per_look']:.2f}",
                        c['last_look'] - c['first_look'] + 1,
                        '',
                        f"{c['drift_hz_s']:.3f}",
                        '' if c.get('t_start_s') is None else c['t_start_s'],
                        '' if c.get('t_end_s') is None else c['t_end_s'],
                        (c['match'] or {}).get('name', ''),
                        '',
                    ]
                )
        for x in res.get('stack', []):
            w.writerow(
                [
                    '',
                    'guided stack limit',
                    f"{x['f_mhz']:.6f}",
                    '' if x['limit_snr_db'] is None else f"{x['limit_snr_db']:.2f}",
                    '' if x['limit_db'] is None else f"{x['limit_db']:.4f}",
                    '' if x['z'] is None else x['z'],
                    '',
                    x['looks'],
                    '',
                    '',
                    '',
                    '',
                    f"{x['name']} ({x['norad']}){' detected' if x['hit'] else ''}",
                    '',
                ]
            )


# --------------------------------------------------------------------------------------------------- hopscan
def hopscan(A, v_leo=7.6e3, r_min=300e3, c_light=299792458.0):
    """The same searches on a hop-scan residual (artifact template and slow floor removed; hop centres masked)."""
    f = np.asarray(A['f'], float) * 1e6
    step = float(A['step'])
    Res = np.array(A['Res'], float)
    for c in np.asarray(A['centers'], float):
        Res[:, np.abs(f - c) < 12e3] = np.nan
    known = [c['f_mhz'] * 1e6 for c in A['cand']]
    il = integrated_lines(Res, f, step, float(A['sd_t']), exclude_hz=known)
    for c in il['candidates']:
        c['views'], c['origin'] = [], 'one LO per bin (retune to verify)'
        c['near_strong_line'] = bool(
            any(
                abs(c['f_mhz'] - x['f_mhz']) * 1e6 < 25e3 and x['peak_excess_db'] - c['excess_db'] > 10
                for x in A['cand']
            )
        )
        c.pop('j', None)
    period = float(np.median(A['period'])) if len(A['period']) else 0.0
    fmid = float(np.nanmean(f))
    dr = drift_search(
        Res, f, step, period, fmid * v_leo**2 / (c_light * r_min), exclude=lambda r, fx: _near(fx, known, 3 * step)
    )
    t0 = A['T0'][:, 0] - A['T0'][0, 0]
    for c in dr['candidates']:
        c['t_start_s'], c['t_end_s'], c['match'] = _f(t0[c['first_look']], 1), _f(t0[c['last_look']], 1), None
    band = dict(
        band=f'{f[0] / 1e6:.3f}–{f[-1] / 1e6:.3f} MHz',
        lo_hz=float(f[0]),
        hi_hz=float(f[-1]),
        tracker_threshold_db=None,
        integrated={k: v for k, v in il.items() if not k.startswith('_')},
        drift=dr,
        _Z=il.get('_Z'),
        _f=f,
        _excluded=np.array([_near(x, known, 3 * step) for x in f]) if known else np.zeros(len(f), bool),
    )
    return dict(available=True, bands=[band], stack=[])
