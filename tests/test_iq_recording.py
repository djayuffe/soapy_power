import json
import numpy as np
import pytest

from soapypower import iq_cli, iq_session
from soapypower.packet_radio import decode_file
from test_packet_radio import bits_for_frame

RATE = 240000
BAUD = 1200


def fsk(offset_hz=0.0, noise=0.02, repeats=1):
    bits, payload = bits_for_frame(scramble=False)
    sps = RATE // BAUD
    symbols = np.repeat(2 * bits.astype(float) - 1, sps)
    one = np.exp(1j * np.cumsum(2 * np.pi * (symbols * BAUD * 0.5 + offset_hz) / RATE))
    gap = np.zeros(RATE // 4, dtype=complex)
    iq = np.concatenate([gap, one] * repeats + [gap])
    rng = np.random.default_rng(7)
    iq = iq + noise * (rng.normal(size=len(iq)) + 1j * rng.normal(size=len(iq)))
    return (0.3 * iq).astype(np.complex64), payload


def blocks(iq, size=50000, overflow_at=None):
    for i in range(0, len(iq), size):
        yield iq[i : i + size], 1 if overflow_at == i else 0


def make_recording(tmp_path, iq, decimate=5, offset=0.0, **meta):
    folder = tmp_path / 'expert-20261220-130000-abc'
    meta = dict(center_hz=435e6, receiver_rate_hz=RATE, gain_db=30, baud=BAUD, modulation='fsk', norad=25544, **meta)
    manifest = iq_cli.record(blocks(iq), folder, meta, iq_cli.Decimator(decimate, offset, RATE))
    (folder / 'result.json').write_text(json.dumps(manifest))
    return folder, manifest


def test_decimator_is_block_size_independent_and_phase_continuous():
    iq, _ = fsk(offset_hz=3000)
    whole = iq_cli.Decimator(5, 3000, RATE).push(iq)
    pieces = iq_cli.Decimator(5, 3000, RATE)
    joined = np.concatenate([pieces.push(b) for b, _ in blocks(iq, size=7919)])
    assert len(whole) == len(joined) == len(iq) // 5
    assert np.allclose(whole, joined, atol=1e-5)


def test_record_manifest_counts_clipping_overflow_and_hash(tmp_path):
    iq, _ = fsk()
    loud = iq.copy()
    loud[1000:1010] = 1.0 + 0j
    folder = tmp_path / 'expert-x'
    manifest = iq_cli.record(blocks(loud, overflow_at=0), folder, {}, iq_cli.Decimator(5, 0, RATE))
    assert manifest['schema'] == iq_cli.SCHEMA and manifest['sample_rate_hz'] == RATE / 5
    assert manifest['clipped_input_samples'] == 10 and manifest['overflow_events'] == 1
    assert manifest['bytes'] == manifest['samples'] * 8 == (folder / 'iq.cf32').stat().st_size
    assert iq_session.verify(folder / 'iq.cf32', manifest)


def test_record_stops_at_sample_budget(tmp_path):
    iq, _ = fsk()
    manifest = iq_cli.record(blocks(iq), tmp_path / 'expert-y', {}, iq_cli.Decimator(5, 0, RATE), max_samples=1000)
    assert manifest['samples'] == 1000


def test_recorded_fsk_is_decoded_from_the_saved_file_and_reported(tmp_path):
    iq, payload = fsk(offset_hz=250, repeats=2)
    folder, manifest = make_recording(tmp_path, iq)
    rows = iq_session.recordings(tmp_path)
    assert [r['id'] for r in rows] == [folder.name] and rows[0]['decoded'] is None
    result = iq_session.decode_recording(tmp_path, folder.name, {})
    assert result['recording_intact'] and result['packet_count'] >= 1
    assert result['packets'][0]['frame_hex'] == payload.hex() and result['packets'][0]['crc_valid']
    report = (folder / 'iq-report.html').read_text(encoding='utf-8')
    assert 'N0CALL-0' in report and manifest['sha256'] in report
    assert iq_session.recordings(tmp_path)[0]['decoded']['packet_count'] == result['packet_count']


def test_windowed_decode_finds_frames_across_window_boundaries(tmp_path):
    iq, payload = fsk(repeats=3)
    folder, manifest = make_recording(tmp_path, iq)
    path = folder / 'iq.cf32'
    whole = decode_file(path, manifest['sample_rate_hz'], baud=BAUD, modulation='fsk')
    split = decode_file(path, manifest['sample_rate_hz'], window=20000, overlap_s=1.0, baud=BAUD, modulation='fsk')
    assert split['windows'] > whole['windows'] == 1
    assert {p['frame_hex'] for p in split['packets']} == {payload.hex()}
    assert split['packet_count'] >= whole['packet_count']
    times = [p['time_from_start_s'] for p in split['packets']]
    assert all(b - a > 0.2 for a, b in zip(times, times[1:]))  # overlap duplicates removed, real repeats kept


def test_tampered_recording_is_flagged_and_bad_ids_rejected(tmp_path):
    iq, _ = fsk()
    folder, _ = make_recording(tmp_path, iq)
    with open(folder / 'iq.cf32', 'r+b') as handle:
        handle.seek(64)
        handle.write(b'\x00' * 16)
    assert iq_session.decode_recording(tmp_path, folder.name, {})['recording_intact'] is False
    for bad in ('../etc', 'expert-', 'expert-a/b', 'scan-1', None, 5):
        with pytest.raises(ValueError):
            iq_session.locate(tmp_path, bad)
    with pytest.raises(ValueError):
        iq_session.decode_recording(tmp_path, folder.name, {'path': '/etc/passwd'})


def test_parameters_are_bounded():
    parser = iq_cli.setup_argument_parser()
    base = ['--device', 'driver=uhd', '--freq', '435e6', '-o', 'x']
    assert iq_cli.validate(parser.parse_args(base + ['--decimate', '5', '--baud', '1200'])) == 50000
    for extra in (['--duration', '601'], ['--freq', '10'], ['--decimate', '100'], ['--baud', '100000'],
                  ['--rate', '250000', '--offset-hz', '120000'], ['--decimate', '1', '--duration', '300']):
        with pytest.raises(ValueError):
            iq_cli.validate(parser.parse_args(base + extra))


def test_plan_builds_a_queueable_expert_payload_and_rejects_bad_input():
    from soapypower.gui_jobs import plan as job_plan

    p = iq_session.plan(dict(freq_hz=437.5e6, baud=9600, seconds=30, norad=25544, label='ISS'))
    assert p['command'] == 'iq' and p['values']['decimate'] == 2 and p['output_rate_hz'] == 125000
    spec = job_plan({k: p[k] for k in ('command', 'values', 'runtime', 'seconds', 'anti_spur')}, '/tmp/sessions')
    assert spec['hardware'] and spec['module'] == 'soapypower.iq_cli' and spec['argv'][-2] == '--output'
    for bad in (dict(freq_hz=437.5e6), dict(freq_hz=1, seconds=30), dict(freq_hz=437.5e6, seconds=900),
                dict(freq_hz=437.5e6, seconds=30, modulation='afsk'), dict(freq_hz=437.5e6, seconds=30, extra=1),
                dict(freq_hz=True, seconds=30), dict(freq_hz=437.5e6, seconds=30, gain_db=99)):
        with pytest.raises(ValueError):
            iq_session.plan(bad)


from test_gui_horizon import get, post, server  # noqa: E402,F401  (HTTP fixture)


def test_console_routes_list_plan_and_decode_recordings(server):  # noqa: F811
    control, url = server
    assert json.loads(get(url + '/api/iq/recordings').read())['recordings'] == []
    iq, payload = fsk()
    folder = control.sessions / 'expert-20261220-130000-abc'
    meta = dict(center_hz=435e6, receiver_rate_hz=RATE, gain_db=30, baud=BAUD, modulation='fsk', norad=25544)
    manifest = iq_cli.record(blocks(iq), folder, meta, iq_cli.Decimator(5, 0, RATE))
    (folder / 'result.json').write_text(json.dumps(manifest))
    rows = json.loads(get(url + '/api/iq/recordings').read())['recordings']
    assert rows[0]['id'] == folder.name and rows[0]['norad'] == 25544 and rows[0]['decoded'] is None
    plan = json.loads(post(control, url, '/api/iq/plan', dict(freq_hz=437.5e6, baud=9600, seconds=20)).read())
    assert plan['command'] == 'iq' and plan['values']['freq'] == 437.5e6
    decoded = json.loads(post(control, url, '/api/iq/decode', dict(id=folder.name)).read())
    assert decoded['packet_count'] >= 1 and decoded['recording_intact']
    page = get(url + '/artifacts/' + folder.name + '/iq-report.html')
    assert 'N0CALL-0' in page.read().decode() and 'sandbox' in page.headers['Content-Security-Policy']
    import urllib.error

    for path, body in (('/api/iq/decode', dict(id='../x')), ('/api/iq/decode', dict(id=folder.name, path='/etc/passwd')),
                       ('/api/iq/plan', dict(freq_hz=1, seconds=1))):
        with pytest.raises(urllib.error.HTTPError) as error:
            post(control, url, path, body)
        assert error.value.code == 400
