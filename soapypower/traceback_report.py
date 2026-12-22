"""Readable traceback report: finding, figure, candidates, provenance and method, with the raw record at the end.

One self-contained folder that works offline, follows the reader's light or dark theme and prints. Private values are
never added here: the page only formats what the dossier already holds."""
import datetime as dt
import html
import json
from pathlib import Path

COLORS = {'light': ('#2a78d6', '#d95926', '#199e70'), 'dark': ('#3987e5', '#d95926', '#199e70')}
INK = {'light': dict(bg='#ffffff', fg='#17212c', sub='#5b6875', grid='#e3e8ee', line='#aab4bf', band='#17212c'),
       'dark': dict(bg='#131c26', fg='#e6eef4', sub='#9fb0c0', grid='#243140', line='#4a5b6c', band='#e6eef4')}
LEVELS = {'strong': 'Clear', 'moderate': 'Likely, with reservations', 'weak': 'Not settled', 'none': 'No test possible'}

CSS = """
:root{color-scheme:light dark;--bg:#f4f6f9;--card:#fff;--fg:#17212c;--sub:#5b6875;--line:#dde3ea;--accent:#1f5f99;--strong:#1c7a4f;--moderate:#9a6700;--weak:#a3402f;--none:#5b6875}
@media(prefers-color-scheme:dark){:root{--bg:#0d141c;--card:#131c26;--fg:#e6eef4;--sub:#9fb0c0;--line:#2a3848;--accent:#7dbbf0;--strong:#5fd39a;--moderate:#e5b84c;--weak:#f0907e;--none:#9fb0c0}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1080px;margin:0 auto;padding:40px 24px 64px}h1{font-size:30px;line-height:1.2;margin:0 0 6px;text-wrap:balance}h2{font-size:20px;margin:44px 0 12px}h3{font-size:16px;margin:24px 0 8px}
p{max-width:72ch}a{color:var(--accent)}.sub{color:var(--sub);margin:0}.head{display:flex;gap:24px;justify-content:space-between;align-items:flex-start}
.finding{background:var(--card);border:1px solid var(--line);border-left:5px solid var(--tone);border-radius:8px;padding:20px 24px;margin:28px 0 0}
.finding b.tag{color:var(--tone);font-size:14px}.finding strong{display:block;font-size:21px;line-height:1.35;margin:2px 0 10px}.finding ul{margin:0;padding-left:20px}.finding li{margin:4px 0;max-width:74ch}
.facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:1px;background:var(--line);border:1px solid var(--line);border-radius:8px;overflow:hidden;margin:20px 0 0;padding:0}
.facts div{background:var(--card);padding:12px 16px}.facts dt{color:var(--sub);font-size:13px}.facts dd{margin:2px 0 0;font-size:18px;font-weight:600;font-variant-numeric:tabular-nums}
figure{margin:20px 0 0}figure img{width:100%;height:auto;border:1px solid var(--line);border-radius:8px;display:block}figcaption{color:var(--sub);font-size:14px;margin-top:8px;max-width:80ch}
.scroll+.sub,.scroll+p{margin-top:12px}.scroll{overflow-x:auto;background:var(--card);border:1px solid var(--line);border-radius:8px}table{border-collapse:collapse;width:100%;font-size:14px;font-variant-numeric:tabular-nums}
th,td{padding:9px 12px;text-align:left;border-bottom:1px solid var(--line);vertical-align:top}tr:last-child td{border-bottom:0}th{color:var(--sub);font-weight:600;font-size:13px}td.n,th.n{text-align:right;white-space:nowrap}
tr.q td:first-child{box-shadow:inset 3px 0 var(--accent)}i.key{display:inline-block;width:14px;height:4px;border-radius:2px;margin-right:8px;vertical-align:middle}code{font-size:12.5px;overflow-wrap:anywhere}
details{border-bottom:1px solid var(--line)}summary{cursor:pointer;padding:10px 0;font-weight:600}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12.5px;margin:0 0 14px}
@media print{:root{--bg:#fff}main{padding:0;max-width:none}.raw{display:none}h2{break-after:avoid}figure,.finding,tr{break-inside:avoid}}
"""


def esc(value):
    return html.escape(str(value if value is not None else ''))


def utc(unix, seconds=True):
    return dt.datetime.fromtimestamp(unix, dt.timezone.utc).strftime('%Y-%m-%d %H:%M:%S' if seconds else '%H:%M:%S')


def num(value, digits=1, unit='', sign=False):
    if value is None:
        return '—'
    return f"{value:{'+' if sign else ''}.{digits}f}{unit}"


