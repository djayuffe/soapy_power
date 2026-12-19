"""Portable, lossless retained-evidence 3D reports; no network or browser dependency.

PSD fallback is a bounded display sample, never a moving-track inference. Report
builders call this inside their existing atomic publication transaction.
"""
import base64
import datetime
import gzip
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from soapypower.files import iter_raw_byte_lines, raw_logical_name, raw_path, raw_sha256

ASSETS = Path(__file__).parent / 'web' / 'observatory'
SOURCE = 'observatory-source.json'



def assets():
    return [Path(__file__), Path(__file__).with_name('satellite_traceback.py'), Path(__file__).with_name('antenna.py'), ASSETS / 'viewer.js', ASSETS / 'template.html']


def clean(value):
    from soapypower.doppler_evidence import json_ready
    return json_ready(value)


def public_metadata(value, exclude=()):
    """Preserve public recorded fields; numeric payloads and private model objects stay separate."""
    return {k: clean(v) for k, v in value.items() if not k.startswith('_') and k not in exclude}


def source(meta, values, output):
    """Intermediate coordinates remain absolute UTC doubles until packing."""
    Path(output, SOURCE).write_text(json.dumps(clean(dict(meta=meta, values=values)), allow_nan=False), encoding='utf-8')


def analysis_source(analysis, path, output):
    """Export native in-memory estimates before summaries discard trace samples."""
    a = analysis
    t0 = float(a['t_ref'])
    scan = dict(source=raw_logical_name(path), session=Path(path).parent.name,
                sha256=_digest(path), receiver=a.get('info', {}).get('receiver_state', {}).get('driver', 'unknown'),
                role='measurement', context=a.get('info', {}).get('receiver_state', {}), analysis_info=public_metadata(a.get('info', {})), analysis_timing=clean(a.get('timing')),  first_unix=float(np.nanmin(a['T0'])), last_unix=float(np.nanmax(a['T1'])),
                rf_start_hz=None, rf_stop_hz=None)
    tracks, values, native_track_ids = [], [], []
    for band in a['bands']:
        for q in band['tracks']:
            if q.get('points') is not None:
                native_track_ids.append(None)
            if q['kind'] not in ('doppler', 'drift', 'common-mode drift'):
                continue
            t, f = map(np.asarray, q['points'])
            levels = np.asarray(q['levels'])
            if not (len(t) == len(f) == len(levels)):
                raise ValueError('unaligned retained trace')
            ok = np.isfinite(t) & np.isfinite(f) & (f > 0) & np.isfinite(levels)
            triples = np.column_stack((t[ok] + t0, f[ok], levels[ok])).tolist()
            if not triples:
                continue
            tracks.append(dict(id='trace-' + str(len(tracks) + 1), s=0, o=len(values), n=len(triples),
                               kind=q['kind'], role='measurement', quality='descriptive retained linkage; no decoded identity',
                               ref=float(np.median(f[ok])), step=float(q['step_hz']), shift=q.get('shift_hz'),
                               rate=q.get('rate_peak_hz_s'), rms=q.get('rms_hz'), peers=q.get('common_motion_partners', 0),
                               metadata=public_metadata(q, ('points', 'levels', 'times_unix', 'frequency_hz', 'excess_db', 'context'))))
            if q.get('points') is not None:
                native_track_ids[-1] = tracks[-1]['id']
            values.extend(triples)
    native = []
    for i, q in enumerate(a.get('doppler_post', {}).get('candidates', [])):
        p = q.get('_points')
        if not p:
            continue
        n = len(p['t'])
        keys = ('t', 'f', 'f_model', 'resid_drift', 'az', 'el', 'rng', 'level')
        pts = []
        for j in range(n):
            row = [p[k][j] if k in p else None for k in keys]
            if row[6] is not None and math.isfinite(row[6]):
                row[6] = float(row[6]) / 1000.0
            pts.append(row)
        match = q.get('raw_corroboration') or {}
        index = match.get('track_index')
        linked = native_track_ids[index] if match.get('matched') and type(index) is int and 0 <= index < len(native_track_ids) else None
        candidate_metadata = public_metadata(q, ('points',))
        candidate_metadata['additional_point_attributes'] = public_metadata(p, ('t', 'f', 'f_model', 'resid_drift', 'az', 'el', 'rng', 'level'))
        native.append(dict(id='candidate-' + str(i + 1), name=q.get('name', 'Conditional candidate'),
                           norad=q.get('norad'), tier=q.get('evidence_tier', 'conditional'),
                           warning=q.get('geometry_warning'), support=bool(linked), source_sha256=scan['sha256'],
                           linked_track_id=linked, match=match if linked else {},
                           metadata=candidate_metadata, points=pts))
    if values:
        scan.update(rf_start_hz=min(v[1] for v in values), rf_stop_hz=max(v[1] for v in values))
    source(dict(tracks=tracks, scans=[scan], native=native, phase=[], spectra=[]), values, output)


