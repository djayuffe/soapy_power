"""Saved raw-IQ recordings (``expert-*`` job folders): listing, offline packet decode and a self-contained report."""

import hashlib
import html
import json
import os
import re
import sys
from pathlib import Path

from soapypower.iq_cli import CF32_NAME, SCHEMA

IDENT = re.compile(r'^expert-[A-Za-z0-9_-]{1,120}$')
DECODE_OPTIONS = {'baud', 'modulation', 'offset_hz', 'drift_hz_s', 'line_code', 'g3ruh'}
MANIFEST_LIMIT = 1 << 20


def read_manifest(folder):
    path = Path(folder) / 'result.json'
    if not path.is_file() or path.is_symlink() or path.stat().st_size > MANIFEST_LIMIT:
        return None
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) and value.get('schema') == SCHEMA else None


def read_decode(folder):
    path = Path(folder) / 'decode.json'
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 4 * MANIFEST_LIMIT:
        return None
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def summary(folder, manifest):
    decoded = read_decode(folder)
    keys = (
        'started_utc',
        'center_hz',
        'sample_rate_hz',
        'duration_s',
        'samples',
        'bytes',
        'baud',
        'modulation',
        'norad',
        'transmitter_id',
        'label',
        'gain_db',
        'clipped_input_samples',
        'overflow_events',
        'sha256',
    )
    out = dict({k: manifest.get(k) for k in keys}, id=Path(folder).name)
    out['decoded'] = None if decoded is None else dict(
        packet_count=decoded.get('packet_count'),
        crc_failed_candidates=decoded.get('crc_failed_candidates'),
        decoded_utc=decoded.get('decoded_utc'),
    )
    out['report'] = (Path(folder) / 'iq-report.html').is_file()
    return out


def recordings(sessions, limit=200):
    rows = []
    for folder in sorted(Path(sessions).glob('expert-*'), reverse=True):
        if not folder.is_dir() or folder.is_symlink():
            continue
        manifest = read_manifest(folder)
        if manifest and (folder / CF32_NAME).is_file():
            rows.append(summary(folder, manifest))
        if len(rows) >= limit:
            break
    return rows


def locate(sessions, ident):
    if not isinstance(ident, str) or not IDENT.match(ident):
        raise ValueError('Invalid recording id')
    folder = Path(sessions) / ident
    manifest = read_manifest(folder) if folder.is_dir() and not folder.is_symlink() else None
    path = folder / CF32_NAME
    if manifest is None or not path.is_file() or path.is_symlink():
        raise ValueError('Recording not found')
    return folder, manifest, path


def verify(path, manifest):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest() == manifest.get('sha256') and path.stat().st_size == manifest.get('bytes')


def decode_recording(sessions, ident, options=None, utc=None):
    """Decode one recording, write decode.json and iq-report.html, return the decode document."""
    import datetime

    from soapypower.packet_radio import decode_file

    folder, manifest, path = locate(sessions, ident)
    options = dict(options or {})
    if set(options) - DECODE_OPTIONS:
        raise ValueError('Unknown decoder options')
    options.setdefault('baud', manifest.get('baud') or 9600)
    options.setdefault('modulation', manifest.get('modulation') or 'fsk')
    intact = verify(path, manifest)
    result = decode_file(path, manifest['sample_rate_hz'], **options)
    result.update(
        recording=ident,
        recording_sha256=manifest.get('sha256'),
        recording_intact=intact,
        decoded_utc=utc or datetime.datetime.now(datetime.timezone.utc).isoformat(),
        options={k: options[k] for k in sorted(options)},
    )
    temp = folder / '.decode.json.tmp'
    temp.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    os.replace(temp, folder / 'decode.json')
    model = ''
    if isinstance(manifest.get('norad'), int):
        from soapypower.satellite_model import svg

        model = svg(manifest['norad'], manifest.get('label') or '', width=160, height=120)
    page = report_html(ident, manifest, result, model)
    temp = folder / '.iq-report.html.tmp'
    temp.write_text(page, encoding='utf-8')
    os.replace(temp, folder / 'iq-report.html')
    return result


def e(value):
    return html.escape('' if value is None else str(value), quote=True)


