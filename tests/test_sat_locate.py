"""Unknown-downlink locator (tools/sat_locate.py): pass inversion, catalogue search, verdicts, outputs, re-run."""

import datetime, json, shutil, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import sgp4  # noqa: F401
    import scipy  # noqa: F401

    HAVE = True
except Exception:
    HAVE = False
import satdb as sd  # noqa: E402

QTH = dict(lat_deg=63.3, lon_deg=10.3, alt_m=50)
EPOCH = datetime.datetime(2026, 11, 30, tzinfo=datetime.timezone.utc).timestamp()
F_TX = 437.5e6


def catalogue_rows(n=30, seed=4):
    from test_analyze_superscan import _tle

    rng = np.random.default_rng(seed)
    rows = []
    for k in range(n):
        l1, l2 = _tle(
            90000 + k,
            EPOCH,
            float(rng.uniform(50, 99)),
            float(rng.uniform(0, 360)),
            float(rng.uniform(14.2, 15.6)),
            float(rng.uniform(0, 360)),
        )
        rows.append(dict(name=f'TEST-{k}', norad=90000 + k, l1=l1, l2=l2, group='active'))
    return rows


def a_pass(row, min_el=30.0):
    """Times of the first pass above min_el and the time of closest approach (minimum range)."""
    tt = EPOCH + np.arange(0, 86400, 5.0)
    el, _, rg, _ = sd.topo(row['l1'], row['l2'], tt, QTH)
    up = np.flatnonzero(el > min_el)
    a = b = up[0]
    while el[b] > 3:
        b += 1
    while el[a] > 3:
        a -= 1
    seg = slice(a, b)
    return tt[seg], float(tt[seg][np.argmin(rg[seg])]), float(el[seg].max())


def signal(row, t, f_tx=F_TX, noise=25.0, seed=1, bw=900.0):
    _, _, _, rr = sd.topo(row['l1'], row['l2'], t, QTH)
    f = f_tx * (1 - rr / sd.C) + np.random.default_rng(seed).normal(0, noise, len(t))
    return dict(
        n=1, band='UHF 430-440 MHz', kind='doppler', t=t, f=f, step_hz=244.140625, fmt='carrier', bw_hz=bw, prior=None
    )