def figure(result, output):
    """doppler-comparison.png (light), -dark.png and .pdf: offsets, residuals against the trace's scatter, and the sky."""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import numpy as np
    from matplotlib.ticker import MaxNLocator
    shown = [c for c in result['candidates'] if c.get('eligible')][:3]
    observed = np.asarray(result.get('observed_trace', {}).get('points', []), float)
    sigma = (result.get('measurement') or {}).get('point_scatter_hz')
    for theme in ('light', 'dark'):
        ink, colors = INK[theme], COLORS[theme]
        with plt.rc_context({'font.size': 11, 'text.color': ink['fg'], 'axes.edgecolor': ink['line'], 'axes.labelcolor': ink['sub'], 'xtick.color': ink['sub'],
                             'ytick.color': ink['sub'], 'axes.facecolor': ink['bg'], 'figure.facecolor': ink['bg'], 'grid.color': ink['grid'], 'axes.titlesize': 12.5,
                             'axes.titleweight': 'bold', 'axes.titlelocation': 'left', 'axes.spines.top': False, 'axes.spines.right': False}):
            fig = plt.figure(figsize=(12, 7.2), layout='constrained')
            grid = fig.add_gridspec(2, 2, width_ratios=(2.25, 1), height_ratios=(1.5, 1))
            top = fig.add_subplot(grid[0, 0])
            low = fig.add_subplot(grid[1, 0], sharex=top)
            origin = observed[0, 0] if len(observed) else 0.0
            reference = shown[0]['fitted_carrier_hz'] if shown else (float(np.median(observed[:, 1])) if len(observed) else 0.0)
            for i, c in list(enumerate(shown))[::-1]:
                t, model = np.asarray(c['points']['t']) - origin, np.asarray(c['points']['predicted_hz']) - reference
                top.plot(t, model / 1e3, color=colors[i], lw=2.2, label=f"NORAD {c['norad']}", zorder=3 - .1 * i)
                low.plot(t, c['points']['residual_hz'], color=colors[i], lw=2, zorder=3 - .1 * i)
            if len(observed):
                top.plot(observed[:, 0] - origin, (observed[:, 1] - reference) / 1e3, 'o', ms=4.5, color=ink['fg'], mec=ink['bg'], mew=.8, label='Measured', zorder=5)
            if shown and sigma:
                low.axhspan(-2 * sigma, 2 * sigma, color=ink['band'], alpha=.09, lw=0, zorder=1)
                low.text(1, 2 * sigma, ' ±2σ of the trace ', transform=low.get_yaxis_transform(), ha='right', va='bottom', fontsize=9.5, color=ink['sub'])
            low.axhline(0, color=ink['line'], lw=1, zorder=2)
            top.set_title(f'Carrier offset from {reference / 1e6:.6f} MHz')
            top.set_ylabel('kHz')
            low.set_title('Measured minus predicted')
            low.set_ylabel('Hz')
            low.set_xlabel(f'Seconds after {utc(origin)} UTC')
            top.tick_params(labelbottom=False)
            for ax in (top, low):
                ax.grid(True, lw=.8)
                ax.set_axisbelow(True)
                ax.yaxis.set_major_locator(MaxNLocator(5))
            if shown or len(observed):
                handles, labels = top.get_legend_handles_labels()
                order = sorted(range(len(labels)), key=lambda k: (labels[k] != 'Measured', [f"NORAD {c['norad']}" for c in shown].index(labels[k]) if labels[k] != 'Measured' else 0))
                top.legend([handles[k] for k in order], [labels[k] for k in order], frameon=False, fontsize=10)
            sky = fig.add_subplot(grid[0, 1], projection='polar')
            sky.set_theta_zero_location('N')
            sky.set_theta_direction(-1)
            sky.set_rlim(0, 90)
            sky.set_rgrids([30, 60, 90], ['60°', '30°', ''], fontsize=9, color=ink['sub'])
            sky.set_thetagrids([0, 90, 180, 270], ['N', 'E', 'S', 'W'])
            sky.set_title('Predicted sky track')
            for i, c in list(enumerate(shown))[::-1]:
                az, el = np.radians(c['points']['azimuth_deg']), 90 - np.asarray(c['points']['elevation_deg'])
                sky.plot(az, el, color=colors[i], lw=2.4)
                sky.plot(az[-1:], el[-1:], 'o', color=colors[i], ms=6)
            bars = fig.add_subplot(grid[1, 1])
            table = [c for c in result['candidates'] if c.get('eligible')][:6]
            if table:
                y = np.arange(len(table))
                bars.barh(y, [c['rms_hz'] for c in table], color=[colors[i] if i < 3 else ink['line'] for i in range(len(table))], height=.62)
                bars.set_yticks(y, [str(c['norad']) for c in table])
                bars.invert_yaxis()
                bars.margins(x=.2)
                for k, c in enumerate(table):
                    bars.text(c['rms_hz'], k, f" {c['rms_hz']:.0f}", va='center', fontsize=9.5, color=ink['fg'])
                bars.tick_params(left=False)
                bars.xaxis.set_major_locator(MaxNLocator(4))
            else:
                bars.text(.5, .5, 'No eligible orbit', ha='center', va='center', transform=bars.transAxes, color=ink['sub'])
                bars.set_xticks([])
                bars.set_yticks([])
            bars.set_title('Error per orbit, Hz RMS')
            name = 'doppler-comparison' + ('' if theme == 'light' else '-dark')
            fig.savefig(Path(output) / (name + '.png'), dpi=170, facecolor=ink['bg'])
            if theme == 'light':
                fig.savefig(Path(output) / (name + '.pdf'), facecolor=ink['bg'])
            plt.close(fig)


