"""Terrain horizon: projection, GeoTIFF decoding, the ray march, WCS fetching and the job lifecycle (no network)."""

import json
import math
import os
from pathlib import Path
import sys

import numpy as np
import pytest

from soapypower import horizon, terrain

sys.path.insert(0, str(Path(__file__).resolve().parent))
from terrain_fixtures import lzw_encode, write_cache, write_geotiff  # noqa: E402

LAT, LON = 61.5, 8.25  # synthetic site; terrain is generated, never fetched
POSIX_ONLY = pytest.mark.skipif(os.name == 'nt', reason='POSIX-only: flock leases')

# proj4js 2.12.1, '+proj=utm +zone=33 +ellps=GRS80 +units=m +no_defs' (the GeoQFH browser projection)
PROJ4 = [
    (59.9139, 10.7522, 262560.48218126275, 6649443.583972812),
    (60.3913, 5.3221, -32117.390648896922, 6734201.591537621),
    (58.0, 5.0, -89765.61316478066, 6472530.4634706285),
    (70.66, 23.68, 819867.506945682, 7862392.646913715),
    (71.1, 31.0, 1072474.149361594, 7964771.806335306),
    (60.0, 15.0, 500000.0, 6651411.190239697),
    (59.9, 10.75, 262338.22707644716, 6647905.613117244),
]


@pytest.mark.parametrize('lat,lon,east,north', PROJ4)
def test_utm33_matches_proj4_to_a_millimetre(lat, lon, east, north):
    x, y = terrain.utm33(lat, lon)
    assert abs(x - east) < 1e-3 and abs(y - north) < 1e-3


def test_site_convergence_and_scale():
    where = terrain.site(63.0, 10.0)
    # grid bearing of true north: east of grid north west of the 15 E central meridian
    assert where['convergence'] == pytest.approx(math.radians(5 * math.sin(math.radians(63))), abs=2e-4)
    assert 0.9996 < where['scale'] < 1.0006
    assert terrain.site(60.0, 15.0)['convergence'] == pytest.approx(0, abs=1e-9)


@pytest.mark.parametrize('compression', ['none', 'deflate', 'lzw', 'packbits'])
@pytest.mark.parametrize('tiled', [True, False])
@pytest.mark.parametrize('order', ['<', '>'])
def test_geotiff_reader_round_trips(compression, tiled, order):
    z = np.random.default_rng(3).normal(200, 40, (150, 133)).astype('f4')
    z[3, 4] = -9999
    for predictor, dtype in ((1, 'f4'), (3, 'f4'), (3, 'f8'), (2, 'i2'), (1, 'u2')):
        values = z if dtype[0] == 'f' else np.round(np.clip(z, 0, 5000)).astype(dtype)
        if dtype[0] == 'i':
            values[3, 4] = -9999
        blob = write_geotiff(
            values,
            1000.0,
            9000.0,
            4.0,
            compression=compression,
            tiled=tiled,
            predictor=predictor,
            order=order,
            dtype=dtype,
            nodata=-9999 if dtype[0] != 'u' else None,
        )
        got, geo = terrain.read_geotiff(blob)
        want = values.astype('f4')
        want[~((want > -12000) & (want < 9000))] = np.nan
        if dtype[0] != 'u':
            want[3, 4] = np.nan
        np.testing.assert_allclose(got, want, equal_nan=True)
        assert (geo['epsg'], geo['x0'], geo['y1'], geo['x1'], geo['y0'], geo['w'], geo['h']) == (
            25833,
            1000,
            9000,
            1532,
            8400,
            133,
            150,
        )


def test_geotiff_reader_lzw_table_resets_and_pixel_is_point():
    z = (np.tile(np.arange(6000, dtype='f4'), (40, 1)) % 41) + 7
    blob = write_geotiff(z, 0.0, 100.0, 1.0, compression='lzw', tiled=False)
    assert np.array_equal(terrain.read_geotiff(blob)[0], z)
    assert terrain._lzw(lzw_encode(bytes(range(256)) * 50)) == bytes(range(256)) * 50
    _, geo = terrain.read_geotiff(write_geotiff(z[:4, :4], 10.0, 20.0, 2.0, pixel_is_point=True))
    assert (geo['x0'], geo['y1']) == (10.0, 20.0)


