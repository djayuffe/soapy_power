"""Meta-analysis: the statistics on known truths, one full run on synthetic sessions, and the page and API around it."""
import json
import math
import re
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

np = pytest.importorskip('numpy')
pytest.importorskip('sgp4')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import satdb as sd  # noqa: E402

from soapypower import meta_analysis as ma  # noqa: E402
from soapypower import meta_report  # noqa: E402
from tests.test_gui_horizon import get, server  # noqa: E402,F401

QTH = dict(lat_deg=63.3, lon_deg=10.3, alt_m=50)
HEAD = 'OBJECT_NAME,OBJECT_ID,EPOCH,MEAN_MOTION,ECCENTRICITY,INCLINATION,RA_OF_ASC_NODE,ARG_OF_PERICENTER,MEAN_ANOMALY,EPHEMERIS_TYPE,CLASSIFICATION_TYPE,NORAD_CAT_ID,ELEMENT_SET_NO,REV_AT_EPOCH,BSTAR,MEAN_MOTION_DOT,MEAN_MOTION_DDOT\n'
START = 1797552000.0


def elements(count=12):
    rng = np.random.default_rng(3)
    rows = ''.join(f'SAT {i},2020-001{chr(65 + i)},2026-12-18T00:00:00.0,{15 + rng.uniform(-.3, .3):.6f},.0010000,{97 + rng.uniform(-1, 1):.4f},{rng.uniform(0, 360):.4f},{rng.uniform(0, 360):.4f},{rng.uniform(0, 360):.4f},0,U,{50001 + i},999,1,0,0,0\n' for i in range(count))
    return sd.parse_elements((HEAD + rows).encode())


def passes(row, minimum=20):
    t = START + np.arange(-40000, 40000, 20.0)
    el = sd.topo(row['l1'], row['l2'], t, QTH)[0]
    up = np.flatnonzero((el[1:-1] >= el[:-2]) & (el[1:-1] >= el[2:]) & (el[1:-1] > minimum)) + 1
    return t[up]


def trace(row, middle, ppm=1.0, noise=30.0, seed=0, seconds=120):
    t = middle + np.arange(-seconds / 2, seconds / 2, 5.0)
    f = 437.5e6 * (1 + ppm * 1e-6) * (1 - sd.topo(row['l1'], row['l2'], t, QTH)[3] / ma.C) + np.random.default_rng(seed).normal(0, noise, len(t))
    return dict(id=f'analysis/part-01/observatory-source.json#{seed}', label='x', kind='doppler', part='part-01', samples=len(t), span_s=float(t[-1] - t[0]), f_median_mhz=float(np.median(f)) / 1e6,
                t_start_unix=float(t[0]), points=np.c_[t, f].tolist())


def session(root, name, rows, traces):
    folder = root / name
    (folder / 'reference/satdb').mkdir(parents=True)
    (folder / 'analysis').mkdir()
    for path, value in {'qth.json': QTH, 'satdb/tle.json': rows, 'satdb/satellites.json': [dict(norad_cat_id=r['norad'], name=r['name'], status='alive') for r in rows],
                        'satdb/transmitters.json': [dict(norad_cat_id=r['norad'], downlink_low=437500000, alive=True, status='active') for r in rows]}.items():
        (folder / 'reference' / path).write_text(json.dumps(value))
    return dict(traces=traces, skipped=0)


def test_false_discovery_adjustment_is_monotone_and_matches_a_known_case():
    assert ma.benjamini_hochberg([.01, .04, .03, .5]) == pytest.approx([.04, .16 / 3, .16 / 3, .5])


def test_pooled_mean_covers_the_truth_and_one_value_claims_no_interval():
    rng, inside = np.random.default_rng(1), 0
    for _ in range(400):
        sigma = rng.uniform(.1, .6, 6)
        r = ma.pool(rng.normal(rng.normal(2, .5, 6), sigma), sigma)
        inside += r['low'] <= 2 <= r['high']
    assert .91 <= inside / 400 <= .985
    one = ma.pool([3.0], [.1])
    assert one['mean'] == 3.0 and one['low'] is None and ma.pool([], []) is None


def test_vectorised_geometry_agrees_with_the_reference_propagator():
    rows = elements(4)
    t = START + np.arange(0, 3000, 300.0)
    el, rate = ma.Orbits(rows, QTH, sd).look(t)
    for i, r in enumerate(rows):
        a = sd.topo(r['l1'], r['l2'], t, QTH)
        assert np.allclose(el[i], a[0], atol=1e-7) and np.allclose(rate[i], a[3], atol=1e-5)


