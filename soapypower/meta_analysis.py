"""Meta-analysis: what every analysed session says together.

Each measured carrier trace is refitted blind against every satellite with a listed downlink near it, using that session's
own frozen elements and observer. The same trace is then fitted again at random wrong times. How often a wrong time fits as
well is the probability that the match is chance, and those probabilities are corrected for the number of traces tested.
Matches are grouped into passes, and the carrier and timing offsets of the passes are pooled with random effects.

Reads published session evidence only: no receiver, no network, and nothing in a session is changed."""
import argparse
import csv
import datetime as dt
import hashlib
import json
import math
import os
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

VERSION = 3
C = 299792458.0
MAX_PPM = 20.0            # listed downlink to fitted carrier: both oscillators together
CONTROLS, ENOUGH = 999, 10  # wrong times per trace; stop early once this many fit as well (Besag and Clifford 1991)
MAX_FIT_POINTS = 60
FDR = 0.05
UNIQUE_RATIO = 1.5        # another satellite within this factor of the best error leaves the match shared
PASS_GAP_S = 1500.0
OUTPUT, STATE, LOCK, CACHE = 'meta-analysis', 'meta-analysis-state.json', '.meta-analysis.lock', '.meta-analysis-cache'


# ------------------------------------------------------------------------------------------------ statistics
def benjamini_hochberg(p):
    """False-discovery-adjusted values, in the order given."""
    order = sorted(range(len(p)), key=lambda i: p[i])
    q, low = [1.0] * len(p), 1.0
    for rank in range(len(p), 0, -1):
        i = order[rank - 1]
        low = min(low, p[i] * len(p) / rank)
        q[i] = low
    return q


def _t975(df):
    table = [12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086]
    return table[df - 1] if df <= len(table) else 1.96 + 2.4 / df


def pool(values, sigmas):
    """Random-effects mean (DerSimonian-Laird) with the Hartung-Knapp interval.

    tau is the spread between studies beyond their own errors; i2 the share of the variation it explains. With one value
    there is no interval, because one value says nothing about how much the next would differ."""
    pairs = [(float(v), max(float(s), 1e-9)) for v, s in zip(values, sigmas) if math.isfinite(v) and s is not None and math.isfinite(s)]
    k = len(pairs)
    if not k:
        return None
    if k == 1:
        return dict(k=1, mean=pairs[0][0], low=None, high=None, tau=None, i2=None)
    w = [1 / s ** 2 for _, s in pairs]
    fixed = sum(a * v for a, (v, _) in zip(w, pairs)) / sum(w)
    Q = sum(a * (v - fixed) ** 2 for a, (v, _) in zip(w, pairs))
    tau2 = max(0.0, (Q - (k - 1)) / (sum(w) - sum(a * a for a in w) / sum(w)))
    r = [1 / (s ** 2 + tau2) for _, s in pairs]
    mean = sum(a * v for a, (v, _) in zip(r, pairs)) / sum(r)
    se = math.sqrt(max(sum(a * (v - mean) ** 2 for a, (v, _) in zip(r, pairs)) / (k - 1) / sum(r), 1 / sum(r) if tau2 == 0 else 0.0))
    half = _t975(k - 1) * se
    return dict(k=k, mean=mean, low=mean - half, high=mean + half, tau=math.sqrt(tau2), i2=max(0.0, (Q - (k - 1)) / Q) if Q > 0 else 0.0)


