"""Scan planner: band presets, custom bands, range hop scans, cost estimates, request plumbing and the plan preview."""

import json
import os
from pathlib import Path
import plistlib
import random
import shutil
import subprocess
import sys
import threading
from types import SimpleNamespace
import urllib.error
import urllib.request
from unittest import mock

import pytest

from soapypower import bandplan, gui

ROOT = Path(__file__).resolve().parents[1]
POSIX = pytest.mark.skipif(os.name == 'nt' or shutil.which('bash') is None, reason='POSIX bash scripts')


def pointwise(f, centers, u, dc):
    return sum(dc <= abs(f - c) <= u for c in centers)


@pytest.mark.parametrize('name', sorted(bandplan.PRESETS))
@pytest.mark.parametrize('rate', bandplan.RATES)
def test_every_preset_covers_every_band_frequency_and_dither_gives_two_views(name, rate):
    plain = bandplan.build(name, rate)
    assert all(row['min_views'] >= 1 and row['uncovered_pct'] == 0 for row in bandplan.band_views(plain))
    dithered = bandplan.build(name, rate, 300)
    views = bandplan.band_views(dithered)
    assert all(row['min_views'] >= 2 and row['two_view_pct'] == pytest.approx(100) for row in views), views
    u, dc = dithered['usable_halfwidth_hz'], dithered['dc_exclude_hz']
    for band in dithered['bands'][:2]:  # the exact intervals agree with a pointwise count
        for f in [band['lo_hz'] + k * 997.0 for k in range(int((band['hi_hz'] - band['lo_hz']) / 997.0) + 1)][:4000]:
            assert pointwise(f, dithered['centers_hz'], u, dc) >= 2, (name, rate, f)


def test_view_profile_is_exact_for_random_plans():
    rng = random.Random(7)
    for _ in range(40):
        u, dc = 0.85e6, 0.1e6
        centers = sorted({round(rng.uniform(100e6, 104e6), -3) for _ in range(rng.randint(1, 9))})
        lo, hi = 100.5e6, 103.5e6
        for a, b, k in bandplan.view_profile(centers, lo, hi, u, dc):
            assert lo <= a < b <= hi
            assert pointwise((a + b) / 2, centers, u, dc) == k


def test_custom_band_text_is_validated_and_canonical():
    bands = bandplan.parse_spec('137-138, 435–438;1698')
    assert [(lo, hi) for _, lo, hi in bands] == [(137e6, 138e6), (435e6, 438e6), (1697.95e6, 1698.05e6)]
    assert bandplan.spec_text(bands) == '137-138,435-438,1697.95-1698.05'
    assert bandplan.spec_text(bandplan.parse_spec('137.0867-137.1133,5999.998999-6000')) == (
        '137.0867-137.1133,5999.998999-6000'
    )
    p = bandplan.build('custom', 2, 300, '137.1-137.2')
    assert p['preset'] == 'custom' and p['spec'] == '137.1-137.2' and p['minimum_lo_views'] == 2
    for bad in (
        '',
        '138-137',
        '50-60',
        '5990-6001',
        '137-137.0005',
        'abc',
        '1;2;3' * 200,
        '137-138-139',
        ','.join('{}-{}'.format(100 + i, 100.5 + i) for i in range(25)),
        '100-1200',
    ):
        with pytest.raises(ValueError):
            bandplan.build('custom', 2, 0, bad)
    with pytest.raises(ValueError):
        bandplan.build('sat', 2, 0, '137-138')
    wide = bandplan.summary(bandplan.build('custom', 2, 300, '70-1000'), 1800)  # thousands of hops: warned
    assert wide['estimate']['hops'] > 2000 and any('Raise the sample rate' in note for note in wide['notes'])
    with pytest.raises(ValueError):
        bandplan.build('sat', 3)
    # sub-kHz edges (GeoQFH pads downlinks by the Doppler shift): exact parsing, hops placed on the widened 1 kHz grid
    rng = random.Random(3)
    for i in range(300):
        lo = rng.uniform(70, 5900)
        spec = '{:.4f}-{:.4f}'.format(lo, lo + rng.choice((0.0013, 0.02, 0.3, 0.9, 2.5, 7.3)))
        rate, dither = rng.choice(bandplan.RATES), rng.choice((0, 150, 300))
        views = bandplan.band_views(bandplan.build('custom', rate, dither, spec))
        assert min(v['min_views'] for v in views) >= (2 if dither else 1), (spec, rate, dither)


