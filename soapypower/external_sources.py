"""Public reference data beyond the SatNOGS DB: fixed URLs, polite intervals, cached under sessions/external.

  satcat          CelesTrak SATCAT: object type, status, owner, launch and decay dates
  space-weather   GFZ Potsdam: three-hourly Kp and daily observed F10.7
  receptions      SatNOGS Network: what other ground stations heard, per object and date window

Every source keeps its previous file when a fetch fails, and waits out an interval before it asks again. These data are
context for a dossier. They are fetched after the capture, so they never enter the frozen reference or the ranking."""
import csv
import datetime as dt
import gzip
import hashlib
import io
import json
import math
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlencode, urlsplit

LIMIT = 32 * 1024 * 1024
UA = {'User-Agent': 'soapy_power-sources/1 (+https://github.com/djayuffe/soapy_power)', 'Accept-Encoding': 'gzip'}
SATCAT = 'https://celestrak.org/pub/satcat.csv'
GFZ = 'https://kp.gfz.de/app/json/'
NETWORK = 'https://network.satnogs.org/api/observations/'
WINDOW_DAYS = 3
NETWORK_PAGES = 3
DAY = 86400.0

# id: (provider, what it adds, page, terms page, seconds between fetches)
SOURCES = {
    'satdb': ('SatNOGS DB', 'Satellites, transmitters and elements', 'https://db.satnogs.org/', 'https://db.satnogs.org/', 0),
    'catalog': ('CelesTrak GP', 'Elements of all active and newly launched objects', 'https://celestrak.org/NORAD/elements/', 'https://celestrak.org/usage-policy.php', 2 * 3600),
    'satcat': ('CelesTrak SATCAT', 'Object type, status, owner, launch and decay', 'https://celestrak.org/satcat/search.php', 'https://celestrak.org/usage-policy.php', 20 * 3600),
    'space-weather': ('GFZ Potsdam', 'Kp and F10.7: drag on low orbits, and radio conditions', 'https://kp.gfz.de/en/', 'https://kp.gfz.de/en/', 3 * 3600),
    'receptions': ('SatNOGS Network', 'What other ground stations heard, fetched per traceback', 'https://network.satnogs.org/', 'https://network.satnogs.org/', 3600),
    'gcat': ('GCAT (J. McDowell)', 'Launch and object records, fetched per object', 'https://planet4589.org/space/gcat/', 'https://planet4589.org/space/gcat/', 0),
}
STATUS_CODES = {'+': 'operational', '-': 'not operational', 'P': 'partially operational', 'B': 'backup', 'S': 'spare', 'X': 'extended mission', 'D': 'decayed', '?': 'unknown'}
TYPES = {'PAY': 'payload', 'R/B': 'rocket body', 'DEB': 'debris', 'UNK': 'unknown'}


def now_utc():
    return dt.datetime.now(dt.timezone.utc)


