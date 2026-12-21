"""Observed carrier traces a session has already measured, ready for satellite traceback.

The tracks come from the session's published interactive waterfalls (soapypower.waterfall_view): each Doppler or
drifting track is a list of (frequency, sweep row) points. Absolute UTC time of a point is the page's time origin plus the
measured start time of that row in the hop the frequency belongs to. Nothing here opens a receiver."""
import datetime as dt
import hashlib
import math
from pathlib import Path

from soapypower import waterfall_view as wv

MIN_POINTS, MIN_SPAN_S, MAX_SPAN_S, MAX_POINTS = 8, 30.0, 7200.0, 20000


def origin_unix(meta):
    """(seconds, precision_s): exact when the page stores t_ref_unix, else its whole-second start string."""
    exact = meta.get('t_ref_unix')
    if isinstance(exact, (int, float)) and math.isfinite(exact):
        return float(exact), 0.001
    try:
        stamp = dt.datetime.strptime(str(meta.get('start', '')).replace(' UTC', ''), '%Y-%m-%d %H:%M:%S').replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None, None
    return stamp.timestamp(), 1.0


def _points(meta, track, origin):
    f0, step, cols = float(meta['f0']), float(meta['step']), int(meta['cols'])
    hopcol, T = meta.get('hopcol') or [], meta['T']
    out, last = [], -math.inf
    for f_mhz, row in zip(track.get('f', []), track.get('r', [])):
        if not (isinstance(f_mhz, (int, float)) and isinstance(row, int) and 0 <= row < len(T)) or not math.isfinite(f_mhz):
            continue
        col = min(max(int(round((f_mhz - f0) / step)), 0), cols - 1)
        hop = hopcol[col] if col < len(hopcol) and hopcol[col] is not None and hopcol[col] >= 0 else 0
        try:
            rel = T[row][hop]
        except (IndexError, TypeError):
            continue
        if rel is None or not math.isfinite(rel):
            continue
        t = origin + float(rel)
        if t > last:
            out.append([round(t, 3), round(f_mhz * 1e6, 1)])
            last = t
    return out[:MAX_POINTS]


def list_traces(folder):
    """Usable observed traces of a session plus the number of tracks that were too short or incomplete."""
    folder = Path(folder)
    traces, skipped = [], 0
    for page in wv.list_waterfalls(folder):
        path = wv.page_path(folder, page['url'])
        meta = wv.read_meta(path)
        if not meta or 'T' not in meta:
            continue
        origin, precision = origin_unix(meta)
        if origin is None:
            continue
        digest = None
        for index, track in enumerate(meta.get('tracks') or []):
            if track.get('kind') == 'predicted':
                continue
            pts = _points(meta, track, origin)
            span = pts[-1][0] - pts[0][0] if len(pts) > 1 else 0.0
            if len(pts) < MIN_POINTS or not MIN_SPAN_S <= span <= MAX_SPAN_S:
                skipped += 1
                continue
            if digest is None:
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
            traces.append(dict(
                id=f"{page['url'].split('/', 3)[3]}#{index}", label=str(track.get('label') or f'track {index}'), kind=track.get('kind'),
                band=page['title'], part=page.get('part', ''), page=page['url'], samples=len(pts), span_s=round(span, 1),
                f_median_mhz=round(sorted(p[1] for p in pts)[len(pts) // 2] / 1e6, 6), t_start_unix=pts[0][0],
                time_precision_s=precision, source_sha256=digest, points=pts))
    traces.sort(key=lambda t: (-t['samples'], t['id']))
    return dict(traces=traces, skipped=skipped, note='Time origin comes from the waterfall page; whole-second precision applies to pages written before t_ref_unix was stored.')


def match(folder, origin, points):
    """The session's own trace `origin` when `points` are exactly its samples, else None. Lets a report say whether a
    submitted trace really is the one measured in the capture instead of repeating the browser's claim."""
    if not origin:
        return None
    for trace in list_traces(folder)['traces']:
        if trace['id'] == origin:
            same = [[float(t), float(f)] for t, f in points] == [[float(t), float(f)] for t, f in trace['points']]
            return {k: v for k, v in trace.items() if k != 'points'} if same else None
    return None
