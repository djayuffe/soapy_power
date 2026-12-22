"""Accuracy of measured traces and of the diagnostics beside the Doppler ranking, and the report pages built on them."""

import json
from pathlib import Path
import re
import sys

import numpy as np
import pytest

from soapypower import observed_traces as ot
from soapypower import trace_analysis as ta
from soapypower import traceback_report as tr
from tests.test_traceback_integration import page, track

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
L1 = '1 69101U 26106E   26347.49389880  .00005136  00000-0  28911-3 0  9992'
L2 = '2 69101  97.4962  66.5325 0014422 272.5766  87.3814 15.13595751 32087'
QTH = dict(lat_deg=63.3, lon_deg=10.3, alt_m=50, min_elevation_deg=0)


def high_pass():
    import satdb as sd
    t = 1797163200 + np.arange(0, 86400, 10.)
    el = sd.topo(L1, L2, t, QTH)[0]
    return sd, float(t[int(np.argmax(el))])


def test_scatter_is_measured_without_a_model():
    rng = np.random.default_rng(2)
    t = np.sort(rng.uniform(0, 300, 400))
    f = 437e6 - 9e3 * np.tanh((t - 150) / 80) + rng.normal(0, 60, 400)
    assert ta.point_scatter(t, f) == pytest.approx(60, rel=.15)
    assert ta.point_scatter(t[:7], f[:7]) is None


def test_timing_offset_is_recovered_with_an_honest_uncertainty():
    sd, tca = high_pass()
    rng = np.random.default_rng(4)
    pulls = []
    for _ in range(25):
        dt = rng.uniform(-8, 8)
        t = np.sort(tca + rng.uniform(-90, 90, 40))
        f = 437e6 * (1 - sd.topo(L1, L2, t - dt, QTH)[3] / ta.C) + rng.normal(0, 60, 40)
        r = ta.timing(sd.topo, L1, L2, t, f, QTH, 60.0)
        assert r['constrained']
        pulls.append((r['offset_s'] - dt) / r['sigma_s'])
    assert .6 < np.std(pulls) < 1.5 and max(map(abs, pulls)) < 4       # sign and size both right


def test_straight_trace_does_not_claim_a_timing_offset():
    flat = lambda l1, l2, t, q: (None, None, None, np.full(len(t), 1000.0))  # noqa: E731
    t = np.arange(0, 60, 5.)
    r = ta.timing(flat, L1, L2, t, np.full(len(t), 437e6), QTH, 50.0)
    assert not r['constrained']


def test_first_place_share_separates_clear_from_tied():
    rng = np.random.default_rng(1)
    x = np.linspace(-1, 1, 40)
    truth, near, far = 1 + 1e-5 * x, 1 + 1.001e-5 * x, 1 + 2e-5 * x
    f = 437e6 * truth + rng.normal(0, 80, 40)
    assert ta.first_place_share([truth, far], f)[0] > .99
    tied = ta.first_place_share([truth, near], f)
    assert max(tied) < .99 and sum(tied) == pytest.approx(1)
    assert ta.first_place_share([truth], f) is None


def test_catalogue_carrier_takes_the_nearest_listed_downlink_of_that_object():
    rows = [dict(norad_cat_id=1, downlink_low=437e6), dict(norad_cat_id=1, downlink_low=145.9e6), dict(norad_cat_id=2, downlink_low=437.0005e6), dict(norad_cat_id=1, downlink_low=None)]
    got = ta.catalogue_carrier(rows, 1, 437.001e6)
    assert got['listed_hz'] == 437e6 and got['offset_hz'] == pytest.approx(1000) and got['offset_ppm'] == pytest.approx(1000 / 437, rel=1e-3)
    assert ta.catalogue_carrier(rows, 3, 437e6) is None


@pytest.mark.parametrize('ratio,share,level', [(5.0, 1.0, 'strong'), (1.05, .55, 'weak')])
def test_conclusion_never_claims_identity(ratio, share, level):
    best = dict(norad=1, name='SAT', eligible=True, rms_hz=60., rms_over_scatter=1.1, first_place_share=share, timing=dict(offset_s=.2, sigma_s=.3, constrained=True, rms_hz=59.),
                catalogue_carrier=dict(listed_hz=437e6, offset_hz=500., offset_ppm=1.1))
    c = ta.conclusion(dict(candidates=[best, dict(norad=2, eligible=True, rms_hz=60 * ratio)], ranking=dict(runner_up_norad=2, runner_up_ratio=ratio), measurement=dict(point_scatter_hz=55.)))
    assert c['level'] == level and not re.search(r'\bis NORAD|identified|confirmed|probab', c['headline'] + ' '.join(c['reasons']))
    assert ta.conclusion(dict(candidates=[], ranking=dict(rejection_reasons={'below': 2})))['level'] == 'none'


# ---- times

def test_page_traces_use_the_middle_of_the_dwell(tmp_path):
    ends = [[i * 6.842 + 2.0] for i in range(40)]
    folder = page(tmp_path, [track()], extra=dict(t_ref_unix=1795369312.25, Tend=ends))
    assert ot.list_traces(folder)['traces'][0]['points'][0][0] == pytest.approx(1795369312.25 + 2 * 6.842 + 1.0, abs=1e-3)
    exact = dict(track(), t=[100.5 + 4 * i for i in range(12)])
    folder = page(tmp_path, [exact], extra=dict(t_ref_unix=1795369312.25, Tend=ends), name='sess-exact')
    assert ot.list_traces(folder)['traces'][0]['points'][0][0] == pytest.approx(1795369412.75, abs=1e-3)


