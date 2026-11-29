"""Azimuth-dependent elevation mask for the local observer.

The mask is stored inside the private observer file ``sessions/qth.json`` under
the key ``horizon`` so that a frozen session reference (which copies qth.json)
also freezes the mask that was in force at acquisition time.  The profile is a
location fingerprint: it is never committed and report bundles record qth.json
by name only.

Effective mask at azimuth ``az``::

    mask(az) = max(min_elevation_deg, horizon(az))

where ``horizon`` interpolates 360 one-degree samples linearly with wrap-around.
A profile computed for another position (more than ``POSITION_TOLERANCE_M``
away) is *stale*: it is reported but never applied.  Validation and storage use
only the standard library; :func:`mask_deg` imports numpy lazily.
"""

import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import uuid

VERSION = 1
SAMPLES = 360
SOURCES = ('terrain', 'manual', 'grid')
LABELS = {
    'terrain': 'Kartverket DTM/DOM terrain horizon',
    'manual': 'Assumed 8-sector profile',
    'grid': 'Imported grid horizon',
}
EL_RANGE = (-15.0, 90.0)
POSITION_TOLERANCE_M = 25.0
SECTOR_NAMES = ('N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW')
KEYS = {'version', 'source', 'label', 'el_deg', 'dist_m', 'cover', 'params', 'position', 'generated_utc'}


def _number(value, low, high, name):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not low <= value <= high
    ):
        raise ValueError('Invalid horizon ' + name)
    return float(value)


def _series(values, low, high, name, nullable=False):
    if not isinstance(values, list) or len(values) != SAMPLES:
        raise ValueError('Horizon {} must list {} one-degree samples'.format(name, SAMPLES))
    out = []
    for value in values:
        out.append(None if nullable and value is None else _number(value, low, high, name))
    return out


def _params(value):
    if not isinstance(value, dict):
        raise ValueError('Horizon params must be an object')
    if len(json.dumps(value, allow_nan=False)) > 16384:
        raise ValueError('Horizon params exceed size budget')

    def walk(item, depth):
        if depth > 4:
            raise ValueError('Horizon params are nested too deeply')
        if isinstance(item, dict):
            for key, inner in item.items():
                if not isinstance(key, str) or len(key) > 64:
                    raise ValueError('Invalid horizon params key')
                walk(inner, depth + 1)
        elif isinstance(item, list):
            if len(item) > 64:
                raise ValueError('Horizon params list too long')
            for inner in item:
                walk(inner, depth + 1)
        elif isinstance(item, str):
            if len(item) > 400:
                raise ValueError('Horizon params text too long')
        elif isinstance(item, float) and not math.isfinite(item):
            raise ValueError('Horizon params must be finite')
        elif item is not None and not isinstance(item, (bool, int, float)):
            raise ValueError('Invalid horizon params value')

    walk(value, 0)
    return value


def validate(value):
    """Return a normalized copy of a stored horizon object or raise ValueError."""
    if not isinstance(value, dict):
        raise ValueError('Horizon mask must be an object')
    unknown = set(value) - KEYS
    if unknown:
        raise ValueError('Unknown horizon field: ' + sorted(unknown)[0])
    if value.get('version') != VERSION:
        raise ValueError('Unsupported horizon version')
    if value.get('source') not in SOURCES:
        raise ValueError('Unknown horizon source')
    position = value.get('position')
    if not isinstance(position, dict) or set(position) != {'lat_deg', 'lon_deg'}:
        raise ValueError('Horizon must record the position it was computed for')
    out = dict(
        version=VERSION,
        source=value['source'],
        label=str(value.get('label') or LABELS[value['source']])[:160],
        el_deg=_series(value.get('el_deg'), *EL_RANGE, 'el_deg'),
        position=dict(
            lat_deg=_number(position['lat_deg'], -90, 90, 'latitude'),
            lon_deg=_number(position['lon_deg'], -180, 180, 'longitude'),
        ),
        params=_params(value.get('params', {})),
        generated_utc=str(value.get('generated_utc') or '')[:40],
    )
    if 'dist_m' in value:
        out['dist_m'] = _series(value['dist_m'], 0, 1e6, 'dist_m', nullable=True)
    if 'cover' in value:
        out['cover'] = _series(value['cover'], 0, 1, 'cover')
    return out


