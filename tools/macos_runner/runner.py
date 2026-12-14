#!/usr/bin/env python3
"""Serial, crash-aware receive-job runner (v2). No SDR modules are imported here.

Requests are XML property lists in SESSIONS/queue/<id>.json (queue.sh, the GUI). Order: not_before, else queued_utc
(file time when absent), oldest first. Scheduling keys (integers, UTC epoch seconds or seconds):
  not_before      earliest start. While only scheduled requests are pending the runner stays alive, polls the
                  queue every SPR_RUNNER_POLL s (immediate requests still run at once) and holds caffeinate -i -s.
  max_late_s      a request that can only start later than not_before + max_late_s is not run (state expired)
  timeout_s       wall-clock limit (default max(2 h, 3 x duration + 1 h)); then a graceful stop, TERM, KILL
  series, occurrence, repeat_count, repeat_every_s
                  repetition: when occurrence n is taken, the next is queued at the first future slot
                  not_before + k x repeat_every_s; skipped slots count toward repeat_count.
Cancel: queue.sh cancel leaves SESSIONS/queue/cancel/<id or series>. It stops a running request (a supervised
capture first gets stop-request.json and SPR_RUNNER_GRACE s to close acquisition; then a separate
SPR_RUNNER_REPORT_GRACE budget to build its partial report) and later occurrences.
Status: SESSIONS/status/<id>.json; heartbeat SESSIONS/runner.json (version, pid, state, time zone, next start).
"""

import fcntl
import json
import math
import os
from pathlib import Path
import plistlib
import re
import signal
import subprocess
import sys
import time
import uuid

NAME = re.compile(r'^[A-Za-z0-9_-]{1,64}$')
VERSION = 2
# key: (minimum, maximum) for typed scheduling integers
SCHEDULE = {
    'queued_utc': (0, 10**10),
    'not_before': (0, 10**10),
    'max_late_s': (0, 31 * 86400),
    'timeout_s': (1, 7 * 86400),
    'occurrence': (1, 100000),
    'repeat_count': (1, 1000),
    'repeat_every_s': (60, 31 * 86400),
}
SCHEDULE_KEYS = set(SCHEDULE) | {'series'}


