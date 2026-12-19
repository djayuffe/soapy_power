"""Receiver scan plans and their cost: DC-free satellite hop plans, range hop scans, and estimates.

No SDR access; used by tools/satplan.py (run_session.sh), the browser workspace (plan preview, request
validation) and the superscan report (plan and coverage page).

Satellite plans (superscan). At sample rate R a hop at centre c is trusted on [c - u, c - dc] and
[c + dc, c + u] with u = 0.425 R (0.85 MHz at 2 MS/s, measured flat to -1 dB at 0.91 MHz) and dc = 100 kHz.
A band no wider than u - dc gets one hop with the band in its upper window; wider bands get N >= 2 hops
spaced u - dc apart starting at lo + u, so every hop's DC gap falls in a neighbour's window and no bin of
interest is read within dc of an LO. A dither adds a second grid shifted by the dither and then repairs
every remaining single-view interval (also the shifted grid's own DC holes), so each band frequency is
seen from two LOs: an RF line stays put, an LO-relative spur moves.

Range hop scans (hopscan) use soapy_power's own planner: -f LO:HI with -o 25 hops by 0.75 R.

Estimates are calibrated on this receiver: 2,740 records in 1,800 s at 2 MS/s with 0.5 s dwell, i.e.
0.657 s per hop (0.157 s retune, settle and write overhead), and 194,690 bytes per 8,192-bin JSON record
(23.77 bytes per bin). A range hop scan polls no RF state and measured 0.60 s per hop (0.10 s overhead).
The browser workspace refines the superscan figures from completed sessions."""

import bisect
from decimal import Decimal
import math
import re

USABLE, DC = 850e3, 100e3
MIN_HZ, MAX_HZ = 70e6, 6000e6  # B200 / B200mini tuning range
RATES = (2, 4, 8)
DWELLS = ('0.25', '0.5', '1', '2')
HOP_OVERHEAD_S = 0.157
HOPSCAN_OVERHEAD_S = 0.10  # measured: 993 records in 596 s at 2 MS/s, 0.5 s dwell, 140-150 MHz (no RF-state polling)
BYTES_PER_BIN = 23.77
MAX_HOPS = 4000
MAX_CUSTOM_BANDS = 24
MAX_CUSTOM_SPAN_HZ = 1000e6
SINGLE_FREQUENCY_HALFWIDTH_HZ = 50e3
GAIN_STEPS = (30, 40, 50, 60, 70, 76)  # automatic gain calibration sweeps (run_session.sh)

_VHF_WX = ('VHF 137-138 MHz (weather sats, Orbcomm, CubeSat)', 137.0e6, 138.0e6)
_L_MET = ('L 1690-1710 MHz (meteorological satellites: HRPT, AHRPT, HRIT, LRIT)', 1690.0e6, 1710.0e6)
_L_MSS = ('L 1525-1559 MHz (mobile-satellite downlinks)', 1525.0e6, 1559.0e6)
_L_IRIDIUM = ('L 1616-1626.5 MHz (Iridium)', 1616.0e6, 1626.5e6)
_S_RESEARCH = ('S 2200-2290 MHz (space research / EESS downlinks)', 2200.0e6, 2290.0e6)
_S_AMATEUR = ('S 2400-2450 MHz (amateur satellite S-band)', 2400.0e6, 2450.0e6)
_VHF_AMSAT = ('VHF 145.8-146.0 MHz (amateur satellite)', 145.8e6, 146.0e6)
_UHF_AMSAT = ('UHF 435-438 MHz (amateur satellite)', 435.0e6, 438.0e6)
_SAT_FULL = [
    _VHF_WX,
    ('VHF 144-146 MHz (2 m incl. satellite sub-band)', 144.0e6, 146.0e6),
    ('UHF 399.9-403 MHz (space operation / research, commercial CubeSats)', 399.9e6, 403.0e6),
    ('UHF 430-440 MHz (70 cm incl. 435-438 satellite sub-band)', 430.0e6, 440.0e6),
]
# Guarded edges retain Doppler-shifted signals near nominal allocation boundaries.
FOCUSED_TARGETS = {
    'sat-137': [_VHF_WX],
    'sat-435': [_UHF_AMSAT],
    'sat-137-435': [_VHF_WX, _UHF_AMSAT],
}
FOCUSED_DEFAULTS = dict(rate_msps=4, dither_khz=300, dwell_s=0.25, gain='auto')
EDGE_GUARD_HZ = 25000
PRESETS = {
    'sat': [_VHF_WX, _VHF_AMSAT, _UHF_AMSAT],
    'sat-full': _SAT_FULL,
    'sat-s': [_S_RESEARCH, _S_AMATEUR],
    'sat-wx': [_VHF_WX, _L_MET],
    'sat-l': [_L_MSS, _L_IRIDIUM, _L_MET],
    'sat-amateur': [_VHF_AMSAT, _UHF_AMSAT, _S_AMATEUR],
    'sat-gnss': [
        ('L 1164-1240 MHz (GNSS L5/E5/B2, L2/G2; below the noise floor without gain)', 1164.0e6, 1240.0e6),
        ('L 1559-1610 MHz (GNSS L1/E1/B1/G1; below the noise floor without gain)', 1559.0e6, 1610.0e6),
    ],
    'sat-all': _SAT_FULL + [_L_MSS, _L_IRIDIUM, _L_MET, _S_RESEARCH, _S_AMATEUR],
}
PRESETS.update(
    {
        name: [(label + ' + 25 kHz edge guards', lo - EDGE_GUARD_HZ, hi + EDGE_GUARD_HZ) for label, lo, hi in bands]
        for name, bands in FOCUSED_TARGETS.items()
    }
)
LABELS = {
    'sat-137': '137–138 MHz focused · 25 kHz edge guards',
    'sat-435': '435–438 MHz focused · 25 kHz edge guards',
    'sat-137-435': '137 + 435–438 MHz interleaved · 25 kHz edge guards',
    'sat-full': 'VHF + UHF satellite bands',
    'sat': 'Narrow satellite plan (137, 145.8, 435 MHz)',
    'sat-s': 'S-band downlinks (2200-2290, 2400-2450 MHz)',
    'sat-wx': 'Weather satellites (137 MHz APT/LRPT + 1.7 GHz HRPT)',
    'sat-l': 'L-band downlinks (MSS, Iridium, met-sat)',
    'sat-amateur': 'Amateur satellite (2 m, 70 cm, 13 cm)',
    'sat-gnss': 'GNSS L-band (RFI survey)',
    'sat-all': 'All satellite bands (VHF, UHF, L, S)',
    'custom': 'Custom bands',
}
PLANS = tuple(PRESETS) + ('custom',)


