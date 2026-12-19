"""tools/macos_runner: request validation and hand-off (POSIX shell; no launchd, no hardware)."""
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / 'tools' / 'macos_runner'
FAKE_PLUTIL = '''#!{python}
import plistlib, sys
args = sys.argv[1:]
try:
    data = plistlib.load(open(args[-1], 'rb'))
except Exception:
    sys.exit(1)
if args[0] == '-lint':
    sys.exit(0)
if args[0] == '-extract' and isinstance(data, dict) and args[1] in data:
    print(data[args[1]])
    sys.exit(0)
sys.exit(1)
'''
STUB_SESSION = '''#!/bin/bash
env | grep -E '^(MODE|SCAN_SECONDS|GAIN_DB|ANTENNA|INPUT|PROCEDURE|REQUEST_FILE)=' | sort > "$SPR_SESSIONS/seen-$MODE"
basename "$REQUEST_FILE" | sed 's/-[0-9]*[.]json$//' >> "$SPR_SESSIONS/order"
printf 'STAMP=x\\nLOG=%s/stub.log\\nRESULT=%s_ok\\n' "$SPR_SESSIONS" "$MODE" > "$SPR_SESSIONS/last-run.env"
'''


@unittest.skipIf(os.name == 'nt' or shutil.which('bash') is None, 'POSIX bash scripts')
class MacosRunnerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.bin, self.app, self.repo = root / 'bin', root / 'app', root / 'repo'
        self.sessions = self.repo / 'sessions'
        for d in (self.bin, self.app, self.repo / 'tools' / 'macos_runner', self.sessions / 'queue'):
            d.mkdir(parents=True)
        plutil = self.bin / 'plutil'
        plutil.write_text(FAKE_PLUTIL.format(python=sys.executable), encoding='utf-8')
        plutil.chmod(0o755)
        shutil.copy(RUNNER / 'runner.sh', self.app / 'runner.sh')
        shutil.copy(RUNNER / 'runner.py', self.repo / 'tools' / 'macos_runner' / 'runner.py')
        shutil.copy(RUNNER / 'queue.sh', self.repo / 'tools' / 'macos_runner' / 'queue.sh')
        stub = self.repo / 'tools' / 'macos_runner' / 'run_session.sh'
        stub.write_text(STUB_SESSION, encoding='utf-8')
        stub.chmod(0o755)
        self.env = dict(os.environ, PATH='{}:{}'.format(self.bin, os.environ.get('PATH', '/usr/bin:/bin')),
                        SPR_REPO=str(self.repo), SPR_SESSIONS=str(self.sessions), HOME=str(root))

    def run_script(self, *args, env=None):
        return subprocess.run(['bash'] + [str(a) for a in args], env=env or self.env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, universal_newlines=True, timeout=60)

    def queue(self, *args):
        return self.run_script(self.repo / 'tools' / 'macos_runner' / 'queue.sh', *args)

    def test_focused_satellite_requests_survive_shell_and_runner_validation(self):
        import runpy
        validate = runpy.run_path(str(RUNNER / 'runner.py'))['validate']
        for name in ('sat-137', 'sat-435', 'sat-137-435'):
            queued = self.queue('scan', '--seconds', '600', '--superscan', '1', '--superscan-plan', name,
                                '--superscan-rate', '4', '--superscan-dither', '300', '--superscan-gain', 'auto', '--dwell', '0.25')
            self.assertEqual(queued.returncode, 0, queued.stderr)
            body = plistlib.loads((self.sessions / 'queue' / (queued.stdout.strip() + '.json')).read_bytes())
            checked = validate(body)
            self.assertEqual(checked['superscan_plan'], name)
            self.assertEqual((checked['superscan_rate'], checked['superscan_gain'], checked['dwell']), ('4', 'auto', '0.25'))

    def test_scripts_parse(self):
        for script in sorted(RUNNER.glob('*.sh')):
            self.assertEqual(self.run_script('-n', script).returncode, 0, script.name)

    def test_queue_writes_a_typed_plist_and_refuses_bad_arguments(self):
        done = self.queue('scan', '--seconds', '45', '--gain', '12.5', '--antenna', 'TX/RX', '--input', 'terminated',
                          '--procedure', 'baseline')
        self.assertEqual(done.returncode, 0, done.stderr)
        request = self.sessions / 'queue' / (done.stdout.strip() + '.json')
        body = plistlib.loads(request.read_bytes())
        self.assertLessEqual(abs(body.pop('queued_utc') - time.time()), 5)
        self.assertEqual(body, {'mode': 'scan', 'scan_seconds': 45, 'gain_db': 12.5,
                                                                'antenna': 'TX/RX', 'input': 'terminated',
                                                                'procedure': 'baseline', 'device': 'b200',
                                                                'bladerf_job': 'dense-dc+survey'})
        blade = self.queue('scan', '--device', 'bladerf', '--bladerf-job', 'survey-anchor', '--seconds', '300')
        body = plistlib.loads((self.sessions / 'queue' / (blade.stdout.strip() + '.json')).read_bytes())
        self.assertEqual((body['device'], body['bladerf_job'], body['scan_seconds']), ('bladerf', 'survey-anchor', 300))
        full = self.queue('scan', '--procedure', 'fullrange', '--seconds', '300')
        body = plistlib.loads((self.sessions / 'queue' / (full.stdout.strip() + '.json')).read_bytes())
        self.assertEqual((body['procedure'], body['scan_seconds']), ('fullrange', 300))
        for bad in (('hot',), ('scan', '--seconds', '4'), ('scan', '--gain', '71'), ('scan', '--antenna', 'RX1'),
                    ('scan', '--input', 'dummy'), ('scan', '--procedure', 'nf'), ('scan', '--seconds'),
                    ('scan', '--wait', 'x'), ('scan', '--device', 'hackrf'), ('scan', '--bladerf-job', 'flash')):
            self.assertEqual(self.queue(*bad).returncode, 2, bad)
        self.assertEqual(len(list((self.sessions / 'queue').glob('*.json'))), 3)

    def test_runner_validates_requests_and_hands_over_only_checked_values(self):
        ok = self.queue('scan', '--gain', '12.5', '--input', 'terminated').stdout.strip()
        q = self.sessions / 'queue'

        def raw(name, body):
            (q / name).write_bytes(plistlib.dumps(body))
        raw('evil.json', {'mode': 'scan; rm -rf ~'})
        raw('badinput.json', {'mode': 'scan', 'input': 'antenna;reboot'})
        raw('badnumber.json', {'mode': 'scan', 'scan_seconds': '30 && x'})
        raw('badproc.json', {'mode': 'scan', 'procedure': 'suite;id'})
        (q / 'notplist.json').write_text('{"mode": "probe"}', encoding='utf-8')
        raw('bad id.json', {'mode': 'probe'})
        result = self.run_script(self.app / 'runner.sh')
        self.assertEqual(result.returncode, 0, result.stderr)
        status = lambda name: (self.sessions / 'status' / (name + '.json')).read_text(encoding='utf-8')
        self.assertIn('"state":"finished"', status(ok))
        self.assertIn('"exit":0', status(ok))
        for name, reason in (('evil', 'mode must be'), ('badinput', 'bad input'), ('badnumber', 'bad number'),
                             ('badproc', 'bad procedure'), ('notplist', 'invalid')):
            self.assertIn('rejected', status(name))
            self.assertIn(reason, status(name))
        self.assertEqual(len(list((self.sessions / 'status').glob('rejected-*.json'))), 1)
        seen = (self.sessions / 'seen-scan').read_text(encoding='utf-8')
        for line in ('MODE=scan', 'INPUT=terminated', 'GAIN_DB=12.5', 'SCAN_SECONDS=30', 'ANTENNA=RX2', 'PROCEDURE=suite'):
            self.assertIn(line + '\n', seen)
        self.assertIn('REQUEST_FILE={}'.format((self.sessions / 'queue' / 'taken').resolve()), seen)
        self.assertEqual(list(q.glob('*.json')), [])

    def heartbeat(self, version=2, tz='Europe/Oslo'):
        (self.sessions / 'runner.json').write_text(
            '{"version":%d,"pid":1,"state":"idle","tz":"%s","utc":"2026-11-29T10:00:00Z"}' % (version, tz), encoding='utf-8')

    def body(self, done):
        self.assertEqual(done.returncode, 0, done.stderr)
        return plistlib.loads((self.sessions / 'queue' / (done.stdout.strip().splitlines()[0] + '.json')).read_bytes())

    def test_queue_schedules_validates_times_and_needs_runner_v2(self):
        refused = self.queue('scan', '--in', '10m')
        self.assertEqual(refused.returncode, 2)
        self.assertIn('runner v2', refused.stderr)
        self.heartbeat(version=1)
        self.assertEqual(self.queue('scan', '--in', '10m').returncode, 2)
        self.heartbeat()
        now = int(time.time())
        self.assertEqual(self.body(self.queue('scan', '--at', '@%d' % (now + 600)))['not_before'], now + 600)
        target = time.gmtime(now + 5 * 86400)
        iso = time.strftime('%Y-%m-%dT%H:%M', target)
        self.assertEqual(self.body(self.queue('scan', '--at', iso + 'Z'))['not_before'],
                         int(__import__('calendar').timegm(time.strptime(iso, '%Y-%m-%dT%H:%M'))))
        self.assertEqual(self.body(self.queue('scan', '--at', iso + '+02:00'))['not_before'],
                         int(__import__('calendar').timegm(time.strptime(iso, '%Y-%m-%dT%H:%M'))) - 7200)
        later = self.body(self.queue('scan', '--in', '90m', '--max-late', '15m', '--timeout', '2h'))
        self.assertEqual((later['max_late_s'], later['timeout_s']), (900, 7200))
        self.assertAlmostEqual(later['not_before'], now + 5400, delta=5)
        done = self.queue('scan', '--superscan', '1', '--repeat', '3', '--every', '2h')
        series = self.body(done)
        ident = done.stdout.strip()
        self.assertEqual((series['series'], series['occurrence'], series['repeat_count'], series['repeat_every_s'],
                          series['max_late_s']), (ident, 1, 3, 7200, 7200))
        self.assertAlmostEqual(series['not_before'], now, delta=5)
        if (Path('/usr/share/zoneinfo') / 'Europe/Oslo').exists():   # HH:MM is the runner Mac's wall time
            from datetime import datetime
            from zoneinfo import ZoneInfo
            start = self.body(self.queue('scan', '--at', '03:17'))['not_before']
            local = datetime.fromtimestamp(start, ZoneInfo('Europe/Oslo'))
            self.assertEqual((local.hour, local.minute), (3, 17))
            self.assertTrue(now < start <= now + 86400 + 3600)
        for bad in (('--at', '@%d' % (now - 3600)), ('--at', '@%d' % (now + 40 * 86400)), ('--at', '2026-02-30T10:00'),
                    ('--at', '25:61'), ('--at', 'tomorrow'), ('--at', '@1', '--in', '5m'), ('--repeat', '1', '--every', '1h'),
                    ('--repeat', '3'), ('--every', '1h'), ('--repeat', '2', '--every', '30s'), ('--max-late', '5m'),
                    ('--in', 'soon'), ('--timeout', '30'), ('--timeout', '3d')):
            self.assertEqual(self.queue('scan', *bad).returncode, 2, bad)

    def test_list_and_cancel_pending_requests_and_series(self):
        self.heartbeat()
        one = self.queue('scan', '--in', '1h').stdout.strip()
        two = self.queue('scan', '--superscan', '1', '--in', '2h', '--repeat', '4', '--every', '1h').stdout.strip()
        three = self.queue('probe').stdout.strip()
        listing = self.queue('list')
        self.assertEqual(listing.returncode, 0, listing.stderr)
        for text in ('runner: v2', 'PENDING', one, two, three, 'superscan', '[series ' + two + ' 1/4]', 'next'):
            self.assertIn(text, listing.stdout)
        done = self.queue('cancel', one)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((self.sessions / 'queue' / 'cancelled' / (one + '.json')).exists())
        self.assertFalse((self.sessions / 'queue' / (one + '.json')).exists())
        self.assertIn('"state":"cancelled"', (self.sessions / 'status' / (one + '.json')).read_text(encoding='utf-8'))
        self.assertTrue((self.sessions / 'queue' / 'cancel' / one).exists())   # also stops it if it already runs
        self.assertEqual(self.queue('cancel', two).returncode, 0)                # series id: every pending occurrence
        self.assertFalse((self.sessions / 'queue' / (two + '.json')).exists())
        self.assertEqual(self.queue('cancel', 'nothing-here').returncode, 1)
        self.assertEqual(self.queue('cancel', 'bad id').returncode, 2)
        self.assertEqual(self.queue('cancel', 'all').returncode, 0)
        self.assertEqual(list((self.sessions / 'queue').glob('*.json')), [])
        self.assertIn('(none)', self.queue('list').stdout)

    def test_runner_orders_by_queue_time_and_waits_for_scheduled_requests(self):
        q = self.sessions / 'queue'
        now = int(time.time())
        for name, body in (('scan-a', {'mode': 'scan', 'queued_utc': now - 100}),
                           ('probe-b', {'mode': 'probe', 'queued_utc': now - 300}),
                           ('scan-c', {'mode': 'scan', 'queued_utc': now - 200}),
                           ('scan-d', {'mode': 'scan', 'queued_utc': now - 400, 'not_before': now + 2})):
            (q / (name + '.json')).write_bytes(plistlib.dumps(body))
        env = dict(self.env, SPR_RUNNER_POLL='0.2')
        result = self.run_script(self.app / 'runner.sh', env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.sessions / 'order').read_text(encoding='utf-8').split(), ['probe-b', 'scan-c', 'scan-a', 'scan-d'])
        self.assertGreaterEqual(time.time(), now + 2)              # scan-d was held until its start time
        status = __import__('json').loads((self.sessions / 'status' / 'scan-d.json').read_text(encoding='utf-8'))
        self.assertEqual((status['state'], status['exit']), ('finished', 0))
        self.assertLessEqual(status['late_s'], 2)
        beat = __import__('json').loads((self.sessions / 'runner.json').read_text(encoding='utf-8'))
        self.assertEqual((beat['version'], beat['state']), (2, 'idle'))

    def test_runner_repeats_skips_missed_slots_expires_and_honors_cancel_markers(self):
        import json
        q = self.sessions / 'queue'
        now = int(time.time())
        (q / 'S.json').write_bytes(plistlib.dumps({
            'mode': 'scan', 'not_before': now - 300, 'max_late_s': 60, 'series': 'S', 'occurrence': 1,
            'repeat_count': 10, 'repeat_every_s': 120}))
        env = dict(self.env, SPR_RUNNER_WAIT_MAX='0')
        self.assertEqual(self.run_script(self.app / 'runner.sh', env=env).returncode, 0)
        status = json.loads((self.sessions / 'status' / 'S.json').read_text(encoding='utf-8'))
        self.assertEqual(status['state'], 'expired')
        self.assertIn('late', status['reason'])
        nxt = plistlib.loads((q / 'S-o4.json').read_bytes())     # slots 2 and 3 are in the past: skipped, counted
        self.assertEqual((nxt['occurrence'], nxt['not_before'], nxt['series']), (4, now - 300 + 360, 'S'))
        self.assertFalse((self.sessions / 'order').exists())
        nxt['not_before'] = now - 1                               # due now; the series was cancelled meanwhile
        (q / 'S-o4.json').write_bytes(plistlib.dumps(nxt))
        (q / 'cancel').mkdir(exist_ok=True)
        (q / 'cancel' / 'S').write_text('', encoding='utf-8')
        self.assertEqual(self.run_script(self.app / 'runner.sh', env=env).returncode, 0)
        self.assertEqual(json.loads((self.sessions / 'status' / 'S-o4.json').read_text(encoding='utf-8'))['state'], 'cancelled')
        self.assertEqual(list(q.glob('*.json')), [])
        self.assertFalse((self.sessions / 'order').exists())
        (q / 'R.json').write_bytes(plistlib.dumps({
            'mode': 'scan', 'not_before': now - 5, 'series': 'R', 'occurrence': 1, 'repeat_count': 2,
            'repeat_every_s': 3600, 'max_late_s': 3600}))
        self.assertEqual(self.run_script(self.app / 'runner.sh', env=env).returncode, 0)
        self.assertEqual(json.loads((self.sessions / 'status' / 'R.json').read_text(encoding='utf-8'))['state'], 'finished')
        last = plistlib.loads((q / 'R-o2.json').read_bytes())
        self.assertEqual((last['occurrence'], last['not_before']), (2, now - 5 + 3600))
        last['not_before'] = now - 1
        (q / 'R-o2.json').write_bytes(plistlib.dumps(last))
        self.assertEqual(self.run_script(self.app / 'runner.sh', env=env).returncode, 0)
        self.assertEqual(list(q.glob('*.json')), [])               # occurrence 2 of 2: the series is complete
        self.assertEqual((self.sessions / 'order').read_text(encoding='utf-8').split(), ['R', 'R-o2'])

    def test_runner_rejects_malformed_schedules(self):
        import json
        q = self.sessions / 'queue'
        for name, extra in (('neg', {'not_before': -1}), ('text', {'not_before': 'soon'}),
                            ('every', {'series': 'every', 'repeat_count': 3, 'repeat_every_s': 10}),
                            ('partial', {'repeat_count': 3}), ('series', {'series': 'a b', 'repeat_count': 2,
                                                                          'repeat_every_s': 60}),
                            ('timeout', {'timeout_s': 0})):
            (q / (name + '.json')).write_bytes(plistlib.dumps(dict({'mode': 'scan'}, **extra)))
        self.assertEqual(self.run_script(self.app / 'runner.sh').returncode, 0)
        for name in ('neg', 'text', 'every', 'partial', 'series', 'timeout'):
            self.assertEqual(json.loads((self.sessions / 'status' / (name + '.json')).read_text(encoding='utf-8'))['state'], 'rejected', name)
        self.assertFalse((self.sessions / 'order').exists())

    def test_session_script_rejects_an_undeclared_input_before_touching_hardware(self):
        session = RUNNER / 'run_session.sh'
        env = dict(self.env, MODE='probe', INPUT='open-circuit')
        result = self.run_script(session, env=env)
        self.assertEqual(result.returncode, 2)
        self.assertIn('INPUT', result.stdout)
        request = self.sessions / 'r.json'
        request.write_bytes(plistlib.dumps({'mode': 'probe', 'input': 'dummy'}))
        env = dict(self.env, MODE='probe', REQUEST_FILE=str(request))
        env.pop('INPUT', None)
        self.assertEqual(self.run_script(session, env=env).returncode, 2)
        bad = dict(self.env, MODE='probe', INPUT='terminated', PROCEDURE='noise-figure')
        result = self.run_script(session, env=bad)
        self.assertEqual(result.returncode, 2)
        self.assertIn('PROCEDURE', result.stdout)


