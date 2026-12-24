"""Local receive-control GUI. Run: python -m soapypower.gui --repo CHECKOUT --sessions SESSIONS.

The browser queues typed requests through the existing macOS runner. It never
executes browser-supplied commands and never opens an SDR merely to view results.
"""

import argparse
import hashlib
import datetime
import json
import math
import logging
from logging.handlers import RotatingFileHandler
import signal
import socket
from collections import OrderedDict
from contextlib import nullcontext
import mimetypes
import os
import plistlib
import uuid
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlsplit
import webbrowser
import xml.parsers.expat

from soapypower.filelock import replace
from soapypower.files import iter_raw_byte_lines, iter_raw_chunks, raw_path
from soapypower.gui_service import PS_ENV
from soapypower.session_store import metadata as session_metadata

NAME = re.compile(r'^[A-Za-z0-9_-]{1,128}$')
ASSETS = Path(__file__).with_name('web')
# Plotly's WebGL traces compile shader/array kernels with Function(); only this page gets 'unsafe-eval',
# and it may connect to this server alone (elements, terrain and the mask all come from the receiver host).
GEOQFH_CSP = (
    "default-src 'self'; script-src 'self' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; connect-src 'self'; worker-src 'self' blob:; font-src 'self' data:; "
    "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
)
GEOQFH_FILES = frozenset(
    [
        'style.css',
        'bridge.js',
        'app.js',
        'LICENSES.md',
        'scene-model.js',
        'scene-overlays.js',
        'scene-map.js',
        'scene-sea.js',
        'bright-stars.json',
        'vendor/astronomy-2.1.19.min.js',
        'vendor/astronomy-LICENSE.txt',
        'vendor/plotly-3.3.1.min.js',
        'vendor/satellite-6.0.1.min.js',
        'vendor/proj4-2.12.1.min.js',
        'vendor/geotiff-2.1.3.min.js',
        'vendor/topojson-client-3.1.0.min.js',
        'vendor/world-atlas-2.0.2.js',
    ]
)
LOG = logging.getLogger('soapypower.gui')
VISUAL_VISIT_LIMIT = 50000
VISUAL_DEPTH_LIMIT = 64
ATLAS_FILES = ('atlas.json', 'atlas.html')  # session synthesis outputs, newest format first
AUDITED = frozenset(
    '/api/' + x
    for x in (
        'stop',
        'abort',
        'pause',
        'resume',
        'retry',
        'cancel',
        'scan',
        'report',
        'expert-control',
        'antenna',
        'antenna/compile',
        'satellites/traceback-job',
        'satellites/traceback-cancel',
        'meta/run',
        'probe',
        'sessions/save',
        'sessions/action',
        'sessions/import',
    )
)


def mapping(value):
    return value if isinstance(value, dict) else {}


def objects(value):
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def clean_json(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: clean_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clean_json(v) for v in value]
    return value


def json_file(path, default=None):
    try:
        if path.stat().st_size > 12 * 1024 * 1024:
            return default
        with path.open('rb') as stream:
            raw = stream.read(12 * 1024 * 1024 + 1)
        if len(raw) > 12 * 1024 * 1024:
            return default
        value = json.loads(raw)
        return value if isinstance(value, dict) else default
    except (OSError, ValueError, RecursionError):
        return default


def tail(path, size=16000):
    try:
        with path.open('rb') as f:
            f.seek(max(0, path.stat().st_size - size))
            return f.read(size).decode('utf-8', 'replace')
    except OSError:
        return ''


GZIP_TAIL_MAGIC = b'\x1f\x8b\x08'
GZIP_TAIL_WINDOW = 4 * 1024 * 1024
GZIP_TAIL_CACHE = OrderedDict()
GZIP_TAIL_LOCK = threading.Lock()


def _record_from_lines(lines):
    for line in reversed(lines):
        try:
            r = json.loads(line)
            if isinstance(r, dict) and isinstance(r.get('power'), list) and isinstance(r.get('metadata', {}), dict):
                return r
        except (ValueError, UnicodeDecodeError, RecursionError):
            pass
    return None


def _complete_record_bytes(raw):
    lines = raw.splitlines()
    if raw and not raw.endswith(b'\n'):
        lines = lines[:-1]
    return _record_from_lines(lines)


def _decompress_gzip_tail(data):
    """Decompress concatenated gzip members tolerantly from a candidate header."""
    output = bytearray()
    pending = data
    while pending:
        decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            output.extend(decompressor.decompress(pending))
        except zlib.error:
            return bytes(output) if output else None
        if not decompressor.eof:
            break
        pending = decompressor.unused_data
    return bytes(output)


def _gzip_record_streaming(path):
    record = None
    buffer = bytearray()
    try:
        for chunk in iter_raw_chunks(path):
            buffer.extend(chunk)
            while True:
                index = buffer.find(b'\n')
                if index < 0:
                    break
                line = bytes(buffer[:index])
                del buffer[: index + 1]
                try:
                    r = json.loads(line)
                except (ValueError, UnicodeDecodeError, RecursionError):
                    continue
                if isinstance(r, dict) and isinstance(r.get('power'), list) and isinstance(r.get('metadata', {}), dict):
                    record = r
    except OSError:
        pass
    return record


def _gzip_record_at_end(path, size):
    window = min(size, GZIP_TAIL_WINDOW)
    if window <= 0:
        return None
    try:
        with path.open('rb') as stream:
            stream.seek(size - window)
            data = stream.read(window)
    except OSError:
        return None
    position = len(data)
    attempts = 0
    while attempts < 512:
        position = data.rfind(GZIP_TAIL_MAGIC, 0, position)
        if position < 0:
            break
        attempts += 1
        decoded = _decompress_gzip_tail(data[position:])
        if decoded:
            record = _complete_record_bytes(decoded)
            if record is not None:
                return record
    return _gzip_record_streaming(path)


def _gzip_record_at_end_cached(path):
    try:
        stat = path.stat()
        key = str(path.absolute())
        signature = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
    except OSError:
        return None
    with GZIP_TAIL_LOCK:
        cached = GZIP_TAIL_CACHE.get(key)
        if cached is not None and cached[0] == signature:
            GZIP_TAIL_CACHE.move_to_end(key)
            return cached[1]
    record = _gzip_record_at_end(path, stat.st_size)
    with GZIP_TAIL_LOCK:
        GZIP_TAIL_CACHE[key] = (signature, record)
        GZIP_TAIL_CACHE.move_to_end(key)
        while len(GZIP_TAIL_CACHE) > 64:
            GZIP_TAIL_CACHE.popitem(last=False)
    return record


def _first_raw_record(path):
    lines = iter_raw_byte_lines(path)
    try:
        line = next(lines, None)
    except OSError:
        line = None
    finally:
        lines.close()
    if line and line.endswith(b'\n'):
        try:
            return json.loads(line)
        except (ValueError, UnicodeDecodeError, RecursionError):
            pass
    return None


def record_at_end(path):
    try:
        path = raw_path(path)
        if path.suffix.lower() == '.gz':
            return _gzip_record_at_end_cached(path)
        with path.open('rb') as f:
            size = path.stat().st_size
            f.seek(max(0, size - 2 * 1024 * 1024))
            raw = f.read(2 * 1024 * 1024)
        return _complete_record_bytes(raw)
    except OSError:
        return None


def number(value, low, high, label, integer=False):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not low <= value <= high
        or (integer and int(value) != value)
    ):
        raise ValueError('{} must be {}–{}'.format(label, low, high))
    return int(value) if integer else value


SCHEDULE_FIELDS = ('start_at', 'start_in_s', 'repeat_count', 'repeat_every_s', 'max_late_s')
SCHEDULE_KEYS = {
    'queued_utc',
    'not_before',
    'max_late_s',
    'timeout_s',
    'series',
    'occurrence',
    'repeat_count',
    'repeat_every_s',
}


def scan_arguments(payload, now=None):
    """Typed scan settings (and an optional schedule) -> queue.sh arguments."""
    if not isinstance(payload, dict):
        raise ValueError('Unknown scan fields')
    args = acquisition_arguments({k: v for k, v in payload.items() if k not in SCHEDULE_FIELDS})
    schedule = {k: payload[k] for k in SCHEDULE_FIELDS if k in payload}
    return args + schedule_arguments(schedule, int(args[args.index('--seconds') + 1]), now)


