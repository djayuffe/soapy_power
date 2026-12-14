"""Synthetic GeoTIFF rasters and terrain caches for horizon tests (no network, no GDAL)."""

import hashlib
import json
from pathlib import Path
import struct
import zlib

import numpy as np


def lzw_encode(data):
    """TIFF LZW, MSB first, early change: the codec the reader must undo."""
    table = {bytes([i]): i for i in range(256)}
    out, acc, nbits = bytearray(), 0, 0
    bits, nxt = 9, 258

    def put(code):
        nonlocal acc, nbits
        acc = (acc << bits) | code
        nbits += bits
        while nbits >= 8:
            nbits -= 8
            out.append((acc >> nbits) & 0xFF)

    put(256)
    w = b''
    for byte in data:
        wc = w + bytes([byte])
        if wc in table:
            w = wc
            continue
        put(table[w])
        table[wc] = nxt
        nxt += 1
        if nxt > (1 << bits) - 1:
            if bits == 12:
                put(256)
                table = {bytes([i]): i for i in range(256)}
                bits, nxt = 9, 258
            else:
                bits += 1
        w = bytes([byte])
    if w:
        put(table[w])
    put(257)
    if nbits:
        out.append((acc << (8 - nbits)) & 0xFF)
    return bytes(out)


def packbits_encode(data):
    out, i = bytearray(), 0
    while i < len(data):
        run = 1
        while i + run < len(data) and run < 128 and data[i + run] == data[i]:
            run += 1
        if run > 1:
            out += bytes([257 - run, data[i]])
            i += run
            continue
        j = i + 1
        while j < len(data) and j - i < 128 and (j + 1 >= len(data) or data[j] != data[j + 1]):
            j += 1
        out += bytes([j - i - 1]) + data[i:j]
        i = j
    return bytes(out)