def listed_text(listed):
    """Offset from the nearest listed downlink; beyond 100 ppm it is another channel, not an offset."""
    if not listed:
        return 'none listed'
    return num(listed['offset_ppm'], 1, ' ppm', True) if abs(listed['offset_ppm']) <= 100 else 'other channel'


def _candidates(comparison):
    rows = []
    queried = (comparison.get('ranking') or {}).get('queried_norad')
    for i, c in enumerate(x for x in comparison['candidates'] if x.get('eligible')):
        key = f'<i class="key" style="background:{COLORS["dark"][i]}"></i>' if i < 3 else ''
        shift, listed = c.get('timing') or {}, c.get('catalogue_carrier') or {}
        when = '—' if not shift else 'not separable' if not shift['constrained'] else f"{shift['offset_s']:+.1f} ± {shift['sigma_s']:.1f} s"
        share = c.get('first_place_share')
        rows.append(f"<tr{' class=q' if c['norad'] == queried else ''}><td>{key}{esc(c['norad'])}{' · queried' if c['norad'] == queried else ''}<br><span class=sub>{esc(c.get('name') or '')}</span></td>"
                    f"<td class=n>{num(c['rms_hz'])}</td><td class=n>{num(c.get('rms_ratio_to_best'), 2)}</td><td class=n>{num(c.get('rms_over_scatter'), 1, '×')}</td>"
                    f"<td class=n>{'—' if share is None else format(share, '.0%')}</td><td class=n>{when}</td><td class=n>{c['fitted_carrier_hz'] / 1e6:.6f}</td>"
                    f"<td class=n>{listed_text(listed)}</td><td class=n>{num(c['element_check'].get('tle_age_days_at_scan_midpoint'), 2)}</td></tr>")
    return ('<div class=scroll><table><thead><tr><th>Orbit</th><th class=n>RMS Hz</th><th class=n>× best</th><th class=n>vs scatter</th><th class=n>First place</th><th class=n>Best timing</th>'
            '<th class=n>Carrier MHz</th><th class=n>vs listed</th><th class=n>Elements, days</th></tr></thead><tbody>' + ''.join(rows) + '</tbody></table></div>')


