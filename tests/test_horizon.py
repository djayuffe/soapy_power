"""Azimuth-dependent observer mask: storage, validation, predictions, reports and the sky-view helper."""

import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np
import pytest

from soapypower import horizon

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
POSITION = dict(lat_deg=61.5, lon_deg=8.25)


def profile(base=2.0):
    return [base + 10 * math.exp(-(((az - 180) / 20.0) ** 2)) for az in range(360)]


def observer(tmp_path, **extra):
    qth = dict(POSITION, alt_m=30.0, min_elevation_deg=1.0, source='test', **extra)
    (tmp_path / 'qth.json').write_text(json.dumps(qth), encoding='utf-8')
    return qth


def test_validate_accepts_built_profiles_and_rejects_malformed():
    value = horizon.build(
        'terrain', profile(), POSITION, params=dict(agl_m=6.0), dist_m=[100.0] * 359 + [None], cover=[1.0] * 360
    )
    assert horizon.validate(value) == value
    for bad in (
        dict(value, extra=1),
        dict(value, version=2),
        dict(value, source='lidar'),
        dict(value, el_deg=value['el_deg'][:-1]),
        dict(value, el_deg=[float('nan')] + value['el_deg'][1:]),
        dict(value, el_deg=[91.0] + value['el_deg'][1:]),
        dict(value, el_deg=[True] + value['el_deg'][1:]),
        dict(value, position=dict(lat_deg=1.0)),
        dict(value, cover=[2.0] * 360),
        dict(value, params=dict(deep=[[[[[1]]]]])),
    ):
        with pytest.raises(ValueError):
            horizon.validate(bad)


def test_state_is_stale_for_another_position_and_never_applied():
    value = horizon.build('manual', horizon.sectors_profile([5] * 8), POSITION)
    here = dict(POSITION, min_elevation_deg=2.0, horizon=value)
    assert horizon.state(here)[0] == 'active'
    near = dict(here, lat_deg=POSITION['lat_deg'] + 10 / 111320)  # 10 m: same site
    assert horizon.state(near)[0] == 'active'
    far = dict(here, lat_deg=POSITION['lat_deg'] + 100 / 111320)
    status, _, offset = horizon.state(far)
    assert status == 'stale' and 95 < offset < 105
    assert np.all(horizon.mask_deg(far, [0, 90, 180]) == 2.0)
    assert horizon.effective(far) is None and horizon.digest(far) is None
    assert horizon.public(far)['state'] == 'stale' and 'el_deg' not in horizon.public(far)


def test_mask_interpolates_with_wrap_floor_and_nan():
    el = [0.0] * 360
    el[359], el[0], el[1] = 10.0, 20.0, 4.0
    qth = dict(POSITION, min_elevation_deg=3.0, horizon=horizon.build('grid', el, POSITION))
    got = horizon.mask_deg(qth, [359.5, 0.5, -0.5, 720.25, 90.0, float('nan')])
    assert np.allclose(got[:5], [15.0, 12.0, 15.0, 16.0, 3.0])
    assert math.isnan(got[5])
    assert horizon.interpolate(el, 359.5) == 15.0
    assert np.allclose(horizon.mask_deg(qth, [90.0], override=7.5), 7.5)


def test_sector_profile_matches_geoqfh_and_summary_solid_angle():
    sectors = [5, 10, 20, 45, 65, 45, 20, 10]
    p = horizon.sectors_profile(sectors)
    assert p[0] == 5 and p[45] == 10 and p[180] == 65 and p[315] == 10
    assert p[22] == pytest.approx(5 + 5 * 22 / 45, abs=1e-4)
    assert p[337] == pytest.approx(10 - 5 * 22 / 45, abs=1e-4)
    with pytest.raises(ValueError):
        horizon.sectors_profile([5] * 7)
    assert horizon.summary([0.0] * 360)['open_sky_fraction'] == 1.0
    assert horizon.summary([30.0] * 360)['open_sky_fraction'] == pytest.approx(0.5)
    s = horizon.summary(profile(), floor=4.0)
    assert s['max_az_deg'] == 180 and s['min_el_deg'] == 4.0 and s['sector_max_deg']['S'] == pytest.approx(12.0)


def test_public_view_withholds_position_and_detail():
    qth = dict(
        POSITION,
        min_elevation_deg=0,
        horizon=horizon.build('terrain', profile(), POSITION, dist_m=[50.0] * 360, cover=[1.0] * 359 + [0.5]),
    )
    view = horizon.public(qth)
    assert 'position' not in json.dumps(view) and str(POSITION['lat_deg']) not in json.dumps(view)
    assert view['verified_fraction'] == pytest.approx(359 / 360, abs=1e-4)
    assert 'dist_m' not in view and 'dist_m' in horizon.public(qth, detail=True)
    broken = dict(POSITION, horizon=dict(version=1))
    assert horizon.public(broken)['state'] == 'invalid'