def test_hopscan_plan_reproduces_the_soapy_power_planner():
    import importlib

    fake = SimpleNamespace(
        SoapyDevice=object,
        SoapySDR=SimpleNamespace(
            SOAPY_SDR_OVERFLOW=-4, SOAPY_SDR_END_ABRUPT=8, SOAPY_SDR_HAS_TIME=4, SOAPY_SDR_END_BURST=2
        ),
    )
    with mock.patch.dict(sys.modules, {'simplesoapy': fake}):
        SoapyPower = importlib.import_module('soapypower.power').SoapyPower
    for text, rate in (('140-150', 2), ('137.5-140', 4), ('88-108', 8), ('140-140.5', 2), ('2400-2483.5', 2)):
        p = bandplan.hopscan_plan(text, rate)
        engine = object.__new__(SoapyPower)
        engine.device = SimpleNamespace(sample_rate=rate * 1e6)
        lo, hi = bandplan.parse_range(text)
        expected = engine.freq_plan(lo, hi, p['bins'], 0.25, quiet=True)
        assert p['centers_hz'] == pytest.approx(expected, abs=1e-3), text
    assert bandplan.hopscan_plan('140-150')['raw_file'] == 'scan_140_150.jsonl.gz'
    assert bandplan.range_slug('137.5-140') == 'scan_137p5_140'
    for bad in ('69-80', '140-130', '140', '140-150.12345', '1-6001', '140-140.05'):
        with pytest.raises(ValueError):
            bandplan.hopscan_plan(bad)


def test_estimates_match_the_recorded_sessions():
    # 2 MS/s sat-full with 300 kHz dither, fixed gain, 1800 s: 2,740 records, 511 MB on this receiver
    s = bandplan.summary(bandplan.build('sat-full', 2, 300), 1800, 0.5, 60)
    e = s['estimate']
    assert e['hops'] == 44 and abs(e['records'] - 2740) < 30 and abs(e['data_bytes'] / 2**20 - 511) < 15
    assert e['sweep_s'] == pytest.approx(44 * 0.657, rel=1e-6) and e['calibration_s'] == 0
    auto = bandplan.estimate(bandplan.build('sat-full', 8, 300), 1800, 0.5, 'auto')
    assert auto['calibration_s'] > 0 and auto['pilot_s'] > 0 and auto['record_bytes'] > 4 * e['record_bytes'] * 0.99
    slow = bandplan.summary(bandplan.build('sat-s', 2, 300), 300, 0.5, 60)
    assert slow['estimate']['sweeps'] < 2 and any('only' in note for note in slow['notes'])
    hop = bandplan.estimate(bandplan.hopscan_plan('140-150'), 596)
    assert hop['hops'] == 7 and abs(hop['records'] - 993) < 10  # recorded hop scan: 993 records in 596 s


def test_satplan_cli_writes_custom_plans_and_reports_cost(tmp_path):
    tool = str(ROOT / 'tools/satplan.py')
    out = tmp_path / 'bands.json'
    done = subprocess.run(
        [sys.executable, tool, 'custom', str(out), '--bands', '137-138,435-438', '--rate', '4', '--dither', '300'],
        capture_output=True,
        text=True,
        check=True,
    )
    plan = json.loads(out.read_text(encoding='utf-8'))
    assert plan['spec'] == '137-138,435-438' and plan['bins'] == 16384
    assert len(done.stdout.strip().split(',')) == len(plan['centers_hz'])
    need = subprocess.run(
        [sys.executable, tool, '--need-mb', str(out), '1800', '--dwell', '1', '--gain', '60'],
        capture_output=True,
        text=True,
        check=True,
    )
    assert int(need.stdout) == int(bandplan.estimate(plan, 1800, 1, 60)['data_bytes'] / 1048576) + 1
    summary = json.loads(
        subprocess.run(
            [sys.executable, tool, '--summary', 'sat-wx', '--rate', '8'], capture_output=True, text=True, check=True
        ).stdout
    )
    assert summary['plan'] == 'sat-wx' and summary['estimate']['hops'] == len(summary['centers_hz'])
    bad = subprocess.run([sys.executable, tool, 'custom', str(out), '--bands', '20-30'], capture_output=True, text=True)
    assert bad.returncode == 2 and 'B200 tunes' in bad.stderr and 'Traceback' not in bad.stderr