def _outside(value, queried):
    """Evidence from outside the capture: other stations, elements of the day, space weather and catalogue status."""
    blocks = []
    for r in value.get('receptions') or []:
        who = f"NORAD {esc(r['norad'])}{' (queried)' if r['norad'] == queried else ''}"
        if r['heard'] or r['not_heard']:
            more = '' if r['complete'] else 'at least '
            text = (f"{who}: {more}{r['heard']} reception{'s' if r['heard'] != 1 else ''} rated good by {r['stations']} station{'s' if r['stations'] != 1 else ''} within {r['window_days']} days of this capture, "
                    f"{r['confirmed']} of them with decoded data or a signal marked in the waterfall; {r['not_heard']} attempt{'s' if r['not_heard'] != 1 else ''} heard nothing.")
        else:
            text = f"{who}: no station reported on it within {r['window_days']} days of this capture."
        if r.get('offset_ppm') is not None and abs(r['offset_ppm']) <= 100:
            text += f" The fitted carrier is {r['offset_ppm']:+.1f} ppm from the frequency those stations tuned to."
        elif r.get('offset_ppm') is not None:
            text += f" They listened on {r['nearest_frequency_hz'] / 1e6:.4f} MHz, a different channel from this trace."
        blocks.append(f'<p>{text}</p>')
        if r['nearest']:
            blocks.append('<div class=scroll><table><thead><tr><th>Observation</th><th>Start, UTC</th><th class=n>From capture</th><th>Station</th><th class=n>MHz</th><th>Mode</th><th class=n>Decoded frames</th></tr></thead><tbody>'
                          + ''.join(f"<tr><td><a href=\"{esc(o['url'])}\" rel=\"noopener noreferrer\">{esc(o['id'])}</a></td><td>{utc(o['start'])}</td><td class=n>{o['offset_h']:+.1f} h</td><td>{esc(o['station'])}</td>"
                                    f"<td class=n>{num((o.get('frequency_hz') or 0) / 1e6, 4) if o.get('frequency_hz') else '—'}</td><td>{esc(o.get('mode') or '—')}</td><td class=n>{esc(o['decoded'])}</td></tr>" for o in r['nearest'])
                          + '</tbody></table></div>')
    if value.get('receptions'):
        blocks.append('<p class=sub>This shows that the satellite was transmitting around that time. It does not show that this trace is that satellite.</p>')
    check = value.get('element_check')
    if check:
        blocks.append(f"<p>Refitted with the elements other stations used closest to the capture ({num(abs(check['age_days']), 2)} days from it, against {num(abs(check['frozen_age_days']), 2)} for the frozen set), "
                      f"NORAD {esc(check['norad'])} gives {num(check['rms_hz'])} Hz RMS instead of {num(check['frozen_rms_hz'])} Hz.</p>")
    sky = value.get('conditions')
    if sky:
        flux = f", F10.7 {num(sky['f107'], 0)}" if sky.get('f107') is not None else ''
        blocks.append(f"<p>Space weather: Kp up to {num(sky['kp_max'], 1)} during the capture and {num(sky['kp_max_72h'], 1)} in the three days up to it{flux}."
                      + (' That is a geomagnetic storm; extra drag can make elements of low orbits age faster than usual.' if sky['storm'] else '') + '</p>')
    if value.get('satcat'):
        blocks.append('<div class=scroll><table><thead><tr><th>Object</th><th>Type</th><th>Status today</th><th>Owner</th><th>Launched</th><th>Decayed</th></tr></thead><tbody>'
                      + ''.join(f"<tr{' class=q' if str(n) == str(queried) else ''}><td>{esc(n)}<br><span class=sub>{esc(s.get('name') or '')}</span></td><td>{esc(s['type_text'])}</td><td>{esc(s['status_text'])}</td>"
                                f"<td>{esc(s.get('owner') or '—')}</td><td>{esc(s.get('launched') or '—')}</td><td>{esc(s.get('decayed') or '—')}</td></tr>" for n, s in value['satcat'].items()) + '</tbody></table></div>')
    for note in value.get('fetch_notes') or []:
        blocks.append(f'<p class=sub>Not fetched: {esc(note)}</p>')
    return '<h2>Evidence from outside this capture</h2>' + ''.join(blocks) + f"<p class=sub>{esc(value['note'])}</p>" if blocks else ''


def _sources(register):
    def link(e):
        return f'<a href="{esc(e["url"])}" rel="noopener noreferrer">{esc(e["provider"])}</a>' if str(e.get('url') or '').startswith('https://') else esc(e['provider'])
    rows = ''.join(f"<tr><td>{link(e)}<br><span class=sub>{esc(e['role'])}</span></td><td><code>{esc(e['file'])}</code></td><td>{esc(e.get('snapshot_utc') or e.get('origin') or '—')}</td>"
                   f"<td><code>{esc(str(e.get('sha256') or '')[:16])}</code></td></tr>" for e in register['inputs'])
    method = ''.join(f"<li><b>{esc(m['topic'])}.</b> {esc(m['text'])} <span class=sub>{esc(m['reference'])}</span></li>" for m in register['method'])
    return ('<h2>Where the inputs came from</h2><div class=scroll><table><thead><tr><th>Source</th><th>File</th><th>Snapshot or origin</th><th>SHA-256</th></tr></thead><tbody>' + rows
            + '</tbody></table></div><h2>Method</h2><ul>' + method + '</ul>')


