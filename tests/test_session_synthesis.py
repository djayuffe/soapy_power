"""Session synthesis (tools/session_synthesis.py): run-level census, sky detection, link budget, line gain-step test."""

import csv, json, math, re, shutil, sys, tempfile, unittest
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
try:
    import matplotlib  # noqa: F401

    HAVE = True
except Exception:
    HAVE = False
import session_synthesis as ss  # noqa: E402

T0 = 1796000000.0
PERIOD = 30.0
RE, H = 6371.0, 550.0
UHF = dict(name='UHF 430-440 MHz (test)', lo_hz=430e6, hi_hz=440e6)


def slant_range(el_deg):
    e = np.radians(el_deg)
    return np.sqrt((RE + H) ** 2 - (RE * np.cos(e)) ** 2) - RE * np.sin(e)


def a_pass(t_rise, dur=600.0, max_el=70.0, az0=10.0, step=5.0):
    t = np.arange(t_rise, t_rise + dur + 1e-9, step)
    el = max_el * np.sin(np.pi * (t - t_rise) / dur)
    az = (az0 + 160 * (t - t_rise) / dur) % 360
    return t, az, el, slant_range(np.maximum(el, 0))


def level_db(snr):
    return 10 * np.log10(1 + 10 ** (np.asarray(snr) / 10))


class Stage:
    """Partition reports on disk in the layout analyze_scan_set publishes (summary in the session report, CSVs per part)."""

    def __init__(self, root):
        self.root = Path(root)
        self.parts = []

    def part(
        self, t0, span, gain, lines=(), tracks=(), passes=(), trace=(), azel=(), cands=(), locator=None, events=()
    ):
        n = len(self.parts) + 1
        d = self.root / f'part-{n:02d}'
        d.mkdir(parents=True)
        band = dict(
            UHF,
            lines=[dict(f_mhz=f / 1e6, excess_db=e, width_khz=1.0) for f, e in lines],
            events=list(events),
            tracks=list(tracks),
            wideband=[],
        )
        analysis = dict(
            start='',
            step_hz=244.140625,
            timing=dict(span_s=span, sweep_period_s=PERIOD),
            bands=[band],
            passes=list(passes),
            doppler_post=dict(candidates=list(cands)),
            locator=locator or dict(signals=[], blind=dict(entries=[])),
        )
        with open(d / 'superscan_doppler_trace.csv', 'w', newline='', encoding='utf-8') as fh:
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
                ]
            )
            for r in trace:
                w.writerow(
                    [
                        r['norad'],
                        r['name'],
                        'track',
                        r.get('source', 'detected'),
                        '',
                        r['t'] - t0,
                        r.get('f', 437e6),
                        437e6,
                        437e6,
                        0,
                        0,
                        0,
                        r['az'],
                        r['el'],
                        0.0,
                        r['range'],
                        0,
                        r['level'],
                    ]
                )
        with open(d / 'superscan_pass_azel.csv', 'w', newline='', encoding='utf-8') as fh:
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
            for r in azel:
                w.writerow(
                    [r['norad'], 'X', 5, '', r['t'] - t0, r['az'], r['el'], r['range'], 0, 0.0, int(r['el'] > 0), 1, 0]
                )
        self.parts.append(
            dict(
                report_dir=d.name,
                first_unix=t0,
                gain={'PGA': gain},
                sample_rate_hz=2e6,
                step_hz=244.140625,
                analysis=analysis,
            )
        )
        return self


def satellite(norad, t_rise, detect, snr0=40.0, pattern=lambda el: 0.0, max_el=70.0):
    """Samples of one pass and the detections (one per sweep where detect(el)) at SNR = snr0 − 20·log10(range) + pattern(el)."""
    t, az, el, rng = a_pass(t_rise, max_el=max_el)
    azel = [dict(norad=norad, t=a, az=b, el=c, range=d) for a, b, c, d in zip(t, az, el, rng)]
    trace = []
    for ts in np.arange(t_rise + 2, t_rise + 600, PERIOD):
        i = int(np.argmin(np.abs(t - ts)))
        if el[i] > 0 and detect(el[i]):
            snr = snr0 - 20 * math.log10(rng[i]) + pattern(el[i])
            trace.append(
                dict(
                    norad=norad, name=f'SAT-{norad}', t=ts, az=az[i], el=el[i], range=rng[i], level=float(level_db(snr))
                )
            )
    return azel, trace