def test_sparse_blocks_are_missing_data_and_the_cache_format_round_trips():
    z = np.full((300, 260), 12.5, dtype='f4')
    z[:128, :128] = np.nan  # one whole tile without data, as ArcGIS writes open sea
    blob = write_geotiff(z, 1000.0, 9000.0, 1.0, sparse=True)
    assert len(blob) == len(write_geotiff(z, 1000.0, 9000.0, 1.0)) - 128 * 128 * 4
    got, geo = terrain.read_geotiff(blob)
    assert np.isnan(got[:128, :128]).all() and (got[128:, :] == 12.5).all() and (got[:, 128:] == 12.5).all()
    again, geo2 = terrain.read_geotiff(terrain.write_geotiff(got, geo))
    np.testing.assert_array_equal(again, got)
    keys = ('epsg', 'x0', 'y1', 'dx', 'dy', 'w', 'h')
    assert {k: geo2[k] for k in keys} == {k: geo[k] for k in keys}
    stripped = write_geotiff(z, 0.0, 300.0, 1.0, tiled=False, sparse=True)
    assert np.isnan(terrain.read_geotiff(stripped)[0][:16, :128]).all()


def test_geotiff_reader_rejects_unsupported_input():
    with pytest.raises(ValueError, match='Not a TIFF'):
        terrain.read_geotiff(b'<ServiceExceptionReport>nope</ServiceExceptionReport>')
    with pytest.raises(ValueError, match='BigTIFF'):
        terrain.read_geotiff(b'II+\x00' + b'\x00' * 20)
    blob = bytearray(write_geotiff(np.ones((4, 4)), 0, 4, 1))
    with pytest.raises(ValueError):
        terrain.read_geotiff(bytes(blob[:-10]))


def cache(tmp_path, house=None):
    (tmp_path / 'qth.json').write_text(
        json.dumps(dict(lat_deg=LAT, lon_deg=LON, alt_m=20.0, min_elevation_deg=0)), encoding='utf-8'
    )
    return write_cache(tmp_path, LAT, LON, house=house)


def test_ray_march_finds_ridge_hill_and_respects_the_roof_exclusion(tmp_path):
    value = cache(tmp_path, house=(6.0, 9.0))
    rasters = terrain.load(tmp_path, value)
    where = terrain.site(LAT, LON)
    result = terrain.horizon(rasters, where, terrain.params())
    el, dist = np.array(result['el_deg']), np.array(result['dist_m'], dtype=float)
    expected = math.degrees(math.atan2(170 - 26 - 600**2 / (2 * terrain.R_EARTH), 600))
    assert el[180] == pytest.approx(expected, abs=0.3) and dist[180] == pytest.approx(600, abs=15)
    # the synthetic hill sits on grid east; its true azimuth is 90 deg minus the grid bearing of true north
    east = round(90 - math.degrees(where['convergence']))
    hill = math.degrees(math.atan2(420 - 26 - 8000**2 / (2 * terrain.R_EARTH), 8000))
    assert el[east] == pytest.approx(hill, abs=0.3) and 7000 < dist[east] < 9000 and el[90] < el[east]
    assert el[0] < 0.2 and all(result['complete']) and result['ground_m'] == pytest.approx(20.0)
    roof = terrain.horizon(rasters, where, terrain.params(dict(dom_exclude_m=0, agl_m=2)))
    assert min(roof['el_deg']) > 40  # the observer's own roof fills the sky without the exclusion radius
    refracted = terrain.horizon(rasters, where, terrain.params(dict(refraction_k=4 / 3)))
    assert refracted['el_deg'][east] > el[east]


def test_params_are_bounded():
    assert terrain.params() == terrain.DEFAULTS
    for bad in (
        dict(agl_m=0),
        dict(dom_exclude_m=500),
        dict(refraction_k=0.5),
        dict(agl_m=True),
        dict(other=1),
        dict(agl_m=float('nan')),
    ):
        with pytest.raises(ValueError):
            terrain.params(bad)


