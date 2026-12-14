"""Doppler math, made visible: one page per candidate and an interactive explorer for the run.

For every Doppler candidate of tools/doppler_post.py:

* Waterfall around the predicted curve (residual dB over the floor, every sweep) with the fitted model and the
  measured points, and the same data de-Dopplered: each sweep shifted by the model frequency at its own time, so a
  correct model turns the satellite into a vertical line at 0 Hz. The stack of the de-Dopplered sweeps (linear mean)
  is a noncoherent power stack. Its robust off-centre contrast is descriptive, not a Gaussian detection significance.
* Fit landscape: chi-square over timing dt and offset (drift profiled out analytically at every cell), with the
  approximate 68.3 / 95.4 / 99.7 % joint regions using finite-sample F thresholds.
  These require independent, homoscedastic Gaussian frequency errors and a locally valid model. An elongated valley is the
  offset-timing degeneracy of a low pass; a closed ellipse is a constrained dt.
* Parameter uncertainties and correlations from the Jacobian at the solution, sigma^2 = RSS / (n - p):
  d f/d offset = 1, d f/d drift = t - t_mid, d f/d dt = -f_ref * rr'(t + dt) / c.
* Line-of-sight velocity measured from the carrier, v_r = -c * (f - offset - drift * (t - t_mid) - f_ref) / f_ref,
  against the SGP4 range rate; Doppler rate measured by local fits against the model rate, with the jerk at TCA.
* Residual diagnostics: histogram against the Gaussian of the fit sigma, skewness, excess kurtosis and the
  Durbin-Watson statistic (about 2 for white residuals, well below 2 when the model leaves structure).

The explorer (<tag>_doppler_explorer.html, self-contained) carries the waterfall crops, the SGP4 range-rate grid and
the points, and recomputes the model, the de-Dopplered view and the residual rms live while dt, offset and drift are
moved. Levels are relative; identities stay PSD evidence.
"""

import base64
import json
import math

import numpy as np
from soapypower import doppler_evidence as de

C = 299792458.0
DCHI2 = (2.30, 6.18, 11.83)  # joint 68.3 / 95.4 / 99.73 % for two parameters
SEQ = 'cividis'  # perceptually uniform sequential map that survives colour-vision deficiencies
DIV = 'RdBu_r'


def _f(x, d=3):
    return None if x is None or not np.isfinite(x) else round(float(x), d)


def band_for(A, f_hz):
    for Bd in A['bands']:
        b = Bd['band']
        if b['lo_hz'] - 20e3 <= f_hz <= b['hi_hz'] + 20e3:
            return Bd
    return None


def _row_times(T, cols):
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter('ignore', RuntimeWarning)
        return np.nanmedian(T[:, cols], axis=1)


def crop(A, c, margin_hz=4e3, dedop_half_hz=None):
    """Waterfall around the predicted Doppler curve, its de-Dopplered copy and the stacked profile."""
    Bd = band_for(A, c['f_ref_hz'])
    if Bd is None or c.get('_fp') is None:
        return None
    S = Bd['S']
    fp = c['_fp']
    X = c.get('_fitctx') or {}
    model = c['_model'][0]
    f_ref = c['f_ref_hz']
    off = X.get('offset', 0.0)
    dop = f_ref * np.nanmax(np.abs(fp['rr'])) / C
    half = dop + abs(off) + margin_hz
    fsrc = S['fsrc']
    cols = np.flatnonzero(np.abs(fsrc - f_ref) <= half)
    if len(cols) < 8:
        return None
    t_rows = _row_times(S['T'], cols)
    pad = 120.0
    rows = np.flatnonzero(np.isfinite(t_rows) & (t_rows >= fp['t'][0] - pad) & (t_rows <= fp['t'][-1] + pad))
    if len(rows) < 3:
        return None
    Z = S['D'][np.ix_(rows, cols)]
    fa = fsrc[cols]
    tr = t_rows[rows]
    step = float(np.median(np.diff(fa)))
    rms = (c.get('fit') or {}).get('rms_hz') or (c.get('fit') or {}).get('rms_offset_only_hz') or 500.0
    # wide enough that the off-centre spread rests on dozens of cells, not a handful
    dh = dedop_half_hz or max(float(np.clip(4 * rms + 1500, 2500, 8000)), 25 * step)
    dd = np.arange(-dh, dh + step / 2, step)
    # Each hop was measured at its own time. A sweep median can shift a
    # fast Doppler carrier by many bins at a hop boundary.
    cell_t = S['T'][np.ix_(rows, cols)]
    fm = model(cell_t)
    Zd = np.full((len(rows), len(dd)), np.nan)
    for k in range(len(rows)):
        coords = fa - fm[k]
        order = np.argsort(coords)
        coord = coords[order]
        j = np.clip(np.searchsorted(coord, dd), 1, len(coord) - 1)
        j = np.where(np.abs(coord[j - 1] - dd) < np.abs(coord[j] - dd), j - 1, j)
        ok = np.isfinite(coord[j]) & (np.abs(coord[j] - dd) <= 0.51 * step)
        Zd[k, ok] = Z[k, order[j[ok]]]
    with np.errstate(invalid='ignore', divide='ignore'):
        lin = np.where(np.isfinite(Zd), 10 ** (Zd / 10), np.nan)
        n = np.isfinite(lin).sum(0)
        prof = 10 * np.log10(np.nansum(lin, 0) / np.maximum(n, 1))
    prof[n < 3] = np.nan
    side = np.abs(dd) > max(1500.0, 2.5 * rms)
    base = np.nanmedian(prof[side]) if np.isfinite(prof[side]).any() else np.nan
    spread = 1.4826 * np.nanmedian(np.abs(prof[side] - base)) if np.isfinite(base) else np.nan
    centre = np.abs(dd) <= max(2 * step, 0.5 * rms)
    peak = float(np.nanmax(prof[centre])) if np.isfinite(prof[centre]).any() else np.nan
    z = (peak - base) / spread if np.isfinite(spread) and spread > 0 else np.nan
    return dict(
        t=tr,
        f=fa,
        Z=Z,
        dd=dd,
        Zd=Zd,
        prof=prof,
        prof_n=n,
        stack_z=_f(z, 2),
        stack_excess_db=_f(peak - base, 3),
        rows_in_pass=int(np.isfinite(Zd).any(axis=1).sum()),
        cell_t=cell_t,
        source_rows=rows,
        source_cols=cols,
        step=step,
    )


