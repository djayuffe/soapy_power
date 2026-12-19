"""GUI view of the runner queue: scheduling arguments, readable outcomes, pending requests, busy and cancel."""

import datetime
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import time

import pytest

from soapypower import gui

ROOT = Path(__file__).resolve().parents[1]
NOW = 1_800_000_000.0


def test_schedule_arguments_are_typed_and_bounded():
    start = datetime.datetime.fromtimestamp(NOW + 3600).strftime('%Y-%m-%dT%H:%M')
    args = gui.scan_arguments({'duration_s': 600, 'start_at': start, 'max_late_s': 1800}, now=NOW)
    at = int(args[args.index('--at') + 1][1:])
    assert abs(at - (NOW + 3600)) < 60 and args[args.index('--max-late') + 1] == '1800'
    args = gui.scan_arguments(
        {'duration_s': 600, 'start_in_s': 1800, 'repeat_count': 4, 'repeat_every_s': 3600}, now=NOW
    )
    assert args[args.index('--at') + 1] == '@{}'.format(int(NOW + 1800))
    assert args[args.index('--repeat') + 1 :][:3] == ['4', '--every', '3600']
    assert '--at' not in gui.scan_arguments({'duration_s': 600}, now=NOW)
    past = datetime.datetime.fromtimestamp(NOW - 7200).strftime('%Y-%m-%dT%H:%M')
    for bad in (
        {'start_at': past},
        {'start_at': '2026-02-30T10:00'},
        {'start_at': 'tomorrow'},
        {'start_at': start, 'start_in_s': 60},
        {'start_in_s': 40 * 86400},
        {'repeat_count': 3, 'repeat_every_s': 300},
        {'repeat_count': 3, 'repeat_every_s': 600, 'duration_s': 1800},
        {'repeat_count': 3},
        {'max_late_s': 600},
        {'repeat_count': True, 'repeat_every_s': 3600},
        {'unknown': 1},
    ):
        with pytest.raises(ValueError):
            gui.scan_arguments(dict({'duration_s': 600}, **bad), now=NOW)