def test_dialog_payloads_become_typed_queue_arguments():
    args = gui.scan_arguments(
        {
            'workflow': 'satellite',
            'plan': 'custom',
            'bands': '137.1 - 137.2, 1698',
            'duration_s': 7200,
            'gain': 'auto',
            'rate_msps': 2,
            'dither_khz': 150,
            'dwell_s': 1,
        }
    )
    assert args[args.index('--superscan-plan') + 1] == 'custom'
    assert args[args.index('--superscan-bands') + 1] == '137.1-137.2,1697.95-1698.05'
    assert args[args.index('--seconds') + 1] == '7200' and args[args.index('--dwell') + 1] == '1'
    assert args[args.index('--superscan-dither') + 1] == '150'
    preset = gui.scan_arguments({'workflow': 'satellite', 'plan': 'sat-all', 'duration_s': 600})
    assert '--superscan-bands' not in preset and '--dwell' not in preset
    hop = gui.scan_arguments(
        {
            'workflow': 'hopscan',
            'range_mhz': '137.5-140',
            'rate_msps': 4,
            'dwell_s': 0.25,
            'duration_s': 14400,
            'gain': 40,
        }
    )
    assert hop[hop.index('--hopscan-range') + 1] == '137.5-140' and hop[hop.index('--hopscan-rate') + 1] == '4'
    assert hop[hop.index('--dwell') + 1] == '0.25'
    default = gui.scan_arguments({'workflow': 'hopscan', 'duration_s': 600, 'gain': 40})
    assert '--hopscan-range' not in default and '--hopscan-rate' not in default
    for bad in (
        {'workflow': 'fullrange', 'duration_s': 7200},
        {'workflow': 'satellite', 'duration_s': 14401},
        {'workflow': 'satellite', 'plan': 'sat', 'bands': '137-138'},
        {'workflow': 'satellite', 'plan': 'custom', 'bands': '10-20'},
        {'workflow': 'satellite', 'range_mhz': '140-150'},
        {'workflow': 'fullrange', 'dwell_s': 1},
        {'workflow': 'hopscan', 'range_mhz': '40-50'},
        {'workflow': 'hopscan', 'dwell_s': 0.3},
        {'workflow': 'hopscan', 'gain': 76},
        {'workflow': 'satellite', 'plan': 'sat-everything'},
    ):
        with pytest.raises(ValueError):
            gui.scan_arguments(dict({'duration_s': 600}, **bad))


def test_job_descriptions_name_the_plan_range_and_disk_need():
    assert 'Weather satellites' in gui.request_kind({'superscan': 1, 'superscan_plan': 'sat-wx', 'scan_seconds': 600})
    assert 'Custom 137-138' in gui.request_kind(
        {'superscan': 1, 'superscan_plan': 'custom', 'superscan_bands': '137-138'}
    )
    assert gui.request_kind(
        {'hopscan': 1, 'hopscan_range': '88-108', 'hopscan_rate': '8', 'scan_seconds': 60}
    ).startswith('88–108 MHz hop scan · 1.0 min · 8 MS/s')
    _, text = gui.job_summary({'state': 'finished', 'exit': 1, 'result': 'RESULT=low_disk;FREE_MB=900;NEED_MB=4100;'})
    assert '900 MB' in text and '4100 MB' in text