if __name__ == '__main__':
    unittest.main()


@unittest.skipIf(os.name == 'nt' or shutil.which('bash') is None, 'POSIX bash scripts')
def test_auto_reanalysis_dispatches_before_sdr_discovery(tmp_path):
    import json
    root=tmp_path/'repo';sessions=root/'sessions';venv=sessions/'.venv-test_python/bin';binpath=tmp_path/'bin'
    for p in (venv,binpath,root/'tools'):p.mkdir(parents=True,exist_ok=True)
    plutil=binpath/'plutil';plutil.write_text(FAKE_PLUTIL.format(python=sys.executable), encoding='utf-8');plutil.chmod(0o755)
    python=venv/'python';python.write_text('#!'+sys.executable+'\n'+'''import os,sys,json
from pathlib import Path
if sys.argv[1]=='-c':
 assert 'SoapySDR' not in sys.argv[2], 'reanalysis attempted SDR discovery'
 sys.exit(0)
assert sys.argv[1].endswith('analyze_scan_set.py'),sys.argv
Path(os.environ['REANALYSIS_SEEN']).write_text(json.dumps(sys.argv[1:]))
''', encoding='utf-8');python.chmod(0o755)
    (root/'tools/analyze_scan_set.py').write_text('# simulated report entrypoint\n', encoding='utf-8')
    name='superscan-20261123-093131';session=sessions/name;session.mkdir();capture=session/'captures.json';capture.write_text('{"captures":[]}', encoding='utf-8')
    request=tmp_path/'request.plist';request.write_bytes(plistlib.dumps(dict(reanalyze=name)))
    seen=tmp_path/'seen.json';env=dict(os.environ,PATH=str(binpath)+':'+os.environ['PATH'],MODE='scan',INPUT='antenna',SPR_REPO=str(root),SPR_SESSIONS=str(sessions),REQUEST_FILE=str(request),REANALYSIS_SEEN=str(seen))
    done=subprocess.run(['bash',str(RUNNER/'run_session.sh')],env=env,capture_output=True,text=True,timeout=30)
    assert done.returncode==0,done.stdout+done.stderr
    assert json.loads(seen.read_text(encoding='utf-8'))[1:]==[str(session/'analysis'),str(session)]
    assert 'device:' not in done.stdout and 'SoapySDR' not in done.stdout
    assert 'RESULT=reanalyze_0' in (sessions/'last-run.env').read_text(encoding='utf-8')
    assert capture.read_text(encoding='utf-8')=='{"captures":[]}'


