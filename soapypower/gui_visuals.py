"""Bounded, read-only PDF raster previews for browsers without a PDF plugin."""

from collections import OrderedDict
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading

_SLOTS = threading.BoundedSemaphore(2)
_LOCK = threading.Lock()
_CACHE = OrderedDict()
_METADATA = OrderedDict()
CACHE_BYTES = 32 * 1024**2


def executable(name):
    found = shutil.which(name)
    if found:
        return found
    for root in ('/opt/local/bin', '/opt/homebrew/bin', '/usr/local/bin'):
        path = Path(root) / name
        if path.is_file():
            return str(path)
    raise ValueError('PDF page preview requires Poppler (pdfinfo and pdftoppm). Open the original PDF instead.')


def pdf_page(path, page):
    """Render at most one 2400 px page, two workers, six cached pages, no capture writes."""
    if isinstance(page, bool) or not isinstance(page, int) or not 1 <= page <= 10000:
        raise ValueError('PDF page must be between 1 and 10000')
    path = Path(path).resolve()
    stamp = path.stat()
    if not path.is_file() or path.suffix.lower() != '.pdf' or not 0 < stamp.st_size <= 512 * 1024**2:
        raise ValueError('PDF preview supports documents up to 512 MiB')
    key = (str(path), stamp.st_mtime_ns, stamp.st_size, page)
    with _LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
    if not _SLOTS.acquire(blocking=False):
        raise ValueError('Two PDF pages are rendering; retry shortly')
    try:
        info, renderer = executable('pdfinfo'), executable('pdftoppm')
        with tempfile.TemporaryDirectory(prefix='soapy-pdf-') as temporary:
            root = Path(temporary)
            with _LOCK:
                pages = _METADATA.get(key[:3])
            if pages is None:
                # Output goes to a temporary file so metadata cannot fill a pipe in memory.
                with (root / 'info').open('w+b') as output:
                    result = subprocess.run([info, str(path)], stdout=output, stderr=subprocess.DEVNULL, timeout=10)
                    output.seek(0)
                    metadata = output.read(65536).decode('utf-8', 'replace')
                match = re.search(r'^Pages:\s+(\d+)\s*$', metadata, re.MULTILINE)
                if result.returncode or not match:
                    raise ValueError('PDF metadata unavailable; document may be damaged or encrypted')
                pages = int(match[1])
                with _LOCK:
                    _METADATA[key[:3]] = pages
                    while len(_METADATA) > 32:
                        _METADATA.popitem(last=False)
            if page > pages:
                raise ValueError('Page exceeds the document length')
            result = subprocess.run(
                [
                    renderer,
                    '-f',
                    str(page),
                    '-l',
                    str(page),
                    '-singlefile',
                    '-scale-to',
                    '2400',
                    '-png',
                    str(path),
                    str(root / 'page'),
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
            )
            image = root / 'page.png'
            if result.returncode or not image.is_file() or image.stat().st_size > 32 * 1024**2:
                raise ValueError('PDF page could not be rendered within preview limits')
            data = image.read_bytes()
            if not data.startswith(b'\x89PNG\r\n\x1a\n'):
                raise ValueError('PDF renderer returned an invalid image')
            after = path.stat()
            if (stamp.st_mtime_ns, stamp.st_size) != (after.st_mtime_ns, after.st_size):
                raise ValueError('PDF changed during rendering; refresh files and retry')
        result = (data, pages)
        with _LOCK:
            _CACHE[key] = result
            while len(_CACHE) > 6 or sum(len(value[0]) for value in _CACHE.values()) > CACHE_BYTES:
                _CACHE.popitem(last=False)
        return result
    except subprocess.TimeoutExpired:
        raise ValueError('PDF page rendering timed out; open the original PDF or choose another page') from None
    finally:
        _SLOTS.release()
