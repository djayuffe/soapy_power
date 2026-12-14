"""Doppler mathematics page, de-Dopplered stack, fit statistics and the interactive explorer (tools/doppler_viz.py)."""
import base64, json, os, re, sys, tempfile, unittest
from pathlib import Path
import numpy as np

try:
    import matplotlib, scipy  # noqa
    HAVE = os.name == 'posix'
except Exception:
    HAVE = False
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import doppler_viz as dv  # noqa: E402

C = dv.C
F_REF = 437.2e6
T_REF = 1.8e9


def straight_pass(v=7500.0, d=900e3, span=900.0):
    """Range rate of a satellite crossing at speed v with closest range d, TCA mid-grid (1 s steps)."""
    tg = T_REF + np.arange(0, span + 1, 1.0)
    tca = T_REF + span / 2
    x = v * (tg - tca)
    rng = np.hypot(x, d)
    rr = v * x / rng
    el = np.degrees(np.arctan2(d - 400e3, np.abs(x)))
    return dict(t=tg, rr=rr, drr=np.gradient(rr, tg), el=el, az=np.where(x < 0, 20.0, 200.0), mask=np.zeros_like(tg), tca=dict(t=tca))


def candidate(dt=4.0, off=300.0, drift=0.8, sigma=8.0, seed=1, structure=0.0, free=3, name='TESTSAT-1', model_dt=None):
    rng = np.random.default_rng(seed)
    fp = straight_pass()
    t = T_REF + np.arange(150, 751, 10.0)
    tm = float(np.mean(t))

    def make(dt_):
        model = lambda tt: F_REF * (1 - np.interp(tt + dt_, fp['t'], fp['rr']) / C) + off + drift * (tt - tm)
        rate = lambda tt: -F_REF * np.interp(tt + dt_, fp['t'], fp['drr']) / C + drift
        return model, rate

    model, rate = make(dt)
    f = model(t) + rng.normal(0, sigma, len(t)) + structure * np.sin((t - t[0]) / 90.0)
    md = make(dt if model_dt is None else model_dt)
    return dict(name=name, norad=99001, f_ref_hz=F_REF, _fp=fp, _points=dict(t=t, f=f), _model=md, fit=dict(rms_hz=sigma),
                _fitctx=dict(t_mid=tm, f_ref=F_REF, offset=off, drift=drift, dt=dt, dt_best=dt, free=free),
                **{'pass': dict(orbital_speed_kms=7.5)}), make(dt)[0]


def waterfall(model, snr_lin=0.5, step=250.0, period=2.0, seed=3, on=(150, 750)):
    """Residual dB over the floor (exponential noise) with a carrier snr_lin x the noise per bin along the model."""
    rng = np.random.default_rng(seed)
    fsrc = F_REF + np.arange(-30e3, 30e3 + step / 2, step)
    tr = T_REF + np.arange(0, 900, period)
    lin = rng.exponential(1.0, (len(tr), len(fsrc)))
    for k, t in enumerate(tr):
        if on[0] <= t - T_REF <= on[1]:
            lin[k, int(np.argmin(np.abs(fsrc - model(t))))] += snr_lin
    D = 10 * np.log10(lin)
    return dict(t_ref=T_REF, timing=dict(span_s=900.0, sweep_period_s=period),
                bands=[dict(band=dict(lo_hz=fsrc[0], hi_hz=fsrc[-1]), S=dict(fsrc=fsrc, T=np.repeat(tr[:, None], len(fsrc), 1), D=D))])


class FitStatsTests(unittest.TestCase):
    def test_uncertainties_landscape_and_white_residuals(self):
        c, _ = candidate()
        S = dv.fit_stats(c)
        self.assertEqual((S['n'], S['p'], S['names']), (61, 3, ['offset', 'drift', 'dt']))
        self.assertTrue(0.7 * 8 < S['sigma_hz'] < 1.4 * 8, S['sigma_hz'])
        for k in ('offset', 'drift', 'dt'):
            self.assertTrue(np.isfinite(S['err'][k]) and S['err'][k] > 0, S['err'])
        self.assertLess(S['err']['dt'], 1.0)                                    # a high pass pins the timing below a second
        self.assertTrue(np.allclose(np.diag(S['corr']), 1) and np.all(np.abs(S['corr']) <= 1 + 1e-9))
        self.assertTrue(1.4 < S['durbin_watson'] < 2.6, S['durbin_watson'])
        self.assertLess(float(np.nanmin(S['chi'])), 0.05)                       # grid minimum next to the exact one
        self.assertLess(abs(S['best_dt'] - 4.0), 3 * S['err']['dt'] + np.diff(S['dts'])[0])
        i, j = np.argmin(np.abs(S['dts'] - 4.0)), np.argmin(np.abs(S['offs'] - 300.0))
        self.assertLess(S['chi'][i, j], dv.DCHI2[-1])                           # the truth sits inside the 99.7 % region
        self.assertGreater(np.nanmax(S['chi']), dv.DCHI2[-1])                    # and the window shows the region closing

    def test_durbin_watson_flags_structure_the_model_leaves(self):
        c, _ = candidate(structure=40.0)
        self.assertLess(dv.fit_stats(c)['durbin_watson'], 1.0)

    def test_four_points_without_timing_still_show_the_valley(self):
        c, _ = candidate(free=2)
        for k in ('t', 'f'):
            c['_points'][k] = c['_points'][k][28:32]                           # four points near TCA, dt not fitted
        S = dv.fit_stats(c)
        self.assertEqual((S['n'], S['p']), (4, 2))
        self.assertIn('chi', S)
        self.assertGreater(np.ptp(S['dts']), 100)                                # the full ±90 s, the trade-off visible
        vo = S['valley_off']                                                     # exact best offset at every dt: the valley floor
        self.assertTrue(np.all((vo > S['offs'][0]) & (vo < S['offs'][-1])))      # inside the window, not cut at its edge
        self.assertAlmostEqual(float(np.nanmin(S['valley_chi'])), 0.0, places=6)
        i = int(np.argmin(np.abs(S['dts'] - 4.0)))
        self.assertLess(abs(vo[i] - 300.0), 4 * S['err']['offset'] + 1)          # the floor passes through the truth

    def test_uncertainties_print_without_exponents(self):
        self.assertEqual([dv._pm(x) for x in (140.4, 3.14159, 0.0029, float('nan'))], ['140', '3.1', '0.0029', '—'])

    def test_offset_only_fit_reports_only_the_offset(self):
        c, _ = candidate(free=1)
        S = dv.fit_stats(c)
        self.assertEqual(S['names'], ['offset'])
        self.assertEqual(set(S['err']), {'offset'})


