"""Outside data sources: parsing, politeness, failure behaviour and how a dossier uses them. No network."""
import json
import sys
import time
import urllib.error
from pathlib import Path
from unittest import mock

import pytest

from soapypower import external_sources as ext

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

GP = b'''OBJECT_NAME,OBJECT_ID,EPOCH,MEAN_MOTION,ECCENTRICITY,INCLINATION,RA_OF_ASC_NODE,ARG_OF_PERICENTER,MEAN_ANOMALY,EPHEMERIS_TYPE,CLASSIFICATION_TYPE,NORAD_CAT_ID,ELEMENT_SET_NO,REV_AT_EPOCH,BSTAR,MEAN_MOTION_DOT,MEAN_MOTION_DDOT
CZ-8A R/B,2026-290K,2026-12-21T22:46:45.480864,13.75794517,.01084924,49.9853,47.7114,150.5109,210.1962,0,U,101750,999,12,-.606409E-6,-.142E-5,0
WHOLE SECOND,2026-290A,2026-12-21T22:46:45,13.75794517,.01084924,49.9853,47.7114,150.5109,210.1962,0,U,69001,999,12,0,0,0
BROKEN,2026-290B,not a date,13.7,.01,49.9,47.7,150.5,210.1,0,U,69002,999,12,0,0,0
'''
SATCAT = '''OBJECT_NAME,OBJECT_ID,NORAD_CAT_ID,OBJECT_TYPE,OPS_STATUS_CODE,OWNER,LAUNCH_DATE,LAUNCH_SITE,DECAY_DATE,PERIOD,INCLINATION,APOGEE,PERIGEE,RCS,DATA_STATUS_CODE,ORBIT_CENTER,ORBIT_TYPE
KEEP,2026-088D,68795,PAY,+,JPN,2026-04-23,RLLB,,95.19,97.53,538,518,,,EA,ORB
DEBRIS,2026-088Z,68799,DEB,,JPN,2026-04-23,RLLB,,95.19,97.53,538,518,,,EA,ORB
OLD,1957-001B,2,PAY,D,CIS,1957-10-04,TYMSC,1958-01-03,96.19,65.10,938,214,,,EA,IMP
'''


def observation(ident, status, start, norad=68795, **extra):
    return dict(dict(id=ident, status=status, start=ext.iso(start), end=ext.iso(start + 300), norad_cat_id=norad, station_name=f'S{ident}', ground_station=ident % 3, station_lat=1.0, station_lng=2.0,
                     observation_frequency=437505000, transmitter_mode='AFSK', transmitter_baud=1200, demoddata=[], waterfall_status='with-signal', max_altitude=40.0, tle1=None, tle2=None), **extra)


def test_catalogue_csv_carries_six_digit_objects_and_skips_broken_rows():
    pytest.importorskip('sgp4')
    import satdb
    rows = satdb.parse_elements(GP)
    assert [r['norad'] for r in rows] == [101750, 69001]
    assert rows[0]['l1'].startswith('1 A1750U 26290K') and all(satdb.valid_tle(r['l1'], r['l2']) for r in rows)
    assert 'FORMAT=csv' in satdb.CELESTRAK
    with pytest.raises(ValueError):
        satdb.parse_elements(GP.splitlines()[0] + b'\n')


def test_catalogue_stops_asking_when_the_server_refuses(tmp_path):
    import satdb
    with mock.patch.object(satdb, '_get', side_effect=urllib.error.HTTPError('u', 403, 'Forbidden', {}, None)) as get:
        with pytest.raises(RuntimeError):
            satdb.refresh_catalog(tmp_path / 'catalog')
    assert get.call_count == 1


def test_satcat_leaves_out_debris_and_long_decayed_objects():
    with mock.patch.object(ext, 'get', return_value=(SATCAT.encode(), '')):
        value = ext.fetch_satcat()
    assert list(value['objects']) == ['68795'] and value['objects']['68795']['owner'] == 'JPN'