def session(sessions, name, rate=2, records=1000, seconds=650.0, size_per_record=194690, dwell=None):
    folder = sessions / name
    folder.mkdir(parents=True)
    with (folder / 'capture-001.jsonl').open('wb') as raw:  # sparse: only the size matters
        raw.truncate(records * size_per_record)
    (folder / 'captures.json').write_text(
        json.dumps({'captures': [{'file': 'capture-001.jsonl', 'records': records, 'credited_seconds': seconds}]}),
        encoding='utf-8',
    )
    (folder / 'bands.json').write_text(
        json.dumps({'sample_rate_hz': rate * 1e6, 'bins': 4096 * rate, 'centers_hz': [1]}), encoding='utf-8'
    )
    request = dict(mode='scan', superscan=1)
    if dwell:
        request['dwell'] = dwell
    (folder / 'request.plist').write_bytes(plistlib.dumps(request))


def test_preview_uses_measured_timing_and_refuses_scans_the_disk_cannot_hold(tmp_path):
    control = gui.Control(ROOT, tmp_path, queue=lambda args: 'job-1')
    session(tmp_path, 'superscan-20261129-100000', records=1000, seconds=700.0)
    session(tmp_path, 'superscan-20261129-110000', records=1000, seconds=1200.0, dwell='1')
    calibration = control.calibration()
    assert calibration[2]['sessions'] == 2 and 0.19 < calibration[2]['overhead_s'] < 0.21
    assert calibration[2]['bytes_per_bin'] == pytest.approx(194690 / 8192, rel=1e-3)
    payload = {
        'workflow': 'satellite',
        'plan': 'sat-full',
        'duration_s': 1800,
        'gain': 60,
        'rate_msps': 2,
        'dither_khz': 300,
        'repeat_count': 3,
        'repeat_every_s': 3600,
    }
    plenty = SimpleNamespace(total=10**12, used=0, free=10**12)
    with mock.patch.object(gui.shutil, 'disk_usage', return_value=plenty):
        preview = control.scan_preview(payload)
    assert preview['supported'] and preview['calibration']['source'] == 'measured'
    assert preview['estimate']['hop_s'] == pytest.approx(0.5 + calibration[2]['overhead_s'])
    assert preview['disk']['series_bytes'] == pytest.approx(3 * preview['disk']['need_bytes'])
    assert not preview['disk']['blocked'] and preview['bands'][0]['two_view_pct'] == pytest.approx(100)
    short = SimpleNamespace(total=10**12, used=0, free=2 * 2**30)
    with mock.patch.object(gui.shutil, 'disk_usage', return_value=short):
        assert control.scan_preview(payload)['disk']['blocked']
        with pytest.raises(ValueError, match='Not enough disk space'):
            control.scan({k: v for k, v in payload.items() if not k.startswith('repeat')})
    other = control.scan_preview({'workflow': 'fullrange', 'duration_s': 600})
    assert other['supported'] is False
    hop = control.scan_preview({'workflow': 'hopscan', 'duration_s': 600, 'gain': 40, 'range_mhz': '430-440'})
    assert hop['calibration']['source'] == 'model' and hop['estimate']['hops'] == 7


def test_preview_route_over_http(tmp_path):
    control = gui.Control(ROOT, tmp_path, queue=lambda args: 'job-1')
    http = gui.Server(('127.0.0.1', 0), control)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    url = 'http://127.0.0.1:{}/api/scan-plan'.format(http.server_port)
    headers = {'Content-Type': 'application/json', 'X-CSRF-Token': control.token}
    try:
        body = json.dumps({'workflow': 'satellite', 'plan': 'sat-amateur', 'duration_s': 900, 'gain': 'auto'}).encode()
        answer = json.load(urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers), timeout=10))
        assert answer['plan'] == 'sat-amateur' and len(answer['bands']) == 3 and answer['estimate']['calibration_s'] > 0
        bad = json.dumps({'workflow': 'satellite', 'plan': 'custom', 'bands': '1-2'}).encode()
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(urllib.request.Request(url, data=bad, headers=headers), timeout=10)
        assert error.value.code == 400 and 'B200 tunes' in json.load(error.value)['error']
        assert not list((tmp_path / 'queue').glob('*.json'))
    finally:
        http.shutdown()
        http.server_close()
        thread.join()


