#!/usr/bin/env python3
"""Waterfalls / heatmaps for a soapy_power hop scan (-F json), diagnostic residual with receiver-template suppression.

Processing (same as analyze_hopscan.py, plus):
  * the receiver DC/low-frequency skirt (median over hops) and the slow floor are removed;
  * every record (sweep x hop) is levelled to its own median, so start-up transients and hop-to-hop
    gain steps cannot paint bands into the picture;
  * +-12 kHz around each hop centre (DC mask + unreliable template core) is left blank, never filled;
  * each hop is drawn at its own measured time (staircase), not at the sweep start.

Outputs in OUTDIR (prefix <tag>_):
  waterfall.png       hero, 3840x2160: detection-enhanced residual (power average 3 bins x 5 sweeps,
                      max-pooled to pixels so 1-bin lines survive), 10-min mean spectrum on top
  waterfall_raw.png   raw receiver output incl. the artifact, power-averaged to pixels
  waterfall_zoom.png  the strongest candidates at native 244 Hz x per-sweep resolution + level vs time
  waterfall.html      self-contained interactive viewer of the full native-resolution residual
usage: hopscan_waterfall.py SCAN.jsonl OUTDIR [--tag NAME]   (analyze_hopscan.py calls render() itself)"""
import datetime, json, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
import soapypower.waterfall_view as wv         # noqa: E402  the universal viewer module
import analyze_hopscan as ah                      # noqa: E402  (sets the Agg backend and the dark style)
import matplotlib.pyplot as plt                   # noqa: E402
from matplotlib import colormaps                  # noqa: E402
from matplotlib.ticker import MultipleLocator     # noqa: E402
from scipy.ndimage import find_objects, label, uniform_filter   # noqa: E402

CENTRE_KHZ = 12.0          # blank +-12 kHz around each hop centre
SMOOTH_BINS, SMOOTH_SWEEPS = 3, 5
MASKED = '#3a4256'         # colour of blank (masked) cells: neutral, never confusable with the colormap
CMAP = 'inferno'