class StatisticsTests(unittest.TestCase):
    def test_wilson_bounds_hold_at_the_edges(self):
        for k, n in ((0, 10), (10, 10), (3, 7), (0, 1)):
            p, lo, hi = ss.wilson(k, n)
            self.assertLessEqual(lo, p)
            self.assertLessEqual(p, hi)
            self.assertTrue(0 <= lo and hi <= 1)
        self.assertTrue(all(math.isnan(v) for v in ss.wilson(0, 0)))

    def test_logistic_recovers_the_slope(self):
        rng = np.random.default_rng(3)
        x = rng.uniform(0, 90, 4000)
        y = rng.random(4000) < 1 / (1 + np.exp(-(-3 + 0.1 * x)))
        a, b, cov = ss.logistic(x, y)
        self.assertAlmostEqual(b, 0.1, delta=4 * math.sqrt(cov[1, 1]))
        self.assertAlmostEqual(-a / b, 30, delta=3)
        self.assertIsNone(ss.logistic(x[:5], y[:5]))
        self.assertIsNone(ss.logistic(x, np.zeros_like(x)))

    def test_snr_undoes_the_level_over_floor(self):
        snr = np.array([-10.0, -3.0, 0.0, 6.0, 20.0])
        self.assertTrue(np.allclose(ss.snr_db(level_db(snr)), snr, atol=1e-6))
        self.assertTrue(np.isnan(ss.snr_db([0.0, -1.0])).all())