def test_identity_unchanged_without_horizon_and_bound_with_it(tmp_path):
    from soapypower import satellites

    sd = satellites.backend(ROOT)
    qth = observer(tmp_path)
    geometry = {k: float(qth[k]) for k in ('lat_deg', 'lon_deg', 'alt_m', 'min_elevation_deg')}
    legacy = __import__('hashlib').sha256(json.dumps(geometry, sort_keys=True).encode()).hexdigest()
    assert satellites.observer_identity(sd, tmp_path / 'qth.json') == legacy
    horizon.store(tmp_path, horizon.build('grid', profile(), POSITION))
    first = satellites.observer_identity(sd, tmp_path / 'qth.json')
    horizon.store(tmp_path, horizon.build('grid', profile(3.0), POSITION))
    assert first != legacy and satellites.observer_identity(sd, tmp_path / 'qth.json') not in (first, legacy)
    (tmp_path / 'qth.json').write_text(json.dumps(dict(qth, horizon=dict(version=1))), encoding='utf-8')
    with pytest.raises(ValueError, match='horizon'):
        satellites.observer(sd, tmp_path / 'qth.json')


@pytest.mark.skipif(os.name == 'nt', reason='POSIX file modes')
def test_store_keeps_fields_mode_history_and_rejects_other_positions(tmp_path):
    observer(tmp_path)
    (tmp_path / 'qth.json').chmod(0o600)
    value = horizon.build('manual', horizon.sectors_profile([1] * 8), POSITION)
    stored = horizon.store(tmp_path, value, min_elevation_deg=4.0)
    on_disk = json.loads((tmp_path / 'qth.json').read_bytes())
    assert on_disk == stored and on_disk['source'] == 'test' and on_disk['min_elevation_deg'] == 4.0
    assert on_disk['horizon']['source'] == 'manual'
    assert (tmp_path / 'qth.json').stat().st_mode & 0o777 == 0o600
    assert len(list((tmp_path / '.observer-history').iterdir())) == 1
    elsewhere = horizon.build('manual', horizon.sectors_profile([1] * 8), dict(lat_deg=0.0, lon_deg=0.0))
    with pytest.raises(ValueError, match='another position'):
        horizon.store(tmp_path, elsewhere)
    assert 'horizon' not in horizon.store(tmp_path, None)
    (tmp_path / 'qth.json').unlink()
    with pytest.raises(ValueError, match='observer position'):
        horizon.store(tmp_path, value)


def test_predict_hides_samples_behind_the_profile(monkeypatch):
    import satdb as sd

    monkeypatch.setattr(sd, 'tle_eligibility', lambda *a, **k: {'eligible': True})

    def topo(l1, l2, t, qth):
        t = np.asarray(t, float)
        az = (t * 0.36) % 360  # one full turn in 1000 s at 15 degrees elevation
        return np.full(t.shape, 15.0), az, np.full(t.shape, 9e5), np.zeros(t.shape)

    monkeypatch.setattr(sd, 'topo', topo)
    db = {1: dict(name='sat', sat_status='alive', l1='', l2='', transmitters=[dict(f_hz=1e8)])}
    el = [0.0] * 360
    for az in range(90, 181):
        el[az] = 30.0
    qth = dict(POSITION, alt_m=0, min_elevation_deg=0, horizon=horizon.build('grid', el, POSITION))
    p = sd.predict(db, qth, 0, 1000, [dict(lo_hz=0, hi_hz=1e12)], step=5)[0]
    window = (p['t'] >= 0) & (p['t'] <= 1000)
    hidden = (p['el'] <= p['mask']) & window
    assert np.all((p['az'][hidden] >= 89) & (p['az'][hidden] <= 181))
    assert hidden.sum() > 20 and p['t_rise'] == 0
    flat = dict(qth, horizon=None)
    flat.pop('horizon')
    assert np.all(sd.predict(db, flat, 0, 1000, [dict(lo_hz=0, hi_hz=1e12)], step=5)[0]['mask'] == 0)
    with pytest.raises(ValueError):
        sd.predict(db, dict(qth, horizon=dict(version=9)), 0, 1000, [dict(lo_hz=0, hi_hz=1e12)])