@unittest.skipUnless(HAVE, 'needs sgp4 and scipy')
class LocatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import sat_locate as sl

        cls.sl = sl
        cls.dir = Path(tempfile.mkdtemp())
        cls.rows = catalogue_rows()
        (cls.dir / 'catalog.json').write_text(json.dumps(cls.rows), encoding='utf-8')
        cls.target = cls.rows[7]
        seg, cls.tca, cls.max_el = a_pass(cls.target)
        cls.t = cls.tca + np.arange(-200, 220, 8.0)
        cls.cat = sl.Catalogue(None, [cls.dir / 'catalog.json'], cls.t[0], cls.t[-1])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)

    def test_inversion_finds_tca_carrier_and_covers_the_geometry(self):
        sl = self.sl
        from sgp4.api import Satrec

        ro = float(np.linalg.norm(sd.observer_ecef(QTH['lat_deg'], QTH['lon_deg'], QTH['alt_m'])))
        s = signal(self.target, self.t)
        P, priv = sl.invert(s['t'], s['f'], s['step_hz'], ro)
        self.assertEqual(P['verdict'], 'orbital')
        self.assertLess(abs(P['tca'] - self.tca), 8.0)
        self.assertLess(abs(P['f0_hz'] - F_TX), 60.0)
        _, _, _, _, alt = sl.topo_many([Satrec.twoline2rv(self.target['l1'], self.target['l2'])], [self.tca], QTH)
        h = float(alt[0, 0])
        self.assertTrue(P['h95'][0] * 0.93 <= h <= P['h95'][1] * 1.07, (h, P['h95']))
        self.assertTrue(P['el95'][0] - 2 <= self.max_el <= P['el95'][1] + 2, (self.max_el, P['el95']))
        self.assertEqual(priv['chi'].shape, (len(sl.H_KM), len(sl.EL_DEG)))
        self.assertAlmostEqual(float(priv['chi'].min()), 0.0)

    def test_catalogued_orbit_is_located_with_timing_and_carrier(self):
        r, _ = self.sl.locate_one(signal(self.target, self.t), self.cat, QTH)
        self.assertEqual(r['verdict'], 'located', r['why'])
        c = r['candidates'][0]
        self.assertEqual(c['norad'], self.target['norad'])
        self.assertLess(abs(c['dt_s']), 2.0)
        self.assertLess(abs(c['f0_hz'] - F_TX), 20.0)
        self.assertGreaterEqual(c['share'], 0.9)
        self.assertLess(c['dchi2_pass'], self.sl.FIT_DCHI2)

    def test_missing_orbit_is_uncatalogued_with_the_geometry(self):
        sl = self.sl
        cat = sl.Catalogue(None, [self.dir / 'catalog.json'], self.t[0], self.t[-1])
        keep = [i for i, r in enumerate(cat.rows) if r['norad'] != self.target['norad']]
        cat.rows = [cat.rows[i] for i in keep]
        cat.sats = [cat.sats[i] for i in keep]
        cat.age, cat.sigma_dt = cat.age[keep], cat.sigma_dt[keep]
        r, _ = sl.locate_one(signal(self.target, self.t), cat, QTH)
        self.assertEqual(r['verdict'], 'uncatalogued', r['why'])
        self.assertIn('altitude', r['why'])

    def test_rising_drifting_and_wideband_signals_are_not_located(self):
        sl = self.sl
        s = signal(self.target, self.t)
        rng = np.random.default_rng(3)
        up = dict(s, f=F_TX + 3.0 * (self.t - self.t[0]) + rng.normal(0, 25, len(self.t)))
        self.assertEqual(sl.locate_one(up, self.cat, QTH)[0]['verdict'], 'not a satellite pass')
        # a straight fall is what a distant MEO pass looks like: compatible, but no catalogued orbit has it
        down = dict(s, f=F_TX - 1.0 * (self.t - self.t[0]) + rng.normal(0, 25, len(self.t)))
        r, _ = sl.locate_one(down, self.cat, QTH)
        self.assertEqual(r['verdict'], 'unexplained', r['why'])
        self.assertLess(abs(r['physics']['dbic']), sl.ORBITAL_DBIC)
        self.assertEqual(sl.locate_one(dict(s, bw_hz=80e3), self.cat, QTH)[0]['verdict'], 'not testable')
        # FSK tones: a ±9 kHz pass still shows through 1.3 kHz of tone hopping ...
        fsk = dict(s, f=s['f'] + rng.choice([-1500.0, 0.0, 1500.0], len(self.t)) + rng.normal(0, 400, len(self.t)))
        r, _ = sl.locate_one(fsk, self.cat, QTH)
        self.assertEqual((r['verdict'], r['candidates'][0]['norad']), ('located', self.target['norad']), r['why'])
        # a frequency that steps (a switched or retuned transmitter) is neither a pass nor a drift
        stepped = dict(s, f=F_TX + np.where(self.t < self.t.mean(), 0.0, -900.0) + rng.normal(0, 40, len(self.t)))
        r, _ = sl.locate_one(stepped, self.cat, QTH)
        self.assertEqual(r['verdict'], 'not a satellite pass', r['why'])
        self.assertIn('jumps', r['why'])
        # ... but bursts scattering by kilohertz hide any pass shape, however many orbits would 'fit'
        burst = dict(s, f=s['f'] + rng.normal(0, 3000, len(self.t)))
        r, _ = sl.locate_one(burst, self.cat, QTH)
        self.assertEqual(r['verdict'], 'not testable', r['why'])
        self.assertIn('scatter', r['why'])

    def test_same_plane_neighbour_makes_it_ambiguous(self):
        sl = self.sl
        from test_analyze_superscan import _tle

        x = self.target
        inc, raan, ma, mm = float(x['l2'][8:16]), float(x['l2'][17:25]), float(x['l2'][43:51]), float(x['l2'][52:63])
        l1, l2 = _tle(99999, EPOCH, inc, raan, mm, (ma + 0.01) % 360)  # 0.01° behind: under a second along track
        rows = self.rows + [dict(name='TWIN', norad=99999, l1=l1, l2=l2, group='active')]
        p = self.dir / 'twin.json'
        p.write_text(json.dumps(rows), encoding='utf-8')
        cat = sl.Catalogue(None, [p], self.t[0], self.t[-1])
        r, _ = sl.locate_one(signal(self.target, self.t), cat, QTH)
        self.assertEqual(r['verdict'], 'ambiguous', r['why'])
        self.assertEqual({c['norad'] for c in r['candidates'][:2]}, {99999, x['norad']})

    def test_frequency_priors(self):
        sl = self.sl
        row = dict(name='STARLINK-1234', norad=1, sat_status='alive')
        self.assertEqual(sl.prior(row, 437e6, {})[0], 'documented downlinks elsewhere')
        self.assertEqual(sl.prior(row, 11.7e9, {})[0], 'constellation band')
        self.assertEqual(sl.prior(dict(row, name='IRIDIUM 180'), 1621e6, {})[1], 1.0)
        db = {2: dict(transmitters=[dict(f_hz=437.505e6)])}
        cls, w = sl.prior(dict(name='CUBE', norad=2, sat_status='alive'), 437.5e6, db)
        self.assertTrue(cls.startswith('listed downlink') and w > 10)
        self.assertEqual(
            sl.prior(dict(name='CUBE', norad=2, sat_status='alive'), 145.9e6, db)[0], 'listed downlinks elsewhere'
        )
        self.assertEqual(sl.prior(dict(name='NEW', norad=3), 437e6, db), ('no listing', 1.0))

    def test_run_outputs_and_rerun(self):
        sl = self.sl
        t_ref = float(self.t[0] - 300)
        s = signal(self.target, self.t)
        tr = lambda kind, t, f, **k: dict(
            kind=kind,
            points=(t - t_ref, f),
            t_start_s=float(t[0] - t_ref),
            format=dict(cls='carrier', bw_hz=900.0),
            mean_level_db=3.0,
            **k,
        )
        tracks = [
            tr('doppler', self.t, s['f']),
            tr(
                'drift', self.t, s['f'] + 5e3, id=dict(name='TEST-7', norad=90007, transmitter='beacon')
            ),  # explained: skipped
            tr(
                'doppler',
                self.t,
                s['f'] - 5e3,
                id=dict(name='SHAPE', norad=6, transmitter='(not in the transmitter list)'),
            ),
            tr('stable', self.t, np.full(len(self.t), F_TX)),
            tr('drift', self.t[:4], s['f'][:4]),  # too short
        ]
        A = dict(
            t_ref=t_ref,
            info=dict(step_hz=244.140625),
            timing=dict(span_s=900.0),
            bands=[dict(band=dict(name='UHF 430-440 MHz'), tracks=tracks)],
            id=dict(ids=[dict(kind='orbit', norad=6, t_start_s=300.0, confidence='orbit (Doppler shape)')]),
        )
        sess = self.dir / 'session'
        (sess / 'reference' / 'satdb').mkdir(parents=True)
        (sess / 'reference' / 'qth.json').write_text(json.dumps(QTH), encoding='utf-8')
        shutil.copy(self.dir / 'catalog.json', sess / 'reference' / 'satdb' / 'catalog.json')
        res = sl.run(
            A,
            None,
            sess / 'reference' / 'qth.json',
            [sess / 'reference' / 'satdb' / 'catalog.json'],
            'capture-time snapshot',
        )
        # same start: lower frequency first; a listed transmitter, a stable line and a short track are not searched
        self.assertEqual([x['previous'] for x in res['signals']], [dict(name='SHAPE', norad=6), None])
        self.assertEqual(res['signals'][1]['verdict'], 'located')
        # the blind check finds the listed satellite again from its Doppler alone
        self.assertEqual((res['blind']['tested'], res['blind']['correct']), (1, 1))
        self.assertEqual(res['blind']['entries'][0]['truth_rank'], 0)
        # the orbit-shape attribution to SHAPE is overruled where it is reported
        self.assertIn('prefers TEST-7', tracks[2]['id']['locator'])
        self.assertIn('prefers TEST-7', A['id']['ids'][0]['confidence'])
        pub = sl.public(res, t_ref)
        text = json.dumps(pub, allow_nan=False)
        self.assertNotIn('lat_deg', text)
        self.assertEqual(pub['totals']['located'], 2)  # the shifted copy is the same orbit 5 kHz lower
        self.assertAlmostEqual(pub['signals'][0]['t_start_s'], 300.0)
        out = self.dir / 'out'
        out.mkdir()
        import matplotlib

        matplotlib.use('Agg')
        from matplotlib.backends.backend_pdf import PdfPages

        with PdfPages(out / 'x.pdf') as pdf:
            names = sl.pages(A, res, pdf, out, 't')
        self.assertEqual(
            names, ['t_p13_locator.png', 't_p13_locator_1.png', 't_p13_locator_2.png', 't_p13_locator_blind_1.png']
        )
        for n in names:
            self.assertGreater((out / n).stat().st_size, 40_000)
        csvn = sl.write_csv(res, out, 't', t_ref)
        rows = (out / csvn).read_text(encoding='utf-8').splitlines()
        self.assertEqual(len(rows), 3)
        self.assertIn('TEST-7', rows[1])
        sig = sl.dump(A['_locator']['sigs'], t_ref, out, 't', A['_locator']['known'])
        self.assertNotIn(str(self.dir), (out / sig).read_text(encoding='utf-8'))  # no local paths in a published output
        again, _ = sl.rerun(out / sig, sess)  # later, from the saved signals and the session's reference
        self.assertEqual([x['verdict'] for x in again['signals']], [x['verdict'] for x in res['signals']])
        self.assertEqual(again['blind']['correct'], 1)
        self.assertEqual(pub['blind']['entries'][0]['t_start_s'], 300.0)


class CatalogueRefreshTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)

    def test_catalogue_refresh_writes_its_own_bundle_and_keeps_it_on_failure(self):
        if not HAVE:
            self.skipTest('needs sgp4')
        rows = catalogue_rows(3)
        text = '\n'.join(f"{r['name']}\n{r['l1']}\n{r['l2']}" for r in rows).encode()
        with mock.patch.object(sd, '_get', return_value=text):
            meta = sd.refresh_catalog(self.dir / 'catalog')
        self.assertEqual(meta['catalog_count'], 3)
        got = sd.load_catalog(self.dir / 'catalog')
        self.assertEqual([r['group'] for r in got], ['active'] * 3)
        with mock.patch.object(sd, '_get', side_effect=OSError('offline')):
            with self.assertRaises(RuntimeError):
                sd.refresh_catalog(self.dir / 'catalog')
        self.assertEqual(len(sd.load_catalog(self.dir / 'catalog')), 3)  # previous generation still published
        # a reference snapshot freezes the catalogue with the SatNOGS cache
        cache = self.dir / 'satdb'
        cache.mkdir()
        for n in ('tle', 'satellites', 'transmitters'):
            (cache / (n + '.json')).write_text('[{"test":1}]', encoding='utf-8')
        (cache / 'meta.json').write_text('{}', encoding='utf-8')
        q = self.dir / 'qth.json'
        q.write_text(json.dumps(QTH), encoding='utf-8')
        man = sd.snapshot(cache, self.dir / 'reference', q)
        self.assertIn(Path('satdb/catalog.json'), {Path(k) for k in man['files']})
        self.assertEqual(len(sd.load_catalog(self.dir / 'reference' / 'satdb')), 3)

    def test_invalid_catalogue_rows_are_dropped(self):
        p = self.dir / 'catalog.json'
        p.write_text(json.dumps([dict(name='X', norad=1, l1='1 bad', l2='2 bad'), dict(norad='x')]), encoding='utf-8')
        self.assertEqual(sd.load_catalog(p), [])


if __name__ == '__main__':
    unittest.main()