@pytest.mark.parametrize(
    'job, outcome, text',
    [
        (
            {'state': 'finished', 'exit': 1, 'result': 'RESULT=no_b200_stack;USB=absent;HOLDERS=none;'},
            'failed',
            'not found on USB',
        ),
        (
            {'state': 'finished', 'exit': 1, 'result': 'RESULT=no_b200_stack;USB=2500:0021 B200mini;HOLDERS=123 gqrx;'},
            'failed',
            'could not open it',
        ),
        (
            {'state': 'finished', 'exit': 0, 'result': 'SESSION=/x/superscan-1;RESULT=superscan_exit_0;REPORT=0;'},
            'ok',
            'report ready',
        ),
        ({'state': 'finished', 'exit': 1, 'result': 'RESULT=low_disk;FREE_MB=500;'}, 'failed', '500 MB'),
        (
            {'state': 'finished', 'exit': -15, 'stop': 'timeout', 'timeout_s': 7200, 'result': ''},
            'failed',
            '7200 s time limit',
        ),
        (
            {'state': 'finished', 'exit': 0, 'stop': 'cancelled', 'result': 'SESSION=/x/s;'},
            'cancelled',
            'data and report kept',
        ),
        (
            {
                'state': 'finished',
                'exit': 0,
                'result': 'SESSION=/x/s;RESULT=superscan_stopped;BY=gui;AT=2026-11-30T13:49:31.912+00:00;KEPT_S=1365;REQ_S=1800;REPORT=0;',
            },
            'cancelled',
            'Aborted from the GUI at 13:49:31 UTC after 22.8 of 30 min; accepted data kept; report ready',
        ),
        (  # runs recorded before the fix: exit 130 is the supervisor's honoured stop, not a failure
            {'state': 'finished', 'exit': 130, 'result': 'SESSION=/x/s;RESULT=superscan_exit_130;REPORT=0;'},
            'cancelled',
            'Stopped on request; accepted data kept; report ready',
        ),
        (
            {'state': 'finished', 'exit': 2, 'result': 'SESSION=/x/s;RESULT=superscan_exit_2;REPORT=0;'},
            'failed',
            'Acquisition ended with exit 2',
        ),
        (
            {
                'state': 'finished',
                'exit': -13,
                'stop': 'cancelled',
                'result': 'SESSION=/x/s;RESULT=terminated;PHASE=report;',
            },
            'cancelled',
            'accepted data kept, report incomplete (use Generate report)',
        ),
        (
            {'state': 'finished', 'exit': 0, 'result': 'SESSION=/x/f;RESULT=done;GAIN_REQUESTED=60;GAIN_USED=48;'},
            'ok',
            'gain backed off from 60 to 48 dB after headroom rejections',
        ),
        (
            {
                'state': 'finished',
                'exit': 1,
                'result': 'SESSION=/x/f;RESULT=partial: features-on;GAIN_REQUESTED=60;GAIN_USED=20;',
            },
            'failed',
            'Incomplete (features-on failed); gain backed off from 60 to 20 dB',
        ),
        (
            {
                'state': 'finished',
                'exit': 2,
                'result': 'SESSION=/x/expert-1;RESULT=expert_failed;REASON=incomplete measurement: partial_deadline;',
            },
            'failed',
            'Workbench capture failed: incomplete measurement: partial_deadline (the time limit cut the last record; the records before it are kept',
        ),
        (
            {
                'state': 'finished',
                'exit': 2,
                'result': 'SESSION=/x/s;RESULT=superscan_gain_unqualified;'
                          'REASON=Measurement failed: telemetry policy rejected: native_chain_required;',
            },
            'failed',
            'native telemetry chain',
        ),
        (
            {'state': 'finished', 'exit': 0, 'result': 'SESSION=/x/expert-1;RESULT=expert_finished;'},
            'ok',
            'Workbench job finished',
        ),
        ({'state': 'expired', 'reason': 'started too late (90 s late, 60 s allowed)'}, 'expired', 'too late'),
        ({'state': 'interrupted', 'exit': None}, 'interrupted', 'Interrupted'),
        ({'state': 'rejected', 'reason': 'bad input'}, 'rejected', 'bad input'),
        ({'state': 'running'}, 'running', 'Running'),
    ],
)
def test_job_summaries_explain_outcomes(job, outcome, text):
    result, message = gui.job_summary(job)
    assert result == outcome and text in message


def write_request(path, **values):
    path.write_bytes(plistlib.dumps(dict({'mode': 'scan', 'scan_seconds': 1800, 'superscan': 1}, **values)))


def test_pending_requests_runner_heartbeat_and_busy(tmp_path):
    queue = tmp_path / 'queue'
    queue.mkdir()
    now = int(time.time())
    write_request(queue / 'later.json', not_before=now + 3600, queued_utc=now)
    write_request(
        queue / 'series-o2.json',
        not_before=now + 7200,
        series='series',
        occurrence=2,
        repeat_count=4,
        repeat_every_s=3600,
        queued_utc=now,
    )
    (queue / 'broken.json').write_text('not a plist', encoding='utf-8')
    control = gui.Control(ROOT, tmp_path, queue=lambda args: 'scan-1')
    pending = control.pending()
    assert [p['id'] for p in pending] == ['later', 'series-o2']
    assert not any(p['due'] for p in pending) and pending[1]['occurrence'] == 2
    assert pending[0]['kind'].startswith('Satellite scan')
    (tmp_path / 'runner.json').write_text(
        json.dumps(dict(version=2, pid=os.getpid(), state='waiting', tz='Europe/Oslo')), encoding='utf-8'
    )
    assert control.runner()['state'] == ('stopped' if os.name == 'nt' else 'waiting')  # no runner on Windows
    assert not control.busy()  # only scheduled requests: immediate scans may still start
    if os.name != 'nt':
        from soapypower.filelock import locked

        with locked(tmp_path / '.runner.lock'):  # the waiting runner holds its lock
            assert not control.busy()
            (tmp_path / 'runner.json').write_text(json.dumps(dict(version=2, pid=os.getpid(), state='running')), encoding='utf-8')
            assert control.busy()
    (tmp_path / 'runner.json').write_text(json.dumps(dict(version=2, pid=2**22 + 12345, state='waiting')), encoding='utf-8')
    assert control.runner()['state'] == 'stopped'  # heartbeat of a dead runner
    write_request(queue / 'now.json', queued_utc=now)
    assert control.busy()


