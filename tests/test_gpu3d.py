"""Shared GPU renderer and Orbit theatre: math, model data and wiring. Shaders run in a browser, not here."""

import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest

from soapypower import meta_report
from tests.test_gui_horizon import get, server  # noqa: F401

WEB = Path(__file__).resolve().parents[1] / 'soapypower/web'


def node(code):
    if not shutil.which('node'):
        pytest.skip('needs node')
    source = (WEB / 'gpu3d.js').read_text(encoding='utf-8')
    # on stdin: Windows limits the length of a command line
    return json.loads(
        subprocess.check_output(
            ['node', '-'], input=source + '\nconst M=Gpu3D.math;' + code, text=True, encoding='utf-8'
        )
    )


def test_camera_projection_and_its_inverse_agree():
    out = node(
        """const vp=M.mul(M.perspective(.8,1.5,.1,50,-.2,.1),M.lookAt([3,2,1],[0,0,0],[0,0,1])),p=[.3,-.4,.2];
        const [x,y,w]=M.project(vp,p,900,600),i=M.invert(vp),c=[0,1,2,3].map(r=>vp[r]*p[0]+vp[4+r]*p[1]+vp[8+r]*p[2]+vp[12+r]);
        const b=[0,1,2,3].map(r=>i[r]*c[0]+i[4+r]*c[1]+i[8+r]*c[2]+i[12+r]*c[3]);
        console.log(JSON.stringify({centre:M.project(vp,[0,0,0],900,600),back:b.slice(0,3).map(v=>v/b[3]),behind:M.project(vp,[9,6,3],900,600),x,y}))"""
    )
    assert out['centre'][:2] == pytest.approx([450 * 0.8, 300 * 0.9], abs=0.01)  # shifted left and up
    assert out['back'] == pytest.approx([0.3, -0.4, 0.2], abs=1e-3) and out['behind'] is None


def test_every_spacecraft_becomes_a_closed_mesh_of_unit_size():
    data = (WEB / 'satmodel.json').read_text(encoding='utf-8')
    out = node(
        f"""const D={data};console.log(JSON.stringify(Object.keys(D.classes).map(c=>{{const v=Gpu3D.craftData(c,D);let m=0,n=0,out=0;
        for(let i=0;i<v.length;i+=12){{for(let a=0;a<3;a++)m=Math.max(m,Math.abs(v[i+a]));n=Math.max(n,Math.abs(Math.hypot(v[i+3],v[i+4],v[i+5])-1));}}
        return [c,D.classes[c].parts.length,v.length,m,n]}})))"""
    )
    for name, parts, size, extent, normal in out:
        assert size == parts * 6 * 6 * 12, name
        assert extent == pytest.approx(1, abs=1e-6) and normal < 1e-6, name


def test_shader_powers_never_see_a_negative_base():
    # Apple GPUs return NaN there, and bloom spreads it over the picture; software renderers hide it
    safe = r'(?:clamp\(|max\(|length\(|noise\(|(?:c|h|s|1\.-y),)'  # bases already limited to zero and up
    for name in ('gpu3d.js', 'observatory/viewer.js'):
        source = (WEB / name).read_text(encoding='utf-8')
        found = re.findall(r'(?<![.\w])pow\((?!' + safe + r').{0,40}', source)
        assert not found, (name, found)


def test_theatre_uses_only_elements_that_exist_and_says_what_is_drawn():
    script, page = (WEB / 'theatre.js').read_text(encoding='utf-8'), (WEB / 'index.html').read_text(encoding='utf-8')
    for name in set(re.findall(r"node\('([\w-]+)'\)", script)) | set(re.findall(r"chips\('([\w-]+)'", script)):
        assert f'id="{name}"' in page, name
    assert page.index('/gpu3d.js') < page.index('/satmodel.js') < page.index('/theatre.js')
    assert 'SGP4 predictions' in page and 'generic shapes' in page
    # a view, not a control surface: it reads cached data and posts nothing
    assert 'POST' not in script and 'request(' not in script


def test_theatre_files_are_served_and_the_meta_page_carries_the_renderer(server):  # noqa: F811
    _, url = server
    for name in ('gpu3d.js', 'theatre.js'):
        assert get(f'{url}/{name}').status == 200
    html = meta_report.page({'a': 1})
    assert 'globalThis.Gpu3D' in html and html.index('globalThis.Gpu3D') < html.index('globalThis.SatModel')
