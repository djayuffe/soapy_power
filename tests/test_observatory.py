import base64
import gzip
import json
import re
from pathlib import Path

import numpy as np
import pytest

from soapypower import observatory as obs


def unpack(path):
    text = path.read_text()
    meta = json.loads(re.search(r'<script id="meta" type="application/json">(.*?)</script>', text, re.S)[1])
    payload = re.search(r'<script id="payload" type="application/octet-stream">(.*?)</script>', text, re.S)[1]
    values = np.frombuffer(gzip.decompress(base64.b64decode(payload)), dtype='<f8').reshape(-1, 3).copy()
    values[:, 0] += meta['t0']
    return meta, values, text


def record(i=0):
    return dict(time_start=f'2026-12-13T00:00:{i:02d}+00:00', time_stop=f'2026-12-13T00:00:{i+1:02d}+00:00',
                first_bin_center_hz=100e6, step_hz=1000, unit='dB', power=[-100, -90, -80, -70],
                masked_bins=[1], estimated_bins=[2])


def test_psd_masks_timestamps_and_source_precision(tmp_path):
    path = tmp_path / 'capture.jsonl'
    path.write_text('\n'.join(json.dumps(record(i)) for i in range(4)) + '\n{"partial":')
    item = obs.psd_source([path], row_budget=2, bins=128)
    assert len(item['meta']['spectra']) == 2
    assert len(item['values']) == 4
    assert {p[1] for p in item['values']} == {100e6, 100003000}
    assert [p[2] for p in item['values'][:2]] == [-15, 15]
    out = tmp_path / 'out'
    obs.render(item['meta'], item['values'], out)
    meta, values, _ = unpack(out / 'index.html')
    np.testing.assert_array_equal(values, item['values'])
    assert meta['tracePointCount'] == 0 and meta['spectrumPointCount'] == 4
    assert meta['scans'][0]['last_unix'] - meta['scans'][0]['first_unix'] == 4
    assert meta['scans'][0]['sha256'] == obs._digest(path)


def test_empty_modes_and_script_injection(tmp_path):
    meta = dict(scans=[], tracks=[], native=[], phase=[], telemetry=dict(fields={'</script><script>alert(1)</script>': {}}))
    result = obs.render(meta, [], tmp_path)
    actual, values, text = unpack(tmp_path / 'index.html')
    assert result['points'] == 0 and values.shape == (0, 3)
    assert '</script><script>alert(1)</script>' not in text
    assert '</script><script>alert(1)</script>' in actual['telemetry']['fields']
    assert 'No evidence available in this mode.' in text


def test_invalid_offsets_rejected(tmp_path):
    with pytest.raises(ValueError, match='offset'):
        obs.render(dict(tracks=[dict(o=0, n=2, s=0, step=1)]), [[1, 100, 1]], tmp_path)


def test_native_analysis_export_and_partition_merge(tmp_path):
    source = tmp_path / 'capture.jsonl'
    source.write_text(json.dumps(record()) + '\n')
    a = dict(t_ref=1797120000., T0=np.array([[1797120000.]]), T1=np.array([[1797120001.]]),
             info={}, bands=[dict(tracks=[dict(kind='drift', points=(np.array([0., 1.]), np.array([100e6, 100e6+1])),
                   levels=np.array([3., 4.]), step_hz=1., shift_hz=1., rate_peak_hz_s=1., rms_hz=.1)])])
    for name in ['part-01', 'part-02']:
        folder = tmp_path / name
        folder.mkdir()
        obs.analysis_source(a, source, folder)
    (tmp_path / 'native-report.pdf').write_bytes(b'pdf-fixture')
    obs.integrate_report(tmp_path)
    assert 'href="native-report.pdf"' in (tmp_path / 'index.html').read_text()
    meta, values, text = unpack(tmp_path / 'observatory/index.html')
    assert len(meta['tracks']) == 2 and len(meta['scans']) == 2 and len(values) == 4
    assert meta['tracks'][1]['s'] == 1 and meta['tracks'][1]['o'] == 2
    assert meta['tracks'][0]['id'] != meta['tracks'][1]['id']
    obs.integrate_report(tmp_path)
    assert (tmp_path / 'index.html').read_text().count('<!-- observatory:start -->') == 1


