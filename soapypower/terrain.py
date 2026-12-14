"""Terrain horizon from Kartverket DTM/DOM rasters (WCS 1.0 GeoTIFF), computed on the receiver host.

    python -m soapypower.terrain refresh  --sessions DIR [--agl 6] [--dom-exclude 15] [--refraction 1]
    python -m soapypower.terrain download --sessions DIR     fetch and cache rasters only; the mask is unchanged
    python -m soapypower.terrain apply    --sessions DIR [--agl ...]     recompute from the cached rasters
    python -m soapypower.terrain status   --sessions DIR

``refresh`` downloads five nested rasters around the observer in sessions/qth.json
(DTM 1 m +-250 m, DOM 1 m +-250 m, DTM 10 m +-5 km, DOM 4 m +-2 km, DTM 100 m +-50 km),
caches them privately in sessions/terrain/, marches 360 one-degree rays and stores
the horizon in qth.json (see soapypower.horizon).  The ray march is the GeoQFH V18
algorithm: steps from 2 m to 50 km, the finest raster that covers a point wins,
surface (DOM) heights are ignored within ``dom_exclude_m`` so the observer's own
roof or mast cannot fill the sky, Earth curvature d^2 / (2 k R).  Unknown data is
counted as missing coverage, never as clear sky.

Only the standard library and numpy are used: a small GeoTIFF reader handles the
uncompressed/LZW/Deflate/PackBits, striped or tiled, single-band rasters these
services return, and ETRS89 / UTM 33 (EPSG:25833) is computed with the Krueger
series (sub-millimetre inside the zone).
"""

import argparse
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import struct
import sys
import time
import urllib.parse
import urllib.request
import uuid
import zlib

WCS = {
    'dtm': 'https://wcs.geonorge.no/skwms1/wcs.hoyde-dtm-nhm-25833',
    'dom': 'https://wcs.geonorge.no/skwms1/wcs.hoyde-dom-nhm-25833',
}
JOBS = (('dtm', 250, 1), ('dom', 250, 1), ('dtm', 5000, 10), ('dom', 2000, 4), ('dtm', 50000, 100))
EPSG = 25833
UA = {'User-Agent': 'soapy_power-terrain/1 (+https://github.com/djayuffe/soapy_power)'}
MAX_BYTES = 64 * 1024 * 1024
R_EARTH = 6371000.0
DEFAULTS = dict(agl_m=6.0, dom_exclude_m=15.0, refraction_k=1.0)
LIMITS = dict(agl_m=(0.5, 200.0), dom_exclude_m=(0.0, 200.0), refraction_k=(1.0, 2.0))
ATTRIBUTION = 'Terrain © Kartverket (hoydedata.no), CC BY 4.0'
FINE_STEP_M = 2  # the ground height under the antenna must come from a raster at least this fine
STATE = 'terrain-job.json'
LOCK = '.terrain.lock'


# ---------------------------------------------------------------------------------------------- projection
def utm33(lat_deg, lon_deg):
    """ETRS89 geographic -> EPSG:25833 (GRS80, k0 0.9996, central meridian 15 E), Krueger 6th order."""
    a, f = 6378137.0, 1 / 298.257222101
    n = f / (2 - f)
    big_a = a / (1 + n) * (1 + n**2 / 4 + n**4 / 64 + n**6 / 256)
    alpha = (
        n / 2 - 2 * n**2 / 3 + 5 * n**3 / 16 + 41 * n**4 / 180 - 127 * n**5 / 288 + 7891 * n**6 / 37800,
        13 * n**2 / 48 - 3 * n**3 / 5 + 557 * n**4 / 1440 + 281 * n**5 / 630 - 1983433 * n**6 / 1935360,
        61 * n**3 / 240 - 103 * n**4 / 140 + 15061 * n**5 / 26880 + 167603 * n**6 / 181440,
        49561 * n**4 / 161280 - 179 * n**5 / 168 + 6601661 * n**6 / 7257600,
        34729 * n**5 / 80640 - 3418889 * n**6 / 1995840,
        212378941 * n**6 / 319334400,
    )
    e = math.sqrt(f * (2 - f))
    phi, lam = math.radians(lat_deg), math.radians(lon_deg - 15.0)
    t = math.sinh(math.atanh(math.sin(phi)) - e * math.atanh(e * math.sin(phi)))
    xi0 = math.atan2(t, math.cos(lam))
    eta0 = math.atanh(math.sin(lam) / math.sqrt(1 + t * t))
    xi = xi0 + sum(c * math.sin(2 * j * xi0) * math.cosh(2 * j * eta0) for j, c in enumerate(alpha, 1))
    eta = eta0 + sum(c * math.cos(2 * j * xi0) * math.sinh(2 * j * eta0) for j, c in enumerate(alpha, 1))
    return 500000.0 + 0.9996 * big_a * eta, 0.9996 * big_a * xi