def schedule_arguments(plan, duration, now=None):
    """start_at is wall time on this Mac (YYYY-MM-DDTHH:MM); the runner starts the request then, or every
    repeat_every_s seconds for repeat_count occurrences. max_late_s skips a start that cannot happen in time."""
    now = time.time() if now is None else now
    start = None
    if plan.get('start_at') not in (None, ''):
        text = plan['start_at']
        if not isinstance(text, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?', text):
            raise ValueError('Start time must be YYYY-MM-DDTHH:MM')
        try:
            local = datetime.datetime.fromisoformat(text)
        except ValueError:
            raise ValueError('Start time does not exist') from None
        start = local.timestamp()  # naive: this computer's local time zone
        if datetime.datetime.fromtimestamp(start).replace(second=0) != local.replace(second=0):
            raise ValueError('Start time falls in a daylight-saving gap')
    if plan.get('start_in_s') is not None:
        if start is not None:
            raise ValueError('Choose a start time or a delay, not both')
        start = now + number(plan['start_in_s'], 0, 31 * 86400, 'Start delay', True)
    count = number(plan.get('repeat_count', 1), 1, 1000, 'Occurrences', True)
    args = []
    if start is not None:
        if start < now - 60:
            raise ValueError('Start time is in the past')
        if start > now + 31 * 86400:
            raise ValueError('Start time is more than 31 days ahead')
        args += ['--at', '@{}'.format(int(start))]
    if count > 1:
        every = number(plan.get('repeat_every_s'), 600, 7 * 86400, 'Repeat interval', True)
        if every < duration:
            raise ValueError('Repeat interval must be at least the scan duration')
        args += ['--repeat', str(count), '--every', str(every)]
    if plan.get('max_late_s') is not None:
        if not args:
            raise ValueError('Allowed delay needs a start time or repetition')
        args += ['--max-late', str(number(plan['max_late_s'], 60, 7 * 86400, 'Allowed delay', True))]
    return args


SCAN_FIELDS = {
    'duration_s',
    'device',
    'workflow',
    'antenna',
    'input',
    'rate_msps',
    'gain',
    'plan',
    'bands',
    'dither_khz',
    'dwell_s',
    'range_mhz',
    'bladerf_job',
}
LONG_WORKFLOWS = ('satellite', 'hopscan')  # acquisitions that may run up to 4 h


def dwell_text(value):
    """Seconds per hop as the request string ('0.25', '0.5', '1', '2')."""
    from soapypower.bandplan import DWELLS

    text = '{:g}'.format(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else value
    if text not in DWELLS:
        raise ValueError('Dwell must be 0.25, 0.5, 1 or 2 s per hop')
    return text


def scan_plan(payload):
    """(workflow, bandplan plan, dwell s, duration s, gain) of a satellite or hop-scan payload; None for others."""
    from soapypower import bandplan

    workflow = payload.get('workflow', 'satellite')
    if payload.get('device', 'b200') != 'b200' or workflow not in LONG_WORKFLOWS:
        return None
    defaults = (
        bandplan.FOCUSED_DEFAULTS if workflow == 'satellite' and payload.get('plan') in bandplan.FOCUSED_TARGETS else {}
    )
    rate = number(payload.get('rate_msps', defaults.get('rate_msps', 2)), 2, 8, 'Sample rate', True)
    if rate not in bandplan.RATES:
        raise ValueError('Sample rate must be 2, 4 or 8 MS/s')
    dwell = dwell_text(payload.get('dwell_s', defaults.get('dwell_s', 0.5)))
    if workflow == 'hopscan':
        p = bandplan.hopscan_plan(payload.get('range_mhz', '140-150'), rate)
    else:
        name = payload.get('plan', 'sat-full')
        if name not in bandplan.PLANS:
            raise ValueError('Invalid satellite plan')
        bands = payload.get('bands') if name == 'custom' else None
        if name != 'custom' and payload.get('bands') not in (None, ''):
            raise ValueError('Custom bands need the custom band plan')
        p = bandplan.build(
            name,
            rate,
            number(payload.get('dither_khz', defaults.get('dither_khz', 300)), 0, 9999, 'LO dither', True),
            bands,
        )
    return p, float(dwell)


def acquisition_arguments(payload):
    if not isinstance(payload, dict) or set(payload) - SCAN_FIELDS:
        raise ValueError('Unknown scan fields')
    device = payload.get('device', 'b200')
    workflow = payload.get('workflow', 'satellite')
    antenna = payload.get('antenna', 'RX2')
    load = payload.get('input', 'antenna')
    if device not in ('b200', 'bladerf') or workflow not in ('satellite', 'hopscan', 'fullrange', 'baseline', 'suite'):
        raise ValueError('Unsupported device or workflow')
    if antenna not in ('RX2', 'TX/RX') or load not in ('antenna', 'terminated'):
        raise ValueError('Invalid RF input')
    longest = 14400 if device == 'b200' and workflow in LONG_WORKFLOWS else 3600
    duration = number(payload.get('duration_s', 1800), 5, longest, 'Duration (s)', True)
    if any(k in payload for k in ('bands', 'range_mhz', 'dwell_s')) and (
        device != 'b200' or workflow not in LONG_WORKFLOWS
    ):
        raise ValueError('Bands, range and dwell apply to satellite and hop scans')
    if 'range_mhz' in payload and workflow != 'hopscan':
        raise ValueError('A frequency range applies to the hop scan')
    from soapypower import bandplan

    focused = workflow == 'satellite' and payload.get('plan') in bandplan.FOCUSED_TARGETS
    gain = payload.get('gain', bandplan.FOCUSED_DEFAULTS['gain'] if focused else 60)
    if gain != 'auto':
        gain = number(gain, 0, 76 if workflow == 'satellite' else 70, 'Gain')
    if device == 'bladerf' and workflow != 'fullrange':
        raise ValueError('bladeRF supports its survey workflow')
    if gain == 'auto' and workflow != 'satellite':
        raise ValueError('Automatic gain selection requires satellite scanning')
    args = [
        'scan',
        '--seconds',
        str(duration),
        '--device',
        device,
        '--antenna',
        antenna,
        '--input',
        load,
        '--gain',
        str(min(gain, 70) if gain != 'auto' else 20),
    ]
    if device == 'bladerf':
        job = payload.get('bladerf_job', 'dense-dc+survey')
        if job not in ('dense-dc', 'survey', 'survey-anchor', 'dense-dc+survey'):
            raise ValueError('Invalid bladeRF job')
        return args + ['--bladerf-job', job, '--procedure', 'fullrange']
    planned = scan_plan(payload)
    dwell = [] if planned is None or planned[1] == 0.5 else ['--dwell', dwell_text(planned[1])]
    if workflow == 'satellite':
        p = planned[0]
        args += ['--superscan', '1', '--superscan-plan', p['preset']]
        if p['preset'] == 'custom':
            args += ['--superscan-bands', p['spec']]
        args += [
            '--superscan-rate',
            str(int(p['sample_rate_hz'] / 1e6)),
            '--superscan-dither',
            str(int(p.get('dither_hz', 0) / 1e3)),
            '--superscan-gain',
            str(gain),
        ] + dwell
    elif workflow == 'hopscan':
        p = planned[0]
        args += ['--hopscan', '1']
        if p['range'] != '140-150':
            args += ['--hopscan-range', p['range']]
        if p['sample_rate_hz'] != 2e6:
            args += ['--hopscan-rate', str(int(p['sample_rate_hz'] / 1e6))]
        args += dwell
    else:
        args += ['--procedure', workflow]
    return args


def pid_alive(pid):
    """POSIX liveness probe (signal 0); a process of another user still counts as alive."""
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def result_fields(text):
    """RESULT=…;SESSION=…;… as written by run_session.sh (last value wins)."""
    fields = {}
    for part in (text if isinstance(text, str) else '').split(';'):
        key, sep, value = part.partition('=')
        if sep and re.fullmatch(r'[A-Z_]{1,32}', key):
            fields[key] = value
    return fields


def request_kind(r):
    """Readable summary of a queued request plist."""
    if r.get('gui'):
        return 'Workspace {}'.format(r['gui'])
    if r.get('reanalyze'):
        return 'Report for {}'.format(r['reanalyze'])
    if r.get('runner_update') == 1:
        return 'Runner update'
    if r.get('satdb_refresh') == 1:
        return 'Satellite database refresh'
    if r.get('mode') in ('probe', 'setup'):
        return 'Receiver {} ({})'.format(r['mode'], r.get('device', 'b200'))
    seconds = r.get('scan_seconds')
    length = (
        '{} min'.format(round(seconds / 60, 1)) if isinstance(seconds, int) and not isinstance(seconds, bool) else ''
    )
    if r.get('superscan') == 1:
        from soapypower.bandplan import LABELS

        gain = r.get('superscan_gain', 'auto')
        plan = r.get('superscan_plan', 'sat-full')
        bands = r.get('superscan_bands') if plan == 'custom' else None
        name = 'Custom {} MHz'.format(str(bands)[:60]) if bands else LABELS.get(plan, str(plan))
        return 'Satellite scan · {} · {} · gain {} · {} MS/s'.format(length, name, gain, r.get('superscan_rate', 8))
    if r.get('hopscan') == 1:
        return '{} MHz hop scan · {}{}'.format(
            str(r.get('hopscan_range', '140-150')).replace('-', '–'),
            length,
            ' · {} MS/s'.format(r['hopscan_rate']) if r.get('hopscan_rate') not in (None, '2') else '',
        )
    if r.get('device') == 'bladerf':
        return 'bladeRF {} · {}'.format(r.get('bladerf_job', 'survey'), length)
    return '{} · {}'.format(
        {'fullrange': 'Full-range survey', 'baseline': 'Baseline captures'}.get(
            r.get('procedure'), '100–300 MHz suite'
        ),
        length,
    )


def stop_text(fields):
    """'Aborted from the GUI at 13:49:31 UTC after 22.8 of 30 min; accepted data kept; report ready'."""
    who = {'gui': 'Aborted from the GUI', 'runner': 'Stopped by the runner'}.get(fields.get('BY'), 'Stopped on request')
    at = fields.get('AT', '')
    at = ' at {} UTC'.format(at[11:19]) if re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d.*', at) else ''
    try:
        kept, wanted = float(fields['KEPT_S']), float(fields['REQ_S'])
        span = ' after {:.1f} of {:.0f} min'.format(kept / 60, wanted / 60)
    except (KeyError, ValueError):
        span = ''
    report = fields.get('REPORT')
    tail = (
        '; report ready'
        if report == '0'
        else '; report generation failed'
        if report not in (None, '', 'skipped')
        else ''
    )
    return who + at + span + '; accepted data kept' + tail


FAILURE_HINTS = (
    (
        'partial_deadline',
        ' (the time limit cut the last record; the records before it are kept and analysed — timed workbench '
        'captures now finish the record in flight)',
    ),
    ('headroom rejected', ' (the signal came too close to full scale: lower the gain or use auto)'),
    ('read failed or timed out', ' (USB read timeout: check the cable and hub, then retry)'),
    (
        'native_chain_required',
        ' (the selected receiver module did not expose the native telemetry chain; use a patched SoapyUHD module)',
    ),
)


def failure_hint(reason):
    return next((hint for key, hint in FAILURE_HINTS if key in reason), '')


RECEIVER_FAULTS = ('missing_packages:', 'no_b200_stack', 'venv_failed', 'pip_failed')


def resolve_receiver_failures(jobs):
    """Mark receiver-stack failures cleared by a later successful setup, probe or recorded scan (jobs newest first)."""
    cleared = None
    for job in jobs:
        fields = result_fields(job.get('result'))
        if job.get('outcome') == 'ok' and (job.get('mode') in ('setup', 'probe') or fields.get('SESSION')):
            cleared = job.get('id')
        elif cleared and job.get('outcome') == 'failed' and fields.get('RESULT', '').startswith(RECEIVER_FAULTS):
            job['resolved_by'] = cleared
            job['message'] = '{} Resolved by {}.'.format(job.get('message') or '', cleared).strip()
    return jobs


def resolve_report_failures(jobs):
    """Annotate old report failures after a later successful report for the same session.

    Keep original exit codes and outcomes for audit; only the active alert is
    resolved. Compare recorded times rather than status-file modification order.
    """

    def instant(job, key):
        try:
            value = datetime.datetime.fromisoformat(job.get(key, '').replace('Z', '+00:00'))
            return value.timestamp() if value.tzinfo is not None else None
        except (ValueError, TypeError, AttributeError):
            return None

    successes = {}
    for job in jobs:
        fields = result_fields(job.get('result'))
        session = fields.get('SESSION')
        success = fields.get('RESULT') == 'reanalyze_0' or fields.get('REPORT') == '0'
        when = instant(job, 'started_utc')
        if session and success and job.get('outcome') == 'ok' and when is not None:
            if session not in successes or when > successes[session][0]:
                successes[session] = (when, job.get('id'))
    for job in jobs:
        fields = result_fields(job.get('result'))
        result = fields.get('RESULT', '')
        report_failed = fields.get('REPORT') not in (None, '', '0', 'skipped')
        acquired = result in ('superscan_exit_0', 'hopscan_exit_0', 'superscan_stopped', 'done')
        failed = (result.startswith('reanalyze_') and result != 'reanalyze_0') or (report_failed and acquired)
        later = successes.get(fields.get('SESSION'))
        ended = instant(job, 'finished_utc')
        if failed and job.get('outcome') == 'failed' and later and ended is not None and later[0] >= ended:
            job['resolved_by'] = later[1]
            job['message'] = '{} Report recovered by {}.'.format(job.get('message') or '', later[1]).strip()
    return jobs


def job_summary(job):
    """(outcome, message) for a runner status: ok | failed | running | cancelled | expired | interrupted | rejected."""
    state = job.get('state') if isinstance(job.get('state'), str) else 'invalid'
    fields = result_fields(job.get('result'))
    result = fields.get('RESULT', '')
    if state == 'running':
        phase = job.get('phase')
        if phase == 'stopping':
            return 'stopping', 'Stopping RX; preserving accepted records before report generation'
        if phase in ('reporting', 'finalizing'):
            kept = job.get('credited_seconds')
            prefix = 'RX stopped; ' if job.get('stop_acknowledged') else 'RX closed; '
            credit = ('{:.1f} min accepted; '.format(kept / 60)) if finite(kept) else ''
            return phase, prefix + credit + (
                'building partial report'
                if phase == 'reporting' and job.get('stop_acknowledged')
                else 'building report'
                if phase == 'reporting'
                else 'finalizing saved results'
            )
        if phase == 'paused':
            return 'paused', 'RX paused; runner reservation retained'
        return (
            'running',
            'Preparing receiver / calibration'
            if phase == 'setup'
            else 'Receiving'
            if phase == 'acquiring'
            else 'Running',
        )
    if state != 'finished':
        default = {
            'rejected': 'Request rejected',
            'cancelled': 'Cancelled before it started',
            'expired': 'Not started: the scheduled time had passed',
            'interrupted': 'Interrupted',
        }
        return (state if state in default else 'failed'), str(job.get('reason') or default.get(state, 'Unknown state'))
    code = job.get('exit')
    if job.get('stop') == 'cancelled':
        # the graceful stop did not apply (e.g. the report was being built): say what is left
        if result == 'terminated':
            return 'cancelled', 'Cancelled while running' + (
                '; accepted data kept, report incomplete (use Generate report)'
                if fields.get('PHASE') == 'report'
                else '; accepted data kept'
                if 'SESSION' in fields
                else ''
            )
        return 'cancelled', 'Cancelled while running' + (
            '; accepted data and report kept' if 'SESSION' in fields else ''
        )
    usb = fields.get('USB', '')
    holders = fields.get('HOLDERS', 'none')
    text = None
    stopped = False
    if result == 'no_b200_stack':
        if usb in ('', 'absent'):
            text = 'B200 not found on USB. Check the USB cable, hub and power, then use Probe receiver.'
        else:
            text = 'B200 is on USB ({}) but UHD could not open it. Close other SDR programs or replug it.'.format(usb)
        if holders not in ('', 'none'):
            text += ' Possible holders: {}.'.format(holders)
    elif result.startswith('missing_packages:'):
        text = 'Python packages missing ({}). Queue a receiver setup.'.format(result.split(':', 1)[1].strip() or '?')
    elif result == 'low_disk':
        text = 'Not started: only {} MB free on the sessions disk'.format(fields.get('FREE_MB', '?')) + (
            ' ({} MB needed with the reserve).'.format(fields['NEED_MB']) if fields.get('NEED_MB') else '.'
        )
    elif result == 'hopscan_plan_failed':
        text = 'The hop-scan range was rejected; nothing was recorded.'
    elif result == 'superscan_gain_unqualified':
        reason = fields.get('REASON')
        text = (
            'Gain calibration did not qualify a gain ({}); nothing was recorded.'.format(reason) + failure_hint(reason)
            if reason
            else 'No gain passed the headroom and burst-reserve check; nothing was recorded.'
        )
    elif result == 'superscan_plan_failed':
        text = 'The satellite band plan could not be built.'
    elif result == 'terminated':
        text = 'Stopped by the runner' + (
            ' during report generation; accepted data kept, report incomplete (use Generate report)'
            if fields.get('PHASE') == 'report'
            else ' during acquisition'
            if fields.get('PHASE') == 'capture'
            else ''
        )
    elif result == 'superscan_stopped' or result == 'superscan_exit_130':
        # The supervisor honoured a stop request (GUI Abort, queue cancel, runner limit): accepted data is kept.
        stopped = True
        text = stop_text(fields)
    elif result == 'superscan_interrupted':
        text = 'Acquisition interrupted by a signal (no stop request); accepted data kept' + (
            '; report ready' if fields.get('REPORT') == '0' else ''
        )
    elif re.fullmatch(r'(superscan|hopscan)_exit_\d+', result):
        rc, report = result.rsplit('_', 1)[1], fields.get('REPORT')
        text = (
            'Completed; report ready'
            if rc == '0' and report == '0'
            else 'Completed; report generation failed'
            if rc == '0'
            else 'Acquisition ended with exit {}'.format(rc)
        )
    elif fields.get('GAIN_USED') and (result == 'done' or result.startswith('partial')):
        # full-range survey: features-on backs its gain off after headroom rejections
        text = (
            'Completed' if result == 'done' else 'Incomplete ({} failed)'.format(result.split(':', 1)[-1].strip())
        ) + (
            '; gain backed off from {} to {} dB after headroom rejections'.format(
                fields.get('GAIN_REQUESTED'), fields['GAIN_USED']
            )
            if fields['GAIN_USED'] != fields.get('GAIN_REQUESTED')
            else ''
        )
    elif result.startswith('expert_'):
        what = result[len('expert_') :]
        text = {
            'finished': 'Workbench job finished',
            'failed': 'Workbench capture failed',
            'aborted': 'Workbench job aborted',
            'report_failed': 'Workbench capture finished; its report failed',
        }.get(what, 'Workbench: ' + what.replace('_', ' '))
        reason = fields.get('REASON') or job.get('expert_error')
        if reason:
            text += ': ' + reason + failure_hint(reason)
    elif result == 'reanalyze_missing_analysis_dependencies':
        text = 'Report could not start: no Python environment with the required report packages; regenerate after repairing the report environment'
    elif result.startswith('reanalyze_'):
        text = 'Report regenerated' if result == 'reanalyze_0' else 'Report generation failed ({})'.format(result)
    elif result in ('probe_ok', 'setup_ok'):
        text = 'Receiver ready: B200 {}'.format(fields.get('SERIAL', '')).strip()
    elif result in ('gui_started', 'gui_running'):
        text = 'Workspace at {}'.format(fields.get('URL', ''))
    elif result == 'runner_update_scheduled':
        text = 'Runner update installed; launchd reloads it when idle'
    elif result:
        text = result.replace('_', ' ')
    if job.get('stop') == 'timeout':
        limit = job.get('timeout_s')
        return 'failed', 'Stopped at the {} time limit'.format('{} s'.format(limit) if limit else 'run') + (
            '; ' + text if text else ''
        )
    if stopped:
        return 'cancelled', text
    ok = code == 0
    return ('ok' if ok else 'failed'), text or ('Finished' if ok else 'Exit {}'.format(code))


class Control:
    def __init__(self, repo, sessions, queue=None, cancel=None):
        self.repo = Path(repo).resolve()
        self.cancel_override = cancel
        self.kind_cache = {}
        self.cache_lock = threading.Lock()
        self.sessions = Path(sessions).resolve()
        self.queue_override = queue
        self.token = secrets.token_urlsafe(32)
        self.lock = threading.RLock()
        self.action_lock = threading.Lock()
        self.radio_decode_lock = threading.Lock()
        self.last_queue = 0.0
        self.history = OrderedDict()
        self.health = (0, False)
        self.ready_reason = 'Runner not checked'
        self.report_cache = OrderedDict()
        self.visual_cache = OrderedDict()
        self.atlas_cache = OrderedDict()
        from soapypower.session_store import Store

        self.store = Store(self)
        self.responses = OrderedDict()
        self.snapshot_lock = threading.Lock()
        self.snapshot_cache = (0, None)
        self.instance_id = uuid.uuid4().hex
        from soapypower.gui_trace import TraceLog

        self.traces = TraceLog()
        from soapypower.satellites import SatelliteService

        self.satellites = SatelliteService(self.repo, self.sessions)
        from soapypower.terrain import TerrainService

        self.terrain = TerrainService(self.repo, self.sessions)
        from soapypower.map_context import MapContext

        self.map_context = MapContext(self.sessions)

    def satellite_view(self, query):
        from soapypower.satellites import instant

        low = number(float(query.get('lo_mhz', ['100'])[0]), 1, 10000, 'Satellite frequency minimum') * 1e6
        high = number(float(query.get('hi_mhz', ['6000'])[0]), 1, 10000, 'Satellite frequency maximum') * 1e6
        if high <= low:
            raise ValueError('Satellite frequency range must be ascending')
        seconds = number(float(query.get('seconds', ['7200'])[0]), 60, 7200, 'Prediction horizon', True)
        focus = query.get('norad', [None])[0]
        if focus is not None:
            focus = number(float(focus), 1, 1000000000, 'Satellite NORAD number', True)
        name = query.get('session', [None])[0] or None
        frame_time = None
        if name:
            detail = self.detail(name)
            stop = mapping(detail.get('live')).get('stop')
            if stop:
                frame_time = instant(stop)
                start = mapping(detail.get('live')).get('start')
                if start:
                    first = instant(start)
                    if first <= frame_time:
                        frame_time = (first + frame_time) / 2
        value = self.satellites.snapshot(
            dict(
                session=name,
                lo_hz=low,
                hi_hz=high,
                seconds=seconds,
                frame_time=frame_time,
                norad=focus,
                frame_lo_hz=1e6,
                frame_hi_hz=10e9,
            )
        )
        value['refresh'] = self.satellites.refresh_status()
        from soapypower import external_sources

        value['sources'] = external_sources.status(self.sessions)
        value['space_weather'] = external_sources.conditions(self.sessions, time.time() - 86400, time.time())
        return value

    def horizon_action(self, data):
        """Publish, recompute or remove the azimuth mask stored with the observer (sessions/qth.json)."""
        from soapypower import horizon, terrain
        from soapypower.gui_service import file_lock

        fields = {
            'refresh': {'params'},
            'download': {'params'},
            'apply': {'params'},
            'manual': {'sectors'},
            'grid': {'el_deg', 'label'},
            'clear': set(),
        }
        action = data.get('action')
        if action not in fields or not set(data) <= fields[action] | {'action', 'min_elevation_deg'}:
            raise ValueError('Unknown horizon action or field')
        floor = data.get('min_elevation_deg')
        if floor is not None:
            number(floor, 0, 90, 'min_elevation_deg')
        if action in ('refresh', 'download', 'apply'):
            settings = data.get('params') or {}
            if not isinstance(settings, dict):
                raise ValueError('Terrain parameters must be an object')
            return self.terrain.start(action, settings, None if action == 'download' else floor)
        try:
            with file_lock(self.sessions / terrain.LOCK, blocking=False):
                pass
        except BlockingIOError:
            raise ValueError('A terrain job is running; wait for it before changing the mask') from None
        qth = terrain.observer_position(self.sessions)
        if action == 'manual':
            sectors = data.get('sectors')
            profile = horizon.sectors_profile(sectors)
            value = horizon.build('manual', profile, qth, params=dict(sectors=[float(v) for v in sectors]))
        elif action == 'grid':
            series = horizon._series(data.get('el_deg'), *horizon.EL_RANGE, 'el_deg')
            label = data.get('label')
            if label is not None and (not isinstance(label, str) or len(label) > 120):
                raise ValueError('Grid label must be at most 120 characters')
            value = horizon.build('grid', series, qth, label='Imported grid horizon' + (': ' + label if label else ''))
        else:
            value = None
        stored = horizon.store(self.sessions, value, floor)
        return dict(state='saved', mask=horizon.public(stored))

    def satellite_observer(self, data):
        if set(data) != {'lat_deg', 'lon_deg', 'alt_m', 'min_elevation_deg'}:
            raise ValueError('Expected WGS84 latitude, longitude, altitude and elevation mask')
        for key, low, high in [
            ('lat_deg', -90, 90),
            ('lon_deg', -180, 180),
            ('alt_m', -500, 10000),
            ('min_elevation_deg', 0, 90),
        ]:
            number(data[key], low, high, key)
        from soapypower.horizon import update_qth

        update_qth(self.sessions, lambda previous: dict(previous, **data))
        return dict(state='saved', scope='Local observer; coordinates are never sent in satellite API requests')

    def ready(self):
        if self.queue_override:
            return True
        if time.monotonic() - self.health[0] < 15:
            return self.health[1]
        ok = False
        self.ready_reason = 'A macOS launch agent is required for acquisition'
        if sys.platform == 'darwin' and (self.repo / 'tools/macos_runner/queue.sh').is_file():
            try:
                result = subprocess.run(
                    [
                        'launchctl',
                        'print',
                        'gui/{}/no.djayuffe.soapy-power-runner'.format(getattr(os, 'getuid', int)()),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=2,
                )
                if result.returncode == 0:
                    paths = {
                        key: re.search(r'(?m)^\s*' + key + r' => (.+)$', result.stdout)
                        for key in ('SPR_REPO', 'SPR_SESSIONS')
                    }
                    ok = (
                        all(paths.values())
                        and Path(paths['SPR_REPO'].group(1).strip().strip('"')).resolve() == self.repo
                        and Path(paths['SPR_SESSIONS'].group(1).strip().strip('"')).resolve() == self.sessions
                    )
                    self.ready_reason = (
                        'Runner available' if ok else 'Loaded runner watches a different checkout or session directory'
                    )
                else:
                    self.ready_reason = 'The scan launch agent is not loaded'
            except (OSError, subprocess.TimeoutExpired):
                self.ready_reason = 'Could not query the scan launch agent'
        self.health = (time.monotonic(), ok)
        return ok

    def session(self, name):
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise ValueError('Invalid session name')
        p = self.sessions / name
        if p.is_symlink() or p.resolve().parent != self.sessions or not p.is_dir():
            raise ValueError('Session not found')
        return p

    def child(self, folder, name):
        p = folder / str(name)
        return p if p.resolve().parent == folder.resolve() else None

    def report_revision(self, folder):
        """Cheap publication identity: report replacement must invalidate an open viewer."""
        stamps = []
        names = ('.',) if folder.name.startswith('expert-') else ()
        for name in names + (
            'analysis',
            'report',
            'analysis/bundle-manifest.json',
            'report/bundle-manifest.json',
            'analysis/index.html',
            'report/index.html',
            'analysis/capture-summary.json',
        ):
            path = folder / name
            try:
                resolved = path.resolve()
                if resolved.is_relative_to(folder.resolve()):
                    stat = path.stat()
                    stamps.append((name, str(resolved), stat.st_mtime_ns, stat.st_size))
            except (OSError, RuntimeError):
                continue
        return hashlib.sha256(json.dumps(stamps).encode()).hexdigest()[:20]

    def report_publication(self, name):
        folder = self.session(name)
        for directory in ('analysis', 'report'):
            path = folder / directory / 'bundle-manifest.json'
            try:
                if not path.resolve().is_relative_to(folder.resolve()):
                    continue
                stat = path.stat()
                signature = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
                key = 'publication:' + str(path)
                with self.lock:
                    cached = self.report_cache.get(key)
                    if cached is None or cached[0] != signature:
                        manifest = json_file(path, {}) or {}
                        public = {
                            key: manifest[key]
                            for key in (
                                'version',
                                'status',
                                'generation_id',
                                'started_utc',
                                'created_utc',
                                'build_duration_s',
                                'output_files',
                                'output_bytes',
                            )
                            if key in manifest
                        }
                        cached = (signature, public)
                        self.report_cache[key] = cached
                        while len(self.report_cache) > 32:
                            self.report_cache.popitem(last=False)
                return dict(session=name, directory=directory, **cached[1])
            except (OSError, RuntimeError):
                continue
        return dict(session=name, status='unavailable')

    def report_link(self, folder):
        for rel in (
            'analysis/index.html',
            'report/index.html',
            'analysis/superscan_analysis.pdf',
            'analysis/hopscan_analysis.pdf',
            'report/report.pdf',
            'analysis/full-analysis.pdf',
            'analysis/bladerf_analysis.pdf',
        ):
            p = folder / rel
            if p.is_file() and p.resolve().is_relative_to(folder.resolve()):
                return '/files/{}/{}'.format(quote(folder.name), rel)
        return None

    def building(self, folder):
        from soapypower.filelock import held

        try:
            return held(folder / ('.report.lock' if folder.name.startswith('fullrange-') else '.analysis.lock'))
        except OSError:
            return False

    def item(self, folder):
        if folder.name.startswith('expert-'):
            from soapypower.gui_jobs import job_detail

            job = job_detail(self.sessions, folder.name)
            inventory = job.get('capture_report', {}).get('attempts', [])
            records = sum(x.get('all_guards_passed', 0) for x in inventory) if inventory else None
            return dict(
                id=folder.name,
                status=job['state'],
                requested_s=job.get('requested_seconds'),
                credited_s=None,
                records=records,
                attempts=len(job.get('attempts', [])),
                recoveries=0,
                report_url=self.report_link(folder),
                observatory_url=self.observatory_link(folder),
                report_revision=self.report_revision(folder),
                rate_hz=None,
                centers=None,
                modified=folder.stat().st_mtime,
                expert=True,
            )
        capture = json_file(folder / 'captures.json', {}) or {}
        report = {}
        for filename in (
            'analysis/summary.json',
            'analysis/superscan_summary.json',
            'report/summary.json',
            'analysis/bladerf_summary.json',
        ):
            path = folder / filename
            try:
                signature = (path.stat().st_mtime_ns, path.stat().st_size)
                with self.lock:
                    cached = self.report_cache.get(str(path))
                    if cached is None or cached[0] != signature:
                        summary = json_file(path, {}) or {}
                        summary = {
                            key: summary[key]
                            for key in ('records', 'credited_scan_s', 'sample_rate_hz')
                            if key in summary
                        }
                        cached = (signature, summary)
                        self.report_cache[str(path)] = cached
                        while len(self.report_cache) > 32:
                            self.report_cache.popitem(last=False)
                report = cached[1]
                if report:
                    break
            except OSError:
                pass
        cfg = json_file(folder / 'bands.json', {}) or {}
        link = self.report_link(folder)
        atlas = self.atlas_source(folder)
        recorded_status = capture.get('status', 'saved')
        status = recorded_status if isinstance(recorded_status, str) else 'invalid'
        alive = self.supervisor_alive(folder, capture) if status in ('running', 'paused') else None
        if alive is False:
            status = 'interrupted'
        if status not in ('running', 'paused') and self.building(folder):
            status = 'reporting'
        elif status not in ('running', 'paused') and any(
            (folder / name).is_file() for name in ('analysis-failure.txt', 'report-failure.txt')
        ):
            status = 'report_failed'
        return dict(
            id=folder.name,
            status=status,
            requested_s=capture.get('requested_seconds'),
            credited_s=capture.get('credited_seconds', report.get('credited_scan_s')),
            records=(
                report.get('records')
                if finite(report.get('records'))
                else sum(x.get('records', 0) for x in objects(capture.get('captures')) if finite(x.get('records')))
                if 'captures' in capture
                else None
            ),
            recorded_status=recorded_status,
            supervisor_alive=alive,
            attempts=len(objects(capture.get('attempts'))),
            recoveries=sum(x.get('failure_class') == 'transport' for x in objects(capture.get('attempts'))),
            report_url=link,
            observatory_url=self.observatory_link(folder),
            report_revision=self.report_revision(folder),
            rate_hz=cfg.get('sample_rate_hz', report.get('sample_rate_hz')),
            centers=len(cfg.get('centers_hz') or []) if isinstance(cfg.get('centers_hz'), list) else 0 or None,
            modified=folder.stat().st_mtime,
            atlas=atlas is not None,
            atlas_mtime=atlas[1] if atlas else None,
        )

    def atlas_source(self, folder):
        """(path, mtime) of the session synthesis atlas inside the published report, or None."""
        analysis = folder / 'analysis'
        try:
            root = analysis.resolve()
            for name in ATLAS_FILES:
                p = (analysis / 'synthesis' / name).resolve()
                if root.is_relative_to(folder.resolve()) and p.is_relative_to(root) and p.is_file():
                    return p, p.stat().st_mtime
        except (OSError, RuntimeError):
            pass
        return None

    def waterfalls(self, name):
        """Interactive waterfall pages (one per band) published inside a session, for the console's Waterfall view."""
        from soapypower.waterfall_view import list_waterfalls

        folder = self.session(name)
        return dict(session=name, waterfalls=list_waterfalls(folder), reportable=bool(self.report_link(folder)))

    def atlas(self, name):
        """The run-level atlas of a session (tools/session_synthesis.py) as one JSON reply for the console.

        Reads atlas.json, or the data embedded in atlas.html for reports made before atlas.json existed, together
        with the synthesis summary. The encoded reply is cached by file signature; the console fetches it once per
        session and report generation, never per poll."""
        folder = self.session(name)
        found = self.atlas_source(folder)
        if not found:
            reason = (
                'The report predates the session synthesis: generate the report again to build the atlas.'
                if self.report_link(folder)
                else 'No report yet: the atlas is built with the report after the scan.'
            )
            return json.dumps(dict(available=False, session=name, reason=reason)).encode()
        path, _ = found
        summary_path = path.with_name('synthesis.json')
        if not summary_path.resolve().is_relative_to(folder.resolve()):
            raise ValueError('Summary must stay inside the session')
        try:
            signature = (
                str(path),
                path.stat().st_mtime_ns,
                path.stat().st_size,
                summary_path.stat().st_mtime_ns if summary_path.is_file() else 0,
            )
        except OSError:
            signature = None
        with self.lock:
            cached = self.atlas_cache.get(name)
            if cached and cached[0] == signature:
                self.atlas_cache.move_to_end(name)
                return cached[1]
        try:
            if path.suffix == '.json':
                if path.stat().st_size > 64 * 1024 * 1024:
                    raise ValueError('Atlas exceeds 64 MiB response limit')
                data = json.loads(path.read_text(encoding='utf-8'))
            else:
                if path.stat().st_size > 64 * 1024 * 1024:
                    raise ValueError('Atlas exceeds 64 MiB response limit')
                match = re.search(r'const D = (\{.*?\});\nconst \$', path.read_text(encoding='utf-8'), re.S)
                if not match:
                    raise ValueError('no data block')
                data = json.loads(match.group(1).replace('<\\/', '</'))
            if (
                not isinstance(data, dict)
                or not finite(data.get('t0'))
                or not finite(data.get('t1'))
                or data['t1'] <= data['t0']
                or not isinstance(data.get('bands'), list)
            ):
                raise ValueError('not an atlas')
            if not all(
                isinstance(band, dict)
                and finite(band.get('lo_hz'))
                and finite(band.get('hi_hz'))
                and band['hi_hz'] > band['lo_hz']
                for band in data['bands']
            ):
                raise ValueError('Invalid atlas frequency bands')
            for key in ('points', 'parts', 'lines', 'events', 'tracks', 'passes'):
                if key in data and (
                    not isinstance(data[key], list) or not all(isinstance(row, dict) for row in data[key])
                ):
                    raise ValueError('Invalid atlas collection: ' + key)
        except (OSError, ValueError) as error:
            LOG.warning('atlas of %s unreadable: %s', name, error)
            return json.dumps(
                dict(
                    available=False, session=name, reason='The atlas file could not be read; generate the report again.'
                )
            ).encode()
        summary = json_file(summary_path, {}) or {}
        keep = {k: summary.get(k) for k in ('totals', 'sky', 'passes', 'link', 'orbits', 'lines', 'pages', 'files')}
        for section in ('totals', 'sky', 'passes', 'link', 'orbits', 'lines'):
            keep[section] = mapping(keep[section])
        for big in ('n', 'k', 'az_edges', 'el_edges'):
            mapping(keep.get('sky')).pop(big, None)
        for big in ('gain_map_db', 'counts', 'az_edges', 'el_edges'):
            mapping(keep.get('link')).pop(big, None)
        reply = dict(
            available=True,
            session=name,
            base='/files/{}/analysis/synthesis/'.format(quote(folder.name)),
            generated_unix=path.stat().st_mtime,
            standalone=(path.with_name('atlas.html')).is_file(),
            data=data,
            summary=keep,
        )
        body = json.dumps(clean_json(reply), allow_nan=False, separators=(',', ':')).encode()
        with self.lock:
            self.atlas_cache[name] = (signature, body)
            while len(self.atlas_cache) > 4:
                self.atlas_cache.popitem(last=False)
        return body

    def catalog(self):
        folders = []
        try:
            for path in self.sessions.iterdir():
                try:
                    if (
                        path.is_dir()
                        and not path.is_symlink()
                        and path.name not in ('bladerf-stack', 'bladerf-profile')
                        and NAME.fullmatch(path.name)
                        and path.resolve().parent == self.sessions
                        and path.name.startswith(
                            (
                                'superscan-',
                                'hopscan-',
                                'fullrange-',
                                'baseline-',
                                'bladerf-',
                                'suite-',
                                'okt-',
                                'expert-',
                                'doppler-archive-',
                            )
                        )
                    ):
                        folders.append((path.stat().st_mtime, path))
                except OSError:
                    continue
        except OSError:
            return []
        result = []
        for _, path in sorted(folders, reverse=True)[:1000]:
            try:
                result.append(dict(self.item(path), **session_metadata(path)))
            except (OSError, TypeError, ValueError, AttributeError) as error:
                LOG.warning('Cannot inspect session %s: %s', path.name, error)
        return result

    def jobs(self, enrich=True):
        files = []
        for path in (self.sessions / 'status').glob('*.json'):
            try:
                if not path.is_symlink() and path.stat().st_size <= 65536:
                    files.append((path.stat().st_mtime, path))
            except OSError:
                continue
        jobs = [x for _, p in sorted(files, reverse=True)[:30] if isinstance((x := json_file(p)), dict)]
        for job in jobs if enrich else ():
            self.expert_reason(job)
            self.job_phase(job)
            job['outcome'], job['message'] = job_summary(job)
            job['kind'] = self.request_kind_of(job.get('id'))
            session = result_fields(job.get('result')).get('SESSION', '')
            name = job.get('session') or session.replace('\\', '/').rsplit('/', 1)[-1]
            job['session'] = (
                name
                if isinstance(name, str) and bool(name) and NAME.fullmatch(name) and (self.sessions / name).is_dir()
                else None
            )
        return resolve_report_failures(resolve_receiver_failures(jobs)) if enrich else jobs

    def job_phase(self, job):
        """Reconcile old runner records with durable capture state; never fake job completion."""
        if job.get('state') != 'running' or not isinstance(job.get('id'), str) or not NAME.fullmatch(job['id']):
            return
        name = job.get('session')
        if not name:
            heartbeat = json_file(self.sessions / 'runner.json', {}) or {}
            if heartbeat.get('request') != job.get('id') or heartbeat.get('pid') != job.get('pid'):
                return
            try:
                hint = Path((self.sessions / 'active-session').read_text(encoding='utf-8').strip()).resolve()
                folder = self.session(hint.name)
                if folder.resolve() != hint:
                    return
                request = folder / 'request.plist'
                if request.is_symlink() or request.stat().st_size > 16384:
                    return
                raw = request.read_bytes()
                if not any(
                    not p.is_symlink() and p.stat().st_size <= 16384 and p.read_bytes() == raw
                    for p in (self.sessions / 'queue/taken').glob(str(job['id']) + '-*.json')
                ):
                    return
                name = folder.name
            except (OSError, ValueError):
                return
        try:
            folder = self.session(name)
        except ValueError:
            return
        manifest = json_file(folder / 'captures.json', {}) or {}
        if manifest.get('supports_stop_request') is not True:
            return
        closed = manifest.get('status') in ('completed', 'cancelled', 'failed', 'interrupted') and not manifest.get(
            'current_attempt'
        )
        requested = (folder / 'stop-request.json').exists()
        job.update(
            session=folder.name,
            acquisition_closed=closed,
            stop_acknowledged=closed and manifest.get('status') == 'cancelled',
            credited_seconds=manifest.get('credited_seconds'),
            requested_seconds=manifest.get('requested_seconds'),
        )
        if closed:
            job['phase'] = 'reporting' if self.building(folder) else 'finalizing'
        elif requested or job.get('stop') in ('cancelled', 'timeout'):
            job['phase'] = 'stopping'
        elif manifest.get('status') == 'paused':
            job['phase'] = 'paused'
        else:
            job['phase'] = 'acquiring'

    def expert_reason(self, job):
        """Workbench failures recorded before REASON was written: take it from the job's own record or log."""
        fields = result_fields(job.get('result'))
        if fields.get('RESULT') != 'expert_failed' or fields.get('REASON'):
            return
        name = fields.get('SESSION', '').replace('\\', '/').rsplit('/', 1)[-1]
        folder = self.sessions / name
        if not NAME.fullmatch(name or '-') or not folder.is_dir():
            return
        try:
            key = (name, (folder / 'job.log').stat().st_mtime)
        except OSError:
            key = (name, None)
        cache = self.__dict__.setdefault('_expert_reasons', {})
        if key not in cache:
            from soapypower.gui_jobs import failure_reason

            record = json_file(folder / 'job.json', {}) or {}
            cache[key] = (record.get('error') if isinstance(record, dict) else None) or failure_reason(folder)
        if cache[key]:
            job['expert_error'] = str(cache[key])[:300]

    def request_kind_of(self, ident):
        """Readable request of a runner job, from the request file the runner took (cached by path)."""
        if not isinstance(ident, str) or not NAME.fullmatch(ident):
            return None
        try:  # taken by the runner, or cancelled before it started
            taken = sorted((self.sessions / 'queue/taken').glob(ident + '-*.json'))
        except OSError:
            return None
        cancelled = self.sessions / 'queue/cancelled' / (ident + '.json')
        if not taken and not cancelled.is_file():
            return None
        path = taken[-1] if taken else cancelled
        with self.cache_lock:
            if str(path) in self.kind_cache:
                return self.kind_cache[str(path)]
        try:
            r = plistlib.loads(path.read_bytes()) if path.stat().st_size <= 16384 else None
        except (OSError, ValueError, plistlib.InvalidFileException, xml.parsers.expat.ExpatError):
            r = None
        kind = request_kind(r) if isinstance(r, dict) else None
        with self.cache_lock:
            self.kind_cache[str(path)] = kind
        return kind

    def pending(self):
        """Queued requests, scheduled ones with their start time; due = the runner takes it as soon as it is free."""
        now, out = time.time(), []
        try:
            files = list((self.sessions / 'queue').glob('*.json'))
        except OSError:
            return []
        for path in files:
            try:
                if path.is_symlink() or not NAME.fullmatch(path.stem) or path.stat().st_size > 16384:
                    continue
                r = plistlib.loads(path.read_bytes())
            except (OSError, ValueError, plistlib.InvalidFileException, xml.parsers.expat.ExpatError):
                continue
            if not isinstance(r, dict):
                continue
            typed = {k: r[k] for k in SCHEDULE_KEYS if isinstance(r.get(k), int) and not isinstance(r[k], bool)}
            series = r.get('series') if isinstance(r.get('series'), str) and NAME.fullmatch(r['series']) else None
            start = typed.get('not_before')
            out.append(
                dict(
                    id=path.stem,
                    kind=request_kind(r),
                    not_before=start,
                    due=start is None or start <= now,
                    series=series,
                    occurrence=typed.get('occurrence'),
                    repeat_count=typed.get('repeat_count'),
                    repeat_every_s=typed.get('repeat_every_s'),
                    queued_utc=typed.get('queued_utc'),
                )
            )
        out.sort(key=lambda x: (x['not_before'] or x['queued_utc'] or 0, x['id']))
        return out

    def runner(self):
        """Runner heartbeat (sessions/runner.json); a dead pid reads as stopped."""
        beat = json_file(self.sessions / 'runner.json', {}) or {}
        pid = beat.get('pid')
        # The runner is POSIX-only; on Windows os.kill(pid, 0) would send CTRL_C_EVENT instead of probing.
        alive = os.name != 'nt' and isinstance(pid, int) and not isinstance(pid, bool) and pid > 1 and pid_alive(pid)
        state = beat.get('state') if alive or beat.get('state') in ('idle', 'stopped') else 'stopped'
        return dict(
            version=beat.get('version'),
            state=state,
            next_start_utc=beat.get('next_start_utc'),
            heartbeat_utc=beat.get('utc'),
            time_zone=beat.get('tz'),
        )

    def supervisor_alive(self, folder, manifest):
        if self.queue_override:
            return True  # injected test executor; no native process
        pid = manifest.get('supervisor_pid')
        if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1:
            return False
        try:
            result = subprocess.run(
                ['ps', '-ww', '-p', str(pid), '-o', 'command='], capture_output=True, text=True, timeout=2, env=PS_ENV
            )
            return result.returncode == 0 and 'superscan_run.py' in result.stdout and str(folder) in result.stdout
        except (OSError, subprocess.TimeoutExpired):
            return False

    def busy(self):
        if any(job['due'] for job in self.pending()):
            return True
        if os.name == 'nt':
            return False
        waiting = self.runner().get('state') == 'waiting'  # holds .runner.lock while it waits for a start time
        for name in ('.runner.lock', '.receiver.lock'):
            path = self.sessions / name
            if name == '.runner.lock' and waiting:
                continue
            if path.exists():
                try:
                    from soapypower.gui_service import file_lock

                    with file_lock(path, blocking=False):
                        pass
                except BlockingIOError:
                    return True
                except OSError:
                    return True  # uncertainty must not admit another hardware job
        for job in self.jobs(enrich=False):
            if job.get('state') != 'running' or not isinstance(job.get('pid'), int):
                continue
            try:
                r = subprocess.run(
                    ['ps', '-ww', '-p', str(job['pid']), '-o', 'command='],
                    capture_output=True,
                    text=True,
                    timeout=2,
                    env=PS_ENV,
                )
                if re.search(r'/(runner\.(?:sh|py)|run_session\.sh)(?:\s|$)', r.stdout):
                    return True
            except (OSError, subprocess.TimeoutExpired):
                return True
        return False

    def snapshot(self):
        with self.snapshot_lock:
            stamp, value = self.snapshot_cache
            if value is None or time.monotonic() - stamp > 1:
                value = dict(
                    sessions=self.catalog(),
                    jobs=self.jobs(),
                    storage=self.store.snapshot(),
                    pending=self.pending(),
                    runner=self.runner(),
                    runner_ready=self.ready(),
                    runner_message=self.ready_reason,
                    busy=self.busy(),
                    platform=sys.platform,
                )
                self.snapshot_cache = (time.monotonic(), value)
            return value

    def calibration(self):
        """Measured seconds per hop and bytes per bin of recent superscans, per sample rate (cached 5 min)."""
        cached = getattr(self, '_calibration', None)
        if cached and time.monotonic() - cached[0] < 300:
            return cached[1]
        rows = {}
        try:
            folders = sorted(self.sessions.glob('superscan-*'), reverse=True)[:40]
        except OSError:
            folders = []
        for folder in folders:
            try:
                m = json_file(folder / 'captures.json', {}) or {}
                b = json_file(folder / 'bands.json', {}) or {}
                caps = objects(m.get('captures'))
                rate, bins = b.get('sample_rate_hz'), b.get('bins')
                records = sum(int(c.get('records') or 0) for c in caps)
                credited = sum(float(c.get('credited_seconds') or 0) for c in caps)
                if not caps or records < 50 or credited < 60 or not rate or not bins:
                    continue
                size = sum((folder / str(c['file'])).stat().st_size for c in caps if c.get('file'))
                dwell = 0.5
                if (folder / 'request.plist').is_file():
                    dwell = float(plistlib.loads((folder / 'request.plist').read_bytes()).get('dwell', 0.5))
                rows.setdefault(int(round(rate / 1e6)), []).append(
                    (credited / records - dwell, size / records / bins, folder.name)
                )
            except (OSError, ValueError, TypeError, KeyError, plistlib.InvalidFileException):
                continue
        out = {}
        for rate, values in rows.items():
            overhead = sorted(v[0] for v in values)[len(values) // 2]
            per_bin = sorted(v[1] for v in values)[len(values) // 2]
            if 0 < overhead < 5 and 1 < per_bin < 200:
                out[rate] = dict(overhead_s=overhead, bytes_per_bin=per_bin, sessions=len(values))
        self._calibration = (time.monotonic(), out)
        return out

    def scan_preview(self, payload):
        """Plan, coverage, timing and disk estimate for a scan-dialog payload (nothing is queued)."""
        from soapypower import bandplan

        if not isinstance(payload, dict):
            raise ValueError('Expected scan settings')
        data = {k: v for k, v in payload.items() if k not in SCHEDULE_FIELDS}
        args = acquisition_arguments(data)
        seconds = int(args[args.index('--seconds') + 1])
        repeat = payload.get('repeat_count', 1)
        repeat = repeat if isinstance(repeat, int) and not isinstance(repeat, bool) and 1 <= repeat <= 1000 else 1
        usage = shutil.disk_usage(self.sessions)
        reserve = int(os.environ.get('SPR_MIN_FREE_MB', '2048')) * 1048576
        disk = dict(free_bytes=usage.free, total_bytes=usage.total, reserve_bytes=reserve)
        planned = scan_plan(data)
        if planned is None:
            return dict(supported=False, workflow=data.get('workflow', 'satellite'), seconds=seconds, disk=disk)
        p, dwell = planned
        rate = int(round(p['sample_rate_hz'] / 1e6))
        hop = data.get('workflow') == 'hopscan'
        measured = None if hop else self.calibration().get(rate)
        model = dict(
            overhead_s=bandplan.HOPSCAN_OVERHEAD_S if hop else bandplan.HOP_OVERHEAD_S,
            bytes_per_bin=bandplan.BYTES_PER_BIN,
        )
        basis = dict(measured or model)
        basis.pop('sessions', None)
        out = bandplan.summary(
            p, seconds, dwell, args[args.index('--superscan-gain') + 1] if not hop else data.get('gain', 60), **basis
        )
        out.update(supported=True, workflow=data.get('workflow', 'satellite'), seconds=seconds, dwell_s=dwell)
        out['calibration'] = dict(
            source='measured' if measured else 'model',
            sessions=(measured or {}).get('sessions', 0),
            overhead_s=basis['overhead_s'],
            bytes_per_bin=basis['bytes_per_bin'],
        )
        need = out['estimate']['data_bytes']
        disk.update(
            need_bytes=need,
            series_bytes=need * repeat,
            occurrences=repeat,
            blocked=usage.free < need + reserve,
            series_short=usage.free < need * repeat + reserve,
        )
        out['disk'] = disk
        return out

    def scan(self, payload):
        """Queue a scan-dialog request after the disk check (raw data of one run plus the reserve must fit)."""
        args = scan_arguments(payload)
        preview = self.scan_preview(payload)
        disk = preview['disk']
        if disk.get('blocked'):
            raise ValueError(
                'Not enough disk space: about {:.1f} GB of raw data plus the {:.0f} GB reserve, {:.1f} GB free. '
                'Shorten the scan, lower the rate or free space.'.format(
                    disk['need_bytes'] / 1e9, disk['reserve_bytes'] / 2**30, disk['free_bytes'] / 1e9
                )
            )
        return self.enqueue(args)

    def enqueue(self, args):
        from soapypower.gui_service import file_lock

        if self.store.active():
            raise RuntimeError('Wait for session maintenance to finish')
        scheduled = '--at' in args or '--repeat' in args
        admission = nullcontext() if self.queue_override else file_lock(self.sessions / '.gui-admission.lock')
        with self.lock, admission:
            if self.store.active():
                raise RuntimeError('Wait for session maintenance to finish')
            if not self.ready():
                raise ValueError('The macOS scan runner is not loaded. Install tools/macos_runner/install.sh first.')
            if time.monotonic() - self.last_queue < 3:
                raise RuntimeError('A request was just queued; wait a moment')
            if not scheduled and self.busy():
                raise RuntimeError(
                    'A job is already queued or running. Choose a start time to schedule this scan for later.'
                )
            if self.queue_override:
                ident = self.queue_override(args)
            else:
                r = subprocess.run(
                    ['bash', str(self.repo / 'tools/macos_runner/queue.sh')] + args,
                    env={**os.environ, 'SPR_SESSIONS': str(self.sessions)},
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                if r.returncode:
                    raise ValueError(r.stderr.strip() or 'Request validation failed')
                lines = r.stdout.strip().splitlines()
                if not lines or not NAME.fullmatch(lines[0]):
                    raise RuntimeError('Runner did not return a valid job identifier; inspect queue before retrying')
                ident = lines[0]
            self.last_queue = time.monotonic()
            self.snapshot_cache = (0, None)
            return {'job_id': ident, 'state': 'scheduled' if scheduled else 'queued'}

    def cancel(self, ident):
        """Cancel a pending request (or a whole series); a running one gets a stop request through the runner."""
        if not isinstance(ident, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', ident):
            raise ValueError('Invalid job id')
        with self.lock:
            if self.cancel_override:
                return {'state': 'cancel_requested', 'detail': self.cancel_override(ident)}
            r = subprocess.run(
                ['bash', str(self.repo / 'tools/macos_runner/queue.sh'), 'cancel', ident],
                env={**os.environ, 'SPR_SESSIONS': str(self.sessions)},
                capture_output=True,
                text=True,
                timeout=10,
            )
            if r.returncode:
                raise ValueError(r.stderr.strip() or 'Nothing to cancel')
            self.snapshot_cache = (0, None)
            return {'state': 'cancel_requested', 'detail': r.stdout.strip()}

    def iq_decode(self, payload):
        """Decode a saved raw-IQ recording in a CPU-only child; one decode at a time."""
        from soapypower.iq_session import DECODE_OPTIONS, locate

        if not isinstance(payload, dict) or 'id' not in payload or set(payload) - {'id'} - DECODE_OPTIONS:
            raise ValueError('Expected a recording id and decoder options')
        options = {k: v for k, v in payload.items() if k != 'id'}
        locate(self.sessions, payload['id'])
        if not self.radio_decode_lock.acquire(blocking=False):
            raise RuntimeError('Packet decoder is busy; retry when it finishes')
        try:
            answer = subprocess.run(
                [self.satellites.python(), '-m', 'soapypower.iq_session', str(self.sessions), payload['id']],
                input=json.dumps(options),
                text=True,
                capture_output=True,
                timeout=300,
                cwd=self.repo,
                env=dict(os.environ, PYTHONPATH=str(self.repo)),
            )
        finally:
            self.radio_decode_lock.release()
        if answer.returncode:
            raise ValueError(answer.stderr[-1000:] or 'Packet decoding failed')
        result = json.loads(answer.stdout)
        result.pop('packets', None) if len(answer.stdout) > 2_000_000 else None
        return result

    def expert(self, payload):
        from soapypower.gui_jobs import queue, preflight
        from soapypower.gui_service import file_lock

        if self.store.active():
            raise RuntimeError('Wait for session maintenance to finish')
        preflight(payload, self.repo, self.sessions)
        with self.lock, file_lock(self.sessions / '.gui-admission.lock'):
            if self.store.active():
                raise RuntimeError('Wait for session maintenance to finish')
            if not self.ready():
                raise ValueError(self.ready_reason or 'Runner is unavailable')
            if self.busy():
                raise RuntimeError('A job is already queued or running')
            answer = queue(payload, self.sessions)
            self.snapshot_cache = (0, None)
            return answer

    def retry_settings(self, folder):
        """Reconstruct only typed, supported settings; never replay shell arguments."""
        paths = [folder / 'request.plist']
        for job in self.jobs():
            if (
                job.get('mode') != 'scan'
                or not isinstance(job.get('result'), str)
                or 'SESSION=' + str(folder) + ';' not in job['result']
            ):
                continue
            ident = job.get('id', '')
            if not isinstance(ident, str) or not NAME.fullmatch(ident):
                continue
            paths.extend(sorted((self.sessions / 'queue/taken').glob(ident + '-*.json')))
        for path in paths:
            try:
                root = folder if path.name == 'request.plist' else self.sessions / 'queue/taken'
                if not path.resolve().is_relative_to(root.resolve()) or path.stat().st_size > 16384:
                    continue
                r = plistlib.loads(path.read_bytes())
                allowed = {
                    'mode',
                    'scan_seconds',
                    'gain_db',
                    'antenna',
                    'input',
                    'procedure',
                    'device',
                    'bladerf_job',
                    'superscan',
                    'hopscan',
                    'superscan_gain',
                    'superscan_rate',
                    'superscan_dither',
                    'superscan_plan',
                    'superscan_bands',
                    'hopscan_range',
                    'hopscan_rate',
                    'dwell',
                    'reanalyze',
                    'plan_args',
                    'overflow_probe',
                    'satdb_refresh',
                }
                allowed |= SCHEDULE_KEYS  # a scheduled origin still repeats as an immediate scan
                if not isinstance(r, dict) or set(r) - allowed or r.get('mode') != 'scan':
                    continue
                if any(r.get(k) for k in ('reanalyze', 'plan_args', 'overflow_probe', 'satdb_refresh')):
                    continue
                workflow = (
                    'satellite'
                    if r.get('superscan') == 1
                    else 'hopscan'
                    if r.get('hopscan') == 1
                    else r.get('procedure', 'suite')
                )
                payload = dict(
                    duration_s=r.get('scan_seconds', 30),
                    device=r.get('device', 'b200'),
                    workflow=workflow,
                    antenna=r.get('antenna', 'RX2'),
                    input=r.get('input', 'antenna'),
                    gain=r.get('superscan_gain', 'auto') if workflow == 'satellite' else r.get('gain_db', 20),
                    rate_msps=int(r.get('superscan_rate', 8) if workflow == 'satellite' else r.get('hopscan_rate', 2)),
                    plan=r.get('superscan_plan', 'sat-full'),
                    dither_khz=int(r.get('superscan_dither', 0)),
                    bladerf_job=r.get('bladerf_job', 'dense-dc+survey'),
                )
                if workflow == 'satellite' and r.get('superscan_bands'):
                    payload['bands'] = r['superscan_bands']
                if workflow == 'hopscan' and r.get('hopscan_range'):
                    payload['range_mhz'] = r['hopscan_range']
                if r.get('dwell'):
                    payload['dwell_s'] = float(r['dwell'])
                if workflow not in LONG_WORKFLOWS:
                    for key in ('rate_msps', 'plan', 'dither_khz'):
                        payload.pop(key)
                if isinstance(payload['gain'], bool):
                    continue
                if payload['gain'] != 'auto':
                    payload['gain'] = float(payload['gain'])
                scan_arguments(payload)
                return payload
            except (OSError, ValueError, TypeError, OverflowError, plistlib.InvalidFileException):
                continue
        return None

    def operate(self, name, action):
        folder = self.session(name)
        from soapypower.gui_service import file_lock

        guard = nullcontext() if self.queue_override else file_lock(folder / '.control.lock')
        with self.lock, guard:
            m = json_file(folder / 'captures.json', {}) or {}
            if not self.supervisor_alive(folder, m):
                raise RuntimeError('Supervisor is no longer running; request was not written')
            status = m.get('status')
            if status not in ('running', 'paused'):
                raise ValueError('No active supervised capture in this session')
            if action == 'abort':
                if m.get('supports_stop_request') is not True:
                    raise ValueError('Supervisor does not support abort')
                path = folder / 'stop-request.json'
                try:
                    with path.open('x', encoding='utf-8') as f:
                        json.dump(
                            {
                                'version': 1,
                                'action': 'stop',
                                'source': 'gui',
                                'requested_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
                            },
                            f,
                        )
                except FileExistsError:
                    pass
                return {'state': 'stop_requested'}
            if m.get('control_version') != 1:
                raise ValueError('This supervisor does not support pause/resume/retry')
            if (folder / 'stop-request.json').exists():
                raise RuntimeError('Abort is already pending')
            request = json_file(folder / 'control-request.json', {}) or {}
            if request.get('id') and request['id'] != m.get('control_ack'):
                raise RuntimeError('Waiting for supervisor acknowledgement')
            if action == 'pause' and status != 'running':
                raise ValueError('Capture is already paused')
            if action == 'resume' and status != 'paused':
                raise ValueError('Capture is not paused')
            if action not in ('pause', 'resume', 'retry'):
                raise ValueError('Unknown capture action')
            value = dict(
                version=1,
                id=uuid.uuid4().hex,
                action=action,
                requested_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            )
            path = folder / 'control-request.json'
            temp = path.with_name('.control-' + value['id'] + '.tmp')
            with temp.open('x', encoding='utf-8') as f:
                json.dump(value, f)
                f.flush()
                os.fsync(f.fileno())
            replace(temp, path)
            return {'state': action + '_requested', 'request_id': value['id']}

    def stop(self, name):
        return self.operate(name, 'abort')

    def retry(self, name, mode=None):
        folder = self.session(name)
        m = json_file(folder / 'captures.json', {}) or {}
        is_active = m.get('status') in ('running', 'paused') and self.supervisor_alive(folder, m)
        if mode not in (None, 'attempt', 'repeat'):
            raise ValueError('Invalid retry mode')
        if mode == 'attempt' and not is_active:
            raise RuntimeError('Acquisition ended; confirm a new repeat scan explicitly')
        if mode == 'repeat' and is_active:
            raise RuntimeError('Acquisition is still active; use Retry attempt')
        if is_active:
            return self.operate(name, 'retry')
        if self.building(folder):
            raise RuntimeError('Wait for report generation to finish')
        payload = self.retry_settings(folder)
        if payload is None:
            raise ValueError('Original supported scan settings are unavailable; configure a new scan')
        return self.enqueue(scan_arguments(payload))

    def observatory_link(self, folder):
        """Only published, session-contained 3D reports may be opened."""
        for name in (
            'analysis/observatory/index.html',
            'report/observatory/index.html',
            'analysis/uber-3d/index.html',
            'report/uber-3d/index.html',
        ):
            path = folder / name
            try:
                if (
                    path.is_file()
                    and (folder / name.split('/')[0]).resolve().is_relative_to(folder.resolve())
                    and path.resolve().is_relative_to((folder / name.split('/')[0]).resolve())
                ):
                    return '/files/' + quote(folder.name) + '/' + name
            except (OSError, RuntimeError):
                continue
        return None

    def visuals(self, folder, limit=200):
        """Published aliases only: hidden report generations are not duplicate gallery entries."""
        stamp = time.monotonic()
        roots = [folder / name for name in ('analysis', 'report')]
        if folder.name.startswith('expert-'):
            roots = [folder]
        signature = self.report_revision(folder)
        key = (folder.name, limit)
        with self.lock:
            cached = self.visual_cache.get(key)
            if cached and cached[0] == signature and stamp - cached[1] < 10:
                return cached[2]
        allowed = {
            '.html',
            '.png',
            '.pdf',
            '.gif',
            '.jpg',
            '.jpeg',
            '.webp',
            '.svg',
            '.csv',
            '.json',
            '.jsonl',
            '.gz',
            '.txt',
            '.log',
            '.npz',
            '.npy',
        }
        result = []
        visited = [0]
        truncated = [False]

        def walk(directory, root, ancestors):
            if len(result) >= limit:
                return
            if visited[0] >= VISUAL_VISIT_LIMIT or len(ancestors) >= VISUAL_DEPTH_LIMIT:
                truncated[0] = True
                return
            real = directory.resolve()
            if real in ancestors or not real.is_relative_to(root.resolve()):
                return
            try:
                from itertools import islice

                remaining = VISUAL_VISIT_LIMIT - visited[0]
                with os.scandir(directory) as scanner:
                    entries = list(islice(scanner, remaining + 1))
                if len(entries) > remaining:
                    truncated[0] = True
                    entries = entries[:remaining]
                children = sorted((directory / entry.name for entry in entries), key=lambda p: p.name)
            except OSError:
                return
            for path in children:
                if len(result) >= limit:
                    break
                if visited[0] >= VISUAL_VISIT_LIMIT:
                    truncated[0] = True
                    break
                visited[0] += 1
                if path.name.startswith('.') or path.name in ('__pycache__', 'node_modules'):
                    continue
                try:
                    target = path.resolve()
                    if not target.is_relative_to(root.resolve()):
                        continue
                    if path.is_dir():
                        walk(path, root, ancestors | {real})
                    elif path.is_file() and path.suffix.lower() in allowed:
                        relative = path.relative_to(folder)
                        prefix = '/artifacts/' if folder.name.startswith('expert-') else '/files/'
                        result.append(
                            dict(
                                name=relative.as_posix(),
                                size_bytes=target.stat().st_size,
                                modified_ns=target.stat().st_mtime_ns,
                                url=prefix + quote(folder.name) + '/' + quote(relative.as_posix(), safe='/'),
                            )
                        )
                except (OSError, RuntimeError):
                    continue

        for root in roots:
            if root.is_dir() and root.resolve().is_relative_to(folder.resolve()):
                walk(root, root, set())
        primary = {'index.html', 'atlas.html', 'full-analysis.pdf', 'report.pdf', 'synthesis.pdf'}
        result = sorted(
            {row['url']: row for row in result}.values(),
            key=lambda x: (
                0
                if x['name'].endswith(('/observatory/index.html', '/uber-3d/index.html'))
                else 1
                if Path(x['name']).name in primary
                else 2,
                x['name'].count('/'),
                x['name'],
            ),
        )
        with self.lock:
            self.visual_cache[key] = (signature, stamp, result, truncated[0])
            self.visual_cache.move_to_end(key)
            while len(self.visual_cache) > 32:
                self.visual_cache.popitem(last=False)
        return result

    def visual_catalog(self, name, offset=0, limit=200, query='', kind='all'):
        folder = self.session(name)
        offset = number(offset, 0, 5000, 'Visual offset', True)
        limit = number(limit, 1, 1000, 'Visual page size', True)
        if not isinstance(query, str) or len(query) > 200 or kind not in ('all', 'image', 'pdf', 'html', 'data'):
            raise ValueError('Invalid visual filter')
        found = self.visuals(folder, limit=5001)
        items = found[:5000]
        with self.lock:
            cached = self.visual_cache.get((folder.name, 5001))
            traversal_limited = bool(cached and cached[3])

        def category(item):
            ext = Path(item['name']).suffix.lower()
            return (
                'image'
                if ext in ('.png', '.gif', '.jpg', '.jpeg', '.webp', '.svg')
                else 'pdf'
                if ext == '.pdf'
                else 'html'
                if ext == '.html'
                else 'data'
            )

        filtered = [
            item
            for item in items
            if query.casefold() in item['name'].casefold() and (kind == 'all' or category(item) == kind)
        ]
        offset = min(offset, ((len(filtered) - 1) // limit) * limit) if filtered else 0
        return dict(
            session=folder.name,
            revision=self.report_revision(folder),
            items=filtered[offset : offset + limit],
            total=len(filtered),
            available=len(items),
            offset=offset,
            limit=limit,
            truncated=len(found) > 5000 or traversal_limited,
            truncation_reason='Catalog traversal or depth limit reached'
            if traversal_limited
            else 'Catalog file limit reached'
            if len(found) > 5000
            else None,
            report_url=self.report_link(folder),
            observatory_url=self.observatory_link(folder),
        )

    def detail(self, name):
        folder = self.session(name)
        item = self.item(folder)
        m = json_file(folder / 'captures.json', {}) or {}
        active = mapping(m.get('current_attempt'))
        filename = (active or {}).get('raw_file')
        if not filename and objects(m.get('captures')):
            filename = objects(m.get('captures'))[-1].get('file')
        path = self.child(folder, filename) if filename else folder / 'superscan.jsonl'
        if folder.name.startswith('hopscan-'):
            raw = sorted(list(folder.glob('scan_*.jsonl')) + list(folder.glob('scan_*.jsonl.gz')))
            path = raw[0] if raw else None
        if folder.name.startswith('expert-'):
            candidates = sorted(list(folder.glob('attempt-*.jsonl')) + list(folder.glob('attempt-*.jsonl.gz')))
            path = candidates[-1] if candidates else None
        if path is None or not path.is_file():
            candidates = [
                p
                for pattern in ('*.jsonl', '*.jsonl.gz')
                for p in folder.glob(pattern)
                if self.child(folder, p.name) is not None
            ]
            path = max(candidates, key=lambda p: p.stat().st_mtime_ns) if candidates else None
        if path is not None:
            path = raw_path(path)
            if self.child(folder, path.name) is None:
                path = None
        if path is not None and not path.is_file():
            path = None
        row = record_at_end(path) if path else None
        live = None
        if row:
            meta = mapping(row.get('metadata'))
            rf = mapping(mapping(meta.get('rf_state')).get('after'))
            hr = mapping(meta.get('headroom'))
            ctx = mapping(meta.get('context'))
            power = list(row['power'])
            masks = [
                index
                for key in ('masked_bins', 'estimated_bins')
                for index in (row.get(key) if isinstance(row.get(key), list) else [])
            ]
            for index in masks:
                if type(index) is int and 0 <= index < len(power):
                    power[index] = None
            frequencies = []
            peak_frequencies = []
            masked_groups = []
            stride = max(1, math.ceil(len(power) / 600))
            values = []
            for i in range(0, len(power), stride):
                block = power[i : i + stride]
                valid = [x for x in block if finite(x)]
                first = row.get('first_bin_center_hz', row.get('start_hz'))
                step = row.get('step_hz')
                frequencies.append(
                    first + (i + (len(block) - 1) / 2) * step if finite(first) and finite(step) else None
                )
                accepted = len(valid) == len(block) and bool(valid)
                values.append(max(valid) if accepted else None)
                masked_groups.append(not accepted)
                peak_index = i + max(range(len(block)), key=lambda j: block[j]) if accepted else None
                peak_frequencies.append(
                    first + peak_index * step if peak_index is not None and finite(first) and finite(step) else None
                )
            gains = mapping(ctx.get('gains'))
            lock = mapping(mapping(rf.get('telemetry')).get('rx:lo_locked'))  # a stale reading is shown as unknown
            live = dict(
                start=row.get('time_start'),
                stop=row.get('time_stop'),
                center_hz=meta.get('tuned_center_hz'),
                rate_hz=meta.get('sample_rate_hz'),
                bins=len(power),
                first_hz=row.get('first_bin_center_hz'),
                step_hz=row.get('step_hz', 0) * stride if finite(row.get('step_hz')) else None,
                frequencies_hz=frequencies,
                peak_frequencies_hz=peak_frequencies,
                preview_mask=masked_groups,
                raw_step_hz=row.get('step_hz'),
                preview_stride=stride,
                source_file=path.name,
                qualified=meta.get('measurement_status') == 'complete'
                and meta.get('continuity') == 'verified'
                and hr.get('accepted') is True
                and mapping(rf.get('validity')).get('passed') is True,
                power=values,
                gain=gains,
                headroom=hr,
                temperature_c=mapping(rf.get('validity')).get('temperature_c'),
                rf_valid=mapping(rf.get('validity')).get('passed'),
                lo_locked=lock.get('value') if lock.get('fresh') is True else None,
                continuity=meta.get('continuity'),
                hardware=ctx.get('hardware'),
                unit=row.get('unit'),
            )
            try:
                first = None
                if active and path:
                    first = _first_raw_record(path)
                span = (
                    (
                        datetime.datetime.fromisoformat(row['time_stop'])
                        - datetime.datetime.fromisoformat(first['time_start'])
                    ).total_seconds()
                    if first
                    else 0
                )
                item['live_estimated_s'] = (item.get('credited_s') or 0) + max(0, span)
            except (ValueError, KeyError, OSError, TypeError):
                pass
            stable_context = {
                k: v
                for k, v in ctx.items()
                if k not in ('frequency', 'freq', 'center_hz', 'frequency_hz', 'tuned_center_hz')
            }
            signature = (
                live['rate_hz'],
                live['bins'],
                live['unit'],
                json.dumps(stable_context, sort_keys=True),
                row.get('step_hz'),
                (row.get('first_bin_center_hz') - live['center_hz'])
                if finite(row.get('first_bin_center_hz')) and finite(live['center_hz'])
                else None,
            )
            live['context_id'] = hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()[:20]
            now = live['stop']
            with self.lock:
                state = self.history.setdefault(name, dict(signature=signature, rows=[]))
                self.history.move_to_end(name)
                while len(self.history) > 12:
                    self.history.popitem(last=False)
                if state['signature'] != signature:
                    state.update(signature=signature, rows=[])
                if not state['rows'] or state['rows'][-1]['stop'] != now:
                    state['rows'].append({k: live[k] for k in ('start', 'stop', 'center_hz', 'power')})
                    state['rows'] = state['rows'][-60:]
                history = list(state['rows'])
            live['history'] = history
        logfile = (active or {}).get('log_file')
        if not logfile and objects(m.get('attempts')):
            logfile = objects(m.get('attempts'))[-1].get('log_file')
        logpath = self.child(folder, logfile) if logfile else folder / 'scan.log'
        if folder.name.startswith('expert-'):
            logpath = folder / 'job.log'
        running = m.get('status') in ('running', 'paused') and item.get('supervisor_alive') is not False
        request = json_file(folder / 'control-request.json', {}) or {}
        pending = request.get('action') if running and request.get('id') != m.get('control_ack') else None
        modern = running and m.get('control_version') == 1
        retry_config = None if running else self.retry_settings(folder)
        return dict(
            session=dict(item, **session_metadata(folder)),
            visuals=self.visuals(folder),
            live=live,
            can_stop=running and m.get('supports_stop_request') is True,
            can_pause=modern and m.get('status') == 'running',
            can_resume=modern and m.get('status') == 'paused',
            can_retry=modern or (retry_config is not None and not self.building(folder)),
            retry_config=retry_config,
            pending_control=pending,
            controls=objects(m.get('controls'))[-100:],
            paused_seconds=m.get('paused_seconds'),
            attempts=objects(m.get('attempts'))[-100:],
            log=tail(logpath) if logpath else '',
            report_error=tail(folder / 'analysis-failure.txt', 3000) or tail(folder / 'report-failure.txt', 3000),
            stop_requested=(folder / 'stop-request.json').exists(),
        )


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, control):
        self.control = control
        self.slots = threading.BoundedSemaphore(12)
        super().__init__(address, Handler)

    def server_close(self):
        self.control.satellites.close()
        super().server_close()

    def handle_error(self, request, client_address):
        LOG.exception('HTTP request handler failed')

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            trace_id = uuid.uuid4().hex
            began = time.monotonic()
            try:
                request.settimeout(0.2)
                request.sendall(
                    (
                        'HTTP/1.0 503 Service Unavailable\r\nContent-Length: 0\r\nX-Trace-ID: '
                        + trace_id
                        + '\r\nConnection: close\r\n\r\n'
                    ).encode('ascii')
                )
                request.shutdown(socket.SHUT_WR)
                # Drain the unread request first: closing with pending input makes Windows reset the
                # connection, which discards the 503 before the client has read it.
                deadline = time.monotonic() + 0.2
                while time.monotonic() < deadline and request.recv(65536):
                    pass
            except OSError:
                pass
            self.control.traces.record(
                trace_id=trace_id,
                operation_id=None,
                method='OTHER',
                path='server-capacity',
                status=503,
                elapsed_ms=1000 * (time.monotonic() - began),
            )
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


class Handler(BaseHTTPRequestHandler):
    def handle_one_request(self):
        self.trace_id = uuid.uuid4().hex
        self.trace_started = time.monotonic()
        self.trace_status = None
        self.trace_disconnected = False
        self.trace_operation = None
        self.trace_job = None
        try:
            super().handle_one_request()
        except Exception:
            LOG.exception('Unhandled GUI request; trace %s', self.trace_id)
            if self.trace_status is None:
                self.send(
                    500,
                    {
                        'error': 'Unexpected server error; use the trace ID in Diagnostics.'
                        if getattr(self, 'command', None) != 'POST'
                        else 'Unexpected server error; outcome is unknown. Refresh job status before retrying; use the trace ID in Diagnostics.'
                    },
                )
            else:
                self.trace_disconnected = True
            self.close_connection = True
        finally:
            if self.trace_status is not None:
                event = self.server.control.traces.record(
                    trace_id=self.trace_id,
                    job_id=self.trace_job,
                    operation_id=self.trace_operation,
                    method=getattr(self, 'command', ''),
                    path=getattr(self, 'path', ''),
                    status=self.trace_status,
                    elapsed_ms=1000 * (time.monotonic() - self.trace_started),
                    disconnected=self.trace_disconnected,
                )
                if event and (event['status'] >= 400 or event['elapsed_ms'] >= 1000 or event['method'] == 'POST'):
                    LOG.info('http_trace %s', json.dumps(event, sort_keys=True))

    def parse_request(self):
        from soapypower.gui_trace import valid_id

        accepted = super().parse_request()
        if accepted:
            self.trace_id = valid_id(self.headers.get('X-Trace-ID')) or self.trace_id
            self.trace_operation = valid_id(self.headers.get('X-Request-ID'))
        return accepted

    def send_response(self, code, message=None):
        self.trace_status = code
        super().send_response(code, message)
        self.send_header('X-Trace-ID', self.trace_id)

    def setup(self):
        super().setup()
        self.connection.settimeout(8)

    def do_HEAD(self):
        self.do_GET()

    def log_message(self, *args):
        pass

    def send(self, code, body, kind='application/json; charset=utf-8', extra=None):
        if isinstance(body, dict) and self.command == 'POST' and code < 400:
            self.trace_job = body.get('job_id') or body.get('maintenance_id')
        if isinstance(body, (dict, list)):
            body = json.dumps(clean_json(body), allow_nan=False).encode()
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD':
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, socket.timeout):
                self.trace_disconnected = True

    def send_file(self, path, kind, extra):
        with path.open('rb') as stream:
            size = os.fstat(stream.fileno()).st_size
            start, end = 0, size - 1
            status = 200
            header = self.headers.get('Range')
            if header:
                match = re.fullmatch(r'bytes=(\d*)-(\d*)', header)
                if not match or not any(match.groups()):
                    self.send(416, b'', extra={'Content-Range': 'bytes */' + str(size)})
                    return
                a, b = match.groups()
                if a:
                    start = int(a)
                    end = min(int(b), end) if b else end
                else:
                    start = max(0, size - int(b))
                if start >= size or end < start:
                    self.send(416, b'', extra={'Content-Range': 'bytes */' + str(size)})
                    return
                status = 206
            self.send_response(status)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(max(0, end - start + 1)))
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            if status == 206:
                self.send_header('Content-Range', 'bytes {}-{}/{}'.format(start, end, size))
            for key, value in extra.items():
                self.send_header(key, value)
            self.end_headers()
            if self.command == 'HEAD':
                return
            stream.seek(start)
            left = end - start + 1
            try:
                while left > 0:
                    chunk = stream.read(min(left, 65536))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError, socket.timeout):
                self.trace_disconnected = True

    def trusted(self):
        port = self.server.server_port
        hosts = {'127.0.0.1:' + str(port), 'localhost:' + str(port)}
        return self.headers.get('Host') in hosts

    def do_GET(self):
        if not self.trusted():
            self.send(403, {'error': 'Invalid local Host'})
            return
        url = urlsplit(self.path)
        control = self.server.control
        try:
            if url.path == '/':
                body = (ASSETS / 'index.html').read_text(encoding='utf-8').replace('__TOKEN__', control.token)
                self.send(
                    200,
                    body,
                    'text/html; charset=utf-8',
                    {
                        'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; frame-src 'self'; frame-ancestors 'none'"
                    },
                )
            elif url.path in (
                '/app.js',
                '/workbench.js',
                '/satellites.js',
                '/satellite-radio.js',
                '/antenna-model.js',
                '/antenna.js',
                '/traceback.js',
                '/skyview.js',
                '/clock.js',
                '/worldmap.js',
                '/horizon.js',
                '/atlas.js',
                '/atlas-fx.js',
                '/sessions.js',
                '/console.js',
                '/theme.js',
                '/iq.js',
                '/hub.js',
                '/satmodel.js',
                '/gpu3d.js',
                '/theatre.js',
                '/satmodel-ui.js',
                '/overview.js',
                '/visuals.js',
                '/observatory.js',
                '/waterfall.js',
                '/meta.js',
                '/diagnostics.js',
                '/style.css',
            ):
                p = ASSETS / url.path[1:]
                self.send(200, p.read_bytes(), 'text/javascript' if p.suffix == '.js' else 'text/css')
            elif url.path == '/geoqfh':
                self.send(301, b'', 'text/plain', {'Location': '/geoqfh/'})
            elif url.path == '/geoqfh/':
                body = (
                    (ASSETS / 'geoqfh' / 'index.html').read_text(encoding='utf-8').replace('__TOKEN__', control.token)
                )
                self.send(200, body, 'text/html; charset=utf-8', {'Content-Security-Policy': GEOQFH_CSP})
            elif url.path.startswith('/geoqfh/') and url.path[len('/geoqfh/') :] in GEOQFH_FILES:
                p = ASSETS / 'geoqfh' / url.path[len('/geoqfh/') :]
                kind = {
                    '.js': 'text/javascript; charset=utf-8',
                    '.css': 'text/css; charset=utf-8',
                    '.md': 'text/plain; charset=utf-8',
                    '.txt': 'text/plain; charset=utf-8',
                    '.json': 'application/json',
                }[p.suffix]
                self.send_file(p, kind, {})
            elif url.path == '/api/horizon':
                from soapypower.terrain import status

                self.send(200, status(control.sessions))
            elif url.path == '/api/geoqfh/map':
                try:
                    self.send(200, control.map_context.status(int(parse_qs(url.query).get('radius_m', ['1000'])[0])))
                except ValueError as error:
                    self.send(400, {'error': str(error)})
            elif url.path == '/api/geoqfh/catalog':
                from soapypower.geoqfh import catalog

                query = parse_qs(url.query)
                scope = query.get('scope', ['downlinks'])[0]
                low = high = None
                if scope == 'band':
                    low, high = float(query.get('lo_mhz', ['nan'])[0]), float(query.get('hi_mhz', ['nan'])[0])
                self.send(200, catalog(control.sessions, scope, low, high))
            elif url.path.startswith('/api/geoqfh/terrain/'):
                from soapypower.terrain import raster_file

                index = url.path.rsplit('/', 1)[-1]
                if not index.isdigit() or len(index) > 2:
                    raise ValueError('Unknown terrain raster')
                self.send_file(raster_file(control.sessions, int(index)), 'image/tiff', {})
            elif url.path == '/api/geoqfh/geocode':
                from soapypower.geoqfh import geocode

                try:
                    self.send(200, geocode(parse_qs(url.query).get('q', [''])[0]))
                except ValueError as error:  # bad query or the address service is unreachable: not a missing resource
                    self.send(502 if 'unreachable' in str(error) else 400, {'error': str(error)})
            elif url.path == '/world-land.json':
                self.send(200, (ASSETS / 'world-land.json').read_bytes(), 'application/json')
            elif url.path == '/api/antenna':
                from soapypower import antenna

                query = parse_qs(url.query)
                result = antenna.context(control.sessions, query.get('session', [None])[0])
                result['template'] = antenna.default()
                if result['configured']:
                    result['preview'] = antenna.preview(result['profile'])
                self.send(200, result)
            elif url.path == '/satmodel.json':
                self.send(200, (ASSETS / 'satmodel.json').read_bytes(), 'application/json; charset=utf-8')
            elif url.path == '/api/iq/recordings':
                from soapypower.iq_session import recordings

                self.send(200, dict(recordings=recordings(control.sessions)))
            elif url.path == '/api/satellites/icon':
                from soapypower.satellite_media import icon

                query = parse_qs(url.query)
                self.send(200, icon(query.get('norad', [''])[0], query.get('name', [''])[0][:80]), 'image/svg+xml')
            elif url.path == '/api/satellites/photo':
                from soapypower.satellite_media import photo

                try:
                    raw, kind = photo(control.sessions, parse_qs(url.query).get('norad', [''])[0])
                    self.send(200, raw, kind)
                except ValueError:
                    self.send(404, {'error': 'No catalog photo for this satellite; the generic model is shown instead'})
                except OSError:
                    self.send(502, {'error': 'Catalog photo unavailable; the generic model is shown instead'})
            elif url.path == '/api/satellites/traceback-job':
                from soapypower.traceback_jobs import status

                self.send(200, status(control.sessions, parse_qs(url.query).get('id', [''])[0]))
            elif url.path == '/api/satellites/observed-traces':
                from soapypower.observed_traces import list_traces

                name = parse_qs(url.query).get('session', [''])[0]
                self.send(200, dict(session=name, **list_traces(control.session(name))))
            elif url.path == '/api/satellites/traceback':
                from soapypower.satellite_traceback import Archive
                from soapypower.satellites import sources

                query = parse_qs(url.query)
                cache, qth, frozen = sources(control.sessions, query.get('session', [None])[0])
                dossier = Archive(qth.parent).dossier(query.get('object', [''])[0])
                dossier['reference_scope'] = 'frozen session reference' if frozen else 'current local cache'
                from soapypower import external_sources

                external_sources.attach(dossier, control.sessions)
                self.send(200, dossier)
            elif url.path == '/api/satellites':
                self.send(200, control.satellite_view(parse_qs(url.query)))
            elif url.path == '/api/options':
                from soapypower.gui_jobs import catalog

                self.send(200, catalog())
            elif url.path == '/api/artifacts':
                from soapypower.gui_jobs import artifacts

                self.send(200, artifacts(control.sessions))
            elif url.path == '/api/expert':
                from soapypower.gui_jobs import job_detail

                self.send(200, job_detail(control.sessions, parse_qs(url.query).get('id', [''])[0]))
            elif url.path == '/api/diagnostics':
                query = parse_qs(url.query)
                result = dict(
                    instance_id=control.instance_id, **control.traces.snapshot(int(query.get('limit', ['50'])[0]))
                )
                if query.get('session'):
                    result['report'] = control.report_publication(query['session'][0])
                self.send(200, result)
            elif url.path == '/api/health':
                self.send(
                    200,
                    dict(service='soapy_power', instance_id=control.instance_id, pid=os.getpid(), unix_s=time.time()),
                )
            elif url.path == '/api/state':
                self.send(200, control.snapshot())
            elif url.path == '/api/session':
                self.send(200, control.detail(parse_qs(url.query).get('id', [''])[0]))
            elif url.path == '/api/sessions/package':
                ident = parse_qs(url.query).get('id', [''])[0]
                path = control.store.package(ident)
                self.send_file(
                    path, 'application/zip', {'Content-Disposition': 'attachment; filename="session-' + ident + '.zip"'}
                )
            elif url.path == '/api/visual-page':
                from soapypower.gui_visuals import pdf_page

                query = parse_qs(url.query)
                folder = control.session(query.get('id', [''])[0])
                relative = query.get('path', [''])[0]
                # Only published catalog entries may invoke the PDF parser.
                if relative not in {row['name'] for row in control.visuals(folder, limit=5001)}:
                    raise ValueError('Published PDF not found')
                path = (folder / relative).resolve()
                if not path.is_relative_to(folder.resolve()):
                    raise ValueError('Published PDF not found')
                data, pages = pdf_page(path, int(query.get('page', ['1'])[0]))
                self.send(200, data, 'image/png', {'X-PDF-Pages': str(pages)})
            elif url.path == '/api/visuals':
                query = parse_qs(url.query)
                name = query.get('id', [''])[0]
                if query.get('refresh') == ['1']:
                    with control.lock:
                        control.visual_cache.pop((name, 5001), None)
                self.send(
                    200,
                    control.visual_catalog(
                        name,
                        int(query.get('offset', ['0'])[0]),
                        int(query.get('limit', ['200'])[0]),
                        query.get('q', [''])[0],
                        query.get('kind', ['all'])[0],
                    ),
                )
            elif url.path == '/api/atlas':
                self.send(200, control.atlas(parse_qs(url.query).get('id', [''])[0]))
            elif url.path == '/api/meta':
                from soapypower.meta_analysis import status

                self.send(200, status(control.sessions))
            elif url.path == '/api/waterfalls':
                self.send(200, control.waterfalls(parse_qs(url.query).get('id', [''])[0]))
            elif url.path.startswith('/artifacts/'):
                from soapypower.gui_jobs import artifact

                p = artifact(control.sessions, unquote(url.path[len('/artifacts/') :]))
                if (
                    p.suffix.lower()
                    not in (
                        '.html',
                        '.pdf',
                        '.png',
                        '.gif',
                        '.jpg',
                        '.jpeg',
                        '.webp',
                        '.svg',
                        '.json',
                        '.jsonl',
                        '.gz',
                        '.npz',
                        '.npy',
                        '.csv',
                        '.txt',
                        '.log',
                        '.bin',
                    )
                    or not p.is_file()
                ):
                    raise ValueError('Unsupported artifact')
                self.send_file(
                    p,
                    mimetypes.guess_type(p.name)[0] or 'application/octet-stream',
                    {
                        'Content-Security-Policy': "sandbox allow-scripts allow-downloads; default-src 'self' data: blob:; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'none'"
                    },
                )
            elif url.path.startswith('/files/'):
                parts = unquote(url.path).split('/')
                folder = control.session(parts[2])
                rel = Path(*parts[3:])
                p = (folder / rel).resolve()
                if (
                    not parts[3:]
                    or parts[3] not in ('analysis', 'report')
                    or not (folder / parts[3]).resolve().is_relative_to(folder.resolve())
                    or not p.is_relative_to((folder / parts[3]).resolve())
                    or p.suffix.lower()
                    not in (
                        '.html',
                        '.pdf',
                        '.png',
                        '.gif',
                        '.jpg',
                        '.jpeg',
                        '.webp',
                        '.svg',
                        '.json',
                        '.csv',
                        '.txt',
                        '.jsonl',
                        '.gz',
                        '.log',
                        '.npz',
                        '.npy',
                    )
                    or not p.is_file()
                ):
                    raise ValueError('Report file not found')
                kind = mimetypes.guess_type(p.name)[0] or 'application/octet-stream'
                extra = (
                    {
                        'Content-Security-Policy': "sandbox allow-scripts allow-downloads; default-src 'self' data: blob:; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'none'"
                    }
                    if p.suffix.lower() == '.html'
                    else {
                        'Content-Security-Policy': "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:"
                    }
                    if p.suffix.lower() == '.svg'
                    else {}
                )
                self.send_file(p, kind, extra)
            else:
                self.send(404, {'error': 'Not found'})
        except (ValueError, IndexError, FileNotFoundError) as e:
            self.send(404, {'error': str(e)})
        except (OSError, TypeError, AttributeError, KeyError):
            LOG.exception('GUI read failed')
            self.send(500, {'error': 'Could not read session data; inspect gui.log'})

    def do_POST(self):
        c = self.server.control
        origin = self.headers.get('Origin')
        expected = 'http://' + self.headers.get('Host', '')
        if not self.trusted() or (origin and origin != expected) or self.headers.get('X-CSRF-Token') != c.token:
            self.send(403, {'error': 'Invalid local request token or origin'})
            return
        if self.path == '/api/sessions/import':
            try:
                if self.headers.get('Transfer-Encoding') or self.headers.get('Content-Type') != 'application/zip':
                    raise ValueError('Expected ZIP content with Content-Length')
                self.connection.settimeout(120)
                result = c.store.upload(self.rfile, int(self.headers.get('Content-Length', '0')))
                self.send(202, result)
            except (ValueError, TypeError) as error:
                self.send(400, {'error': str(error)})
            except RuntimeError as error:
                self.send(409, {'error': str(error)})
            except OSError:
                self.send(503, {'error': 'Package upload failed; retry when the service is ready'})
            return
        locked = False
        try:
            n = int(self.headers.get('Content-Length', '0'))
            if (
                not 0
                < n
                <= (
                    (12 * 1024 * 1024 if self.path == '/api/radio/decode' else 4 * 1024 * 1024)
                    if self.path
                    in ('/api/antenna', '/api/antenna/compile', '/api/satellites/traceback-job', '/api/radio/decode')
                    else 16384
                )
                or self.headers.get('Content-Type', '').split(';')[0] != 'application/json'
            ):
                raise ValueError('Expected a small JSON request')
            if self.headers.get('Transfer-Encoding'):
                raise ValueError('Transfer encoding is unsupported')
            raw = self.rfile.read(n)
            if len(raw) != n:
                raise ValueError('Incomplete request body')
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError('Expected an object')
            request_id = self.headers.get('X-Request-ID')
            if request_id and not re.fullmatch(r'[a-f0-9]{32}', request_id):
                raise ValueError('Invalid request ID')
            fingerprint = hashlib.sha256((self.path + json.dumps(data, sort_keys=True)).encode()).hexdigest()
            if self.path == '/api/radio/decode':
                if not c.radio_decode_lock.acquire(blocking=False):
                    raise RuntimeError('Packet decoder is busy; retry when it finishes')
                try:
                    answer = subprocess.run(
                        [c.satellites.python(), '-m', 'soapypower.packet_radio'],
                        input=json.dumps(data),
                        text=True,
                        capture_output=True,
                        timeout=45,
                        cwd=c.repo,
                        env=dict(os.environ, PYTHONPATH=str(c.repo)),
                    )
                    if answer.returncode:
                        raise ValueError(answer.stderr[-1000:] or 'Packet decoding failed')
                    decoded = json.loads(answer.stdout)
                finally:
                    c.radio_decode_lock.release()  # before the reply, so the next request is not refused as busy
                self.send(200, decoded)
                return
            c.action_lock.acquire()
            locked = True
            if request_id in c.responses:
                previous, answer, created = c.responses[request_id]
                if fingerprint != previous:
                    raise ValueError('Request ID was already used for different parameters')
                if time.monotonic() - created < 300:
                    self.send(200, answer)
                    return
                del c.responses[request_id]
            if self.path == '/api/sessions/save':
                result = c.store.save(data)
            elif self.path == '/api/sessions/cancel':
                if set(data) != {'id'}:
                    raise ValueError('Expected operation id only')
                result = c.store.cancel(data['id'])
            elif self.path == '/api/sessions/action':
                result = c.store.action(data)
            elif self.path == '/api/satellites/traceback-job':
                from soapypower.traceback_jobs import submit

                result = submit(c.repo, c.sessions, c.satellites.python(), data)
            elif self.path == '/api/meta/run':
                from soapypower.meta_analysis import start

                if data:
                    raise ValueError('The meta-analysis takes no options')
                result = start(c.repo, c.sessions, c.satellites.python())
            elif self.path == '/api/satellites/traceback-cancel':
                from soapypower.traceback_jobs import cancel

                if set(data) != {'id'}:
                    raise ValueError('Expected traceback job ID only')
                result = cancel(c.sessions, data['id'])
            elif self.path == '/api/antenna':
                from soapypower import antenna

                action = data.get('action')
                if action == 'clear' and set(data) == {'action'}:
                    result = antenna.save(c.sessions, None)
                elif action in ('save', 'preview') and set(data) == {'action', 'profile'}:
                    profile = antenna.validate(data['profile'])
                    result = antenna.save(c.sessions, profile) if action == 'save' else dict(profile=profile)
                    result['preview'] = antenna.preview(profile)
                else:
                    raise ValueError('Choose antenna save, preview or clear')
            elif self.path == '/api/geoqfh/map':
                result = c.map_context.start(data.get('radius_m', 1000))
            elif self.path == '/api/antenna/compile':
                # Bounded CPU child with no receiver lease or device access.
                from soapypower import antenna

                answer = subprocess.run(
                    [c.satellites.python(), '-m', 'soapypower.qfh', '-'],
                    input=json.dumps(data),
                    text=True,
                    capture_output=True,
                    timeout=12,
                    cwd=c.repo,
                    env=dict(os.environ, PYTHONPATH=str(c.repo)),
                )
                if answer.returncode:
                    raise ValueError(answer.stderr[-1500:] or 'QFH field generation failed')
                profile = antenna.validate(json.loads(answer.stdout))
                result = dict(profile=profile, preview=antenna.preview(profile))
            elif self.path == '/api/satellites/refresh':
                if data:
                    raise ValueError('Refresh does not accept external URLs or credentials')
                result = c.satellites.refresh()
            elif self.path == '/api/satellites/observer':
                result = c.satellite_observer(data)
            elif self.path == '/api/horizon':
                result = c.horizon_action(data)
            elif self.path == '/api/satellites/prepare':
                result = c.satellites.prepare(data)
            elif self.path == '/api/iq/plan':
                from soapypower.iq_session import plan

                result = plan(data)
            elif self.path == '/api/iq/decode':
                result = c.iq_decode(data)
            elif self.path == '/api/plan':
                from soapypower.gui_jobs import preflight

                result = preflight(data, c.repo, c.sessions)
            elif self.path == '/api/artifact':
                from soapypower.gui_jobs import create_artifact

                result = create_artifact(c.sessions, data)
            elif self.path == '/api/expert':
                result = c.expert(data)
            elif self.path == '/api/expert-control':
                from soapypower.gui_jobs import control

                if set(data) != {'id', 'action'}:
                    raise ValueError('Expected expert job id and action')
                result = control(c.sessions, data['id'], data['action'])
            elif self.path == '/api/scan':
                result = c.scan(data)
            elif self.path == '/api/scan-plan':
                result = c.scan_preview(data)
            elif self.path == '/api/cancel':
                if set(data) != {'job'}:
                    raise ValueError('Expected job only')
                result = c.cancel(data['job'])
            elif self.path == '/api/probe':
                if set(data) - {'device'} or data.get('device', 'b200') not in ('b200', 'bladerf'):
                    raise ValueError('Invalid probe')
                result = c.enqueue(['probe', '--device', data.get('device', 'b200')])
            elif self.path in ('/api/report', '/api/stop', '/api/abort', '/api/pause', '/api/resume', '/api/retry'):
                if set(data) != {'session'} and not (self.path == '/api/retry' and set(data) == {'session', 'mode'}):
                    raise ValueError('Expected session only, with optional retry mode')
                folder = c.session(data['session'])
                if self.path == '/api/report':
                    if not re.fullmatch(r'(superscan|hopscan|fullrange)-\d{8}-\d{6}', folder.name):
                        raise ValueError('This session does not support queued reanalysis')
                    manifest = json_file(folder / 'captures.json', {}) or {}
                    if c.building(folder):
                        raise RuntimeError('Report generation is already in progress')
                    if manifest.get('status') in ('running', 'paused') and c.supervisor_alive(folder, manifest):
                        raise RuntimeError('Finish or abort acquisition before generating a report')
                    result = c.enqueue(['scan', '--reanalyze', folder.name])
                elif self.path == '/api/retry':
                    result = c.retry(folder.name, data.get('mode'))
                else:
                    result = c.operate(
                        folder.name,
                        'abort' if self.path in ('/api/stop', '/api/abort') else self.path.rsplit('/', 1)[-1],
                    )
            else:
                self.send(404, {'error': 'Unknown action'})
                return
            if self.path in AUDITED:  # who changed acquisition state, for later attribution (no coordinates logged)
                LOG.info(
                    'action %s %s -> %s · client %s',
                    self.path,
                    json.dumps({k: data[k] for k in ('session', 'job', 'id', 'action', 'mode') if k in data}),
                    json.dumps(result.get('state') if isinstance(result, dict) else None),
                    re.sub(r'[^\x20-\x7e]', '?', self.headers.get('User-Agent') or '?')[:120],
                )
            if request_id:
                c.responses[request_id] = (fingerprint, result, time.monotonic())
                while len(c.responses) > 128:
                    c.responses.popitem(last=False)
            self.send(200, result)
        except (ValueError, KeyError, TypeError, UnicodeError, RecursionError) as e:
            self.send(400, {'error': str(e)})
        except RuntimeError as e:
            self.send(409, {'error': str(e)})
        except (OSError, subprocess.SubprocessError) as e:
            LOG.warning('GUI action failed: %s', e)
            self.send(503, {'error': 'Action could not be confirmed. Refresh job status before retrying.'})
        finally:
            if locked:
                c.action_lock.release()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--repo', default=os.environ.get('SPR_REPO', str(Path(__file__).resolve().parents[1])))
    p.add_argument('--sessions', default=os.environ.get('SPR_SESSIONS'))
    p.add_argument('--port', type=int, default=8765)
    p.add_argument('--no-browser', action='store_true')
    p.add_argument('--instance-id', default=None, help=argparse.SUPPRESS)
    p.add_argument('--log-file', default=None, help='Rotate service diagnostics at 2 MiB, retaining two backups')
    a = p.parse_args()
    if a.log_file:
        handler = RotatingFileHandler(a.log_file, maxBytes=2 * 1024 * 1024, backupCount=2, encoding='utf-8')
        logging.basicConfig(level=logging.INFO, handlers=[handler], format='%(asctime)s %(levelname)s %(message)s')
    if not 0 <= a.port <= 65535:
        p.error('port must be 0–65535')
    control = Control(a.repo, a.sessions or str(Path(a.repo) / 'sessions'))
    if a.instance_id:
        control.instance_id = a.instance_id
    server = Server(('127.0.0.1', a.port), control)
    url = 'http://127.0.0.1:' + str(server.server_port)
    print('soapy_power GUI: ' + url, flush=True)
    if not a.no_browser:
        webbrowser.open(url)

    def terminate(signum, frame):
        raise KeyboardInterrupt()

    previous = signal.signal(signal.SIGTERM, terminate)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        signal.signal(signal.SIGTERM, previous)
    return 0


if __name__ == '__main__':
    sys.exit(main())
