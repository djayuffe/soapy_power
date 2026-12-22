"""Offline satellite research dossiers and bounded, capture-time Doppler tests.

Catalog statements are evidence claims, never decoded receiver identities.
"""
import argparse
import datetime as dt
import hashlib
import json
import math
import re
from pathlib import Path

LIMIT = 64 * 1024 * 1024
C = 299792458.0

from soapypower.traceback_sources import register  # noqa: E402


def read(path, default=None):
    path = Path(path)
    if not path.is_file():
        return default
    if path.stat().st_size > LIMIT:
        raise ValueError('reference file exceeds 64 MiB')
    return json.loads(path.read_text(encoding='utf-8'))


def cospar(line):
    value = line[9:17].strip()
    if not re.fullmatch(r'\d{5}[A-Z]{1,3}', value):
        return None
    year = int(value[:2])
    return f'{1900 + year if year >= 57 else 2000 + year}-{value[2:]}'


def valid_elements(l1, l2, norad):
    # Checksums and Alpha-5 NORAD parsing without loading orbital propagation libraries.
    alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ'
    def number(value):
        if value.strip().isdigit():
            return int(value)
        return (10+alphabet.index(value[0]))*10000+int(value[1:])
    try:
        return (isinstance(l1, str) and isinstance(l2, str) and len(l1) >= 69 and len(l2) >= 69
                and l1.startswith('1 ') and l2.startswith('2 ')
                and number(l1[2:7]) == number(l2[2:7]) == norad
                and all(line[68].isdigit() and sum(int(x) if x.isdigit() else int(x == '-') for x in line[:68]) % 10 == int(line[68]) for line in (l1, l2)))
    except (ValueError, IndexError, TypeError):
        return False


