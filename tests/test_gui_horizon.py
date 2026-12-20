"""GeoQFH page, catalogue, terrain rasters and the mask API served by the receive console."""

import json
import os
from pathlib import Path
import re
import sys
import threading
import urllib.error
import urllib.request

import pytest

from soapypower import geoqfh, gui, horizon

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from terrain_fixtures import write_cache  # noqa: E402
from test_satellite_gui import cache as satellite_cache  # noqa: E402

LAT, LON = 61.5, 8.25
POSIX_ONLY = pytest.mark.skipif(os.name == 'nt', reason='POSIX-only: flock leases')


@pytest.fixture
def server(tmp_path):
    (tmp_path / 'qth.json').write_text(
        json.dumps(dict(lat_deg=LAT, lon_deg=LON, alt_m=20.0, min_elevation_deg=1.0)), encoding='utf-8'
    )
    control = gui.Control(ROOT, tmp_path, queue=lambda args: 'test-job')
    http = gui.Server(('127.0.0.1', 0), control)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    yield control, 'http://127.0.0.1:' + str(http.server_port)
    http.shutdown()
    http.server_close()
    thread.join()


def get(url):
    return urllib.request.urlopen(urllib.request.Request(url), timeout=10)


def post(control, url, path, data, token=None):
    headers = {'Content-Type': 'application/json', 'X-CSRF-Token': token or control.token}
    return urllib.request.urlopen(
        urllib.request.Request(url + path, data=json.dumps(data).encode(), headers=headers), timeout=10
    )


def test_page_has_its_own_policy_token_and_only_listed_assets(server):
    control, url = server
    page = get(url + '/geoqfh/')
    body = page.read().decode()
    policy = page.headers['Content-Security-Policy']
    assert control.token in body and '__TOKEN__' not in body
    assert "'unsafe-eval'" in policy and "connect-src 'self'" in policy and "frame-ancestors 'self'" in policy
    console_policy = get(url + '/').headers['Content-Security-Policy']
    assert "'unsafe-eval'" not in console_policy
    # the console may frame only this host's own GeoQFH page, and nothing may frame the console
    assert "frame-src 'self'" in console_policy and "frame-ancestors 'none'" in console_policy
    assert get(url + '/theme.js').status == 200
    for src in re.findall(r'(?:src|href)="/geoqfh/([^"]+)"', body):
        response = get(url + '/geoqfh/' + src)
        assert response.status == 200 and response.headers['X-Content-Type-Options'] == 'nosniff'
    assert sorted(re.findall(r'src="/geoqfh/([^"]+)"', body)) == sorted(
        f for f in gui.GEOQFH_FILES if f.endswith('.js')
    )
    for bad in ('/geoqfh/../gui.py', '/geoqfh/vendor/../app.js', '/geoqfh/index.html', '/geoqfh/missing.js'):
        with pytest.raises(urllib.error.HTTPError) as error:
            get(url + bad)
        assert error.value.code == 404
    assert get(url + '/horizon.js').status == 200


def test_integrated_page_contains_no_built_in_location_or_external_fetches():
    folder = ROOT / 'soapypower/web/geoqfh'
    text = '\n'.join(
        p.read_text(encoding='utf-8')
        for p in (folder / 'app.js', folder / 'bridge.js', folder / 'index.html', folder / 'style.css')
    )
    # the observer comes from sessions/qth.json; the page carries no default address or position
    assert "obs: { address: '', lat: null, lon: null," in text
    assert not re.search(r'adressenavn=|kommunenummer=|nummer=\d', text)
    assert not re.search(r'https?://(celestrak|db\.satnogs|wcs\.geonorge|ws\.geonorge|api\.kartverket)', text)
    for path in (folder / 'app.js', folder / 'bridge.js'):
        assert not re.search(r'\bfetch\(\s*[\'"`]https?:', path.read_text(encoding='utf-8'))


