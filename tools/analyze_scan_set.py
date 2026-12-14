#!/usr/bin/env python3
"""Analyze every record in a set of receive sessions, retaining gain/rate partitions.

usage: analyze_scan_set.py OUTPUT SESSION [SESSION ...]
Native-resolution spectral analyses, per-record telemetry CSV, provenance and a
combined HTML/PDF report. No absolute calibration or decoded identity is implied.
"""

import argparse
import collections
import csv
import datetime
import hashlib
import html
import json
import math
from pathlib import Path
import subprocess
import sys
import traceback

from report_bundle import bundle, verify

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))


def page_caption(path):
    """What a post-analysis page shows, for the index."""
    parts = path.stem.split('_')
    stem = parts[-1]
    if 'locator' in path.stem:
        if parts[-2] == 'blind':
            return (
                f'Blind check {stem}: a satellite the transmitter list identified, located again from its Doppler alone '
                '(listings hidden) with the same pass inversion and catalogue search'
            )
        if stem == 'locator':
            return 'Unknown downlinks: every unexplained moving signal with its verdict (located, ambiguous, uncatalogued, unexplained, not a pass)'
        return (
            f'Unknown downlink {stem}: measured Doppler against the free pass and the catalogued orbits, where the satellite can have '
            'been (χ² over altitude and maximum elevation), elevation, sky track and the ranking of orbits'
        )
    if 'subnoise' in path.stem:
        return (
            'De-Doppler planes (best z per drift and frequency) and the depth ladder of every search'
            if stem == 'planes'
            else 'Below the noise floor: integrated lines, blind drift search and guided-stack limits'
        )
    if 'extreme' in path.stem:
        return 'Extreme Doppler: rate against carrier, tracker gate, smear in one dwell and sampling of every pass'
    if stem == 'post':
        return "Doppler overview: every candidate's fit and the sky of all passes"
    if stem == 'math' and len(parts) > 1:
        return (
            f'Candidate {parts[-2]}, mathematics: de-Dopplered waterfall and its stack, χ² landscape with joint confidence '
            'regions, line-of-sight velocity, Doppler rate, residual statistics and parameter correlations'
        )
    return f'Candidate {stem}: Doppler curve and model, residuals, timing fit and sky track'


def doppler_page_order(path):
    """Post-analysis pages: Doppler overview, candidates in order, the extreme-Doppler page, below the noise floor, then
    the unknown-downlink locator (overview first)."""
    parts = path.stem.split('_')
    stem = parts[-1]
    if 'locator' in path.stem:  # overview, unknown signals, then the blind check
        return (4, 1 if parts[-2] == 'blind' else 0, int(stem) if stem.isdigit() else 0)
    if 'subnoise' in path.stem:
        return (3, 1 if stem == 'planes' else 0, 0)
    if 'extreme' in path.stem:
        return (2, 0, 0)
    if stem == 'post':
        return (0, 0, 0)
    if stem == 'math' and len(parts) > 1 and parts[-2].isdigit():  # each candidate's mathematics follows its page
        return (1, int(parts[-2]), 1)
    return (1, int(stem) if stem.isdigit() else 0, 0)


def sources(session):
    session = Path(session).resolve()
    if (session / 'captures.json').exists():
        manifest = json.loads((session / 'captures.json').read_text(encoding='utf-8'))
        paths = []
        for entry in manifest['captures']:
            p = (session / entry['file']).resolve()
            if p.parent != session or not p.is_file():
                raise ValueError('invalid capture path')
            paths.append(p)
        if len(set(paths)) != len(paths):
            raise ValueError('duplicate capture partition')
        return paths
    p = session / 'superscan.jsonl'
    return [p] if p.is_file() and p.stat().st_size else []