class Archive:
    """Load once per report/request; retain alternate epochs rather than overwriting."""
    def __init__(self, reference):
        self.root = Path(reference).resolve()
        self.sources, self.elements = [], {}
        self.source_files={}
        roots={name:(self.root/name).resolve() for name in ('satdb','catalog','gcat')}
        self.satellites, self.transmitters, self.claims, self.gcat = [], [], [], []
        for name, target in [('satdb/satellites.json', 'satellites'),
                             ('satdb/transmitters.json', 'transmitters'),
                             ('satellite-claims.json', 'claims'), ('gcat/objects.json', 'gcat'),
                             ('satdb/tle.json', None), ('catalog/catalog.json', None), ('satdb/catalog.json', None)]:
            parts=Path(name).parts
            path=roots[parts[0]].joinpath(*parts[1:]) if parts[0] in roots else self.root/name
            if not path.resolve().is_relative_to(self.root):
                raise ValueError('reference path escaped its archive')
            if not path.is_file():continue
            with path.open('rb') as stream:raw=stream.read(LIMIT+1)
            if len(raw)>LIMIT:raise ValueError('reference file exceeds 64 MiB')
            data=json.loads(raw)
            if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
                raise ValueError(f'{name} must contain a JSON array')
            if not (path.parent / 'meta.json').resolve().is_relative_to(self.root):
                raise ValueError('reference metadata escaped its archive')
            self.source_files[name]=path
            meta=path.parent/'meta.json'
            if meta.is_file():self.source_files[str(Path(name).parent/'meta.json')]=meta
            self.sources.append(dict(file=name, sha256=hashlib.sha256(raw).hexdigest(),
                                     snapshot=read(path.parent / 'meta.json', {})))
            if target:
                setattr(self, target, data)
            else:
                for item in data:
                    try:
                        n = int(item['norad'])
                        l1, l2 = item['l1'], item['l2']
                        if not valid_elements(l1, l2, n):
                            continue
                    except (KeyError, TypeError, ValueError):
                        continue
                    self.elements.setdefault(n, []).append(dict(item, source=name, cospar=cospar(l1)))

    def resolve(self, query):
        text = str(query).strip().upper()
        if re.fullmatch(r'[1-9]\d{0,8}', text):
            n = int(text)
            if n in self.elements or any(s.get('norad_cat_id') == n for s in self.satellites) or any(str(r.get('Satcat', '')).lstrip('0') == str(n) for r in self.gcat):
                return n
        elif re.fullmatch(r'\d{4}-\d{3}[A-Z]{1,3}', text):
            matches = {n for n, rows in self.elements.items() if any(t['cospar'] == text for t in rows)}
            matches.update(int(r['Satcat']) for r in self.gcat if str(r.get('Satcat', '')).isdigit() and r.get('Piece') == text)
            if len(matches) == 1:
                return next(iter(matches))
        raise ValueError('No unique cached object; enter a NORAD number or COSPAR ID')

    def pieces(self, norad):
        result = {r['cospar'] for r in self.elements.get(norad, []) if r['cospar']}
        result.update(r['Piece'] for r in self.gcat if str(r.get('Satcat', '')).lstrip('0') == str(norad) and re.fullmatch(r'\d{4}-\d{3}[A-Z]{1,3}', str(r.get('Piece', ''))))
        return result

    def cohort(self, norad):
        groups = {piece[:8] for piece in self.pieces(norad)}
        result = {n for n, rows in self.elements.items() if n == norad or any(r['cospar'] and r['cospar'][:8] in groups for r in rows)}
        result.update(int(r['Satcat']) for r in self.gcat if str(r.get('Satcat', '')).isdigit() and str(r.get('Piece', ''))[:8] in groups)
        return sorted(result)

    def dossier(self, query):
        n = self.resolve(query)
        rows = self.elements.get(n, [])
        sat = next((s for s in self.satellites if s.get('norad_cat_id') == n), {})
        frequencies = [dict(row, evidence_status='catalog report; reception not independently verified')
                       for row in self.transmitters if row.get('norad_cat_id') == n]
        claims = [dict(row, evidence_status='imported assertion; independent verification required')
                  for row in self.claims if row.get('norad') == n]
        cohort = []
        for member in self.cohort(n):
            elements = self.elements.get(member, [])
            s = next((s for s in self.satellites if s.get('norad_cat_id') == member), {})
            cohort.append(dict(norad=member, cospar=next(iter(sorted(self.pieces(member))), None), name=s.get('name') or (elements[0].get('name') if elements else None),
                               status=s.get('status'), type=s.get('object_type', 'not established by these sources'),
                               element_sets=elements))
        return dict(schema='satellite-traceback-v1', generated_utc=dt.datetime.now(dt.timezone.utc).isoformat(),
                    norad=n, cospar=next(iter(sorted(self.pieces(n))), None),
                    catalog={k: (None if v in ('None', '') else v) for k, v in sat.items()}, identity_status='catalog label; physical identity not independently established',
                    elements=rows, launch_cohort=cohort, transmitters=frequencies, claims=claims,
                    gcat_records=[dict(r, traceback_association=('direct source SATCAT field' if str(r.get('Satcat', '')).strip().lstrip('0') == str(n) else 'COSPAR piece association only; source SATCAT unresolved or different; provisional')) for r in self.gcat if str(r.get('Satcat', '')).strip().lstrip('0') == str(n) or r.get('Piece') in {t['cospar'] for t in rows if t['cospar']}],
                    gcat_launch_cohort=[r for r in self.gcat if str(r.get('Piece', '')).strip()[:8] in {piece[:8] for piece in self.pieces(n)}],
                    sources=self.sources, source_register=register(self.sources), tracking_resources={
                        'SatNOGS': f'https://db.satnogs.org/api/satellites/?norad_cat_id={n}',
                        'CelesTrak elements': f'https://celestrak.org/NORAD/elements/gp.php?CATNR={n}&FORMAT=JSON-PRETTY',
                        'GCAT': 'https://planet4589.org/space/gcat/'},
                    limitations=['Launch cohort reflects cached coverage and may be incomplete.',
                                 'Catalog status and transmitter flags are source assertions, not measured reception.',
                                 'Orbit alone does not establish mission, operator, polarization or encryption.',
                                 'Capture-time elements, observer position and a resolved RF trace are required for Doppler testing.'])