@unittest.skipIf(os.name == 'nt' or shutil.which('bash') is None, 'POSIX bash scripts')
def test_runner_signal_during_the_report_is_recorded_not_lost_to_sigpipe(tmp_path):
    # The runner TERMs the whole process group. bash then reports the killed report process on stderr; the logger
    # must still be alive for that, or bash dies of SIGPIPE (exit -13) before it records the result.
    import signal, time
    root=tmp_path/'repo';sessions=root/'sessions';venv=sessions/'.venv/bin';binpath=tmp_path/'bin'
    for p in (venv,binpath,root/'tools'):p.mkdir(parents=True,exist_ok=True)
    plutil=binpath/'plutil';plutil.write_text(FAKE_PLUTIL.format(python=sys.executable), encoding='utf-8');plutil.chmod(0o755)
    started=tmp_path/'started'
    python=venv/'python';python.write_text('#!'+sys.executable+'\n'+'''import os,sys,time
from pathlib import Path
if sys.argv[1]=='-c':
 sys.exit(0)
Path(os.environ['REPORT_STARTED']).write_text('1')
time.sleep(60)
''', encoding='utf-8');python.chmod(0o755)
    (root/'tools/analyze_scan_set.py').write_text('# simulated long report\n', encoding='utf-8')
    name='superscan-20261130-151050';session=sessions/name;session.mkdir();(session/'captures.json').write_text('{"captures":[]}', encoding='utf-8')
    request=tmp_path/'request.plist';request.write_bytes(plistlib.dumps(dict(reanalyze=name)))
    env=dict(os.environ,PATH=str(binpath)+':'+os.environ['PATH'],MODE='scan',INPUT='antenna',SPR_REPO=str(root),SPR_SESSIONS=str(sessions),
             REQUEST_FILE=str(request),REPORT_STARTED=str(started))
    proc=subprocess.Popen(['bash',str(RUNNER/'run_session.sh')],env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,start_new_session=True)
    end=time.monotonic()+20
    while not started.exists() and time.monotonic()<end:time.sleep(.05)
    assert started.exists()
    os.killpg(proc.pid,signal.SIGTERM)
    out,_=proc.communicate(timeout=30)
    assert proc.returncode==143,(proc.returncode,out)
    result=(sessions/'last-run.env').read_text(encoding='utf-8')
    assert 'SESSION='+str(session) in result and 'RESULT=terminated;PHASE=report' in result
    assert b'== stopped by a signal during report' in out              # the logger outlived the group signal