def now():
    import datetime

    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def publish(path, value):
    temp = path.with_name('.' + path.name + '-' + uuid.uuid4().hex)
    try:
        with temp.open('x', encoding='utf-8') as stream:
            json.dump(value, stream, separators=(',', ':'), allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def schedule_of(value):
    """Typed scheduling fields of a request (empty for an immediate one)."""
    out = {}
    for key, (low, high) in SCHEDULE.items():
        if key in value:
            if type(value[key]) is not int or not low <= value[key] <= high:
                raise ValueError('bad ' + key)
            out[key] = value[key]
    if 'series' in value:
        if not isinstance(value['series'], str) or not NAME.fullmatch(value['series']):
            raise ValueError('bad series')
        out['series'] = value['series']
    repeat = [k in out for k in ('repeat_count', 'repeat_every_s', 'series')]
    if any(repeat) and not all(repeat):
        raise ValueError('incomplete repeat schedule')
    return out


def validate(value):
    if not isinstance(value, dict):
        raise ValueError('request must be a property-list dictionary')
    schedule = schedule_of(value)
    value = {k: v for k, v in value.items() if k not in SCHEDULE_KEYS}
    config = validate_request(value)
    config['schedule'] = schedule
    return config


SUPERSCAN_PLANS = (
    'sat',
    'sat-137',
    'sat-435',
    'sat-137-435',
    'sat-full',
    'sat-s',
    'sat-wx',
    'sat-l',
    'sat-amateur',
    'sat-gnss',
    'sat-all',
    'custom',
)


def validate_request(value):
    allowed = {
        'mode',
        'scan_seconds',
        'gain_db',
        'antenna',
        'input',
        'procedure',
        'device',
        'bladerf_job',
        'overflow_probe',
        'hopscan',
        'superscan',
        'superscan_plan',
        'superscan_gain',
        'superscan_rate',
        'superscan_dither',
        'superscan_bands',
        'hopscan_range',
        'hopscan_rate',
        'dwell',
        'satdb_refresh',
        'reanalyze',
        'gui',
        'gui_port',
        'plan_args',
        'expert',
    }
    if set(value) - allowed:
        raise ValueError('unknown request fields')
    if 'expert' in value:
        if set(value) != {'mode', 'expert'} or value['mode'] != 'scan' or not isinstance(value['expert'], str):
            raise ValueError('invalid expert envelope')
        from soapypower.gui_jobs import plan

        payload = json.loads(value['expert'])
        spec = plan(payload, os.environ.get('SPR_SESSIONS', '.'))
        return dict(
            mode='scan',
            expert=value['expert'],
            expert_hardware=spec['hardware'],
            expert_seconds=spec.get('seconds', 30),
            scan_seconds=30,
            gain_db=20,
            antenna='RX2',
            input='antenna',
            procedure='suite',
        )
    r = dict(
        mode='scan',
        scan_seconds=30,
        gain_db=20,
        antenna='RX2',
        input='antenna',
        procedure='suite',
        device='b200',
        bladerf_job='dense-dc+survey',
    )
    r.update(value)
    for field, choices, message in [
        ('mode', ('probe', 'setup', 'scan'), 'mode must be probe, setup or scan'),
        ('antenna', ('RX2', 'TX/RX'), 'bad antenna'),
        ('input', ('antenna', 'terminated'), 'bad input'),
        ('procedure', ('suite', 'baseline', 'fullrange'), 'bad procedure'),
        ('device', ('b200', 'bladerf'), 'bad device'),
        ('bladerf_job', ('dense-dc', 'survey', 'survey-anchor', 'dense-dc+survey'), 'bad bladeRF procedure'),
    ]:
        if r[field] not in choices:
            raise ValueError(message)
    seconds, gain = r['scan_seconds'], r['gain_db']
    longest = 14400 if r.get('superscan') == 1 or r.get('hopscan') == 1 else 3600
    if isinstance(seconds, bool) or not isinstance(seconds, int) or not 5 <= seconds <= longest:
        raise ValueError('bad number: seconds 5–{} for this workflow'.format(longest))
    if isinstance(gain, bool) or not isinstance(gain, (int, float)) or not math.isfinite(gain) or not 0 <= gain <= 70:
        raise ValueError('bad number: gain 0–70')
    for field in ('overflow_probe', 'hopscan', 'superscan', 'satdb_refresh'):
        if field in r and (type(r[field]) is not int or r[field] != 1):
            raise ValueError('bad ' + field + ' flag')
    for field, choices in [
        ('superscan_plan', SUPERSCAN_PLANS),
        ('superscan_rate', ('2', '4', '8')),
        ('hopscan_rate', ('2', '4', '8')),
        ('dwell', ('0.25', '0.5', '1', '2')),
        ('gui', ('start', 'stop')),
    ]:
        if field in r and r[field] not in choices:
            raise ValueError('bad ' + field)
    for field, pattern in [
        ('superscan_dither', r'[0-9]{1,4}'),
        ('superscan_bands', r'[0-9.,;\- ]{1,400}'),
        ('hopscan_range', r'[0-9]{2,4}(?:\.[0-9]{1,3})?-[0-9]{2,4}(?:\.[0-9]{1,3})?'),
        ('reanalyze', r'(?:hopscan|superscan|fullrange)-[0-9]{8}-[0-9]{6}'),
        ('plan_args', r'[A-Za-z0-9 .=_-]*'),
    ]:
        if field in r and (not isinstance(r[field], str) or not re.fullmatch(pattern, r[field])):
            raise ValueError('bad ' + field)
    if ('superscan_bands' in r) != (r.get('superscan_plan') == 'custom') or (
        'superscan_bands' in r and r.get('superscan') != 1
    ):
        raise ValueError('bad superscan_bands: a custom plan needs its bands, and bands need the custom plan')
    if 'hopscan_range' in r:
        lo, hi = (float(x) for x in r['hopscan_range'].split('-'))
        if not 70 <= lo < hi <= 6000:
            raise ValueError('bad hopscan_range: 70-6000 MHz with LO < HI')
    if any(k in r for k in ('hopscan_range', 'hopscan_rate')) and r.get('hopscan') != 1:
        raise ValueError('hop-scan settings need hopscan')
    if 'dwell' in r and r.get('superscan') != 1 and r.get('hopscan') != 1:
        raise ValueError('dwell applies to superscan and hopscan')
    if 'superscan_gain' in r and r['superscan_gain'] != 'auto':
        g = r['superscan_gain']
        if not isinstance(g, str) or not re.fullmatch(r'[0-9]{1,2}(?:\.[0-9])?', g) or float(g) > 76:
            raise ValueError('bad superscan gain')
    if 'gui_port' in r:
        if (
            not isinstance(r['gui_port'], str)
            or not r['gui_port'].isdigit()
            or not 1024 <= int(r['gui_port']) <= 65535
            or 'gui' not in r
        ):
            raise ValueError('bad GUI port')
    operations = sum(bool(r.get(k)) for k in ('gui', 'reanalyze', 'superscan', 'hopscan', 'overflow_probe'))
    if operations > 1 or (operations and r['mode'] != 'scan'):
        raise ValueError('conflicting operations')
    if r['device'] == 'bladerf' and any(r.get(k) for k in ('superscan', 'hopscan', 'overflow_probe')):
        raise ValueError('unsupported device workflow')
    return r


def epoch_utc(seconds):
    import datetime

    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def time_zone():
    try:
        name = os.readlink('/etc/localtime').split('zoneinfo/', 1)[1]
        return name if re.fullmatch(r'[A-Za-z0-9_+/-]{1,64}', name) else None
    except (OSError, IndexError):
        return None


def pending(queue, now_s):
    """(due requests oldest first, earliest future start). Unreadable files count as due: they get rejected."""
    due, future = [], None
    for path in queue.glob('*.json'):
        try:
            info = path.lstat()
            value = plistlib.loads(path.read_bytes()) if not path.is_symlink() and info.st_size <= 16384 else None
        except FileNotFoundError:
            continue
        except Exception:
            value = None
        value = value if isinstance(value, dict) else {}
        start = value.get('not_before') if type(value.get('not_before')) is int else None
        queued = value.get('queued_utc') if type(value.get('queued_utc')) is int else int(info.st_mtime)
        if start is not None and start > now_s:
            future = start if future is None else min(future, start)
        else:
            due.append((queued if start is None else start, queued, path.name, path))
    return [item[-1] for item in sorted(due)], future


def queue_next(queue, value, schedule, now_s):
    """Queue the next occurrence of a series at its first future slot; None when the series is complete."""
    every, total, base = schedule['repeat_every_s'], schedule['repeat_count'], schedule.get('not_before', now_s)
    steps = max(1, (now_s - base) // every + 1)
    occurrence = schedule.get('occurrence', 1) + steps
    ident = '{}-o{}'.format(schedule['series'], occurrence)
    if occurrence > total or not NAME.fullmatch(ident):
        return None
    following = dict(value, not_before=base + steps * every, occurrence=occurrence, queued_utc=now_s)
    temp = queue / ('.' + ident + '-' + uuid.uuid4().hex)
    try:
        temp.write_bytes(plistlib.dumps(following))
        os.replace(temp, queue / (ident + '.json'))
    finally:
        temp.unlink(missing_ok=True)
    return ident


def active_capture(sessions):
    """Only a direct, real session folder can acknowledge the runner's stop."""
    try:
        folder = Path((sessions / 'active-session').read_text(encoding='utf-8').strip())
        if folder.is_symlink() or folder.resolve().parent != sessions.resolve():
            return None, {}
        with (folder / 'captures.json').open('rb') as stream:
            raw = stream.read(12 * 1024**2 + 1)
        if len(raw) > 12 * 1024**2:
            return None, {}
        manifest = json.loads(raw)
        if not isinstance(manifest, dict) or manifest.get('supports_stop_request') is not True:
            return None, {}
        return folder, manifest
    except (OSError, ValueError, RuntimeError, RecursionError):
        return None, {}


def capture_phase(sessions):
    folder, manifest = active_capture(sessions)
    if folder is None:
        return {}
    state = manifest.get('status')
    phase = 'paused' if state == 'paused' else 'acquiring'
    closed = state in ('completed', 'cancelled', 'failed', 'interrupted') and not manifest.get('current_attempt')
    if closed:
        phase = 'finalizing'
        for name in ('.analysis.lock', '.report.lock'):
            try:
                with (folder / name).open('rb') as stream:
                    try:
                        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        fcntl.flock(stream, fcntl.LOCK_UN)
                    except BlockingIOError:
                        phase = 'reporting'
            except OSError:
                pass
    return dict(
        session=folder.name,
        phase=phase,
        acquisition_closed=closed,
        stop_acknowledged=closed and state == 'cancelled',
        credited_seconds=manifest.get('credited_seconds'),
        requested_seconds=manifest.get('requested_seconds'),
    )


def request_stop(sessions):
    """Keep accepted data and allow a separate report budget once RX is closed."""
    folder, manifest = active_capture(sessions)
    if folder is None:
        return False
    if manifest.get('status') not in ('running', 'paused'):
        return bool(capture_phase(sessions).get('acquisition_closed'))
    try:
        with (folder / 'stop-request.json').open('x', encoding='utf-8') as stream:
            json.dump(dict(version=1, action='stop', source='runner', requested_utc=now()), stream)
    except FileExistsError:
        pass
    except OSError:
        return False
    return True


def signal_group(child, sig):
    try:
        os.killpg(child.pid, sig)
    except ProcessLookupError:
        pass


def run(repo, sessions):
    sys.path.insert(0, str(repo))
    sessions.mkdir(parents=True, exist_ok=True)
    queue, statuses = sessions / 'queue', sessions / 'status'
    taken = queue / 'taken'
    taken.mkdir(parents=True, exist_ok=True)
    statuses.mkdir(exist_ok=True)
    fd = os.open(sessions / '.runner.lock', os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    with os.fdopen(fd, 'r+') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        # A previous runner's accepted request is never replayed automatically.
        for path in statuses.glob('*.json'):
            try:
                if path.is_symlink() or path.stat().st_size > 65536:
                    continue
                old = json.loads(path.read_text(encoding='utf-8'))
                if isinstance(old, dict) and old.get('state') == 'running':
                    old.update(
                        state='interrupted',
                        exit=None,
                        finished_utc=now(),
                        reason='runner ended without a final status; inspect retained session evidence',
                    )
                    publish(path, old)
            except (OSError, ValueError):
                continue
        poll = float(os.environ.get('SPR_RUNNER_POLL', 5))
        wait_max = os.environ.get('SPR_RUNNER_WAIT_MAX')
        grace = float(os.environ.get('SPR_RUNNER_GRACE', 900))
        report_grace = float(os.environ.get('SPR_RUNNER_REPORT_GRACE', 1800))
        if not math.isfinite(report_grace) or report_grace < 0:
            raise ValueError('SPR_RUNNER_REPORT_GRACE must be finite and nonnegative')
        cancel = queue / 'cancel'
        zone, beat, awake, waiting_since = time_zone(), [None, 0.0], None, None

        def heartbeat(state, **extra):
            value = dict(version=VERSION, pid=os.getpid(), state=state, tz=zone, **extra)
            if value != beat[0] or time.monotonic() - beat[1] >= 60:
                publish(sessions / 'runner.json', dict(value, utc=now()))
                beat[:] = [value, time.monotonic()]

        def cancelled(ident, series):
            return (cancel / ident).exists() or bool(series and (cancel / series).exists())

        heartbeat('idle')
        while True:
            requests, next_start = pending(queue, int(time.time()))
            if not requests:
                if next_start is None:
                    heartbeat('idle')
                    return 0
                waiting_since = waiting_since or time.monotonic()
                if wait_max is not None and time.monotonic() - waiting_since >= float(wait_max):
                    heartbeat('idle', next_start_utc=epoch_utc(next_start))
                    return 0
                if awake is None and sys.platform == 'darwin' and os.path.exists('/usr/bin/caffeinate'):
                    # idle sleep would delay the scheduled start; ends with this process
                    awake = subprocess.Popen(['/usr/bin/caffeinate', '-i', '-s', '-w', str(os.getpid())])
                heartbeat('waiting', next_start_utc=epoch_utc(next_start))
                time.sleep(max(0.05, min(poll, next_start - time.time())))
                continue
            waiting_since = None
            request = requests[0]
            ident = request.stem
            if not NAME.fullmatch(ident):
                safe = 'rejected-' + uuid.uuid4().hex
                publish(statuses / (safe + '.json'), dict(state='rejected', reason='bad id', utc=now()))
                os.replace(request, taken / (safe + '.json'))
                continue
            status = statuses / (ident + '.json')
            claimed = taken / (ident + '-' + str(time.time_ns()) + '.json')
            try:
                if request.is_symlink() or request.stat().st_size > 16384:
                    raise ValueError('invalid request file')
                os.replace(request, claimed)
                try:
                    value = plistlib.loads(claimed.read_bytes())
                except Exception as error:
                    raise ValueError('invalid property list') from error
                config = validate(value)
                script = repo / 'tools/macos_runner/run_session.sh'
                if not script.is_file():
                    raise ValueError('run_session.sh missing in repo')
            except (OSError, ValueError) as error:
                # Quarantine bad files once instead of repeatedly waking launchd.
                if request.exists() or request.is_symlink():
                    os.replace(request, claimed)
                publish(status, dict(id=ident, state='rejected', reason=str(error), utc=now()))
                continue
            plan = config['schedule']
            series, start_at, taken_s = plan.get('series'), plan.get('not_before'), int(time.time())
            head = dict(id=ident, mode=config['mode'])
            if start_at is not None:
                head.update(not_before_utc=epoch_utc(start_at), late_s=max(0, taken_s - start_at))
            if series:
                head.update(series=series, occurrence=plan.get('occurrence', 1), repeat_count=plan['repeat_count'])
            if cancelled(ident, series):
                publish(status, dict(head, state='cancelled', utc=now(), reason='cancelled before it started'))
                continue

            def follow():  # the next occurrence is queued once this one is decided (run or expired)
                if series:
                    try:
                        queue_next(queue, value, plan, taken_s)
                    except OSError as error:
                        print('runner: next occurrence of {} not queued: {}'.format(series, error), file=sys.stderr)

            if start_at is not None and 'max_late_s' in plan and taken_s - start_at > plan['max_late_s']:
                follow()
                publish(
                    status,
                    dict(
                        head,
                        state='expired',
                        utc=now(),
                        reason='started too late ({} s late, {} s allowed)'.format(
                            taken_s - start_at, plan['max_late_s']
                        ),
                    ),
                )
                continue
            seconds = config.get('expert_seconds', config['scan_seconds'])
            timeout = plan.get('timeout_s') or max(7200, 3 * int(seconds) + 3600)
            (sessions / 'active-session').unlink(missing_ok=True)
            last = sessions / 'last-run.env'
            last.unlink(missing_ok=True)
            env = dict(
                os.environ,
                MODE=config['mode'],
                SCAN_SECONDS=str(config['scan_seconds']),
                GAIN_DB=str(config['gain_db']),
                ANTENNA=config['antenna'],
                INPUT=config['input'],
                PROCEDURE=config['procedure'],
                REQUEST_FILE=str(claimed),
            )
            radio = None
            offline = config.get('gui') or config.get('reanalyze') or config.get('satdb_refresh')
            if not offline and config.get('expert_hardware', True):
                radio = os.fdopen(
                    os.open(sessions / '.receiver.lock', os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600),
                    'r+',
                )
                try:
                    fcntl.flock(radio, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    radio.close()
                    # Keep the request pending while an orphan RX child owns the lease.
                    os.replace(claimed, request)
                    return 0
                env['SPR_RADIO_LEASE_FD'] = str(radio.fileno())
            follow()
            started = now()
            child = None
            interrupted = False
            stop = None
            heartbeat('running', request=ident)

            def terminate(signum, frame):
                raise KeyboardInterrupt()

            previous = {s: signal.signal(s, terminate) for s in (signal.SIGTERM, signal.SIGINT)}
            try:
                child = subprocess.Popen(
                    ['/bin/bash', str(script)],
                    env=env,
                    stdin=subprocess.DEVNULL,
                    start_new_session=True,
                    pass_fds=(lock.fileno(),) + ((radio.fileno(),) if radio else ()),
                )
                running_status = dict(
                    head,
                    state='running',
                    started_utc=started,
                    timeout_s=timeout,
                    pid=os.getpid(),
                    child_pid=child.pid,
                    phase='setup',
                )
                publish(status, running_status)
                report_started = None
                grace_limit = grace
                deadline, stopping, terminated = time.monotonic() + timeout, None, None
                while True:
                    try:
                        code = child.wait(timeout=1)
                        break
                    except subprocess.TimeoutExpired:
                        pass
                    phase = capture_phase(sessions)
                    if stop and phase and not phase.get('acquisition_closed'):
                        phase['phase'] = 'stopping'
                    if stop and phase.get('acquisition_closed') and report_started is None and terminated is None:
                        report_started = time.monotonic()
                        stopping, grace_limit = report_started, report_grace
                        running_status.update(report_started_utc=now(), report_timeout_s=report_grace)
                        publish(status, running_status)
                    if phase and any(running_status.get(k) != v for k, v in phase.items()):
                        if running_status.get('phase') != phase['phase']:
                            running_status['phase_started_utc'] = now()
                        running_status.update(phase)
                        publish(status, running_status)
                        heartbeat('running', request=ident, phase=phase['phase'], session=phase['session'])
                    if stop is None:
                        stop = (
                            'timeout'
                            if time.monotonic() > deadline
                            else 'cancelled'
                            if cancelled(ident, series)
                            else None
                        )
                        if stop:  # graceful first: a supervised capture keeps accepted data and builds its report
                            stopping = time.monotonic() - (0 if request_stop(sessions) else grace)
                            running_status.update(stop=stop, stop_requested_utc=now())
                            if not phase.get('acquisition_closed'):
                                running_status['phase'] = 'stopping'
                                running_status['phase_started_utc'] = now()
                            publish(status, running_status)
                    elif terminated is None and time.monotonic() - stopping >= grace_limit:
                        signal_group(child, signal.SIGTERM)
                        terminated = time.monotonic()
                    elif terminated is not None and time.monotonic() - terminated >= 30:
                        signal_group(child, signal.SIGKILL)
            except KeyboardInterrupt:
                interrupted = True
                code = 130
                if child is not None and child.poll() is None:
                    os.killpg(child.pid, signal.SIGTERM)
                    try:
                        child.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(child.pid, signal.SIGKILL)
                        child.wait()
            except OSError as error:
                code = 1
                if child is not None and child.poll() is None:
                    os.killpg(child.pid, signal.SIGTERM)
                    try:
                        child.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(child.pid, signal.SIGKILL)
                        child.wait()
                publish(status, dict(id=ident, state='rejected', reason=str(error), utc=now()))
                continue
            finally:
                for s, handler in previous.items():
                    signal.signal(s, handler)
                if radio:
                    radio.close()
            try:
                with last.open('rb') as stream:
                    result = stream.read(32768).decode('utf-8', 'replace').replace('\n', ';')
            except OSError:
                result = ''
            final = dict(
                head,
                state='interrupted' if interrupted else 'finished',
                started_utc=started,
                finished_utc=now(),
                timeout_s=timeout,
                exit=code,
                result=result,
            )
            for key in (
                'session',
                'acquisition_closed',
                'stop_acknowledged',
                'credited_seconds',
                'requested_seconds',
                'stop_requested_utc',
                'report_started_utc',
                'report_timeout_s',
            ):
                if key in running_status:
                    final[key] = running_status[key]
            if stop and not interrupted:
                final.update(
                    stop=stop,
                    reason='exceeded the {} s time limit'.format(timeout)
                    if stop == 'timeout'
                    else 'cancelled while running',
                )
            publish(status, final)
            if interrupted:
                heartbeat('stopped')
                return 130


if __name__ == '__main__':
    sys.exit(run(Path(os.environ['SPR_REPO']).resolve(), Path(os.environ['SPR_SESSIONS']).resolve()))