def orbit(row, frequency_hz):
    """SGP4 mean-element estimates; no mission inference or local-pass claim."""
    from sgp4.api import Satrec
    sat = Satrec.twoline2rv(row['l1'], row['l2'])
    radius, a = sat.radiusearthkm, sat.a * sat.radiusearthkm
    h = a - radius
    if h <= 0 or not 0 < frequency_hz < 1e12:
        raise ValueError('invalid orbit or RF reference')
    horizon = math.sqrt(a*a-radius*radius)
    speed = math.sqrt(sat.mu / a)
    fspl = lambda km: 20*math.log10(4*math.pi*km*1000*frequency_hz/C)
    return dict(epoch_utc=dt.datetime.fromtimestamp((sat.jdsatepoch+sat.jdsatepochF-2440587.5)*86400, dt.timezone.utc).isoformat(),
                perigee_km=sat.altp*radius, apogee_km=sat.alta*radius,
                inclination_deg=math.degrees(sat.inclo), raan_deg=math.degrees(sat.nodeo), eccentricity=sat.ecco,
                period_min=2*math.pi/sat.no_kozai, mean_altitude_km=h,
                circular_speed_km_s=speed, frequency_hz=frequency_hz,
                circular_horizon_slant_km=horizon, overhead_fspl_db=fspl(h), horizon_fspl_db=fspl(horizon),
                orbital_speed_doppler_scale_hz=frequency_hz*speed*1000/C,
                stationary_earth_zenith_duration_s=2*math.acos(radius/a)/sat.no_kozai*60,
                assumptions='Mean-element geometry; spherical Earth, circular speed and stationary-Earth ideal zenith duration. Doppler scale is not a local pass bound; antenna, propagation and receiver effects excluded.')


def validate_trace(trace):
    if not isinstance(trace,list) or not 8<=len(trace)<=20000:
        raise ValueError('Trace needs 8–20000 [UTC Unix seconds, Hz] samples')
    previous=None
    for point in trace:
        if not isinstance(point,list) or len(point)!=2 or any(isinstance(v,bool) or not isinstance(v,(float,int)) or not math.isfinite(v) for v in point):
            raise ValueError('Trace samples must contain two finite numbers: UTC Unix seconds and Hz')
        if point[1]<=0 or previous is not None and point[0]<=previous:
            raise ValueError('Trace must have positive RF and strictly increasing UTC timestamps')
        previous=point[0]
    if not 30<=trace[-1][0]-trace[0][0]<=7200:
        raise ValueError('Trace must span 30–7200 seconds')


def rank(candidates, queried):
    """Descriptive ranking of the sorted candidates: ranks, RMS ratios to the best fit and how separable the top two are."""
    eligible = [c for c in candidates if c.get('eligible')]
    best = eligible[0]['rms_hz'] if eligible else None
    for i, c in enumerate(eligible, 1):
        c['rank'] = i
        # a perfect best fit (zero RMS) has no finite ratio; None keeps the JSON finite
        c['rms_ratio_to_best'] = c['rms_hz'] / best if best else (1.0 if c['rms_hz'] == best else None)
        c['delta_rms_hz'] = c['rms_hz'] - best
    reasons = {}
    for c in candidates:
        if not c.get('eligible'):
            reasons[c.get('reason', 'ineligible')] = reasons.get(c.get('reason', 'ineligible'), 0) + 1
    out = dict(eligible=len(eligible), rejected=len(candidates) - len(eligible), rejection_reasons=reasons,
               best_norad=eligible[0]['norad'] if eligible else None, queried_norad=queried,
               queried_rank=next((c['rank'] for c in eligible if c['norad'] == queried), None))
    if len(eligible) > 1:
        ratio = eligible[1]['rms_ratio_to_best']
        out.update(runner_up_norad=eligible[1]['norad'], runner_up_ratio=ratio,
                   separation='clearly lower RMS' if ratio is None or ratio >= 2 else 'modestly lower RMS' if ratio >= 1.25 else 'not separable from the runner-up')
    elif len(eligible) == 1:
        out['separation'] = 'only one eligible orbit'
    else:
        out['separation'] = 'no eligible orbit'
    out['note'] = 'Ranking describes fit quality only; similar co-launch orbits can be indistinguishable.'
    return out