@unittest.skipIf(os.name == 'nt' or shutil.which('bash') is None, 'POSIX bash scripts')
def test_satdb_refresh_needs_no_receiver(tmp_path):
    import json
    root = tmp_path / 'repo'; sessions = tmp_path / 'sessions'; venv = sessions / '.venv/bin'; binpath = tmp_path / 'bin'
    for p in (venv, binpath, root / 'tools'):
        p.mkdir(parents=True, exist_ok=True)
    plutil = binpath / 'plutil'; plutil.write_text(FAKE_PLUTIL.format(python=sys.executable), encoding='utf-8'); plutil.chmod(0o755)
    (venv / 'python').write_text('#!/bin/sh\nexec "%s" "$@"\n' % sys.executable, encoding='utf-8'); (venv / 'python').chmod(0o755)
    (root / 'tools/satdb.py').write_text(
        'import json,sys\nfrom pathlib import Path\nd=Path(sys.argv[2]);d.mkdir(parents=True,exist_ok=True)\n'
        '(d/"meta.json").write_text(json.dumps({"tle_count": 7}))\n', encoding='utf-8')
    request = tmp_path / 'request.plist'; request.write_bytes(plistlib.dumps(dict(mode='scan', satdb_refresh=1)))
    env = dict(os.environ, PATH=str(binpath) + ':' + os.environ['PATH'], MODE='scan', SPR_REPO=str(root),
               SPR_SESSIONS=str(sessions), REQUEST_FILE=str(request))
    done = subprocess.run(['bash', str(RUNNER / 'run_session.sh')], env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr
    assert 'RESULT=satdb_refresh_0' in (sessions / 'last-run.env').read_text(encoding='utf-8')
    assert 'SoapySDR' not in done.stdout and 'usb:' not in done.stdout and 'device:' not in done.stdout
    assert json.loads((sessions / 'satdb/meta.json').read_text(encoding='utf-8'))['tle_count'] == 7
    assert (sessions / 'catalog/meta.json').exists()                  # the locator's wide catalogue is refreshed too
    assert 'catalogue refresh exit=0' in done.stdout


@unittest.skipIf(os.name == 'nt' or shutil.which('bash') is None or shutil.which('curl') is None, 'POSIX bash scripts + curl')
def test_gui_request_starts_detached_workspace_and_stops_it(tmp_path):
    import json, socket, time, urllib.request
    sessions=tmp_path/'sessions';venv=sessions/'.venv/bin';binpath=tmp_path/'bin'
    for p in (venv,binpath):p.mkdir(parents=True)
    plutil=binpath/'plutil';plutil.write_text(FAKE_PLUTIL.format(python=sys.executable), encoding='utf-8');plutil.chmod(0o755)
    (venv/'python').write_text('#!/bin/sh\nexec "%s" "$@"\n' % sys.executable, encoding='utf-8');(venv/'python').chmod(0o755)
    with socket.socket() as s:
        s.bind(('127.0.0.1',0));port=s.getsockname()[1]
    def run(action):
        request=tmp_path/(action+'.plist');request.write_bytes(plistlib.dumps(dict(mode='scan',gui=action,gui_port=str(port))))
        env=dict(os.environ,PATH=str(binpath)+':'+os.environ['PATH'],MODE='scan',SPR_REPO=str(ROOT),SPR_SESSIONS=str(sessions),REQUEST_FILE=str(request))
        done=subprocess.run(['bash',str(RUNNER/'run_session.sh')],env=env,capture_output=True,text=True,timeout=60)
        return done,(sessions/'last-run.env').read_text(encoding='utf-8')
    try:
        done,result=run('start')
        assert done.returncode==0,done.stdout+done.stderr
        assert 'RESULT=gui_started' in result and 'URL=http://127.0.0.1:%d' % port in result
        assert 'SoapySDR' not in done.stdout and 'device:' not in done.stdout
        pid=int((sessions/'gui.pid').read_text(encoding='utf-8'))
        with urllib.request.urlopen('http://127.0.0.1:%d/api/state' % port,timeout=5) as r:
            assert 'sessions' in json.load(r)            # the server outlived the runner job
        done,result=run('start')
        assert done.returncode==0 and 'RESULT=gui_running' in result   # no second server
        done,result=run('stop')
        assert done.returncode==0 and 'RESULT=gui_stopped' in result and not (sessions/'gui.pid').exists()
        for _ in range(50):
            try:os.kill(pid,0)
            except OSError:break
            time.sleep(.1)
        else:raise AssertionError('gui process still running after stop')
    finally:
        if (sessions/'gui.pid').exists():
            try:os.kill(int((sessions/'gui.pid').read_text(encoding='utf-8')),15)
            except OSError:pass