def site(lat_deg, lon_deg):
    """Grid position, meridian convergence (rad, true north in grid) and point scale (GeoQFH convention)."""
    x, y = utm33(lat_deg, lon_deg)
    nx, ny = utm33(lat_deg + 0.01, lon_deg)
    lat = math.radians(lat_deg)
    dist = 0.01 * (111132.92 - 559.82 * math.cos(2 * lat) + 1.175 * math.cos(4 * lat))
    return dict(x=x, y=y, convergence=math.atan2(nx - x, ny - y), scale=math.hypot(nx - x, ny - y) / dist)


# --------------------------------------------------------------------------------------------- GeoTIFF
TYPES = {1: 'B', 2: 's', 3: 'H', 4: 'I', 5: 'II', 6: 'b', 7: 'B', 8: 'h', 9: 'i', 10: 'ii', 11: 'f', 12: 'd', 16: 'Q'}
SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}


def _lzw(data):
    """TIFF LZW (MSB-first, early change)."""
    out = bytearray()
    table = [bytes([i]) for i in range(256)] + [b'', b'']
    bits, bitpos, total = 9, 0, len(data) * 8
    previous = None
    while bitpos + bits <= total:
        byte, shift = divmod(bitpos, 8)
        chunk = int.from_bytes(data[byte : byte + 4].ljust(4, b'\0'), 'big')
        code = (chunk >> (32 - shift - bits)) & ((1 << bits) - 1)
        bitpos += bits
        if code == 256:
            table = table[:258]
            bits, previous = 9, None
            continue
        if code == 257:
            break
        if previous is None:
            entry = table[code]
        elif code < len(table):
            entry = table[code]
            table.append(previous + entry[:1])
        elif code == len(table):
            entry = previous + previous[:1]
            table.append(entry)
        else:
            raise ValueError('Corrupt LZW stream')
        out += entry
        previous = entry
        if len(table) + 1 >= (1 << bits) and bits < 12:
            bits += 1
    return bytes(out)


def _packbits(data):
    out, i = bytearray(), 0
    while i < len(data):
        n = data[i] - 256 if data[i] > 127 else data[i]
        i += 1
        if n >= 0:
            out += data[i : i + n + 1]
            i += n + 1
        elif n != -128:
            out += data[i : i + 1] * (1 - n)
            i += 1
    return bytes(out)