def iso(unix):
    return dt.datetime.fromtimestamp(unix, dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def unix(text):
    return dt.datetime.fromisoformat(str(text).replace('Z', '+00:00')).timestamp()


def get(url, timeout=60):
    """(body, Link header) of one GET, size limited after decompression."""
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as response:
        raw = response.read(LIMIT + 1)
        if response.headers.get('Content-Encoding') == 'gzip' and len(raw) <= LIMIT:
            raw = gzip.GzipFile(fileobj=io.BytesIO(raw)).read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError('response exceeds the size limit')
        return raw, response.headers.get('Link') or ''


def folder(sessions):
    root = Path(sessions).resolve()
    path = root / 'external'
    if not path.resolve().is_relative_to(root):
        raise ValueError('external data folder escaped the sessions folder')
    return path


def load(sessions, name):
    path = folder(sessions) / f'{name}.json'
    try:
        if path.stat().st_size > LIMIT:
            return None
        value = json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None


def store(sessions, name, value):
    from soapypower.gui_jobs import publish

    path = folder(sessions) / f'{name}.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    publish(path, value)


# ------------------------------------------------------------------------------------------------ fetchers
def fetch_satcat():
    """On-orbit objects except debris, plus those that decayed in the last two years."""
    raw, _ = get(SATCAT, 120)
    cutoff = (now_utc() - dt.timedelta(days=730)).date().isoformat()
    objects = {}
    for row in csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))):
        number, decay = str(row.get('NORAD_CAT_ID') or '').strip(), row.get('DECAY_DATE') or ''
        if not number.isdigit() or row.get('OBJECT_TYPE') == 'DEB' or decay and decay < cutoff:
            continue
        objects[number] = dict(name=row.get('OBJECT_NAME'), cospar=row.get('OBJECT_ID'), type=row.get('OBJECT_TYPE'), status=row.get('OPS_STATUS_CODE') or '',
                               owner=row.get('OWNER'), launched=row.get('LAUNCH_DATE'), site=row.get('LAUNCH_SITE'), decayed=decay or None,
                               apogee_km=row.get('APOGEE'), perigee_km=row.get('PERIGEE'), rcs_m2=row.get('RCS') or None)
    if not objects:
        raise ValueError('no objects in the SATCAT response')
    return dict(objects=objects, count=len(objects), source_url=SATCAT, response_sha256=hashlib.sha256(raw).hexdigest())


def fetch_space_weather(days=90):
    end = now_utc()
    span = dict(start=iso(end.timestamp() - days * DAY), end=iso(end.timestamp()))
    out = {}
    for index in ('Kp', 'Fobs'):
        raw, _ = get(GFZ + '?' + urlencode(dict(span, index=index)))
        body = json.loads(raw)
        rows = [[unix(t), float(v)] for t, v in zip(body['datetime'], body[index]) if isinstance(v, (int, float)) and v >= 0]
        if not rows:
            raise ValueError(f'no {index} values in the response')
        out[index.lower()] = rows
    return dict(kp=out['kp'], f107=out['fobs'], count=len(out['kp']), source_url=GFZ)


def fetch_receptions(norad, around, deadline_s=25):
    """Reports from other stations within WINDOW_DAYS of a time. Station coordinates are not kept."""
    started, end = time.monotonic(), min(around + WINDOW_DAYS * DAY, time.time())
    span = dict(start=iso(around - WINDOW_DAYS * DAY), end=iso(end))
    rows, complete = [], True
    for status in ('good', 'bad'):
        url = NETWORK + '?' + urlencode(dict(format='json', norad_cat_id=norad, status=status, **span))
        for _ in range(NETWORK_PAGES):
            left = deadline_s - (time.monotonic() - started)
            if left <= 1:
                complete, url = False, None
                break
            raw, link = get(url, min(15, left))
            body = json.loads(raw)
            if not isinstance(body, list):
                raise ValueError('unexpected SatNOGS Network response')
            for r in body:
                # the filter is the server's: never trust it for identity
                if not isinstance(r, dict) or r.get('norad_cat_id') != norad or r.get('status') != status or not isinstance(r.get('id'), int):
                    continue
                rows.append(dict(id=r['id'], start=unix(r['start']), end=unix(r['end']), status=status, station=str(r.get('station_name') or r.get('ground_station')), station_id=r.get('ground_station'),
                                 frequency_hz=r.get('observation_frequency') or r.get('transmitter_downlink_low'), mode=r.get('transmitter_mode'), baud=r.get('transmitter_baud'),
                                 decoded=len(r.get('demoddata') or []), signal_seen=r.get('waterfall_status') == 'with-signal', max_elevation_deg=r.get('max_altitude'), l1=r.get('tle1'), l2=r.get('tle2')))
            following = re.search(r'<([^>]+)>;\s*rel="next"', link)
            url = following.group(1) if following else None
            if url and urlsplit(url)[:3] != urlsplit(NETWORK)[:3]:
                raise ValueError('SatNOGS Network paging left its own address')
            if not url:
                break
        complete = complete and not url
    return dict(norad=norad, around_unix=around, window_days=WINDOW_DAYS, rows=rows, count=len(rows), complete=complete, source_url=NETWORK)


