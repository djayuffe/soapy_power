"""The scan report's front page: what was received first, then the run, the parts, receiver health and files."""
import html
from pathlib import Path
import re

from soapypower.traceback_report import CSS, utc

MAX_ROWS = 60
EXTRA = """
nav{display:flex;flex-wrap:wrap;gap:4px 20px;margin:22px 0 0;padding:0 0 10px;border-bottom:1px solid var(--line);font-size:15px}nav a{text-decoration:none}nav a:hover{text-decoration:underline}
main{max-width:1240px}.facts{grid-template-columns:repeat(auto-fit,minmax(140px,1fr))}section{margin-top:44px}section h2{margin-top:0}section>img,section figure img{width:100%;border-radius:8px;border:1px solid var(--line);margin-top:12px}
.btn{display:inline-block;padding:9px 16px;margin:6px 0;border:1px solid var(--accent);border-radius:7px;font-weight:600;text-decoration:none}.hint{color:var(--sub);font-size:14px}
td small{color:var(--sub);display:block}.dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:8px;background:var(--dot)}
"""
KINDS = {'doppler': ('Doppler pass', '#2a9dc4'), 'drift': ('Drifting', '#d95926'), 'common-mode drift': ('Receiver drift', '#7a8797'), 'event': ('Intermittent', '#199e70')}


def esc(value):
    return html.escape(str(value if value is not None else ''))


def figure(value, spec, unit, scale=1):
    return '—' if value is None else format(value / scale, spec) + unit


def signals(parts):
    """Every moving track and intermittent emission of all parts, on one UTC clock."""
    out = []
    for n, part in enumerate(parts, 1):
        analysis = part.get('analysis') or {}
        zero = float(part.get('first_unix') or 0)
        for band in analysis.get('bands') or []:
            common = dict(part=n, folder=part.get('report_dir', ''), band=band.get('name', ''))
            for t in band.get('tracks') or []:
                if t.get('kind') in KINDS:
                    out.append(dict(common, kind=t['kind'], t0=zero + t['t_start_s'], t1=zero + t['t_end_s'], f_mhz=t['f_median_hz'] / 1e6, shift_hz=t.get('shift_hz'),
                                    rate=t.get('rate_peak_hz_s'), level=t.get('max_level_db'), points=t.get('n'), id=t.get('id')))
            for e in band.get('events') or []:
                if not e.get('on_track'):
                    out.append(dict(common, kind='event', t0=zero + e['t_start_s'], t1=zero + e['t_end_s'], f_mhz=e['f_mhz'], shift_hz=None, rate=None, level=e.get('peak_db'),
                                    points=e.get('sweeps'), id=e.get('id')))
    return sorted(out, key=lambda s: s['t0'])


GRADES = ('matched', 'weak', 'frequency')


def grade(confidence):
    """matched: a continuous track followed the predicted Doppler. weak: scattered hits along a prediction. frequency: only
    the frequency agrees, which many satellites share."""
    text = str(confidence or '')
    if text in ('strong', 'probable'):
        return 'matched'
    return 'frequency' if not text or text.startswith('frequency') else 'weak'


def associated(parts):
    """{grade: {norad: name}}, each satellite once, at its best grade."""
    best = {}
    for part in parts:
        for x in ((part.get('analysis') or {}).get('identification') or {}).get('ids') or []:
            if x.get('norad'):
                g = GRADES.index(grade(x.get('confidence')))
                if x['norad'] not in best or g < best[x['norad']][0]:
                    best[x['norad']] = (g, x.get('name') or str(x['norad']))
    return {name: {n: label for n, (g, label) in best.items() if g == k} for k, name in enumerate(GRADES)}


def listing(names, limit=6):
    names = list(names)
    shown = names if len(names) <= limit else names[:limit] + [f'{len(names) - limit} more']
    return shown[0] if len(shown) == 1 else ', '.join(shown[:-1]) + ' and ' + shown[-1]


def _signal_table(rows, stage):
    def pages(folder):
        return {p.stem.split('_waterfall_', 1)[1]: p.name for p in Path(stage, folder).glob('*_waterfall_*.html')}
    cache, body = {}, []
    shown = rows if len(rows) <= MAX_ROWS else sorted(sorted(rows, key=lambda s: (s['kind'] != 'doppler', GRADES.index(grade((s.get('id') or {}).get('confidence'))), -(s['points'] or 0)))[:MAX_ROWS], key=lambda s: s['t0'])
    for s in shown:
        label, color = KINDS[s['kind']]
        known = s.get('id') or {}
        links = cache.setdefault(s['folder'], pages(s['folder']))
        band = s['band'].split(' (')[0]
        page = links.get(re.sub(r'[^a-z0-9]', '_', s['band'].split('(')[0].strip().lower()).strip('_'))
        where = f'<a href="{esc(s["folder"])}/{esc(page)}">{esc(band)}</a>' if page else esc(band)
        who = '<span class=sub>not associated</span>'
        if known.get('name'):
            error = '' if known.get('rms_hz') is None else ', ' + format(known['rms_hz'], '.0f') + ' Hz RMS'
            g = grade(known.get('confidence'))
            how = {'matched': f"{known.get('confidence')} Doppler match{error}", 'weak': 'possible: scattered hits' + (', other satellites fit too' if 'ambiguous' in str(known.get('confidence')) else ''),
                   'frequency': 'possible: frequency only'}[g]
            who = f"{esc(known['name'])}{'' if g == 'matched' else ' ?'}<small>NORAD {esc(known.get('norad'))} · {esc(how)}</small>"
        body.append(f"<tr><td class=n>{utc(s['t0'], False)[-8:]}</td><td class=n>{s['t1'] - s['t0']:.0f} s</td><td><span class=dot style=\"--dot:{color}\"></span>{label}</td><td class=n>{s['f_mhz']:.4f}</td>"
                    f"<td class=n>{figure(s['shift_hz'], '+.2f', ' kHz', 1e3)}</td><td class=n>{figure(s['rate'], '+.0f', ' Hz/s')}</td>"
                    f"<td class=n>{figure(s['level'], '.1f', ' dB')}</td><td>{who}</td><td>{where}<small>part {s['part']}</small></td></tr>")
    note = '' if len(shown) == len(rows) else f'<p class=sub>{len(shown)} of {len(rows)} shown, Doppler passes and the best associations first. All of them are in the tracks and events CSV of each part.</p>'
    return ('<div class=scroll><table><thead><tr><th class=n>UTC</th><th class=n>Length</th><th>Kind</th><th class=n>MHz</th><th class=n>Shift</th><th class=n>Peak rate</th><th class=n>Peak level</th>'
            '<th>Satellite</th><th>Waterfall</th></tr></thead><tbody>' + ''.join(body) + '</tbody></table></div>' + note)