class StackTests(unittest.TestCase):
    def test_correct_model_stacks_a_carrier_under_the_noise_into_a_line(self):
        c, truth = candidate()
        A = waterfall(truth, snr_lin=0.5)                                       # -3 dB per bin, every sweep
        W = dv.crop(A, c)
        self.assertGreater(W['stack_z'], 4.5, W['stack_z'])
        self.assertGreater(W['rows_in_pass'], 300)
        self.assertEqual(W['Zd'].shape, (len(W['t']), len(W['dd'])))
        self.assertLess(abs(W['dd'][int(np.nanargmax(W['prof']))]), 2 * W['step'])   # the stack peaks at 0 Hz from the model
        bad, _ = candidate(model_dt=40.0)                                        # 40 s timing error smears the carrier
        self.assertLess(dv.crop(A, bad)['stack_z'], W['stack_z'] / 2)

    def test_no_band_or_no_curve_gives_nothing(self):
        c, truth = candidate()
        A = waterfall(truth)
        A['bands'][0]['band'] = dict(lo_hz=100e6, hi_hz=101e6)
        self.assertIsNone(dv.crop(A, c))
        c2, _ = candidate()
        c2['_fp'] = None
        self.assertIsNone(dv.crop(waterfall(truth), c2))


@unittest.skipUnless(HAVE, 'needs matplotlib and scipy')
class PagesTests(unittest.TestCase):
    def setUp(self):
        self.out = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__('shutil').rmtree(self.out))

    def test_math_page_is_written(self):
        import matplotlib
        matplotlib.use('Agg')
        from matplotlib.backends.backend_pdf import PdfPages
        c, truth = candidate()
        c['_extension'] = dict(t=c['_points']['t'][:3] + 5, f=truth(c['_points']['t'][:3] + 5))
        A = waterfall(truth)
        with PdfPages(self.out / 'x.pdf') as pdf:
            name = dv.math_page(A, c, pdf, self.out, 't', 1)
        self.assertEqual(name, 't_p10_doppler_1_math.png')
        self.assertGreater((self.out / name).stat().st_size, 50_000)

    def test_explorer_embeds_valid_data_and_cannot_be_broken_by_a_name(self):
        c, truth = candidate(name='EVIL</script><b>x')
        A = waterfall(truth)
        name = dv.explorer(A, dict(candidates=[c]), self.out, 't')
        self.assertEqual(name, 't_doppler_explorer.html')
        html = (self.out / name).read_text(encoding='utf-8')
        self.assertEqual(html.count('</script>'), 1)                            # only the template's own closing tag
        self.assertNotIn('/Users', html)
        blob = re.search(r'const DATA = (\{.*?\});\n', html, re.S).group(1)
        D = json.loads(blob)
        self.assertEqual(D['period_s'], 2.0)
        (k,) = D['candidates']
        self.assertEqual(k['name'], 'EVIL</script><b>x')
        self.assertAlmostEqual(k['dt'], 4.0)
        wf = k['wf']
        raw = base64.b64decode(wf['data'])
        self.assertEqual(len(raw), 2 * len(wf['t']) * wf['nf'])                # 16-bit levels, one per cell
        q = np.frombuffer(raw, '<u2')
        self.assertLessEqual(int(q.max()), dv.LEVELS)
        self.assertAlmostEqual(wf['dd_half'], dv.crop(A, c)['dd'][-1])           # the browser stacks over the report's window
        self.assertIn("cv.dataset.h", html)                                     # HiDPI: the CSS height is read once, not compounded
        self.assertEqual(len(k['points']['t']), 61)
        self.assertTrue(all(abs(x) < 20e3 for x in k['points']['f']))          # frequencies relative to f_ref
        self.assertLess(max(k['grid']['t']), 1e4)                               # times relative to the scan, not epoch

    def test_explorer_without_candidates_is_not_written(self):
        _, truth = candidate()
        self.assertIsNone(dv.explorer(waterfall(truth), dict(candidates=[]), self.out, 't'))
        self.assertFalse(list(self.out.iterdir()))


if __name__ == '__main__':
    unittest.main()
