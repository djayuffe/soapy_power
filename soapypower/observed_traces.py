"""Observed carrier traces a session has already measured, ready for satellite traceback.

Each report part keeps what its tracker measured in observatory-source.json: UTC at the middle of the dwell, frequency and
level per point. Reports without that file fall back to the tracks drawn in their waterfall pages. Nothing here opens a
receiver."""
import datetime as dt
import hashlib
import json
import math
from pathlib import Path

from soapypower import waterfall_view as wv

SOURCE, MAX_SOURCE = 'observatory-source.json', 64 * 1024 * 1024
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
    """[[unix_s, Hz], …] of a waterfall track: its own times when stored, else the middle of the cell's dwell."""
    f0, step, cols = float(meta['f0']), float(meta['step']), int(meta['cols'])
    hopcol, T, end = meta.get('hopcol') or [], meta['T'], meta.get('Tend') or []
    exact = track.get('t') if len(track.get('t') or []) == len(track.get('f') or []) else None
    out, last = [], -math.inf
    for i, (f_mhz, row) in enumerate(zip(track.get('f', []), track.get('r', []))):
        if not (isinstance(f_mhz, (int, float)) and isinstance(row, int) and 0 <= row < len(T)) or not math.isfinite(f_mhz):
            continue
        if exact:
            rel = exact[i]
        else:
            col = min(max(int(round((f_mhz - f0) / step)), 0), cols - 1)
            hop = hopcol[col] if col < len(hopcol) and hopcol[col] is not None and hopcol[col] >= 0 else 0
            try:
                rel = T[row][hop]
                stop = end[row][hop] if row < len(end) and hop < len(end[row]) else None
                if rel is not None and stop is not None:
                    rel = (rel + stop) / 2
            except (IndexError, TypeError):
                continue
        if rel is None or not math.isfinite(rel):
            continue
        t = origin + float(rel)
        if t > last:
            out.append([round(t, 3), round(f_mhz * 1e6, 1)])
            last = t
    return out[:MAX_POINTS]


def _usable(points):
    span = points[-1][0] - points[0][0] if len(points) > 1 else 0.0
    return len(points) >= MIN_POINTS and MIN_SPAN_S <= span <= MAX_SPAN_S


def _row(ident, label, kind, page, points, precision, digest, basis, fallback):
    return dict(id=ident, label=label, kind=kind, band=page['title'] if page else fallback, part=page.get('part', '') if page else ident.split('/')[1] if ident.count('/') > 1 else '',
                page=page['url'] if page else None, samples=len(points), span_s=round(points[-1][0] - points[0][0], 1),
                f_median_mhz=round(sorted(p[1] for p in points)[len(points) // 2] / 1e6, 6), t_start_unix=points[0][0],
                time_precision_s=precision, source_sha256=digest, basis=basis, points=points)


def _recorded(folder, part, pages):
    """Tracks from the report's own evidence file: exact mid-dwell UTC and unrounded frequency. None without that file."""
    base = folder / 'analysis' / part
    path = base / SOURCE
    try:
        if not path.is_file() or not path.resolve().is_relative_to(folder.resolve()) or path.stat().st_size > MAX_SOURCE:
            return None
        raw = path.read_bytes()
        data = json.loads(raw)
        tracks, values = data['meta']['tracks'], data['values']
    except (OSError, ValueError, KeyError, TypeError):
        return None
    digest, rows, skipped = hashlib.sha256(raw).hexdigest(), [], 0
    for track in tracks:
        points, last = [], -math.inf
        for t, f, *_ in values[track['o']:track['o'] + track['n']]:
            if t > last and math.isfinite(t) and math.isfinite(f):
                points.append([float(t), float(f)])
                last = t
        points = points[:MAX_POINTS]
        if not _usable(points):
            skipped += 1
            continue
        middle = float(track['ref']) / 1e6
        page = next((p for p, m in pages if p['f0_mhz'] <= middle <= p['f1_mhz']), None)
        # the page's label names the satellite the report associated with this track
        label = next((str(x['label']) for p, m in pages if p is page for x in m.get('tracks') or [] if x.get('kind') == track['kind'] and len(x.get('f') or []) == track['n']
                      and abs(x['f'][0] - values[track['o']][1] / 1e6) < 2e-6), None)
        rel = f'analysis/{part}/{SOURCE}' if part else f'analysis/{SOURCE}'
        rows.append(_row(f"{rel}#{track['id']}", label or f"{middle:.4f} {track['kind']} {(points[-1][1] - points[0][1]) / 1e3:+.2f} kHz", track['kind'], page, points, 0.001, digest,
                         'report evidence', f'{middle:.3f} MHz'))
    return rows, skipped


def list_traces(folder):
    """Usable observed traces of a session plus the number of tracks that were too short or incomplete.

    The report's evidence file is preferred: it holds what the tracker measured. Waterfall pages are the fallback; they
    round the frequency, older ones know the scan start only to a second and may place tracks on the wrong sweep."""
    folder = Path(folder)
    traces, skipped, parts = [], 0, {}
    for page in wv.list_waterfalls(folder):
        meta = wv.read_meta(wv.page_path(folder, page['url']))
        if meta:
            parts.setdefault(page.get('part', ''), []).append((page, meta))
    try:
        parts.update({p.parent.name: [] for p in (folder / 'analysis').glob('part-*/' + SOURCE) if p.parent.name not in parts})
        if (folder / 'analysis' / SOURCE).is_file():
            parts.setdefault('', [])
    except OSError:
        pass
    for part, pages in sorted(parts.items()):
        recorded = _recorded(folder, part, pages)
        if recorded is not None:
            traces += recorded[0]
            skipped += recorded[1]
            continue
        for page, meta in pages:
            origin, precision = origin_unix(meta)
            if origin is None or 'T' not in meta:
                continue
            digest = None
            for index, track in enumerate(meta.get('tracks') or []):
                if track.get('kind') == 'predicted':
                    continue
                points = _points(meta, track, origin)
                if not _usable(points):
                    skipped += 1
                    continue
                digest = digest or hashlib.sha256(wv.page_path(folder, page['url']).read_bytes()).hexdigest()
                traces.append(_row(f"{page['url'].split('/', 3)[3]}#{index}", str(track.get('label') or f'track {index}'), track.get('kind'), page, points, precision, digest,
                                   'waterfall page', ''))
    traces.sort(key=lambda t: (-t['samples'], t['id']))
    return dict(traces=traces, skipped=skipped, note='Times are the middle of each dwell. Traces read from a waterfall page made before exact times were stored are good to about a second.')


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