def page(report, stage, synthesis, parts_html, evidence_html):
    parts = report['parts']
    found, satellites = signals(parts), associated(parts)
    count = {k: sum(s['kind'] == k for s in found) for k in KINDS}
    start, stop = min((p['first_unix'] for p in parts), default=0), max((p['last_unix'] for p in parts), default=0)
    lines = sum(int((p.get('analysis') or {}).get('persistent_lines') or 0) for p in parts)
    bands = list(dict.fromkeys(b['name'] for p in parts for b in (p.get('analysis') or {}).get('bands') or []))
    matched, weak = satellites['matched'], satellites['weak']
    if matched:
        lead = f"{len(matched)} satellite{'s' if len(matched) != 1 else ''} matched a received signal: {listing(matched.values())}."
    elif count['doppler']:
        lead = f"{count['doppler']} signal{'s' if count['doppler'] != 1 else ''} moved like a satellite, but none matched a known one."
    else:
        lead = 'No signal that moves like a satellite was found.'
    facts = [('Satellites matched', len(matched)), ('Possible', len(weak)), ('Doppler passes', count['doppler']), ('Other drifting', count['drift']), ('Intermittent', count['event']), ('Persistent lines', lines),
             ('Scan time', f"{report['credited_scan_s'] / 60:.0f} min"), ('Records', f"{report['records']:,}")]
    sky = report.get('space_weather')
    if sky:
        facts.append(('Highest Kp', f"{sky['kp_max']:.1f}"))
    nav = [('signals', 'Signals'), ('run', 'Whole run')] + [(f'part-{n}', f'Part {n}') for n in range(1, len(parts) + 1)] + [('health', 'Receiver health'), ('files', 'Files')]
    if not synthesis:
        nav.pop(1)
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Scan report</title><style>' + CSS + EXTRA + '</style></head><body><main>'
            f"<h1>Scan report</h1><p class=sub>{utc(start)} to {utc(stop)} UTC · {esc(', '.join(bands[:6]))}</p>"
            f"<section class=finding style=\"--tone:var(--{'strong' if matched else 'moderate' if count['doppler'] else 'none'})\"><strong>{esc(lead)}</strong><p class=sub>A match means the measured Doppler follows that satellite's predicted curve. It is not a decoded identity, and levels are relative." + (f' Scattered hits along the prediction also hint at {esc(listing(weak.values()))}; those are not matches.' if weak else '') + "</p></section>"
            '<dl class=facts>' + ''.join(f'<div><dt>{k}</dt><dd>{v}</dd></div>' for k, v in facts) + '</dl>'
            '<nav aria-label="Sections">' + ''.join(f'<a href="#{i}">{t}</a>' for i, t in nav) + '</nav>'
            '<section id=signals><h2>Signals found</h2>' + (_signal_table(found, stage) if found else '<p>Nothing moved or switched on and off above the detection thresholds.</p>') + '</section>'
            + (f'<div id=run>{synthesis}</div>' if synthesis else '') + parts_html
            + '<section id=health><h2>Receiver health</h2><img loading="lazy" src="telemetry.png" alt="Receiver telemetry of every record"><details><summary>Interruptions and recovery</summary><ul>'
            + ''.join('<li>' + esc(x) + '</li>' for x in report['findings']) + '</ul></details></section>' + evidence_html
            + '<section><h2>Limits</h2><ul>' + ''.join('<li>' + esc(x) + '</li>' for x in report['limits']) + '</ul></section>'
            f"<section id=files><h2>Files</h2><p>All {report['records']:,} accepted records and {report['spectral_bins']:,} spectral bins were processed; images are display representations.</p>"
            '<p><a href="full-analysis.pdf">Full analysis PDF</a> · <a href="summary.json">Analysis JSON</a> · <a href="telemetry.csv">Telemetry per record, CSV</a> · '
            '<a href="feature-telemetry/index.html">Telemetry and feature evidence</a> · <a href="bundle-manifest.json">Input and output hashes</a></p></section></main></body></html>')
