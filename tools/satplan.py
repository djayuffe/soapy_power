#!/usr/bin/env python3
"""DC-free hop plans for satellite bands (B200, bins 4096 x rate: 244 Hz at every rate).

  satplan.py PRESET|custom|BANDS.json OUT_bands.json [--rate MSPS] [--dither KHZ] [--bands SPEC]
      writes bands.json and prints the centres
  satplan.py --summary PRESET|custom [--rate MSPS] [--dither KHZ] [--bands SPEC] [--seconds S] [--dwell S]
      prints the plan, per-band LO coverage and the cost estimate as JSON
  satplan.py --need-mb BANDS.json SECONDS [--dwell S] [--gain auto|DB]
      prints the estimated raw data of one acquisition with that plan in MB (run_session.sh disk check)

PRESET: sat, sat-137, sat-435, sat-137-435, sat-full, sat-s, sat-wx, sat-l, sat-amateur, sat-gnss, sat-all. custom: --bands '137-138,435-438'
(MHz; a single frequency means +-50 kHz). --dither: add a shifted grid and repair remaining single-view/DC
intervals for two-LO coverage (RF line vs LO spur). --rate: sample rate in MS/s (default 2); the trusted
half-width scales with it (0.425 x rate). The planning rules are in soapypower/bandplan.py."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from soapypower.bandplan import (  # noqa: E402,F401  (re-exported for tools and tests)
    DC,
    PRESETS,
    USABLE,
    build,
    covered,
    ensure_lo_diversity,
    estimate,
    hops_for,
    plan,
    summary,
)


def option(args, name, default=None):
    if name in args:
        i = args.index(name)
        if i + 1 >= len(args):
            raise ValueError(name + ' needs a value')
        value = args[i + 1]
        del args[i : i + 2]
        return value
    return default


def main():
    a = sys.argv[1:]
    try:
        rate = float(option(a, '--rate', '2'))
        dither = float(option(a, '--dither', '0'))
        spec = option(a, '--bands')
        seconds = float(option(a, '--seconds', '1800'))
        dwell = float(option(a, '--dwell', '0.5'))
        gain = option(a, '--gain', 'auto')
        if '--need-mb' in a:
            a.remove('--need-mb')
            if len(a) != 2:
                raise ValueError('--need-mb BANDS.json SECONDS')
            p = json.loads(Path(a[0]).read_text(encoding='utf-8'))
            print(int(estimate(p, float(a[1]), dwell, gain)['data_bytes'] / 1048576) + 1)
            return 0
        if '--summary' in a:
            a.remove('--summary')
            if len(a) != 1:
                raise ValueError('--summary PRESET|custom')
            print(json.dumps(summary(build(a[0], rate, dither, spec), seconds, dwell, gain), indent=1))
            return 0
        if len(a) < 2:
            print(__doc__)
            for r in (2, 4, 8):
                print(f'{r} MS/s:', ', '.join(f'{k} ({len(build(k, r)["centers_hz"])} hops)' for k in PRESETS))
            return 2
        src, out = a[0], Path(a[1])
        if src in PRESETS or src == 'custom':
            p = build(src, rate, dither, spec)
        else:
            bands = [
                (b['name'], b['lo_hz'], b['hi_hz']) for b in json.loads(Path(src).read_text(encoding='utf-8'))['bands']
            ]
            p = plan(bands, usable=0.425 * rate * 1e6)
            p['preset'] = 'custom'
            if dither:
                d = dither * 1e3
                p['centers_hz'] = sorted(set(p['centers_hz'] + [round((c + d) / 1e3) * 1e3 for c in p['centers_hz']]))
                p['dither_hz'] = d
                p = ensure_lo_diversity(p)
            p['sample_rate_hz'] = rate * 1e6
            p['bins'] = int(round(4096 * rate))
    except (ValueError, KeyError, OSError) as error:
        print('satplan: ' + str(error), file=sys.stderr)
        return 2
    out.write_text(json.dumps(p, indent=1), encoding='utf-8')
    print(','.join(f'{c / 1e6:.6f}M' for c in p['centers_hz']))
    return 0


if __name__ == '__main__':
    sys.exit(main())