def test_catalogue_scopes_from_the_local_cache(tmp_path):
    with pytest.raises(FileNotFoundError):
        geoqfh.catalog(tmp_path)
    satellite_cache(tmp_path / 'satdb')
    result = geoqfh.catalog(tmp_path)
    lines = result['elements'].splitlines()
    assert result['satellites'] == 1 and lines[0] == 'Synthetic test orbit' and lines[1].startswith('1 99001')
    assert result['transmitters'] == [['99001', 145.825, 145.825, 'BPSK']]
    assert geoqfh.catalog(tmp_path, 'band', 430.0, 440.0)['satellites'] == 0
    assert geoqfh.catalog(tmp_path, 'band', 145.0, 146.0)['satellites'] == 1
    assert geoqfh.catalog(tmp_path, 'all')['satellites'] == 1
    for bad in (('nope', None, None), ('band', None, None), ('band', 5.0, 1.0)):
        with pytest.raises(ValueError):
            geoqfh.catalog(tmp_path, *bad)
    rows = json.loads((tmp_path / 'satdb/tle.json').read_bytes())
    l1, l2 = rows[0]['l1'], rows[0]['l2']
    rows.append(dict(norad=99001, name='bad checksum', l1=l1[:68] + str((int(l1[68]) + 1) % 10), l2=l2))
    rows.append(dict(norad=99002, name='catalogue number mismatch', l1=l1, l2=l2))
    (tmp_path / 'satdb/tle.json').write_text(json.dumps(rows), encoding='utf-8')
    assert geoqfh.catalog(tmp_path, 'all')['satellites'] == 1
    assert geoqfh.catalog_number('A0001') == 100001 and geoqfh.catalog_number('I0001') is None


def test_geocode_returns_candidates_only():
    body = json.dumps(
        dict(
            adresser=[
                dict(
                    adressetekst='Testveien 1',
                    kommunenavn='TEST',
                    kommunenummer='9999',
                    representasjonspunkt=dict(lat=60.1, lon=10.2),
                ),
                dict(adressetekst='x'),
            ]
        )
    ).encode()
    seen = []
    result = geoqfh.geocode('Testveien 1, Test', getter=lambda url: seen.append(url) or body)
    assert result['candidates'] == [
        dict(text='Testveien 1', municipality='TEST', municipality_number='9999', lat_deg=60.1, lon_deg=10.2)
    ]
    assert seen[0].startswith(geoqfh.ADDRESS_API + '?') and 'Testveien+1++Test' in seen[0]
    for bad in ('', 'x', 'a' * 121, 'line\nbreak'):
        with pytest.raises(ValueError):
            geoqfh.geocode(bad, getter=lambda url: body)

    def offline(url):
        raise OSError('network unreachable')

    with pytest.raises(ValueError, match='unreachable'):
        geoqfh.geocode('Testveien 1', getter=offline)


@POSIX_ONLY
def test_mask_api_publishes_manual_grid_and_clear(server):
    control, url = server
    with pytest.raises(urllib.error.HTTPError) as error:
        post(control, url, '/api/horizon', dict(action='clear'), token='wrong')
    assert error.value.code == 403
    status = json.load(get(url + '/api/horizon'))
    assert status['mask'] == dict(state='none', min_elevation_deg=1.0) and status['terrain'] == dict(cached=False)
    saved = json.load(
        post(
            control, url, '/api/horizon', dict(action='manual', sectors=[1, 2, 3, 4, 5, 6, 7, 8], min_elevation_deg=0.5)
        )
    )
    assert (
        saved['mask']['state'] == 'active'
        and saved['mask']['source'] == 'manual'
        and saved['mask']['min_elevation_deg'] == 0.5
    )
    grid = [5.0] * 360
    saved = json.load(post(control, url, '/api/horizon', dict(action='grid', el_deg=grid, label='lab')))
    assert saved['mask']['label'] == 'Imported grid horizon: lab'
    qth = json.loads((control.sessions / 'qth.json').read_bytes())
    assert horizon.effective(qth) == [5.0] * 360
    for bad in (
        dict(action='grid', el_deg=['5'] * 360),
        dict(action='grid', el_deg=grid[:10]),
        dict(action='manual', sectors=[100] * 8),
        dict(action='nope'),
        dict(action='clear', extra=1),
        dict(action='clear', min_elevation_deg=91),
        dict(action='apply', params=[1]),
    ):
        with pytest.raises(urllib.error.HTTPError) as error:
            post(control, url, '/api/horizon', bad)
        assert error.value.code == 400
    assert json.load(post(control, url, '/api/horizon', dict(action='clear')))['mask']['state'] == 'none'
    assert 'horizon' not in json.loads((control.sessions / 'qth.json').read_bytes())