def prepare(A):
    nsw, nh, keep, step = A['nsw'], A['nh'], A['hi'] - A['lo'], A['step']
    off_khz = np.tile(np.arange(A['lo'], A['hi']) - A['n'] // 2, nh) * step / 1e3
    R = A['Res'].copy()
    R[:, abs(off_khz) < CENTRE_KHZ] = np.nan
    blk = np.zeros((nsw, nh))
    for h in range(nh):
        s = slice(h * keep, (h + 1) * keep)
        blk[:, h] = np.nanmedian(R[:, s], 1)
        R[:, s] -= blk[:, h][:, None]
    fin = np.isfinite(R)
    sig = 1.4826 * np.nanmedian(abs(R[fin]))
    L = np.where(fin, 10 ** (R / 10), 0.0); w = fin.astype(float)
    num = uniform_filter(L, (SMOOTH_SWEEPS, SMOOTH_BINS), mode='constant')   # constant 0: edges average only real rows
    den = uniform_filter(w, (SMOOTH_SWEEPS, SMOOTH_BINS), mode='constant')
    E = np.where(den > 0.5, 10 * np.log10(np.maximum(num, 1e-30) / np.maximum(den, 1e-30)), np.nan)
    sig_e = 1.4826 * np.nanmedian(abs(E[np.isfinite(E)] - np.nanmedian(E)))
    t0 = A['T0'][0, 0]
    W = dict(R=R, E=E, blk=blk, off_khz=off_khz, sig=float(sig), sig_e=float(sig_e), keep=keep,
             ts=A['T0'] - t0, te=A['T1'] - t0, t0=t0,
             start=datetime.datetime.fromtimestamp(t0, datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC'))
    W['events'] = find_events(A, W)
    return W


def find_events(A, W, k_sigma=8.0, line_khz=1.5, group_khz=15.0):
    """Intermittent emissions: connected regions of the enhanced residual above k_sigma*sigma_e that are
    neither a persistent line candidate (+-line_khz) nor present in half the sweeps. Regions that overlap in
    time and lie within group_khz are one event. Times come from the hop's own record timestamps."""
    R, E, f, keep, nsw = W['R'], W['E'], A['f'], W['keep'], A['nsw']
    thr = max(k_sigma * W['sig_e'], 0.6)
    lab, _ = label(np.nan_to_num(E, nan=-99.0) > thr, structure=np.ones((3, 3)))
    lines = np.array([c['f_mhz'] for c in A['cand']]); comps = []
    for i, sl in enumerate(find_objects(lab), 1):
        if sl is None:
            continue
        sub = np.where(lab[sl] == i, R[sl], np.nan)
        if not np.isfinite(sub).any():
            continue
        rr, cc = np.unravel_index(np.nanargmax(sub), sub.shape); j = sl[1].start + cc
        if (len(lines) and np.min(abs(lines - f[j])) * 1e3 < line_khz) or sl[0].stop - sl[0].start >= nsw / 2:
            continue
        comps.append(dict(r0=sl[0].start, r1=sl[0].stop, c0=sl[1].start, c1=sl[1].stop, j=int(j), peak=float(np.nanmax(sub))))
    comps.sort(key=lambda c: c['c0']); groups = []
    for c in comps:
        for g in groups:
            if any(c['r0'] < o['r1'] and o['r0'] < c['r1'] and abs(f[c['j']] - f[o['j']]) * 1e3 < group_khz for o in g):
                g.append(c); break
        else:
            groups.append([c])
    ev = []
    for g in groups:
        r0, r1 = min(c['r0'] for c in g), max(c['r1'] for c in g); c0, c1 = min(c['c0'] for c in g), max(c['c1'] for c in g)
        top = max(g, key=lambda c: c['peak']); j = top['j']; h = min(j // keep, A['nh'] - 1)
        ncol = max(1, c1 - c0); seg = R[r0:r1, c0:c1]
        rowlev = 10 * np.log10(np.nanmean(10 ** (seg / 10), 1))
        act = np.flatnonzero(rowlev > 3 * W['sig'] / np.sqrt(max(1.0, ncol / 1.73)))
        if not len(act) or top['peak'] < 3 * W['sig']:
            continue                                # nothing that stands out in the native data: not an emission
        a, b = r0 + act[0], r0 + act[-1] + 1
        peaks = sorted({round(float(f[c['j']]), 4) for c in g})
        ev.append(dict(f_mhz=float(f[j]), f_lo_mhz=float(f[c0]), f_hi_mhz=float(f[c1 - 1]), width_khz=float(max(1, ncol - (SMOOTH_BINS - 1)) * A['step'] / 1e3),
                       peaks_mhz=peaks, t_start_s=float(W['ts'][a, h]), t_end_s=float(W['te'][b - 1, h]), sweeps=int(b - a),
                       active_sweeps=int(len(act)), peak_db=float(top['peak']),
                       mean_db=float(10 * np.log10(np.nanmean(10 ** (R[a:b, max(0, j - 1):j + 2] / 10)))),
                       hop=int(h), offset_khz=float(W['off_khz'][j]), r0=int(a), r1=int(b), c0=int(c0), c1=int(c1)))
    ev.sort(key=lambda e: -e['peak_db'])
    return ev


def _pfactor(keep, nh, target_px):
    """Smallest divisor p of keep that gives no more columns than pixels (a cell never falls between pixels)."""
    for p in range(1, keep + 1):
        if keep % p == 0 and keep * nh / p <= target_px:
            return p
    return keep


def pool(Z, keep, nh, p, how):
    out = []
    for h in range(nh):
        B = Z[:, h * keep:(h + 1) * keep].reshape(Z.shape[0], keep // p, p)
        out.append(np.nanmax(B, 2) if how == 'max' else 10 * np.log10(np.nanmean(10 ** (B / 10), 2)))
    return out


def draw(ax, A, W, Z, how, vmin, vmax, cmap=CMAP, target_px=5400):
    from waterfall_geometry import dwell_mesh
    """Staircase waterfall: hop h's rows span its own measured start times."""
    keep, nh, f, step_mhz = W['keep'], A['nh'], A['f'], A['step'] / 1e6
    p = _pfactor(keep, nh, target_px)
    cm = colormaps[cmap].with_extremes(bad=MASKED)
    ax.set_facecolor(MASKED)
    m = None
    blocks = pool(Z, keep, nh, p, how)
    if callable(vmin):
        vmin, vmax = vmin(blocks), vmax(blocks)
    for h, B in enumerate(blocks):
        cols = np.arange(h * keep, (h + 1) * keep, p)
        xe = np.append(f[cols] - step_mhz / 2, f[(h + 1) * keep - 1] + step_mhz / 2)
        ye,paint=dwell_mesh(B,W['ts'][:,h],W['te'][:,h])
        if not len(ye):continue
        m = ax.pcolormesh(xe, ye, np.ma.masked_invalid(paint), cmap=cm, vmin=vmin, vmax=vmax, shading='flat', rasterized=True)
    ax.grid(False); ax.set_xlim(f[0], f[-1]); ax.set_ylim(0, W['te'][-1].max())
    return m, p


def noise_stats(blocks):
    v = np.concatenate([b.ravel() for b in blocks]); v = v[np.isfinite(v)]
    med = float(np.median(v)); return med, float(1.4826 * np.median(abs(v - med)))


def _labels(ax, cands, span_mhz, n=10, rows=(0.62, 0.80, 0.98)):
    """Label the strongest lines in rows at fixed heights so no two labels collide (leader line to the peak)."""
    top = sorted(cands[:n], key=lambda c: c['f_mhz']); need = 0.034 * span_mhz; last = [-1e9] * len(rows)
    for c in top:
        x = c['f_mhz']; k = next((i for i in range(len(rows)) if x - last[i] > need), None)
        ax.plot([x], [c['peak_excess_db']], marker='v', ms=7, color=ah.C2, mec='none', zorder=5)
        if k is None:
            continue                                # no free row: marker only (the zoom page and CSV list it)
        last[k] = x
        ax.annotate(f"{x:.4f}", (x, c['peak_excess_db']), xytext=(x, rows[k]), textcoords=ax.get_xaxis_transform(), ha='center', va='bottom',
                    fontsize=11, color=ah.C2, arrowprops=dict(arrowstyle='-', color=ah.C2, lw=.5, alpha=.6, shrinkA=1, shrinkB=4))


def hero(A, W, out, tag):
    s, f, nsw = A['summary'], A['f'], A['nsw']
    fig = plt.figure(figsize=(24, 13.5), dpi=160)
    fig.text(0.035, 0.965, f'Waterfall  {f[0]:.1f}–{f[-1]:.1f} MHz', fontsize=30, fontweight='bold', va='top')
    fig.text(0.035, 0.922, f"{nsw} sweeps × {A['nh']} hops · start {W['start']} · {s['span_s']:.0f} s · native {s['step_hz']:.0f} Hz bins · "
             f"residual after receiver-artifact and floor removal, every record levelled to its own median\n"
             f"enhanced: power average {SMOOTH_BINS} bins × {SMOOTH_SWEEPS} sweeps (σ {W['sig_e']:.3f} dB vs {W['sig']:.3f} dB native), then max per pixel so single-bin lines survive · "
             f"grey = ±{CENTRE_KHZ:.0f} kHz blank around each hop centre (▼)", fontsize=12.5, color='#8fa0bd', va='top', linespacing=1.5)
    ax0 = fig.add_axes([0.05, 0.735, 0.895, 0.13])
    mean = 10 * np.log10(np.nanmean(10 ** (W['R'] / 10), 0))
    ax0.plot(f, mean, color=ah.C4, lw=.6)
    ax0.axhline(0, color='#8fa0bd', lw=.6)
    band = 3 * W['sig'] / np.sqrt(nsw)
    ax0.fill_between(f, -band, band, color='#8fa0bd', alpha=.3, lw=0)
    for c in A['centers'] / 1e6:
        ax0.axvline(c, color=ah.C2, lw=.8, ls=':', alpha=.7)
    top = max([c['peak_excess_db'] for c in A['cand']] + [1.0])
    ax0.set_xlim(f[0], f[-1]); ax0.set_ylim(-0.35, top / 0.58)
    _labels(ax0, A['cand'], f[-1] - f[0])
    for e in W['events']:
        ax0.plot([e['f_mhz']], [0.04], marker='^', ms=8, color=ah.C1, mec='none', transform=ax0.get_xaxis_transform(), zorder=6)
    ax0.set_ylabel('dB, 10-min\nmean', fontsize=12); ax0.tick_params(labelsize=11)
    ax0.xaxis.set_major_locator(MultipleLocator(0.5)); ax0.xaxis.set_minor_locator(MultipleLocator(0.1)); ax0.tick_params(labelbottom=False)
    ax = fig.add_axes([0.05, 0.075, 0.895, 0.645])
    px = int(0.895 * 24 * 160); st = {}
    def lo_(b): st['m'], st['s'] = noise_stats(b); return st['m'] - 2 * st['s']
    def hi_(b): return st['m'] + max(12 * st['s'], 0.5)
    m, p = draw(ax, A, W, W['E'], 'max', lo_, hi_, target_px=px)
    ax.set_xlabel('MHz', fontsize=14); ax.set_ylabel('seconds since start', fontsize=14); ax.tick_params(labelsize=12)
    ax.xaxis.set_major_locator(MultipleLocator(0.5)); ax.xaxis.set_minor_locator(MultipleLocator(0.1))
    pad = 0.012 * (f[-1] - f[0])
    for q, e in enumerate(sorted(W['events'], key=lambda e: e['f_mhz'])):
        ax.add_patch(plt.Rectangle((e['f_lo_mhz'] - pad, e['t_start_s'] - 2), e['f_hi_mhz'] - e['f_lo_mhz'] + 2 * pad, e['t_end_s'] - e['t_start_s'] + 4,
                                   fill=False, ec=ah.C1, lw=1.3, zorder=6))
        right = e['f_hi_mhz'] + pad < f[-1] - 0.12 * (f[-1] - f[0])
        ax.annotate(f"{e['f_mhz']:.4f} MHz  {e['peak_db']:+.1f} dB  {e['t_end_s'] - e['t_start_s']:.0f} s",
                    ((e['f_hi_mhz'] + pad) if right else (e['f_lo_mhz'] - pad), (e['t_start_s'] + e['t_end_s']) / 2), xytext=(6 if right else -6, 0),
                    textcoords='offset points', ha='left' if right else 'right', va='center', fontsize=11.5, color=ah.C1, zorder=7,
                    bbox=dict(fc='#070b14cc', ec='none', pad=1.5))
    for c in A['centers'] / 1e6:
        ax.annotate('', (c, W['te'][-1].max()), xytext=(c, W['te'][-1].max() * 1.025), arrowprops=dict(arrowstyle='-|>', color=ah.C2, lw=1), annotation_clip=False)
    cax = fig.add_axes([0.952, 0.075, 0.01, 0.645]); cb = fig.colorbar(m, cax=cax)
    cb.set_label(f'dB above median floor · pixel noise {st["m"]:+.2f} ± {st["s"]:.3f} dB', fontsize=12); cb.ax.tick_params(labelsize=11)
    fig.text(0.05, 0.008, f"pixel = {p} bins ({p * s['step_hz'] / 1e3:.2f} kHz) max-pooled · hop centres ▼ · levels: {s['unit']}, uncalibrated, relative · "
             f"lines are candidates (real carrier or receiver spur not yet decided) · cyan boxes: intermittent emissions ({len(W['events'])}) · {s['records']} records, statuses {s['statuses']}", fontsize=11, color='#8fa0bd')
    fig.savefig(out / f'{tag}_waterfall.png', dpi=160); plt.close(fig)


def raw(A, W, out, tag):
    s, f, S = A['summary'], A['f'], A['S']
    fig = plt.figure(figsize=(24, 13.5), dpi=160)
    fig.text(0.035, 0.965, f'Raw receiver output  {f[0]:.1f}–{f[-1]:.1f} MHz', fontsize=30, fontweight='bold', va='top')
    fig.text(0.035, 0.918, f"{A['nsw']} sweeps · start {W['start']} · power average to pixels · the bright columns at every hop centre are the receiver DC/low-frequency skirt "
             f"(identical in all hops, spread {s['dc_artifact_hop_spread_db']:.2f} dB), removed in the residual views", fontsize=12.5, color='#8fa0bd', va='top')
    ax0 = fig.add_axes([0.05, 0.735, 0.895, 0.13])
    ax0.plot(f, A['Med'], color=ah.C1, lw=.6); ax0.plot(f, A['floor'] + A['tpl_st'], color=ah.C2, lw=.6, alpha=.8)
    ax0.set_xlim(f[0], f[-1]); ax0.tick_params(labelbottom=False); ax0.set_ylabel('dB, median', fontsize=12); ax0.tick_params(labelsize=11)
    ax0.xaxis.set_major_locator(MultipleLocator(0.5)); ax0.xaxis.set_minor_locator(MultipleLocator(0.1)); ax0.tick_params(labelbottom=False)
    ax0.legend(['median over sweeps', 'floor + artifact model'], frameon=False, fontsize=11, loc='upper left', ncol=2)
    ax = fig.add_axes([0.05, 0.075, 0.895, 0.645])
    m, p = draw(ax, A, W, S, 'mean', np.nanpercentile(S, 0.5), np.nanpercentile(S, 99.95), cmap='magma', target_px=int(0.895 * 24 * 160))
    ax.set_xlabel('MHz', fontsize=14); ax.set_ylabel('seconds since start', fontsize=14); ax.tick_params(labelsize=12)
    ax.xaxis.set_major_locator(MultipleLocator(0.5)); ax.xaxis.set_minor_locator(MultipleLocator(0.1))
    cb = fig.colorbar(m, cax=fig.add_axes([0.952, 0.075, 0.01, 0.645])); cb.set_label(s['unit'], fontsize=12); cb.ax.tick_params(labelsize=11)
    fig.savefig(out / f'{tag}_waterfall_raw.png', dpi=160); plt.close(fig)


def zoom(A, W, out, tag, n=8, n_ev=4, half_khz=15.0):
    f, R, s = A['f'], W['R'], A['summary']
    evs = []                                          # one panel per emitter frequency, every burst of it marked
    for e in W['events']:
        same = next((v for v in evs if abs(v['f_mhz'] - e['f_mhz']) * 1e3 < 1.5), None)
        if same:
            same['spans'].append((e['t_start_s'], e['t_end_s'])); same['event']['peak_db'] = max(same['event']['peak_db'], e['peak_db'])
        elif len(evs) < n_ev:
            evs.append(dict(f_mhz=e['f_mhz'], hop=e['hop'], offset_khz=e['offset_khz'], event=dict(e), spans=[(e['t_start_s'], e['t_end_s'])]))
    cands = evs + [dict(c, event=None) for c in A['cand'][:n]]
    if not cands:
        return
    step_khz = A['step'] / 1e3; hb = int(round(half_khz / step_khz))
    cols = 4; rows = (len(cands) + cols - 1) // cols
    fig = plt.figure(figsize=(24, 6.2 * rows + 1.6), dpi=130)
    fig.text(0.03, 1 - 0.35 / (6.2 * rows + 1.6), f'{len(evs)} intermittent emitters (cyan) and the {len(cands) - len(evs)} strongest persistent lines at native resolution ({s["step_hz"]:.0f} Hz × one sweep)',
             fontsize=24, fontweight='bold', va='top')
    fig.text(0.03, 1 - 0.85 / (6.2 * rows + 1.6), f"residual, no smoothing, colour −2σ…+6σ (emissions: −2σ…+20σ) (σ = {W['sig']:.3f} dB) · right: level of the ±2 bins around the line per sweep "
             f"(thin) and its 5-sweep mean (thick); dashed = +3σ of a 5-bin average", fontsize=12, color='#8fa0bd', va='top')
    cm = colormaps[CMAP].with_extremes(bad=MASKED)
    H = 6.2 * rows + 1.6; top = 1 - 1.5 / H; cellh = (top - 0.05) / rows
    if evs and len(evs) % cols:                       # persistent lines start on a fresh row
        cands = evs + [None] * (cols - len(evs) % cols) + cands[len(evs):]
    for q, c in enumerate(cands):
        if c is None:
            continue
        r_, k_ = divmod(q, cols)
        x0 = 0.035 + k_ * 0.243; y0 = top - (r_ + 1) * cellh + 0.06 / rows
        j = int(np.argmin(abs(f - c['f_mhz']))); a, b = max(0, j - hb), min(len(f), j + hb + 1)
        h = c['hop']; ts = W['ts'][:, h]; tmax = W['te'][-1, h]
        ax = fig.add_axes([x0, y0, 0.15, cellh - 0.11 / rows])
        ax.imshow(np.ma.masked_invalid(R[:, a:b]), aspect='auto', origin='lower', interpolation='nearest', cmap=cm,
                  vmin=-2 * W['sig'], vmax=(20 if c['event'] else 6) * W['sig'], extent=[(f[a] - c['f_mhz']) * 1e3 - step_khz / 2, (f[b - 1] - c['f_mhz']) * 1e3 + step_khz / 2, 0, tmax])
        ax.grid(False); ax.set_xlabel('kHz from line', fontsize=10); ax.tick_params(labelsize=9)
        if k_ == 0: ax.set_ylabel('seconds', fontsize=10)
        e = c['event']
        if e:
            ax.set_title(f"{c['f_mhz']:.4f} MHz  peak {e['peak_db']:+.1f} dB", fontsize=13, color=ah.C1)
            for t_a, t_b in c['spans']:
                ax.axhspan(t_a, t_b, xmin=0, xmax=0.02, color=ah.C1)
        else:
            ax.set_title(f"{c['f_mhz']:.4f} MHz  +{c['peak_excess_db']:.2f} dB", fontsize=13, color=ah.C2)
        ax.text(0.02, 0.985, (', '.join(f"{t_a:.0f}–{t_b:.0f} s" for t_a, t_b in sorted(c['spans'])) + f" · ≥{e['width_khz']:.1f} kHz" if e else f"{c['sweeps_detected_pct']:.0f}% of sweeps >3σ") + f" · hop {A['centers'][h]/1e6:.2f} {c['offset_khz']:+.0f} kHz",
                transform=ax.transAxes, fontsize=9, va='top', color='w', bbox=dict(fc='#000000aa', ec='none', pad=2))
        lin = 10 ** (R[:, max(0, j - 2):j + 3] / 10)
        lev = 10 * np.log10(np.nanmean(lin, 1)); run = np.convolve(np.nan_to_num(lev), np.ones(5) / 5, 'same')
        t2 = fig.add_axes([x0 + 0.162, y0, 0.07, cellh - 0.11 / rows])
        t2.plot(lev, ts + np.diff(np.append(ts, tmax)) / 2, color=ah.C1, lw=.6); t2.plot(run, ts + np.diff(np.append(ts, tmax)) / 2, color=ah.C2, lw=1.6)
        t2.axvline(0, color='#8fa0bd', lw=.6); t2.axvline(3 * W['sig'] / np.sqrt(5 / 1.5), color=ah.C3, lw=.8, ls='--')
        t2.set_ylim(0, tmax); t2.set_yticklabels([]); t2.tick_params(labelsize=9); t2.set_xlabel('dB', fontsize=10)
    fig.savefig(out / f'{tag}_waterfall_zoom.png', dpi=130); plt.close(fig)


# ---- interactive viewer -------------------------------------------------------------------------------
Q_LO, Q_STEP, Q_LIN = -2.0, 0.025, 240          # codes 0..239: -2.0 .. +3.975 dB in 0.025 dB; 240..254 above; 255 = blank


def quantize(R):
    hi = float(max(np.nanmax(R) if np.isfinite(R).any() else 4.0, 4.0))
    top_step = (hi - (Q_LO + Q_LIN * Q_STEP)) / 14 if hi > Q_LO + Q_LIN * Q_STEP else 1.0
    q = np.full(R.shape, 255, np.uint8); fin = np.isfinite(R)
    v = np.clip(R[fin], Q_LO, hi)
    lin = np.round((v - Q_LO) / Q_STEP)
    up = Q_LIN + np.round((v - (Q_LO + Q_LIN * Q_STEP)) / top_step)
    q[fin] = np.where(lin < Q_LIN, lin, np.minimum(up, 254)).astype(np.uint8)
    return q, top_step


def dequantize(q, top_step):
    q = q.astype(float)
    v = np.where(q < Q_LIN, Q_LO + q * Q_STEP, Q_LO + Q_LIN * Q_STEP + (q - Q_LIN) * top_step)
    v[q == 255] = np.nan
    return v


def _lut(name):
    return [int(round(x * 255)) for i in range(256) for x in colormaps[name](i / 255)[:3]]


def viewer(A, W, out, tag):
    q, top_step = quantize(W['R'])
    s, f = A['summary'], A['f']
    meta = dict(title=f'Waterfall {f[0]:.1f}–{f[-1]:.1f} MHz', tag=tag, start=W['start'], t_ref_unix=round(float(W['t0']), 3), rows=int(q.shape[0]), cols=int(q.shape[1]),
                f0=float(f[0]), step=float(A['step'] / 1e6), keep=int(W['keep']), nh=int(A['nh']),
                centers=[float(c) for c in A['centers'] / 1e6], qlo=Q_LO, qstep=Q_STEP, qlin=Q_LIN, qtop=float(top_step),
                T=[[round(float(x), 3) if np.isfinite(x) else None for x in row] for row in W['ts']], Tend=[[round(float(x),3) if np.isfinite(x) else None for x in row] for row in W['te']], tend=round(float(W['te'][-1].max()), 3),
                sigma=round(W['sig'], 4), unit=s['unit'], span=round(s['span_s'], 1), records=s['records'],
                cands=[dict(f=round(c['f_mhz'], 5), db=round(c['peak_excess_db'], 2), pct=round(c['sweeps_detected_pct']), off=round(c['offset_khz']))
                       for c in A['cand']],
                events=[dict(f=round(e['f_mhz'], 5), db=round(e['peak_db'], 1), t0=round(e['t_start_s']), t1=round(e['t_end_s'])) for e in W['events']],
                luts={k: _lut(k) for k in ('inferno', 'viridis', 'magma', 'gray')}, centre_khz=CENTRE_KHZ)
    wv.write_viewer(out / f'{tag}_waterfall.html', meta, q.tobytes())
    return q, top_step


def write_events(W, out, tag):
    import csv
    with open(out / f'{tag}_events.csv', 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh); w.writerow(['f_mhz', 'f_lo_mhz', 'f_hi_mhz', 'width_khz', 'peaks_mhz', 't_start_s', 't_end_s', 'sweeps', 'active_sweeps', 'peak_db', 'mean_db', 'hop', 'offset_khz'])
        for e in W['events']:
            w.writerow([f"{e['f_mhz']:.4f}", f"{e['f_lo_mhz']:.4f}", f"{e['f_hi_mhz']:.4f}", f"{e['width_khz']:.2f}", ' '.join(f'{x:.4f}' for x in e['peaks_mhz']),
                        f"{e['t_start_s']:.1f}", f"{e['t_end_s']:.1f}", e['sweeps'], e['active_sweeps'], f"{e['peak_db']:.2f}", f"{e['mean_db']:.2f}", e['hop'], f"{e['offset_khz']:+.1f}"])


def render(A, out, tag):
    W = A.get('W') or prepare(A)
    write_events(W, out, tag)
    hero(A, W, out, tag); raw(A, W, out, tag); zoom(A, W, out, tag); viewer(A, W, out, tag)
    return W


VIEWER = wv.viewer_template()   # one template for every band and session: soapypower/web/waterfall/viewer.html


def main():
    a = [x for x in sys.argv[1:] if not x.startswith('--')]
    if len(a) < 2:
        print(__doc__); return 2
    out = Path(a[1]); out.mkdir(parents=True, exist_ok=True)
    tag = sys.argv[sys.argv.index('--tag') + 1] if '--tag' in sys.argv else 'hopscan'
    a = [x for x in a if x != tag]
    W = render(ah.analyse(a[0], out, tag), out, tag)
    print(json.dumps(dict(sigma_native_db=W['sig'], sigma_enhanced_db=W['sig_e'], record_level_sd_db=float(np.nanstd(W['blk'])))))
    return 0


if __name__ == '__main__':
    sys.exit(main())