def telemetry(source, writer):
    counts = collections.Counter()
    centers = collections.Counter()
    records = []
    h = hashlib.sha256()
    fixed = None
    previous = None
    credit = dwell = excluded = 0.0
    sample_spans = []
    spectral_bins = masked = 0
    with source.open('rb') as f:
        for i, line in enumerate(f):
            h.update(line)
            r = json.loads(line)
            m = r['metadata']
            ctx = m.get('context', {})
            rf = m.get('rf_state', {}).get('after', {})
            hr = m.get('headroom', {})
            sensors = rf.get('telemetry', {})
            validity = rf.get('validity', {})
            ts = m.get('telemetry_statistics', {})
            identity = (
                json.dumps(ctx, sort_keys=True),
                m.get('sample_rate_hz'),
                len(r['power']),
                r['step_hz'],
                r.get('unit'),
            )
            if fixed is None:
                fixed = identity
            if identity != fixed:
                raise ValueError('mixed gain/rate/receiver contexts; split source before analysis')
            if m.get('measurement_status') != 'complete' or m.get('continuity') != 'verified':
                raise ValueError('incomplete/unverified record cannot enter full analysis')
            a = datetime.datetime.fromisoformat(r['time_start'])
            b = datetime.datetime.fromisoformat(r['time_stop'])
            if a.tzinfo is None or b.tzinfo is None or b <= a:
                raise ValueError('invalid acquisition timestamps')
            a, b = a.timestamp(), b.timestamp()
            if previous is not None and a < previous:
                raise ValueError('overlapping/non-monotonic record times')
            gap = 0.0 if previous is None else a - previous
            if gap <= 5:
                credit += gap
            else:
                excluded += gap
            credit += b - a
            dwell += b - a
            from soapypower.doppler_evidence import sample_duration

            sample_spans.append(sample_duration(r))
            previous = b
            counts['headroom_pass'] += hr.get('accepted') is True
            counts['rf_validity_pass'] += validity.get('passed') is True
            counts['temperature_fresh'] += sensors.get('rx:temp', {}).get('fresh') is True
            counts['lo_locked'] += sensors.get('rx:lo_locked', {}).get('value') is True
            counts['native_chain_ok'] += rf.get('chain', {}).get('status') == 'ok'
            counts['reference_lock_required'] += validity.get('reference_lock_required') is True
            center = float(m['tuned_center_hz'])
            centers[center] += 1
            spectral_bins += len(r['power'])
            masked += len(set(r.get('masked_bins', [])) | set(r.get('estimated_bins', [])))
            row = dict(
                source=source.parent.name + '/' + source.name,
                record=i,
                start_unix=a,
                stop_unix=b,
                center_mhz=center / 1e6,
                gain_db=sum(ctx.get('gains', {}).values()),
                sample_rate_hz=m.get('sample_rate_hz'),
                temperature_c=validity.get('temperature_c'),
                max_component=hr.get('max_component'),
                p999_component=hr.get('p999_component'),
                maximum_limit=hr.get('maximum_limit'),
                p999_limit=hr.get('p999_limit'),
                sensor_latency_p95_ms=ts.get('sensor_latency_p95_ms'),
                native_chain_status=rf.get('chain', {}).get('status'),
                lo_locked=sensors.get('rx:lo_locked', {}).get('value'),
                reference_locked=sensors.get('device:ref_locked', {}).get('value'),
                reference_lock_required=validity.get('reference_lock_required'),
                rssi_db=sensors.get('rx:rssi', {}).get('value'),
                headroom_pass=hr.get('accepted'),
                rf_validity_pass=validity.get('passed'),
            )
            writer.writerow(row)
            records.append(row)
    if not records:
        raise ValueError('empty capture')
    return dict(
        source=source.parent.name + '/' + source.name,
        sha256=h.hexdigest(),
        records=len(records),
        spectral_bins=spectral_bins,
        masked_or_estimated_bins=masked,
        record_span_s=records[-1]['stop_unix'] - records[0]['start_unix'],
        credited_scan_s=credit,
        rf_dwell_s=dwell,  # compatibility alias; basis is explicit below
        record_interval_sum_s=dwell,
        rf_dwell_basis='deprecated alias of stored host/read intervals; not RF integration',
        rf_sample_duration_s=sum(sample_spans) if all(x is not None for x in sample_spans) else None,
        excluded_gap_s=excluded,
        first_unix=records[0]['start_unix'],
        last_unix=records[-1]['stop_unix'],
        gain=json.loads(fixed[0]).get('gains'),
        sample_rate_hz=fixed[1],
        fft_bins=fixed[2],
        step_hz=fixed[3],
        counts=dict(counts),
        centers_mhz={str(k / 1e6): v for k, v in centers.items()},
    ), records


FIELDS = (
    'source',
    'record',
    'start_unix',
    'stop_unix',
    'center_mhz',
    'gain_db',
    'sample_rate_hz',
    'temperature_c',
    'max_component',
    'p999_component',
    'maximum_limit',
    'p999_limit',
    'sensor_latency_p95_ms',
    'native_chain_status',
    'lo_locked',
    'reference_locked',
    'reference_lock_required',
    'rssi_db',
    'headroom_pass',
    'rf_validity_pass',
)