def write_geotiff(
    z,
    x0,
    y1,
    step,
    compression='none',
    tiled=True,
    predictor=1,
    nodata=None,
    order='<',
    epsg=25833,
    dtype='f4',
    block=128,
    pixel_is_point=False,
    sparse=False,
):
    z = np.asarray(z)
    h, w = z.shape
    dt = np.dtype(dtype).newbyteorder(order)
    bw, bh = (block, block) if tiled else (w, min(h, 16))
    across, down = -(-w // bw), -(-h // bh)
    blocks = []
    for r in range(down):
        for c in range(across):
            tile = np.zeros((bh, bw), dtype='f8')
            part = z[r * bh : (r + 1) * bh, c * bw : (c + 1) * bw]
            tile[: part.shape[0], : part.shape[1]] = part
            if not tiled:
                tile = tile[: min(bh, h - r * bh)]
            raw = tile.astype(dt)
            if predictor == 2:
                native = raw.astype(dt.newbyteorder('='))
                raw = np.concatenate([native[:, :1], np.diff(native, axis=1)], axis=1).astype(dt)
                data = raw.tobytes()
            elif predictor == 3:
                planes = raw.astype(dt.newbyteorder('>')).view('u1').reshape(raw.shape[0], raw.shape[1], dt.itemsize)
                planes = planes.transpose(0, 2, 1).reshape(raw.shape[0], -1)
                data = np.concatenate([planes[:, :1], np.diff(planes, axis=1)], axis=1).astype('u1').tobytes()
            else:
                data = raw.tobytes()
            data = {'none': lambda b: b, 'deflate': zlib.compress, 'lzw': lzw_encode, 'packbits': packbits_encode}[
                compression
            ](data)
            if sparse and np.isnan(part).all():
                data = b''  # ArcGIS/GDAL sparse block: offset 0, byte count 0
            blocks.append(data)
    code = {'none': 1, 'deflate': 8, 'lzw': 5, 'packbits': 32773}[compression]
    fmt = {'f': 3, 'i': 2, 'u': 1}[dt.kind]
    geokeys = [1, 1, 0, 3, 1024, 0, 1, 1, 1025, 0, 1, 2 if pixel_is_point else 1, 3072, 0, 1, epsg]
    tie_x, tie_y = (x0 + step / 2, y1 - step / 2) if pixel_is_point else (x0, y1)
    entries = [
        (256, 3, [w]),
        (257, 3, [h]),
        (258, 3, [dt.itemsize * 8]),
        (259, 3, [code]),
        (262, 3, [1]),
        (277, 3, [1]),
        (284, 3, [1]),
        (339, 3, [fmt]),
        (33550, 12, [step, step, 0.0]),
        (33922, 12, [0.0, 0.0, 0.0, tie_x, tie_y, 0.0]),
        (34735, 3, geokeys),
    ]
    if predictor != 1:
        entries.append((317, 3, [predictor]))
    if nodata is not None:
        entries.append((42113, 2, str(nodata)))
    if tiled:
        entries += [(322, 3, [bw]), (323, 3, [bh]), (324, 4, None), (325, 4, [len(b) for b in blocks])]
    else:
        entries += [(273, 4, None), (278, 3, [bh]), (279, 4, [len(b) for b in blocks])]
    entries.sort()
    count = len(entries)
    header = 8
    ifd_size = 2 + 12 * count + 4
    extra = bytearray()
    offset_base = header + ifd_size
    block_base = None

    def pack(kind, values):
        if kind == 2:
            return values.encode('latin-1') + b'\0'
        letter = {3: 'H', 4: 'I', 12: 'd'}[kind]
        return struct.pack(order + letter * len(values), *values)

    # lay out blocks after the IFD extras; first compute extras without block offsets
    payloads = {}
    for tag, kind, values in entries:
        if values is None:
            values = [0] * len(blocks)
        payloads[tag] = (kind, values)
    sizes = {tag: len(pack(kind, values)) for tag, (kind, values) in payloads.items()}
    extra_len = sum(s + (s & 1) for s in sizes.values() if s > 4)
    block_base = offset_base + extra_len
    offsets, position = [], block_base
    for b in blocks:
        offsets.append(position if b else 0)
        position += len(b)
    payloads[324 if tiled else 273] = (4, offsets)
    ifd = bytearray(struct.pack(order + 'H', count))
    for tag, kind, _ in entries:
        kind, values = payloads[tag]
        raw = pack(kind, values)
        n = len(values) + 1 if kind == 2 else len(values)
        if len(raw) <= 4:
            ifd += struct.pack(order + 'HHI', tag, kind, n) + raw.ljust(4, b'\0')
        else:
            ifd += struct.pack(order + 'HHII', tag, kind, n, offset_base + len(extra))
            extra += raw + (b'\0' if len(raw) & 1 else b'')
    ifd += struct.pack(order + 'I', 0)
    head = (b'II' if order == '<' else b'MM') + struct.pack(order + 'HI', 42, header)
    blob = head + bytes(ifd) + bytes(extra) + b''.join(blocks)
    assert len(head) + len(ifd) + len(extra) == block_base
    return blob


def ridge_terrain(x, y, cx, cy):
    """Ground 20 m with a 150 m ridge 600 m south of the observer and a 400 m hill 8 km to the east."""
    return (
        20.0
        + 150.0 * np.exp(-(((x - cx) / 900.0) ** 2 + ((y - (cy - 600.0)) / 120.0) ** 2))
        + 400.0 * np.exp(-(((x - (cx + 8000.0)) / 1500.0) ** 2 + ((y - cy) / 1500.0) ** 2))
    )


def write_cache(sessions, lat, lon, house=None, compression='none'):
    """A complete sessions/terrain cache around (lat, lon), shaped like the Kartverket service output."""
    from soapypower import terrain

    sessions = Path(sessions)
    where = terrain.site(lat, lon)
    folder = sessions / 'terrain'
    folder.mkdir(parents=True, exist_ok=True)
    rasters = []
    for number, (kind, radius, step) in enumerate(terrain.JOBS):
        cx, cy = where['x'], where['y']
        n = int(np.ceil(2 * radius / step))
        x0, y1 = cx - radius, cy + radius
        xs = x0 + (np.arange(n) + 0.5) * step
        ys = y1 - (np.arange(n) + 0.5) * step
        gx, gy = np.meshgrid(xs, ys)
        z = ridge_terrain(gx, gy, cx, cy)
        if kind == 'dom' and house is not None:
            z = np.where((np.abs(gx - cx) < house[0]) & (np.abs(gy - cy) < house[0]), z + house[1], z)
        source = write_geotiff(z, x0, y1, step, compression=compression)
        blob = terrain.write_geotiff(*terrain.read_geotiff(source))  # normalized like a real download
        name = '{}-{}-{}.tif'.format(number, kind, radius)
        (folder / name).write_bytes(blob)
        rasters.append(
            dict(
                file=name,
                kind=kind,
                coverage='nhm_{}_topo_25833'.format(kind),
                radius_m=radius,
                step_m=step,
                bytes=len(blob),
                sha256=hashlib.sha256(blob).hexdigest(),
                source_sha256=hashlib.sha256(source).hexdigest(),
                valid_fraction=1.0,
                w=n,
                h=n,
                dx=float(step),
                dy=float(step),
                x0=x0,
                y0=y1 - 2 * radius,
                x1=x0 + 2 * radius,
                y1=y1,
            )
        )
    manifest = dict(
        version=1,
        source='synthetic',
        attribution=terrain.ATTRIBUTION,
        fetched_utc='2026-11-29T00:00:00+00:00',
        position=dict(lat_deg=lat, lon_deg=lon),
        site=where,
        rasters=rasters,
        errors=[],
    )
    (folder / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    return manifest