def report_html(ident, manifest, result, model_svg=''):
    """A self-contained report; ``model_svg`` is the shared spacecraft render (see satellite_model.render_svg)."""
    rows = ''.join(
        '<tr><td>%s</td><td>%s</td><td>%s</td><td><code>%s</code></td><td>%s</td></tr>'
        % (
            e('%.2f' % p['time_from_start_s']),
            e(p.get('source')),
            e(p.get('destination')),
            e(p.get('frame_hex', '')[:96]),
            e((p.get('information_text') or '')[:120]),
        )
        for p in result.get('packets', [])
    ) or '<tr><td colspan="5">No CRC-valid AX.25 frame in this recording.</td></tr>'
    facts = [
        ('Recording', ident),
        ('Started (UTC)', manifest.get('started_utc')),
        ('Centre frequency', '%.6f MHz' % (manifest['center_hz'] / 1e6)),
        ('Sample rate', '%.1f kS/s' % (manifest['sample_rate_hz'] / 1e3)),
        ('Duration', '%.1f s' % manifest['duration_s']),
        ('NORAD', manifest.get('norad') or '—'),
        ('Gain', '%s dB' % manifest.get('gain_db')),
        ('Clipped input samples', manifest.get('clipped_input_samples')),
        ('Overflow events', manifest.get('overflow_events')),
        ('File SHA-256', manifest.get('sha256')),
        ('File intact when decoded', 'yes' if result.get('recording_intact') else 'NO — hash or size differs'),
        ('Decoder', '%s · %s baud' % (result.get('modulation'), result.get('baud'))),
        ('Frames (CRC valid)', result.get('packet_count')),
        ('CRC-failed candidates', result.get('crc_failed_candidates')),
    ]
    table = ''.join('<tr><th>%s</th><td>%s</td></tr>' % (e(k), e(v)) for k, v in facts)
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>IQ recording %s</title>'
        '<style>:root{color-scheme:light dark}body{font:14px system-ui,sans-serif;max-width:980px;margin:24px auto;padding:0 16px}'
        'table{border-collapse:collapse;width:100%%;margin:12px 0}th,td{border:1px solid #8884;padding:5px 8px;text-align:left;'
        'vertical-align:top}code{font-size:12px;word-break:break-all}.model{float:right;margin:0 0 12px 16px}</style></head><body>'
        '<h1>IQ recording and packet decode</h1><div class="model">%s</div><table>%s</table><h2>Decoded frames</h2>'
        '<table><tr><th>t (s)</th><th>Source</th><th>Destination</th><th>Frame (hex)</th><th>Information</th></tr>%s</table>'
        '<p>%s</p></body></html>'
    ) % (e(ident), model_svg, table, rows, e(result.get('scope', '')))


def plan(payload):
    """Expert-job payload for a bounded IQ recording; every limit is the recorder's own validation."""
    if not isinstance(payload, dict) or set(payload) - {'freq_hz', 'baud', 'modulation', 'seconds', 'norad', 'transmitter_id', 'label', 'gain_db'}:
        raise ValueError('Unknown recording fields')
    for key in ('freq_hz', 'seconds'):
        if isinstance(payload.get(key), bool) or not isinstance(payload.get(key), (int, float)):
            raise ValueError('Recording needs a frequency and a duration')
    baud = payload.get('baud', 9600)
    norad = payload.get('norad', 0)
    if isinstance(baud, bool) or not isinstance(baud, (int, float)) or type(norad) is not int:
        raise ValueError('Invalid baud or NORAD number')
    rate = 250000
    decimate = max(1, int(rate // max(50000, 10 * baud)))
    values = dict(
        device='driver=uhd,type=b200,recv_frame_size=16360,num_recv_frames=1024',
        freq=float(payload['freq_hz']),
        rate=rate,
        decimate=decimate,
        gain=float(payload.get('gain_db', 30)),
        antenna='RX2',
        duration=float(payload['seconds']),
        baud=float(baud),
        modulation=payload.get('modulation', 'fsk'),
        norad=norad,
    )
    if payload.get('transmitter_id'):
        values['transmitter_id'] = str(payload['transmitter_id'])
    if payload.get('label'):
        values['label'] = str(payload['label'])[:60]
    if values['modulation'] not in ('fsk', 'bpsk') or not 0 <= values['gain'] <= 76:
        raise ValueError('Invalid modulation or gain')
    from soapypower.iq_cli import setup_argument_parser, validate

    args = setup_argument_parser().parse_args(
        ['--device', values['device'], '--freq', repr(values['freq']), '--rate', str(rate), '--decimate', str(decimate),
         '--gain', repr(values['gain']), '--duration', repr(values['duration']), '--baud', repr(values['baud']),
         '--modulation', values['modulation'], '-o', 'result.json']
    )
    validate(args)
    return dict(
        command='iq',
        runtime='b200',
        seconds=int(values['duration']) + 90,
        anti_spur=False,
        values=values,
        output_rate_hz=rate / decimate,
        output_samples=int(values['duration'] * rate / decimate),
        scope='Receive-only raw IQ; the recorder holds the receiver for the full duration. Nothing is queued until you confirm.',
    )


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        sessions, ident = argv
        options = json.loads(sys.stdin.read() or '{}')
        if not isinstance(options, dict):
            raise ValueError('Decoder options must be an object')
        print(json.dumps(decode_recording(sessions, ident, options), allow_nan=False))
    except Exception as error:  # reported to the GUI, which maps it to HTTP 400
        print(str(error)[-1000:], file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
