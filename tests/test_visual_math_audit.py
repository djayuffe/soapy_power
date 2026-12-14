"""Independent numerical oracles for the scientific display audit."""

import sys
from pathlib import Path
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import doppler_viz as dv
import doppler_post as dp
import session_synthesis as ss
from test_doppler_viz import candidate, waterfall, F_REF, T_REF


def test_exact_fit_has_no_fabricated_noise_or_confidence():
    c, model = candidate(sigma=0)
    s = dv.fit_stats(c)
    assert s['sigma_hz'] == 0
    assert 'chi' not in s
    assert s['chi2_dof'] is None
    assert np.isnan(list(s['err'].values())).all()


def test_rank_deficient_parameters_have_no_finite_uncertainty():
    c, _ = candidate()
    c['_fp']['drr'][:] = 1.0
    s = dv.fit_stats(c)
    assert s['rank'] == 2
    assert np.isnan(list(s['err'].values())).all()


def test_small_sample_regions_use_f_distribution_not_known_variance_chi_square():
    from scipy.stats import f

    c, _ = candidate()
    for key in ('t', 'f'):
        c['_points'][key] = c['_points'][key][::10]
    s = dv.fit_stats(c)
    assert s['profile_dof'] == 4
    np.testing.assert_allclose(s['confidence_levels'], 2 * f.ppf([0.682689492, 0.954499736, 0.997300204], 2, 4))
    assert s['confidence_levels'][-1] > dv.DCHI2[-1] * 3