CAPS = b'''<?xml version="1.0"?><WCS_Capabilities xmlns="http://www.opengis.net/wcs" version="1.0.0"><Service><name>NHM_DOM_25833</name></Service>
<ContentMetadata><CoverageOfferingBrief><name>nhm_dom_topo_25833</name></CoverageOfferingBrief>
<CoverageOfferingBrief><name>nhm_dom_topo_25833_skyggerelieff</name></CoverageOfferingBrief></ContentMetadata></WCS_Capabilities>'''


def test_coverage_name_skips_hillshade_and_rejects_ambiguity():
    assert terrain.coverage_name(CAPS, 'dom') == 'nhm_dom_topo_25833'
    with pytest.raises(ValueError, match='Ambiguous or missing'):
        terrain.coverage_name(CAPS, 'dtm')
    with pytest.raises(ValueError, match='No WCS'):
        terrain.coverage_name(b'<WCS_Capabilities/>', 'dtm')


def fake_service(fail=()):
    from urllib.parse import parse_qs, urlsplit

    calls = []

    def getter(url, timeout):
        calls.append(url)
        kind = 'dtm' if 'dtm' in url else 'dom'
        query = parse_qs(urlsplit(url).query)
        if query['request'] == ['GetCapabilities']:
            return CAPS.replace(b'dom', kind.encode()), 'text/xml'
        if kind in fail:
            raise OSError('service unavailable')
        x0, y0, x1, y1 = map(float, query['BBOX'][0].split(','))
        n = int(query['WIDTH'][0])
        step = (x1 - x0) / n
        assert (
            query['CRS'] == ['EPSG:25833']
            and query['FORMAT'] == ['GeoTIFF']
            and query['coverage'] == ['nhm_%s_topo_25833' % kind]
        )
        return write_geotiff(np.full((n, n), 10.0 if kind == 'dtm' else 12.0), x0, y1, step), 'image/tiff'

    return getter, calls


def test_fetch_builds_a_private_cache_all_or_nothing(tmp_path):
    qth = dict(lat_deg=LAT, lon_deg=LON)
    getter, _ = fake_service(fail=('dom',))
    with pytest.raises(RuntimeError, match=r'incomplete.*dom \+-250 m.*dom \+-2000 m'):
        terrain.fetch(tmp_path, qth, getter=getter)
    assert not (tmp_path / 'terrain').exists() and not list(tmp_path.glob('.terrain-*'))
    getter, calls = fake_service()
    value = terrain.fetch(tmp_path, qth, getter=getter)
    assert [r['kind'] for r in value['rasters']] == ['dtm', 'dom', 'dtm', 'dom', 'dtm'] and value['errors'] == []
    assert terrain.manifest(tmp_path) == value and terrain.matches(value, qth)
    assert all(r['sha256'] != r['source_sha256'] for r in value['rasters'])  # normalized for every reader
    assert not terrain.matches(value, dict(lat_deg=LAT + 0.01, lon_deg=LON))
    if os.name != 'nt':
        assert (tmp_path / 'terrain').stat().st_mode & 0o777 == 0o700
    assert len(calls) == 10 and not list(tmp_path.glob('.terrain-*'))
    getter, _ = fake_service(fail=('dtm', 'dom'))
    with pytest.raises(RuntimeError, match='incomplete'):
        terrain.fetch(tmp_path, qth, getter=getter)
    assert terrain.manifest(tmp_path) == value  # the previous cache survives a failed refresh