@unittest.skipUnless(HAVE, 'matplotlib')
class SynthesisTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_set(self, dip=-4.0):
        """Three partitions (gain 60, 60, 50 dB) with four satellites, persistent lines and one rejected attribution."""
        st = Stage(self.tmp)
        sats = [(101, 300), (102, 1500), (103, 2800), (104, 4000)]
        pattern = lambda el: dip if el >= 50 else 0.0  # noqa: E731 - a zenith dip in the receive pattern
        by_part = {1: ([], []), 2: ([], []), 3: ([], [])}
        for k, (norad, tr) in enumerate(sats):
            azel, trace = satellite(norad, T0 + tr, detect=lambda el: el >= 20, snr0=60.0 + 3 * k, pattern=pattern)
            n = 1 if tr < 2000 else (2 if tr < 3600 else 3)
            by_part[n][0].extend(azel)
            by_part[n][1].extend(trace)
        # an orbit-shape attribution the locator rejects: its points stay out of the statistics
        bad = [
            dict(norad=999, name='DOUBT', t=T0 + 900 + 30 * i, az=200.0, el=80.0, range=600.0, level=25.0)
            for i in range(6)
        ]
        filler = [(436.0e6 + 50e3 * i, 1.0 + 0.01 * i) for i in range(10)]

        def lines(spur, ant, steady, wobble=0.0):
            return [(433.0e6, spur), (434.0e6, ant), (435.0e6, steady)] + [
                (f, e + wobble * ((i % 3) - 1)) for i, (f, e) in enumerate(filler)
            ]

        track_bad = dict(
            kind='doppler',
            t_start_s=900,
            t_end_s=1050,
            f_first_hz=437.01e6,
            f_last_hz=437.0e6,
            f_median_hz=437.005e6,
            mean_level_db=20,
            id=dict(
                norad=999,
                name='DOUBT',
                transmitter='(not in the transmitter list)',
                locator='rejected by the unknown-downlink locator: x',
            ),
        )
        passes = [
            dict(
                norad=n,
                name=f'SAT-{n}',
                max_el=70.0,
                t_max_el_s=tr % 2000 + 300,
                heard=True,
                tle_age_days_at_scan_midpoint=0.5,
                transmitters=[dict(f_mhz=437.0, alive=True, status='active')],
            )
            for n, tr in sats
        ]
        cands = [
            dict(
                norad=101,
                name='SAT-101',
                f_tx_hz=437e6,
                fit=dict(
                    offset_hz=-500.0, drift_hz_s=0.1, rms_hz=40, points=8, time_offset=dict(dt_s=1.0, constrained=True)
                ),
            )
        ]
        st.part(
            T0,
            2000,
            60,
            lines=lines(2.0, 5.0, 1.0, 0.02),
            tracks=[track_bad],
            passes=passes[:2],
            trace=by_part[1][1] + bad,
            azel=by_part[1][0],
            cands=cands,
            locator=dict(
                signals=[
                    dict(t_start_s=10, t_end_s=400, f_mhz=433.5, band=UHF['name'], verdict='not a satellite pass')
                ],
                blind=dict(
                    entries=[
                        dict(known=dict(name='SAT-101', norad=101), outcome='correct', truth_dt_s=0.5, f_mhz=437.0)
                    ]
                ),
            ),
        )
        st.part(
            T0 + 2000,
            1600,
            60,
            lines=lines(2.05, 4.95, 1.02, -0.02),
            passes=passes[2:3],
            trace=by_part[2][1],
            azel=by_part[2][0],
        )
        st.part(
            T0 + 3600,
            1200,
            50,
            lines=lines(5.0, 2.0, 1.0, 0.0),
            passes=passes[3:],
            trace=by_part[3][1],
            azel=by_part[3][0],
        )
        return st

    def test_statistics_recover_the_injected_truth(self):
        st = self.run_set()
        D = ss.collect(st.root, st.parts)
        R = ss.analyse(D)
        T = R['totals']
        self.assertEqual(T['partitions'], 3)
        self.assertEqual(T['satellites_heard'], 4)
        self.assertEqual(T['rejected_attributions'], ['DOUBT'])
        # found per look: never below 20 degrees, every sweep above (away from the edge, which is within half a sweep)
        el_bins = {b['lo_edge']: b for b in R['sky']['by_el']}
        self.assertLess(el_bins[5.0]['p'], 0.05)
        self.assertGreater(el_bins[40.0]['p'], 0.95)
        # link budget: with free space fixed the zenith dip comes back; the free slope absorbs it (range follows elevation)
        L = R['link']
        self.assertGreater(L['slope_db_per_decade'], -15)
        prof = {p['el_lo']: p['median_db'] for p in L['by_el'] if p['median_db'] is not None}
        self.assertAlmostEqual(prof[60] - prof[20], -4.0, delta=0.6)
        self.assertNotIn(999, set(L['_norad'].tolist()))
        E = {e[0]: e[1] for e in L['eirp_rel_db']}
        self.assertAlmostEqual(E['SAT-104'] - E['SAT-101'], 9.0, delta=0.6)
        # persistent lines: spur rises as the gain drops, the antenna line falls, the steady one does not move
        C = {round(c['f_hz'] / 1e6, 3): c['class'] for c in R['lines']['_C']}
        self.assertEqual(C[433.0], 'rises as gain drops')
        self.assertEqual(C[434.0], 'falls as gain drops')
        self.assertEqual(C[435.0], 'no clear response')
        self.assertEqual(R['lines']['recurrence']['all'], 13)
        self.assertEqual(R['orbits']['blind'], {'correct': 1})
        self.assertEqual(R['orbits']['locator']['not a satellite pass'], 1)
        self.assertAlmostEqual(R['orbits']['offset_ppm_median'], -500 / 437, places=3)
        # the locator's verdict reaches the unattributed track it judged; the rejected attribution is marked
        self.assertTrue(all(p['doubtful'] == (p['norad'] == 999) for p in D['points']))

    def test_free_space_slope_without_a_pattern(self):
        st = self.run_set(dip=0.0)
        L = ss.link_budget(ss.collect(st.root, st.parts))
        self.assertAlmostEqual(L['slope_db_per_decade'], -20.0, delta=0.5)
        self.assertLess(L['slope_se'], 0.5)
        self.assertTrue(all(abs(p['median_db']) < 0.3 for p in L['by_el'] if p['median_db'] is not None))

    def test_build_writes_pages_atlas_and_finite_json(self):
        st = self.run_set()
        pub = ss.build(st.root, st.parts)
        out = st.root / 'synthesis'
        self.assertEqual(
            pub['pages'],
            [
                'synthesis_1_census.png',
                'synthesis_2_sky.png',
                'synthesis_3_link.png',
                'synthesis_4_orbits.png',
                'synthesis_5_lines.png',
            ],
        )
        for f in pub['pages'] + pub['files']:
            self.assertTrue((out / f).stat().st_size > 500, f)

        def bad(x):
            raise ValueError(x)

        J = json.loads((out / 'synthesis.json').read_text(encoding='utf-8'), parse_constant=bad)
        self.assertEqual(J['totals']['satellites_heard'], 4)
        self.assertEqual(len(J['sky']['n']), 12)
        html = (out / 'atlas.html').read_text(encoding='utf-8')
        blob = re.search(r'const D = (\{.*?\});\nconst \$', html, re.S).group(1)
        data = json.loads(blob)
        self.assertEqual(len(data['parts']), 3)
        self.assertTrue(any(p['doubtful'] for p in data['points']))
        self.assertEqual(html.count('</script>'), 1)
        rows = list(csv.DictReader(open(out / 'lines.csv', encoding='utf-8')))
        self.assertEqual(len(rows), 13)
        self.assertEqual({r['class'] for r in rows if r['f_mhz'].startswith('433.0')}, {'rises as gain drops'})
        sky = list(csv.DictReader(open(out / 'sky.csv', encoding='utf-8')))
        self.assertEqual(len(sky), 12 * 9)
        self.assertEqual(sum(int(r['samples']) for r in sky), J['sky']['samples'])

    def test_single_quiet_partition_still_builds(self):
        st = Stage(self.tmp).part(T0, 600, 60, lines=[(433e6, 1.0)])
        pub = ss.build(st.root, st.parts)
        self.assertEqual(len(pub['pages']), 5)
        self.assertEqual(pub['totals']['satellites_heard'], 0)
        self.assertEqual(pub['sky'], {'samples': 0})
        self.assertEqual(pub['lines']['classes']['untested'], 1)

    def test_index_section_links_every_output(self):
        import analyze_scan_set as ass

        st = self.run_set()
        pub = ss.build(st.root, st.parts)
        sec = ass.synthesis_section(pub, st.root)
        for x in (
            'synthesis/atlas.html',
            'synthesis/synthesis.pdf',
            'synthesis/lines.csv',
            'synthesis/sky.csv',
            'synthesis_5_lines.png',
            'DOUBT',
        ):
            self.assertIn(x, sec)
        self.assertEqual(ass.synthesis_section({}, st.root), '')


if __name__ == '__main__':
    unittest.main()