def separation_m(lat1, lon1, lat2, lon2):
    """Great-circle distance on a sphere; ample for a 25 m tolerance."""
    a, b = math.radians(lat1), math.radians(lat2)
    h = math.sin((b - a) / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371008.8 * math.asin(min(1.0, math.sqrt(h)))


def state(qth):
    """('none'|'active'|'stale', validated horizon or None, offset metres or None)."""
    raw = (qth or {}).get('horizon')
    if raw is None:
        return 'none', None, None
    value = validate(raw)
    p = value['position']
    offset = separation_m(p['lat_deg'], p['lon_deg'], float(qth['lat_deg']), float(qth['lon_deg']))
    return ('stale' if offset > POSITION_TOLERANCE_M else 'active'), value, offset


def floor_deg(qth, override=None):
    value = (qth or {}).get('min_elevation_deg', 0.0) if override is None else override
    return _number(value, 0, 90, 'minimum elevation')


def interpolate(profile, az_deg):
    """Linear interpolation of a 360-sample profile at one azimuth (degrees)."""
    u = float(az_deg) % 360.0
    i = int(math.floor(u)) % SAMPLES
    f = u - math.floor(u)
    return profile[i] + (profile[(i + 1) % SAMPLES] - profile[i]) * f


def effective(qth, override=None):
    """360 effective mask samples (max of floor and active horizon), or None without an active horizon."""
    status, value, _ = state(qth)
    if status != 'active':
        return None
    floor = floor_deg(qth, override)
    return [max(floor, e) for e in value['el_deg']]


def mask_deg(qth, az_deg, override=None):
    """Vectorized effective mask in degrees for azimuths ``az_deg`` (array-like, NaN preserved)."""
    import numpy as np

    az = np.asarray(az_deg, dtype=float)
    floor = floor_deg(qth, override)
    status, value, _ = state(qth)
    if status != 'active':
        return np.full(az.shape, floor)
    profile = np.asarray(value['el_deg'] + value['el_deg'][:1], dtype=float)
    u = np.mod(np.nan_to_num(az, nan=0.0), 360.0)
    mask = np.maximum(floor, np.interp(u, np.arange(SAMPLES + 1, dtype=float), profile))
    return np.where(np.isfinite(az), mask, np.nan)


def sectors_profile(sectors):
    """Same interpolation as GeoQFH's 8-sector profile: sector i is centered on azimuth 45*i."""
    if not isinstance(sectors, list) or len(sectors) != 8:
        raise ValueError('An 8-sector profile needs eight elevations (N, NE, ... NW)')
    values = [_number(v, 0, 90, 'sector elevation') for v in sectors]
    out = []
    for az in range(SAMPLES):
        u = az / 45.0
        i = int(u) % 8
        out.append(round(values[i] + (values[(i + 1) % 8] - values[i]) * (u - int(u)), 4))
    return out


def summary(profile, floor=0.0):
    """Compact description of an effective profile: peak, mean, sector maxima and open-sky fraction."""
    eff = [max(floor, e) for e in profile]
    peak = max(range(SAMPLES), key=lambda i: eff[i])
    # Solid angle above the mask divided by the 2*pi of the upper hemisphere.
    open_sky = sum(1 - math.sin(math.radians(max(0.0, e))) for e in eff) / SAMPLES
    sectors = {}
    for k, name in enumerate(SECTOR_NAMES):
        sectors[name] = round(max(eff[(45 * k + j) % SAMPLES] for j in range(-22, 23)), 2)
    return dict(
        max_el_deg=round(eff[peak], 2),
        max_az_deg=peak,
        mean_el_deg=round(sum(eff) / SAMPLES, 2),
        min_el_deg=round(min(eff), 2),
        open_sky_fraction=round(open_sky, 4),
        sector_max_deg=sectors,
    )


def public(qth, detail=False):
    """API/report view of the observer mask. Never includes the position or terrain heights."""
    floor = floor_deg(qth)
    try:
        status, value, offset = state(qth)
    except ValueError as error:
        return dict(state='invalid', error=str(error), min_elevation_deg=floor)
    out = dict(state=status, min_elevation_deg=floor)
    if value is None:
        return out
    params = value['params']
    out.update(
        source=value['source'],
        label=value['label'],
        generated_utc=value['generated_utc'],
        params={k: params[k] for k in ('agl_m', 'dom_exclude_m', 'refraction_k', 'sectors') if k in params},
    )
    if status == 'stale':
        out['offset_m'] = round(offset, 1)
        out['note'] = 'Computed for another position; not applied. Recompute for the current observer.'
        return out
    out['el_deg'] = [round(e, 3) for e in value['el_deg']]
    out['summary'] = summary(value['el_deg'], floor)
    if 'cover' in value:
        out['verified_fraction'] = round(sum(1 for c in value['cover'] if c > 0.98) / SAMPLES, 4)
    if detail:
        for key in ('dist_m', 'cover'):
            if key in value:
                out[key] = value[key]
    return out


def digest(qth):
    """Stable digest of the applied mask, bound into prepared targets; None when nothing is applied."""
    status, value, _ = state(qth)
    if status != 'active':
        return None
    return hashlib.sha256(json.dumps([round(e, 3) for e in value['el_deg']]).encode()).hexdigest()


def build(source, el_deg, position, params=None, dist_m=None, cover=None, label=None):
    value = dict(
        version=VERSION,
        source=source,
        label=label or LABELS[source],
        el_deg=[round(float(e), 4) for e in el_deg],
        position=dict(lat_deg=float(position['lat_deg']), lon_deg=float(position['lon_deg'])),
        params=params or {},
        generated_utc=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
    )
    if dist_m is not None:
        value['dist_m'] = [None if d is None or not math.isfinite(d) else round(float(d), 1) for d in dist_m]
    if cover is not None:
        value['cover'] = [round(float(c), 4) for c in cover]
    return validate(value)


def update_qth(sessions, change):
    """Atomically rewrite sessions/qth.json under the observer lock, keeping a private history copy.

    ``change(previous_dict)`` returns the new dict.  The file mode is preserved (0600 when new).
    """
    from soapypower.filelock import replace
    from soapypower.gui_jobs import publish
    from soapypower.gui_service import file_lock

    sessions = Path(sessions)
    with file_lock(sessions / '.observer.lock'):
        path = sessions / 'qth.json'
        if path.is_symlink():
            raise ValueError('Observer file must be local, not a symlink')
        previous = {}
        if path.exists():
            try:
                previous = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError, RecursionError):
                previous = None
            if not isinstance(previous, dict):
                previous = {}  # unreadable observer: a fresh save repairs it, as before
            history = sessions / '.observer-history'
            if history.is_symlink():
                raise ValueError('Observer history cannot be a symlink')
            history.mkdir(mode=0o700, exist_ok=True)
            history.chmod(0o700)
            publish(history / (uuid.uuid4().hex + '.json'), previous)
        value = change(dict(previous))
        mode = (path.stat().st_mode & 0o777) if path.exists() else 0o600
        temporary = path.with_name('.observer-' + uuid.uuid4().hex)
        try:
            with temporary.open('x', encoding='utf-8') as stream:
                temporary.chmod(mode)
                json.dump(value, stream, allow_nan=False)
                stream.write('\n')
                stream.flush()
                os.fsync(stream.fileno())
            replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    return value


def store(sessions, horizon, min_elevation_deg=None):
    """Attach a validated horizon to the observer (None removes it); optional new minimum elevation."""
    if horizon is not None:
        horizon = validate(horizon)
    if min_elevation_deg is not None:
        _number(min_elevation_deg, 0, 90, 'minimum elevation')

    def change(previous):
        if not {'lat_deg', 'lon_deg'} <= previous.keys():
            raise ValueError('Save an observer position before publishing a horizon mask')
        if horizon is not None:
            p = horizon['position']
            if (
                separation_m(p['lat_deg'], p['lon_deg'], float(previous['lat_deg']), float(previous['lon_deg']))
                > POSITION_TOLERANCE_M
            ):
                raise ValueError('Horizon was computed for another position; recompute for the current observer')
            previous['horizon'] = horizon
        else:
            previous.pop('horizon', None)
        if min_elevation_deg is not None:
            previous['min_elevation_deg'] = float(min_elevation_deg)
        return previous

    return update_qth(sessions, change)