def compare(archive, query, trace, qth, sd, max_age_days=7, cancelled=None):
    """Fixed physical model, one fitted carrier; no clock shift or free frequency drift."""
    import numpy as np
    # Accept arrays for existing Python callers, but enforce the same typed shape as the GUI.
    if isinstance(trace,np.ndarray):trace=trace.tolist()
    validate_trace(trace)
    if isinstance(max_age_days,bool) or not isinstance(max_age_days,(float,int)) or not math.isfinite(max_age_days) or not 0<max_age_days<=30:
        raise ValueError('Element-age limit must be greater than zero and at most 30 days')
    sd.validate_qth(qth)
    points=np.asarray(trace,dtype=float)
    t,f=points.T
    from soapypower import trace_analysis as ta
    candidates = []
    factors = {}
    sigma = ta.point_scatter(t, f)
    names = {s.get('norad_cat_id'): s.get('name') for s in archive.satellites}
    cohort = archive.cohort(archive.resolve(query))
    if len(cohort)*len(points)>250000:
        raise ValueError('Comparison exceeds 250000 sample-object budget; select a shorter trace')
    if len(cohort) > 256:
        raise ValueError('launch cohort exceeds comparison limit of 256 objects')
    for n in cohort:
        if cancelled is not None and cancelled():
            raise InterruptedError('Traceback comparison cancelled')
        options = [(sd.tle_eligibility(r['l1'], r['l2'], float(t[0]), float(t[-1]), float(max_age_days)), r) for r in archive.elements.get(n, [])]
        eligible = [(e, r) for e, r in options if e['eligible']]
        if not eligible:
            candidates.append(dict(norad=n, eligible=False, reason='no capture-time eligible elements', element_checks=[e for e, r in options]))
            continue
        check, row = min(eligible, key=lambda x: abs(x[0]['tle_age_days_at_scan_midpoint']))
        el, az, rng, rr = sd.topo(row['l1'], row['l2'], t, qth)
        valid = np.isfinite(el) & np.isfinite(rr) & np.isfinite(az) & np.isfinite(rng)
        visible = valid & (el >= sd.mask_deg(qth, az))
        if not valid.all() or not visible.all():
            candidates.append(dict(norad=n, eligible=False, reason='propagation error or trace below observer horizon mask', visible_points=int(visible.sum()), element_check=check))
            continue
        factor = 1-rr/C
        carrier = float(np.dot(factor, f)/np.dot(factor, factor))
        model = carrier*factor
        residual = f-model
        rms = float(np.sqrt(np.mean(residual**2)))
        constant_rms = float(np.std(f))
        factors[n] = factor
        candidates.append(dict(norad=n, name=names.get(n) or row.get('name'), eligible=True, element_check=check, elements=row,
                               fitted_carrier_hz=carrier, rms_hz=rms, constant_carrier_rms_hz=constant_rms,
                               improvement_over_constant_hz=constant_rms-rms,
                               rms_over_scatter=rms/sigma if sigma else None, carrier_sigma_hz=max(rms, sigma or 0.0)/math.sqrt(len(f)),
                               catalogue_carrier=ta.catalogue_carrier(archive.transmitters, n, carrier),
                               points=dict(t=t.tolist(), measured_hz=f.tolist(), predicted_hz=model.tolist(), residual_hz=residual.tolist(),
                                           elevation_deg=el.tolist(), azimuth_deg=az.tolist(), range_km=(rng/1000).tolist())))
    candidates.sort(key=lambda q: (not q['eligible'], q.get('rms_hz', math.inf)))
    ranking = rank(candidates, archive.resolve(query))
    leaders = [c for c in candidates if c['eligible']][:8]
    for c in leaders:
        if cancelled is not None and cancelled():
            raise InterruptedError('Traceback comparison cancelled')
        c['timing'] = ta.timing(sd.topo, c['elements']['l1'], c['elements']['l2'], t, f, qth, sigma)
    share = ta.first_place_share([factors[c['norad']] for c in leaders], f)
    for c, value in zip(leaders, share or []):
        c['first_place_share'] = value
    measurement = dict(point_scatter_hz=sigma, samples=len(f), span_s=float(t[-1]-t[0]), start_unix=float(t[0]), end_unix=float(t[-1]),
                       frequency_span_hz=float(np.ptp(f)), median_hz=float(np.median(f)))
    result = dict(candidates=candidates, ranking=ranking, observed_trace=dict(point_columns=['unix_s','observed_hz'],points=points.tolist()), trace_sha256=hashlib.sha256(points.astype('<f8').tobytes()).hexdigest(), observer=dict(reference='Private capture-time WGS84 qth.json; coordinates withheld',min_elevation_deg=qth.get('min_elevation_deg',0)),
                max_age_days=max_age_days, largest_sampling_gap_s=float(np.max(np.diff(t))),
                interpretation='Descriptive RMS ranking, not identity probabilities. One fitted carrier, no free drift or time shift. Gaps are not interpolated. Similar co-launch orbits may be indistinguishable; oscillator errors, spur controls and independent passes require separate evidence.',
                measurement=measurement)
    result['conclusion'] = ta.conclusion(result)
    return result