def test_repeat_restores_the_new_settings(tmp_path):
    control = gui.Control(ROOT, tmp_path, queue=lambda args: 'job-1')
    folder = tmp_path / 'superscan-20261129-120000'
    folder.mkdir()
    (folder / 'request.plist').write_bytes(
        plistlib.dumps(
            dict(
                mode='scan',
                scan_seconds=7200,
                gain_db=20,
                antenna='RX2',
                input='antenna',
                superscan=1,
                superscan_gain='auto',
                superscan_rate='2',
                superscan_plan='custom',
                superscan_bands='137-138',
                superscan_dither='300',
                dwell='1',
            )
        )
    )
    payload = control.retry_settings(folder)
    assert payload['bands'] == '137-138' and payload['dwell_s'] == 1 and payload['duration_s'] == 7200
    hop = tmp_path / 'hopscan-20261129-120000'
    hop.mkdir()
    (hop / 'request.plist').write_bytes(
        plistlib.dumps(
            dict(
                mode='scan',
                scan_seconds=600,
                gain_db=40,
                antenna='RX2',
                input='antenna',
                hopscan=1,
                hopscan_range='88-108',
            )
        )
    )
    payload = control.retry_settings(hop)
    assert payload['range_mhz'] == '88-108' and payload['rate_msps'] == 2
    args = gui.scan_arguments(payload)
    assert args[args.index('--hopscan-range') + 1] == '88-108' and '--hopscan-rate' not in args


def test_live_detail_reads_the_hop_scan_raw_file(tmp_path):
    control = gui.Control(ROOT, tmp_path, queue=lambda args: 'job-1')
    folder = tmp_path / 'hopscan-20261129-130000'
    folder.mkdir()
    record = dict(
        power=[-120.0, -119.0, -121.0],
        step_hz=1000.0,
        first_bin_center_hz=99e6,
        unit='dB(input power/Hz)',
        time_start='2026-11-29T13:00:00+00:00',
        time_stop='2026-11-29T13:00:01+00:00',
        metadata=dict(tuned_center_hz=100e6, sample_rate_hz=2e6),
    )
    (folder / 'scan_88_108.jsonl').write_text(json.dumps(record) + '\n' + json.dumps(record) + '\n', encoding='utf-8')
    detail = control.detail(folder.name)
    assert detail['live'] is not None


@pytest.mark.skipif(os.name == 'nt', reason='runner.py is the macOS (POSIX) runner')
def test_runner_accepts_new_keys_and_refuses_inconsistent_requests():
    sys.path.insert(0, str(ROOT / 'tools/macos_runner'))
    import runner

    base = dict(mode='scan', scan_seconds=600)
    ok = runner.validate_request(
        dict(
            base, superscan=1, superscan_plan='custom', superscan_bands='137-138,435-438', dwell='2', scan_seconds=14400
        )
    )
    assert ok['superscan_bands'] == '137-138,435-438'
    assert runner.validate_request(dict(base, hopscan=1, hopscan_range='137.5-140', hopscan_rate='8'))['hopscan'] == 1
    for bad in (
        dict(base, superscan=1, superscan_plan='custom'),
        dict(base, superscan=1, superscan_bands='137-138'),
        dict(base, superscan=1, superscan_plan='custom', superscan_bands='137-138; rm -rf /'),
        dict(base, hopscan=1, hopscan_range='60-80'),
        dict(base, hopscan_rate='4'),
        dict(base, dwell='1'),
        dict(base, scan_seconds=7200),
        dict(base, superscan=1, scan_seconds=14401),
        dict(base, superscan=1, superscan_plan='sat-moon'),
        dict(base, hopscan=1, dwell='3'),
    ):
        with pytest.raises(ValueError):
            runner.validate_request(bad)