# ------------------------------------------------------------------------------------------------ refresh
def _pause(error):
    """How long to leave a source alone after a failure: servers that refuse or are overloaded get more time."""
    code = getattr(error, 'code', None)
    return 2 * 3600 if code in (301, 403, 404, 429) else 900 if code and code >= 500 else 60


def update(sessions, name, fetch, interval, force=False):
    """Fetch one source unless its file is recent or its last failure still asks for a pause."""
    old, moment = load(sessions, name) or {}, time.time()
    state = load(sessions, 'state/' + name) or {}
    try:
        age = moment - unix(old['fetched_utc'])
    except (KeyError, ValueError):
        age = math.inf
    if not force and 0 <= age < interval:
        return dict(state='current', count=old.get('count'), fetched_utc=old['fetched_utc'])
    if moment < state.get('wait_until_unix', 0):
        return dict(state='waiting', error=state.get('error'), wait_until_unix=state['wait_until_unix'], fetched_utc=old.get('fetched_utc'), count=old.get('count'))
    try:
        value = dict(fetch(), fetched_utc=now_utc().isoformat())
        store(sessions, name, value)
        result = dict(state='updated', count=value.get('count'), fetched_utc=value['fetched_utc'])
    except Exception as error:
        result = dict(state='failed', error=f'{type(error).__name__}: {error}'[:300], wait_until_unix=moment + _pause(error), fetched_utc=old.get('fetched_utc'), count=old.get('count'))
    store(sessions, 'state/' + name, result)
    return result


def refresh_catalog(sessions, sd):
    meta = Path(sessions) / 'catalog' / 'meta.json'
    try:
        old = json.loads(meta.read_text(encoding='utf-8'))
        complete = not any(str(v).startswith('failed') for v in old['sources'].values())
        if complete and 0 <= time.time() - unix(old['fetched_utc']) < SOURCES['catalog'][4]:
            return dict(state='current')
    except (OSError, ValueError, KeyError, AttributeError):
        pass
    state = load(sessions, 'state/catalog') or {}
    if time.time() < state.get('wait_until_unix', 0):
        return dict(state, state='waiting')
    try:
        value = sd.refresh_catalog(Path(sessions) / 'catalog')
        failed = [f'{k}: {v}' for k, v in value['sources'].items() if str(v).startswith('failed')]
        result = dict(state='partial', error='; '.join(failed), wait_until_unix=time.time() + 7200) if failed else dict(state='updated')
    except Exception as error:
        result = dict(state='failed', error=f'{type(error).__name__}: {error}'[:300], wait_until_unix=time.time() + 7200)
    store(sessions, 'state/catalog', result)
    return result


def refresh_all(sessions, sd):
    """Everything except the SatNOGS DB, one source after another; one failure does not stop the rest."""
    return {'catalog': refresh_catalog(sessions, sd),
            'satcat': update(sessions, 'satcat', fetch_satcat, SOURCES['satcat'][4]),
            'space-weather': update(sessions, 'space-weather', fetch_space_weather, SOURCES['space-weather'][4])}


def refresh_receptions(sessions, norad, around):
    name = f'receptions/{int(norad)}'
    old = load(sessions, name)
    moved = not old or abs(old.get('around_unix', 0) - around) > 3600
    return update(sessions, name, lambda: fetch_receptions(int(norad), float(around)), SOURCES['receptions'][4], force=moved)


# ------------------------------------------------------------------------------------------------ use
_SUMMARY = {}


def _summary(path):
    """Count and fetch time of a stored file, parsed again only when the file changes."""
    try:
        stat = path.stat()
        key = (stat.st_mtime_ns, stat.st_size)
        if _SUMMARY.get(path, (None,))[0] != key:
            value = json.loads(path.read_text(encoding='utf-8'))
            count = next((value[k] for k in ('count', 'catalog_count', 'tle_count') if k in value), None) if isinstance(value, dict) else len(value)
            when = value.get('fetched_utc') if isinstance(value, dict) else max((str((r.get('traceback_source') or {}).get('fetched_utc') or '') for r in value), default='') or None
            _SUMMARY[path] = (key, dict(count=count, fetched_utc=when))
        return dict(_SUMMARY[path][1])
    except (OSError, ValueError, AttributeError, TypeError):
        return dict(count=None, fetched_utc=None)