def test_scheduled_requests_are_admitted_while_busy_and_cancel_is_validated(tmp_path):
    seen, cancelled = [], []
    control = gui.Control(ROOT, tmp_path, queue=lambda args: seen.append(args) or 'scan-1', cancel=cancelled.append)
    (tmp_path / 'queue').mkdir()
    write_request(tmp_path / 'queue/running-now.json')  # due: the runner is busy
    with pytest.raises(RuntimeError, match='start time'):
        control.enqueue(gui.scan_arguments({'duration_s': 600}))
    answer = control.enqueue(gui.scan_arguments({'duration_s': 600, 'start_in_s': 3600, 'max_late_s': 1800}))
    assert answer == {'job_id': 'scan-1', 'state': 'scheduled'} and '--at' in seen[-1]
    assert control.cancel('scan-1')['state'] == 'cancel_requested' and cancelled == ['scan-1']
    for bad in ('../x', 'a b', '', None, 'x' * 65):
        with pytest.raises(ValueError):
            control.cancel(bad)


def test_jobs_carry_kind_message_and_session(tmp_path):
    (tmp_path / 'status').mkdir()
    (tmp_path / 'queue/taken').mkdir(parents=True)
    (tmp_path / 'superscan-20261129-120000').mkdir()
    write_request(tmp_path / 'queue/taken/scan-x-1795950000000.json')
    (tmp_path / 'status/scan-x.json').write_text(
        json.dumps(
            dict(
                id='scan-x',
                state='finished',
                exit=0,
                result='SESSION={}/superscan-20261129-120000;RESULT=superscan_exit_0;REPORT=0;'.format(tmp_path),
            )
        ), encoding='utf-8'
    )
    job = gui.Control(ROOT, tmp_path, queue=lambda args: 'x').jobs()[0]
    assert job['outcome'] == 'ok' and job['session'] == 'superscan-20261129-120000'
    assert job['kind'].startswith('Satellite scan · 30.0 min')
    (tmp_path / 'queue/cancelled').mkdir()
    write_request(tmp_path / 'queue/cancelled/scan-y.json', hopscan=1, superscan=0)
    (tmp_path / 'status/scan-y.json').write_text(json.dumps(dict(id='scan-y', state='cancelled')), encoding='utf-8')
    jobs = {j['id']: j for j in gui.Control(ROOT, tmp_path, queue=lambda args: 'x').jobs()}
    assert jobs['scan-y']['kind'].startswith('140–150 MHz hop scan') and jobs['scan-y']['outcome'] == 'cancelled'