@POSIX
def test_queue_script_writes_the_new_keys(tmp_path):
    env = dict(os.environ, SPR_SESSIONS=str(tmp_path))
    queue = str(ROOT / 'tools/macos_runner/queue.sh')

    def run(*args):
        return subprocess.run(['bash', queue, 'scan', *args], env=env, capture_output=True, text=True, timeout=60)

    done = run(
        '--superscan',
        '1',
        '--superscan-plan',
        'custom',
        '--superscan-bands',
        '137-138,435-438',
        '--seconds',
        '7200',
        '--dwell',
        '1',
    )
    assert done.returncode == 0, done.stderr
    body = plistlib.loads((tmp_path / 'queue' / (done.stdout.strip() + '.json')).read_bytes())
    assert (body['superscan_bands'], body['dwell'], body['scan_seconds']) == ('137-138,435-438', '1', 7200)
    hop = run('--hopscan', '1', '--hopscan-range', '88-108', '--hopscan-rate', '4')
    body = plistlib.loads((tmp_path / 'queue' / (hop.stdout.strip() + '.json')).read_bytes())
    assert (body['hopscan_range'], body['hopscan_rate']) == ('88-108', '4')
    for bad in (
        ('--seconds', '7200'),
        ('--superscan', '1', '--superscan-plan', 'custom'),
        ('--superscan', '1', '--superscan-bands', '137-138'),
        ('--hopscan', '1', '--hopscan-range', '20-30'),
        ('--hopscan-rate', '4'),
        ('--dwell', '1'),
        ('--superscan', '1', '--dwell', '0.3'),
    ):
        assert run(*bad).returncode == 2, bad
    listing = subprocess.run(['bash', queue, 'list'], env=env, capture_output=True, text=True, timeout=60).stdout
    assert 'superscan custom 137-138,435-438 7200s' in listing and 'hopscan 88-108 MHz' in listing