def export(dossier, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    data = json.dumps(dossier, ensure_ascii=False, indent=2, allow_nan=False)
    (output/'traceback.json').write_text(data, encoding='utf-8')
    from soapypower import traceback_report
    if dossier.get('doppler_comparison'):
        traceback_report.figure(dossier['doppler_comparison'], output)
    printable=dict(dossier)
    comparison=dossier.get('doppler_comparison')
    if comparison:
        import csv
        with (output/'observed-trace.csv').open('w',newline='',encoding='utf-8') as stream:
            writer=csv.writer(stream);writer.writerow(['unix_s','observed_hz']);writer.writerows(comparison.get('observed_trace',{}).get('points',[]))
        with (output/'doppler-comparison.csv').open('w',newline='',encoding='utf-8') as stream:
            writer=csv.writer(stream);writer.writerow(['norad','unix_s','measured_hz','predicted_hz','residual_hz','azimuth_deg','elevation_deg','range_km'])
            for candidate in comparison['candidates']:
                points=candidate.get('points')
                if points:
                    for row in zip(*(points[k] for k in ('t','measured_hz','predicted_hz','residual_hz','azimuth_deg','elevation_deg','range_km'))):writer.writerow([candidate['norad'],*row])
        printable['doppler_comparison']=dict(comparison,candidates=[{k:v for k,v in c.items() if k!='points'} for c in comparison['candidates']],observed_trace=dict(point_columns=['unix_s','observed_hz'],sample_count=len(comparison.get('observed_trace',{}).get('points',[]))),sample_records='All observations remain in traceback.json and observed-trace.csv, including when every orbit is rejected; eligible per-orbit samples are in doppler-comparison.csv')
    from soapypower.satellite_model import svg as model_svg
    model='<div>'+model_svg(int(dossier['norad']),str(dossier.get('name') or ''),width=160,height=120)+'</div>' if str(dossier.get('norad','')).isdigit() else ''
    (output/'index.html').write_text(traceback_report.page(dossier, model, printable), encoding='utf-8')


def import_gcat(reference, query, input_path=None, cancelled=None):
    """Explicit primary-source refresh; HTTP requests never run from a GUI GET."""
    import csv
    import io
    import os
    import tempfile
    import urllib.request
    url = 'https://planet4589.org/space/gcat/tsv/cat/satcat.tsv'
    if cancelled is not None and cancelled():raise InterruptedError('GCAT refresh cancelled')
    archive = Archive(reference)
    n = archive.resolve(query)
    groups = {r['cospar'][:8] for r in archive.elements.get(n, []) if r['cospar']}
    if input_path:
        path = Path(input_path)
        if path.stat().st_size > LIMIT:
            raise ValueError('GCAT input exceeds 64 MiB')
        raw = path.read_bytes()
    else:
        with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent':'soapy_power satellite traceback'}), timeout=30) as response:
            raw = response.read(LIMIT+1)
        if len(raw) > LIMIT:
            raise ValueError('GCAT response exceeds 64 MiB')
    lines = raw.decode('utf-8-sig').splitlines()
    header = next((i for i, line in enumerate(lines) if line.startswith('#JCAT\t') or line.startswith('JCAT\t')), None)
    if header is None:
        raise ValueError('GCAT TSV header missing')
    lines[header] = lines[header].lstrip('#')
    rows = []
    for row in csv.DictReader(io.StringIO('\n'.join(lines[header:])), delimiter='\t'):
        row = {k.strip(): v.strip() if isinstance(v, str) else v for k, v in row.items() if k}
        if str(row.get('Satcat','')).lstrip('0') == str(n) or str(row.get('Piece') or '')[:8] in groups:
            rows.append(row)
    if not rows:
        raise ValueError('No GCAT matches; previous imported snapshot preserved')
    root = Path(reference).resolve()
    folder = root/'gcat'
    if not folder.resolve().is_relative_to(root):
        raise ValueError('GCAT output escaped reference archive')
    folder.mkdir(parents=True, exist_ok=True)
    provenance = dict(source_url=url, fetched_utc=dt.datetime.now(dt.timezone.utc).isoformat(),
                      acquisition='local TSV import' if input_path else 'official HTTPS fetch',
                      full_tsv_sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw),
                      attribution='Data from GCAT (J. McDowell, planet4589.org/space/gcat), CC-BY-4.0',
                      selection='Exact NORAD and cached COSPAR launch cohort; retain all raw columns and uncertainty markers')
    # Provenance travels in the same atomic JSON generation as the selected rows.
    if cancelled is not None and cancelled():raise InterruptedError('GCAT refresh cancelled before publication')
    from soapypower.gui_service import file_lock
    with file_lock(folder/'.objects.lock'):
        previous = read(folder/'objects.json', [])
        ids = {row.get('JCAT') for row in rows}
        merged = [r for r in previous if r.get('JCAT') not in ids]
        merged.extend(dict(row, traceback_source=provenance) for row in rows)
        fd, temporary = tempfile.mkstemp(dir=folder, prefix='.objects-')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump(merged, stream, ensure_ascii=False, allow_nan=False)
            os.replace(temporary, folder/'objects.json')
        finally:
            Path(temporary).unlink(missing_ok=True)
    return provenance


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('object', help='NORAD number or COSPAR ID')
    parser.add_argument('--reference', type=Path, default=Path('sessions'))
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--frequency-hz', type=float, default=401500000)
    parser.add_argument('--trace', type=Path, help='JSON array of [UTC Unix seconds, Hz]')
    parser.add_argument('--qth', type=Path)
    parser.add_argument('--max-age-days', type=float, default=7)
    parser.add_argument('--refresh-gcat', action='store_true', help='Explicitly fetch GCAT official TSV and preserve sourced cohort rows')
    parser.add_argument('--gcat-tsv', type=Path, help='Import a previously downloaded GCAT TSV instead of networking')
    args = parser.parse_args()
    if args.refresh_gcat and args.gcat_tsv:
        parser.error('choose --refresh-gcat or --gcat-tsv')
    if args.refresh_gcat or args.gcat_tsv:
        import_gcat(args.reference, args.object, args.gcat_tsv)
    from soapypower.satellites import backend
    sd = backend(Path(__file__).resolve().parents[1])
    archive = Archive(args.reference)
    dossier = archive.dossier(args.object)
    dossier['orbital_estimates'] = [dict(source=r['source'], **orbit(r, args.frequency_hz)) for r in dossier['elements'] if sd.valid_tle(r['l1'], r['l2'])]
    if args.trace:
        if not args.qth:
            parser.error('--trace requires --qth')
        dossier['doppler_comparison'] = compare(archive, args.object, read(args.trace), read(args.qth), sd, args.max_age_days)
    export(dossier, args.out)


if __name__ == '__main__':
    main()
