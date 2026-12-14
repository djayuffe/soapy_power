import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from soapypower.satellite_traceback import Archive, compare, cospar, export, orbit, valid_elements

L1 = '1 69101U 26106E   26347.49389880  .00005136  00000-0  28911-3 0  9992'
L2 = '2 69101  97.4962  66.5325 0014422 272.5766  87.3814 15.13595751 32087'


def write(root, name, value):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding='utf-8')
    return path


@pytest.fixture
def archive(tmp_path):
    write(tmp_path, 'satdb/tle.json', [dict(norad=69101, name='OBJECT E', l1=L1, l2=L2)])
    write(tmp_path, 'satdb/satellites.json', [dict(norad_cat_id=69101, name='Unknown 2026-106E', operator='None')])
    write(tmp_path, 'satdb/transmitters.json', [dict(norad_cat_id=69101, downlink_low=401500000, mode='FSK', baud=9600)])
    write(tmp_path, 'satellite-claims.json', [dict(norad=69101, field='physical_identity', value='Taijing-3-05B', status='confirmed')])
    return Archive(tmp_path)


def test_dossier_does_not_promote_identity_or_catalog_claims(archive):
    result = archive.dossier('2026-106E')
    assert result['norad'] == 69101
    assert result['catalog']['operator'] is None
    assert result['catalog']['name'].startswith('Unknown')
    assert 'verification required' in result['claims'][0]['evidence_status']
    assert 'not independently verified' in result['transmitters'][0]['evidence_status']
    assert result['sources'][0]['sha256'] == hashlib.sha256((archive.root/'satdb/satellites.json').read_bytes()).hexdigest()


def test_cohort_preserves_objects_without_transmitters(archive):
    archive.elements[69102] = [dict(norad=69102, name='R/B', cospar='2026-106F')]
    archive.elements[12] = [dict(norad=12, cospar='2025-106A')]
    assert archive.cohort(69101) == [69101, 69102]
    assert len(archive.dossier(69101)['launch_cohort']) == 2


@pytest.mark.parametrize('value', ['../../etc/passwd', 'https://example.com', '0', '69101<script>', '2026-106'])
def test_query_validation(archive, value):
    with pytest.raises(ValueError):
        archive.resolve(value)


def test_tle_integrity_and_epoch_century():
    assert valid_elements(L1, L2, 69101)
    assert not valid_elements(L1, L2[:-1]+'0', 69101)
    assert not valid_elements(L1, L2, 69102)
    assert cospar(L1) == '2026-106E'
    assert cospar(L1[:9]+'57001A  '+L1[17:]) == '1957-001A'


def test_formulas_are_unit_consistent():
    q = orbit(dict(l1=L1, l2=L2), 401500000)
    assert 500 < q['perigee_km'] < q['apogee_km'] < 550
    assert 95 < q['period_min'] < 96
    assert 138 < q['overhead_fspl_db'] < 140
    assert q['horizon_fspl_db'] > q['overhead_fspl_db']
    assert 10000 < q['orbital_speed_doppler_scale_hz'] < 11000


def fake_sd(eligible=True, el=30):
    rr = np.linspace(-5000, 5000, 8)
    return SimpleNamespace(validate_qth=lambda q: None,
        tle_eligibility=lambda *a: dict(eligible=eligible, tle_age_days_at_scan_midpoint=0),
        topo=lambda *a: (np.full(8, el), np.zeros(8), np.full(8, 600000), rr),
        mask_deg=lambda q, az: np.full(8, 10))


def trace():
    return np.column_stack((np.arange(8)*10+1800000000, 401500000*(1-np.linspace(-5000,5000,8)/299792458)))


def test_doppler_sign_and_fixed_carrier_recovery(archive):
    result = compare(archive, 69101, trace(), {}, fake_sd())
    q = result['candidates'][0]
    assert q['eligible'] and q['rms_hz'] < 1e-6
    assert abs(q['fitted_carrier_hz']-401500000) < 1e-6
    assert q['constant_carrier_rms_hz'] > 4000


@pytest.mark.parametrize('sd', [fake_sd(False), fake_sd(el=-5)])
def test_stale_and_below_horizon_fail_closed(archive, sd):
    q = compare(archive, 69101, trace(), {}, sd)['candidates'][0]
    assert not q['eligible'] and 'rms_hz' not in q


def test_missing_points_not_interpolated_or_duplicated(archive):
    bad = trace();bad[1, 0] = bad[0, 0]
    with pytest.raises(ValueError):
        compare(archive, 69101, bad, {}, fake_sd())