def status(sessions):
    """One row per source for the console: what it is, how old it is, and what went wrong last time."""
    root, base = Path(sessions).resolve(), folder(sessions)
    files = {'satdb': root / 'satdb/meta.json', 'catalog': root / 'catalog/meta.json', 'gcat': root / 'gcat/objects.json'}
    rows = []
    for ident, (provider, role, page, terms, interval) in SOURCES.items():
        if ident == 'receptions':
            stored = [_summary(p) for p in sorted((base / 'receptions').glob('*.json'))]
            known = dict(count=sum(s['count'] or 0 for s in stored) if stored else None, fetched_utc=max((s['fetched_utc'] or '' for s in stored), default='') or None)
        else:
            known = _summary(files.get(ident, base / f'{ident}.json'))
        last = load(sessions, 'state/' + ident) or {}
        rows.append(dict(id=ident, provider=provider, role=role, url=page, terms_url=terms, interval_s=interval, error=last.get('error') if last.get('state') in ('failed', 'partial') else None, **known))
    return rows


def conditions(sessions, start, end):
    """Space weather around a capture, or None when the cache does not cover it."""
    data = load(sessions, 'space-weather')
    if not data:
        return None
    during = [v for t, v in data.get('kp', []) if t < end and t + 3 * 3600 > start]
    before = [v for t, v in data.get('kp', []) if start - 3 * DAY <= t < end]
    flux = [v for t, v in data.get('f107', []) if t <= end and t + DAY > start]
    if not during:
        return None
    return dict(kp_max=max(during), kp_max_72h=max(before), f107=flux[-1] if flux else None, storm=max(before) >= 5, fetched_utc=data.get('fetched_utc'))


def satcat(sessions, numbers):
    objects = (load(sessions, 'satcat') or {}).get('objects') or {}
    return {str(n): dict(objects[str(n)], type_text=TYPES.get(objects[str(n)].get('type'), 'unknown'), status_text=STATUS_CODES.get(objects[str(n)].get('status'), 'not stated'))
            for n in numbers if str(n) in objects}


def receptions(sessions, norad, start, end, carrier=None):
    """Summary of cached reports for an object within WINDOW_DAYS of a capture; None when nothing was fetched for it."""
    data = load(sessions, f'receptions/{int(norad)}')
    if not data or abs(data.get('around_unix', 0) - (start + end) / 2) > DAY:
        return None
    middle = (start + end) / 2
    rows = sorted(data['rows'], key=lambda r: abs((r['start'] + r['end']) / 2 - middle))
    good = [r for r in rows if r['status'] == 'good']
    strict = [r for r in good if r['signal_seen'] or r['decoded']]
    out = dict(norad=int(norad), window_days=data['window_days'], complete=data['complete'], fetched_utc=data['fetched_utc'], heard=len(good), confirmed=len(strict), not_heard=len(rows) - len(good),
               stations=len({r['station_id'] for r in good}), decoded=sum(bool(r['decoded']) for r in good),
               nearest=[{k: v for k, v in r.items() if k not in ('l1', 'l2')} | dict(url=f"https://network.satnogs.org/observations/{r['id']}/", offset_h=((r['start'] + r['end']) / 2 - middle) / 3600) for r in strict[:8]])
    tuned = [r['frequency_hz'] for r in strict if isinstance(r['frequency_hz'], (int, float)) and r['frequency_hz'] > 0]
    if carrier and tuned:
        near = min(tuned, key=lambda f: abs(f - carrier))
        out.update(nearest_frequency_hz=near, offset_ppm=(carrier - near) / near * 1e6)
    return out