def read_geotiff(blob):
    """Decode a single-band GeoTIFF into (z float32 array with NaN, georeference dict)."""
    import numpy as np

    if len(blob) < 16 or blob[:2] not in (b'II', b'MM'):
        raise ValueError('Not a TIFF raster')
    order = '<' if blob[:2] == b'II' else '>'
    magic, ifd = struct.unpack(order + 'HI', blob[2:8])
    if magic != 42:
        raise ValueError('Unsupported TIFF variant (BigTIFF or corrupt)')
    count = struct.unpack(order + 'H', blob[ifd : ifd + 2])[0]
    tags = {}
    for i in range(count):
        entry = blob[ifd + 2 + 12 * i : ifd + 14 + 12 * i]
        tag, kind, n = struct.unpack(order + 'HHI', entry[:8])
        if kind not in TYPES:
            continue
        size = SIZES[kind] * n
        raw = entry[8 : 8 + size] if size <= 4 else blob[struct.unpack(order + 'I', entry[8:12])[0] :][:size]
        if len(raw) < size:
            raise ValueError('Truncated TIFF tag')
        if kind == 2:
            tags[tag] = raw.rstrip(b'\0').decode('latin-1')
        else:
            fmt = TYPES[kind]
            values = struct.unpack(order + fmt[0] * (n * len(fmt)), raw)
            if kind in (5, 10):
                values = tuple(
                    values[k] / values[k + 1] if values[k + 1] else math.nan for k in range(0, len(values), 2)
                )
            tags[tag] = values

    def one(tag, default=None):
        value = tags.get(tag)
        return default if value is None else value[0]

    width, height = one(256), one(257)
    if not width or not height or width * height > 25_000_000:
        raise ValueError('Raster size outside budget')
    if one(277, 1) != 1 or one(284, 1) != 1:
        raise ValueError('Only single-band rasters are supported')
    bits, fmt, compression, predictor = one(258, 1), one(339, 1), one(259, 1), one(317, 1)
    dtype = {
        (1, 8): 'u1',
        (1, 16): 'u2',
        (1, 32): 'u4',
        (2, 8): 'i1',
        (2, 16): 'i2',
        (2, 32): 'i4',
        (3, 32): 'f4',
        (3, 64): 'f8',
    }.get((fmt, bits))
    if dtype is None:
        raise ValueError('Unsupported sample format')
    dtype = np.dtype(dtype).newbyteorder(order)
    if 322 in tags:
        bw, bh, offsets, counts = one(322), one(323), tags[324], tags[325]
    else:
        bw, bh = width, min(height, one(278, height))
        offsets, counts = tags[273], tags[279]
    across, down = -(-width // bw), -(-height // bh)
    if len(offsets) != across * down or len(counts) != len(offsets):
        raise ValueError('Inconsistent TIFF block table')
    z = np.empty((height, width), dtype='f4')
    for index, (offset, length) in enumerate(zip(offsets, counts)):
        row, col = (index // across) * bh, (index % across) * bw
        if length == 0 or offset == 0:
            # Sparse block (GDAL/ArcGIS write empty blocks this way, e.g. open sea): no data, never zeros.
            z[row : row + bh, col : col + bw] = np.nan
            continue
        data = blob[offset : offset + length]
        if len(data) != length:
            raise ValueError('Truncated TIFF block')
        if compression == 5:
            data = _lzw(data)
        elif compression in (8, 32946):
            data = zlib.decompress(data)
        elif compression == 32773:
            data = _packbits(data)
        elif compression != 1:
            raise ValueError('Unsupported TIFF compression {}'.format(compression))
        rows_here = bh if 322 in tags else min(bh, height - (index // across) * bh)
        need = bw * rows_here * dtype.itemsize
        if len(data) < need:
            raise ValueError('Short TIFF block')
        if predictor == 3:
            # Floating-point predictor (TIFF TN3): byte-differenced rows of most-significant-first byte planes.
            planes = np.cumsum(np.frombuffer(data[:need], 'u1').reshape(rows_here, -1), axis=1, dtype='u1')
            planes = planes.reshape(rows_here, dtype.itemsize, bw).transpose(0, 2, 1)
            block = np.ascontiguousarray(planes).view(dtype.newbyteorder('>')).reshape(rows_here, bw).astype('f8')
        else:
            block = np.frombuffer(data[:need], dtype).reshape(rows_here, bw)
            if predictor == 2:  # horizontal differencing wraps in the sample's own integer width
                block = np.cumsum(block.astype(dtype.newbyteorder('=')), axis=1, dtype=dtype.newbyteorder('='))
            block = block.astype('f8')
        rows, cols = min(rows_here, height - row), min(bw, width - col)
        if rows > 0 and cols > 0:
            z[row : row + rows, col : col + cols] = block[:rows, :cols]
    nodata = tags.get(42113)
    if nodata:
        try:
            z[z == np.float32(float(nodata))] = np.nan
        except ValueError:
            pass
    z[~((z > -12000) & (z < 9000))] = np.nan  # fill values of ArcGIS/GDAL services
    keys = tags.get(34735, ())
    geokeys = {keys[k]: keys[k + 3] for k in range(4, len(keys), 4)} if len(keys) >= 4 else {}
    if 33550 in tags and 33922 in tags:
        sx, sy = tags[33550][:2]
        i0, j0, _, x0, y0 = tags[33922][:5]
        x0, y1 = x0 - i0 * sx, y0 + j0 * sy
    elif 34264 in tags:
        m = tags[34264]
        if m[1] or m[4]:
            raise ValueError('Rotated rasters are unsupported')
        sx, sy, x0, y1 = m[0], -m[5], m[3], m[7]
    else:
        raise ValueError('Raster has no georeference')
    if geokeys.get(1025) == 2:  # PixelIsPoint: tie point is a pixel centre
        x0, y1 = x0 - sx / 2, y1 + sy / 2
    if not (sx > 0 and sy > 0):
        raise ValueError('Invalid raster pixel size')
    geo = dict(
        epsg=geokeys.get(3072), w=width, h=height, dx=sx, dy=sy, x0=x0, y1=y1, x1=x0 + sx * width, y0=y1 - sy * height
    )
    return z, geo


def write_geotiff(z, geo):
    """Normalized cache raster: little-endian float32, 64-row strips, uncompressed, NaN = no data.

    Every reader in use (this module and geotiff.js in the browser) decodes it, whatever compression,
    tiling or sparse blocks the service used."""
    import numpy as np

    z = np.ascontiguousarray(np.asarray(z, dtype='<f4'))
    height, width = z.shape
    rows = 64
    strips = [z[r : r + rows].tobytes() for r in range(0, height, rows)]
    nodata = b'nan\0'
    geokeys = (1, 1, 0, 3, 1024, 0, 1, 1, 1025, 0, 1, 1, 3072, 0, 1, EPSG)
    entries = [
        (256, 4, (width,)),
        (257, 4, (height,)),
        (258, 3, (32,)),
        (259, 3, (1,)),
        (262, 3, (1,)),
        (273, 4, None),
        (277, 3, (1,)),
        (278, 3, (rows,)),
        (279, 4, tuple(len(b) for b in strips)),
        (284, 3, (1,)),
        (339, 3, (3,)),
        (33550, 12, (geo['dx'], geo['dy'], 0.0)),
        (33922, 12, (0.0, 0.0, 0.0, geo['x0'], geo['y1'], 0.0)),
        (34735, 3, geokeys),
        (42113, 2, nodata),
    ]
    letter = {3: 'H', 4: 'I', 12: 'd'}

    def payload(kind, values):
        return values if kind == 2 else struct.pack('<' + letter[kind] * len(values), *values)

    extra_at = 8 + 2 + 12 * len(entries) + 4
    sizes = [len(payload(k, v if v is not None else (0,) * len(strips))) for _, k, v in entries]
    data_at = extra_at + sum(n + (n & 1) for n in sizes if n > 4)
    offsets, position = [], data_at
    for strip in strips:
        offsets.append(position)
        position += len(strip)
    ifd, extra = bytearray(struct.pack('<H', len(entries))), bytearray()
    for tag, kind, values in entries:
        values = tuple(offsets) if values is None else values
        raw = payload(kind, values)
        count = len(raw) if kind == 2 else len(values)
        if len(raw) <= 4:
            ifd += struct.pack('<HHI', tag, kind, count) + raw.ljust(4, b'\0')
        else:
            ifd += struct.pack('<HHII', tag, kind, count, extra_at + len(extra))
            extra += raw + (b'\0' if len(raw) & 1 else b'')
    ifd += struct.pack('<I', 0)
    return b'II' + struct.pack('<HI', 42, 8) + bytes(ifd) + bytes(extra) + b''.join(strips)


# ----------------------------------------------------------------------------------------------- sampling
def sample(raster, x, y):
    """Bilinear height at grid points (GeoQFH sampleRaster); NaN outside or next to missing data."""
    import numpy as np

    g, z = raster['geo'], raster['z']
    u = (np.asarray(x) - g['x0']) / g['dx'] - 0.5
    v = (g['y1'] - np.asarray(y)) / g['dy'] - 0.5
    inside = (u >= 0) & (v >= 0) & (u < g['w'] - 1) & (v < g['h'] - 1)
    i = np.where(inside, np.floor(u), 0).astype(np.int64)
    j = np.where(inside, np.floor(v), 0).astype(np.int64)
    a, b = u - i, v - j
    p0, p1, p2, p3 = z[j, i], z[j, i + 1], z[j + 1, i], z[j + 1, i + 1]
    value = (1 - b) * ((1 - a) * p0 + a * p1) + b * ((1 - a) * p2 + a * p3)
    return np.where(inside, value, np.nan)


def layered(rasters, x, y):
    """Finest raster first: the first valid sample wins (GeoQFH layerHeight)."""
    import numpy as np

    out = np.full(np.shape(x), np.nan)
    for raster in sorted(rasters, key=lambda r: r['geo']['dx']):
        hole = np.isnan(out)
        if not hole.any():
            break
        out[hole] = sample(raster, np.asarray(x)[hole], np.asarray(y)[hole])
    return out


def steps():
    out, d = [], 2.0
    while d <= 50000:
        out.append(d)
        d += 1.5 if d < 300 else 5 if d < 2000 else 12 if d < 5000 else 100
    return out


def params(values=None):
    out = dict(DEFAULTS)
    for key, value in (values or {}).items():
        if key not in LIMITS:
            raise ValueError('Unknown terrain parameter ' + key)
        low, high = LIMITS[key]
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or not low <= value <= high
        ):
            raise ValueError('{} must be between {} and {}'.format(key, low, high))
        out[key] = float(value)
    return out


def horizon(rasters, where, settings):
    """360 one-degree horizon samples: elevation (deg), obstacle distance (m) and data coverage (0..1)."""
    import numpy as np

    dtm = [r for r in rasters if r['kind'] == 'dtm']
    dom = [r for r in rasters if r['kind'] == 'dom']
    fine = [r for r in dtm if r['geo']['dx'] <= FINE_STEP_M]
    ground = float(layered(fine, np.array([where['x']]), np.array([where['y']]))[0]) if fine else math.nan
    if not math.isfinite(ground):
        # A coarse model can be metres off at the antenna and tilts every near obstacle; refuse rather than guess.
        raise ValueError('No {} m terrain model at the observer; the ground height is unknown'.format(FINE_STEP_M))
    z0 = ground + settings['agl_m']
    reff = R_EARTH * max(1.0, settings['refraction_k'])
    d = np.asarray(steps())
    az = np.radians(np.arange(360.0))[:, None] + where['convergence']
    x = where['x'] + d[None, :] * where['scale'] * np.sin(az)
    y = where['y'] + d[None, :] * where['scale'] * np.cos(az)
    z = layered(dtm, x, y)
    near = np.broadcast_to(d[None, :] < settings['dom_exclude_m'], z.shape)
    if dom:
        surface = layered(dom, x, y)
        surface[near] = np.nan
        z = np.where(np.isnan(z), surface, np.where(np.isnan(surface), z, np.maximum(z, surface)))
    h = z - z0 - d[None, :] ** 2 / (2 * reff)
    angle = np.arctan2(h, d[None, :])
    valid = np.isfinite(angle)
    best = np.where(valid, angle, -np.inf)
    index = np.argmax(best, axis=1)
    rows = np.arange(360)
    has = valid.any(axis=1)
    el = np.where(has, np.degrees(best[rows, index]), 0.0)
    dist = np.where(has, d[index], np.nan)
    cover = valid.sum(axis=1) / len(d)
    reach = np.where(valid, d[None, :], 0).max(axis=1)
    complete = (cover > 0.98) & (reach > 40000)
    return dict(
        el_deg=el.tolist(),
        dist_m=[None if not math.isfinite(v) else float(v) for v in dist],
        cover=cover.tolist(),
        complete=complete.tolist(),
        ground_m=ground,
    )


# ----------------------------------------------------------------------------------------------- fetching
def _get(url, timeout):
    request = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise ValueError('Response exceeds {} MB'.format(MAX_BYTES >> 20))
        return body, response.headers.get('Content-Type', '')


def coverage_name(capabilities, kind):
    """The elevation coverage for kind ('dtm'/'dom'); hillshade (skyggerelieff) products are never chosen."""
    import xml.etree.ElementTree as ET

    root = ET.fromstring(capabilities)
    names = []
    for brief in root.iter():
        if brief.tag.rsplit('}', 1)[-1] == 'CoverageOfferingBrief':
            for child in brief:
                if child.tag.rsplit('}', 1)[-1] == 'name' and child.text:
                    names.append(child.text.strip())
    usable = [
        n
        for n in names
        if kind in n.lower() and not any(w in n.lower() for w in ('skygge', 'relieff', 'shade', 'hill'))
    ]
    if not names:
        raise ValueError('No WCS 1.0 coverage advertised')
    if len(usable) != 1:
        raise ValueError('Ambiguous or missing {} coverage: {}'.format(kind, ', '.join(names)))
    return usable[0]


def fetch_one(kind, cx, cy, radius, step, getter=_get):
    base = WCS[kind]
    caps, _ = getter(base + '?service=WCS&version=1.0.0&request=GetCapabilities', 60)
    name = coverage_name(caps, kind)
    n = math.ceil(2 * radius / step)
    query = urllib.parse.urlencode(
        dict(
            service='WCS',
            version='1.0.0',
            request='GetCoverage',
            coverage=name,
            CRS='EPSG:{}'.format(EPSG),
            BBOX=','.join(str(v) for v in (cx - radius, cy - radius, cx + radius, cy + radius)),
            WIDTH=n,
            HEIGHT=n,
            FORMAT='GeoTIFF',
        )
    )
    blob, kind_header = getter(base + '?' + query, 120)
    if blob[:2] not in (b'II', b'MM'):
        raise ValueError(
            'Service returned {} instead of GeoTIFF: {}'.format(
                kind_header or 'data', blob[:160].decode('utf-8', 'replace')
            )
        )
    z, geo = read_geotiff(blob)
    if (
        geo['epsg'] != EPSG
        or abs((geo['x0'] + geo['x1']) / 2 - cx) > 2 * step
        or abs((geo['y0'] + geo['y1']) / 2 - cy) > 2 * step
    ):
        raise ValueError('Unexpected raster CRS or extent')
    return blob, name, z, geo


def private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def fetch(sessions, qth, progress=lambda text: None, getter=_get):
    """Download every job into a fresh private folder, then swap it in as sessions/terrain."""
    sessions = Path(sessions)
    where = site(float(qth['lat_deg']), float(qth['lon_deg']))
    stage = private_dir(sessions / ('.terrain-' + uuid.uuid4().hex))
    rasters, errors = [], []
    try:
        for number, (kind, radius, step) in enumerate(JOBS, 1):
            progress('Downloading {} +-{} m at {} m ({}/{})'.format(kind.upper(), radius, step, number, len(JOBS)))
            try:
                blob, name, z, geo = fetch_one(kind, where['x'], where['y'], radius, step, getter)
            except Exception as error:  # collected so the failure names every layer, then the download fails
                errors.append('{} +-{} m: {}'.format(kind, radius, error))
                continue
            file = '{}-{}-{}.tif'.format(number - 1, kind, radius)
            normalized = write_geotiff(z, geo)
            (stage / file).write_bytes(normalized)
            rasters.append(
                dict(
                    file=file,
                    kind=kind,
                    coverage=name,
                    radius_m=radius,
                    step_m=step,
                    bytes=len(normalized),
                    sha256=hashlib.sha256(normalized).hexdigest(),
                    source_sha256=hashlib.sha256(blob).hexdigest(),
                    valid_fraction=round(float((z == z).mean()), 4),
                    **{k: geo[k] for k in ('w', 'h', 'dx', 'dy', 'x0', 'y0', 'x1', 'y1')},
                )
            )
        if errors:  # all layers or nothing, as for the SatNOGS cache: a degraded cache never replaces a good one
            raise RuntimeError('Terrain download incomplete; the previous cache is kept: ' + '; '.join(errors))
        manifest = dict(
            version=1,
            source='Kartverket WCS (wcs.geonorge.no), EPSG:25833, heights in the source vertical datum',
            attribution=ATTRIBUTION,
            fetched_utc=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
            position=dict(lat_deg=float(qth['lat_deg']), lon_deg=float(qth['lon_deg'])),
            site=where,
            rasters=rasters,
            errors=errors,
        )
        (stage / 'manifest.json').write_text(json.dumps(manifest, indent=1) + '\n', encoding='utf-8')
        target = sessions / 'terrain'
        old = sessions / ('.terrain-old-' + uuid.uuid4().hex)
        if target.exists():
            os.replace(target, old)
        os.replace(stage, target)
        shutil.rmtree(old, ignore_errors=True)
        return manifest
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def manifest(sessions):
    path = Path(sessions) / 'terrain' / 'manifest.json'
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict) or value.get('version') != 1 or not isinstance(value.get('rasters'), list):
        raise ValueError('Invalid terrain cache manifest')
    return value


def matches(value, qth):
    from soapypower.horizon import POSITION_TOLERANCE_M, separation_m

    p = value.get('position') or {}
    try:
        return (
            separation_m(float(p['lat_deg']), float(p['lon_deg']), float(qth['lat_deg']), float(qth['lon_deg']))
            <= POSITION_TOLERANCE_M
        )
    except (KeyError, TypeError, ValueError):
        return False


def observer_position(sessions):
    """lat/lon of sessions/qth.json without the numpy-backed satellite stack (GUI process)."""
    qth = json.loads((Path(sessions) / 'qth.json').read_bytes())
    if not isinstance(qth, dict):
        raise ValueError('Observer must be an object')
    for key, limit in (('lat_deg', 90), ('lon_deg', 180)):
        value = qth.get(key)
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or abs(value) > limit
        ):
            raise ValueError('Observer position required')
    return qth


def raster_file(sessions, index):
    """Path of cached raster ``index`` for the browser, only while the cache belongs to the observer."""
    sessions = Path(sessions)
    value = manifest(sessions)
    qth = observer_position(sessions)
    if not matches(value, qth):
        raise ValueError('Terrain cache belongs to another position')
    if not isinstance(index, int) or not 0 <= index < len(value['rasters']):
        raise ValueError('Unknown terrain raster')
    name = value['rasters'][index]['file']
    path = (sessions / 'terrain' / name).resolve()
    if not path.is_relative_to((sessions / 'terrain').resolve()) or path.suffix != '.tif' or not path.is_file():
        raise ValueError('Terrain raster missing')
    return path


def load(sessions, value):
    rasters = []
    for item in value['rasters']:
        blob = (Path(sessions) / 'terrain' / item['file']).read_bytes()
        if hashlib.sha256(blob).hexdigest() != item['sha256']:
            raise ValueError('Terrain cache changed on disk: ' + item['file'])
        z, geo = read_geotiff(blob)
        rasters.append(dict(kind=item['kind'], z=z, geo=geo))
    return rasters


def compute(sessions, qth, settings, value=None):
    from soapypower import horizon as mask

    value = value or manifest(sessions)
    if not matches(value, qth):
        raise ValueError('Terrain cache belongs to another position; refresh terrain')
    result = horizon(load(sessions, value), site(float(qth['lat_deg']), float(qth['lon_deg'])), settings)
    complete = sum(result['complete'])
    detail = dict(
        settings,
        ground_m=round(result['ground_m'], 2),
        verified_azimuths=complete,
        rasters=[{k: r[k] for k in ('kind', 'radius_m', 'step_m', 'valid_fraction')} for r in value['rasters']],
        failed_layers=value.get('errors', []),
        fetched_utc=value.get('fetched_utc'),
        attribution=ATTRIBUTION,
    )
    label = 'Kartverket DTM/DOM terrain, antenna {:g} m AGL'.format(settings['agl_m'])
    return mask.build(
        'terrain', result['el_deg'], qth, params=detail, dist_m=result['dist_m'], cover=result['cover'], label=label
    )


# ------------------------------------------------------------------------------------------------ jobs
def write_state(sessions, value):
    from soapypower.gui_jobs import publish

    publish(
        Path(sessions) / STATE, dict(value, updated_utc=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'))
    )


def read_state(sessions):
    path = Path(sessions) / STATE
    try:
        value = json.loads(path.read_bytes())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return dict(state='invalid', error='Terrain job status is unreadable')
    if not isinstance(value, dict):
        return dict(state='invalid', error='Invalid terrain job status')
    if value.get('state') in ('running', 'starting'):
        from soapypower.gui_service import file_lock

        try:
            age = (
                time.time()
                - dt.datetime.fromisoformat(value.get('updated_utc') or value.get('started_utc')).timestamp()
            )
        except (TypeError, ValueError):
            age = math.inf
        if value['state'] == 'running' or age > 60:  # a starting worker may not hold its lock yet
            try:
                with file_lock(Path(sessions) / LOCK, blocking=False):
                    value = dict(
                        value,
                        state='interrupted',
                        error='Terrain worker ended before finishing; the previous mask is unchanged',
                    )
            except BlockingIOError:
                pass
    return value


def run(mode, sessions, settings, min_elevation_deg=None, getter=_get):
    """Worker body: one job at a time, durable state, the stored mask only changes on success."""
    from soapypower import horizon as mask
    from soapypower.gui_service import file_lock
    from soapypower.satellites import backend, observer

    sessions = Path(sessions)
    with file_lock(sessions / LOCK, blocking=False):
        started = dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')
        base = dict(state='running', mode=mode, pid=os.getpid(), started_utc=started, params=settings)
        write_state(sessions, dict(base, step='Reading observer'))
        try:
            qth = observer(backend(Path(__file__).resolve().parents[1]), sessions / 'qth.json')
            value = None
            if mode in ('refresh', 'download'):
                value = fetch(sessions, qth, lambda text: write_state(sessions, dict(base, step=text)), getter)
                if mode == 'download':
                    write_state(
                        sessions,
                        dict(
                            base,
                            state='finished',
                            step='Terrain cached; mask unchanged',
                            finished_utc=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
                            failed_layers=value.get('errors', []),
                        ),
                    )
                    return None
            elif not (sessions / 'terrain' / 'manifest.json').is_file():
                raise ValueError('No terrain cache yet; download terrain first')
            write_state(sessions, dict(base, step='Computing 360 degree horizon'))
            stored = compute(sessions, qth, settings, value)
            mask.store(sessions, stored, min_elevation_deg)
            floor = mask.floor_deg(qth, min_elevation_deg)
            summary = mask.summary(stored['el_deg'], floor)
            write_state(
                sessions,
                dict(
                    base,
                    state='finished',
                    step='Mask published',
                    finished_utc=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
                    summary=summary,
                    failed_layers=stored['params'].get('failed_layers', []),
                ),
            )
            return stored
        except Exception as error:
            write_state(
                sessions,
                dict(
                    base,
                    state='failed',
                    step='Failed',
                    error=str(error)[:600],
                    finished_utc=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
                ),
            )
            raise


def status(sessions):
    from soapypower import horizon as mask

    sessions = Path(sessions)
    out = dict(job=read_state(sessions), attribution=ATTRIBUTION)
    try:
        qth = json.loads((sessions / 'qth.json').read_bytes())
        if not isinstance(qth, dict):
            raise ValueError('observer is not an object')
    except (OSError, ValueError):
        qth = None
    out['observer'] = (
        None if qth is None else {k: qth.get(k) for k in ('lat_deg', 'lon_deg', 'alt_m', 'min_elevation_deg')}
    )
    out['mask'] = mask.public(qth, detail=True) if qth is not None else dict(state='none')
    try:
        value = manifest(sessions)
        out['terrain'] = dict(
            cached=True,
            current=qth is not None and matches(value, qth),
            fetched_utc=value.get('fetched_utc'),
            errors=value.get('errors', []),
            source=value.get('source'),
            rasters=[
                {k: r[k] for k in ('kind', 'coverage', 'radius_m', 'step_m', 'w', 'h', 'bytes', 'valid_fraction')}
                for r in value['rasters']
            ],
        )
        if out['terrain']['current']:
            out['terrain']['site'] = {k: value['site'][k] for k in ('convergence', 'scale')}
    except FileNotFoundError:
        out['terrain'] = dict(cached=False)
    except (OSError, ValueError, KeyError, TypeError) as error:
        out['terrain'] = dict(cached=False, error=str(error))
    return out


class TerrainService:
    """GUI side: starts detached workers; their lock and state file stay authoritative across GUI restarts."""

    def __init__(self, repo, sessions):
        self.repo, self.sessions = Path(repo), Path(sessions)

    def python(self):
        candidate = self.sessions / '.venv/bin/python'
        return str(candidate) if candidate.is_file() else sys.executable

    def start(self, mode, settings, min_elevation_deg=None):
        import subprocess
        import threading

        from soapypower.gui_service import file_lock

        if mode not in ('refresh', 'download', 'apply'):
            raise ValueError('Unknown terrain job')
        settings = params(settings)
        try:
            with file_lock(self.sessions / LOCK, blocking=False):
                pass
        except BlockingIOError:
            return dict(state='running')
        command = [
            self.python(),
            '-m',
            'soapypower.terrain',
            mode,
            '--sessions',
            str(self.sessions),
            '--agl',
            repr(settings['agl_m']),
            '--dom-exclude',
            repr(settings['dom_exclude_m']),
            '--refraction',
            repr(settings['refraction_k']),
        ]
        if min_elevation_deg is not None:
            command += ['--min-elevation', repr(float(min_elevation_deg))]
        write_state(
            self.sessions,
            dict(
                state='starting',
                mode=mode,
                step='Starting worker',
                params=settings,
                started_utc=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
            ),
        )
        with (self.sessions / 'terrain-job.log').open('ab') as log:
            child = subprocess.Popen(
                command,
                stdout=log,
                stderr=log,
                stdin=subprocess.DEVNULL,
                env=dict(os.environ, PYTHONPATH=str(self.repo)),
                start_new_session=True,
            )
        threading.Thread(target=child.wait, daemon=True).start()
        return dict(state='starting', pid=child.pid)


def horizon_floor(value):
    from soapypower.horizon import floor_deg

    return floor_deg({}, value)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('mode', choices=['refresh', 'download', 'apply', 'status'])
    parser.add_argument('--sessions', required=True, type=Path)
    parser.add_argument('--agl', type=float, default=DEFAULTS['agl_m'], help='antenna height above ground (m)')
    parser.add_argument(
        '--dom-exclude', type=float, default=DEFAULTS['dom_exclude_m'], help='ignore surface model within (m)'
    )
    parser.add_argument(
        '--refraction', type=float, default=DEFAULTS['refraction_k'], help='effective Earth radius factor k'
    )
    parser.add_argument('--min-elevation', type=float, default=None, help='also set the minimum elevation floor (deg)')
    args = parser.parse_args(argv)
    if args.mode == 'status':
        print(json.dumps(status(args.sessions), indent=1, allow_nan=False))
        return 0
    try:
        settings = params(dict(agl_m=args.agl, dom_exclude_m=args.dom_exclude, refraction_k=args.refraction))
        if args.min_elevation is not None:
            horizon_floor(args.min_elevation)
    except ValueError as error:
        print('terrain: ' + str(error), file=sys.stderr)
        return 2
    started = time.monotonic()
    try:
        stored = run(args.mode, args.sessions, settings, args.min_elevation)
    except BlockingIOError:
        print('terrain: another terrain job is running', file=sys.stderr)
        return 75
    except Exception as error:
        print('terrain: ' + str(error), file=sys.stderr)
        return 1
    from soapypower.horizon import summary

    if stored is None:
        print(
            json.dumps(dict(state='finished', mode='download', seconds=round(time.monotonic() - started, 1)), indent=1)
        )
        return 0
    print(
        json.dumps(
            dict(
                state='finished',
                seconds=round(time.monotonic() - started, 1),
                label=stored['label'],
                summary=summary(stored['el_deg']),
                failed_layers=stored['params'].get('failed_layers', []),
            ),
            indent=1,
        )
    )
    return 0


if __name__ == '__main__':
    sys.exit(main())
