"""Below-the-noise-floor searches on synthetic residuals: carriers no single sweep shows, and honest controls."""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
try:
    import scipy  # noqa: F401
    HAVE = True
except ImportError:
    HAVE = False

STEP = 244.14


def residual(rows, bins, seed=3, sigma_lin=0.065):
    """Levelled PSD residual in dB: a 245-segment Welch estimate scatters ~0.28 dB per bin and look."""
    rng = np.random.default_rng(seed)
    return 1 + rng.normal(0, sigma_lin, (rows, bins))


def carrier(L, rows, j_of_r, snr_lin, width=1.2):
    k = np.arange(L.shape[1])
    for r in rows:
        L[r] += snr_lin * np.exp(-0.5 * ((k - j_of_r(r)) / width) ** 2)


@unittest.skipUnless(HAVE, 'needs scipy')
class IntegratedLineTests(unittest.TestCase):
    def test_finds_a_steady_carrier_eleven_db_under_the_noise_and_rejects_a_burst(self):
        import deep_search as ds
        rows, bins = 60, 4000
        L = residual(rows, bins)
        carrier(L, range(rows), lambda r: 1000.3, 10 ** (-11 / 10))       # -11 dB SNR per bin, every look
        carrier(L, range(20, 23), lambda r: 2500.0, 10 ** (6 / 10))         # +6 dB burst in 3 of 60 looks
        B = 10 * np.log10(L)
        f = 437e6 + np.arange(bins) * STEP
        sig = ds.robust_sigma(B)
        r = ds.integrated_lines(B, f, STEP, sig)
        c = r['candidates'][0]
        self.assertEqual(round((c['f_mhz'] * 1e6 - f[0]) / STEP), 1000)
        self.assertLess(c['z_per_look'], 2.0)                               # invisible in any single look
        self.assertGreater(c['z'], 8)
        self.assertTrue(c['persistent'])
        self.assertAlmostEqual(c['snr_db'], -11, delta=1.5)
        self.assertFalse(any(abs((x['f_mhz'] * 1e6 - f[0]) / STEP - 2500) < 4 for x in r['candidates']), r['candidates'])
        self.assertEqual(r['found'], 1, r['candidates'])
        self.assertEqual(r['control_dips'], 0)
        self.assertLess(r['limit_integrated_snr_db'], r['limit_look_snr_db'] - 7)   # ~sqrt(54) looks
        self.assertGreater(r['processing_gain_db'], 7)
        again = ds.integrated_lines(B, f, STEP, sig, exclude_hz=[f[1000]])
        self.assertEqual(again['found'], 0)                                  # already reported by the per-sweep search

    def test_a_line_present_in_one_half_only_is_not_called_persistent(self):
        import deep_search as ds
        rows, bins = 60, 3000
        L = residual(rows, bins, seed=5)
        carrier(L, range(30), lambda r: 700.0, 10 ** (-7 / 10))
        B = 10 * np.log10(L)
        r = ds.integrated_lines(B, 1e8 + np.arange(bins) * STEP, STEP, ds.robust_sigma(B))
        c = r['candidates'][0]
        self.assertFalse(c['persistent'], c)
        self.assertGreater(c['z_halves'][0], 4)

    def test_snr_of_an_excess(self):
        import deep_search as ds
        self.assertAlmostEqual(float(ds.snr_db(10 * np.log10(2))), 0.0, places=6)
        self.assertAlmostEqual(float(ds.snr_db(10 * np.log10(1.01))), -20.0, places=6)
        self.assertEqual(float(ds.snr_db(0.0)), -np.inf)