def element_check(sessions, best, trace, qth, sd):
    """Refit the best orbit with the elements that SatNOGS Network stations used closest to the capture."""
    import numpy as np

    data, points = load(sessions, f"receptions/{int(best['norad'])}"), np.asarray(trace, dtype=float)
    t, f = points.T
    middle = float(t[0] + t[-1]) / 2
    options = {}
    for r in (data or {}).get('rows', []):
        if sd.valid_tle(r.get('l1'), r.get('l2')) and sd.catalog_number(r['l1'][2:7]) == int(best['norad']):
            options[r['l1'][:69]] = (r['l1'], r['l2'])
    checked = [(sd.tle_eligibility(l1, l2, float(t[0]), float(t[-1]), 7.0), l1, l2) for l1, l2 in options.values()]
    checked = [c for c in checked if c[0]['eligible']]
    if not checked:
        return None
    check, l1, l2 = min(checked, key=lambda c: abs(c[0]['tle_age_days_at_scan_midpoint']))
    if check['tle_epoch_utc'] == best['element_check'].get('tle_epoch_utc'):
        return None  # the same element set: nothing new to learn
    el, _, _, rate = sd.topo(l1, l2, t, qth)
    if not (np.isfinite(el) & np.isfinite(rate)).all():
        return None
    factor = 1 - rate / 299792458.0
    carrier = float(np.dot(factor, f) / np.dot(factor, factor))
    return dict(norad=int(best['norad']), epoch_utc=check['tle_epoch_utc'], age_days=check['tle_age_days_at_scan_midpoint'], rms_hz=float(np.sqrt(np.mean((f - carrier * factor) ** 2))), fitted_carrier_hz=carrier,
                frozen_rms_hz=best['rms_hz'], frozen_age_days=best['element_check'].get('tle_age_days_at_scan_midpoint'), middle_unix=middle)


def files(sessions, norads=()):
    """Register rows (and paths) of the cached files a dossier drew on."""
    base, rows = folder(sessions), []
    for name in ['satcat', 'space-weather'] + [f'receptions/{int(n)}' for n in norads]:
        path = base / f'{name}.json'
        if path.is_file():
            rows.append(dict(file=f'external/{name}.json', path=path, sha256=hashlib.sha256(path.read_bytes()).hexdigest(), snapshot=dict(fetched_utc=_summary(path)['fetched_utc'])))
    return rows


def attach(dossier, sessions, trace=None, qth=None, sd=None, notes=None):
    """Add outside evidence to a dossier. The comparison and its ranking are left exactly as they were."""
    from soapypower.traceback_sources import describe

    comparison, queried = dossier.get('doppler_comparison') or {}, int(dossier['norad'])
    leaders = [c for c in comparison.get('candidates') or [] if c.get('eligible')]
    best = leaders[0] if leaders else None
    value = dict(note='Fetched after the capture. Context only: none of it changes the ranking.', satcat=satcat(sessions, [m['norad'] for m in dossier.get('launch_cohort') or []] or [queried]))
    measurement = comparison.get('measurement') or {}
    used = []
    if measurement.get('start_unix'):
        start, end = measurement['start_unix'], measurement['end_unix']
        value['conditions'] = conditions(sessions, start, end)
        value['receptions'] = []
        for n in dict.fromkeys([best['norad'] if best else queried, queried]):
            carrier = next((c['fitted_carrier_hz'] for c in leaders if c['norad'] == n), None)
            found = receptions(sessions, n, start, end, carrier)
            if found:
                value['receptions'].append(found)
                used.append(n)
        if best and best['norad'] in used and trace is not None and sd is not None:
            value['element_check'] = element_check(sessions, best, trace, qth, sd)
    if notes:
        value['fetch_notes'] = notes
    dossier['outside_evidence'] = value
    rows = files(sessions, used)
    if dossier.get('source_register'):
        dossier['source_register']['inputs'] += [describe({k: v for k, v in r.items() if k != 'path'}) for r in rows]