def test_ground_height_needs_the_fine_model_but_sea_falls_back_to_coarse_layers(tmp_path):
    value = cache(tmp_path)
    rasters = terrain.load(tmp_path, value)
    where = terrain.site(LAT, LON)
    coarse_only = [r for r in rasters if not (r['kind'] == 'dtm' and r['geo']['dx'] <= terrain.FINE_STEP_M)]
    with pytest.raises(ValueError, match='ground height is unknown'):
        terrain.horizon(coarse_only, where, terrain.params())
    # open sea north of the antenna: missing in the 1 m and 10 m models, present in the 100 m model
    for r in rasters:
        if r['kind'] == 'dtm' and r['geo']['dx'] < 100:
            g = r['geo']
            ys = g['y1'] - (np.arange(g['h']) + 0.5) * g['dy']
            r['z'][ys > where['y'] + 120, :] = np.nan
    result = terrain.horizon(rasters, where, terrain.params())
    assert result['complete'][0] and result['cover'][0] > 0.98 and result['el_deg'][0] < 0.5


@POSIX_ONLY
def test_jobs_publish_only_on_success_and_download_leaves_the_mask(tmp_path):
    cache(tmp_path)
    stored = terrain.run('apply', tmp_path, terrain.params(), min_elevation_deg=2.0)
    qth = json.loads((tmp_path / 'qth.json').read_bytes())
    assert qth['horizon'] == stored and qth['min_elevation_deg'] == 2.0
    assert stored['params']['verified_azimuths'] == 360 and stored['params']['ground_m'] == 20.0
    assert terrain.read_state(tmp_path)['state'] == 'finished'
    getter, _ = fake_service()
    assert terrain.run('download', tmp_path, terrain.params(), getter=getter) is None
    assert json.loads((tmp_path / 'qth.json').read_bytes())['horizon'] == stored
    (tmp_path / 'terrain' / 'manifest.json').unlink()
    with pytest.raises(ValueError, match='No terrain cache'):
        terrain.run('apply', tmp_path, terrain.params())
    state = terrain.read_state(tmp_path)
    assert state['state'] == 'failed' and 'No terrain cache' in state['error']
    assert json.loads((tmp_path / 'qth.json').read_bytes())['horizon'] == stored


@POSIX_ONLY
def test_cache_for_another_position_is_refused(tmp_path):
    cache(tmp_path)
    assert terrain.raster_file(tmp_path, 0).name == '0-dtm-250.tif'
    with pytest.raises(ValueError, match='Unknown terrain raster'):
        terrain.raster_file(tmp_path, 9)
    (tmp_path / 'qth.json').write_text(
        json.dumps(dict(lat_deg=LAT + 0.01, lon_deg=LON, alt_m=0, min_elevation_deg=0)), encoding='utf-8'
    )
    with pytest.raises(ValueError, match='another position'):
        terrain.raster_file(tmp_path, 0)
    with pytest.raises(ValueError, match='another position'):
        terrain.run('apply', tmp_path, terrain.params())
    status = terrain.status(tmp_path)
    assert status['terrain']['cached'] and not status['terrain']['current'] and 'site' not in status['terrain']


@POSIX_ONLY
def test_status_reports_interrupted_and_young_starting_jobs(tmp_path):
    terrain.write_state(tmp_path, dict(state='running', mode='refresh'))
    assert terrain.read_state(tmp_path)['state'] == 'interrupted'
    terrain.write_state(tmp_path, dict(state='starting', mode='refresh'))
    assert terrain.read_state(tmp_path)['state'] == 'starting'
    (tmp_path / terrain.STATE).write_text('{', encoding='utf-8')
    assert terrain.read_state(tmp_path)['state'] == 'invalid'
    status = terrain.status(tmp_path)
    assert (
        status['observer'] is None and status['terrain'] == dict(cached=False) and status['mask'] == dict(state='none')
    )


def test_cli_status_and_apply(tmp_path, capsys):
    cache(tmp_path)
    assert terrain.main(['status', '--sessions', str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)['terrain']['current'] is True
    if os.name != 'nt':
        assert terrain.main(['apply', '--sessions', str(tmp_path), '--agl', '10']) == 0
        out = json.loads(capsys.readouterr().out)
        assert (
            out['state'] == 'finished'
            and horizon.state(json.loads((tmp_path / 'qth.json').read_bytes()))[0] == 'active'
        )
        assert terrain.main(['apply', '--sessions', str(tmp_path), '--agl', '500']) == 2
        assert terrain.main(['apply', '--sessions', str(tmp_path), '--min-elevation', '95']) == 2