def hops_for(lo, hi, usable=USABLE, dc=DC):
    w, step = hi - lo, usable - dc
    if w <= step:
        return [lo - dc]
    n = max(2, math.ceil((w - 2 * usable) / step) + 1)
    return [lo + usable + k * step for k in range(n)]


def covered(f, centers, usable=USABLE, dc=DC):
    return any(dc <= abs(f - c) <= usable for c in centers)


def views_at(f, centers, usable, dc):
    """LO views of f; centers sorted. Same closed-interval test as covered(), on the few nearby centres only."""
    i, j = bisect.bisect_left(centers, f - usable - 1.0), bisect.bisect_right(centers, f + usable + 1.0)
    return sum(dc <= abs(f - c) <= usable for c in centers[i:j])


def _probes(centers, lo, hi, usable, dc):
    """Every window edge inside [lo, hi] and the midpoint of every interval between them: the view count is
    constant on each open interval, so these points decide every frequency of the band exactly."""
    edges = sorted({lo, hi} | {v for c in centers for v in (c - usable, c - dc, c + dc, c + usable) if lo < v < hi})
    return edges, [(a + b) / 2 for a, b in zip(edges, edges[1:])]


def view_profile(centers, lo, hi, usable=USABLE, dc=DC):
    """[(start_hz, stop_hz, views)] covering [lo, hi]: the exact number of trusted LO views per interval."""
    centers = sorted(centers)
    edges, mids = _probes(centers, lo, hi, usable, dc)
    out = []
    for (a, b), m in zip(zip(edges, edges[1:]), mids):
        k = views_at(m, centers, usable, dc)
        if out and out[-1][2] == k:
            out[-1] = (out[-1][0], b, k)
        else:
            out.append((a, b, k))
    return out


def plan(bands, usable=USABLE, dc=DC):
    bands = sorted(bands, key=lambda b: b[1])
    merged = []
    for name, lo, hi in bands:  # merge overlapping bands
        if merged and lo <= merged[-1][2]:
            merged[-1] = (merged[-1][0] + ' + ' + name, merged[-1][1], max(hi, merged[-1][2]))
        else:
            merged.append((name, lo, hi))
    centers = []
    for _, lo, hi in merged:  # place hops for the band widened to the 1 kHz grid the centres are rounded to
        edges = math.floor(lo / 1e3) * 1e3, math.ceil(hi / 1e3) * 1e3
        centers += [round(c / 1e3) * 1e3 for c in hops_for(*edges, usable, dc)]
    centers = sorted(set(centers))
    for name, lo, hi in merged:  # self-check: every frequency of every band covered (exact, interval edges)
        edges, mids = _probes(centers, lo, hi, usable, dc)
        bad = next((f for f in sorted(edges + mids) if not views_at(f, centers, usable, dc)), None)
        if bad is not None:
            raise ValueError(f'plan leaves {name} uncovered at {bad / 1e6:.4f} MHz')
    return dict(
        dc_exclude_hz=dc,
        usable_halfwidth_hz=usable,
        centers_hz=centers,
        bands=[dict(name=n, lo_hz=lo, hi_hz=hi) for n, lo, hi in merged],
    )