def test_recent_data_are_not_fetched_again_and_failures_keep_the_old_file(tmp_path):
    fetch = mock.Mock(return_value=dict(count=3))
    assert ext.update(tmp_path, 'satcat', fetch, 3600)['state'] == 'updated'
    assert ext.update(tmp_path, 'satcat', fetch, 3600)['state'] == 'current' and fetch.call_count == 1
    refuse = mock.Mock(side_effect=urllib.error.HTTPError('u', 403, 'Forbidden', {}, None))
    failed = ext.update(tmp_path, 'satcat', refuse, 0)
    assert failed['state'] == 'failed' and failed['wait_until_unix'] > time.time() + 7000
    assert ext.load(tmp_path, 'satcat')['count'] == 3
    assert ext.update(tmp_path, 'satcat', refuse, 0)['state'] == 'waiting' and refuse.call_count == 1
    row = next(r for r in ext.status(tmp_path) if r['id'] == 'satcat')
    assert row['count'] == 3 and '403' in row['error']


def test_one_failing_source_does_not_stop_the_others(tmp_path):
    sd = mock.Mock()
    sd.refresh_catalog.side_effect = RuntimeError('down')
    with mock.patch.object(ext, 'fetch_satcat', return_value=dict(objects={}, count=1)), mock.patch.object(ext, 'fetch_space_weather', side_effect=OSError('offline')):
        result = ext.refresh_all(tmp_path, sd)
        assert [result[k]['state'] for k in ('catalog', 'satcat', 'space-weather')] == ['failed', 'updated', 'failed']
        assert ext.refresh_all(tmp_path, sd)['catalog']['state'] == 'waiting' and sd.refresh_catalog.call_count == 1


def test_receptions_follow_pages_only_on_the_same_address_and_drop_coordinates():
    around = time.time() - 5 * ext.DAY
    pages = iter([(json.dumps([observation(1, 'good', around)]).encode(), f'<{ext.NETWORK}?cursor=x>; rel="next"'),
                  (json.dumps([observation(2, 'good', around, norad=1), observation(3, 'good', around)]).encode(), ''),
                  (json.dumps([observation(4, 'bad', around)]).encode(), '')])
    with mock.patch.object(ext, 'get', side_effect=lambda url, timeout: next(pages)) as get:
        value = ext.fetch_receptions(68795, around)
    assert [r['id'] for r in value['rows']] == [1, 3, 4] and value['complete'] and get.call_count == 3
    assert 'station_lat' not in json.dumps(value)
    with mock.patch.object(ext, 'get', return_value=(b'[]', '<https://example.org/api/observations/?cursor=x>; rel="next"')):
        with pytest.raises(ValueError):
            ext.fetch_receptions(68795, around)


def test_reception_summary_separates_confirmed_from_unmarked_and_needs_the_right_window(tmp_path):
    around = time.time() - 5 * ext.DAY
    rows = [observation(1, 'good', around), observation(2, 'good', around + 9000, waterfall_status='unknown'), observation(3, 'bad', around)]
    with mock.patch.object(ext, 'get', side_effect=[(json.dumps(rows[:2]).encode(), ''), (json.dumps(rows[2:]).encode(), '')]):
        assert ext.refresh_receptions(tmp_path, 68795, around)['state'] == 'updated'
    got = ext.receptions(tmp_path, 68795, around, around + 300, 437505437.505)
    assert (got['heard'], got['confirmed'], got['not_heard']) == (2, 1, 1)
    assert got['offset_ppm'] == pytest.approx(1.0, abs=1e-6)
    assert ext.receptions(tmp_path, 68795, around + 20 * ext.DAY, around + 20 * ext.DAY + 300) is None


def test_space_weather_reports_the_storm_before_a_capture_and_nothing_outside_the_cache(tmp_path):
    start = 1797552000.0
    ext.store(tmp_path, 'space-weather', dict(fetched_utc='2026-12-22T00:00:00+00:00', kp=[[start - 6 * 3600, 6.333], [start - 3 * 3600, 2.0], [start, 1.333], [start + 3 * 3600, 5.0]], f107=[[start, 128.0]]))
    got = ext.conditions(tmp_path, start + 600, start + 900)
    assert (got['kp_max'], got['kp_max_72h'], got['storm'], got['f107']) == (1.333, 6.333, True, 128.0)
    assert ext.conditions(tmp_path, start + 9 * 3600, start + 10 * 3600) is None
    assert ext.conditions(tmp_path / 'none', start, start + 1) is None


