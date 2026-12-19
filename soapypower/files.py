"""Strict JSON, atomic artifact writing and transparent gzip raw evidence helpers."""
import gzip
import hashlib
import json
import math
import os
import tempfile
import zlib
from pathlib import Path


def _constant(value):
    raise ValueError('non-finite JSON constant: {}'.format(value))


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON field: {}'.format(key))
        result[key] = value
    return result


def _float(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError('JSON number exceeds float64 range')
    return value


def loads_json(text):
    return json.loads(text, parse_constant=_constant, parse_float=_float, object_pairs_hook=_object)


def load_json(path):
    return loads_json(Path(path).read_text(encoding='utf-8'))


def _atomic_write(path, emit, overwrite=False, before_publish=None):
    """Publish only after the complete producer succeeds and the file is fsynced."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name + '.', suffix='.tmp', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'wb') as stream:
            emit(stream)
            stream.flush()
            os.fsync(stream.fileno())
        if before_publish is not None:
            before_publish()
        if overwrite:
            os.replace(temporary, str(path))
        else:
            os.link(temporary, str(path))
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def write_json(path, value, overwrite=False, before_publish=None):
    """Publish strict JSON atomically; existing files require explicit overwrite.

    Default hard-link publication never replaces an existing destination. A
    filesystem without hard links fails rather than weakening that guarantee.
    Explicit overwrite uses atomic os.replace.
    """
    data = (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + '\n').encode('utf-8')
    _atomic_write(path, lambda stream: stream.write(data), overwrite, before_publish)


class GzipMemberWriter:
    """Standard concatenated gzip members with a bounded uncompressed member size.

    Concatenated members are ordinary RFC 1952 gzip and readable by gzip/zlib
    tools, while allowing tail readers to recover the final records without
    decompressing a multi-gigabyte capture from the beginning.
    """
    def __init__(self, target, member_size=1024 * 1024, compresslevel=6):
        if member_size < 1:
            raise ValueError('member size must be positive')
        self._owns = isinstance(target, (str, bytes, os.PathLike))
        self._file = open(target, 'wb') if self._owns else target
        self._member_size = int(member_size)
        self._compresslevel = int(compresslevel)
        self._compressor = zlib.compressobj(self._compresslevel, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
        self._member_bytes = 0
        self._closed = False

    def _new_member(self):
        self._compressor = zlib.compressobj(self._compresslevel, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
        self._member_bytes = 0

    def write(self, data):
        if self._closed:
            raise ValueError('write to closed gzip writer')
        view = memoryview(data)
        total = len(view)
        while view:
            if self._compressor is None:
                self._new_member()
            remaining = self._member_size - self._member_bytes
            part = view[:remaining]
            out = self._compressor.compress(part)
            if out:
                self._file.write(out)
            self._member_bytes += len(part)
            view = view[len(part):]
            if self._member_bytes >= self._member_size:
                self._file.write(self._compressor.flush(zlib.Z_FINISH))
                self._compressor = None
                self._member_bytes = 0
        return total

    def flush(self):
        if self._closed:
            return
        if self._compressor is not None and self._member_bytes:
            out = self._compressor.flush(zlib.Z_SYNC_FLUSH)
            if out:
                self._file.write(out)
        self._file.flush()

    def close(self):
        if self._closed:
            return
        try:
            if self._compressor is not None:
                out = self._compressor.flush(zlib.Z_FINISH)
                if out:
                    self._file.write(out)
                self._compressor = None
                self._member_bytes = 0
            self._file.flush()
        finally:
            self._closed = True
            if self._owns:
                self._file.close()

    @property
    def closed(self):
        return self._closed

    def readable(self):
        return False

    def writable(self):
        return True

    def seekable(self):
        return False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def write_json_lines(path, values, overwrite=False, before_publish=None):
    """Bounded-memory JSONL publication; a late producer failure publishes nothing."""
    path = Path(path)

    def emit(stream):
        target = GzipMemberWriter(stream) if path.suffix.lower() == GZIP_SUFFIX else stream
        try:
            count = 0
            for value in values:
                target.write((json.dumps(value, sort_keys=True, allow_nan=False) + '\n').encode('utf-8'))
                count += 1
            if not count:
                raise ValueError('cannot publish an empty JSONL artifact')
            if target is not stream:
                target.close()
        finally:
            if target is not stream and not target.closed:
                target.close()
    _atomic_write(path, emit, overwrite, before_publish)


def file_signature(path):
    """Identity/version metadata for detecting ordinary concurrent file changes."""
    stat = Path(path).stat()
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


class EvidenceSnapshot:
    """Reject source replacement/mutation before an offline artifact is published.

    Metadata checks detect ordinary concurrent writes, not a hostile filesystem
    that forges identity/time metadata. Content SHA-256 remains provenance data.
    """
    def __init__(self, paths=()):
        self._signatures = {}
        for path in paths:
            self.add(path)

    def add(self, path):
        # Keep the source spelling: resolving here would miss a symlink
        # retarget while its previous target remained unchanged.
        path = Path(path).absolute()
        signature = file_signature(path)
        if path in self._signatures and self._signatures[path] != signature:
            raise ValueError('input evidence changed during analysis: {}'.format(path))
        self._signatures[path] = signature

    def verify(self):
        for path, signature in self._signatures.items():
            if file_signature(path) != signature:
                raise ValueError('input evidence changed during analysis: {}'.format(path))

    def protect_output(self, output):
        if Path(output).resolve() in {path.resolve() for path in self._signatures}:
            raise ValueError('output must not replace input evidence')


# Raw JSONL evidence may be stored plain (.jsonl) or gzip-compressed (.jsonl.gz).
# Historical manifests keep their original .jsonl names and uncompressed SHA-256
# values; readers resolve missing .jsonl paths to .jsonl.gz and hash decompressed
# JSONL bytes. Explicit plain .jsonl files remain fully supported.
RAW_SUFFIX = '.jsonl'
GZIP_SUFFIX = '.gz'


def raw_path(path):
    """Resolve a logical raw path to the existing plain or gzip-compressed file."""
    path = Path(path)
    if path.is_file():
        return path
    if path.name.endswith(RAW_SUFFIX):
        compressed = path.with_name(path.name + GZIP_SUFFIX)
        if compressed.is_file():
            return compressed
    return path


def raw_logical_name(path):
    """Return the manifest-style logical name (capture.jsonl.gz -> capture.jsonl)."""
    name = Path(path).name
    return name[:-len(GZIP_SUFFIX)] if name.endswith(RAW_SUFFIX + GZIP_SUFFIX) else name


def open_raw(path, mode='rt', **kwargs):
    """Open raw evidence transparently as plain or gzip text/binary.

    Read modes resolve legacy .jsonl names to .jsonl.gz when the plain file is
    absent. Write modes never substitute another path and choose gzip from the
    requested suffix.
    """
    path = Path(path)
    reading = 'r' in mode and not any(flag in mode for flag in 'wax')
    if reading:
        path = raw_path(path)
    if path.suffix.lower() == GZIP_SUFFIX:
        if 't' in mode:
            kwargs.setdefault('encoding', 'utf-8')
        return gzip.open(path, mode, **kwargs)
    if 't' in mode:
        kwargs.setdefault('encoding', 'utf-8')
    return path.open(mode, **kwargs)


def _tolerant_gzip_chunks(stream, chunk_size=1024 * 1024):
    """Yield all recoverable decompressed bytes, stopping cleanly at a truncated tail."""
    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    eof = False
    while True:
        chunk = stream.read(chunk_size)
        if not chunk:
            break
        pending = chunk
        while pending:
            if eof:
                decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
                eof = False
            try:
                output = decompressor.decompress(pending)
            except zlib.error:
                return
            if output:
                yield output
            if decompressor.eof:
                eof = True
                pending = decompressor.unused_data
            else:
                pending = b''
    if not eof:
        try:
            tail = decompressor.flush()
        except zlib.error:
            tail = b''
        if tail:
            yield tail


def iter_raw_chunks(path, chunk_size=1024 * 1024):
    """Yield decompressed raw bytes; gzip tails truncated mid-stream are tolerated."""
    path = raw_path(path)
    if path.suffix.lower() != GZIP_SUFFIX:
        with path.open('rb') as stream:
            while True:
                chunk = stream.read(chunk_size)
                if not chunk:
                    break
                yield chunk
        return
    with path.open('rb') as stream:
        yield from _tolerant_gzip_chunks(stream, chunk_size)


def iter_raw_byte_lines(path):
    """Yield raw byte lines including their newline, plus any trailing fragment."""
    buffer = b''
    for chunk in iter_raw_chunks(path):
        buffer += chunk
        while True:
            index = buffer.find(b'\n')
            if index < 0:
                break
            yield buffer[:index + 1]
            buffer = buffer[index + 1:]
    if buffer:
        yield buffer


def iter_raw_lines(path):
    """Yield decoded text lines transparently from plain or gzip raw JSONL."""
    for line in iter_raw_byte_lines(path):
        yield line.decode('utf-8')


def raw_sha256(path):
    """SHA-256 of logical decompressed raw bytes (matches legacy uncompressed digests)."""
    digest = hashlib.sha256()
    for chunk in iter_raw_chunks(path):
        digest.update(chunk)
    return digest.hexdigest()