def test_report_evidence_is_preferred_over_the_drawn_track(tmp_path):
    """Published pages can place every point on one sweep; the evidence file keeps what was measured."""
    broken = dict(track(), r=[39] * 12)
    folder = page(tmp_path, [broken], extra=dict(t_ref_unix=1795369312.0))
    assert ot.list_traces(folder)['traces'] == []
    values = [[1795369400.123 + 5 * i, 137.0e6 + 100 * i + .25, 3.0] for i in range(12)]
    meta = dict(tracks=[dict(id='trace-1', o=0, n=12, kind='doppler', ref=137.0006e6)])
    (folder / 'analysis' / ot.SOURCE).write_text(json.dumps(dict(meta=meta, values=values)), encoding='utf-8')
    out = ot.list_traces(folder)
    t = out['traces'][0]
    assert len(out['traces']) == 1 and t['points'][0] == values[0][:2] and t['time_precision_s'] == .001 and t['label'] == 'doppler track' and t['page'].endswith('.html')
    assert ot.match(folder, t['id'], t['points'])['basis'] == 'report evidence'
    (folder / 'analysis' / ot.SOURCE).write_text('{broken', encoding='utf-8')
    assert ot.list_traces(folder)['traces'] == []


def test_tracks_keep_their_sweeps_when_the_last_sweep_is_incomplete():
    pytest.importorskip('matplotlib')
    pytest.importorskip('scipy')
    from analyze_superscan import _row_at
    times = np.array([0., 2., 4., 6., np.nan])
    assert [_row_at(times, x) for x in (0.1, 2.2, 5.9)] == [0, 1, 3]
    assert int(np.argmin(np.abs(times - 0.1))) == 4                    # what went wrong


# ---- pages

def test_traceback_page_escapes_and_leads_with_the_finding():
    bad = '<script>x</script>'
    c = dict(norad=1, name=bad, eligible=True, rms_hz=5., rms_ratio_to_best=1., element_check={}, fitted_carrier_hz=437e6, timing=None, catalogue_carrier=None)
    html = tr.page(dict(norad=1, catalog=dict(name=bad), doppler_comparison=dict(candidates=[c], ranking=dict(eligible=1, rejected=0), measurement={}, conclusion=dict(level='weak', headline=bad, reasons=[bad]))))
    assert bad not in html and html.index('class=finding') < html.index('Candidate orbits') < html.index('Full record')
    assert 'prefers-color-scheme:dark' in html and '@media print' in html


def test_scan_report_opens_with_what_was_received(tmp_path):
    import scan_index
    t = dict(kind='doppler', t_start_s=10., t_end_s=70., f_median_hz=437.5e6, shift_hz=-9000., rate_peak_hz_s=-80., max_level_db=6., n=20, id=dict(name='SAT <b>', norad=7, confidence='strong', rms_hz=12.))
    part = dict(first_unix=1.8e9, last_unix=1.8e9 + 100, report_dir='part-01', analysis=dict(persistent_lines=2, identification=dict(ids=[t['id']]), bands=[dict(name='UHF', tracks=[t, dict(t, kind='stable')], events=[])]))
    report = dict(parts=[part], records=5, spectral_bins=9, credited_scan_s=100., findings=['f'], limits=['l'])
    html = scan_index.page(report, tmp_path, '', '<section id=part-1></section>', '')
    assert '1 satellite matched a received signal: SAT &lt;b&gt;.' in html and html.count('Doppler pass</td>') == 1
    assert html.index('Signals found') < html.index('id=part-1') < html.index('id=health') and 'not a decoded identity' in html
    part['analysis'] = dict(bands=[], identification={})
    assert 'No signal that moves like a satellite was found.' in scan_index.page(report, tmp_path, '', '', '')


def test_scan_report_does_not_count_ambiguous_hits_as_matches(tmp_path):
    """A real session: 7 track matches, 28 guided hits (most fit several satellites) and 45 frequency-only coincidences."""
    import scan_index
    ids = [dict(norad=1, name='TRACKED', confidence='probable'), dict(norad=1, name='TRACKED', confidence='frequency-only'),
           dict(norad=2, name='HINT', confidence='guided (22 sweeps) ambiguous: A, B'), dict(norad=3, name='COINCIDENCE', confidence='frequency-only')]
    band = 'UHF 435-438 MHz (amateur satellite) + 25 kHz edge guards'
    event = dict(t_start_s=1., t_end_s=5., f_mhz=437.1, peak_db=5., sweeps=2, on_track=False, id=ids[2])
    folder = tmp_path / 'part-01'
    folder.mkdir()
    (folder / 'superscan_waterfall_uhf_435_438_mhz.html').write_text('', encoding='utf-8')
    part = dict(first_unix=1.8e9, last_unix=1.8e9 + 100, report_dir='part-01', analysis=dict(identification=dict(ids=ids), bands=[dict(name=band, tracks=[], events=[event])]))
    html = scan_index.page(dict(parts=[part], records=5, spectral_bins=9, credited_scan_s=100., findings=[], limits=[]), tmp_path, '', '', '')
    assert '1 satellite matched a received signal: TRACKED.' in html and 'hint at HINT; those are not matches' in html and 'COINCIDENCE' not in html
    assert 'HINT ?' in html and 'other satellites fit too' in html
    assert 'href="part-01/superscan_waterfall_uhf_435_438_mhz.html">UHF 435-438 MHz</a>' in html