# ------------------------------------------------------------------------------------------------ one trace
class Orbits:
    """Range rate of many satellites at many times for one observer."""

    def __init__(self, satellites, qth, sd):
        from sgp4.api import Satrec, SatrecArray

        self.np, self.qth, self.sd, self.satellites = __import__('numpy'), qth, sd, satellites
        self.array = SatrecArray([Satrec.twoline2rv(s['l1'], s['l2']) for s in satellites])

    def look(self, t):
        """(elevation deg, range rate m/s), each satellites x times; NaN where propagation fails."""
        np, sd = self.np, self.sd
        jd = t / 86400.0 + 2440587.5
        whole = np.floor(jd)
        err, r, v = self.array.sgp4(whole, jd - whole)
        r, v, th = r * 1e3, v * 1e3, sd._gmst(jd)
        c, s = np.cos(th), np.sin(th)
        x, y = c * r[..., 0] + s * r[..., 1], -s * r[..., 0] + c * r[..., 1]
        vx, vy = c * v[..., 0] + s * v[..., 1] + sd.OMEGA_E * y, -s * v[..., 0] + c * v[..., 1] - sd.OMEGA_E * x
        o = sd.observer_ecef(self.qth['lat_deg'], self.qth['lon_deg'], self.qth.get('alt_m', 0.0))
        dx, dy, dz = x - o[0], y - o[1], r[..., 2] - o[2]
        rng = np.sqrt(dx * dx + dy * dy + dz * dz)
        la, lo = math.radians(self.qth['lat_deg']), math.radians(self.qth['lon_deg'])
        up = (dx * math.cos(la) * math.cos(lo) + dy * math.cos(la) * math.sin(lo) + dz * math.sin(la)) / rng
        el, rate = np.degrees(np.arcsin(np.clip(up, -1, 1))), (dx * vx + dy * vy + dz * v[..., 2]) / rng
        el[err != 0] = np.nan
        rate[err != 0] = np.nan
        return el, rate


def fit(orbits, t, f):
    """RMS of every satellite that was up and whose fitted carrier lies within MAX_PPM of one of its listed downlinks."""
    np = orbits.np
    el, rate = orbits.look(t)
    g = 1 - rate / C
    up = np.isfinite(rate).all(axis=1) & ((el > -1).mean(axis=1) >= .95)
    rms, carrier = np.full(len(g), np.inf), np.full(len(g), np.nan)
    if up.any():
        G = g[up]
        k = G @ f / np.einsum('ij,ij->i', G, G)
        carrier[up], rms[up] = k, np.sqrt(np.mean((f - k[:, None] * G) ** 2, axis=1))
    listed = orbits.listed
    near = np.abs(carrier[:, None] - listed) / listed * 1e6
    near = np.where(np.isfinite(near), near, np.inf)
    column = near.argmin(axis=1)
    rms[near.min(axis=1) > MAX_PPM] = np.inf
    return rms, carrier, listed[np.arange(len(listed)), column]


def candidates(database, sd, median, t0, t1):
    """Satellites with a listed downlink that Doppler and MAX_PPM could bring to this frequency, with usable elements."""
    reach = median * (MAX_PPM + 28) * 1e-6
    out = []
    for s in database.values():
        listed = sorted({x['f_hz'] for x in s['transmitters'] if abs(x['f_hz'] - median) <= reach})
        if listed and sd.eligible_satellite(s) and sd.tle_eligibility(s['l1'], s['l2'], t0, t1).get('eligible'):
            out.append(dict(s, listed=listed))
    return out


def plain(value):
    """JSON-safe copy: numpy scalars become Python numbers and anything not finite becomes None."""
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if hasattr(value, 'item'):
        value = value.item()
    return None if isinstance(value, float) and not math.isfinite(value) else value