def test_attached_evidence_never_touches_the_ranking_and_reaches_the_report(tmp_path):
    from soapypower import traceback_report
    around = time.time() - 5 * ext.DAY
    ext.store(tmp_path, 'satcat', dict(fetched_utc='2026-12-22T00:00:00+00:00', count=1, objects={'68795': dict(name='KEEP', type='PAY', status='+', owner='JPN', launched='2026-04-23', decayed=None)}))
    with mock.patch.object(ext, 'get', side_effect=[(json.dumps([observation(1, 'good', around, station_name='<b>x</b>')]).encode(), ''), (b'[]', '')]):
        ext.refresh_receptions(tmp_path, 68795, around + 150)
    comparison = dict(measurement=dict(start_unix=around, end_unix=around + 300), ranking=dict(best_norad=68795, queried_norad=68795),
                      candidates=[dict(norad=68795, eligible=True, fitted_carrier_hz=437505000.0, rms_hz=42.0, element_check=dict(tle_age_days_at_scan_midpoint=2.0))])
    before = json.dumps(comparison)
    dossier = dict(norad=68795, launch_cohort=[dict(norad=68795)], doppler_comparison=comparison, source_register=dict(inputs=[], method=[]))
    ext.attach(dossier, tmp_path)
    assert json.dumps(comparison) == before
    assert {r['provider'] for r in dossier['source_register']['inputs']} == {'CelesTrak SATCAT', 'SatNOGS Network'}
    assert str(tmp_path) not in json.dumps(dossier)
    html = traceback_report._outside(dossier['outside_evidence'], 68795)
    assert '1 reception rated good by 1 station' in html and 'operational' in html and '<b>x</b>' not in html


def test_nearest_station_elements_are_refitted(tmp_path):
    np = pytest.importorskip('numpy')
    sgp4 = pytest.importorskip('sgp4.api')
    import satdb
    row = satdb.parse_elements(GP)[1]
    sat = sgp4.Satrec.twoline2rv(row['l1'], row['l2'])
    epoch = (sat.jdsatepoch + sat.jdsatepochF - 2440587.5) * 86400
    t, qth = epoch + np.arange(0, 300, 10.0), dict(lat_deg=63.3, lon_deg=10.3, alt_m=50)
    f = 145e6 * (1 - satdb.topo(row['l1'], row['l2'], t, qth)[3] / 299792458.0)
    ext.store(tmp_path, 'receptions/69001', dict(rows=[dict(l1=row['l1'], l2=row['l2'])]))
    got = ext.element_check(tmp_path, dict(norad=69001, rms_hz=80.0, element_check={}), np.c_[t, f].tolist(), qth, satdb)
    same = dict(norad=69001, rms_hz=80.0, element_check=dict(tle_epoch_utc=got['epoch_utc']))
    assert ext.element_check(tmp_path, same, np.c_[t, f].tolist(), qth, satdb) is None
    assert got['rms_hz'] < 0.01 and got['fitted_carrier_hz'] == pytest.approx(145e6, abs=0.01) and got['frozen_rms_hz'] == 80.0


def test_geoqfh_reads_alpha5_catalogue_numbers():
    import shutil
    import subprocess
    if not shutil.which('node'):
        pytest.skip('needs node')
    source = (ROOT / 'soapypower/web/geoqfh/app.js').read_text(encoding='utf-8')
    start = source.index('const normId = ')
    code = source[start:source.index('};', start) + 2] + "console.log(JSON.stringify([normId('A1750'),normId('00005'),normId(' 25544'),normId('Z9999')]))"
    assert json.loads(subprocess.check_output(['node', '-e', code])) == ['101750', '5', '25544', '339999']
