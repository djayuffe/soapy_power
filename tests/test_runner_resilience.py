"""Runner crash/lock regressions with shell stubs; no RF hardware or launchd."""

import json
import os
from pathlib import Path
import plistlib
import signal
import subprocess
import sys
import time
import pytest

pytestmark = pytest.mark.skipif(os.name == 'nt', reason='POSIX runner locks and process groups')
ROOT = Path(__file__).resolve().parents[1]


def wait(predicate):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(0.025)
    raise AssertionError('runner state did not arrive')


def status(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


@pytest.fixture
def setup_runner(tmp_path):
    repo = tmp_path / 'repo'
    sessions = tmp_path / 'sessions'
    queue = sessions / 'queue'
    queue.mkdir(parents=True)
    scripts = repo / 'tools/macos_runner'
    scripts.mkdir(parents=True)
    stub = scripts / 'run_session.sh'
    stub.write_text('''#!/bin/bash
printf '%s\\n' "$$" > "$SPR_SESSIONS/child.pid"
printf 'run\\n' >> "$SPR_SESSIONS/executed"
while [ -f "$SPR_SESSIONS/hold" ];do sleep .05;done
printf 'RESULT=ok\\n' > "$SPR_SESSIONS/last-run.env"
''', encoding='utf-8')
    env = dict(os.environ, SPR_REPO=str(repo), SPR_SESSIONS=str(sessions))

    def queue_job(name):
        (queue / (name + '.json')).write_bytes(plistlib.dumps(dict(mode='scan')))

    def start():
        return subprocess.Popen(
            [sys.executable, str(ROOT / 'tools/macos_runner/runner.py')],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    yield sessions, queue_job, start
    (sessions / 'hold').unlink(missing_ok=True)
    try:
        pid = int((sessions / 'child.pid').read_text(encoding='utf-8'))
        os.killpg(pid, signal.SIGTERM)
    except (OSError, ValueError):
        pass


def test_sigterm_publishes_interrupted_and_preserves_taken_request(setup_runner):
    sessions, queue, start = setup_runner
    (sessions / 'hold').write_text('', encoding='utf-8')
    queue('one')
    process = start()
    wait(lambda: status(sessions / 'status/one.json').get('state') == 'running')
    process.terminate()
    assert process.wait(timeout=12) == 130
    result = status(sessions / 'status/one.json')
    assert result['state'] == 'interrupted' and result['exit'] == 130
    assert len(list((sessions / 'queue/taken').glob('one-*.json'))) == 1


def test_sigkill_does_not_release_hardware_lock_while_child_is_alive(setup_runner):
    sessions, queue, start = setup_runner
    (sessions / 'hold').write_text('', encoding='utf-8')
    queue('one')
    first = start()
    wait(lambda: status(sessions / 'status/one.json').get('state') == 'running')
    queue('two')
    first.kill()
    assert first.wait(timeout=5) == -signal.SIGKILL
    second = start()
    assert second.wait(timeout=5) == 0
    assert (sessions / 'queue/two.json').exists()
    assert (sessions / 'executed').read_text(encoding='utf-8').splitlines() == ['run']
    (sessions / 'hold').unlink()
    import fcntl

    def released():
        with (sessions / '.runner.lock').open(encoding='utf-8') as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except BlockingIOError:
                return False

    wait(released)
    third = start()
    assert third.wait(timeout=5) == 0
    assert status(sessions / 'status/one.json')['state'] == 'interrupted'
    assert status(sessions / 'status/two.json')['state'] == 'finished'
    assert (sessions / 'executed').read_text(encoding='utf-8').splitlines() == ['run', 'run']


def test_duplicate_runners_do_not_execute_a_request_twice(setup_runner):
    sessions, queue, start = setup_runner
    (sessions / 'hold').write_text('', encoding='utf-8')
    queue('one')
    first = start()
    wait(lambda: status(sessions / 'status/one.json').get('state') == 'running')
    second = start()
    assert second.wait(timeout=5) == 0
    (sessions / 'hold').unlink()
    assert first.wait(timeout=5) == 0
    assert (sessions / 'executed').read_text(encoding='utf-8').splitlines() == ['run']


def test_killed_supervisor_cannot_leave_an_unlocked_receiver(setup_runner, tmp_path):
    sessions, queue, start = setup_runner
    fake = tmp_path / 'fake_rx.py'
    hold = tmp_path / 'hold-rx'
    hold.write_text('', encoding='utf-8')
    pidfile = tmp_path / 'rx.pid'
    fake.write_text('''import os,sys,time
from pathlib import Path
Path(sys.argv[1]).write_text(str(os.getpid()))
Path(sys.argv[sys.argv.index('-O')+1]).write_text('')
while Path(sys.argv[2]).exists():time.sleep(.03)
''', encoding='utf-8')
    script = "import sys;sys.path.insert(0,sys.argv[1]);import superscan_run as r; r.supervise(sys.argv[2],[sys.executable,sys.argv[3],sys.argv[4],sys.argv[5]],10,60)"
    supervisor = subprocess.Popen(
        [
            sys.executable,
            '-c',
            script,
            str(ROOT / 'tools'),
            str(sessions / 'superscan-test'),
            str(fake),
            str(pidfile),
            str(hold),
        ]
    )
    try:
        wait(lambda: pidfile.exists())
        supervisor.kill()
        supervisor.wait(timeout=5)
        queue('pending')
        runner = start()
        assert runner.wait(timeout=5) == 0
        assert (sessions / 'queue/pending.json').exists() and not (sessions / 'executed').exists()
        hold.unlink()
        import fcntl

        def released():
            with (sessions / '.receiver.lock').open(encoding='utf-8') as stream:
                try:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return True
                except BlockingIOError:
                    return False

        wait(released)
        runner = start()
        assert runner.wait(timeout=5) == 0
        assert status(sessions / 'status/pending.json')['state'] == 'finished'
    finally:
        hold.unlink(missing_ok=True)
        if supervisor.poll() is None:
            supervisor.terminate()
            supervisor.wait(timeout=8)
        if pidfile.exists():
            try:
                os.kill(int(pidfile.read_text(encoding='utf-8')), signal.SIGTERM)
            except OSError:
                pass


def test_large_failure_log_is_classified_without_loading_the_whole_file(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location('audit_supervisor', ROOT / 'tools/superscan_run.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    path = tmp_path / 'log'
    path.write_bytes(b'x' * 65530 + b'SDR read failed or timed out' + b'x' * 1000000)
    assert module.classify_log(2, path) == 'transport'
    with path.open('ab') as stream:
        stream.write(b'headroom rejected; original IQ retained')
    assert module.classify_log(2, path) == 'headroom'


def stub(sessions, body):
    script = sessions.parent / 'repo/tools/macos_runner/run_session.sh'
    script.write_text('#!/bin/bash\n' + body, encoding='utf-8')
    return script


def test_time_limit_stops_the_whole_process_group(setup_runner):
    sessions, queue, start = setup_runner
    (sessions / 'hold').write_text('', encoding='utf-8')
    (sessions / 'queue/slow.json').write_bytes(plistlib.dumps(dict(mode='scan', timeout_s=1)))
    process = start()
    assert process.wait(timeout=20) == 0
    result = status(sessions / 'status/slow.json')
    assert result['state'] == 'finished' and result['stop'] == 'timeout' and result['exit'] != 0
    assert result['timeout_s'] == 1 and 'time limit' in result['reason']
    pid = int((sessions / 'child.pid').read_text(encoding='utf-8'))
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_cancel_marker_stops_a_supervised_capture_gracefully(setup_runner):
    sessions, queue, start = setup_runner
    stub(
        sessions,
        '''S="$SPR_SESSIONS/superscan-1"; mkdir -p "$S"; printf '%s\\n' "$S" > "$SPR_SESSIONS/active-session"
printf '{\\n  "status": "running",\\n  "supports_stop_request": true\\n}\\n' > "$S/captures.json"
printf '%s\\n' "$$" > "$SPR_SESSIONS/child.pid"
while [ ! -f "$S/stop-request.json" ]; do sleep .05; done
printf 'SESSION=%s\\nRESULT=superscan_exit_0\\nREPORT=0\\n' "$S" > "$SPR_SESSIONS/last-run.env"
''',
    )
    queue('capture')
    env = dict(os.environ, SPR_REPO=str(sessions.parent / 'repo'), SPR_SESSIONS=str(sessions), SPR_RUNNER_GRACE='10')
    process = subprocess.Popen([sys.executable, str(ROOT / 'tools/macos_runner/runner.py')], env=env)
    try:
        wait(lambda: status(sessions / 'status/capture.json').get('state') == 'running')
        (sessions / 'queue/cancel').mkdir(exist_ok=True)
        (sessions / 'queue/cancel/capture').write_text('', encoding='utf-8')
        assert process.wait(timeout=15) == 0
    finally:
        if process.poll() is None:
            process.kill()
    result = status(sessions / 'status/capture.json')
    assert (result['state'], result['exit'], result['stop']) == ('finished', 0, 'cancelled')
    assert 'RESULT=superscan_exit_0' in result['result']
    stop = json.loads((sessions / 'superscan-1/stop-request.json').read_text(encoding='utf-8'))
    assert stop['source'] == 'runner' and stop['requested_utc']


def test_waiting_runner_still_runs_immediate_requests_and_publishes_heartbeat(setup_runner):
    sessions, queue, start = setup_runner
    later = int(time.time()) + 3600
    (sessions / 'queue/later.json').write_bytes(plistlib.dumps(dict(mode='scan', not_before=later)))
    env = dict(
        os.environ,
        SPR_REPO=str(sessions.parent / 'repo'),
        SPR_SESSIONS=str(sessions),
        SPR_RUNNER_POLL='0.1',
        SPR_RUNNER_WAIT_MAX='4',
    )
    process = subprocess.Popen([sys.executable, str(ROOT / 'tools/macos_runner/runner.py')], env=env)
    try:
        beat = wait(
            lambda: status(sessions / 'runner.json').get('state') == 'waiting' and status(sessions / 'runner.json')
        )
        assert beat['version'] == 2 and beat['pid'] == process.pid and beat['next_start_utc'].endswith('Z')
        queue('now')
        wait(lambda: status(sessions / 'status/now.json').get('state') == 'finished')
        assert process.wait(timeout=10) == 0
    finally:
        if process.poll() is None:
            process.kill()
    assert (sessions / 'queue/later.json').exists() and not (sessions / 'status/later.json').exists()
    assert (sessions / 'executed').read_text(encoding='utf-8').splitlines() == ['run']


def test_cancelled_capture_gets_separate_report_budget(setup_runner):
    sessions, queue, start = setup_runner
    stub(
        sessions,
        '''S="$SPR_SESSIONS/superscan-1"; mkdir -p "$S"; printf '%s\\n' "$S" > "$SPR_SESSIONS/active-session"
printf '{"status":"running","supports_stop_request":true}' > "$S/captures.json"
printf '%s\\n' "$$" > "$SPR_SESSIONS/child.pid"
while [ ! -f "$S/stop-request.json" ];do sleep .05;done
printf '{"status":"cancelled","supports_stop_request":true,"current_attempt":null,"credited_seconds":10}' > "$S/captures.json"
sleep 3
printf 'SESSION=%s\\nRESULT=superscan_stopped\\nREPORT=0\\n' "$S" > "$SPR_SESSIONS/last-run.env"
''',
    )
    queue('capture')
    env = dict(
        os.environ,
        SPR_REPO=str(sessions.parent / 'repo'),
        SPR_SESSIONS=str(sessions),
        SPR_RUNNER_GRACE='0.1',
        SPR_RUNNER_REPORT_GRACE='10',
    )
    process = subprocess.Popen([sys.executable, str(ROOT / 'tools/macos_runner/runner.py')], env=env)
    try:
        wait(lambda: status(sessions / 'status/capture.json').get('state') == 'running')
        (sessions / 'queue/cancel').mkdir(exist_ok=True)
        (sessions / 'queue/cancel/capture').write_text('', encoding='utf-8')
        wait(lambda: status(sessions / 'status/capture.json').get('acquisition_closed') is True)
        running = status(sessions / 'status/capture.json')
        assert running['stop_acknowledged'] and running['phase'] == 'finalizing'
        assert process.wait(timeout=15) == 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    final = status(sessions / 'status/capture.json')
    assert final['exit'] == 0 and 'REPORT=0' in final['result']
    assert final['stop_acknowledged'] and final['session'] == 'superscan-1'
    assert final['report_timeout_s'] == 10 and final['report_started_utc']
