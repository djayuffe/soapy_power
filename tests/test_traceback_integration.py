"""Traceback integration: measured traces from the session waterfalls, ranking summary, source register, console wiring."""

import json
from pathlib import Path
import re

import pytest

from soapypower import observed_traces as ot
from soapypower import satellite_traceback as st
from soapypower import traceback_sources as ts
from soapypower import waterfall_view as wv
from tests.test_gui_horizon import get, server  # noqa: F401

WEB = Path(__file__).resolve().parents[1] / 'soapypower' / 'web'
STEP = 0.000244140625


def page(tmp, tracks, rows=40, extra=None, name='sess-t', dt=6.842):
    folder = tmp / name
    (folder / 'analysis').mkdir(parents=True, exist_ok=True)
    meta = dict(
        title='VHF test', tag='t', start='2026-11-22 17:01:52 UTC', rows=rows, cols=8, f0=137.0, step=STEP, keep=8, nh=1,
        hopcol=[0] * 8, T=[[i * dt] for i in range(rows)], qlo=-2.0, qstep=0.025, qlin=240, qtop=0.4,
        luts={k: list(range(768)) for k in ('inferno', 'viridis', 'magma', 'gray')}, tracks=tracks, **(extra or {}))
    wv.write_viewer(folder / 'analysis/superscan_waterfall_vhf.html', meta, bytes(rows * 8))
    return folder


def track(n=12, kind='doppler', first=2):
    return dict(kind=kind, label=f'{kind} track', f=[137.0 + 0.0001 * i for i in range(n)], r=list(range(first, first + n)))


def test_traces_use_row_times_and_report_precision(tmp_path):
    folder = page(tmp_path, [track(), track(kind='predicted')], extra=dict(t_ref_unix=1795369312.25))
    out = ot.list_traces(folder)
    assert len(out['traces']) == 1 and out['skipped'] == 0           # predicted tracks are never observations
    t = out['traces'][0]
    assert t['samples'] == 12 and t['time_precision_s'] == 0.001 and len(t['source_sha256']) == 64
    assert t['points'][0][0] == pytest.approx(1795369312.25 + 2 * 6.842, abs=1e-3)
    assert t['points'][0][1] == pytest.approx(137.0e6, abs=1)
    assert all(b[0] > a[0] for a, b in zip(t['points'], t['points'][1:]))
    legacy = ot.list_traces(page(tmp_path, [track()], name='sess-old'))['traces'][0]
    assert legacy['time_precision_s'] == 1.0                           # whole-second start string only


def test_short_or_sparse_tracks_are_left_out_and_counted(tmp_path):
    out = ot.list_traces(page(tmp_path, [track(n=5), track(n=12, first=0)], dt=1.0))   # 5 points; 12 points spanning 11 s
    assert out['traces'] == [] and out['skipped'] == 2


def test_trace_is_accepted_by_the_traceback_validator(tmp_path):
    t = ot.list_traces(page(tmp_path, [track(n=20)]))['traces'][0]
    st.validate_trace(t['points'])


def test_ranking_is_descriptive_and_flags_inseparable_fits():
    cands = [dict(norad=1, eligible=True, rms_hz=2.0), dict(norad=2, eligible=True, rms_hz=2.2),
             dict(norad=3, eligible=True, rms_hz=9.0), dict(norad=4, eligible=False, reason='no capture-time eligible elements')]
    r = st.rank(cands, 2)
    assert r['best_norad'] == 1 and r['queried_rank'] == 2 and r['separation'] == 'not separable from the runner-up'
    assert cands[2]['rank'] == 3 and cands[2]['rms_ratio_to_best'] == pytest.approx(4.5)
    assert r['rejection_reasons'] == {'no capture-time eligible elements': 1}
    assert 'probab' not in json.dumps(r).replace('not identity probabilit', '')
    assert st.rank([dict(norad=1, eligible=True, rms_hz=1.0), dict(norad=2, eligible=True, rms_hz=3.0)], 1)['separation'] == 'clearly lower RMS'
    assert st.rank([], 1)['separation'] == 'no eligible orbit'


def test_source_register_names_inputs_without_licence_claims():
    reg = ts.register([dict(file='satdb/transmitters.json', sha256='ab' * 32, snapshot=dict(retrieved_utc='2026-11-20T10:00:00Z')),
                       dict(file='gcat/objects.json', sha256='cd' * 32, snapshot={}), dict(file='weird.json', sha256='ef' * 32)],
                      trace_origin='analysis/x.html#3', observed=dict(sha256='12' * 32, samples=40))
    files = {e['file']: e for e in reg['inputs']}
    assert files['satdb/transmitters.json']['provider'] == 'SatNOGS DB' and files['satdb/transmitters.json']['snapshot_utc'] == '2026-11-20T10:00:00Z'
    assert files['gcat/objects.json']['url'].startswith('https://') and files['weird.json']['provider'] == 'Local file'
    assert files['observed trace']['origin'] == 'analysis/x.html#3' and files['observed trace']['samples'] == 40
    assert {m['topic'] for m in reg['method']} >= {'Orbit propagation', 'Doppler model', 'Ranking'}
    assert 'licen' not in json.dumps(reg).lower()


def test_job_validation_accepts_a_bounded_trace_origin():
    from soapypower import traceback_jobs as tj
    src = Path(tj.__file__).read_text(encoding='utf-8')
    assert "'trace_origin'" in src and 'len(origin)>240' in src


def test_api_lists_session_traces_and_rejects_bad_names(server):  # noqa: F811
    control, url = server
    page(control.sessions, [track()], name='sess-api')
    data = json.loads(get(url + '/api/satellites/observed-traces?session=sess-api').read())
    assert data['session'] == 'sess-api' and len(data['traces']) == 1 and data['traces'][0]['label'] == 'doppler track'
    for bad in ('../x', '', 'missing'):
        with pytest.raises(Exception):
            get(url + '/api/satellites/observed-traces?session=' + bad)


def test_console_wiring_ids_exist():
    html = (WEB / 'index.html').read_text(encoding='utf-8')
    code = (WEB / 'traceback.js').read_text(encoding='utf-8')
    for ident in set(re.findall(r"\$\('([\w-]+)'\)", code)):
        assert f'id="{ident}"' in html, ident
    assert 'tracebackOpen(norad)' in (WEB / 'atlas-fx.js').read_text(encoding='utf-8')
    assert 'source_register' in (WEB / 'satellites.js').read_text(encoding='utf-8')


def test_tools_store_the_exact_time_origin():
    root = Path(__file__).resolve().parents[1] / 'tools'
    for name in ('analyze_superscan.py', 'hopscan_waterfall.py'):
        assert 't_ref_unix' in (root / name).read_text(encoding='utf-8')


def test_evidence_and_waterfall_entry_wiring():
    js = (WEB / 'traceback.js').read_text(encoding='utf-8')
    html = (WEB / 'index.html').read_text(encoding='utf-8')
    for needle in ('tracebackEvidence(job)', 'predicted_hz', 'Download residuals CSV', 'tracebackFromWaterfall'):
        assert needle in js
    assert 'id="traceback-evidence"' in html and 'id="waterfall-traceback"' in html
    assert 'tracebackFromWaterfall' in (WEB / 'waterfall.js').read_text(encoding='utf-8')


def test_automatic_preparation_and_autorun_wiring():
    js = (WEB / 'traceback.js').read_text(encoding='utf-8')
    assert 'async function tracebackAuto' in js and 'function tracebackAutoRun' in js and 'tracebackLongest' in js
    assert "tracebackAuto" in (WEB / 'console.js').read_text(encoding='utf-8')