def diagnostics(all_rows, parts, output):
    import numpy as np
    import matplotlib

    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter, MaxNLocator

    plt.style.use('dark_background')
    fig, axs = plt.subplots(3, 2, figsize=(18, 13), layout='constrained')
    params = [
        ('max_component', 'Raw I/Q maximum', 'maximum_limit'),
        ('p999_component', 'Raw I/Q p99.9', 'p999_limit'),
        ('temperature_c', 'Driver temperature (C)', None),
        ('sensor_latency_p95_ms', 'Per-record sensor p95 latency (ms)', None),
        ('center_mhz', 'Sequential LO center (MHz)', None),
        ('rssi_db', 'Driver RSSI (relative dB)', None),
    ]
    for n, rows in enumerate(all_rows):
        t = [x['start_unix'] for x in rows]
        label = f"Part {n + 1}: {parts[n]['sample_rate_hz'] / 1e6:g} MS/s, {rows[0]['gain_db']:g} dB"
        for ax, (field, title, limit) in zip(axs.flat, params):
            y = [x[field] if isinstance(x[field], (int, float)) else np.nan for x in rows]
            ax.scatter(t, y, s=4, label=label)
            if limit:
                bounds = [x.get(limit) if isinstance(x.get(limit), (float, int)) else np.nan for x in rows]
                ax.scatter(
                    t, bounds, s=3, color='#c07832', marker='_', label='Recorded guard limit' if n == 0 else None
                )
            ax.set_title(title)
            ax.xaxis.set_major_formatter(
                FuncFormatter(lambda v, p: datetime.datetime.fromtimestamp(v, datetime.timezone.utc).strftime('%H:%M'))
            )
            ax.xaxis.set_major_locator(MaxNLocator(6))
            ax.grid(alpha=0.2)
    for ax, (_, _, limit) in zip(axs.flat, params):
        ax.set_xlabel('UTC acquisition time; gaps are retained')
    axs[0, 0].legend(fontsize=8)
    fig.suptitle('All-record receiver telemetry and guard evidence', fontsize=20)
    fig.savefig(output / 'telemetry.png', dpi=220)
    plt.close(fig)


