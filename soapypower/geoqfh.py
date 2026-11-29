"""Server side of the GeoQFH observatory page (served at /geoqfh/ by soapypower.gui).

Everything the original single-file app fetched from the internet now comes from
the receiver host: orbital elements and downlinks from the local SatNOGS cache
(sessions/satdb), terrain rasters from sessions/terrain (soapypower.terrain) and
the observer and published mask from sessions/qth.json (soapypower.horizon).
The browser page therefore runs under a connect-src 'self' policy.  Only the
optional address lookup leaves the host, as a fixed Kartverket address query.

Standard library only: this module runs inside the GUI HTTP process.
"""

import json
import math
from pathlib import Path
import threading
import urllib.parse
import urllib.request

SCOPES = ('downlinks', 'band', 'all')
DEAD = ('dead', 're-entered', 'decayed')
ADDRESS_API = 'https://ws.geonorge.no/adresser/v1/sok'
UA = {'User-Agent': 'soapy_power-geoqfh/1 (+https://github.com/djayuffe/soapy_power)'}
_cache = {}
_cache_lock = threading.Lock()


def _checksum(line):
    total = 0
    for char in line[:68]:
        if char.isdigit():
            total += int(char)
        elif char == '-':
            total += 1
    return total % 10


def catalog_number(text):
    """TLE catalogue field, including Alpha-5 numbers above 99999 (same rule as tools/satdb.py)."""
    text = text.strip()
    if text.isdigit():
        return int(text)
    alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ'
    if len(text) == 5 and text[0] in alphabet and text[1:].isdigit():
        return (10 + alphabet.index(text[0])) * 10000 + int(text[1:])
    return None


def valid_tle(l1, l2):
    return (
        isinstance(l1, str)
        and isinstance(l2, str)
        and len(l1) >= 69
        and len(l2) >= 69
        and l1.startswith('1 ')
        and l2.startswith('2 ')
        and l1[2:7] == l2[2:7]
        and l1[68].isdigit()
        and l2[68].isdigit()
        and _checksum(l1) == int(l1[68])
        and _checksum(l2) == int(l2[68])
    )


def _read(path, limit=64 * 1024 * 1024):
    if path.stat().st_size > limit:
        raise ValueError('Satellite cache file exceeds size budget')
    value = json.loads(path.read_bytes())
    if not isinstance(value, list):
        raise ValueError('Satellite cache file is not a list')
    return value


