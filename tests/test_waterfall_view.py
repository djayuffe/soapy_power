"""Universal waterfall: shared viewer module, per-session band listing, /api/waterfalls and the console view."""

import base64
import gzip
import json
from pathlib import Path
import re

import numpy as np
import pytest

from soapypower import waterfall_view as wv
from tests.test_gui_horizon import get, gui, server  # noqa: F401
from tests.test_gui_realtime import run_js

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / 'soapypower' / 'web'
NAME = 'superscan-20261122-131207'
LUTS = {k: list(range(768)) for k in ('inferno', 'viridis', 'magma', 'gray')}


def meta(title='VHF 137-138 MHz (weather sats, Orbcomm, CubeSat)', rows=4, cols=6, f0=137.0, **extra):
    base = dict(
        title=title, tag='t', start='2026-11-22 17:01:52 UTC', rows=rows, cols=cols, f0=f0, step=0.000244140625,
        keep=cols, nh=1, T=[[float(i)] for i in range(rows)], qlo=-2.0, qstep=0.025, qlin=240, qtop=0.4, luts=LUTS,
        span=60.0, records=10, unit='dB', cands=[{'f': 137.1}], events=[], tracks=[{'kind': 'doppler'}, {'kind': 'predicted'}],
    )
    base.update(extra)
    return base


def test_template_has_the_three_placeholders_and_no_band_specific_text():
    tpl = wv.viewer_template()
    for token in ('__META__', '__DATA__', '__TITLE__'):
        assert tpl.count(token) >= 1
    assert '137' not in tpl and 'Orbcomm' not in tpl


def test_render_round_trips_meta_and_data(tmp_path):
    q = np.arange(24, dtype=np.uint8)
    page = wv.write_viewer(tmp_path / 's_waterfall_vhf.html', meta(), q.tobytes())
    html = page.read_text(encoding='utf-8')
    assert '__META__' not in html and '__DATA__' not in html and '__TITLE__' not in html
    assert wv.read_meta(page)['title'].startswith('VHF 137-138')
    blob = re.search(r'<script id="data"[^>]*>(.*?)</script>', html, re.S).group(1)
    assert gzip.decompress(base64.b64decode(blob)) == q.tobytes()


def test_hostile_title_cannot_close_the_script_or_inject_markup(tmp_path):
    page = wv.write_viewer(tmp_path / 'x_waterfall_a.html', meta(title='</script><b>x</b> & y'), bytes(24))
    html = page.read_text(encoding='utf-8')
    assert '<b>x</b>' not in html and '<title></script>' not in html
    assert wv.read_meta(page)['title'] == '</script><b>x</b> & y'


def test_bad_meta_or_size_is_rejected():
    with pytest.raises(ValueError):
        wv.render_html(meta(), bytes(5))
    bad = meta(); del bad['luts']
    with pytest.raises(ValueError):
        wv.render_html(bad, bytes(24))
    with pytest.raises(ValueError):
        wv.render_html(meta(rows=0), b'')


def test_listing_is_sorted_contained_and_ignores_other_files(tmp_path):
    folder = tmp_path / 'sess-1'
    (folder / 'analysis').mkdir(parents=True)
    wv.write_viewer(folder / 'analysis/superscan_waterfall_uhf_435_438_mhz.html', meta('UHF 435-438 MHz', f0=435.0), bytes(24))
    wv.write_viewer(folder / 'analysis/superscan_waterfall_vhf_137_138_mhz.html', meta(), bytes(24))
    (folder / 'analysis/not_a_viewer_waterfall.html').write_text('<h1>x</h1>', encoding='utf-8')
    (folder / 'analysis/notes.html').write_text('<h1>x</h1>', encoding='utf-8')
    outside = tmp_path / 'outside'; outside.mkdir()
    wv.write_viewer(outside / 'evil_waterfall.html', meta('evil'), bytes(24))
    try:
        (folder / 'analysis/link_waterfall.html').symlink_to(outside / 'evil_waterfall.html')
    except OSError:
        pass
    rows = wv.list_waterfalls(folder)
    assert [r['slug'] for r in rows] == ['vhf_137_138_mhz', 'uhf_435_438_mhz']
    first = rows[0]
    assert first['f0_mhz'] == 137.0 and 137.0 < first['f1_mhz'] < 137.01 and first['rows'] == 4
    assert first['tracks'] == 1 and first['predicted'] == 1 and first['candidates'] == 1
    assert first['url'] == '/files/sess-1/analysis/superscan_waterfall_vhf_137_138_mhz.html'
    assert all('evil' not in r['title'] for r in rows)
    assert wv.list_waterfalls(tmp_path / 'missing') == []


def test_pages_in_part_folders_are_listed_with_their_part(tmp_path):
    folder = tmp_path / 'sess-2'
    for part in ('part-01', 'part-02'):
        (folder / 'analysis' / part).mkdir(parents=True)
        wv.write_viewer(folder / 'analysis' / part / 'superscan_waterfall_vhf_137_138_mhz.html', meta(), bytes(24))
    rows = wv.list_waterfalls(folder)
    assert [r['part'] for r in rows] == ['part-01', 'part-02'] and len({r['slug'] for r in rows}) == 2
    assert rows[1]['url'] == '/files/sess-2/analysis/part-02/superscan_waterfall_vhf_137_138_mhz.html'