@POSIX_ONLY
def test_terrain_rasters_are_served_only_for_the_current_observer(server):
    control, url = server
    write_cache(control.sessions, LAT, LON)
    status = json.load(get(url + '/api/horizon'))
    assert status['terrain']['current'] and len(status['terrain']['rasters']) == 5
    blob = get(url + '/api/geoqfh/terrain/0').read()
    assert blob[:2] == b'II' and get(url + '/api/geoqfh/terrain/4').headers['Content-Type'] == 'image/tiff'
    for bad in ('5', 'x', '-1', '001'):
        with pytest.raises(urllib.error.HTTPError):
            get(url + '/api/geoqfh/terrain/' + bad)
    post(
        control,
        url,
        '/api/satellites/observer',
        dict(lat_deg=LAT + 0.01, lon_deg=LON, alt_m=20.0, min_elevation_deg=1.0),
    )
    with pytest.raises(urllib.error.HTTPError) as error:
        get(url + '/api/geoqfh/terrain/0')
    assert error.value.code == 404


@POSIX_ONLY
def test_mask_changes_wait_for_a_running_terrain_job(server):
    from soapypower.gui_service import file_lock
    from soapypower.terrain import LOCK

    control, url = server
    with file_lock(control.sessions / LOCK):
        with pytest.raises(urllib.error.HTTPError) as error:
            post(control, url, '/api/horizon', dict(action='manual', sectors=[1] * 8))
        assert 'terrain job is running' in json.load(error.value)['error']
        assert json.load(post(control, url, '/api/horizon', dict(action='apply')))['state'] == 'running'


def test_catalogue_endpoint(server):
    control, url = server
    with pytest.raises(urllib.error.HTTPError) as error:
        get(url + '/api/geoqfh/catalog')
    assert error.value.code == 404
    satellite_cache(control.sessions / 'satdb')
    body = json.load(get(url + '/api/geoqfh/catalog?scope=band&lo_mhz=145&hi_mhz=146'))
    assert body['satellites'] == 1 and body['scope'] == 'band'
    with pytest.raises(urllib.error.HTTPError):
        get(url + '/api/geoqfh/catalog?scope=band&lo_mhz=x&hi_mhz=146')


def test_map_context_cache_api_and_csrf_download(server, monkeypatch):
    control, url = server
    result = json.loads(get(url + '/api/geoqfh/map?radius_m=1000').read())
    assert not result['configured'] and result['radius_m'] == 1000
    monkeypatch.setattr(control.map_context, 'start', lambda radius: {'state': 'running', 'radius_m': radius})
    assert json.loads(post(control, url, '/api/geoqfh/map', {'radius_m': 500}).read())['radius_m'] == 500
    with pytest.raises(urllib.error.HTTPError) as error:
        post(control, url, '/api/geoqfh/map', {'radius_m': 500}, token='invalid')
    assert error.value.code == 403
    with pytest.raises(urllib.error.HTTPError) as error:
        get(url + '/api/geoqfh/map?radius_m=999999')
    assert error.value.code == 400