def ensure_lo_diversity(p, minimum=2):
    """Repair continuous single-view intervals, including shifted-grid DC holes."""
    centers = list(p['centers_hz'])
    original = set(centers)
    u = p['usable_halfwidth_hz']
    dc = p['dc_exclude_hz']
    if not 0 < dc < u:
        raise ValueError('usable bandwidth must exceed positive DC exclusion')
    for _ in range(10000):
        missing = None
        ordered = sorted(centers)
        for band in p['bands']:
            edges, mids = _probes(ordered, band['lo_hz'], band['hi_hz'], u, dc)
            missing = next((f for f in edges + mids if views_at(f, ordered, u, dc) < minimum), None)
            if missing is not None:
                break
        if missing is None:
            p['centers_hz'] = sorted(centers)
            p['minimum_lo_views'] = minimum
            p['lo_diversity_repairs_hz'] = sorted(set(centers) - original)
            return p
        center = round((missing - (u + dc) / 2) / 1000) * 1000
        while center in centers:
            center -= 1000
        if not dc <= abs(missing - center) <= u:
            raise ValueError('cannot repair LO diversity at this bandwidth')
        centers.append(center)
    raise ValueError('LO diversity repair budget exceeded')


def _mhz(text):
    if not re.fullmatch(r'\d{1,4}(?:\.\d{1,6})?', text):
        raise ValueError('frequencies are MHz with at most six decimals: ' + text)
    return float(int(Decimal(text) * 1000000))  # exact whole hertz: band edges meet LO windows exactly