def study(trace, database, qth, sd, seed):
    """Blind fit of one trace, its chance probability, and the offsets of the best orbit."""
    import numpy as np
    from soapypower import trace_analysis as ta

    points = np.asarray(trace['points'], float)
    t, f = points.T
    if len(t) > MAX_FIT_POINTS:
        keep = np.unique(np.linspace(0, len(t) - 1, MAX_FIT_POINTS).astype(int))
        t, f = t[keep], f[keep]
    row = {k: trace[k] for k in ('id', 'kind', 'part', 'samples', 'span_s', 'f_median_mhz', 't_start_unix')}
    row.update(label=trace['label'], shift_hz=float(f[-1] - f[0]), scatter_hz=ta.point_scatter(points[:, 0], points[:, 1]))
    pool_ = candidates(database, sd, float(np.median(f)), float(t[0]), float(t[-1]))
    row['tested'] = len(pool_)
    if not pool_:
        return dict(row, p=1.0, controls=0, best=None, reason='no listed downlink near this frequency')
    orbits = Orbits(pool_, qth, sd)
    width = max(len(s['listed']) for s in pool_)
    orbits.listed = np.array([s['listed'] + [np.inf] * (width - len(s['listed'])) for s in pool_])
    orbits.listed[~np.isfinite(orbits.listed)] = 1e15
    rms, carrier, listed = fit(orbits, t, f)
    order = np.argsort(rms)
    best = int(order[0])
    if not np.isfinite(rms[best]):
        return dict(row, p=1.0, controls=0, best=None, reason='no listed satellite was up at the right frequency')
    flat = float(np.std(f))
    if rms[best] > .8 * flat or rms[best] > max(.5 * flat, 2 * (row['scatter_hz'] or 0)):
        # a slow orbit always "fits" a nearly flat line, at wrong times too, so the controls alone would not catch it
        return dict(row, p=1.0, controls=0, best=None, reason='no listed orbit explains the frequency change')
    rng, done, hits, chance = np.random.default_rng(seed), 0, 0, []
    while done < CONTROLS and hits < ENOUGH:
        shift = float(rng.uniform(1500, 86400) * rng.choice((-1, 1)))
        value = float(fit(orbits, t + shift, f)[0].min())
        hits += bool(value <= rms[best])
        chance.append(value)
        done += 1
    s = pool_[best]
    el, az, _, _ = sd.topo(s['l1'], s['l2'], t, qth)
    step = max(1, len(t) // 24)
    shift = ta.timing(sd.topo, s['l1'], s['l2'], t, f, qth, row['scatter_hz'])
    check = sd.tle_eligibility(s['l1'], s['l2'], float(t[0]), float(t[-1]))
    g = 1 - sd.topo(s['l1'], s['l2'], t, qth)[3] / C
    others = [dict(norad=pool_[i]['norad'], name=pool_[i]['name'], rms_hz=float(rms[i])) for i in order[1:6] if np.isfinite(rms[i])]
    finite = sorted(v for v in chance if math.isfinite(v))
    return dict(row, p=hits / done if hits >= ENOUGH else (hits + 1) / (done + 1), controls=done, controls_as_good=hits, chance_median_hz=finite[len(finite) // 2] if len(finite) * 2 > len(chance) else None,
                best=dict(norad=s['norad'], name=s['name'], rms_hz=float(rms[best]), carrier_hz=float(carrier[best]), listed_hz=float(listed[best]),
                          offset_ppm=float((carrier[best] - listed[best]) / listed[best] * 1e6), offset_sigma_ppm=float(max(rms[best], row['scatter_hz'] or 0) / math.sqrt(len(t)) / listed[best] * 1e6),
                          timing=shift, element_age_days=check.get('tle_age_days_at_scan_midpoint'),
                          track=[[round(float(a), 2), round(float(e), 2)] for a, e in zip(az[::step], el[::step])], max_el=float(np.nanmax(el)),
                          residual=[[round(float(x - t[0]), 1), round(float(y), 1)] for x, y in zip(t[::step], (f - carrier[best] * g)[::step])]),
                others=others, ratio=others[0]['rms_hz'] / float(rms[best]) if others and rms[best] > 0 else None)


# ------------------------------------------------------------------------------------------------ all sessions
def sessions_with_evidence(root):
    for folder in sorted(Path(root).glob('*')):
        if folder.is_dir() and not folder.is_symlink() and not folder.name.startswith(('.', 'traceback-')) and (folder / 'reference/qth.json').is_file() and (folder / 'analysis').exists():
            yield folder


def fingerprint(folder, listing):
    digest = hashlib.sha256(json.dumps([VERSION, MAX_PPM, CONTROLS, MAX_FIT_POINTS]).encode())
    for path in ('reference/qth.json', 'reference/satdb/tle.json', 'reference/satdb/transmitters.json', 'reference/satdb/satellites.json'):
        digest.update((folder / path).read_bytes())
    digest.update(json.dumps([[t['id'], t['label'], t['points']] for t in listing['traces']]).encode())
    return digest.hexdigest()


def study_session(folder, sd, cache, progress=lambda n: None):
    from soapypower.gui_jobs import publish
    from soapypower.observed_traces import list_traces

    listing = list_traces(folder)
    key = fingerprint(folder, listing)
    stored = cache / f'{folder.name}.json'
    try:
        old = json.loads(stored.read_text(encoding='utf-8'))
        if old['key'] == key:
            return dict(old, cached=True)
    except (OSError, ValueError, KeyError):
        pass
    qth = sd.validate_qth(json.loads((folder / 'reference/qth.json').read_text(encoding='utf-8')))
    database = sd.load(folder / 'reference/satdb')
    rows = []
    for n, trace in enumerate(listing['traces']):
        if trace['kind'] == 'common-mode drift':          # moved together with other lines: the receiver, not a satellite
            continue
        rows.append(plain(study(trace, database, qth, sd, int(hashlib.sha256((folder.name + trace['id']).encode()).hexdigest()[:8], 16))))
        progress(n + 1)
    value = dict(key=key, session=folder.name, traces=rows, too_short=listing['skipped'], satellites=len(database))
    cache.mkdir(parents=True, exist_ok=True)
    publish(stored, value)
    return dict(value, cached=False)


def _passes(rows):
    """Traces of one satellite within PASS_GAP_S of each other are one pass: one independent observation, not several."""
    out = []
    for r in sorted(rows, key=lambda r: r['t_start_unix']):
        if out and r['session'] == out[-1][-1]['session'] and r['t_start_unix'] - out[-1][-1]['t_start_unix'] <= PASS_GAP_S:
            out[-1].append(r)
        else:
            out.append([r])
    return out


def _pass_row(rows):
    best = [r['best'] for r in rows]
    w = [1 / b['offset_sigma_ppm'] ** 2 for b in best]
    offset = sum(a * b['offset_ppm'] for a, b in zip(w, best)) / sum(w)
    spread = max((abs(b['offset_ppm'] - offset) for b in best), default=0.0)
    firm = [b['timing'] for b in best if (b.get('timing') or {}).get('constrained') and b['timing']['sigma_s']]
    when = None
    if firm:
        a = [1 / x['sigma_s'] ** 2 for x in firm]
        when = dict(offset_s=sum(p * x['offset_s'] for p, x in zip(a, firm)) / sum(a), sigma_s=1 / math.sqrt(sum(a)))
    return dict(session=rows[0]['session'], start_unix=rows[0]['t_start_unix'], traces=[r['id'] for r in rows], offset_ppm=offset, offset_sigma_ppm=max(1 / math.sqrt(sum(w)), spread / math.sqrt(len(rows))),
                timing=when, max_el=max(b['max_el'] for b in best), rms_hz=min(b['rms_hz'] for b in best), listed_hz=best[0]['listed_hz'], element_age_days=best[0]['element_age_days'], p=min(r['p'] for r in rows))


def combine(studies):
    """Grades, passes and pooled offsets from the per-session studies."""
    rows = [dict(r, session=s['session']) for s in studies for r in s['traces']]
    for r, q in zip(rows, benjamini_hochberg([r['p'] for r in rows])):
        r['q'] = q
        r['grade'] = 'untested' if not r['best'] else 'chance' if q > FDR else 'shared' if r['ratio'] is not None and r['ratio'] < UNIQUE_RATIO else 'matched'
        claimed = r['label'].split(' = ', 1)[1].split(' (')[0].strip() if ' = ' in r['label'] else None
        r['report_name'] = claimed
        r['agrees'] = None if not claimed or not r['best'] else claimed.casefold() == r['best']['name'].casefold()
    groups = defaultdict(list)
    for r in rows:
        if r['grade'] == 'matched':
            groups[r['best']['norad']].append(r)
    satellites = []
    for norad, members in groups.items():
        passes = [_pass_row(x) for x in _passes(members)]
        timed = [p['timing'] for p in passes if p['timing']]
        satellites.append(dict(norad=norad, name=members[0]['best']['name'], traces=len(members), passes=passes, sessions=len({p['session'] for p in passes}),
                               offset=pool([p['offset_ppm'] for p in passes], [p['offset_sigma_ppm'] for p in passes]),
                               timing=pool([x['offset_s'] for x in timed], [x['sigma_s'] for x in timed]) if timed else None))
    lines = []                                     # one downlink of one satellite, followed over its passes
    for norad, members in groups.items():
        for listed in sorted({r['best']['listed_hz'] for r in members}):
            seen = [_pass_row(x) for x in _passes([r for r in members if r['best']['listed_hz'] == listed])]
            lines.append(dict(norad=norad, name=members[0]['best']['name'], listed_hz=listed, passes=seen, sessions=len({p['session'] for p in seen}),
                              offset=pool([p['offset_ppm'] for p in seen], [p['offset_sigma_ppm'] for p in seen])))
    lines.sort(key=lambda x: (x['listed_hz'], x['norad']))
    satellites.sort(key=lambda s: (-len(s['passes']), -s['traces'], s['norad']))
    # one value per satellite: a satellite heard ten times must not outvote the others about the receiver
    def level(s):
        o, own = s['offset'], [p['offset_sigma_ppm'] for p in s['passes']]
        return (o['mean'], math.sqrt((o['tau'] or 0) ** 2 / o['k'] + sum(x * x for x in own) / len(own) ** 2))
    pairs = [level(s) for s in satellites]
    clock = pool([p[0] for p in pairs], [p[1] for p in pairs])
    # the same downlink heard again: what changes from pass to pass is the two oscillators, not the listed frequency
    repeats = [[p['offset_ppm'] for p in x['passes']] for x in lines if len(x['passes']) > 1]
    freedom = sum(len(x) - 1 for x in repeats)
    stability = dict(lines=len(repeats), passes=sum(map(len, repeats)), sd_ppm=math.sqrt(sum((v - sum(x) / len(x)) ** 2 for x in repeats for v in x) / freedom)) if freedom else None
    once, twice = (sum(len(s['passes']) == n for s in satellites) for n in (1, 2))
    unseen = once * (once - 1) / (2 * (twice + 1)) if satellites else 0.0     # Chao1, bias-corrected: a lower bound
    timed = [(p['timing']['offset_s'], p['timing']['sigma_s']) for s in satellites for p in s['passes'] if p['timing']]
    per_session = []
    for s in studies:
        mine = [r for r in rows if r['session'] == s['session']]
        good = [p for x in satellites for p in x['passes'] if p['session'] == s['session']]
        per_session.append(dict(session=s['session'], traces=len(mine), too_short=s['too_short'], grades=dict(Counter(r['grade'] for r in mine)), passes=len(good),
                                offset=pool([p['offset_ppm'] for p in good], [p['offset_sigma_ppm'] for p in good])))
    grades = Counter(r['grade'] for r in rows)
    return dict(schema='soapy-meta-analysis-v1', generated_utc=dt.datetime.now(dt.timezone.utc).isoformat(), sessions=per_session, traces=rows, satellites=satellites, lines=lines, clock=clock, stability=stability, coverage=dict(heard=len(satellites), once=once, twice=twice, unseen_at_least=unseen),
                timing=pool([a for a, _ in timed], [b for _, b in timed]) if timed else None,
                totals=dict(sessions=len(studies), traces=len(rows), tested=sum(bool(r['best']) for r in rows), satellites=len(satellites), passes=sum(len(s['passes']) for s in satellites),
                            controls=sum(r['controls'] for r in rows), named=sum(bool(r['report_name']) and r['grade'] == 'matched' for r in rows), disputed=sum(r['agrees'] is False and r['grade'] == 'matched' for r in rows),
                            unsupported=sum(bool(r['report_name']) and r['grade'] in ('chance', 'untested') for r in rows), new=sum(not r['report_name'] and r['grade'] == 'matched' for r in rows), **{k: grades.get(k, 0) for k in ('matched', 'shared', 'chance', 'untested')}),
                method=dict(max_ppm=MAX_PPM, controls=CONTROLS, false_discovery_rate=FDR, unique_ratio=UNIQUE_RATIO, pass_gap_s=PASS_GAP_S),
                limitations=['A match means that this orbit and listed frequency explain the trace far better than wrong times do. It is not a decoded identity.',
                             'Only satellites with a listed downlink in the frozen SatNOGS cache are tested; an unlisted transmitter cannot be found here.',
                             'The clock offset includes the average error of the transmitters. It is the receiver alone only if their errors average to zero.',
                             'The tracker follows the strongest feature. For wide or two-tone signals that can be a sideband several ppm from the carrier.',
                             'Wrong times are drawn within a day of the capture, so co-launched satellites that follow each other closely can share a match.'])


def run(root, only=None):
    from soapypower import external_sources  # noqa: F401  (package import check before any work)
    from soapypower.gui_jobs import publish
    from soapypower.gui_service import file_lock
    from soapypower.meta_report import write
    from soapypower.satellites import backend

    root = Path(root).resolve()
    repo = Path(__file__).resolve().parents[1]
    state = root / STATE
    with file_lock(root / LOCK, blocking=False):
        started = time.time()
        try:
            sd = backend(repo)
            folders = [f for f in sessions_with_evidence(root) if only is None or f.name in only]
            studies, problems = [], []
            for i, folder in enumerate(folders):
                publish(state, dict(state='running', pid=os.getpid(), done=i, total=len(folders), session=folder.name, started_unix=started))
                try:
                    studies.append(study_session(folder, sd, root / CACHE))
                except (OSError, ValueError, KeyError, TypeError) as error:
                    problems.append(dict(session=folder.name, error=f'{type(error).__name__}: {error}'[:200].replace(str(root), 'sessions')))
            if not any(s['traces'] for s in studies):
                raise ValueError('No session has a report with usable traces and a frozen reference yet')
            result = combine(studies)
            result['problems'] = problems
            from tools.report_bundle import bundle

            with bundle(root / OUTPUT / 'analysis', [Path(__file__), Path(__file__).with_name('meta_report.py')]) as out:
                write(result, out)
            publish(state, dict(state='finished', finished_utc=result['generated_utc'], seconds=round(time.time() - started, 1), total=len(folders), reused=sum(s['cached'] for s in studies)))
        except Exception as error:
            publish(state, dict(state='failed', error=str(error).replace(str(root), 'sessions')[:400]))
            raise
    return result


def status(root):
    """What the console shows: the last run, whether a result exists and how many session reports are newer than it."""
    from soapypower.gui_service import file_lock

    root = Path(root)
    try:
        value = json.loads((root / STATE).read_text(encoding='utf-8'))
        value = value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        value = {}
    value = {k: value.get(k) for k in ('state', 'done', 'total', 'session', 'error', 'finished_utc', 'seconds') if k in value}
    if value.get('state') == 'running':
        try:
            with file_lock(root / LOCK, blocking=False):
                value['state'] = 'interrupted'
        except BlockingIOError:
            pass
    page, made = root / OUTPUT / 'analysis/index.html', None
    if page.is_file():
        made = page.stat().st_mtime
        value.update(report=f'/files/{OUTPUT}/analysis/index.html', generated=str(int(made)))
    folders = list(sessions_with_evidence(root))
    newer = 0
    for folder in folders:
        try:
            newer += made is not None and (folder / 'analysis').resolve().stat().st_mtime > made
        except OSError:
            continue
    return dict(dict(state='idle'), **value, available=len(folders), newer=newer)


def start(repo, root, python):
    """Run in its own process; the receiver, the queue and the console stay free."""
    import subprocess
    import threading

    if status(root)['state'] == 'running':
        return dict(state='running')
    with (Path(root) / 'meta-analysis.log').open('ab') as log:
        child = subprocess.Popen([python, '-m', 'soapypower.meta_analysis', '--sessions', str(root)], cwd=repo, env=dict(os.environ, PYTHONPATH=str(repo)),
                                 stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    threading.Thread(target=child.wait, daemon=True).start()
    return dict(state='starting')


def write_csv(result, path):
    with Path(path).open('w', newline='', encoding='utf-8') as stream:
        w = csv.writer(stream)
        w.writerow(['session', 'trace', 'utc', 'MHz', 'kind', 'samples', 'span_s', 'grade', 'p_chance', 'q', 'norad', 'satellite', 'rms_hz', 'runner_up_ratio', 'offset_ppm', 'report_name'])
        for r in result['traces']:
            b = r['best'] or {}
            w.writerow([r['session'], r['id'], dt.datetime.fromtimestamp(r['t_start_unix'], dt.timezone.utc).isoformat(), r['f_median_mhz'], r['kind'], r['samples'], r['span_s'], r['grade'], r['p'], r['q'],
                        b.get('norad'), b.get('name'), b.get('rms_hz'), r.get('ratio'), b.get('offset_ppm'), r['report_name']])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sessions', type=Path, default=Path('sessions'))
    args = parser.parse_args()
    totals = run(args.sessions)['totals']
    print(json.dumps(totals))
    return 0


if __name__ == '__main__':
    sys.exit(main())