def page(dossier, model='', raw=None):
    comparison = dossier.get('doppler_comparison')
    name = (dossier.get('catalog') or {}).get('name') or 'No catalogue name'
    body = [f"<div class=head><div><h1>{esc(name)}</h1><p class=sub>Satellite traceback · NORAD {esc(dossier['norad'])} · {esc(dossier.get('cospar') or 'COSPAR unavailable')}"
            f"{' · ' + esc(dossier['reference_scope']) if dossier.get('reference_scope') else ''}</p></div>{model}</div>"]
    if comparison:
        end, m, r = comparison.get('conclusion') or {}, comparison.get('measurement') or {}, comparison.get('ranking') or {}
        level = end.get('level', 'none')
        body.append(f'<section class=finding style="--tone:var(--{esc(level)})"><b class=tag>{esc(LEVELS.get(level, level))}</b><strong>{esc(end.get("headline", ""))}</strong><ul>'
                    + ''.join(f'<li>{esc(x)}</li>' for x in end.get('reasons', [])) + '</ul></section>')
        capture = dossier.get('capture_reference') or {}
        trace = capture.get('measured_trace') or {}
        facts = [('Trace', esc(trace.get('label') or 'Imported samples')), ('Recorded', f"{utc(m['start_unix'])}–{utc(m['end_unix'], False)[-8:]} UTC" if m.get('start_unix') else '—'),
                 ('Samples', f"{m.get('samples', '—')} over {num(m.get('span_s'), 0, ' s')}"), ('Frequency change', num((m.get('frequency_span_hz') or 0) / 1e3, 2, ' kHz')),
                 ('Scatter of one point', num(m.get('point_scatter_hz'), 0, ' Hz')), ('Orbits tested', f"{r.get('eligible', 0)} of {r.get('eligible', 0) + r.get('rejected', 0)}")]
        body.append('<dl class=facts>' + ''.join(f'<div><dt>{k}</dt><dd>{v}</dd></div>' for k, v in facts) + '</dl>')
        body.append('<h2>Measured trace against the candidate orbits</h2><figure><picture><source srcset="doppler-comparison-dark.png" media="(prefers-color-scheme: dark)">'
                    '<img src="doppler-comparison.png" alt="Measured carrier offsets with predicted curves, residuals, sky track and error per orbit"></picture>'
                    '<figcaption>Dots are measurements; lines are orbits with one fitted carrier each. A good fit stays inside the grey band, which is the scatter of the trace itself. '
                    '<a href="doppler-comparison.pdf">PDF</a> · <a href="observed-trace.csv">trace CSV</a> · <a href="doppler-comparison.csv">per-orbit CSV</a> · <a href="traceback.json">full record</a></figcaption></figure>')
        if r.get('eligible'):
            body.append('<h2>Candidate orbits</h2>' + _candidates(comparison))
            body.append('<p class=sub>First place: share of resampled traces this orbit wins. Best timing: how much later than its elements the satellite would have to be for the best fit; it does not affect the order. '
                        'Vs listed: fitted carrier against the nearest catalogued downlink, including the oscillator errors of both ends.</p>')
        if r.get('rejection_reasons'):
            body.append('<h3>Not tested</h3><ul>' + ''.join(f'<li>{count} × {esc(why)}</li>' for why, count in r['rejection_reasons'].items()) + '</ul>')
        body.append('<h2>What this does not show</h2><p>' + esc(comparison.get('interpretation', '')) + '</p>'
                    + (f"<p>{esc(capture['source_association'])}.</p>" if capture.get('source_association') else ''))
    if dossier.get('outside_evidence'):
        body.append(_outside(dossier['outside_evidence'], dossier['norad']))
    listed = [t for t in dossier.get('transmitters') or [] if isinstance(t.get('downlink_low'), (int, float))]
    if listed:
        body.append('<h2>Catalogued downlinks</h2><div class=scroll><table><thead><tr><th class=n>MHz</th><th>Mode</th><th class=n>Baud</th><th>Status</th></tr></thead><tbody>'
                    + ''.join(f"<tr><td class=n>{t['downlink_low'] / 1e6:.6f}</td><td>{esc(t.get('mode') or '—')}</td><td class=n>{esc(t.get('baud') or '—')}</td><td>{esc(t.get('status') or '—')}</td></tr>" for t in listed)
                    + '</tbody></table></div><p class=sub>Reports in the SatNOGS database, not verified reception.</p>')
    if dossier.get('limitations'):
        body.append('<h2>Limits of the catalogue data</h2><ul>' + ''.join(f'<li>{esc(x)}</li>' for x in dossier['limitations']) + '</ul>')
    if dossier.get('source_register'):
        body.append(_sources(dossier['source_register']))
    sections = ''.join(f'<details><summary>{esc(k.replace("_", " "))}</summary><pre>{esc(json.dumps(v, ensure_ascii=False, indent=2))}</pre></details>' for k, v in (raw or dossier).items())
    body.append('<section class=raw><h2>Full record</h2>' + sections + '</section>')
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Satellite traceback · {esc(name)} · {esc(dossier["norad"])}</title>'
            f'<style>{CSS}</style></head><body><main>' + ''.join(body) + '</main></body></html>')
