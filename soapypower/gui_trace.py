"""Bounded local HTTP diagnostics. Never retain queries, bodies, tokens or file paths."""

from collections import Counter, deque
import datetime
import re
import threading

API_ROUTES = frozenset(
    '/api/' + name
    for name in (
        'state',
        'diagnostics',
        'session',
        'health',
        'options',
        'artifacts',
        'expert',
        'visuals',
        'visual-page',
        'atlas',
        'sessions/package',
        'sessions/save',
        'sessions/cancel',
        'sessions/action',
        'sessions/import',
        'satellites',
        'satellites/refresh',
        'satellites/observer',
        'satellites/prepare',
        'geoqfh/context',
        'geoqfh/catalog',
        'geoqfh/terrain',
        'geoqfh/geocode',
        'horizon',
        'horizon/terrain',
        'plan',
        'artifact',
        'expert-control',
        'scan',
        'scan-plan',
        'cancel',
        'probe',
        'report',
        'stop',
        'abort',
        'pause',
        'resume',
        'retry',
    )
)


def route(path):
    path = path.split('?', 1)[0]
    if path.startswith('/api/geoqfh/terrain/'):
        return '/api/geoqfh/terrain/:raster'
    if path == 'server-capacity':
        return path
    if path in API_ROUTES:
        return path
    if path.startswith('/files/'):
        return 'report-file'
    if path.startswith('/artifacts/'):
        return 'workbench-file'
    return 'static' if not path.startswith('/api/') else 'unknown-api'


def valid_id(value):
    return value if isinstance(value, str) and re.fullmatch(r'[a-f0-9]{32}', value) else None


class TraceLog:
    def __init__(self, capacity=256):
        self.events = deque(maxlen=capacity)
        self.lock = threading.Lock()
        self.total = 0
        self.errors = 0
        self.disconnected = 0

    def record(self, *, trace_id, operation_id, method, path, status, elapsed_ms, disconnected=False, job_id=None):
        if status < 400 and path.split('?', 1)[0] in ('/api/diagnostics', '/api/health'):
            return None
        with self.lock:
            self.total += 1
            self.errors += status >= 400
            self.disconnected += bool(disconnected)
            event = dict(
                sequence=self.total,
                job_id=job_id if isinstance(job_id, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,128}', job_id) else None,
                utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                trace_id=valid_id(trace_id),
                operation_id=valid_id(operation_id),
                method=method if method in ('GET', 'HEAD', 'POST') else 'OTHER',
                route=route(path),
                status=status,
                elapsed_ms=round(max(0, elapsed_ms), 2),
                disconnected=bool(disconnected),
            )
            self.events.append(event)
        return event

    def snapshot(self, limit=50):
        if type(limit) is not int or not 1 <= limit <= 256:
            raise ValueError('Trace limit must be between 1 and 256')
        with self.lock:
            window = list(self.events)
            return dict(
                capacity=self.events.maxlen,
                retained=len(window),
                requests=self.total,
                errors=self.errors,
                disconnected=self.disconnected,
                scope='Counters since web-service start; successful health/diagnostic reads excluded. Recent events are bounded. Queries, bodies, tokens and file paths are omitted.',
                routes=dict(Counter(event['route'] for event in window)),
                events=list(reversed(window[-limit:])),
            )
