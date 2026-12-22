"""Universal interactive waterfall: one viewer template, one writer, one per-session band listing.

Every analyser (tools/analyze_superscan.py, tools/hopscan_waterfall.py) writes its waterfall pages through
:func:`write_viewer`, and the receiver console lists the pages of any saved session through
:func:`list_waterfalls`, so a band such as "VHF 137-138 MHz (weather sats, Orbcomm, CubeSat)" is one entry in a
generic per-session view rather than a hard-coded page.

A viewer page is self-contained: ``meta`` (JSON) describes geometry, time axis, candidates, events and tracks;
the data are the uint8 quantised levels (rows x cols), gzip + base64. Nothing here touches a receiver.
"""
import base64
import gzip
import json
import re
from pathlib import Path
from urllib.parse import quote

TEMPLATE = Path(__file__).with_name('web') / 'waterfall' / 'viewer.html'
REQUIRED = ('title', 'rows', 'cols', 'f0', 'step', 'keep', 'nh', 'T', 'qlo', 'qstep', 'qlin', 'qtop', 'luts')
PAGE_GLOB = '*waterfall*.html'
MAX_DEPTH = 3          # analysis/part-01/superscan_waterfall_*.html
FOLDERS = ('analysis', 'report')
META_OPEN = '<script id="meta" type="application/json">'
_cache = {}


def viewer_template():
    return TEMPLATE.read_text(encoding='utf-8')


def validate_meta(meta, nbytes=None):
    missing = [key for key in REQUIRED if key not in meta]
    if missing:
        raise ValueError('waterfall meta lacks: ' + ', '.join(missing))
    if int(meta['rows']) < 1 or int(meta['cols']) < 1 or float(meta['step']) <= 0:
        raise ValueError('waterfall geometry must be positive')
    if nbytes is not None and nbytes != int(meta['rows']) * int(meta['cols']):
        raise ValueError(f"waterfall data are {nbytes} bytes, expected rows x cols = {int(meta['rows']) * int(meta['cols'])}")


def _json_for_script(value):
    # '</' would end the <script> element early; the JSON stays valid with the escape.
    return json.dumps(value, separators=(',', ':')).replace('</', '<\\/')


def render_html(meta, q_bytes):
    """The complete viewer page for ``meta`` and the quantised uint8 levels ``q_bytes`` (row-major)."""
    validate_meta(meta, len(q_bytes))
    blob = base64.b64encode(gzip.compress(q_bytes, 9)).decode('ascii')
    title = str(meta['title']).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    return (
        viewer_template()
        .replace('__META__', _json_for_script(meta))
        .replace('__DATA__', blob)
        .replace('__TITLE__', title)
    )


def write_viewer(path, meta, q_bytes):
    Path(path).write_text(render_html(meta, q_bytes), encoding='utf-8')
    return Path(path)


def read_meta(path):
    """The ``meta`` object of a viewer page, read without loading the (large) data block; None if absent."""
    path = Path(path)
    head = ''
    with path.open('r', encoding='utf-8', errors='replace') as stream:
        while True:
            chunk = stream.read(1 << 16)
            if not chunk:
                return None
            head += chunk
            start = head.find(META_OPEN)
            if start >= 0:
                end = head.find('</script>', start)
                if end >= 0:
                    try:
                        return json.loads(head[start + len(META_OPEN) : end])
                    except ValueError:
                        return None
            if len(head) > 1 << 25:
                return None


def slug(name):
    return re.sub(r'[^a-z0-9]+', '_', str(name).lower()).strip('_') or 'band'


def summarise(path, session, base):
    rel = path.relative_to(base)
    meta = read_meta(path)
    if not meta or 'rows' not in meta:
        return None
    cols, step, f0 = int(meta.get('cols', 0)), float(meta.get('step', 0)), float(meta.get('f0', 0))
    tracks = meta.get('tracks') or []
    return dict(
        name=path.name,
        slug=(slug(rel.parent.as_posix()) + '_' if rel.parent.parts else '') + slug(re.sub(r'^.*?_waterfall_?', '', path.stem) or meta.get('title', path.stem)),
        part=rel.parent.as_posix() if rel.parent.parts else '',
        title=str(meta.get('title') or path.stem),
        start=meta.get('start'),
        f0_mhz=round(f0, 6),
        f1_mhz=round(f0 + max(cols - 1, 0) * step, 6),
        rows=int(meta['rows']),
        cols=cols,
        span_s=meta.get('span'),
        records=meta.get('records'),
        unit=meta.get('unit'),
        candidates=len(meta.get('cands') or []),
        events=len(meta.get('events') or []),
        tracks=sum(1 for t in tracks if t.get('kind') != 'predicted'),
        predicted=sum(1 for t in tracks if t.get('kind') == 'predicted'),
        bytes=path.stat().st_size,
        url='/files/' + quote(session) + '/' + quote(base.name + '/' + rel.as_posix()),
    )


def _pages(directory, root, depth=1):
    """Pages by their published path: part-NN is a link to its current generation, so links are followed (inside root
    only) and hidden folders, which hold every generation including superseded ones, are not searched."""
    out = sorted(directory.glob(PAGE_GLOB))
    if depth < MAX_DEPTH:
        for child in sorted(directory.iterdir()):
            if not child.name.startswith('.') and child.is_dir() and child.resolve().is_relative_to(root):
                out += _pages(child, root, depth + 1)
    return out


def list_waterfalls(folder):
    """Every interactive waterfall page published inside the session folder, lowest frequency first.

    Only regular files that resolve inside ``analysis/`` or ``report/`` of the session are listed."""
    folder = Path(folder)
    rows = []
    try:
        root = folder.resolve()
    except (OSError, RuntimeError):
        return rows
    for sub in FOLDERS:
        base = folder / sub
        try:
            if not base.is_dir() or not base.resolve().is_relative_to(root):
                continue
            pages = _pages(base, base.resolve())
        except OSError:
            continue
        for path in pages:
            try:
                real = path.resolve()
                if not path.is_file() or not real.is_relative_to(base.resolve()):
                    continue
                stat = real.stat()
                key = (str(path), stat.st_mtime_ns, stat.st_size)
                if key not in _cache:
                    if len(_cache) > 256:
                        _cache.clear()
                    _cache[key] = summarise(path, folder.name, base)
                row = _cache[key]
            except (OSError, RuntimeError):
                continue
            if row:
                rows.append(dict(row))
    rows.sort(key=lambda r: (r['f0_mhz'], r['part'], r['name']))
    return rows


def page_path(folder, url):
    """Filesystem path of a listed page from its console URL, confined to the session folder."""
    from urllib.parse import unquote

    rel = unquote(url).split('/', 3)[3]
    path = (Path(folder) / rel).resolve()
    if not path.is_relative_to(Path(folder).resolve()):
        raise ValueError('page outside session')
    return path


def main(argv=None):
    import sys

    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print('usage: python -m soapypower.waterfall_view SESSION_DIR   (lists its interactive waterfalls as JSON)')
        return 2
    print(json.dumps(list_waterfalls(args[0]), indent=1))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