def parse_spec(text):
    """'137-138, 400.15-401.5, 1698' -> [(name, lo_hz, hi_hz)]. MHz; a single frequency means +-50 kHz.
    Separators: comma, semicolon or whitespace; '-' or an en dash between the edges."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError('enter at least one band, e.g. 137-138, 435-438')
    if len(text) > 400 or not re.fullmatch(r'[0-9.,;\s–-]+', text):
        raise ValueError('bands: MHz ranges such as 137-138, 435-438 (digits, . , ; - only)')
    parts = [x for x in re.split(r'[,;\s]+', text.replace('–', '-').replace(' - ', '-').strip()) if x]
    if len(parts) > MAX_CUSTOM_BANDS:
        raise ValueError(f'at most {MAX_CUSTOM_BANDS} bands')
    out = []
    for part in parts:
        edges = part.split('-')
        if len(edges) == 1:
            f = _mhz(edges[0])
            lo, hi = f - SINGLE_FREQUENCY_HALFWIDTH_HZ, f + SINGLE_FREQUENCY_HALFWIDTH_HZ
        elif len(edges) == 2:
            lo, hi = _mhz(edges[0]), _mhz(edges[1])
        else:
            raise ValueError('band ' + part + ': use LO-HI in MHz')
        if not lo < hi:
            raise ValueError(f'band {part}: the upper edge must be above the lower edge')
        if hi - lo < 1e3:
            raise ValueError(f'band {part}: at least 1 kHz wide')
        if lo < MIN_HZ or hi > MAX_HZ:
            raise ValueError(f'band {part}: the B200 tunes {MIN_HZ / 1e6:.0f}-{MAX_HZ / 1e6:.0f} MHz')
        out.append((f'Custom {lo / 1e6:.4f}-{hi / 1e6:.4f} MHz', lo, hi))
    if sum(hi - lo for _, lo, hi in out) > MAX_CUSTOM_SPAN_HZ:
        raise ValueError(f'custom bands span more than {MAX_CUSTOM_SPAN_HZ / 1e6:.0f} MHz in total')
    return out


def spec_text(bands):
    """Canonical custom-band text for request files and reports."""
    text = lambda hz: f'{hz / 1e6:.6f}'.rstrip('0').rstrip('.')  # noqa: E731  (exact: edges are whole hertz)
    return ','.join(f'{text(lo)}-{text(hi)}' for _, lo, hi in bands)


def resolve(name, spec=None):
    if name == 'custom':
        return parse_spec(spec)
    if spec not in (None, ''):
        raise ValueError('custom bands need the custom plan')
    if name not in PRESETS:
        raise ValueError('unknown band plan ' + str(name))
    return list(PRESETS[name])


def number_rate(rate):
    rate = float(rate)
    if rate not in RATES:
        raise ValueError('sample rate must be 2, 4 or 8 MS/s')
    return int(rate)


def build(name='sat-full', rate=2, dither_khz=0, spec=None):
    """The bands.json plan run_session.sh writes for a superscan request."""
    rate = number_rate(rate)
    if not isinstance(dither_khz, (int, float)) or isinstance(dither_khz, bool) or not 0 <= dither_khz <= 9999:
        raise ValueError('LO dither must be 0-9999 kHz')
    bands = resolve(name, spec)
    p = plan(bands, usable=0.425 * rate * 1e6)
    p['preset'] = name
    if name in FOCUSED_TARGETS:
        p['target_bands'] = [dict(name=n, lo_hz=lo, hi_hz=hi) for n, lo, hi in FOCUSED_TARGETS[name]]
        p['edge_guard_hz'] = EDGE_GUARD_HZ
    if name == 'custom':
        p['spec'] = spec_text(bands)
    if dither_khz:
        dith = float(dither_khz) * 1e3
        p['centers_hz'] = sorted(set(p['centers_hz'] + [round((c + dith) / 1e3) * 1e3 for c in p['centers_hz']]))
        p['dither_hz'] = dith
        p = ensure_lo_diversity(p)
    if len(p['centers_hz']) > MAX_HOPS:
        raise ValueError(
            f'plan needs {len(p["centers_hz"])} hops (limit {MAX_HOPS}): narrow the bands, drop the dither or raise the rate'
        )
    p['sample_rate_hz'] = rate * 1e6
    p['bins'] = int(round(4096 * rate))
    return p


def parse_range(text):
    """'140-150' (MHz) -> (lo_hz, hi_hz) for a range hop scan."""
    if not isinstance(text, str) or not re.fullmatch(r'\d{2,4}(?:\.\d{1,3})?-\d{2,4}(?:\.\d{1,3})?', text):
        raise ValueError('hop-scan range: LO-HI in MHz, e.g. 140-150')
    lo, hi = (float(int(Decimal(x) * 1000000)) for x in text.split('-'))
    if not MIN_HZ <= lo < hi <= MAX_HZ:
        raise ValueError(f'hop-scan range must lie within {MIN_HZ / 1e6:.0f}-{MAX_HZ / 1e6:.0f} MHz with LO < HI')
    if hi - lo < 0.1e6:
        raise ValueError('hop-scan range: at least 0.1 MHz')
    return lo, hi


def range_slug(text):
    """Raw-file stem for a hop-scan range: 140-150 -> scan_140_150 (the historical name), 137.5-138 -> scan_137p5_138."""
    lo, hi = text.split('-')
    return 'scan_{}_{}'.format(*(f'{float(x):g}'.replace('.', 'p') for x in (lo, hi)))


def hopscan_plan(text='140-150', rate=2):
    """soapy_power's freq_plan for -f LO:HI -r RATE -b 4096*RATE -o 25 (overlap 25 %, no crop)."""
    rate = number_rate(rate)
    lo, hi = parse_range(text)
    bins = 4096 * rate
    removed = 2 * round(0.25 * bins / 2)
    hop = (bins - removed) * (rate * 1e6 / bins)
    hops = math.ceil((hi - lo) / hop) if hi - lo >= hop else 1
    first = lo + (bins // 2 - removed // 2) * (rate * 1e6 / bins) if hops > 1 else (lo + hi) / 2
    if hops > MAX_HOPS:
        raise ValueError(f'range needs {hops} hops (limit {MAX_HOPS}): narrow it or raise the rate')
    return dict(
        kind='hopscan',
        range=text,
        bands=[dict(name=f'{lo / 1e6:g}-{hi / 1e6:g} MHz hop scan', lo_hz=lo, hi_hz=hi)],
        centers_hz=[first + k * hop for k in range(hops)],
        hop_size_hz=hop,
        sample_rate_hz=rate * 1e6,
        bins=bins,
        raw_file=range_slug(text) + '.jsonl.gz',
    )


def band_views(p):
    """Per band: exact share of the band seen from 0, 1 and >= 2 LOs, and the hops that serve it."""
    u, dc, centers = p.get('usable_halfwidth_hz'), p.get('dc_exclude_hz'), sorted(p['centers_hz'])
    out = []
    for b in p['bands']:
        lo, hi = b['lo_hz'], b['hi_hz']
        row = dict(name=b['name'], lo_hz=lo, hi_hz=hi, width_hz=hi - lo)
        if u is None or dc is None:
            row['hops'] = sum(lo - 0.5 * p['sample_rate_hz'] < c < hi + 0.5 * p['sample_rate_hz'] for c in centers)
            out.append(row)
            continue
        prof = view_profile(centers, lo, hi, u, dc)
        width = max(hi - lo, 1.0)
        share = lambda test: sum(b_ - a_ for a_, b_, k in prof if test(k)) / width  # noqa: E731
        row.update(
            hops=sum(c - u < hi and c + u > lo for c in centers),
            min_views=min(k for _, _, k in prof),
            max_views=max(k for _, _, k in prof),
            uncovered_pct=100 * share(lambda k: k == 0),
            single_view_pct=100 * share(lambda k: k == 1),
            two_view_pct=100 * share(lambda k: k >= 2),
        )
        out.append(row)
    return out


def estimate(p, seconds, dwell_s=0.5, gain='auto', overhead_s=None, bytes_per_bin=BYTES_PER_BIN):
    """Sweep period, records, raw data and wall time of one acquisition with plan p."""
    if overhead_s is None:
        overhead_s = HOPSCAN_OVERHEAD_S if p.get('kind') == 'hopscan' else HOP_OVERHEAD_S
    hops = len(p['centers_hz'])
    hop_s = float(dwell_s) + overhead_s
    record_bytes = bytes_per_bin * p['bins']
    sweep_s = hops * hop_s
    records = int(seconds / hop_s)
    calibration_s = pilot_s = 0.0
    extra_records = 0
    if p.get('kind') != 'hopscan':
        if gain == 'auto':
            calibration_s = len(GAIN_STEPS) * (sweep_s + 4)  # one sweep per gain plus device reopen
            extra_records += len(GAIN_STEPS) * hops
        if p['sample_rate_hz'] > 2e6:
            pilot_s = 34.0
            extra_records += int(30 / hop_s)
    data = (records + extra_records) * record_bytes
    return dict(
        hops=hops,
        hop_s=hop_s,
        sweep_s=sweep_s,
        sweeps=seconds / sweep_s if sweep_s else 0,
        revisits_per_hour=3600 / sweep_s if sweep_s else 0,
        records=records,
        record_bytes=record_bytes,
        data_bytes=data,
        calibration_s=calibration_s,
        pilot_s=pilot_s,
        wall_s=seconds + 45 + calibration_s + pilot_s,
        resolution_hz=p['sample_rate_hz'] / p['bins'],
    )


def summary(p, seconds, dwell_s=0.5, gain='auto', **calibration):
    """Plan, coverage and cost in one JSON-ready dict (browser preview, request checks, reports)."""
    views = band_views(p)
    est = estimate(p, seconds, dwell_s, gain, **calibration)
    notes = []
    if est['sweeps'] < 2:
        notes.append(
            f'One sweep takes {est["sweep_s"]:.0f} s: the run sees each band only {est["sweeps"]:.1f} times. '
            'Raise the sample rate, drop the dither or narrow the plan for faster revisits.'
        )
    elif est['sweep_s'] > 60:
        notes.append(
            f'Each band is revisited every {est["sweep_s"]:.0f} s; a LEO pass (about 10 min) gets '
            f'{600 / est["sweep_s"]:.0f} looks. Doppler tracking needs about 8.'
        )
    if any(v.get('min_views', 2) < 2 for v in views) and p.get('kind') != 'hopscan' and p.get('dither_hz'):
        notes.append('Some band frequencies are seen from one LO only.')
    if p.get('kind') != 'hopscan' and not p.get('dither_hz'):
        notes.append('No LO dither: a line cannot be told from an LO-relative spur by a second view.')
    return dict(
        plan=p.get('preset') or p.get('kind'),
        label=LABELS.get(p.get('preset'), p['bands'][0]['name'] if p.get('kind') == 'hopscan' else p.get('preset')),
        spec=p.get('spec') or p.get('range'),
        target_bands=p.get('target_bands'),
        edge_guard_hz=p.get('edge_guard_hz', 0),
        sample_rate_hz=p['sample_rate_hz'],
        bins=p['bins'],
        dither_hz=p.get('dither_hz', 0),
        dc_exclude_hz=p.get('dc_exclude_hz'),
        usable_halfwidth_hz=p.get('usable_halfwidth_hz') or (p.get('hop_size_hz', 0) / 2),
        centers_hz=p['centers_hz'],
        bands=views,
        covered_hz=sum(v['width_hz'] for v in views),
        estimate=est,
        notes=notes,
    )