def fit_stats(c, dt_span=90.0, n_dt=181, n_off=121):
    """Uncertainties, correlations, residual tests and the chi-square landscape over (dt, offset)."""
    P = c.get('_points')
    X = c.get('_fitctx')
    if P is None or X is None or len(P['t']) < 3:
        return None
    fp, f_ref, tm = c['_fp'], X['f_ref'], X['t_mid']
    t, f = np.asarray(P['t'], float), np.asarray(P['f'], float)
    model = c['_model'][0]
    r = f - model(t)
    n = len(t)
    p = min(X.get('free', 1), n - 1)
    if not np.isfinite(t).all() or not np.isfinite(f).all() or not np.isfinite(r).all():
        return None
    rss = float(np.sum(r**2))
    sigma = math.sqrt(rss / max(n - p, 1))
    drr = np.interp(t + X['dt'], fp['t'], fp['drr'])
    J = np.vstack([np.ones(n), t - tm, -f_ref * drr / C]).T[:, :p]
    names = ['offset', 'drift', 'dt'][:p]
    # Scale the columns before SVD; squaring the condition number in J.T@J
    # gives deceptively finite errors for an unidentifiable timing/drift fit.
    scale = np.linalg.norm(J, axis=0)
    err, corr = np.full(p, np.nan), np.full((p, p), np.nan)
    rank = 0
    if np.all(scale > 0):
        _, singular, vt = np.linalg.svd(J / scale, full_matrices=False)
        rank = int(np.sum(singular > singular[0] * max(J.shape) * np.finfo(float).eps))
        if rank == p and sigma > 0:
            cov = sigma**2 * ((vt.T / singular**2) @ vt) / np.outer(scale, scale)
            err = np.sqrt(np.maximum(np.diag(cov), 0))
            with np.errstate(invalid='ignore', divide='ignore'):
                corr = cov / np.outer(err, err)
    o = np.argsort(t)
    rr_ = r[o]
    dw = float(np.sum(np.diff(rr_) ** 2) / rss) if rss > 0 and n > 2 else float('nan')
    sd = np.std(r)
    skew = float(np.mean(((r - r.mean()) / sd) ** 3)) if sd > 0 else float('nan')
    kurt = float(np.mean(((r - r.mean()) / sd) ** 4) - 3) if sd > 0 else float('nan')
    out = dict(
        n=n,
        p=p,
        sigma_hz=sigma,
        names=names,
        err=dict(zip(names, map(float, err))),
        corr=corr,
        durbin_watson=dw,
        skew=skew,
        excess_kurtosis=kurt,
        resid=r,
        chi2_dof=None,  # estimating sigma from this RSS forces reduced chi-square to 1
        rank=rank,
        uncertainty_basis='local IID Gaussian residual approximation; systematic and orbit errors excluded',
    )
    if n >= 4 and sigma > 0:
        # chi-square over (dt, offset); drift profiled out exactly (linear least squares in one unknown). The window
        # follows the uncertainties, so a tight fit is a visible ellipse and a degenerate one a long valley.
        e_dt = float(err[2]) if p >= 3 and np.isfinite(err[2]) else dt_span
        half_dt = float(np.clip(6 * e_dt, 0.05, dt_span))
        dts = X['dt_best'] + np.linspace(-half_dt, half_dt, n_dt)
        e_off = float(err[0]) if np.isfinite(err[0]) and err[0] > 0 else sigma
        w = max(6 * e_off, 0.5)
        if p < 3:  # timing not fitted: the offset follows the Doppler rate along the valley, so show all of it
            w = max(w, 1.1 * float(np.mean(np.abs(f_ref * drr / C))) * half_dt)
        offs = X['offset'] + np.linspace(-w, w, n_off)
        x = t - tm
        sxx = float(np.sum(x * x)) if p >= 2 else 0.0
        chi = np.full((n_dt, n_off), np.nan)
        v_off, v_chi = np.full(n_dt, np.nan), np.full(n_dt, np.nan)  # the valley floor, solved exactly at every dt
        G = np.vstack([np.ones(n), x]).T if sxx > 0 else np.ones((n, 1))
        for i, dt in enumerate(dts):
            pr = f_ref * (1 - np.interp(t + dt, fp['t'], fp['rr'], left=np.nan, right=np.nan) / C)
            if not np.isfinite(pr).all():
                continue
            r0 = f - pr
            coef = np.linalg.lstsq(G, r0, rcond=None)[0]
            v_off[i] = coef[0]  # offset at t_mid (x = t - t_mid)
            v_chi[i] = float(np.sum((r0 - G @ coef) ** 2))
            d = r0[:, None] - offs[None, :]
            if sxx > 0:
                b = (x @ d) / sxx
                d = d - x[:, None] * b[None, :]
            chi[i] = np.sum(d * d, 0)
        if np.isfinite(chi).any():
            k = np.unravel_index(np.nanargmin(chi), chi.shape)
            m = float(min(np.nanmin(chi), np.nanmin(v_chi)))
            profile_dof = n - (3 if sxx > 0 else 2)
            variance = m / profile_dof
            if variance <= 0 or not np.isfinite(variance):
                return out
            from scipy.stats import f as f_distribution

            levels = 2 * f_distribution.ppf([0.682689492, 0.954499736, 0.997300204], 2, profile_dof)
            out.update(
                confidence_levels=levels,
                profile_dof=profile_dof,
                dts=dts,
                offs=offs,
                chi=(chi - m) / variance,
                best_dt=float(dts[k[0]]),
                best_off=float(offs[k[1]]),
                valley_off=v_off,
                valley_chi=(v_chi - m) / variance,
            )
    return out


def _pm(x):
    """An uncertainty with sensible digits and no exponent."""
    if x is None or not np.isfinite(x):
        return '—'
    a = abs(x)
    return f'{x:.0f}' if a >= 10 else f'{x:.1f}' if a >= 1 else f'{x:.2g}'


def _rates(t, f, period):
    import doppler_post as dp

    return dp._rates(np.asarray(t, float), np.asarray(f, float), period)