@unittest.skipUnless(HAVE, 'needs scipy')
class DriftSearchTests(unittest.TestCase):
    def test_finds_a_drifting_carrier_below_the_per_look_threshold_and_measures_its_rate(self):
        import deep_search as ds
        rows, bins, period = 48, 3000, 28.6
        L = residual(rows, bins, seed=11)
        carrier(L, range(rows), lambda r: 600 + 2.5 * r, 10 ** (-8 / 10))   # 2.5 bins per look = 21 Hz/s, -8 dB SNR
        B = 10 * np.log10(L)
        f = 137e6 + np.arange(bins) * STEP
        rate = 137.5e6 * 7.6e3 ** 2 / (299792458.0 * 300e3)
        r = ds.drift_search(B, f, STEP, period, rate)
        self.assertTrue(r['ran'], r)
        self.assertGreaterEqual(r['found'], 1, r)
        c = r['candidates'][0]
        self.assertLess(c['z_per_look'], 4.0)                                # no single look reaches the tracker threshold
        self.assertAlmostEqual(c['drift_hz_s'], 2.5 * STEP / period, delta=0.15 * 2.5 * STEP / period)
        j0 = (c['f_mhz'] * 1e6 - f[0]) / STEP
        self.assertAlmostEqual(j0, 600 + 2.5 * c['first_look'], delta=3)
        self.assertGreaterEqual(c['chunks'], 3)                              # one candidate followed across chunks
        self.assertEqual(r['control_hits'], 0)
        self.assertLess(r['limit_snr_db'], r['limit_look_snr_db'] - 3)
        none = ds.drift_search(B, f, STEP, period, rate, exclude=lambda row, fx: abs(fx - (f[0] + (600 + 2.5 * row) * STEP)) < 5 * STEP)
        self.assertEqual(none['found'], 0)                                   # explained by the tracker: not repeated

    def test_pure_noise_gives_no_candidates_and_a_slow_revisit_is_refused_with_a_reason(self):
        import deep_search as ds
        B = 10 * np.log10(residual(40, 2500, seed=21))
        f = 435e6 + np.arange(2500) * STEP
        rate = 437e6 * 7.6e3 ** 2 / (299792458.0 * 300e3)
        r = ds.drift_search(B, f, STEP, 28.6, rate)
        self.assertTrue(r['ran'] and r['found'] == 0 and r['control_hits'] == 0, r)
        slow = ds.drift_search(B, f, STEP, 244.0, rate)
        self.assertFalse(slow['ran'])
        self.assertIn('too slow', slow['reason'])

    def test_a_strong_burst_does_not_become_a_drifting_carrier(self):
        import deep_search as ds
        rows, bins = 40, 2500
        L = residual(rows, bins, seed=31)
        carrier(L, [17], lambda r: 900.0, 10 ** (25 / 10), width=3.0)   # one APRS-like burst, +25 dB in a single look
        B = 10 * np.log10(L)
        f = 144.8e6 + np.arange(bins) * STEP
        r = ds.drift_search(B, f, STEP, 28.6, 144.8e6 * 7.6e3 ** 2 / (299792458.0 * 300e3))
        self.assertEqual(r['found'], 0, r['candidates'][:3])

    def test_a_modulated_signal_on_a_fixed_channel_is_not_a_drifting_carrier(self):
        import deep_search as ds
        rows, bins = 40, 2500
        L = residual(rows, bins, seed=41)
        rng = np.random.default_rng(4)
        for r in range(rows):                                            # FM voice: 12 kHz wide, level wandering per look
            carrier(L, [r], lambda _: 1200 + rng.uniform(-10, 10), 10 ** (rng.uniform(-9, -5) / 10), width=12.0)
        B = 10 * np.log10(L)
        r = ds.drift_search(B, 144.5e6 + np.arange(bins) * STEP, STEP, 28.6, 144.5e6 * 7.6e3 ** 2 / (299792458.0 * 300e3))
        self.assertEqual(r['found'], 0, r['candidates'][:3])

    def test_stack_limit(self):
        import deep_search as ds
        ex, snr = ds.stack_limit(dict(base_lin=1.0, spread_lin=0.01), 7.0)
        self.assertAlmostEqual(ex, 10 * np.log10(1.07), places=6)
        self.assertAlmostEqual(snr, 10 * np.log10(0.07), places=6)
        self.assertEqual(ds.stack_limit(dict(base_lin=0, spread_lin=0.01)), (None, None))


if __name__ == '__main__':
    unittest.main()