def test_escape_export_and_reference_containment(archive, tmp_path):
    dossier = archive.dossier(69101);dossier['claims'].append({'value':'</pre><script>alert(1)</script>'})
    export(dossier, tmp_path/'out')
    assert '<script>' not in (tmp_path/'out/index.html').read_text(encoding='utf-8')
    (archive.root/'satellite-claims.json').unlink()
    outside = tmp_path.parent/'outside-claims.json';outside.write_text('[]', encoding='utf-8')
    (archive.root/'satellite-claims.json').symlink_to(outside)
    with pytest.raises(ValueError, match='escaped'):
        Archive(archive.root)


def test_report_metadata_embedding(archive):
    from soapypower.observatory import attach_tracebacks
    meta = dict(native=[dict(norad=69101), dict(norad=12)])
    attach_tracebacks(meta, archive.root)
    assert list(meta['satellite_tracebacks']) == ['69101']


def test_gcat_import_preserves_primary_uncertainty_and_source(archive, tmp_path):
    from soapypower.satellite_traceback import import_gcat
    tsv = tmp_path/'source.tsv'
    tsv.write_text('#JCAT\tSatcat\tPiece\tName\tType\nS69101\t69101\t2026-106E\tTaijing-3-05B?\tP\nS69102\t69102\t2026-106F\tLijian-1\tR\nS12345\t12345\t1980-001A\tOther\tP\n', encoding='utf-8')
    provenance = import_gcat(archive.root, 69101, tsv)
    result = Archive(archive.root).dossier(69101)
    assert len(result['gcat_launch_cohort']) == 2
    assert result['gcat_records'][0]['Name'].endswith('?')
    assert provenance['full_tsv_sha256'] == hashlib.sha256(tsv.read_bytes()).hexdigest()
    assert result['catalog']['name'].startswith('Unknown')
    tsv.write_text('bad input', encoding='utf-8')
    with pytest.raises(ValueError):
        import_gcat(archive.root, 69101, tsv)
    assert Archive(archive.root).dossier(69101)['gcat_records'] == result['gcat_records']


def test_gcat_nna_is_only_a_provisional_piece_crosswalk(archive):
    write(archive.root, 'gcat/objects.json', [dict(Satcat='NNA', Piece='2026-106E', Name='Taijing-3 05B', Type='P ?')])
    q = Archive(archive.root).dossier(69101)['gcat_records'][0]
    assert q['Satcat'] == 'NNA' and 'provisional' in q['traceback_association']


def test_real_propagation_range_rate_matches_range_derivative():
    from soapypower.satellites import backend
    sd = backend(Path(__file__).resolve().parents[1])
    from sgp4.api import Satrec
    sat = Satrec.twoline2rv(L1, L2)
    epoch = (sat.jdsatepoch+sat.jdsatepochF-2440587.5)*86400
    _, _, ranges, rr = sd.topo(L1, L2, np.array([epoch-1, epoch, epoch+1]), dict(lat_deg=63, lon_deg=10, alt_m=50))
    assert abs(rr[1]-(ranges[2]-ranges[0])/2) < 1


def test_atomic_generation_and_frozen_wide_catalog_layout(archive):
    from soapypower.satellites import sources
    root = archive.root
    generation = root/'.satdb-generations/generation-one'
    generation.parent.mkdir()
    (root/'satdb').rename(generation)
    (root/'satdb').symlink_to(generation, target_is_directory=True)
    cache, qth, _ = sources(root)
    assert cache.parent != root
    assert Archive(qth.parent).resolve('69101') == 69101
    (root/'catalog').mkdir()
    write(root, 'satdb/catalog.json', [dict(norad=69101, name='OBJECT E', l1=L1, l2=L2)])
    assert len(Archive(root).dossier(69101)['elements']) == 2


def test_primary_source_sibling_without_orbit_is_retained_not_fitted(archive):
    write(archive.root, 'gcat/objects.json', [dict(Satcat='69102', Piece='2026-106F', Name='Rocket stage')])
    current = Archive(archive.root)
    assert current.resolve('2026-106F') == 69102
    assert current.dossier(69101)['launch_cohort'][-1]['element_sets'] == []
    results = compare(current, 69101, trace(), {}, fake_sd())['candidates']
    q = next(q for q in results if q['norad'] == 69102)
    assert not q['eligible'] and 'rms_hz' not in q