def test_dedoppler_respects_each_bins_actual_measurement_time():
    c, _ = candidate(dt=0, off=0, drift=0, sigma=0)

    # Deliberately asynchronous hops: f(t)=f_ref+100 Hz/s*(t-t_ref).
    def model(t):
        return F_REF + 100 * (np.asarray(t) - T_REF - 450)

    c['_model'] = (model, lambda t: np.asarray(t) * 0 + 100)
    c['fit']['rms_hz'] = 1
    a = waterfall(model, step=100, period=10, on=(0, 900))
    s = a['bands'][0]['S']
    t = s['T']
    freq = s['fsrc']
    # +/-20 seconds across the hop seam (40 bins at this Doppler rate).
    t[:, : len(freq) // 2] -= 20
    t[:, len(freq) // 2 :] += 20
    s['D'][:] = 0
    for k in range(len(t)):
        hit = np.abs(freq - model(t[k])) <= 50
        s['D'][k, hit] = 20
    w = dv.crop(a, c)
    q = np.argmin(abs(w['dd']))
    assert np.nanmax(w['Zd'][:, q]) == 20
    assert np.count_nonzero(w['Zd'][:, q] == 20) >= 20
    assert w['rows_in_pass'] <= len(w['t'])
    assert w['cell_t'].shape == w['Z'].shape


def test_nonfinite_models_do_not_produce_fit_statistics():
    c, _ = candidate()
    c['_points']['f'][0] = np.nan
    assert dv.fit_stats(c) is None


def test_snr_conversion_roundtrip_for_extreme_and_weak_levels():
    levels = np.array([1e-8, 0.001, 0.02, 3.010299956639812, 100, 4000.0])
    snr = ss.snr_db(levels)
    assert np.isfinite(snr).all()
    # Independent high precision values for tiny L, equal powers, large L.
    assert snr[0] == pytest.approx(-86.377843108, abs=1e-6)
    assert snr[3] == pytest.approx(0, abs=1e-12)
    assert snr[-1] == 4000
    assert np.isnan(ss.snr_db([0, -1, np.nan, np.inf])).all()


def test_doppler_sign_and_units_against_analytic_range_rate():
    rr = np.array([-7500.0, 0.0, 7500.0])
    tg = np.arange(3.0)
    fp = dict(t=tg, rr=rr, drr=np.full(3, 7500.0))
    model, rate = dp._model(fp, F_REF, 0, 0, 0, 0)
    shift = model(tg) - F_REF
    np.testing.assert_allclose(shift, -F_REF * rr / 299792458.0, atol=1e-7)
    assert shift[0] > 0 > shift[-1]
    np.testing.assert_allclose(rate(tg), -F_REF * 7500 / 299792458.0)


def test_smoothing_does_not_mix_sequential_hops():
    import analyze_superscan as a

    x = np.array([[0.0, 0.0, 20.0, 20.0]])
    y = a.smooth_f(x, groups=[0, 0, 1, 1])
    np.testing.assert_allclose(y, x, atol=1e-12)
    assert a.smooth_f(x)[0, 1] > 10


def test_floor_filter_width_tracks_physical_hz():
    import analyze_superscan as a
    from unittest.mock import patch

    calls = []

    def percentile(x, q, size):
        calls.append(size)
        return x

    def uniform(x, size):
        calls.append(size)
        return x

    with patch.object(a, 'percentile_filter', percentile), patch.object(a, 'uniform_filter', uniform):
        a.residual(np.zeros((3, 1, 100)), step_hz=1000)
    assert calls == [51, 11]
    with pytest.raises(ValueError):
        a.residual(np.zeros((3, 1, 100)), step_hz=0)


def test_lo_origin_checks_real_peak_when_window_is_clipped_at_fft_edge():
    import analyze_superscan as a

    r = np.zeros((5, 1, 64))
    r[:, :, 2] = 20
    # 2nd bin of an even FFT is center-30*step.
    lines = [dict(f_mhz=(100e6 - 30000) / 1e6, excess_db=20)]
    result = a.line_origin(lines, r, np.array([100e6]), 1000, 0, 50000)
    assert result[0]['views'][0]['excess_db'] == pytest.approx(20)


def test_browser_stack_matches_python_without_tail_clipping(tmp_path):
    import json
    import shutil
    import subprocess

    node = shutil.which('node')
    if not node:
        pytest.skip('Node required for independent browser calculation')
    c, truth = candidate()
    x = c['_fitctx']
    c['_model'] = dp._model(c['_fp'], x['f_ref'], x['offset'], x['drift'], x['dt'], x['t_mid'])
    a = waterfall(truth, snr_lin=0.5)
    w = dv.crop(a, c)
    data = dv.explorer_data(a, dict(candidates=[c]))
    entry = data['candidates'][0]
    wf = entry['wf']
    assert wf['vmin'] == np.nanmin(w['Z']) and wf['vmax'] == np.nanmax(w['Z'])
    js = dv.EXPLORER
    # Execute the actual browser implementation independently in Node.
    functions = js[js.index('function interp(') : js.index('function canvas(')]
    dedop = js[js.index('function dedop(') : js.index('function drawDedop(')]
    script = 'const cand=' + json.dumps(entry) + ';const C=299792458;const DATA=' + json.dumps(data) + ';\n'
    script += "const b=Buffer.from(cand.wf.data,'base64');const img={nt:cand.wf.t.length,raw:Uint16Array.from({length:b.length/2},(_,i)=>b.readUInt16LE(i*2))};\n"
    script += 'const db=v=>cand.wf.vmin+(v-1)/65533*(cand.wf.vmax-cand.wf.vmin);\n' + functions + dedop
    script += "console.log(JSON.stringify(dedop({dt:cand.dt,off:cand.offset,dr:cand.drift})));"
    p = tmp_path / 'stack.js'
    p.write_text(script, encoding='utf-8')
    result = json.loads(subprocess.check_output([node, str(p)], text=True))
    actual = np.array([np.nan if v is None else v for v in result['prof']])
    np.testing.assert_array_equal(np.isfinite(actual), np.isfinite(w['prof']))
    np.testing.assert_allclose(actual, w['prof'], atol=(wf['vmax'] - wf['vmin']) / 65533, rtol=0, equal_nan=True)
    assert result['z'] == pytest.approx(w['stack_z'], abs=0.02)


def test_all_masked_explorer_is_unavailable_instead_of_nan_json():
    c, truth = candidate()
    a = waterfall(truth)
    a['bands'][0]['S']['D'][:] = np.nan
    assert dv.explorer_data(a, dict(candidates=[c]))['candidates'] == []


def test_math_caption_clears_plot_titles(tmp_path):
    from unittest.mock import patch
    from matplotlib import pyplot as plt
    from matplotlib.backends.backend_pdf import PdfPages

    c, truth = candidate()
    a = waterfall(truth)
    figures = []
    with patch.object(plt, 'close', side_effect=lambda fig: figures.append(fig)):
        with PdfPages(tmp_path / 'math.pdf') as pdf:
            dv.math_page(a, c, pdf, tmp_path, 'audit', 1)
    fig = next(fig for fig in figures if hasattr(fig, 'texts'))
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    caption = next(t for t in fig.texts if t.get_text().startswith('f_obs'))
    top_titles = [
        title
        for ax in fig.axes
        if ax.get_position().y0 > 0.5
        for title in (ax.title, ax._left_title, ax._right_title)
        if title.get_text()
    ]
    rate_ax = next(ax for ax in fig.axes if ax.get_ylabel() == 'Doppler rate (Hz/s)')
    expected = c['_fp']['tca']['t'] - c['_fitctx']['dt'] - a['t_ref']
    assert any(
        np.asarray(line.get_xdata()).shape == (2,) and np.allclose(line.get_xdata(), expected) for line in rate_ax.lines
    )
    residual_ax = next(ax for ax in fig.axes if ax.get_ylabel() == 'points')
    assert rate_ax._left_title.get_window_extent(renderer).x1 < residual_ax._left_title.get_window_extent(renderer).x0
    assert top_titles
    assert caption.get_window_extent(renderer).y0 > max(t.get_window_extent(renderer).y1 for t in top_titles)
    plt.close(fig)


def test_split_visibility_window_merges_without_peak_rounding():
    def row(part, rise, end, peak, elevation, heard):
        return dict(
            part=part,
            norad=42,
            name='TEST',
            t_rise=rise,
            t_set=end,
            t_max=peak,
            max_el=elevation,
            heard=heard,
            f_mhz=[437.2],
        )

    d = dict(
        parts=[dict(n=1, t0=0, t1=200), dict(n=2, t0=202, t1=1000)],
        passes=[row(1, 100, 198, 195, 30, False), row(2, 202, 600, 400, 80, True)],
    )
    merged = ss.visibility_windows(d)
    assert len(merged) == 1 and merged[0]['heard']
    assert merged[0]['max_el'] == 80 and merged[0]['t_max'] == 400
    assert merged[0]['parts'] == [1, 2]
    assert ss.pass_detection(dict(d, points=[], doubtful=set()))['UHF']['all']['passes'] == 1
    # A later distinct pass, or a long unobserved gap, must remain separate.
    d['passes'][1].update(t_rise=700, t_max=800, t_set=900)
    assert len(ss.visibility_windows(d)) == 2
    d['passes'][1].update(t_rise=250, t_max=400, t_set=600)
    d['parts'][1]['t0'] = 250
    assert len(ss.visibility_windows(d)) == 2