@pytest.mark.skipif(os.name == 'nt' or shutil.which('bash') is None, reason='queue.sh is a POSIX script')
def test_cancel_through_queue_script(tmp_path):
    (tmp_path / 'queue').mkdir()
    write_request(tmp_path / 'queue/scan-1.json')
    control = gui.Control(ROOT, tmp_path)
    assert 'cancelled scan-1' in control.cancel('scan-1')['detail']
    assert (tmp_path / 'queue/cancelled/scan-1.json').exists()
    assert json.loads((tmp_path / 'status/scan-1.json').read_text(encoding='utf-8'))['state'] == 'cancelled'
    with pytest.raises(ValueError, match='nothing pending'):
        control.cancel('scan-2')
    listing = subprocess.run(
        ['bash', str(ROOT / 'tools/macos_runner/queue.sh'), 'list'],
        env=dict(os.environ, SPR_SESSIONS=str(tmp_path)),
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert listing.returncode == 0 and 'scan-1 cancelled' in listing.stdout


def test_an_older_workbench_failure_is_explained_from_its_own_log(tmp_path):
    # expert-20261130-191152: the runner result said only 'expert failed'; the reason was in the job's log
    folder = tmp_path / 'expert-20261130-191152-9880b0d7'
    folder.mkdir()
    (folder / 'job.log').write_text(
        'usage: soapy_power ...\n   [--receiver-profile RECEIVER_PROFILE]\n'
        'soapy_power: error: Measurement failed: incomplete measurement: partial_deadline\n', encoding='utf-8'
    )
    (folder / 'job.json').write_text(json.dumps(dict(state='failed', exit=2)), encoding='utf-8')
    (tmp_path / 'status').mkdir()
    (tmp_path / 'status' / (folder.name + '.json')).write_text(
        json.dumps(
            dict(id=folder.name, state='finished', exit=2, result='SESSION={};RESULT=expert_failed;'.format(folder))
        ), encoding='utf-8'
    )
    job = gui.Control(ROOT, tmp_path, queue=lambda args: 'x').jobs()[0]
    assert job['outcome'] == 'failed' and job['session'] == folder.name
    assert job['message'].startswith(
        'Workbench capture failed: incomplete measurement: partial_deadline (the time limit'
    )
    from soapypower import gui_jobs

    assert gui_jobs.failure_reason(folder) == 'incomplete measurement: partial_deadline'
    (folder / 'job.log').write_text('x=1; y\nsoapy_power: error: Measurement failed: a=b; c\n', encoding='utf-8')
    assert gui_jobs.failure_reason(folder) == 'a:b, c'  # cannot break the runner's result fields
    assert gui_jobs.failure_reason(tmp_path / 'missing') is None


def test_dismissed_job_alerts_survive_a_reload():
    node = shutil.which('node')
    script = (ROOT / 'soapypower/web/app.js').read_text(encoding='utf-8')
    assert 'dismissed: loadDismissed()' in script and "localStorage.setItem('soapyDismissedJobs'" in script
    if node is None:
        pytest.skip('node is not installed')
    start = script.index('function loadDismissed()')
    body = script[start : script.index('\n}\n', start) + 3]
    probe = (
        'let store = {soapyDismissedJobs: JSON.stringify(["expert-1", 7, "scan-2"])};'
        'globalThis.localStorage = {getItem: k => store[k] ?? null};'
        + body
        + 'console.log(JSON.stringify([...loadDismissed()]));'
        'globalThis.localStorage = {getItem: () => { throw new Error("blocked"); }};'
        'console.log(JSON.stringify([...loadDismissed()]));'
    )
    out = subprocess.run([node, '-e', probe], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == ['["expert-1","scan-2"]', '[]']


def test_running_stop_is_shown_as_report_after_acknowledgement(tmp_path):
    from soapypower.gui_service import file_lock

    ident = 'scan-test'
    folder = tmp_path / 'superscan-20261202-225755'
    folder.mkdir()
    taken = tmp_path / 'queue/taken'
    taken.mkdir(parents=True)
    request = plistlib.dumps(dict(mode='scan', superscan=1))
    (taken / (ident + '-1.json')).write_bytes(request)
    (folder / 'request.plist').write_bytes(request)
    (tmp_path / 'active-session').write_text(str(folder), encoding='utf-8')
    (tmp_path / 'runner.json').write_text(json.dumps(dict(pid=os.getpid(), request=ident)), encoding='utf-8')
    (folder / 'captures.json').write_text(
        json.dumps(dict(status='cancelled', supports_stop_request=True, current_attempt=None, credited_seconds=1739)),
        encoding='utf-8',
    )
    (folder / 'stop-request.json').write_text('{}', encoding='utf-8')
    statuses = tmp_path / 'status'
    statuses.mkdir()
    (statuses / (ident + '.json')).write_text(
        json.dumps(dict(id=ident, state='running', pid=os.getpid())), encoding='utf-8'
    )
    c = gui.Control(ROOT, tmp_path, queue=lambda args: 'test')
    with file_lock(folder / '.analysis.lock'):
        job = c.jobs()[0]
    assert job['outcome'] == 'reporting' and job['session'] == folder.name
    assert job['stop_acknowledged'] and 'RX stopped' in job['message'] and 'partial report' in job['message']
    assert json.loads((statuses / (ident + '.json')).read_text(encoding='utf-8'))['state'] == 'running'  # no invented completion
    (folder / 'captures.json').write_text(
        json.dumps(dict(status='running', supports_stop_request=True)), encoding='utf-8'
    )
    assert c.jobs()[0]['outcome'] == 'stopping'
    (tmp_path / 'runner.json').write_text(json.dumps(dict(pid=os.getpid(), request='different-job')), encoding='utf-8')
    assert c.jobs()[0]['session'] is None


def test_phase_summaries_do_not_confuse_report_with_receiver_activity():
    for phase in ('reporting', 'finalizing', 'stopping', 'paused'):
        outcome, message = gui.job_summary(
            dict(state='running', phase=phase, stop_acknowledged=True, credited_seconds=120)
        )
        assert outcome == phase
    assert 'RX stopped' in gui.job_summary(dict(state='running', phase='reporting', stop_acknowledged=True))[1]


def test_receiver_failure_cleared_by_later_setup():
    def done(id, mode, result, code):
        return dict(id=id, mode=mode, state='finished', exit=code, result=result)

    jobs = [
        done('scan-3', 'scan', 'RESULT=gui_started', 0),
        done('setup-2', 'setup', 'RESULT=setup_ok;PY=/venv/bin/python', 0),
        done('scan-1', 'scan', 'RESULT=missing_packages:numpy simplesoapy', 1),
        done('scan-0', 'scan', 'RESULT=low_disk;FREE_MB=1', 1),
    ]
    for job in jobs:
        job['outcome'], job['message'] = gui.job_summary(job)
    gui.resolve_receiver_failures(jobs)
    assert jobs[2]['resolved_by'] == 'setup-2' and jobs[2]['message'].endswith('Resolved by setup-2.')
    assert 'resolved_by' not in jobs[3] and 'resolved_by' not in jobs[0]
    stale = [done('scan-5', 'scan', 'RESULT=missing_packages:numpy', 1), done('setup-4', 'setup', 'RESULT=setup_ok', 0)]
    for job in stale:
        job['outcome'], job['message'] = gui.job_summary(job)
    assert 'resolved_by' not in gui.resolve_receiver_failures(stale)[0]


def test_report_failure_resolved_only_by_later_same_session_success():
    def job(ident, session, result, code, start, end):
        item = dict(id=ident, state='finished', exit=code,
                    result='SESSION={};RESULT={}'.format(session, result),
                    started_utc=start, finished_utc=end)
        item['outcome'], item['message'] = gui.job_summary(item)
        return item
    old = job('failed', '/sessions/superscan-A', 'reanalyze_missing_analysis_dependencies', 1,
              '2026-12-19T17:20:02+00:00', '2026-12-19T17:20:03+00:00')
    ok = job('recovered', '/sessions/superscan-A', 'reanalyze_0', 0,
             '2026-12-19T17:20:45+00:00', '2026-12-19T17:31:08+00:00')
    other = job('other', '/sessions/superscan-B', 'reanalyze_1', 1,
                old['started_utc'], old['finished_utc'])
    newer = job('new-failure', '/sessions/superscan-A', 'reanalyze_1', 1,
                '2026-12-19T18:00:00+00:00', '2026-12-19T18:01:00+00:00')
    undated = job('undated', '/sessions/superscan-A', 'reanalyze_1', 1, '', '')
    rf = job('rf-failed', '/sessions/superscan-A', 'superscan_exit_1;REPORT=1', 1,
             old['started_utc'], old['finished_utc'])
    acquired = job('acquired', '/sessions/superscan-A', 'superscan_exit_0;REPORT=1', 1,
                   old['started_utc'], old['finished_utc'])
    gui.resolve_report_failures([old, other, newer, undated, rf, acquired, ok])
    assert acquired['resolved_by'] == 'recovered'
    assert old['resolved_by'] == 'recovered'
    assert old['exit'] == 1 and old['outcome'] == 'failed'
    assert all('resolved_by' not in item for item in (other, newer, undated, rf, ok))