def _number(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and 0 < value <= 1e12 else None


def _norad(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 0 < value < 10**9 else None
    if isinstance(value, str) and value.strip().isdigit():
        return _norad(int(value.strip()))
    return None


def catalog(sessions, scope='downlinks', lo_mhz=None, hi_mhz=None):
    """Elements (3LE text) and downlinks for the page, from the local SatNOGS cache."""
    if scope not in SCOPES:
        raise ValueError('Unknown catalogue scope')
    if scope == 'band':
        if (
            not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (lo_mhz, hi_mhz))
            or not 0 < lo_mhz < hi_mhz <= 1e6
        ):
            raise ValueError('Band scope needs an ascending MHz range')
    cache = Path(sessions) / 'satdb'
    meta_path = cache / 'meta.json'
    if not meta_path.is_file() or not (cache / 'tle.json').is_file():
        raise FileNotFoundError('No local satellite cache. Use Update SatNOGS data in soapy_power.')
    stamp = tuple(
        (p.name, p.stat().st_mtime_ns, p.stat().st_size)
        for p in (cache / n for n in ('meta.json', 'tle.json', 'satellites.json', 'transmitters.json'))
        if p.exists()
    )
    key = (str(cache.resolve()), stamp, scope, lo_mhz, hi_mhz)
    with _cache_lock:
        if key in _cache:
            return _cache[key]
    meta = json.loads(meta_path.read_bytes())
    sats = {}
    if (cache / 'satellites.json').exists():
        for s in _read(cache / 'satellites.json'):
            n = _norad(s.get('norad_cat_id')) if isinstance(s, dict) else None
            if n is not None:
                sats[n] = s
    downlinks = {}
    if (cache / 'transmitters.json').exists():
        for t in _read(cache / 'transmitters.json'):
            if (
                not isinstance(t, dict)
                or t.get('alive', True) is not True
                or str(t.get('status', '')).lower() not in ('active', '')
            ):
                continue
            n, low = _norad(t.get('norad_cat_id')), _number(t.get('downlink_low'))
            high = _number(t.get('downlink_high')) or low
            if n is None or low is None or high < low:
                continue
            label = ' '.join(str(t.get('description') or '').split())[:40]
            mode = str(t.get('mode') or '')[:16]
            downlinks.setdefault(n, []).append(
                [
                    str(n),
                    round(low / 1e6, 6),
                    round(high / 1e6, 6),
                    (label + (' · ' + mode if mode else '')).strip(' ·'),
                ]
            )
    lines, transmitters, count = [], [], 0
    for row in _read(cache / 'tle.json'):
        try:
            n = _norad(row['norad'])
            l1, l2 = row['l1'], row['l2']
        except (KeyError, TypeError):
            continue
        if n is None:
            continue
        if (
            not valid_tle(l1, l2)
            or catalog_number(l1[2:7]) != n
            or str(sats.get(n, {}).get('status', '')).lower() in DEAD
        ):
            continue
        links = downlinks.get(n, [])
        if scope == 'band':
            links = [x for x in links if x[1] <= hi_mhz and x[2] >= lo_mhz]
        if scope != 'all' and not links:
            continue
        name = ' '.join(
            str(sats.get(n, {}).get('name') or row.get('name') or n).replace('<', ' ').replace('>', ' ').split()
        )[:40]
        lines += [name, l1[:69], l2[:69]]
        transmitters += downlinks.get(n, [])
        count += 1
    result = dict(
        source='soapy_power SatNOGS cache',
        fetched_utc=meta.get('fetched_utc'),
        scope=scope,
        satellites=count,
        elements='\n'.join(lines) + ('\n' if lines else ''),
        transmitters=transmitters,
        attribution='SatNOGS DB · CC BY-SA; orbital elements from the cached SatNOGS/CelesTrak generation',
    )
    with _cache_lock:
        _cache.clear()
        _cache[key] = result
    return result


def geocode(query, getter=None):
    """Norwegian address lookup (Kartverket). Returns candidates only; nothing is stored server side."""
    if not isinstance(query, str) or not 2 <= len(query.strip()) <= 120 or any(ord(c) < 32 for c in query):
        raise ValueError('Enter an address of 2 to 120 characters')
    url = ADDRESS_API + '?' + urllib.parse.urlencode(dict(sok=query.replace(',', ' ').strip(), treffPerSide=10))
    try:
        if getter is None:
            request = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(request, timeout=15) as response:
                body = response.read(2 * 1024 * 1024 + 1)
        else:
            body = getter(url)
    except OSError as error:  # URLError, timeouts, resets: the lookup is optional, coordinates can be typed
        raise ValueError('Kartverket address service unreachable: ' + str(getattr(error, 'reason', error))) from None
    if len(body) > 2 * 1024 * 1024:
        raise ValueError('Address response exceeds size budget')
    value = json.loads(body)
    out = []
    for item in (value.get('adresser') or [])[:10] if isinstance(value, dict) else []:
        point = item.get('representasjonspunkt') or {}
        lat, lon = point.get('lat'), point.get('lon')
        if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (lat, lon)):
            continue
        out.append(
            dict(
                text=str(item.get('adressetekst') or '')[:120],
                municipality=str(item.get('kommunenavn') or '')[:60],
                municipality_number=str(item.get('kommunenummer') or '')[:8],
                lat_deg=float(lat),
                lon_deg=float(lon),
            )
        )
    return dict(candidates=out, attribution='Address register © Kartverket')