@POSIX
def test_hop_scan_reanalysis_finds_a_ranged_raw_file(tmp_path):
    root = tmp_path / 'repo'
    sessions = root / 'sessions'
    venv = sessions / '.venv/bin'
    binpath = tmp_path / 'bin'
    for p in (venv, binpath, root / 'tools'):
        p.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(ROOT / 'tests'))
    from test_macos_runner import FAKE_PLUTIL

    plutil = binpath / 'plutil'
    plutil.write_text(FAKE_PLUTIL.format(python=sys.executable), encoding='utf-8')
    plutil.chmod(0o755)
    seen = tmp_path / 'seen.json'
    python = venv / 'python'
    python.write_text(
        '#!' + sys.executable + '\nimport json,os,sys\nif sys.argv[1]=="-c": sys.exit(0)\n'
        'open(os.environ["SEEN"],"w").write(json.dumps(sys.argv[1:]))\n',
        encoding='utf-8',
    )
    python.chmod(0o755)
    name = 'hopscan-20261129-140000'
    (sessions / name).mkdir()
    (sessions / name / 'scan_88_108.jsonl').write_text('{}\n', encoding='utf-8')
    request = tmp_path / 'request.plist'
    request.write_bytes(plistlib.dumps(dict(reanalyze=name)))
    env = dict(
        os.environ,
        PATH=str(binpath) + ':' + os.environ['PATH'],
        MODE='scan',
        INPUT='antenna',
        SPR_REPO=str(root),
        SPR_SESSIONS=str(sessions),
        REQUEST_FILE=str(request),
        SEEN=str(seen),
    )
    done = subprocess.run(
        ['bash', str(ROOT / 'tools/macos_runner/run_session.sh')], env=env, capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stdout + done.stderr
    argv = json.loads(seen.read_text(encoding='utf-8'))
    assert argv[0].endswith('analyze_hopscan.py') and argv[1] == str(sessions / name / 'scan_88_108.jsonl')


def test_scan_dialog_payload_preview_and_geoqfh_link_in_the_browser(tmp_path):
    node = shutil.which('node')
    if not node:
        pytest.skip('Node needed for browser logic tests')
    script = r'''
const vm=require('vm'),fs=require('fs'),assert=require('assert');
const src=fs.readFileSync(process.argv[2],'utf8');
const pick=name=>{const i=src.indexOf('function '+name+'(');assert(i>=0,name);let d=0,j=src.indexOf('{',i);for(;;j++){if(src[j]==='{')d++;else if(src[j]==='}'&&!--d)break;}return src.slice(i,j+1);};
const values={'range-lo':'137.50','range-hi':'140'};
const context={$:id=>({value:values[id]})};vm.createContext(context);
vm.runInContext(pick('rangeText'),context);
assert.equal(vm.runInContext('rangeText()',context),'137.5-140');
const geo=fs.readFileSync(process.argv[3],'utf8');
const gi=geo.indexOf('function passScanLink(');let d=0,j=geo.indexOf('{',gi);for(;;j++){if(geo[j]==='{')d++;else if(geo[j]==='}'&&!--d)break;}
const now=Date.now(),g={Date,Math,JSON,encodeURIComponent,Error,
  bandMatches:()=>[[137.1,137.1],[137.9125,137.9125]],App:{transmitters:new Map()},satFreq:()=>137.1,
  cleanName:s=>s,isoS:ms=>new Date(ms).toISOString(),fx:(x,n)=>x.toFixed(n)};
vm.createContext(g);vm.runInContext(geo.slice(gi,j+1),g);
const pass={id:'99001',name:'TEST',aos:now+3600e3,los:now+3600e3+600e3,maxEl:42,samples:[{dopp:3200},{dopp:-3300}]};
const link=vm.runInContext('passScanLink',g)(pass);
const plan=JSON.parse(decodeURIComponent(link.split('#scan=')[1]));
assert.equal(plan.workflow,'satellite');assert.equal(plan.plan,'custom');
assert.equal(plan.bands,'137.0867-137.1133,137.8992-137.9258');
assert.equal(plan.start_at_ms,pass.aos-120000);assert.equal(plan.duration_s,780);
assert.throws(()=>vm.runInContext('passScanLink',g)({...pass,los:now}),/ended/);
assert.throws(()=>vm.runInContext('passScanLink',g)(null),/Select a pass/);
const soon=JSON.parse(decodeURIComponent(vm.runInContext('passScanLink',g)({...pass,aos:now+30e3,los:now+630e3}).split('#scan=')[1]));
assert.equal(soon.start_at_ms,undefined);assert(soon.duration_s>=600&&soon.duration_s<=700);
assert.equal(plan.rate_msps,2);assert.equal(plan.dwell_s,0.5);
'''
    path = tmp_path / 'dialog.cjs'
    path.write_text(script, encoding='utf-8')
    subprocess.run(
        [node, str(path), str(ROOT / 'soapypower/web/app.js'), str(ROOT / 'soapypower/web/geoqfh/app.js')],
        check=True,
        timeout=90,
    )


@pytest.mark.parametrize('name', sorted(bandplan.FOCUSED_TARGETS))
def test_focused_modes_default_controls_guarded_edges_and_preview(name, tmp_path):
    payload = dict(workflow='satellite', plan=name, duration_s=600)
    args = gui.scan_arguments(payload)
    for flag, value in (
        ('--superscan-rate', '4'),
        ('--superscan-dither', '300'),
        ('--superscan-gain', 'auto'),
        ('--dwell', '0.25'),
    ):
        assert args[args.index(flag) + 1] == value
    p, dwell = gui.scan_plan(payload)
    assert dwell == 0.25 and p['bins'] == 16384 and p['minimum_lo_views'] == 2
    for guarded, target in zip(p['bands'], p['target_bands']):
        assert guarded['lo_hz'] == target['lo_hz'] - 25000
        assert guarded['hi_hz'] == target['hi_hz'] + 25000
    preview = gui.Control(ROOT, tmp_path, queue=lambda _: 'unused').scan_preview(payload)
    assert preview['estimate']['resolution_hz'] == pytest.approx(244.140625)
    assert preview['estimate']['calibration_s'] > 0 and preview['edge_guard_hz'] == 25000
    # User overrides remain explicit; faster modes must not reset them server-side.
    overridden = gui.scan_arguments(dict(payload, rate_msps=2, dwell_s=1, dither_khz=150, gain=40))
    assert overridden[overridden.index('--superscan-rate') + 1] == '2'
    assert overridden[overridden.index('--dwell') + 1] == '1'


@pytest.mark.parametrize('name', sorted(bandplan.FOCUSED_TARGETS))
def test_focused_cli_plan_summary(name):
    done = subprocess.run(
        [
            sys.executable,
            str(ROOT / 'tools/satplan.py'),
            '--summary',
            name,
            '--rate',
            '4',
            '--dither',
            '300',
            '--dwell',
            '0.25',
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    result = json.loads(done.stdout)
    assert result['plan'] == name and result['edge_guard_hz'] == 25000
    assert all(b['min_views'] >= 2 for b in result['bands'])