def test_atomic_bundle_contains_observatory_and_rolls_back(tmp_path, monkeypatch):
    from tools.report_bundle import bundle
    source = tmp_path / 'input.jsonl'
    source.write_text(json.dumps(record()) + '\n')
    dest = tmp_path / 'report'
    with bundle(dest, [source], observatory=True) as stage:
        (stage / 'index.html').write_text('Original report')
    published = dest.resolve()
    manifest = json.loads((dest / 'bundle-manifest.json').read_text())
    assert 'observatory/index.html' in manifest['files']
    assert 'observatory/data-manifest.json' in manifest['files']
    assert any('observatory/viewer.js' in p for p in manifest['inputs'])
    assert 'observatory/index.html' in (dest / 'index.html').read_text()
    def fail(*args):
        raise RuntimeError('GPU data generation failed')
    monkeypatch.setattr(obs, 'integrate_report', fail)
    with pytest.raises(RuntimeError, match='generation failed'):
        with bundle(dest, [source], observatory=True):
            pass
    assert dest.resolve() == published


def test_gui_discovers_only_published_contained_observatory(tmp_path):
    from soapypower.gui import Control
    name = 'superscan-20261213-130000'
    folder = tmp_path / name
    output = folder / 'analysis'
    output.mkdir(parents=True)
    (output / 'index.html').write_text('report')
    (output / 'observatory').mkdir()
    (output / 'observatory/index.html').write_text('3D')
    c = Control(Path(__file__).resolve().parents[1], tmp_path, queue=lambda args: 'disabled')
    expected = '/files/' + name + '/analysis/observatory/index.html'
    assert c.item(folder)['observatory_url'] == expected
    catalog = c.visual_catalog(name)
    assert catalog['observatory_url'] == expected
    assert catalog['items'][0]['url'] == expected
    (output / 'observatory/index.html').unlink()
    outside = tmp_path / 'private.html'
    outside.write_text('not report evidence')
    (output / 'observatory/index.html').symlink_to(outside)
    assert c.observatory_link(folder) is None


def test_psd_missing_utc_stays_missing(tmp_path):
    r = record()
    r['time_start'] = '2026-12-13T00:00:00'
    r['time_stop'] = '2026-12-13T00:00:01'
    path = tmp_path / 'raw.jsonl'
    path.write_text(json.dumps(r) + '\n')
    item = obs.psd_source([path])
    assert not item['values'] and not item['meta']['scans']


def test_analysis_without_moving_tracks_falls_back_to_psd(tmp_path):
    path = tmp_path / 'raw.jsonl'
    path.write_text(json.dumps(record()) + '\n')
    a = dict(t_ref=1797120000., T0=np.array([[1797120000.]]), T1=np.array([[1797120001.]]),
             info={}, bands=[])
    obs.analysis_source(a, path, tmp_path)
    obs.integrate_report(tmp_path, [path])
    meta, values, _ = unpack(tmp_path / 'observatory/index.html')
    assert not meta['tracks'] and len(meta['spectra']) == 1 and len(values) == 2


def test_archive_reports_are_available_in_main_gui(tmp_path):
    from soapypower.gui import Control
    folder = tmp_path / 'doppler-archive-20261211'
    output = folder / 'analysis' / 'observatory'
    output.mkdir(parents=True)
    (output / 'index.html').write_text('archive 3D')
    c = Control(Path(__file__).resolve().parents[1], tmp_path, queue=lambda args: 'disabled')
    rows = c.catalog()
    assert any(r['id'] == folder.name and r['observatory_url'] for r in rows)