def test_crossing_refines_against_the_azimuth_mask():
    from types import SimpleNamespace

    from soapypower import satellites

    # Rises at 1 deg/s through a mask that is 12.345 deg at this azimuth.
    sd = SimpleNamespace(topo=lambda a, b, t, q: (np.asarray(t, float), np.full(len(np.atleast_1d(t)), 200.0)))
    mask = lambda az: 12.345 if 150 <= az <= 250 else 0.0
    rise = satellites.elevation_crossing(sd, dict(l1='', l2=''), {}, 0, 30, mask, True)
    assert 12.345 <= rise <= 12.845
    qth = dict(POSITION, min_elevation_deg=2, horizon=horizon.build('grid', [5.0] * 360, POSITION))
    assert satellites.mask_function(qth)(123.0) == 5.0
    assert satellites.mask_function(dict(POSITION, min_elevation_deg=2))(123.0) == 2


def test_orbital_report_uses_sample_masks_and_draws_the_profile(tmp_path):
    import report_orbits as ro

    qth = dict(POSITION, min_elevation_deg=2, horizon=horizon.build('terrain', profile(), POSITION))
    t = np.linspace(0, 600, 61)
    az = np.linspace(100, 260, 61)
    el = 4 + 7 * np.sin(np.pi * t / 600)  # peaks at 11 deg where the ridge rises to 12 deg
    track = dict(
        norad=1,
        name='Behind the ridge',
        times_s=t.tolist(),
        az_deg=az.tolist(),
        el_deg=el.tolist(),
        mask_deg=horizon.mask_deg(qth, az).tolist(),
        range_rate_m_s=[0] * 61,
        transmitters=[dict(f_hz=435e6)],
    )
    data = dict(
        status='ready',
        time_origin_unix=1.8e9,
        duration_s=600,
        elevation_mask_deg=2,
        horizon=horizon.public(qth),
        tracks=[track],
    )
    (row,) = ro.display_tracks(data)
    visible = row[4]
    assert not visible.all() and visible.any()
    assert not visible[np.argmin(np.abs(az - 180))]
    assert ro.horizon_profile(data)[1].max() == pytest.approx(12.0)
    assert 'open sky' in ro.mask_text(data) and 'flat' in ro.mask_text(dict(elevation_mask_deg=3))
    legacy = dict(data, horizon=None, tracks=[{k: v for k, v in track.items() if k != 'mask_deg'}])
    assert ro.display_tracks(legacy)[0][4].all()
    ro.plot(dict(scope='test', variants={'features-on': data}), tmp_path)
    assert (tmp_path / 'orbital-az-el-features-on.png').stat().st_size > 50000


def test_superscan_curves_respect_the_exported_mask():
    import superscan_id as sid

    item = dict(
        name='s',
        heard=False,
        curve_t_s=[0, 50, 100, 150],
        curve_el=[20, 30, 20, 10],
        curve_rr=[0, 0, 0, 0],
        curve_mask=[15, 15, 15, 15],
        transmitters=[dict(f_mhz=145.8, mode='FM', alive=True, status='active')],
    )
    A = dict(timing=dict(span_s=150), id=dict(passes=[item]))
    band = dict(lo_hz=144e6, hi_hz=146e6)
    ((_, t, _, _),) = sid.predicted_curves(A, band)
    assert list(t) == [0, 50, 100]
    item['curve_mask'] = [15, 25, 25, 15]
    ((_, t, _, _),) = sid.predicted_curves(A, band)
    assert list(t) == [0, 50]
    item['curve_mask'] = [25, 35, 25, 15]
    assert sid.predicted_curves(A, band) == []
    del item['curve_mask']  # analyses written before azimuth masks: scalar floor
    ((_, t, _, _),) = sid.predicted_curves(A, band, min_el=15)
    assert list(t) == [0, 50, 100]


def test_sky_view_mask_helper_interpolates_and_respects_state():
    node = shutil.which('node')
    if not node:
        pytest.skip('Node needed for browser helpers')
    script = r'''
const vm=require('vm'),fs=require('fs'),assert=require('assert');
const context={finite:Number.isFinite,$:()=>({checked:true}),document:{getElementById(){return {}},addEventListener(){}},setTimeout(){}};
vm.createContext(context);
const source=fs.readFileSync(process.argv.at(-1),'utf8');
vm.runInContext(source.slice(source.indexOf('function horizonMaskAt'),source.indexOf('function satelliteAt')),context);
const el=new Array(360).fill(0);el[359]=10;el[0]=20;
assert.equal(context.horizonMaskAt({state:'active',el_deg:el},3,359.5),15);
assert.equal(context.horizonMaskAt({state:'active',el_deg:el},3,-0.5),15);
assert.equal(context.horizonMaskAt({state:'active',el_deg:el},3,90),3);
assert.equal(context.horizonMaskAt({state:'stale',el_deg:el},3,0),3);
assert.equal(context.horizonMaskAt(null,undefined,0),0);
assert.equal(context.horizonMaskAt({state:'active',el_deg:[1]},2,0),2);
'''
    subprocess.run([node, '-e', script, str(ROOT / 'soapypower/web/satellites.js')], check=True, timeout=90)