def test_real_published_session_lists_the_vhf_band():
    folder = ROOT / 'docs' / 'results' / NAME
    if not folder.is_dir():
        pytest.skip('published example session not present')
    rows = {r['slug']: r for r in wv.list_waterfalls(folder)}
    assert {'vhf_137_138_mhz', 'uhf_435_438_mhz'} <= set(rows)
    vhf = rows['vhf_137_138_mhz']
    assert vhf['title'].startswith('VHF 137-138 MHz') and vhf['f0_mhz'] == 137.0 and vhf['cols'] > 4000


def test_api_lists_waterfalls_for_a_session_and_refuses_bad_names(server):  # noqa: F811
    control, url = server
    folder = control.sessions / 'sess-w'
    (folder / 'analysis').mkdir(parents=True)
    (folder / 'captures.json').write_text(json.dumps({'status': 'completed', 'captures': []}), encoding='utf-8')
    wv.write_viewer(folder / 'analysis/superscan_waterfall_vhf.html', meta(), bytes(24))
    data = json.loads(get(url + '/api/waterfalls?id=sess-w').read())
    assert data['session'] == 'sess-w' and [w['title'][:7] for w in data['waterfalls']] == ['VHF 137']
    page = get(url + data['waterfalls'][0]['url'])
    assert page.status == 200
    for bad in ('../x', '', 'nope'):
        with pytest.raises(Exception):
            get(url + '/api/waterfalls?id=' + bad)


def test_console_wiring(server):  # noqa: F811
    _, url = server
    html = (WEB / 'index.html').read_text(encoding='utf-8')
    code = (WEB / 'waterfall.js').read_text(encoding='utf-8')
    assert '/waterfall.js' in html and 'data-open-view="waterfall"' in html and 'data-console-view="waterfall"' in html
    for ident in set(re.findall(r"\$\('([\w-]+)'\)", code)):
        assert f'id="{ident}"' in html, ident
    assert get(url + '/waterfall.js').status == 200
    assert "waterfall: [" in (WEB / 'console.js').read_text(encoding='utf-8')
    assert 'web/waterfall/*.html' in (ROOT / 'setup.py').read_text(encoding='utf-8')


def test_tools_write_pages_through_the_shared_module():
    for name in ('hopscan_waterfall.py', 'analyze_superscan.py'):
        src = (ROOT / 'tools' / name).read_text(encoding='utf-8')
        assert 'write_viewer' in src and '__DATA__' not in src


def test_view_helpers_are_pure_and_safe(tmp_path):
    run_js(tmp_path, r'''
const vm=require('vm'),fs=require('fs'),assert=require('assert');
const context={document:undefined,location:{href:'http://127.0.0.1:8765/',origin:'http://127.0.0.1:8765'},URL,decodeURIComponent,encodeURIComponent};
vm.createContext(context);vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context);
const safe=vm.runInContext('waterfallSafeURL',context);
assert.equal(safe('/files/s1/analysis/a_waterfall_x.html','s1'),'/files/s1/analysis/a_waterfall_x.html');
assert.equal(safe('/files/s1/../s2/analysis/x.html','s1'),null);
assert.equal(safe('/files/s2/analysis/x.html','s1'),null);
assert.equal(safe('https://example.com/files/s1/x.html','s1'),null);
assert.equal(safe('/files/s1/%2e%2e/x.html','s1'),null);
assert.equal(safe(null,'s1'),null);
const pick=vm.runInContext('waterfallPick',context);
const rows=[{slug:'a'},{slug:'b'}];
assert.equal(pick(rows,'b').slug,'b');assert.equal(pick(rows,'zzz').slug,'a');assert.equal(pick([],'a'),null);
assert.equal(vm.runInContext("waterfallBand({f0_mhz:137,f1_mhz:138})",context),'137.000–138.000 MHz');
''', 'waterfall.js')


def test_parts_are_listed_by_their_published_link_not_by_generation(tmp_path):
    """Real sessions publish part-NN as a link to a hidden generation folder; superseded generations stay on disk."""
    analysis = tmp_path / NAME / 'analysis'
    for gen in ('generation-old', 'generation-new'):
        folder = analysis / '.part-01-generations' / gen
        folder.mkdir(parents=True)
        wv.write_viewer(folder / 's_waterfall_vhf.html', meta(title=gen), bytes(24))
    try:
        (analysis / 'part-01').symlink_to(Path('.part-01-generations', 'generation-new'), target_is_directory=True)
        (analysis / 'escape').symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        pytest.skip('symlinks unavailable')
    rows = wv.list_waterfalls(tmp_path / NAME)
    assert [(r['part'], r['title'], r['url']) for r in rows] == [('part-01', 'generation-new', f'/files/{NAME}/analysis/part-01/s_waterfall_vhf.html')]
    assert wv.page_path(tmp_path / NAME, rows[0]['url']).is_file()
