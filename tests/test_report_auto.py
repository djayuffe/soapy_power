import json, subprocess, sys
from pathlib import Path
import pytest

pytestmark = pytest.mark.skipif(sys.platform == 'win32', reason='POSIX-only runner tooling: fcntl locks, symlink publication, process groups')

pytest.importorskip('matplotlib')


def test_report_auto_on_synthetic_waterfall(tmp_path):
    import numpy as np
    rng = np.random.default_rng(1)
    n = 2965; grid = (-134 + rng.normal(0, .3, (6, n))).round(2).tolist()
    grid_on = [[v for v in r] for r in grid]
    for r in grid_on[::2]:
        r[400:410] = [-110.0] * 10
    wf = {'cell_mhz': 2.0, 'start_mhz': 70.0, 'stop_mhz': 6000.0,
          'features-on': {'passes': 6, 't0_s': [0, 12, 24, 36, 48, 60], 'grid': grid_on},
          'features-off': {'passes': 3, 't0_s': [0, 36, 72], 'grid': grid[:3]}}
    (tmp_path / 'waterfall.json').write_text(json.dumps(wf), encoding='utf-8')
    (tmp_path / 'compare.json').write_text(json.dumps({'agreement': {}, 'variants': {}}), encoding='utf-8')
    root = Path(__file__).resolve().parents[1]
    r = subprocess.run([sys.executable, str(root / 'tools' / 'report_auto.py'), str(tmp_path)], capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr
    out = tmp_path / 'report'
    assert (out / 'wf3d_on_fullrange.png').exists() and (out / 'wf3d_off_70-300MHz.png').exists()
    assert (out / 'intermittent.png').exists() and 'error' not in (out / 'status.txt').read_text(encoding='utf-8')
    from pypdf import PdfReader
    pages=len(PdfReader(out/'report.pdf').pages)
    assert json.loads((out/'summary.json').read_text(encoding='utf-8'))['pdf_navigation']['pages']==pages
    assert f'pdf {pages} pages' in (out/'status.txt').read_text(encoding='utf-8')



def test_report_index_lists_animations_and_nested_exports_safely(tmp_path):
    import importlib.util
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / 'tools'))
    spec = importlib.util.spec_from_file_location('report_auto_catalog', root / 'tools/report_auto.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name in ['plot.gif', 'plot.png', 'nested/index.html', 'nested/phase.csv', 'x&".json', '.draft/hidden.png']:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('fixture', encoding='utf-8')
    module.write_index(tmp_path, {'scope': '<measured>'}, False)
    doc = (tmp_path / 'index.html').read_text(encoding='utf-8')
    for name in ['plot.gif', 'nested/index.html', 'nested/phase.csv']:
        assert 'href="' + name + '"' in doc
    assert 'x%26%22.json' in doc and 'x&amp;&quot;.json' in doc
    assert '.draft' not in doc and '&lt;measured&gt;' in doc
    assert 'Raw telemetry is unavailable' in doc
    module.write_index(tmp_path, {'scope': 'again'}, True)
    assert (tmp_path / 'index.html').read_text(encoding='utf-8').count('<h1>') == 1