def math_page(A, c, pdf, out, tag, index):
    """One dense page of Doppler mathematics for one candidate."""
    import analyze_hopscan as ah
    import matplotlib.pyplot as plt

    fp, P, X = c.get('_fp'), c.get('_points'), c.get('_fitctx')
    if fp is None or P is None or X is None:
        return None
    t_ref = A['t_ref']
    model, rate = c['_model']
    f_ref = X['f_ref']
    W = crop(A, c)
    S = fit_stats(c)
    fig = ah.page(
        pdf,
        f"Doppler math · {c['name']} ({c['norad']})",
        'f_obs = f_ref(1 − ṙ(t+Δt)/c) + Δf + ḟ(t−t_m) · noncoherent power stack · conditional IID-Gaussian fit regions · residual diagnostics',
    )
    cm = plt.get_cmap('magma')
    # --- raw waterfall around the curve, model and points --------------------------------------------------
    if W is not None:
        vmin, vmax = np.nanpercentile(W['Z'], [5, 99.7]) if np.isfinite(W['Z']).any() else (0, 1)
        ax = fig.add_axes([0.05, 0.53, 0.31, 0.33])
        ext = [W['t'][0] - t_ref, W['t'][-1] - t_ref, (W['f'][0] - f_ref) / 1e3, (W['f'][-1] - f_ref) / 1e3]
        Bd = band_for(A, f_ref)
        grid = Bd['S']
        if all(key in grid for key in ('hop', 'hops', 'T0', 'T1')):
            from waterfall_geometry import dwell_mesh

            source_cols = W['source_cols']
            hop = grid['hop'][source_cols]
            cuts = np.r_[0, np.flatnonzero(hop[1:] != hop[:-1]) + 1, len(hop)]
            for lo, hi in zip(cuts[:-1], cuts[1:]):
                if hop[lo] < 0:
                    continue
                h = list(grid['hops']).index(hop[lo])
                edges, paint = dwell_mesh(
                    W['Z'][:, lo:hi], grid['T0'][W['source_rows'], h], grid['T1'][W['source_rows'], h]
                )
                if len(edges):
                    fe = np.r_[W['f'][lo:hi] - W['step'] / 2, W['f'][hi - 1] + W['step'] / 2]
                    ax.pcolormesh(
                        edges - t_ref,
                        (fe - f_ref) / 1e3,
                        np.ma.masked_invalid(paint.T),
                        cmap=cm,
                        vmin=vmin,
                        vmax=vmax,
                        shading='flat',
                        rasterized=True,
                    )
        else:
            # Synthetic/legacy grids have point timestamps only: explicitly show samples.
            ax.pcolormesh(
                W['t'] - t_ref,
                (W['f'] - f_ref) / 1e3,
                np.ma.masked_invalid(W['Z'].T),
                shading='nearest',
                cmap=cm,
                vmin=vmin,
                vmax=vmax,
                rasterized=True,
            )
        tt = np.linspace(fp['t'][0] - X['dt'], fp['t'][-1] - X['dt'], 600)
        ax.plot(tt - t_ref, (model(tt) - f_ref) / 1e3, color='#7fd1ff', lw=1.0, ls='--', label='fitted model')
        ax.scatter(
            P['t'] - t_ref, (P['f'] - f_ref) / 1e3, s=16, facecolor='none', edgecolor='w', lw=0.9, label='measured'
        )
        if c.get('_extension'):
            E = c['_extension']
            ax.scatter(
                E['t'] - t_ref,
                (E['f'] - f_ref) / 1e3,
                s=18,
                marker='D',
                facecolor='none',
                edgecolor='#ffd166',
                lw=0.9,
                label='along prediction',
            )
        tca = fp['tca']['t'] - X['dt'] - t_ref
        if ext[0] <= tca <= ext[1]:
            ax.axvline(tca, color='#ffffff55', lw=0.8)
            ax.text(
                tca,
                ext[3],
                'TCA',
                color='#c9d4e6',
                fontsize=7.5,
                va='top',
                ha='right' if tca > (ext[0] + ext[1]) / 2 else 'left',
            )
        ax.set_xlim(ext[0], ext[1])
        ax.set_ylim(ext[2], ext[3])
        ax.set_xlabel('seconds since scan start', fontsize=8.5)
        ax.set_ylabel('f − f_ref (kHz)', fontsize=8.5)
        ax.set_title('Waterfall around the predicted curve (residual dB over floor)', fontsize=9.5, loc='left')
        ax.legend(fontsize=7, loc='upper right', framealpha=0.35)
        ax.tick_params(labelsize=7.5)
        # --- de-Dopplered waterfall and its stack --------------------------------------------------------------
        a2 = fig.add_axes([0.40, 0.53, 0.20, 0.33])
        e2 = [-0.5, len(W['t']) - 0.5, W['dd'][0] - W['step'] / 2, W['dd'][-1] + W['step'] / 2]
        a2.imshow(
            W['Zd'].T, origin='lower', aspect='auto', extent=e2, cmap=cm, vmin=vmin, vmax=vmax, interpolation='nearest'
        )
        a2.axhline(0, color='#7fd1ff', lw=0.8, ls='--')
        a2.set_xlabel('captured sweep index (per-bin time correction)', fontsize=8)
        a2.set_ylabel('f − model (Hz)', fontsize=8.5)
        a2.set_title('De-Dopplered: model removed', fontsize=9.5, loc='left')
        a2.tick_params(labelsize=7.5)
        a3 = fig.add_axes([0.605, 0.53, 0.07, 0.33], sharey=a2)
        a3.plot(W['prof'], W['dd'], color='#ffd166', lw=1.0)
        a3.axhline(0, color='#7fd1ff', lw=0.8, ls='--')
        a3.set_xlabel('stack dB', fontsize=8)
        a3.tick_params(labelsize=7, labelleft=False)
        a3.set_title(f"contrast {W['stack_z']:.0f}" if W['stack_z'] is not None else 'stack', fontsize=9, loc='left')
    # --- chi-square landscape ----------------------------------------------------------------------------------
    if S and 'chi' in S:
        a4 = fig.add_axes([0.72, 0.53, 0.25, 0.33])
        from matplotlib.colors import PowerNorm

        chi = np.minimum(S['chi'], 100)
        im = a4.imshow(
            chi.T,
            origin='lower',
            aspect='auto',
            extent=[S['dts'][0], S['dts'][-1], S['offs'][0], S['offs'][-1]],
            cmap=SEQ + '_r',
            norm=PowerNorm(0.35, vmin=0, vmax=100),
            interpolation='bilinear',
        )
        a4.contour(
            S['dts'],
            S['offs'],
            S['chi'].T,
            levels=list(S['confidence_levels']),
            colors=['#ffffff', '#ffffffaa', '#ffffff66'],
            linewidths=[1.2, 0.9, 0.7],
        )
        a4.grid(False)
        a4.plot(S['best_dt'], S['best_off'], '+', color='#ff6b6b', ms=10, mew=1.6)
        if S['dts'][0] <= 0 <= S['dts'][-1]:
            a4.axvline(0, color='#7fd1ff', lw=0.7, ls=':')
        a4.set_xlabel('timing Δt (s)', fontsize=8.5)
        a4.set_ylabel('offset Δf (Hz)', fontsize=8.5)
        a4.set_title('Profile ΔRSS/s² · approximate 68 / 95 / 99.7 %', fontsize=9.5, loc='left')
        if S['p'] < 3:
            # the valley floor is narrower than a cell when it runs over kilohertz: draw the finite-sample profile region along it
            vo, vc = S['valley_off'], S['valley_chi']
            a4.plot(S['dts'], vo, color='#ffffff66', lw=0.8, ls=':')
            sel = np.isfinite(vc) & (vc <= S['confidence_levels'][-1])
            a4.plot(np.where(sel, S['dts'], np.nan), np.where(sel, vo, np.nan), color='#ffffff', lw=1.8)
            a4.text(
                0.02,
                0.97,
                'Δt not fitted: the valley is the offset–timing trade-off',
                transform=a4.transAxes,
                fontsize=7.6,
                color='#ffd166',
                va='top',
            )
        a4.tick_params(labelsize=7.5)
        cb = fig.colorbar(im, ax=a4, fraction=0.05, pad=0.01)
        cb.ax.tick_params(labelsize=7)
        cb.set_label('ΔRSS / s²', fontsize=8)
    # --- line-of-sight velocity --------------------------------------------------------------------------------
    a5 = fig.add_axes([0.05, 0.08, 0.2, 0.33])
    vr = -C * (P['f'] - X['offset'] - X['drift'] * (P['t'] - X['t_mid']) - f_ref) / f_ref / 1e3
    tt = np.linspace(fp['t'][0] - X['dt'], fp['t'][-1] - X['dt'], 600)
    a5.plot(
        tt - t_ref,
        np.interp(tt + X['dt'], fp['t'], fp['rr'], left=np.nan, right=np.nan) / 1e3,
        color='#8fa0bd',
        lw=1.0,
        label='SGP4 ṙ(t+Δt)',
    )
    a5.scatter(P['t'] - t_ref, vr, s=14, color='#ffd166', zorder=3, label='measured −c·Δf/f')
    a5.axhline(0, color='#ffffff33', lw=0.7)
    a5.set_xlabel('seconds since scan start', fontsize=8.5)
    a5.set_ylabel('line-of-sight velocity (km/s)', fontsize=8.5)
    a5.set_title('Range rate from the carrier', fontsize=9.5, loc='left')
    a5.legend(fontsize=7, framealpha=0.35)
    a5.tick_params(labelsize=7.5)
    # --- Doppler rate ------------------------------------------------------------------------------------------
    a6 = fig.add_axes([0.29, 0.08, 0.2, 0.33])
    a6.plot(tt - t_ref, rate(tt), color='#8fa0bd', lw=1.0, label='model ḟ')
    tr_, rr_ = _rates(P['t'], P['f'], A['timing']['sweep_period_s'])
    if len(rr_):
        a6.scatter(tr_ - t_ref, rr_, s=14, color='#06d6a0', zorder=3, label='measured (local fits)')
    tca = fp['tca']['t'] - X['dt']
    # Evaluate at aligned closest approach; extrema need not occur exactly at TCA.
    rt = rate(tt)
    jk = np.gradient(rt, tt)
    rate_tca = float(np.asarray(rate(np.array([tca])))[0])
    jmax = float(np.nanmax(np.abs(jk))) if np.isfinite(jk).any() else float('nan')
    a6.axvline(tca - t_ref, color='#ffffff44', lw=0.7)
    a6.set_xlabel('seconds since scan start', fontsize=8.5)
    a6.set_ylabel('Doppler rate (Hz/s)', fontsize=8.5)
    a6.set_title(f'Rate at model TCA: {rate_tca:+.1f} Hz/s\nmax |jerk| {jmax:.2g} Hz/s²', fontsize=9.5, loc='left')
    a6.legend(fontsize=7, framealpha=0.35)
    a6.tick_params(labelsize=7.5)
    # --- residuals ---------------------------------------------------------------------------------------------
    if S and S['sigma_hz'] > 0:
        a7 = fig.add_axes([0.53, 0.08, 0.16, 0.33])
        r = S['resid']
        lim = max(4 * S['sigma_hz'], np.max(np.abs(r)) * 1.1)
        bins = np.linspace(-lim, lim, max(7, min(31, len(r) // 2 + 5)))
        a7.hist(r, bins=bins, color='#4e79a7', edgecolor='#070b14', lw=0.6)
        xx = np.linspace(-lim, lim, 200)
        a7.plot(
            xx,
            len(r)
            * (bins[1] - bins[0])
            * np.exp(-0.5 * (xx / S['sigma_hz']) ** 2)
            / (S['sigma_hz'] * math.sqrt(2 * math.pi)),
            color='#ffd166',
            lw=1.2,
        )
        a7.set_xlabel('residual (Hz)', fontsize=8.5)
        a7.set_ylabel('points', fontsize=8.5)
        a7.set_title(f"Residuals vs Gaussian σ {S['sigma_hz']:.3g} Hz", fontsize=9.5, loc='left')
        a7.tick_params(labelsize=7.5)
        if S['p'] >= 2:
            a8 = fig.add_axes([0.73, 0.22, 0.1, 0.17])
            a8.imshow(S['corr'], cmap=DIV, vmin=-1, vmax=1)
            a8.grid(False)
            for i in range(S['p']):
                for j in range(S['p']):
                    v = S['corr'][i, j]
                    a8.text(
                        j,
                        i,
                        f'{v:+.2f}',
                        ha='center',
                        va='center',
                        fontsize=7.5,
                        color='#ffffff' if abs(v) > 0.55 else '#070b14',
                    )
            a8.set_xticks(range(S['p']), S['names'], fontsize=7)
            a8.set_yticks(range(S['p']), S['names'], fontsize=7)
            a8.set_title('correlation', fontsize=8.5, loc='left')
        e = S['err']
        lines = [
            f"n = {S['n']} points, p = {S['p']} free parameters, σ = √(RSS/(n−p)) = {S['sigma_hz']:.1f} Hz",
            f"Δf = {X['offset']:+.1f} ± {_pm(e.get('offset'))} Hz",
        ]
        if 'drift' in e:
            lines.append(f"ḟ = {X['drift']:+.3f} ± {_pm(e['drift'])} Hz/s")
        if 'dt' in e:
            v = (c.get('pass') or {}).get('orbital_speed_kms') or 7.5
            lines.append(
                f"Δt = {X['dt_best']:+.2f} ± {_pm(e['dt'])} s (≈ {X['dt_best'] * v:+.1f} ± {_pm(e['dt'] * v)} km along track)"
            )
        lines += [
            f"Durbin–Watson {S['durbin_watson']:.2f} (≈2: uncorrelated), skew {S['skew']:+.2f}, excess kurtosis {S['excess_kurtosis']:+.2f}",
            f"stack of {W['rows_in_pass']} sweeps: robust contrast {W['stack_z']:.0f}, +{W['stack_excess_db']:.2f} dB"
            if W and W['stack_z'] is not None
            else '',
            f"max |Doppler| {f_ref * np.nanmax(np.abs(fp['rr'])) / C / 1e3:.2f} kHz · max |ḟ| {np.nanmax(np.abs(rt)):.1f} Hz/s",
        ]
        import textwrap

        fig.text(
            0.852,
            0.41,
            '\n'.join(y for x in lines if x for y in textwrap.wrap(x, 33)),
            fontsize=8,
            va='top',
            color='#c9d4e6',
            linespacing=1.45,
        )
    if S and S['sigma_hz'] == 0:
        fig.text(
            0.53,
            0.38,
            'Exact residual fit: noise scale and statistical intervals are undefined.',
            fontsize=9,
            color='#ffd166',
        )
    name = f'{tag}_p10_doppler_{index}_math.png'
    fig.savefig(out / name, dpi=110)
    pdf.savefig(fig)
    plt.close(fig)
    return name


# ---------------------------------------------------------------------------------------------------- explorer
LEVELS = 65534  # 16-bit levels: the stack statistics in the browser match the report's


def _quant(Z, vmin, vmax):
    q = np.clip((np.nan_to_num(Z, nan=vmin) - vmin) / max(vmax - vmin, 1e-6) * (LEVELS - 1) + 1, 1, LEVELS)
    q[~np.isfinite(Z)] = 0
    return base64.b64encode(q.astype('<u2').tobytes()).decode()


def explorer_dwells(A, c, W):
    """Small per-hop dwell grid for gap-preserving browser rendering."""
    grid = band_for(A, c['f_ref_hz'])['S']
    if not all(key in grid for key in ('hop', 'hops', 'T0', 'T1')):
        return None
    rows, cols = W['source_rows'], W['source_cols']

    def times(key):
        x = grid[key][rows] - A['t_ref']
        return [[round(float(v), 3) if np.isfinite(v) else None for v in row] for row in x]

    hops = list(grid['hops'])
    return dict(
        column_hop=[hops.index(h) if h >= 0 else -1 for h in grid['hop'][cols]], starts=times('T0'), stops=times('T1')
    )


def explorer_data(A, res):
    t_ref = A['t_ref']
    items = []
    for k, c in enumerate(res.get('candidates', [])[:8], 1):
        fp, P, X = c.get('_fp'), c.get('_points'), c.get('_fitctx')
        if fp is None or P is None or X is None:
            continue
        W = crop(A, c)
        if W is None or not np.isfinite(W['Z']).any():
            continue
        g = slice(None)  # preserve the model interpolation grid used by the report
        display_min, display_max = (float(x) for x in np.nanpercentile(W['Z'], [5, 99.7]))
        vmin, vmax = float(np.nanmin(W['Z'])), float(np.nanmax(W['Z']))
        E = c.get('_extension') or {}
        items.append(
            dict(
                n=k,
                name=c['name'],
                norad=c['norad'],
                f_ref=X['f_ref'],
                t_mid=X['t_mid'] - t_ref,
                offset=X['offset'],
                drift=X['drift'],
                dt=X['dt'],
                dt_best=X['dt_best'],
                rms=(c.get('fit') or {}).get('rms_hz'),
                evidence_tier=c.get('evidence_tier', 'unassessed'),
                geometry_warning=c.get('geometry_warning'),
                historical_confidence_label=c.get('historical_confidence_label', c.get('confidence')),
                below_horizon_prediction_points=c.get('below_horizon_prediction_points', 0),
                grid=dict(
                    t=(fp['t'][g] - t_ref).tolist(),
                    rr=fp['rr'][g].tolist(),
                    el=np.round(fp['el'][g], 2).tolist(),
                    az=np.round(fp['az'][g], 2).tolist(),
                    mask=np.round(fp['mask'][g], 1).tolist(),
                ),
                tca=fp['tca']['t'] - t_ref,
                points=dict(
                    t=np.round(P['t'] - t_ref, 2).tolist(),
                    f=np.round(P['f'] - X['f_ref'], 1).tolist(),
                    az=np.asarray(P.get('az', [])).tolist(),
                    el=np.asarray(P.get('el', [])).tolist(),
                ),
                ext=dict(
                    t=np.round(np.asarray(E.get('t', [])) - t_ref, 2).tolist(),
                    f=np.round(np.asarray(E.get('f', [])) - X['f_ref'], 1).tolist(),
                ),
                wf=dict(
                    cell_dt=[
                        [float(v) if np.isfinite(v) else None for v in row] for row in W['cell_t'] - W['t'][:, None]
                    ],
                    dwells=explorer_dwells(A, c, W),
                    t=(W['t'] - t_ref).tolist(),
                    f0=float(W['f'][0] - X['f_ref']),
                    df=W['step'],
                    nf=len(W['f']),
                    dd_half=float(W['dd'][-1]),  # the report's de-Doppler window, so the browser's stack z matches
                    display_vmin=display_min,
                    display_vmax=display_max,
                    vmin=vmin,
                    vmax=vmax,
                    data=_quant(W['Z'], vmin, vmax),
                ),
            )
        )
    return dict(
        scan_s=A['timing']['span_s'],
        period_s=A['timing']['sweep_period_s'],
        candidates=items,
        numerical_scope='display approximation: 16-bit levels over full measured range, full-precision per-bin timing and range rate; no tail clipping for stack calculations',
    )


EXPLORER = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Doppler explorer</title>
<style>
:root{--bg:#070b14;--panel:#0b1222;--fg:#c9d4e6;--muted:#8fa0bd;--line:#24324f;--accent:#7fd1ff;--warm:#ffd166;--good:#06d6a0}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
header{padding:18px 24px 6px}h1{margin:0;font-size:22px}header p{margin:4px 0 0;color:var(--muted);font-size:13px}
main{display:grid;grid-template-columns:minmax(0,1fr) 340px;gap:16px;padding:12px 24px 24px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px}
.card h2{margin:0 0 8px;font-size:14px;color:var(--fg)}.row{display:grid;grid-template-columns:1fr 1fr;gap:12px}
canvas{width:100%;display:block;border-radius:6px;background:#050810}
label{display:block;font-size:12px;color:var(--muted);margin-top:10px}input[type=range]{width:100%}
.val{float:right;color:var(--fg);font-variant-numeric:tabular-nums}select,button{background:#101a30;color:var(--fg);border:1px solid var(--line);border-radius:6px;padding:6px 8px;font:inherit}
.stats{display:grid;grid-template-columns:1fr 1fr;gap:6px;margin-top:10px}.stat{background:#0e172b;border-radius:8px;padding:8px}
.stat b{display:block;font-size:18px;font-variant-numeric:tabular-nums}.stat span{font-size:11px;color:var(--muted)}
#tip{position:fixed;pointer-events:none;background:#0e172bee;border:1px solid var(--line);border-radius:6px;padding:6px 8px;font-size:12px;display:none;z-index:9}
.legend{font-size:12px;color:var(--muted);margin-top:6px}.sw{display:inline-block;width:10px;height:10px;border-radius:2px;margin:0 4px 0 10px;vertical-align:-1px}
.eq{font-family:ui-monospace,Menlo,monospace;font-size:12px;color:var(--muted);margin-top:8px}
@media (max-width:1000px){main{grid-template-columns:1fr}.row{grid-template-columns:1fr}}
</style></head><body>
<header><h1>Doppler explorer</h1><p>Move timing, offset and drift: the model, the de-Dopplered waterfall, the residuals and descriptive fit score follow live. Relative levels; PSD evidence only.</p></header>
<main>
<section>
<div class="card"><h2 id="wf-title">Waterfall around the predicted curve</h2><canvas id="wf" height="360"></canvas>
<div class="legend"><span class="sw" style="background:var(--accent)"></span>model<span class="sw" style="background:#fff"></span>measured<span class="sw" style="background:var(--warm)"></span>along prediction</div></div>
<div class="row" style="margin-top:12px">
<div class="card"><h2>De-Dopplered (model removed) and stack</h2><canvas id="dd" height="300"></canvas></div>
<div class="card"><h2>Residuals of the measured points</h2><canvas id="res" height="300"></canvas></div>
</div>
<div class="row" style="margin-top:12px">
<div class="card"><h2>Line-of-sight velocity</h2><canvas id="vr" height="260"></canvas></div>
<div class="card"><h2>Sky track</h2><canvas id="sky" height="260"></canvas></div>
</div>
</section>
<aside class="card">
<label>Candidate <select id="pick"></select></label>
<label>Timing Δt <span class="val" id="v-dt"></span><input id="dt" type="range" min="-90" max="90" step="0.01"></label>
<label>Offset Δf <span class="val" id="v-off"></span><input id="off" type="range" step="0.1"></label>
<label>Drift ḟ <span class="val" id="v-dr"></span><input id="dr" type="range" min="-3" max="3" step="0.0005"></label>
<div style="margin-top:10px;display:flex;gap:8px"><button id="fit">Fitted values</button><button id="zero">Δt = 0</button></div>
<div class="stats">
<div class="stat"><b id="s-rms">—</b><span>residual rms (Hz)</span></div>
<div class="stat"><b id="s-chi">—</b><span>ΔRSS / reference RMS²</span></div>
<div class="stat"><b id="s-z">—</b><span>robust stack contrast (not significance)</span></div>
<div class="stat"><b id="s-n">—</b><span>points</span></div>
</div>
<h2 style="margin-top:14px">Profile residual increase (descriptive; not a significance test)</h2><canvas id="chip" height="150"></canvas>
<p class="eq">f_obs(t) = f_ref·(1 − ṙ(t+Δt)/c) + Δf + ḟ·(t − t_m)<br>v_r = −c·(f − Δf − ḟ·(t − t_m) − f_ref)/f_ref</p>
<p class="legend" id="note"></p>
</aside>
</main>
<div id="tip"></div>
<script>
'use strict';
const DATA = __DATA__;
const C = 299792458, $ = id => document.getElementById(id);
const LEVELS = 65534, lut = v => LUT[Math.min(255, Math.max(1, Math.round(1 + (db(v)-cand.wf.display_vmin) / Math.max(cand.wf.display_vmax-cand.wf.display_vmin,1e-6) * 254)))], db = v => cand.wf.vmin + (v - 1) / (LEVELS - 1) * (cand.wf.vmax - cand.wf.vmin);
const LUT = (() => { const out = []; const stops = [[0,0,4],[40,11,84],[101,21,110],[159,42,99],[212,72,66],[245,125,21],[250,193,39],[252,255,164]];
  for (let i = 0; i < 256; i++) { const x = i / 255 * (stops.length - 1), k = Math.min(Math.floor(x), stops.length - 2), u = x - k;
    out.push(stops[k].map((v, j) => Math.round(v + (stops[k + 1][j] - v) * u))); } return out; })();
let cand = null, img = null;
function interp(x, xs, ys) { if (x < xs[0] || x > xs[xs.length - 1]) return NaN; let lo = 0, hi = xs.length - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (xs[m] <= x) lo = m; else hi = m; }
  if (!Number.isFinite(ys[lo]) || !Number.isFinite(ys[hi])) return NaN;
  const u = (x - xs[lo]) / (xs[hi] - xs[lo] || 1); return ys[lo] + (ys[hi] - ys[lo]) * u; }
function params() { return {dt: +$('dt').value, off: +$('off').value, dr: +$('dr').value}; }
function model(t, p) { return cand.f_ref * (1 - interp(t + p.dt, cand.grid.t, cand.grid.rr) / C) - cand.f_ref + p.off + p.dr * (t - cand.t_mid); }
function setup(c) {
  cand = c; const W = c.wf, nt = W.t.length;
  let prev = null; c.grid.azu = c.grid.az.map(a => { if (prev !== null) { while (a - prev > 180) a -= 360; while (a - prev < -180) a += 360; } prev = a; return a; });   // no 359→0 jump
  const bytes = Uint8Array.from(atob(W.data), ch => ch.charCodeAt(0)), raw = new Uint16Array(bytes.buffer); img = {raw, nt, nf: W.nf};
  const w = Math.max(3 * (c.rms || 300), 1500); $('off').min = Math.round(c.offset - w); $('off').max = Math.round(c.offset + w);
  reset(true); $('wf-title').textContent = `Waterfall around the predicted curve · ${c.name} (${c.norad}) · f_ref ${(c.f_ref / 1e6).toFixed(6)} MHz`;
  $('note').textContent = `Evidence: ${c.evidence_tier}. ${c.geometry_warning||''} Historical label: ${c.historical_confidence_label||'unavailable'} (uncalibrated). White sky points retain capture-time model geometry. Fitted: Δf ${c.offset.toFixed(0)} Hz, ḟ ${c.drift.toFixed(3)} Hz/s, Δt used ${c.dt.toFixed(2)} s (best ${c.dt_best.toFixed(2)} s). Predicted TCA ${c.tca.toFixed(0)} s; model-aligned TCA ${(c.tca-c.dt).toFixed(0)} s.`;
}
function reset(fit) { $('dt').value = fit ? cand.dt : 0; $('off').value = cand.offset; $('dr').value = cand.drift; draw(); }
function canvas(id) {   // the CSS height is read once: setting cv.height rewrites the attribute, which would compound on HiDPI screens
  const cv = $(id), d = devicePixelRatio || 1, hh = +(cv.dataset.h || (cv.dataset.h = cv.getAttribute('height'))); cv.style.height = hh + 'px';
  const r = cv.getBoundingClientRect(); cv.width = Math.round(r.width * d); cv.height = Math.round(hh * d);
  const g = cv.getContext('2d'); g.setTransform(d, 0, 0, d, 0, 0); return [g, r.width, hh]; }
function axes(g, w, h, x0, x1, y0, y1, xl, yl) { const L = 66, B = 30, T = 8, R = 10; const X = x => L + (x - x0) / (x1 - x0) * (w - L - R), Y = y => h - B - (y - y0) / (y1 - y0) * (h - B - T);
  g.strokeStyle = '#24324f'; g.fillStyle = '#8fa0bd'; g.font = '11px sans-serif'; g.lineWidth = 1;
  for (let k = 0; k <= 4; k++) { const xv = x0 + (x1 - x0) * k / 4, yv = y0 + (y1 - y0) * k / 4;
    g.beginPath(); g.moveTo(X(xv), T); g.lineTo(X(xv), h - B); g.moveTo(L, Y(yv)); g.lineTo(w - R, Y(yv)); g.stroke();
    g.textAlign = 'center'; g.fillText(Math.abs(xv) >= 100 ? xv.toFixed(0) : xv.toFixed(1), X(xv), h - B + 14);
    g.textAlign = 'right'; g.fillText(Math.abs(yv) >= 100 ? yv.toFixed(0) : yv.toFixed(2), L - 6, Y(yv) + 4); g.textAlign = 'left'; }
  g.textAlign = 'center'; g.fillText(xl, (L + w - R) / 2, h - 4); g.save(); g.translate(11, (T + h - B) / 2); g.rotate(-Math.PI / 2); g.fillText(yl, 0, 0); g.restore(); g.textAlign = 'left';
  return {X, Y, L, B, T, R}; }
function drawWaterfall(p) {
  const [g, w, h] = canvas('wf'), W = cand.wf, t0 = W.t[0], t1 = W.t[W.t.length - 1], f0 = W.f0 / 1e3, f1 = (W.f0 + W.df * (W.nf - 1)) / 1e3;
  const A = axes(g, w, h, t0, t1, f0, f1, 'seconds since scan start', 'f − f_ref (kHz)');
  const iw = Math.max(2, Math.round(w - A.L - A.R)), ih = Math.max(2, Math.round(h - A.B - A.T));
  if (!img.cache || img.cache.width !== iw || img.cache.height !== ih) {   // the measured image does not depend on the sliders
    const off = document.createElement('canvas'); off.width = iw; off.height = ih; const og = off.getContext('2d'), im = og.createImageData(iw, ih);
    for (let y = 0; y < ih; y++) {
      const fi = Math.round((1-y/(ih-1))*(W.nf-1)), hop=W.dwells?.column_hop[fi];
      let k=0;
      for (let x=0; x<iw; x++) {
        const tt=t0+(t1-t0)*x/(iw-1);
        if(W.dwells) {
          if(hop<0)continue;
          while(k<img.nt-1 && (W.dwells.stops[k][hop]===null || W.dwells.stops[k][hop]<tt))k++;
          const a=W.dwells.starts[k][hop],b=W.dwells.stops[k][hop];
          if(a===null||b===null||tt<a||tt>b)continue;
        } else {
          while(k<img.nt-1 && Math.abs(W.t[k+1]-tt)<=Math.abs(W.t[k]-tt))k++;
          if(Math.abs(W.t[k]-tt)>DATA.period_s/2)continue;
        }
        const v=img.raw[k*W.nf+fi],o=(y*iw+x)*4;
        if(!v)continue;const c=lut(v);im.data[o]=c[0];im.data[o+1]=c[1];im.data[o+2]=c[2];im.data[o+3]=255;
      }
    }
    og.putImageData(im, 0, 0); img.cache = off;
  }
  g.imageSmoothingEnabled = false; g.drawImage(img.cache, A.L, A.T, iw, ih);
  g.strokeStyle = '#7fd1ff'; g.setLineDash([5, 4]); g.lineWidth = 1.4; g.beginPath(); let on = false;
  for (let i = 0; i <= 400; i++) { const tt = t0 + (t1 - t0) * i / 400, f = model(tt, p) / 1e3; if (!Number.isFinite(f)) { on = false; continue; } const x = A.X(tt), y = A.Y(f); on ? g.lineTo(x, y) : g.moveTo(x, y); on = true; }
  g.stroke(); g.setLineDash([]);
  g.strokeStyle = '#fff'; cand.points.t.forEach((t, i) => { g.beginPath(); g.arc(A.X(t), A.Y(cand.points.f[i] / 1e3), 4, 0, 7); g.stroke(); });
  g.strokeStyle = '#ffd166'; cand.ext.t.forEach((t, i) => { const x = A.X(t), y = A.Y(cand.ext.f[i] / 1e3); g.strokeRect(x - 3.5, y - 3.5, 7, 7); });
  $('wf').onmousemove = e => { const r = $('wf').getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top; if (x < A.L || y > h - A.B) return hide();
    const tt = t0 + (x - A.L) / (w - A.L - A.R) * (t1 - t0), ff = f0 + (h - A.B - y) / (h - A.B - A.T) * (f1 - f0); let k = 0; while (k < img.nt - 1 && Math.abs(W.t[k + 1] - tt) <= Math.abs(W.t[k] - tt)) k++;
    const fi = Math.round((ff - f0) / (f1 - f0) * (W.nf - 1)), v = img.raw[k * W.nf + fi], lv = v ? db(v) : NaN;
    const el = interp(tt + p.dt, cand.grid.t, cand.grid.el), az = ((interp(tt + p.dt, cand.grid.t, cand.grid.azu) % 360) + 360) % 360;
    tip(e, `t ${tt.toFixed(0)} s · f−f_ref ${ff.toFixed(2)} kHz<br>level ${Number.isFinite(lv) ? lv.toFixed(2) + ' dB' : '—'} · model ${(model(tt, p) / 1e3).toFixed(2)} kHz<br>el ${Number.isFinite(el) ? el.toFixed(1) : '—'}° az ${Number.isFinite(az) ? az.toFixed(1) : '—'}°`); hover = tt; drawSky(p); };
  $('wf').onmouseleave = () => { hide(); hover = null; drawSky(p); };
}
let hover = null;
function tip(e, html) { const t = $('tip'); t.innerHTML = html; t.style.display = 'block'; t.style.left = e.clientX + 14 + 'px'; t.style.top = e.clientY + 10 + 'px'; }
function hide() { $('tip').style.display = 'none'; }
function dedop(p) {
  const W = cand.wf, half = W.dd_half || Math.max(2500, Math.min(8000, 4 * (cand.rms || 300) + 1500), 25 * W.df), nd = Math.round(2 * half / W.df) + 1, rows = [];
  const lin = new Float64Array(nd), cnt = new Uint16Array(nd);
  for (let k = 0; k < img.nt; k++) {
    const coords = Array.from({length: W.nf}, (_, j) => ({j, f: W.f0 + j * W.df - model(W.cell_dt?.[k]?.[j] === null ? NaN : W.t[k] + (W.cell_dt?.[k]?.[j] ?? 0), p)})).filter(q => Number.isFinite(q.f)).sort((a,b) => a.f-b.f);
    const row = new Uint16Array(nd); let j = 0;
    for (let d = 0; d < nd && coords.length; d++) {
      const target = -half + d * W.df;
      while (j + 1 < coords.length && coords[j+1].f < target) j++;
      const q = j + 1 < coords.length && Math.abs(coords[j+1].f-target) < Math.abs(coords[j].f-target) ? coords[j+1] : coords[j];
      if (Math.abs(q.f-target) > .51 * W.df) continue;
      const v = img.raw[k * W.nf + q.j]; row[d] = v;
      if (v) { lin[d] += Math.pow(10, db(v) / 10); cnt[d]++; }
    }
    rows.push(row);
  }
  const prof = Array.from(lin, (s, d) => cnt[d] >= 3 ? 10 * Math.log10(s / cnt[d]) : NaN);
  const off = prof.filter((v, d) => Number.isFinite(v) && Math.abs(-half + d * W.df) > Math.max(1500, 2.5 * (cand.rms || 300))).sort((a, b) => a - b);
  const median = a => a.length ? (a[(a.length-1)>>1] + a[a.length>>1]) / 2 : NaN;
  const med = median(off), mad = 1.4826 * median(off.map(v => Math.abs(v-med)).sort((a,b) => a-b));
  let peak = -Infinity; prof.forEach((v, d) => { if (Math.abs(-half + d * W.df) <= Math.max(2 * W.df, 0.5 * (cand.rms || 300)) && v > peak) peak = v; });
  return {rows, prof, half, nd, z: mad > 0 ? (peak - med) / mad : NaN};
}
function drawDedop(p) {
  const [g, w, h] = canvas('dd'), D = dedop(p), W = cand.wf, t0 = W.t[0], t1 = W.t[W.t.length - 1];
  const A = axes(g, w * 0.78, h, -.5, img.nt-.5, -D.half-W.df/2, D.half+W.df/2, 'captured sweep index (per-bin correction)', 'f − model (Hz)');
  const iw = Math.round(w * 0.78 - A.L - A.R), ih = Math.round(h - A.B - A.T);
  for (let k = 0; k < img.nt; k++) { const x0 = A.X(k-.5), wd = iw / img.nt;
    for (let d = 0; d < D.nd; d++) { const v = D.rows[k][d]; if (!v) continue; const c = lut(v); g.fillStyle = `rgb(${c[0]},${c[1]},${c[2]})`; g.fillRect(x0, A.Y(-D.half + (d + .5) * W.df), wd, Math.max(1, ih / D.nd + 0.5)); } }
  g.strokeStyle = '#7fd1ff'; g.setLineDash([5, 4]); g.beginPath(); g.moveTo(A.L, A.Y(0)); g.lineTo(w * 0.78 - A.R, A.Y(0)); g.stroke(); g.setLineDash([]);
  const fin = D.prof.filter(Number.isFinite), lo = Math.min(...fin), hi = Math.max(...fin), X0 = w * 0.8, X1 = w - 6;
  g.strokeStyle = '#ffd166'; g.lineWidth = 1.3; g.beginPath(); let on = false;
  D.prof.forEach((v, d) => { if (!Number.isFinite(v)) { on = false; return; } const x = X0 + (v - lo) / (hi - lo || 1) * (X1 - X0), y = A.Y(-D.half + d * W.df); on ? g.lineTo(x, y) : g.moveTo(x, y); on = true; }); g.stroke();
  g.fillStyle = '#8fa0bd'; g.fillText('stack', X0, h - 12); $('s-z').textContent = Number.isFinite(D.z) ? D.z.toFixed(1) : '—';
}
function drawResid(p) {
  const [g, w, h] = canvas('res'), P = cand.points, r = P.t.map((t, i) => P.f[i] - model(t, p)), ok = r.filter(Number.isFinite);
  const rms = Math.sqrt(ok.reduce((s, v) => s + v * v, 0) / Math.max(ok.length, 1)), lim = Math.max(3 * rms, ...ok.map(Math.abs), 50) * 1.1;
  const t0 = Math.min(...P.t), t1 = Math.max(...P.t) + 1e-6, A = axes(g, w, h, t0, t1, -lim, lim, 'seconds since scan start', 'measured − model (Hz)');
  g.strokeStyle = '#ffffff44'; g.beginPath(); g.moveTo(A.L, A.Y(0)); g.lineTo(w - A.R, A.Y(0)); g.stroke(); g.fillStyle = '#06d6a0';
  P.t.forEach((t, i) => { if (Number.isFinite(r[i])) { g.beginPath(); g.arc(A.X(t), A.Y(r[i]), 3.5, 0, 7); g.fill(); } });
  $('s-rms').textContent = rms.toFixed(1); $('s-n').textContent = ok.length;
  const s0 = Math.max(cand.rms || rms, 1); const chi = ok.reduce((s, v) => s + (v / s0) ** 2, 0), chiFit = P.t.map((t, i) => P.f[i] - model(t, {dt: cand.dt, off: cand.offset, dr: cand.drift})).filter(Number.isFinite).reduce((s, v) => s + (v / s0) ** 2, 0);
  $('s-chi').textContent = (chi - chiFit).toFixed(2);
}
function drawVr(p) {
  const [g, w, h] = canvas('vr'), G = cand.grid, P = cand.points, t0 = cand.wf.t[0], t1 = cand.wf.t[cand.wf.t.length - 1];
  const vr = P.t.map((t, i) => -C * (P.f[i] - p.off - p.dr * (t - cand.t_mid)) / cand.f_ref / 1e3), sg = G.rr.map(v => v / 1e3), all = vr.concat(sg).filter(Number.isFinite);
  const lim = Math.max(...all.map(Math.abs)) * 1.05, A = axes(g, w, h, t0, t1, -lim, lim, 'seconds since scan start', 'v_r (km/s)');
  g.strokeStyle = '#8fa0bd'; g.lineWidth = 1.2; g.beginPath(); let on = false;
  G.t.forEach((t, i) => { const x = t - p.dt; if (x < t0 || x > t1) { on = false; return; } on ? g.lineTo(A.X(x), A.Y(sg[i])) : g.moveTo(A.X(x), A.Y(sg[i])); on = true; }); g.stroke();
  g.fillStyle = '#ffd166'; P.t.forEach((t, i) => { g.beginPath(); g.arc(A.X(t), A.Y(vr[i]), 3.5, 0, 7); g.fill(); });
}
function drawSky(p) {
  const [g, w, h] = canvas('sky'), G = cand.grid, cx = w / 2, cy = h / 2, lower = Math.min(0,...G.el.filter(Number.isFinite),...(cand.points.el||[]).filter(Number.isFinite))-3, extent = 90-lower, R = (Math.min(w,h)/2-18)*90/extent, P = (az, el) => [cx + R * (90 - el) / 90 * Math.sin(az * Math.PI / 180), cy - R * (90 - el) / 90 * Math.cos(az * Math.PI / 180)];
  g.strokeStyle = '#24324f'; [0, 30, 60].forEach(e => { g.beginPath(); g.arc(cx, cy, R * (90 - e) / 90, 0, 7); g.stroke(); }); g.fillStyle = '#8fa0bd'; g.fillText(cand.geometry_warning || 'Predicted geometry; historical identity labels are uncalibrated', 8, h-5); g.fillText('N', cx - 4, cy - R - 4); g.fillText('E', cx + R + 4, cy + 4);
  g.strokeStyle = '#ffd16699'; g.lineWidth = 1.5; g.setLineDash([3, 3]); g.beginPath(); G.az.forEach((a, i) => { const [x, y] = P(a, Math.max(G.mask[i], 0)); i ? g.lineTo(x, y) : g.moveTo(x, y); }); g.stroke(); g.setLineDash([]);
  g.strokeStyle = '#7fd1ff'; g.lineWidth = 2; g.beginPath(); G.az.forEach((a, i) => { const [x, y] = P(a, G.el[i]); i ? g.lineTo(x, y) : g.moveTo(x, y); }); g.stroke();
  g.fillStyle = '#fff'; cand.points.t.forEach((t,i) => { const az = cand.points.az?.[i] ?? interp(t + p.dt, G.t, G.azu), el = cand.points.el?.[i] ?? interp(t + p.dt, G.t, G.el); if (!Number.isFinite(el)) return; const [x, y] = P(az, el); g.beginPath(); g.arc(x, y, 2.5, 0, 7); g.fill(); });
  if (hover !== null) { const i = cand.points.t.findIndex(t=>Math.abs(t-hover)<.01), az = cand.points.az?.[i] ?? interp(hover + p.dt, G.t, G.azu), el = cand.points.el?.[i] ?? interp(hover + p.dt, G.t, G.el); if (Number.isFinite(el)) { const [x, y] = P(az, el); g.strokeStyle = '#ffd166'; g.beginPath(); g.arc(x, y, 7, 0, 7); g.stroke(); } }
}
function chiCurve(lo, hi, step) {   // Δf and ḟ solved by least squares at every Δt
  const P = cand.points, n = P.t.length, s0 = Math.max(cand.rms || 1, 1), xs = [], ys = [];
  for (let dt = lo; dt <= hi + 1e-9; dt += step) { let ok = true, S0 = 0, S1 = 0, S11 = 0, Y0 = 0, Y1 = 0; const d = [];
    for (let i = 0; i < n; i++) { const pr = cand.f_ref * (1 - interp(P.t[i] + dt, cand.grid.t, cand.grid.rr) / C) - cand.f_ref; if (!Number.isFinite(pr)) { ok = false; break; }
      const x = P.t[i] - cand.t_mid, y = P.f[i] - pr; d.push([x, y]); S0++; S1 += x; S11 += x * x; Y0 += y; Y1 += x * y; }
    if (!ok) continue; const det = S0 * S11 - S1 * S1, b = det ? (S0 * Y1 - S1 * Y0) / det : 0, a = (Y0 - b * S1) / S0;
    xs.push(dt); ys.push(d.reduce((s, [x, y]) => s + ((y - a - b * x) / s0) ** 2, 0)); }
  return {xs, ys};
}
function chiProfile(p) {
  const [g, w, h] = canvas('chip'); if (cand.points.t.length < 4) return;
  if (!cand.chi) {   // independent of the sliders: computed once per candidate, zoomed in when the valley is narrow
    let c = chiCurve(-90, 90, 0.5), lo = -90, hi = 90;
    if (c.ys.length) { const m = Math.min(...c.ys), inside = c.xs.filter((x, i) => c.ys[i] - m <= 25);
      const a = Math.min(...inside), b = Math.max(...inside);
      if (b - a < 30) { const pad = Math.max(1, b - a); lo = Math.max(-90, a - pad); hi = Math.min(90, b + pad); c = chiCurve(lo, hi, (hi - lo) / 240); } }
    cand.chi = {c, lo, hi};
  }
  const {c, lo, hi} = cand.chi; if (!c.ys.length) return;
  const m = Math.min(...c.ys), dy = c.ys.map(v => Math.min(Math.sqrt(Math.max(v - m, 0)), 15));   // descriptive scale; no calibrated significance claim
  const A = axes(g, w, h, lo, hi, 0, Math.max(...dy, 4), lo > -90 || hi < 90 ? 'Δt (s), zoomed to the valley' : 'Δt (s)', '√(ΔRSS / RMS²)');
  g.strokeStyle = '#ffffff33'; [1, 2, 3].forEach(l => { g.beginPath(); g.moveTo(A.L, A.Y(l)); g.lineTo(w - A.R, A.Y(l)); g.stroke(); });
  g.strokeStyle = '#7fd1ff'; g.lineWidth = 1.4; g.beginPath(); c.xs.forEach((x, i) => i ? g.lineTo(A.X(x), A.Y(dy[i])) : g.moveTo(A.X(x), A.Y(dy[i]))); g.stroke();
  if (p.dt >= lo && p.dt <= hi) { g.strokeStyle = '#ffd166'; g.beginPath(); g.moveTo(A.X(p.dt), A.T); g.lineTo(A.X(p.dt), h - A.B); g.stroke(); }
}
function draw() { const p = params(); $('v-dt').textContent = p.dt.toFixed(2) + ' s'; $('v-off').textContent = p.off.toFixed(1) + ' Hz'; $('v-dr').textContent = p.dr.toFixed(3) + ' Hz/s';
  drawWaterfall(p); drawDedop(p); drawResid(p); drawVr(p); drawSky(p); chiProfile(p); }
DATA.candidates.forEach((c, i) => { const o = document.createElement('option'); o.value = i; o.textContent = `${c.n}. ${c.name} (${c.norad})`; $('pick').appendChild(o); });
$('pick').onchange = () => setup(DATA.candidates[+$('pick').value]);
['dt', 'off', 'dr'].forEach(id => $(id).addEventListener('input', draw)); $('fit').onclick = () => reset(true); $('zero').onclick = () => { $('dt').value = 0; draw(); };
addEventListener('resize', () => cand && draw());
if (DATA.candidates.length) setup(DATA.candidates[0]); else document.querySelector('main').innerHTML = '<p class="card">No Doppler candidate in this run.</p>';
</script></body></html>
"""


def explorer(A, res, out, tag):
    data = explorer_data(A, res)
    if not data['candidates']:
        return None
    name = f'{tag}_doppler_explorer.html'
    # '<\/' keeps a satellite name from ever closing the script element; JSON reads it back as '</'
    blob = json.dumps(de.json_ready(data), separators=(',', ':'), allow_nan=False).replace('</', '<\\/')
    (out / name).write_text(EXPLORER.replace('__DATA__', blob), encoding='utf-8')
    return name