def rejected_iq(sessions, output):
    """Inspect retained evidence without assuming acquisition or headroom completed."""
    import numpy as np
    import matplotlib

    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from soapypower.receiver_quality import headroom_metrics
    from superscan_run import classify_failure

    results = []
    for session in sessions:
        for metadata in sorted(Path(session).glob('rejected-main-*/*.json')):
            if metadata.name == 'index.json':
                continue
            r = json.loads(metadata.read_text(encoding='utf-8'))
            if 'iq_file' not in r:
                continue
            p = (metadata.parent / r['iq_file']).resolve()
            if p.parent != metadata.parent.resolve():
                raise ValueError('invalid rejected IQ path')
            if hashlib.sha256(p.read_bytes()).hexdigest() != r['iq_sha256']:
                raise ValueError('rejected IQ hash mismatch')
            with np.load(p, allow_pickle=False) as archive:
                z = archive['iq']
            if z.ndim != 1 or z.dtype.kind != 'c':
                raise ValueError('retained IQ must be a one-dimensional complex array')
            if r.get('samples') is not None and r['samples'] != len(z):
                raise ValueError('retained IQ sample count mismatch')
            integrity = r.get('integrity') or {}
            reason = str(r.get('reason') or 'unspecified acquisition failure')
            kind = (
                'headroom_rejection'
                if reason == 'headroom_rejected'
                else ('transport_failure' if classify_failure(2, reason) == 'transport' else 'acquisition_failure')
            )
            rate = None
            for context in (r.get('context'), r.get('observed_context_at_failure')):
                candidate = context.get('sample_rate') if isinstance(context, dict) else None
                if (
                    isinstance(candidate, (int, float))
                    and not isinstance(candidate, bool)
                    and math.isfinite(candidate)
                    and candidate > 0
                ):
                    rate = float(candidate)
                    break
            finite = np.isfinite(z)
            usable = bool(len(z) and finite.all())
            metrics = None
            warning = None
            component = None
            ix = None
            if usable:
                component = np.maximum(abs(z.real), abs(z.imag))
                ix = np.flatnonzero(component >= 0.5)
                with np.errstate(over='ignore', invalid='ignore'):
                    computed = headroom_metrics(z)
                if all(math.isfinite(v) for v in computed.values()):
                    metrics = computed
                else:
                    warning = 'Retained finite IQ overflows derived statistics; metrics unavailable.'
            else:
                warning = (
                    'No IQ samples were retained.'
                    if not len(z)
                    else 'Non-finite IQ retained; phase and amplitude diagnostics are unavailable.'
                )
            scope = (
                'complete retained acquisition (not accepted)'
                if integrity.get('measurement_status') == 'complete'
                else 'retained prefix of failed acquisition; completeness/continuity unqualified'
            )
            phase_scope = (
                'Unreferenced phase of retained IQ only; no coherent reference, no phase reconstructed from PSD'
                if usable
                else 'Phase unavailable: no valid finite retained IQ'
            )
            item = dict(
                metadata=str(metadata),
                iq_sha256=r['iq_sha256'],
                samples=len(z),
                sample_rate_hz=rate,
                rejection_reason=reason,
                evidence_class=kind,
                acquisition_stage=r.get('acquisition_stage'),
                measurement_status=integrity.get('measurement_status'),
                continuity=integrity.get('continuity'),
                sample_scope=scope,
                usable_iq=usable,
                nonfinite_samples=int((~finite).sum()),
                recorded_metrics=r.get('metrics'),
                metrics=metrics,
                metrics_origin='recomputed from retained samples only' if metrics is not None else 'unavailable',
                above_05_samples=int(len(ix)) if ix is not None else None,
                above_095_samples=int((component >= 0.95).sum()) if component is not None else None,
                above_05_sample_indices=ix.tolist() if ix is not None else [],
                phase_scope=phase_scope,
                diagnostic_warning=warning,
            )
            results.append(item)
            fig, axs = plt.subplots(2, 2, figsize=(16, 10), layout='constrained')
            if usable:
                # reduceat includes every sample, even a short prefix or final partial block.
                starts = np.arange(0, len(z), 4096)
                counts = np.minimum(4096, len(z) - starts)
                maximum = np.maximum.reduceat(component, starts)
                power = z.real.astype(np.float64) ** 2 + z.imag.astype(np.float64) ** 2
                rms = np.sqrt(np.add.reduceat(power, starts) / counts)
                t = starts + (counts - 1) / 2
                if rate is not None:
                    t = t / rate
                axs[0, 0].plot(t, maximum, label='Block maximum')
                axs[0, 0].plot(t, rms, label='Block complex RMS')
                axs[0, 0].axhline(0.5, ls='--', color='orange')
                axs[0, 0].set(
                    xlabel='Seconds within retained IQ' if rate else 'Retained sample index (rate unknown)',
                    ylabel='Digital amplitude',
                    title='All retained samples; nonoverlapping blocks including tail',
                )
                axs[0, 0].legend()
                axs[0, 1].hist(component, bins=200, log=True)
                axs[0, 1].axvline(0.5, color='orange')
                axs[0, 1].set(
                    title='Component magnitude; 0.5 diagnostic reference',
                    xlabel='max(|I|, |Q|)',
                    ylabel='Samples (log)',
                )
                sample = z[:: max(1, len(z) // 30000)]
                axs[1, 0].plot(sample.real, sample.imag, '.', ms=0.6, alpha=0.4)
                axs[1, 0].set(title='Uniformly subsampled IQ (not demodulated)', xlabel='I', ylabel='Q', aspect='equal')
                hist, edges = np.histogram(np.angle(z), bins=72, range=(-np.pi, np.pi))
                axs[1, 1].stairs(hist / len(z), np.degrees(edges))
                axs[1, 1].set(
                    title='Unreferenced phase histogram: all retained samples',
                    xlabel='Phase (degrees)',
                    ylabel='Fraction per 5-degree bin',
                )
            else:
                for ax in axs.flat:
                    ax.axis('off')
                axs[0, 0].text(0.05, 0.7, warning + '\n' + reason, transform=axs[0, 0].transAxes, wrap=True, va='top')
            fig.suptitle(
                'Retained IQ: ' + kind.replace('_', ' ') + '; diagnostics do not establish acceptance', fontsize=16
            )
            name = f'rejected-iq-{len(results)}.png'
            fig.savefig(output / name, dpi=220)
            plt.close(fig)
            item['plot'] = name
    return results


def evidence_findings(supervision, rejected):
    """Describe observed source evidence; never import a different run's root cause."""
    attempts = [a for session in supervision for a in session['attempts']]
    transport = sum(a.get('failure_class') == 'transport' for a in attempts)
    headroom = sum(r['evidence_class'] == 'headroom_rejection' for r in rejected)
    retained_transport = sum(r['evidence_class'] == 'transport_failure' for r in rejected)
    stops = []
    for session in supervision:
        last = (session.get('controls') or [{}])[-1]
        if session.get('status') != 'cancelled' or last.get('action') != 'abort':
            continue
        who = {'gui': 'from the GUI (Abort)', 'runner': 'by the runner (queue cancel or time limit)'}.get(
            last.get('requested_by'), 'on request' if last.get('source') == 'stop_request' else 'by a signal'
        )
        at = str(last.get('requested_utc') or last.get('acknowledged_utc') or '')
        stops.append(
            'Acquisition stopped {}{} after {:.0f} of {:.0f} s; accepted data up to the stop is analysed, the remaining {:.0f} s were not recorded. '
            'A requested stop is not a receiver failure.'.format(
                who,
                ' at {} UTC'.format(at[11:19]) if len(at) >= 19 else '',
                session.get('credited_seconds') or 0,
                session.get('requested_seconds') or 0,
                session.get('remaining_seconds') or 0,
            )
        )
    return stops + [
        f'Observed source evidence: {len(supervision)} supervisor manifests, {len(attempts)} attempts, {transport} transport-failure attempts in those manifests; {len(rejected)} retained evidence acquisitions ({retained_transport} transport, {headroom} headroom). Original reasons and sample qualification are retained in the evidence appendix. A timeout alone does not establish host sleep, physical disconnect or bandwidth overload.',
        'Recovery policy: scan-scoped sleep prevention, bounded retries for recognized transport failures, a file-growth watchdog and bounded gain backoff only after hash-verified headroom evidence. Automatic gain selection supports a 12 dB pilot reserve; a manually selected gain does not imply this calibration was performed.',
        'Duration accounting: setup, inter-attempt downtime and within-attempt gaps above five seconds do not consume the scan budget. Qualified sequential scan span includes normal retune gaps; summed stored record intervals are reported separately.',
    ]


def cover_pdf(report, output):
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image, PageBreak
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import landscape, A4

    style = getSampleStyleSheet()
    story = []
    width, height = landscape(A4)

    def para(text, kind='BodyText'):
        story.append(Paragraph(html.escape(text), style[kind]))
        story.append(Spacer(1, 8))

    para('Complete partitioned SDR scan analysis', 'Title')
    para(
        f"{report['records']:,} accepted records; {report['spectral_bins']:,} recorded spectral bins processed by the native-resolution analyses. {report['credited_scan_s'] / 60:.3f} minutes of credited sequential scan time, {report['rf_dwell_s'] / 60:.3f} minutes summed stored record intervals."
    )
    para(
        'Gain and sample-rate contexts remain separate. This is accumulated coverage with interruptions, not one continuous coherent observation. Levels are relative; no absolute RF calibration or decoded identity is claimed.'
    )
    table = [['Part', 'Records', 'Rate MS/s', 'Gain dB', 'Scan span s', 'Record intervals s']]
    for n, p in enumerate(report['parts']):
        table.append(
            [
                str(n + 1),
                str(p['records']),
                f"{p['sample_rate_hz'] / 1e6:g}",
                str(p['gain']),
                f"{p['credited_scan_s']:.2f}",
                f"{p['rf_dwell_s']:.2f}",
            ]
        )
    tb = Table(table, colWidths=[35, 70, 80, 140, 110, 110])
    tb.setStyle(
        TableStyle(
            [
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#14243a')),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('GRID', (0, 0), (-1, -1), 0.4, colors.lightgrey),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 9),
                ('TOPPADDING', (0, 0), (-1, -1), 9),
            ]
        )
    )
    story.append(tb)
    story.append(Spacer(1, 16))
    para('Observed acquisition outcomes and recovery policy', 'Heading2')
    for text in report['findings']:
        para(text)
    story.append(PageBreak())
    para('All-record telemetry', 'Heading1')
    story.append(Image(str(output / 'telemetry.png'), width=(height - 160) * 18 / 13, height=height - 160))
    story.append(PageBreak())
    para('Signal findings and scientific limits', 'Heading1')
    for n, p in enumerate(report['parts']):
        s = p['analysis']
        para(
            f"Part {n + 1}: {s['doppler_tracks']} Doppler-like tracks, {s['drift_tracks']} drifting tracks, {s['persistent_lines']} persistent lines, {s['events']} events and {s['wideband']} wideband transients. These are per-part detections; do not add them as unique transmitters."
        )
        ids = s.get('identification', {}).get('ids', [])
        for item in ids:
            para(
                f"Candidate: {item.get('name')} at {item.get('f_mhz')} MHz; historical label {item.get('confidence')} (uncalibrated); decoded identity = false."
            )
    for text in report['limits']:
        para(text)
    for r in report['rejected_iq']:
        story.append(PageBreak())
        para('Retained rejected IQ and phase', 'Heading1')
        para(
            f"Hash verified. {r['samples']:,} retained complex samples. Evidence: {r['evidence_class']}; reason: {r['rejection_reason']}. {r['sample_scope']}. Metrics: {r['metrics_origin']}. Counts above 0.5 / 0.95: {r['above_05_samples'] if r['above_05_samples'] is not None else 'unavailable'} / {r['above_095_samples'] if r['above_095_samples'] is not None else 'unavailable'}. {r['phase_scope']}."
        )
        story.append(Image(str(output / r['plot']), width=(height - 190) * 16 / 10, height=height - 190))
    SimpleDocTemplate(
        str(output / 'overview.pdf'),
        pagesize=landscape(A4),
        leftMargin=38,
        rightMargin=38,
        topMargin=30,
        bottomMargin=30,
    ).build(story)
    from pypdf import PdfReader, PdfWriter

    w = PdfWriter()
    for label, path in (
        [('Overview', output / 'overview.pdf')]
        + [('Session synthesis', p) for p in [output / 'synthesis' / 'synthesis.pdf'] if p.exists()]
        + [
            (f'Part {n + 1}', output / p['report_dir'] / 'superscan_analysis.pdf')
            for n, p in enumerate(report['parts'])
        ]
        + [(p.stem, p) for p in sorted((output / 'feature-telemetry').glob('telemetry-*.pdf'))]
    ):
        start = len(w.pages)
        for pg in PdfReader(path).pages:
            w.add_page(pg)
        w.add_outline_item(title=label, page_number=start)
    w.add_metadata(
        {
            '/Title': 'Complete SDR analysis - ' + ' + '.join(s['session'] for s in report.get('supervision', [])),
            '/Creator': 'soapy_power',
            '/Subject': 'All-record spectral analysis, telemetry, satellite geometry and retained-IQ diagnostics; relative uncalibrated measurements',
        }
    )
    w.write(output / 'full-analysis.pdf')
    from soapypower.report_navigation import finish_pdf

    report['pdf_navigation'] = finish_pdf(output / 'full-analysis.pdf', contents=True)


SYNTHESIS_CAPTIONS = {
    'synthesis_1_census.png': 'Census: every track, event, persistent line, satellite detection and locator verdict of the run on one UTC axis per band',
    'synthesis_2_sky.png': 'Where in the sky satellites are heard: found per look by azimuth and elevation, against elevation and slant range, and per pass by band',
    'synthesis_3_link.png': 'Link budget from satellite signals: SNR against slant range with one offset per satellite, the receive pattern on the sky, relative strength',
    'synthesis_4_orbits.png': 'Orbits and transmitters: TLE timing error against element age, transmitter offsets (kHz, ppm) and drift, locator and blind-check tallies',
    'synthesis_5_lines.png': 'Persistent lines across partitions: recurrence, gain-step response (receiver spur or antenna), and band activity over the run',
}


def synthesis_section(S, stage):
    """Index section for the run-level synthesis (empty when it did not run)."""
    esc = html.escape
    pages = [x for x in S.get('pages', []) if (stage / 'synthesis' / x).exists()]
    if not pages:
        return ''
    T, O, L, K = S.get('totals', {}), S.get('orbits', {}), S.get('link', {}), S.get('lines', {})
    facts = [
        f"{T.get('satellites_heard', 0)} satellites heard in {T.get('satellite_points', 0)} detections over {T.get('duration_h', 0):.2f} h"
    ]
    if L.get('slope_db_per_decade') is not None:
        facts.append(
            f"SNR falls {-L['slope_db_per_decade']:.1f} ± {L['slope_se']:.1f} dB per decade of range (free space 20, detections only)"
        )
    if O.get('dt_median_s') is not None:
        facts.append(f"TLE timing {O['dt_median_s']:+.1f} s median over {O['dt_constrained']} constrained passes")
    if K.get('lines'):
        facts.append(
            f"{K['lines']} persistent lines, {(K.get('classes') or {}).get('rises as gain drops', 0)} behave as receiver spurs"
        )
    if T.get('rejected_attributions'):
        facts.append(
            'left out of the statistics (attribution rejected by the locator): ' + ', '.join(T['rejected_attributions'])
        )
    atlas = (
        '<p><a class="btn" href="synthesis/atlas.html">Open the session atlas</a> <span class="hint">timeline of every finding with hover '
        'details and drag-to-zoom, linked to the sky tracks of the passes; click a satellite to step through its passes</span></p>'
        if (stage / 'synthesis' / 'atlas.html').exists()
        else ''
    )
    figs = ''.join(
        f'<figure><a href="synthesis/{x}"><img loading="lazy" src="synthesis/{x}" alt="{esc(SYNTHESIS_CAPTIONS.get(x, x))}"></a>'
        f'<figcaption>{esc(SYNTHESIS_CAPTIONS.get(x, x))}</figcaption></figure>'
        for x in pages
    )
    return (
        '<section><h2>Session synthesis: the whole run</h2><p class="hint">'
        + esc(' · '.join(facts))
        + '</p>'
        + atlas
        + '<p><a href="synthesis/synthesis.pdf">Synthesis PDF</a> · <a href="synthesis/synthesis.json">Synthesis JSON</a> · '
        '<a href="synthesis/sky.csv">Sky cells CSV</a> · <a href="synthesis/lines.csv">Persistent lines CSV</a></p>'
        + figs
        + '</section>'
    )


def generate(output, sessions, *, render_pdf=True):
    inputs = list(HERE.glob('*.py')) + [
        HERE.parent / 'soapypower' / name
        for name in ('report_layout.py', 'report_telemetry.py', 'doppler_evidence.py', 'report_navigation.py')
    ]
    paths = []
    supervision = []
    for session in sessions:
        session = Path(session).resolve()
        paths.extend(sources(session))
        inputs.extend(sorted(session.glob('rejected-main-*')))
        if (session / 'captures.json').exists():
            m = json.loads((session / 'captures.json').read_text(encoding='utf-8'))
            supervision.append(
                dict(
                    session=session.name,
                    status=m.get('status'),
                    requested_seconds=m.get('requested_seconds'),
                    credited_seconds=m.get('credited_seconds'),
                    remaining_seconds=m.get('remaining_seconds'),
                    attempts=m.get('attempts', []),
                    controls=m.get('controls', []),
                )
            )
        for name in (
            'bands.json',
            'gaincal.json',
            'gaincal.png',
            'reference',
            'captures.json',
            'result.txt',
            'scan.log',
        ):
            if (session / name).exists():
                inputs.append(session / name)
    if not paths:
        raise ValueError('no accepted captures to analyze')
    if len(set(paths)) != len(paths):
        raise ValueError('duplicate source capture')
    inputs += paths
    if any(p.is_relative_to(Path(output).resolve()) for p in paths):
        raise ValueError('output directory contains acquisition input')
    with bundle(output, inputs, observatory=True) as stage:
        parts = []
        all_rows = []
        with (stage / 'telemetry.csv').open('w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=FIELDS)
            writer.writeheader()
            for n, source in enumerate(paths):
                part, rows = telemetry(source, writer)
                all_rows.append(rows)
                dest = stage / f'part-{n + 1:02d}'
                with (stage / f'part-{n + 1:02d}.log').open('w', encoding='utf-8') as log:
                    child = subprocess.run(
                        [
                            sys.executable,
                            str(HERE / 'analyze_superscan.py'),
                            str(source),
                            str(dest),
                            '--tag',
                            'superscan',
                        ],
                        stdout=log,
                        stderr=subprocess.STDOUT,
                    )
                if child.returncode:
                    detail = (stage / f'part-{n + 1:02d}.log').read_text(errors='replace', encoding='utf-8')[-6000:]
                    raise RuntimeError(f'Partition {n + 1} failed (exit {child.returncode}):\n{detail}')
                verify(dest)
                part['report_dir'] = dest.name
                part['analysis'] = json.loads((dest / 'superscan_summary.json').read_text(encoding='utf-8'))
                parts.append(part)
        diagnostics(all_rows, parts, stage)
        from soapypower.report_telemetry import generate as telemetry_report

        feature_inventory = telemetry_report(paths, stage / 'feature-telemetry')
        rejected = rejected_iq(sessions, stage)
        report = dict(
            version=1,
            created_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            records=sum(p['records'] for p in parts),
            spectral_bins=sum(p['spectral_bins'] for p in parts),
            credited_scan_s=sum(p['credited_scan_s'] for p in parts),
            rf_dwell_s=sum(p['rf_dwell_s'] for p in parts),
            record_interval_sum_s=sum(p['record_interval_sum_s'] for p in parts),
            rf_dwell_basis='deprecated alias of stored host/read intervals; not RF integration',
            rf_sample_duration_s=sum(p['rf_sample_duration_s'] for p in parts)
            if all(p['rf_sample_duration_s'] is not None for p in parts)
            else None,
            parts=parts,
            feature_telemetry=dict(
                records=feature_inventory['records'],
                fields=len(feature_inventory['fields']),
                report='feature-telemetry/index.html',
            ),
            rejected_iq=rejected,
            supervision=supervision,
            findings=evidence_findings(supervision, rejected),
            limits=[
                'Antenna measurements cannot establish absolute power, noise figure, analog compression or calibrated sensitivity.',
                'PSD Doppler matches and off-curve controls do not establish decoded identity or a calibrated global false-discovery probability.',
                'PSD contains no recoverable waveform phase. Phase diagnostics are limited to retained rejected IQ without a coherent RF reference.',
                'Sequential LO comparisons are conditional on the changing RF environment and receiver state. No candidate-origin label automatically removes data.',
                'The configured 12 dB burst reserve and five-second gap policy are engineering choices, not universal statistical guarantees.',
            ],
        )

        def finite_json(value):
            if isinstance(value, float) and not math.isfinite(value):
                return None
            if isinstance(value, dict):
                return {k: finite_json(v) for k, v in value.items()}
            if isinstance(value, list):
                return [finite_json(v) for v in value]
            return value

        try:  # the run as a whole: never costs the per-partition report
            import session_synthesis

            report['synthesis'] = session_synthesis.build(stage, parts)
        except Exception:
            traceback.print_exc()
            report['synthesis'] = dict(available=False, reason='session synthesis failed; see the log')
        report = finite_json(report)
        (stage / 'summary.json').write_text(json.dumps(report, indent=2, allow_nan=False) + '\n', encoding='utf-8')
        if render_pdf:
            cover_pdf(report, stage)
            (stage / 'summary.json').write_text(json.dumps(report, indent=2, allow_nan=False) + '\n', encoding='utf-8')
        esc = html.escape
        sections = ''
        for n, p in enumerate(parts):
            folder = p['report_dir']
            links = ''.join(
                f'<li><a href="{folder}/{x.name}">{esc(x.name)}</a></li>'
                for x in sorted((stage / folder).glob('*.html'))
                if 'explorer' not in x.name
            )
            explorer = (
                '<p><a class="btn" href="{}/superscan_doppler_explorer.html">Open the interactive Doppler explorer</a> '
                '<span class="hint">move timing, offset and drift; the model, the de-Dopplered waterfall and the '
                'residuals follow live</span></p>'.format(folder)
                if (stage / folder / 'superscan_doppler_explorer.html').exists()
                else ''
            )
            post_imgs = explorer + ''.join(
                '<figure><a href="{0}/{1}"><img loading="lazy" src="{0}/{1}" alt="{2}"></a><figcaption>{2}</figcaption></figure>'.format(
                    folder, x.name, esc(page_caption(x))
                )
                for x in sorted((stage / folder).glob('superscan_p1[0-3]_*.png'), key=doppler_page_order)
            )
            L = (p.get('analysis') or {}).get('locator') or {}
            if L.get('signals'):
                tally = ', '.join(f'{v} {k}' for k, v in (L.get('totals') or {}).items() if v)
                post_imgs += (
                    f'<p class="hint">Unknown downlinks: {len(L["signals"])} signals ({esc(tally)}); catalogue '
                    f'{(L.get("catalogue") or {}).get("objects", 0):,} orbits, {esc(L.get("basis", ""))}. '
                    f'<a href="{folder}/superscan_locator.csv">Locator CSV</a></p>'
                )
            sections += f'<section><h2>Part {n + 1}: {p["sample_rate_hz"] / 1e6:g} MS/s / {esc(str(p["gain"]))}</h2><p>{p["records"]:,} records; {p["credited_scan_s"]:.2f} s credited scan time; {p["rf_dwell_s"]:.2f} s summed stored record intervals. SHA-256 <code>{p["sha256"]}</code></p><p><a href="{folder}/superscan_analysis.pdf">Full partition PDF</a> · <a href="{folder}/superscan_summary.json">Complete signal/pass inventory</a> · <a href="{folder}/superscan_tracks.csv">Tracks CSV</a> · <a href="{folder}/superscan_lines.csv">Lines CSV</a> · <a href="{folder}/superscan_events.csv">Events CSV</a> · <a href="{folder}/superscan_plan.csv">Plan and coverage CSV</a> · <a href="{folder}/superscan_doppler_trace.csv">Doppler trace CSV</a> · <a href="{folder}/superscan_doppler_candidates.csv">Candidate evidence CSV</a> · <a href="{folder}/superscan_doppler_controls.csv">Eligible time-shift controls CSV</a> · <a href="{folder}/superscan_pass_azel.csv">Pass az/el CSV</a> · <a href="{folder}/superscan_doppler_extremes.csv">Doppler extremes CSV</a> · <a href="{folder}/superscan_subnoise.csv">Below-noise-floor CSV</a></p><img loading="lazy" src="{folder}/superscan_p1_summary.png"><img loading="lazy" src="{folder}/superscan_p2_plan.png" alt="Plan and coverage">{post_imgs}<details><summary>Native-resolution interactive waterfalls</summary><ul>{links}</ul></details></section>'
        (stage / 'index.html').write_text(
            '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Full partitioned SDR analysis</title><style>body{max-width:1280px;margin:auto;padding:32px;background:#0b1422;color:#e4eefc;font:16px/1.6 system-ui}h1{font-size:42px}h2{color:#70ddce}a{color:#7bd8ff}section{margin:25px 0;padding:22px;background:#14243a}img{width:100%;border-radius:6px}figure{margin:22px 0}figcaption{color:#8fa0bd;font-size:14px;margin-top:6px}.btn{display:inline-block;padding:9px 16px;margin:6px 0;border:1px solid #2e6f8e;border-radius:8px;background:#0f2a3d;font-weight:600;text-decoration:none}.btn:hover{background:#163a54}.hint{color:#8fa0bd;font-size:14px}code{overflow-wrap:anywhere;font-size:12px}p,li{color:#c0d0e4}summary{cursor:pointer}</style>'
            + f'<h1>Complete partitioned SDR scan analysis</h1><p>{report["records"]:,} accepted records · {report["spectral_bins"]:,} recorded spectral bins processed · {report["credited_scan_s"] / 60:.3f} minutes credited sequential scan time · {report["rf_dwell_s"] / 60:.3f} minutes summed stored record intervals.</p><p>Gain/rate contexts and interruptions are preserved. Levels remain relative. All accepted records are processed; graphical pixel grids and thumbnails are display representations.</p><p><a href="full-analysis.pdf">Multipage full analysis</a> · <a href="summary.json">Complete analysis JSON</a> · <a href="telemetry.csv">Every-record telemetry CSV</a> · <a href="feature-telemetry/index.html">All telemetry and feature evidence</a> · <a href="bundle-manifest.json">Input/output hashes</a></p><img src="telemetry.png"><section><h2>Failure findings and fixes</h2><ul>'
            + ''.join('<li>' + esc(x) + '</li>' for x in report['findings'])
            + '</ul></section>'
            + synthesis_section(report.get('synthesis') or {}, stage)
            + sections
            + ''.join(
                f'<section><h2>Retained rejected IQ / phase</h2><p>{esc(r["evidence_class"])}: {esc(r["rejection_reason"])}. {esc(r["sample_scope"])}. Metrics: {esc(r["metrics_origin"])}. {esc(r["phase_scope"])}</p><img src="{r["plot"]}"></section>'
                for r in rejected
            )
            + '<section><h2>Limits</h2><ul>'
            + ''.join('<li>' + esc(x) + '</li>' for x in report['limits'])
            + '</ul></section>',
            encoding='utf-8',
        )
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('output')
    p.add_argument('sessions', nargs='+')
    a = p.parse_args()
    failure = Path(a.output).absolute().with_name(Path(a.output).name + '-failure.txt')
    try:
        r = generate(a.output, a.sessions)
    except Exception:
        failure.parent.mkdir(parents=True, exist_ok=True)
        failure.write_text(traceback.format_exc(), encoding='utf-8')
        raise
    failure.unlink(missing_ok=True)
    print(json.dumps({k: r[k] for k in ('records', 'spectral_bins', 'credited_scan_s', 'rf_dwell_s')}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