def test_noise_and_flat_lines_are_not_matched():
    rows = elements()
    database = {r['norad']: dict(r, sat_status='alive', transmitters=[dict(f_hz=437.5e6)]) for r in rows}
    rng, found = np.random.default_rng(5), 0
    for i in range(12):
        x = trace(rows[0], START, seed=i)
        t = np.array(x['points'])[:, 0]
        slope = 0 if i % 2 else rng.uniform(-90, -10)
        x['points'] = np.c_[t, 437.5e6 + slope * (t - t[0]) + rng.normal(0, 40, len(t))].tolist()
        got = ma.study(x, database, QTH, sd, i)
        found += got['best'] is not None and got['p'] < .01
    assert found <= 1


def test_full_run_finds_the_right_satellites_pools_by_downlink_and_reuses_the_cache(tmp_path):
    rows = elements()
    usable = [r for r in rows if len(passes(r)) >= 2][:3]
    assert len(usable) == 3
    listing = {}
    for n in range(2):
        listing[f'superscan-2026121{8 + n}-000000'] = [trace(r, passes(r)[n], ppm=1 + i, seed=10 * n + i) for i, r in enumerate(usable)]
    made = {name: session(tmp_path, name, rows, traces) for name, traces in listing.items()}
    with mock.patch('soapypower.observed_traces.list_traces', side_effect=lambda folder: made[Path(folder).name]):
        result = ma.run(tmp_path)
        again = ma.run(tmp_path)
    assert {s['norad'] for s in result['satellites']} == {r['norad'] for r in usable}
    assert all(len(s['passes']) == 2 and s['sessions'] == 2 for s in result['satellites'])
    for i, r in enumerate(usable):
        line = next(x for x in result['lines'] if x['norad'] == r['norad'])
        assert line['offset']['mean'] == pytest.approx(1 + i, abs=.1)
    assert result['stability']['sd_ppm'] < .1 and result['clock']['mean'] == pytest.approx(2, abs=.1)
    state = json.loads((tmp_path / ma.STATE).read_text())
    assert state['state'] == 'finished' and state['reused'] == 2 and again['satellites'] == result['satellites']
    shown = ma.status(tmp_path)
    assert shown['available'] == 2 and shown['newer'] == 0 and shown['report'] == '/files/meta-analysis/analysis/index.html'
    text = (tmp_path / 'meta-analysis/analysis/meta-analysis.json').read_text() + (tmp_path / 'meta-analysis/analysis/index.html').read_text()
    assert str(tmp_path) not in text and 'lat_deg' not in text


def test_a_failed_run_keeps_the_earlier_result_and_says_so(tmp_path):
    folder = tmp_path / 'meta-analysis/analysis'
    folder.mkdir(parents=True)
    (folder / 'index.html').write_text('old')
    with pytest.raises(ValueError):
        ma.run(tmp_path)
    shown = ma.status(tmp_path)
    assert shown['state'] == 'failed' and shown['report'] and (folder / 'index.html').read_text() == 'old'


def test_traces_of_one_pass_count_once():
    row = lambda t: dict(session='a', t_start_unix=t)
    assert [len(x) for x in ma._passes([row(0), row(600), row(9000)])] == [2, 1]


def test_page_cannot_be_broken_out_of_by_a_name():
    result = dict(name='</script><script>alert(1)</script>')
    html = meta_report.page(result)
    assert 'alert(1)</script>' not in html and html.count('<script>') == 3


def test_viewer_draws_every_chart_from_a_result(tmp_path):
    if not shutil.which('node'):
        pytest.skip('needs node')
    viewer = (ROOT / 'soapypower/web/meta/viewer.js').read_text(encoding='utf-8')
    used = set(re.findall(r"\$\('([\w-]+)'\)", viewer))
    template = (ROOT / 'soapypower/web/meta/template.html').read_text(encoding='utf-8')
    assert all(f'id="{i}"' in template for i in used), used
    start = viewer.index('const ticks = ')
    code = viewer[start:viewer.index('\n', start)] + ';console.log(JSON.stringify([ticks(-7,16,9),ticks(0,1.4,5)]))'
    a, b = json.loads(subprocess.check_output(['node', '-e', code]))
    assert a[0] >= -7 and a[-1] <= 16 and 0 in a and len(a) <= 10 and b[0] == 0


def test_console_serves_the_view_and_takes_no_options(server):  # noqa: F811
    _, url = server
    assert get(url + '/meta.js').status == 200
    value = json.loads(get(url + '/api/meta').read())
    assert value['state'] == 'idle' and value['available'] == 0
    script = (ROOT / 'soapypower/web/meta.js').read_text(encoding='utf-8')
    assert "'allow-scripts allow-downloads'" in script and 'allow-same-origin' not in script
    assert 'event.source !== metaUI.frame.contentWindow' in script


def test_random_effects_interval_never_shrinks_to_nothing_for_identical_values():
    r = ma.pool([1.0, 1.0, 1.0], [.2, .2, .2])
    assert r['high'] - r['low'] > .1 and math.isclose(r['mean'], 1.0)