def _digest(path):
    return raw_sha256(path)


def _epoch(value):
    t = datetime.datetime.fromisoformat(value.replace('Z', '+00:00'))
    return t.timestamp() if t.tzinfo is not None else float('nan')


def psd_source(paths, row_budget=512, bins=128):
    """Systematic rows/bins, no pooling, interpolation or mask reconstruction."""
    values, spectra, scans = [], [], []
    rows_per_file = max(1, row_budget // max(1, len(paths)))
    for path in paths:
        count = sum(1 for line in iter_raw_byte_lines(path) if line.endswith(b'\n'))
        stride = max(1, int(np.ceil(count / rows_per_file)))
        scan_index = len(scans)
        scan = dict(source=raw_logical_name(path), session=Path(path).parent.name, sha256=_digest(path),
                    receiver='unknown', role='measurement', first_unix=None, last_unix=None,
                    rf_start_hz=None, rf_stop_hz=None)
        for i, line in enumerate(iter_raw_byte_lines(path)):
            if not line.endswith(b'\n'):
                continue
            r = json.loads(line)
            try:
                start, stop = _epoch(r['time_start']), _epoch(r['time_stop'])
                step = float(r['step_hz'])
                first = float(r.get('first_bin_center_hz', r.get('start_hz')))
            except (KeyError, ValueError, TypeError):
                continue
            if not np.isfinite([start, stop, step, first]).all() or stop < start or step <= 0:
                continue
            scan['first_unix'] = start if scan['first_unix'] is None else min(scan['first_unix'], start)
            scan['last_unix'] = stop if scan['last_unix'] is None else max(scan['last_unix'], stop)
            if i % stride:
                continue
            power = np.asarray([np.nan if v is None else v for v in r['power']], float)
            for k in set(r.get('masked_bins', [])) | set(r.get('estimated_bins', [])):
                if type(k) is not int or not 0 <= k < len(power):
                    raise ValueError('invalid masked or estimated bin')
                power[k] = np.nan
            if not str(r.get('unit', '')).startswith('dB'):
                power = 10 * np.log10(np.where(power > 0, power, np.nan))
            finite = power[np.isfinite(power)]
            if not len(finite):
                continue
            floor = float(np.median(finite))
            chosen = np.arange(0, len(power), max(1, int(np.ceil(len(power) / bins))))
            triples = [[(start + stop) / 2, first + int(k) * step, float(power[k] - floor)]
                       for k in chosen if np.isfinite(power[k]) and first + int(k) * step > 0]
            if not triples:
                continue
            spectra.append(dict(id='spectrum-' + str(len(spectra) + 1), s=scan_index, o=len(values),
                                n=len(triples), ref=first, step=step, role='measurement', kind='spectrum',
                                quality='Systematic PSD display samples; level relative to median of finite unmasked row bins',
                                floor=floor, unit=r.get('unit', 'unknown'), record=i + 1, metadata=public_metadata(r, ('power',))))
            values.extend(triples)
            low, high = min(v[1] for v in triples), max(v[1] for v in triples)
            scan['rf_start_hz'] = low if scan['rf_start_hz'] is None else min(low, scan['rf_start_hz'])
            scan['rf_stop_hz'] = high if scan['rf_stop_hz'] is None else max(high, scan['rf_stop_hz'])
        if scan['first_unix'] is not None:
            scans.append(scan)
        elif any(q['s'] == scan_index for q in spectra):
            raise ValueError('PSD samples have no valid UTC extent')
    return dict(meta=dict(tracks=[], scans=scans, native=[], phase=[], spectra=spectra), values=values)


def attach_tracebacks(meta, reference, candidates=None):
    """Embed source-specific dossiers without replacing original fit metadata."""
    from soapypower.satellite_traceback import Archive
    archive=Archive(reference)
    registry=meta.setdefault('satellite_traceback_registry',{})
    dossiers={}
    for q in (meta.get('native',[]) if candidates is None else candidates):
        n=q.get('norad')
        if n is None:continue
        if str(n) not in dossiers:
            try:dossiers[str(n)]=archive.dossier(n)
            except ValueError:continue
        dossier=dossiers[str(n)]
        identity=dict(norad=n,sources=dossier['sources'])
        key=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
        registry[key]=dossier
        q.setdefault('metadata',{})['satellite_traceback_ref']=key
    # Backward-compatible map only for a single reference invocation.
    if candidates is None:meta['satellite_tracebacks']=dossiers


def attach_capture_tracebacks(meta,paths):
    references={}
    for path in paths:
        reference=Path(path).parent/'reference'
        if (reference/'satdb').is_dir():
            references.setdefault(reference,set()).add(_digest(path))
    if len(references)==1 and all((Path(path).parent/'reference'/'satdb').is_dir() for path in paths):
        attach_tracebacks(meta,next(iter(references)))
    elif references:
        associations={}
        for path in paths:
            reference=Path(path).parent/'reference'
            associations.setdefault(_digest(path),[]).append(reference if reference in references else None)
        for reference,hashes in references.items():
            candidates=[q for q in meta.get('native',[]) if q.get('source_sha256') in hashes and len(set(associations[q['source_sha256']]))==1]
            if candidates:attach_tracebacks(meta,reference,candidates)


def render(meta, values, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    values = np.asarray(values, dtype='<f8').reshape(-1, 3)
    if not np.isfinite(values).all() or (len(values) and np.any(values[:, 1] <= 0)):
        raise ValueError('3D source coordinates must be finite with positive RF')
    meta = clean(dict(meta))
    for key in ('tracks', 'scans', 'native', 'phase', 'spectra'):
        meta.setdefault(key, [])
    times = [s[k] for s in meta['scans'] for k in ('first_unix', 'last_unix') if s.get(k) is not None]
    frequencies = [s[k] for s in meta['scans'] for k in ('rf_start_hz', 'rf_stop_hz') if s.get(k) is not None and s[k] > 0]
    for candidate in meta['native']:
        for point in candidate.get('points', []):
            if len(point) >= 2:
                if isinstance(point[0], (int, float)) and math.isfinite(point[0]):
                    times.append(point[0])
                for frequency in point[1:3]:
                    if isinstance(frequency, (int, float)) and not isinstance(frequency, bool) and math.isfinite(frequency) and frequency > 0:
                        frequencies.append(frequency)
    if len(values):
        times += [float(values[:, 0].min()), float(values[:, 0].max())]
        frequencies += [float(values[:, 1].min()), float(values[:, 1].max())]
    if not times:
        # An empty coordinate frame carries no fabricated data or current timestamp.
        times = [0, 1]
    lo, hi = min(frequencies, default=1), max(frequencies, default=10)
    meta.update(t0=min(times), t1=max(times) if max(times) > min(times) else min(times) + 1,
                fmin=lo / 1.001 if lo == hi else lo, fmax=hi * 1.001 if lo == hi else hi,
                pointCount=len(values), tracePointCount=sum(q['n'] for q in meta['tracks']),
                spectrumPointCount=sum(q['n'] for q in meta['spectra']))
    for q in meta['tracks'] + meta['spectra']:
        if not (isinstance(q['o'], int) and isinstance(q['n'], int) and q['o'] >= 0 and q['n'] >= 0 and q['o'] + q['n'] <= len(values)):
            raise ValueError('invalid evidence offset')
        if not (0 <= q['s'] < len(meta['scans'])) or not np.isfinite(q['step']) or q['step'] <= 0:
            raise ValueError('invalid evidence source or FFT spacing')
    covered = sorted((q['o'], q['o'] + q['n']) for q in meta['tracks'] + meta['spectra'])
    cursor = 0
    for start, end in covered:
        if start != cursor:
            raise ValueError('overlapping or missing evidence offsets')
        cursor = end
    if cursor != len(values):
        raise ValueError('unreferenced evidence points')
    tracks_by_id = {q['id']: q for q in meta['tracks']}
    for q in meta['native']:
        linked = q.get('linked_track_id')
        if linked:
            track = tracks_by_id.get(linked)
            if track is None or q.get('source_sha256') != meta['scans'][track['s']].get('sha256'):
                raise ValueError('candidate link must resolve to retained evidence in the same source capture')
    meta.setdefault('contexts', [])
    meta.setdefault('native_reports', [])
    for q in meta['tracks']:
        ref = q.get('context_ref')
        if ref is not None and (type(ref) is not int or not 0 <= ref < len(meta['contexts'])):
            raise ValueError('object metadata context reference is invalid')
    meta.setdefault('telemetry', dict(fields={}))
    meta.setdefault('summary', {})
    packed_values = values.copy()
    packed_values[:, 0] -= meta['t0']
    if not np.array_equal(packed_values[:, 0] + meta['t0'], values[:, 0]):
        raise ValueError('elapsed timestamp encoding is not lossless')
    packed = gzip.compress(packed_values.tobytes(), compresslevel=6, mtime=0)
    meta['packedCoordinatesSHA256'] = hashlib.sha256(packed).hexdigest()
    meta['metadata_scope'] = 'Public recorded object fields, shared source contexts, native report descriptors and full local-IQ statistical/format ledgers are embedded. Retained RF/time/excess coordinates use the lossless payload; native point records remain in metadata. Waveform IQ arrays, private runtime model objects and unrecorded per-point telemetry are not reconstructed.'
    encoded = json.dumps(meta, separators=(',', ':'), allow_nan=False).replace('<', '\\u003c')
    document = (ASSETS / 'template.html').read_text(encoding='utf-8')
    # Replace the script last so data cannot introduce new template substitutions.
    document = document.replace('__JS__', (ASSETS / 'viewer.js').read_text(encoding='utf-8'))
    document = document.replace('__PAYLOAD__', base64.b64encode(packed).decode()).replace('__META__', encoded)
    (output / 'index.html').write_text(document, encoding='utf-8')
    manifest = dict(version=1, points=len(values), tracks=len(meta['tracks']), spectra=len(meta['spectra']),
                    captures=len(meta['scans']), native_candidates=len(meta['native']), phase_products=len(meta['phase']),
                    payload_sha256=hashlib.sha256(packed).hexdigest(), lossless_retained_time_frequency_excess_roundtrip=True,
                    encoding='gzip / little-endian float64 triples: elapsed UTC seconds, frequency Hz, local excess dB',
                    scope='Retained traces and/or bounded PSD display samples; no inferred phase or decoded identity',
                    renderer_sha256={p.name: _digest(p) for p in assets()})
    manifest['satellite_metadata_candidates'] = sum(bool(q.get('metadata')) for q in meta['native'])
    native_points = [p for q in meta['native'] for p in q.get('points', [])]
    finite = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
    manifest['doppler_observed_samples'] = sum(len(p) >= 2 and finite(p[0]) and finite(p[1]) and p[1] > 0 for p in native_points)
    manifest['doppler_model_samples'] = sum(len(p) >= 3 and finite(p[0]) and finite(p[1]) and finite(p[2]) and p[1] > 0 and p[2] > 0 for p in native_points)
    (output / 'data-manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    return manifest


def integrate_report(output, inputs=()):
    """Called before bundle hashing/publication; errors abort the transaction."""
    output = Path(output)
    sources = ([output / SOURCE] if (output / SOURCE).is_file() else
               sorted(p for p in output.glob('part-*/' + SOURCE) if p.is_file()))
    meta = dict(tracks=[], scans=[], native=[], phase=[], spectra=[])
    values = []
    paths = sorted(set(raw_path(p) for p in inputs if Path(p).name.endswith(('.jsonl', '.jsonl.gz')) and raw_path(p).is_file()))
    for path in sources:
        item = json.loads(path.read_text(encoding='utf-8'))
        m = item['meta']
        for key in ('tracks', 'spectra'):
            for q in m.get(key, []):
                q = dict(q, o=q['o'] + len(values), s=q['s'] + len(meta['scans']))
                q['id'] = path.parent.name + '-' + q['id']
                meta[key].append(q)
        for key in ('scans', 'native', 'phase'):
            for q in m.get(key, []):
                q = dict(q)
                if key == 'native':
                    q['id'] = path.parent.name + '-' + q['id']
                    if q.get('linked_track_id'):
                        q['linked_track_id'] = path.parent.name + '-' + q['linked_track_id']
                meta[key].append(q)
        values.extend(item['values'])
    if not meta['tracks'] and not meta['spectra']:
        item = psd_source(paths)
        if item['values']:
            meta['scans'] = item['meta']['scans']
            meta['spectra'] = item['meta']['spectra']
            values = item['values']
    inventory = output / 'feature-telemetry' / 'inventory.json'
    if not inventory.is_file() and paths:
        from soapypower.report_telemetry import generate
        generate(paths, inventory.parent)
    if inventory.is_file():
        meta['telemetry'] = json.loads(inventory.read_text(encoding='utf-8'))
    if meta.get('native'):
        attach_capture_tracebacks(meta,paths)
    from soapypower.antenna import attach_sessions
    antenna_files=attach_sessions(meta,paths,output)
    result = render(meta, values, output / 'observatory')
    summary_path = output / 'summary.json'
    if summary_path.is_file():
        summary = json.loads(summary_path.read_text(encoding='utf-8'))
        if antenna_files:
            summary.setdefault('report_features', {})['antenna_model'] = dict(available=True, models=antenna_files)
        summary.setdefault('report_features', {})['observatory'] = dict(
            available=True, report='observatory/index.html', manifest='observatory/data-manifest.json',
            points=result['points'], tracks=result['tracks'], sampled_psd_rows=result['spectra'])
        summary_path.write_text(json.dumps(summary, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    index = output / 'index.html'
    if index.is_file() and antenna_files:
        text = index.read_text(encoding='utf-8')
        if '<!-- antenna-model -->' not in text:
            block = '<!-- antenna-model -->' + ''.join('<p><a href="'+item['pdf']+'">QFH antenna model · PDF</a> · <a href="'+item['figure']+'">Pattern and geometry</a> · <a href="'+item['metadata']+'">Frozen antenna profile</a></p>' for item in antenna_files)
            index.write_text(text.replace('</body>', block + '</body>') if '</body>' in text else text + block, encoding='utf-8')
    if index.is_file():
        previous = index.read_text(encoding='utf-8')
    else:
        import html
        from urllib.parse import quote
        links = []
        for path in sorted(output.rglob('*')):
            relative = path.relative_to(output)
            if (path.is_file() and not any(part.startswith('.') for part in relative.parts)
                    and path.resolve().is_relative_to(output.resolve()) and path.name != SOURCE):
                name = relative.as_posix()
                links.append('<li><a href="' + quote(name, safe='/') + '">' + html.escape(name) + '</a></li>')
        previous = ('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
                    '<title>Scan report</title><h1>Scan report</h1><h2>Published reports and data</h2><ul>'
                    + ''.join(links) + '</ul>')
    begin, end = '<!-- observatory:start -->', '<!-- observatory:end -->'
    import html
    from urllib.parse import quote
    views = (
        ('relief', 'Doppler cathedral'),
        ('spectrum', 'Sampled PSD'),
        ('contrast', 'Spectral light'),
        ('band', 'Locked band / dimensions'),
        ('doppler', 'Doppler evidence'),
        ('sky', 'Predicted sky'),
        ('phase', 'IQ / phase'),
    )
    view_links = ' · '.join(
        '<a href="observatory/index.html?mode=' + quote(mode, safe='') + '">' + html.escape(label) + '</a>'
        for mode, label in views
    )
    section = begin + '<section><h2>3D radio observatory</h2><p><a href="observatory/index.html">Open interactive 3D evidence</a> · <a href="observatory/data-manifest.json">Data provenance</a></p><p><strong>All observatory views:</strong> ' + view_links + '</p><p>Recorded traces, sampled spectra, saved sky geometry and available local IQ statistics. Empty modes indicate unavailable evidence. Graphics controls include scientific and cinematic styles, camera angles, selection CSV and 8K PNG export.</p></section>' + end
    if begin in previous and end in previous:
        start, stop = previous.index(begin), previous.index(end) + len(end)
        previous = previous[:start] + section + previous[stop:]
    else:
        position = previous.rfind('</body>')
        previous = previous[:position] + section + previous[position:] if position >= 0 else previous + section
    index.write_text(previous, encoding='utf-8')
    return result


def archive_report(root, output):
    """Build the same component from an all-scan retained-evidence archive."""
    root = Path(root)
    raw = json.loads((root / 'raw-results.json').read_text(encoding='utf-8'))
    scans = raw['scans']
    source_ids = {q['sha256']: i for i, q in enumerate(scans)}
    tracks, values, contexts, context_ids = [], [], [], {}
    for q in raw['tracks']:
        context = clean(q.get('context'))
        context_key = json.dumps(context, sort_keys=True, allow_nan=False)
        if context_key not in context_ids:
            context_ids[context_key] = len(contexts)
            contexts.append(context)
        context_ref = context_ids[context_key]
        triples = np.column_stack((q['times_unix'], q['frequency_hz'], q['excess_db'])).tolist()
        tracks.append(dict(id=q['track_id'], s=source_ids[q['source_sha256']], o=len(values), n=len(triples),
                           kind=q['kind'], role=q['source_role'], quality=q['screen_quality'], ref=q['f_median_hz'],
                           step=q['step_hz'], shift=q['shift_hz'], rate=q['rate_peak_hz_s'], rms=q['rms_hz'],
                           peers=q['state_consistent_common_peers'], context_ref=context_ref,
                           metadata=public_metadata(q, ('points', 'levels', 'times_unix', 'frequency_hz', 'excess_db', 'context'))))
        values.extend(triples)
    native_path = root / 'native-catalog.json'
    native = []
    if native_path.is_file():
        for q in json.loads(native_path.read_text(encoding='utf-8'))['candidates']:
            candidate_metadata = public_metadata(q, ('points',))
            candidate_metadata['additional_point_attributes'] = [public_metadata(v, ('t', 'f', 'model', 'resid', 'az', 'el', 'range_km', 'level')) for v in q['points']]
            native.append(dict(id=q['candidate_id'], name=q['name'], norad=q['norad'], tier=q['evidence_tier'],
                               warning=q['geometry_warning'], support=q['audit_match']['matched'],
                               source_sha256=q['source_sha256'], linked_track_id=q['audit_match'].get('track_id') if q['audit_match']['matched'] else None,
                               match=q['audit_match'], metadata=candidate_metadata,
                               points=[[v.get(k) for k in ('t', 'f', 'model', 'resid', 'az', 'el', 'range_km', 'level')] for v in q['points']]))
    ledger = root / 'local-iq-ledger.json'
    phase = json.loads(ledger.read_text(encoding='utf-8')).get('npz', []) if ledger.is_file() else []
    inventory = root / 'feature-telemetry' / 'inventory.json'
    meta = dict(tracks=tracks, scans=scans, native=native, phase=phase, contexts=contexts,
                native_reports=json.loads(native_path.read_text(encoding='utf-8')).get('reports', []) if native_path.is_file() else [],
                telemetry=json.loads(inventory.read_text(encoding='utf-8')) if inventory.is_file() else dict(fields={}))
    result = render(meta, values, output)
    result['input_sha256'] = {p.name: _digest(p) for p in (root / 'raw-results.json', native_path, ledger, inventory) if p.is_file()}
    Path(output, 'data-manifest.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    return result


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', required=True, type=Path, help='Retained-evidence archive directory')
    parser.add_argument('--out', required=True, type=Path, help='Separate generated visualization directory')
    args = parser.parse_args(argv)
    if args.archive.resolve() == args.out.resolve() or args.archive.resolve().is_relative_to(args.out.resolve()):
        parser.error('output must not contain the archive input directory')
    from tools.report_bundle import bundle
    inputs = [args.archive / name for name in ('raw-results.json', 'native-catalog.json',
              'local-iq-ledger.json', 'feature-telemetry/inventory.json') if (args.archive / name).is_file()]
    with bundle(args.out, inputs + assets()) as stage:
        result = archive_report(args.archive, stage)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
