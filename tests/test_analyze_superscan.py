import json, os, sys, tempfile, unittest, datetime
from pathlib import Path
import numpy as np

try:
    import matplotlib, scipy  # noqa
    HAVE = os.name == 'posix'          # reports are published through POSIX locks + symlinks
except Exception:
    HAVE = False
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
N, STEP = 8192, 244.140625
CENTERS = [136.8e6, 138.2e6, 145.5e6, 435.85e6, 436.6e6, 437.35e6]
BANDS = {"dc_exclude_hz": 100000, "usable_halfwidth_hz": 850000,
         "bands": [{"name": "VHF 137", "lo_hz": 137.0e6, "hi_hz": 138.0e6}, {"name": "VHF 145.9", "lo_hz": 145.8e6, "hi_hz": 146.0e6},
                   {"name": "UHF 435-438", "lo_hz": 435.0e6, "hi_hz": 438.0e6}]}


def synth(path, sweeps, signals, t_start=1.7e9):
    """signals: list of (f(t) callable, amplitude dB, active(t) callable); t is seconds since t_start"""
    rng = np.random.default_rng(7); k = np.arange(N) - N // 2
    skirt = 8.5 * np.exp(-np.log(np.maximum(abs(k), 12) / 12) / 3.5); t = t_start
    with open(path, 'w', encoding='utf-8') as fh:
        for s in range(sweeps):
            for c in CENTERS:
                tm = t - t_start; lin = 10 ** ((-134.9 + skirt + rng.normal(0, 0.28, N)) / 10)
                for f_of_t, amp, active in signals:
                    x = (f_of_t(tm) - (c - N // 2 * STEP)) / STEP
                    if active(tm) and 4 <= x < N - 4:
                        idx = np.arange(int(x) - 4, int(x) + 5)
                        lin[idx] += 10 ** ((-134.9 + amp) / 10) * np.exp(-0.5 * ((idx - x) / 1.2) ** 2)
                p = 10 * np.log10(lin); p[N // 2 - 10:N // 2 + 11] = np.nan
                ts = datetime.datetime.fromtimestamp(t, datetime.timezone.utc)
                fh.write(json.dumps(dict(version=2, bin_width_hz=STEP, first_bin_center_hz=c - N // 2 * STEP, step_hz=STEP, samples=1007616, unit='dB(input power/Hz)',
                                         time_start=ts.isoformat(), time_stop=(ts + datetime.timedelta(seconds=.5)).isoformat(),
                                         power=[None if np.isnan(v) else round(float(v), 3) for v in p],
                                         metadata=dict(tuned_center_hz=c, measurement_status='complete', continuity='verified', sample_rate_hz=2e6,
                                                       window='blackman', segment_count=245, host_io={}))) + '\n')
                t += 0.6
            t += 0.02


@unittest.skipUnless(HAVE, 'needs matplotlib, scipy and POSIX')
class CompressedCaptureTests(unittest.TestCase):
    def test_plain_gzip_and_logical_path_load_identically(self):
        import gzip
        import analyze_superscan as an
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'capture.jsonl'
            synth(path, 2, [])
            plain = an.load(path)
            compressed = path.with_suffix('.jsonl.gz')
            with gzip.open(compressed, 'wb') as stream:
                stream.write(path.read_bytes())
            path.unlink()
            for source in (compressed, path):
                result = an.load(source)
                for expected, actual in zip(plain[:4], result[:4]):
                    np.testing.assert_array_equal(expected, actual)
                self.assertEqual(plain[4:], result[4:])

    def test_truncated_gzip_is_rejected(self):
        import gzip
        import analyze_superscan as an
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'capture.jsonl'
            synth(path, 2, [])
            compressed = path.with_suffix('.jsonl.gz')
            compressed.write_bytes(gzip.compress(path.read_bytes())[:-8])
            with self.assertRaises((EOFError, OSError)):
                an.load(compressed)


@unittest.skipUnless(HAVE, 'needs matplotlib, scipy and POSIX')
class SuperscanTests(unittest.TestCase):
    def run_tool(self, signals, sweeps=90, t_start=1.7e9, extra=()):
        import analyze_superscan as an
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        src = Path(d.name) / 'superscan.jsonl'; synth(src, sweeps, signals, t_start)
        (Path(d.name) / 'bands.json').write_text(json.dumps(BANDS), encoding='utf-8')
        out = Path(d.name) / 'out'; argv = sys.argv
        sys.argv = ['x', str(src), str(out), '--tag', 't'] + [x.replace('{d}', d.name) for x in extra]
        self._dir = Path(d.name)
        try:
            self.assertEqual(an.main(), 0)
        finally:
            sys.argv = argv
        manifest=json.loads((out / 'bundle-manifest.json').read_text(encoding='utf-8'))
        for helper in ('doppler_evidence.py','report_navigation.py'):
            self.assertTrue(any(path.endswith('/'+helper) for path in manifest['inputs']), helper)
        return out, json.loads((out / 't_summary.json').read_text(encoding='utf-8'))

    def test_leo_pass_is_tracked_fitted_and_stable_and_rising_lines_are_not_doppler(self):
        always = lambda t: True
        out, s = self.run_tool([(lambda t: 437.1e6 - 9e3 * np.tanh((t - 160) / 70), 12, always),        # UHF pass, tca 160 s
                                (lambda t: 137.62e6 - 3e3 * np.tanh((t - 120) / 60), 15, always),       # VHF pass, tca 120 s
                                (lambda t: 436.2e6, 6, always),                                          # stable carrier
                                (lambda t: 435.4e6 + 6.0 * t, 8, always)])                                # rising drift (not LEO)
        for name in ('t_analysis.pdf', 't_doppler.png', 't_tracks.csv', 't_lines.csv', 't_events.csv', 't_waterfall_uhf_435_438.html', 't_waterfall_vhf_137.png'):
            self.assertTrue((out / name).exists(), name)
        tr = [t for b in s['bands'] for t in b['tracks']]
        dop = sorted([t for t in tr if t['kind'] == 'doppler'], key=lambda t: t['f0_hz'])
        self.assertEqual(len(dop), 2, tr)
        vhf, uhf = dop
        self.assertAlmostEqual(vhf['f0_hz'], 137.62e6, delta=150); self.assertAlmostEqual(vhf['tca_s'], 120, delta=6)
        self.assertAlmostEqual(vhf['rate_peak_hz_s'], -50, delta=6)
        self.assertAlmostEqual(uhf['f0_hz'], 437.1e6, delta=250); self.assertAlmostEqual(uhf['tca_s'], 160, delta=6)
        self.assertAlmostEqual(uhf['rate_peak_hz_s'], -9e3 / 70, delta=12)
        self.assertTrue(any(t['kind'] == 'drift' and t['shift_hz'] > 0 for t in tr), tr)
        self.assertTrue(any(abs(l['f_mhz'] - 436.2) < 0.001 for b in s['bands'] for l in b['lines']))

    def test_quiet_band_gives_no_tracks_and_a_burst_is_an_event(self):
        out, s = self.run_tool([(lambda t: 145.9e6, 10, lambda t: 60 < t < 90)], sweeps=60)
        self.assertEqual(s['doppler_tracks'], 0)
        ev = [e for b in s['bands'] for e in b['events']]
        self.assertTrue(any(abs(e['f_mhz'] - 145.9) < 0.002 and 55 < e['t_start_s'] < 95 for e in ev), ev)


def _cks(l):
    return str(sum(int(c) if c.isdigit() else (1 if c == '-' else 0) for c in l[:68]) % 10)


def _tle(norad, epoch_unix, inc, raan, mm, ma=0.0):
    e = datetime.datetime.fromtimestamp(epoch_unix, datetime.timezone.utc); doy = (e - datetime.datetime(e.year, 1, 1, tzinfo=datetime.timezone.utc)).total_seconds() / 86400 + 1
    l1 = f"1 {norad:05d}U 26001A   {e.year % 100:02d}{doy:012.8f}  .00000000  00000-0  00000-0 0  999"
    l2 = f"2 {norad:05d} {inc:8.4f} {raan:8.4f} 0001000   0.0000 {ma:8.4f} {mm:11.8f}    1"
    return l1 + _cks(l1), l2 + _cks(l2)


try:
    import sgp4  # noqa
    HAVE_SGP4 = True
except Exception:
    HAVE_SGP4 = False


class ControlTests(unittest.TestCase):
    def test_guided_hits_must_follow_a_moving_curve(self):
        import superscan_id as sid
        step = 244.140625
        kineis = [(76, 478.0, 400642236.0, -3751.0, 1.5), (77, 484.0, 400641992.0, -3750.0, 1.6), (78, 491.0, 400641504.0, -3975.0, 1.5)]
        flat = [(278, 1736.0, 145827197.0, -837.0, 1.2), (279, 1742.0, 145828418.0, 400.0, 1.3), (282, 1761.0, 145826953.0, -1007.0, 1.7),
                (288, 1798.0, 145829395.0, 1586.0, 1.3)]                         # curve moves 230 Hz: a fixed uplink fits as well
        self.assertTrue(sid.doppler_discriminates(kineis, step))
        self.assertFalse(sid.doppler_discriminates(flat, step))
        fixed = [(k, 10.0 * k, 145.828e6, 145.828e6 - (145.828e6 - 3e3 + 300.0 * k), 2.0) for k in range(5)]   # curve moves 1.2 kHz, source does not
        self.assertFalse(sid.doppler_discriminates(fixed, step))

    def test_control_curve_crossing_a_detected_signal_is_not_a_noise_false_alarm(self):
        import superscan_id as sid
        A = dict(bands=[dict(band=dict(lo_hz=399.9e6, hi_hz=403e6), events=[dict(f_mhz=400.642, t_start_s=478.0, t_end_s=484.0)],
                             tracks=[dict(kind='stable', points=(np.array([0.0, 900.0]), np.array([401.6e6, 401.6e6])))])])
        on = [(76, 478.0, 400642236.0, -3751.0, 1.5), (77, 484.0, 400641992.0, -3750.0, 1.6), (78, 491.0, 400641504.0, -3975.0, 1.5)]
        self.assertTrue(sid.on_signal(A, on, 6.5))
        self.assertFalse(sid.on_signal(A, [(h[0], h[1] + 300, h[2], h[3], h[4]) for h in on], 6.5))
        self.assertFalse(sid.on_signal(A, [(1, 10.0, 401.6e6, 0.0, 1.0)], 6.5))     # stable lines are masked, not signals


@unittest.skipUnless(HAVE, 'needs matplotlib, scipy and POSIX')
class LineOriginTests(unittest.TestCase):
    def test_rf_line_seen_from_both_los_and_spur_from_one(self):
        import analyze_superscan as an
        rate, n = 2e6, 4096; step = rate / n; c = [145.0e6, 145.3e6]
        rng = np.random.default_rng(3); R = rng.normal(0, 0.3, (40, 2, n)).astype(np.float32)
        rf, spur = 145.15e6, 145.0e6 + 600e3          # spur: fixed +600 kHz offset in hop 0 only
        for h in (0, 1):
            R[:, h, int(round((rf - c[h]) / step)) + n // 2] += 8
        R[:, 0, int(round((spur - c[0]) / step)) + n // 2] += 8
        L = an.line_origin([dict(f_mhz=rf / 1e6, excess_db=8.0), dict(f_mhz=spur / 1e6, excess_db=8.0)], R, c, step, 100e3, 0.425 * rate)
        self.assertTrue(L[0]['origin'].startswith('RF'), L[0]['origin'])
        self.assertTrue(L[1]['origin'].startswith('LO spur'), L[1]['origin'])
        self.assertEqual(len(L[1]['views']), 2)


@unittest.skipUnless(HAVE and HAVE_SGP4, 'needs matplotlib, scipy, sgp4 and POSIX')
class IdentificationTests(unittest.TestCase):
    run_tool = SuperscanTests.run_tool
    QTH = dict(lat_deg=63.3, lon_deg=10.3, alt_m=50)

    def test_pass_is_identified_by_its_predicted_doppler_and_silent_pass_is_listed(self):
        import satdb as sd
        epoch = datetime.datetime(2026, 11, 22, 0, 0, tzinfo=datetime.timezone.utc).timestamp()
        l1, l2 = _tle(99001, epoch, 97.5, 40.0, 15.2)
        t = np.arange(epoch, epoch + 86400, 10.0); el = sd.topo(l1, l2, t, self.QTH)[0]
        tmax = float(t[int(np.nanargmax(np.where(el < 75, el, -90)))]); t_start = tmax - 240
        m1, m2 = _tle(99002, epoch, 97.5, 40.0, 15.2, ma=7.0)            # same plane, ~2 min behind: also visible, silent
        tt = np.arange(t_start - 120, t_start + 600, 2.0); rr = sd.topo(l1, l2, tt, self.QTH)[3]
        f_rx = lambda x: 437.2e6 * (1 - np.interp(x + t_start, tt, rr) / sd.C) + 1500.0      # 1.5 kHz transmitter offset
        d = tempfile.mkdtemp(); self.addCleanup(lambda: __import__('shutil').rmtree(d))
        db = Path(d) / 'satdb'; db.mkdir()
        (db / 'tle.json').write_text(json.dumps([dict(name='TESTSAT-1', norad=99001, l1=l1, l2=l2), dict(name='TESTSAT-2', norad=99002, l1=m1, l2=m2)]), encoding='utf-8')
        (db / 'transmitters.json').write_text(json.dumps([
            dict(norad_cat_id=99001, downlink_low=437.2e6, mode='CW', baud=None, alive=True, status='active', description='beacon'),
            dict(norad_cat_id=99002, downlink_low=436.5e6, mode='GMSK', baud=9600, alive=True, status='active', description='telemetry')]), encoding='utf-8')
        (db / 'satellites.json').write_text(json.dumps([dict(norad_cat_id=99001, name='TESTSAT-1', status='alive'), dict(norad_cat_id=99002, name='TESTSAT-2', status='alive')]), encoding='utf-8')
        (db / 'meta.json').write_text(json.dumps(dict(fetched_utc='2026-11-22T00:00:00+00:00', tle_count=2)), encoding='utf-8')
        (Path(d) / 'qth.json').write_text(json.dumps(self.QTH), encoding='utf-8')
        out, s = self.run_tool([(f_rx, 14, lambda x: True)], sweeps=120, t_start=t_start,
                               extra=['--qth', str(Path(d) / 'qth.json'), '--satdb', str(db)])
        ids = s['identification']['ids']
        self.assertTrue(s['identification']['available'], s['identification'])
        hit = [i for i in ids if i['norad'] == 99001]
        self.assertTrue(hit, ids)
        self.assertEqual(hit[0]['confidence'], 'strong', hit[0])
        self.assertAlmostEqual(hit[0]['offset_hz'], 1500, delta=250)
        self.assertEqual(hit[0]['format_check'], 'consistent', hit[0])
        self.assertIn('carrier', hit[0]['observed_format'])
        self.assertIn(99002, [p['norad'] for p in s['identification']['not_heard']])
        self.assertFalse([i for i in ids if i['norad'] == 99002])
        for name in ('t_passes.csv', 't_p7_identification.png', 't_p8_passes.png'):
            self.assertTrue((out / name).exists(), name)

    def test_weak_steady_carrier_is_found_by_the_doppler_corrected_stack_only(self):
        import satdb as sd
        epoch = datetime.datetime(2026, 11, 22, 0, 0, tzinfo=datetime.timezone.utc).timestamp()
        l1, l2 = _tle(99011, epoch, 97.5, 40.0, 15.2)
        t = np.arange(epoch, epoch + 86400, 10.0); el = sd.topo(l1, l2, t, self.QTH)[0]
        tmax = float(t[int(np.nanargmax(np.where(el < 75, el, -90)))]); t_start = tmax - 240
        tt = np.arange(t_start - 120, t_start + 600, 2.0); rr = sd.topo(l1, l2, tt, self.QTH)[3]
        f_rx = lambda x: 435.6e6 * (1 - np.interp(x + t_start, tt, rr) / sd.C) - 2200.0
        d = tempfile.mkdtemp(); self.addCleanup(lambda: __import__('shutil').rmtree(d))
        db = Path(d) / 'satdb'; db.mkdir()
        (db / 'tle.json').write_text(json.dumps([dict(name='FAINTSAT', norad=99011, l1=l1, l2=l2)]), encoding='utf-8')
        (db / 'transmitters.json').write_text(json.dumps([dict(norad_cat_id=99011, downlink_low=435.6e6, mode='CW', alive=True, status='active', description='beacon')]), encoding='utf-8')
        (db / 'satellites.json').write_text(json.dumps([dict(norad_cat_id=99011, name='FAINTSAT', status='alive')]), encoding='utf-8')
        (db / 'meta.json').write_text(json.dumps(dict(fetched_utc='2026-11-22T00:00:00+00:00', tle_count=1)), encoding='utf-8')
        (Path(d) / 'qth.json').write_text(json.dumps(self.QTH), encoding='utf-8')
        out, s = self.run_tool([(f_rx, -9.5, lambda x: True)], sweeps=120, t_start=t_start, extra=['--qth', str(Path(d) / 'qth.json'), '--satdb', str(db)])
        I = s['identification']
        self.assertEqual(s['doppler_tracks'], 0)
        hit = [i for i in I['ids'] if i['norad'] == 99011]
        self.assertTrue(hit and hit[0]['kind'] == 'stacked', I['ids'])
        self.assertAlmostEqual(hit[0]['offset_hz'], -2200, delta=400)
        self.assertEqual(I['stack_control']['false_detections'], 0)

    def test_fixed_terrestrial_carrier_under_a_slow_curve_is_not_a_stack_detection(self):
        import satdb as sd
        epoch = datetime.datetime(2026, 11, 22, 0, 0, tzinfo=datetime.timezone.utc).timestamp()
        l1, l2 = _tle(99011, epoch, 97.5, 40.0, 15.2)
        t = np.arange(epoch, epoch + 86400, 2.0); el = sd.topo(l1, l2, t, self.QTH)[0]
        k = int(np.nanargmax(el)); k += int(np.flatnonzero(el[k:] < 12)[0]); t_start = float(t[k]) - 40     # descending, low: slow Doppler
        tt = np.arange(t_start - 60, t_start + 300, 2.0); rr = sd.topo(l1, l2, tt, self.QTH)[3]
        span = 435.6e6 * np.ptp(np.interp(t_start + np.arange(0, 40 * 3.62, 3.62), tt, rr)) / sd.C
        self.assertLess(span, 6 * STEP)
        f_line = 435.6e6 * (1 - np.interp(t_start + 70, tt, rr) / sd.C) - 2200.0          # sits under the curve all run
        d = tempfile.mkdtemp(); self.addCleanup(lambda: __import__('shutil').rmtree(d))
        db = Path(d) / 'satdb'; db.mkdir()
        (db / 'tle.json').write_text(json.dumps([dict(name='FAINTSAT', norad=99011, l1=l1, l2=l2)]), encoding='utf-8')
        (db / 'transmitters.json').write_text(json.dumps([dict(norad_cat_id=99011, downlink_low=435.6e6, mode='CW', alive=True, status='active', description='beacon')]), encoding='utf-8')
        (db / 'satellites.json').write_text(json.dumps([dict(norad_cat_id=99011, name='FAINTSAT', status='alive')]), encoding='utf-8')
        (db / 'meta.json').write_text(json.dumps(dict(fetched_utc='2026-11-22T00:00:00+00:00', tle_count=1)), encoding='utf-8')
        (Path(d) / 'qth.json').write_text(json.dumps(self.QTH), encoding='utf-8')
        out, s = self.run_tool([(lambda x: f_line, -8.0, lambda x: True)], sweeps=40, t_start=t_start, extra=['--qth', str(Path(d) / 'qth.json'), '--satdb', str(db)])
        I = s['identification']
        self.assertFalse([i for i in I['ids'] if i['norad'] == 99011], I['ids'])

    def test_without_database_report_says_why(self):
        out, s = self.run_tool([(lambda t: 436.2e6, 6, lambda t: True)], sweeps=30)
        self.assertFalse(s['identification']['available'])
        self.assertIn('database', s['identification']['reason'])


if __name__ == '__main__':
    unittest.main()


@unittest.skipUnless(HAVE_SGP4, 'needs sgp4')
class DopplerPostUnitTests(unittest.TestCase):
    """Fit and extreme-Doppler logic on SGP4 geometry, without a recording."""
    QTH = IdentificationTests.QTH if 'IdentificationTests' in globals() else dict(lat_deg=63.3, lon_deg=10.3, alt_m=50)

    def setUp(self):
        import satdb as sd
        self.sd = sd
        self.epoch = datetime.datetime(2026, 11, 22, 0, 0, tzinfo=datetime.timezone.utc).timestamp()
        self.l1, self.l2 = _tle(99001, self.epoch, 97.5, 40.0, 15.2)
        t = np.arange(self.epoch, self.epoch + 86400, 10.0); el = sd.topo(self.l1, self.l2, t, self.QTH)[0]
        self.tmax = float(t[int(np.nanargmax(np.where(el < 75, el, -90)))])

    def test_full_pass_has_aos_tca_los_and_a_timing_error_is_recovered_jointly_with_offset_and_drift(self):
        import doppler_post as dp
        fp = dp.full_pass(dict(l1=self.l1, l2=self.l2), self.QTH, self.tmax)
        self.assertIsNotNone(fp)
        self.assertLess(fp['t'][0], fp['tca']['t']); self.assertLess(fp['tca']['t'], fp['t'][-1])
        self.assertTrue(fp['tca_inside']); self.assertAlmostEqual(fp["tca"]["t"], self.tmax, delta=60)
        self.assertGreater(fp['max_el'], 60); self.assertLessEqual(abs(fp['aos']['el']), 0.5); self.assertLessEqual(abs(fp['los']['el']), 0.5)
        f_ref, tau, off, drift = 437.2e6, 7.5, 1200.0, 2.0
        t = np.arange(fp['tca']['t'] - 200, fp['tca']['t'] + 200, 3.7)
        t_mid = float(np.median(t))
        rng = np.random.default_rng(1)
        f = f_ref * (1 - np.interp(t + tau, fp['t'], fp['rr']) / self.sd.C) + off + drift * (t - t_mid) + rng.normal(0, 30, len(t))
        fit = dp._fit_time_shift(t, f, fp, f_ref, 244.14, t_mid)
        self.assertTrue(fit['constrained'], fit)
        self.assertAlmostEqual(fit['dt_s'], tau, delta=0.5)
        self.assertAlmostEqual(fit['offset_hz'], off, delta=40)
        self.assertAlmostEqual(fit['drift_hz_s'], drift, delta=0.15)
        self.assertLess(fit['rms_hz'], 45)
        early = t < fp['tca']['t'] - 150                  # far from TCA the Doppler is almost linear: dt trades against the offset
        flat = dp._fit_time_shift(t[early][:5], f[early][:5], fp, f_ref, 244.14, t_mid)
        self.assertFalse(flat['constrained'], flat)

    def test_report_wording(self):
        import doppler_post as dp
        self.assertEqual(dp._plural(1, 'point'), '1 point'); self.assertEqual(dp._plural(3, 'point'), '3 points')
        self.assertEqual(dp._plural(196, 'predicted in-band pass'), '196 predicted in-band passes')
        self.assertEqual(dp.evidence(dict(kind='guided', confidence='guided (4 sweeps)')), 'guided (4 sweeps)')
        self.assertEqual(dp.evidence(dict(kind='track', confidence='strong')), 'track strong')

    def test_extreme_doppler_flags_s_band_passes_a_slow_plan_cannot_follow(self):
        import doppler_post as dp
        sweep = 244.0                                        # sat-s at 2 MS/s with dither: one look every four minutes
        A = dict(t_ref=self.tmax - 300, info=dict(step_hz=244.14), id=dict(passes=[]),
                 timing=dict(sweep_period_s=sweep, dwell_s=0.5, span_s=600.0),
                 _orbit=dict(qth=self.QTH, tles={99001: dict(l1=self.l1, l2=self.l2, norad=99001, name='T')},
                             preds=[dict(norad=99001, name='T', sat_status='alive', t_max_el=self.tmax,
                                         transmitters=[dict(f_hz=2245e6, alive=True, status='active', mode='BPSK'),
                                                       dict(f_hz=137.5e6, alive=True, status='active', mode='APT'),
                                                       dict(f_hz=1.5e6, alive=True, status='active', mode='CW')])]))
        rows = {round(r['f_mhz']): r for r in dp.extremes(A)}
        s = rows[2245]
        self.assertIn('exceeds the tracker gate', s['verdict']); self.assertIn('steep part sampled', s['verdict']); self.assertIn('smeared', s['verdict'])
        self.assertEqual(s['verdict_short'].count('·'), 2, s['verdict_short'])
        self.assertLess(rows[2]['steep_swing_khz'] * 1e3, 4 * 244.14)    # a steep part within a few bins is not undersampled
        self.assertEqual(rows[2]['verdict'], 'trackable')
        self.assertGreater(s['scanned_max_rate_hz_s'], 300); self.assertGreater(s['step_per_look_khz'], 50)
        self.assertAlmostEqual(s['scanned_max_rate_hz_s'] / rows[138]['scanned_max_rate_hz_s'], 2245 / 137.5, delta=0.2)
        A['timing']['sweep_period_s'] = 1.0                   # the same passes with a 1 s revisit (even 3 s is too slow at 2.2 GHz overhead)
        rows = {round(r['f_mhz']): r for r in dp.extremes(A)}
        self.assertEqual(rows[138]['verdict'], 'trackable')
        self.assertNotIn('gate', rows[2245]['verdict'])
        self.assertIn(99001, A['_orbit']['full_passes'])


@unittest.skipUnless(HAVE, 'needs matplotlib, scipy and POSIX')
class SubNoiseReportTests(unittest.TestCase):
    run_tool = SuperscanTests.run_tool

    def test_carriers_under_the_per_sweep_floor_are_found_by_integration_and_drift_search(self):
        always = lambda t: True
        out, s = self.run_tool([(lambda t: 436.85e6, -11, always),                    # steady, -11 dB under the noise per bin
                                (lambda t: 437.10e6 + 20.0 * t, -8, always),           # drifting 20 Hz/s, -8 dB
                                (lambda t: 436.2e6, 6, always)], sweeps=120)           # ordinary visible line
        D = s['subnoise']
        self.assertTrue(D['available'], D)
        self.assertTrue((out / 't_p12_subnoise.png').exists() and (out / 't_subnoise.csv').exists())
        uhf = next(b for b in D['bands'] if b['lo_hz'] <= 436.85e6 <= b['hi_hz'])
        I = uhf['integrated']
        c = next(c for c in I['candidates'] if abs(c['f_mhz'] - 436.85) < 1e-3)
        self.assertTrue(c['persistent'] and c['z'] > 6 and c['z_per_look'] < 2, c)
        self.assertLess(c['snr_db'], -6)
        self.assertNotIn(436.2, [round(x['f_mhz'], 1) for x in I['candidates']])   # the visible line stays with the per-sweep search
        self.assertGreater(I['processing_gain_db'], 6)
        self.assertEqual(sum(b['integrated']['control_dips'] for b in D['bands']), 0)
        lines = [l for b in s['bands'] for l in b['lines']]
        self.assertFalse(any(abs(l['f_mhz'] - 436.85) < 1e-3 for l in lines))      # invisible to the per-sweep line search
        drift_band = next(b for b in D['bands'] if b['lo_hz'] <= 437.1e6 <= b['hi_hz'])
        self.assertTrue(drift_band['drift']['ran'], drift_band['drift'])
        d = [c for c in drift_band['drift']['candidates'] if abs(c['drift_hz_s'] - 20) < 5]
        self.assertTrue(d, drift_band['drift'])
        self.assertLess(d[0]['z_per_look'], 4)
        self.assertEqual(D['totals']['control_drift_hits'], 0)
        self.assertEqual(D['planes_page'], 't_p12_subnoise_planes.png')          # de-Doppler planes and depth ladder
        self.assertTrue((out / 't_p12_subnoise_planes.png').exists())
        self.assertNotIn('"_plane', json.dumps(s))                                # the planes stay out of the summary


@unittest.skipUnless(HAVE and HAVE_SGP4, 'needs matplotlib, scipy, sgp4 and POSIX')
class DopplerPostReportTests(unittest.TestCase):
    run_tool = SuperscanTests.run_tool
    QTH = IdentificationTests.QTH

    def test_pass_gets_geometry_fit_azel_trace_and_extremes_in_the_report(self):
        import csv
        import satdb as sd
        epoch = datetime.datetime(2026, 11, 22, 0, 0, tzinfo=datetime.timezone.utc).timestamp()
        l1, l2 = _tle(99001, epoch, 97.5, 40.0, 15.2)
        t = np.arange(epoch, epoch + 86400, 10.0); el = sd.topo(l1, l2, t, self.QTH)[0]
        tmax = float(t[int(np.nanargmax(np.where(el < 75, el, -90)))]); t_start = tmax - 240
        tt = np.arange(t_start - 300, t_start + 900, 0.5); rr = sd.topo(l1, l2, tt, self.QTH)[3]
        tau, drift = 6.0, 1.5                                 # satellite 6 s ahead of its TLE, 1.5 Hz/s oscillator drift
        # synth() evaluates f at the record start; the analysis times a record at its dwell midpoint (+0.25 s)
        f_rx = lambda x: 437.2e6 * (1 - np.interp(x + t_start + tau, tt, rr) / sd.C) + 1500.0 + drift * (x - 200)
        d = tempfile.mkdtemp(); self.addCleanup(lambda: __import__('shutil').rmtree(d))
        db = Path(d) / 'satdb'; db.mkdir()
        (db / 'tle.json').write_text(json.dumps([dict(name='TESTSAT-1', norad=99001, l1=l1, l2=l2)]), encoding='utf-8')
        (db / 'transmitters.json').write_text(json.dumps([dict(norad_cat_id=99001, downlink_low=437.2e6, mode='CW', baud=None, alive=True, status='active', description='beacon')]), encoding='utf-8')
        (db / 'satellites.json').write_text(json.dumps([dict(norad_cat_id=99001, name='TESTSAT-1', status='alive')]), encoding='utf-8')
        (db / 'meta.json').write_text(json.dumps(dict(fetched_utc='2026-11-22T00:00:00+00:00', tle_count=1)), encoding='utf-8')
        (Path(d) / 'qth.json').write_text(json.dumps(self.QTH), encoding='utf-8')
        out, s = self.run_tool([(f_rx, 14, lambda x: True)], sweeps=120, t_start=t_start, extra=['--qth', str(Path(d) / 'qth.json'), '--satdb', str(db)])
        P = s['doppler_post']
        self.assertTrue(P['available'], P)
        c = next(c for c in P['candidates'] if c['norad'] == 99001)
        F = c['fit']
        self.assertTrue(F['time_offset']['constrained'], F)
        self.assertAlmostEqual(F['time_offset']['dt_s'], tau - 0.25, delta=0.5)
        self.assertAlmostEqual(F['drift_hz_s'], drift, delta=0.1)
        self.assertLess(F['rms_hz'], 60)
        self.assertGreater(F['rms_without_timing_hz'], 3 * F['rms_hz'])
        self.assertAlmostEqual(F['time_offset']['along_track_km'], F['time_offset']['dt_s'] * c['pass']['orbital_speed_kms'], delta=0.05)
        self.assertTrue(c['pass']['tca_inside'] and c['pass']['max_el_deg'] > 60)
        self.assertEqual(c['measured']['below_mask_points'], 0)
        X = c['extremes']['detected']
        self.assertAlmostEqual(X['max_rate_hz_s'], X['predicted_rate_there_hz_s'], delta=8)
        self.assertGreater(c['extremes']['pass_max_doppler_hz'], 9e3)
        self.assertLess(abs(c['level_vs_range']['slope']), 0.2)          # constant synthetic amplitude: no range dependence
        self.assertTrue(any(r['norad'] == 99001 and r['verdict'] == 'trackable' for r in P['extremes']), P['extremes'])
        for name in ('t_p10_doppler_post.png', 't_p10_doppler_1.png', 't_p10_doppler_1_math.png', 't_p11_extreme_doppler.png', 't_doppler_trace.csv',
                     't_pass_azel.csv', 't_doppler_extremes.csv', 't_doppler_explorer.html'):
            self.assertTrue((out / name).exists(), name)
        self.assertEqual(P['explorer'], 't_doppler_explorer.html')
        html = (out / 't_doppler_explorer.html').read_text(encoding='utf-8')
        import re
        X = json.loads(re.search(r'const DATA = (\{.*?\});\n', html, re.S).group(1))
        k = next(k for k in X['candidates'] if k['norad'] == 99001)
        self.assertAlmostEqual(k['dt_best'], F['time_offset']['dt_s'], delta=0.05)
        self.assertAlmostEqual(k['drift'], F['drift_hz_s'], delta=0.01)
        # Check exported field names, not random substrings in encoded spectral data.
        def keys(value):
            if isinstance(value, dict):
                return set(value).union(*(keys(v) for v in value.values()))
            if isinstance(value, list):
                return set().union(*(keys(v) for v in value))
            return set()
        self.assertFalse(keys(X) & {'qth', 'latitude', 'longitude', 'lat', 'lon', 'lat_deg', 'lon_deg', 'alt_m'})
        trace = list(csv.DictReader((out / 't_doppler_trace.csv').open(encoding='utf-8')))
        self.assertEqual(len([r for r in trace if r['source'] == 'detected']), F['points'])
        self.assertLess(np.median([abs(float(r['residual_hz'])) for r in trace]), 60)
        azel = [r for r in csv.DictReader((out / 't_pass_azel.csv').open(encoding='utf-8')) if r['norad'] == '99001']
        self.assertEqual(azel[0]['step_s'], '1')
        el_ = np.array([float(r['el_deg']) for r in azel])
        self.assertLessEqual(abs(el_[0]), 0.5); self.assertLessEqual(abs(el_[-1]), 0.5); self.assertGreater(el_.max(), 60)   # AOS to LOS
        self.assertTrue({'0', '1'} <= {r['in_scan'] for r in azel})
        self.assertNotIn('lat', (out / 't_pass_azel.csv').read_text(encoding='utf-8').splitlines()[0])            # observer position never written


class DopplerPageOrderTests(unittest.TestCase):
    def test_overview_then_candidates_in_number_order_then_extremes(self):
        import analyze_scan_set as ss
        names = ['s_p13_locator_12.png', 's_p12_subnoise_planes.png', 's_p12_subnoise.png', 's_p10_doppler_2.png', 's_p10_doppler_2_math.png',
                 's_p13_locator_3.png', 's_p11_extreme_doppler.png', 's_p10_doppler_post.png', 's_p10_doppler_1_math.png', 's_p13_locator.png',
                 's_p10_doppler_1.png', 's_p10_doppler_10.png', 's_p13_locator_blind_2.png', 's_p13_locator_blind_1.png']
        self.assertEqual([p.name for p in sorted(map(Path, names), key=ss.doppler_page_order)],
                         ['s_p10_doppler_post.png', 's_p10_doppler_1.png', 's_p10_doppler_1_math.png', 's_p10_doppler_2.png', 's_p10_doppler_2_math.png',
                          's_p10_doppler_10.png', 's_p11_extreme_doppler.png', 's_p12_subnoise.png', 's_p12_subnoise_planes.png',
                          's_p13_locator.png', 's_p13_locator_3.png', 's_p13_locator_12.png', 's_p13_locator_blind_1.png', 's_p13_locator_blind_2.png'])

    def test_every_page_gets_a_caption(self):
        import analyze_scan_set as ss
        cap = {n: ss.page_caption(Path(n)) for n in ('s_p10_doppler_post.png', 's_p10_doppler_3.png', 's_p10_doppler_3_math.png',
                                                     's_p11_extreme_doppler.png', 's_p12_subnoise.png', 's_p12_subnoise_planes.png',
                                                     's_p13_locator.png', 's_p13_locator_4.png')}
        self.assertEqual(len(set(cap.values())), len(cap))
        self.assertTrue(cap['s_p10_doppler_3.png'].startswith('Candidate 3'))
        self.assertIn('χ²', cap['s_p10_doppler_3_math.png'])
        self.assertIn('planes', cap['s_p12_subnoise_planes.png'])
        self.assertTrue(cap['s_p13_locator_4.png'].startswith('Unknown downlink 4'))
        self.assertTrue(ss.page_caption(Path('s_p13_locator_blind_2.png')).startswith('Blind check 2'))
