import json
from pathlib import Path

from soapypower import satellite_model as model
from test_gui_realtime import run_js

ROOT = Path(__file__).resolve().parents[1]


def test_every_class_is_closed_boxes_with_known_materials():
    d = model.data()
    assert d['default'] in d['classes']
    for name, cls in d['classes'].items():
        assert cls['size_m'] > 0 and cls['parts'], name
        for part in cls['parts']:
            assert part['m'] in d['materials'] and all(v > 0 for v in part['s']) and len(part['c']) == 3
    for rule in d['rules']:
        assert rule['class'] in d['classes']


def test_classification_by_name_and_norad():
    cases = {
        (25544, 'ISS (ZARYA)'): 'station',
        (48274, ''): 'station',
        (33591, 'NOAA 19'): 'weather',
        (57166, 'METEOR-M2 3'): 'weather',
        (44713, 'STARLINK-1007'): 'comms',
        (43017, 'FOX-1D'): 'smallsat',
        (51074, 'SOME CUBESAT'): 'cubesat',
        (99999, ''): 'cubesat',
    }
    for (norad, name), cls in cases.items():
        assert model.classify(norad, name) == cls, (norad, name)


def test_svg_is_self_contained_and_states_it_is_generic():
    out = model.svg(25544, 'ISS (ZARYA)')
    assert out.startswith('<svg') and 'not the actual spacecraft' in out and 'NORAD 25544' in out and '<polygon' in out
    assert 'script' not in out and 'http://www.w3.org/2000/svg' in out
    assert model.svg(1, 'A & B').count('<svg') == 1


def test_python_and_browser_geometry_agree(tmp_path):
    d = model.data()
    expected = {}
    for cls in d['classes']:
        polys, extent = model.polygons(cls, 0.7, 0.45)
        expected[cls] = dict(count=len(polys), extent=extent, first=polys[0]['pts'], depth=[p['depth'] for p in polys][:6],
                             light=[p['light'] for p in polys][:6], materials=[p['material'] for p in polys][:6])
    (tmp_path / 'expected.json').write_text(json.dumps(expected))
    run_js(
        tmp_path,
        (r'''
const EXPECTED_PATH=EXPECTED_PLACEHOLDER;
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const ctx={globalThis:null,fetch:null};ctx.globalThis=ctx;vm.createContext(ctx);
vm.runInContext(fs.readFileSync('soapypower/web/satmodel.js','utf8'),ctx);
const data=JSON.parse(fs.readFileSync('soapypower/web/satmodel.json','utf8')),expected=JSON.parse(fs.readFileSync(EXPECTED_PATH,'utf8'));
const M=ctx.SatModel;
for(const cls of Object.keys(data.classes)){
  const {polys,extent}=M.polygons(cls,0.7,0.45,data),e=expected[cls];
  assert.equal(polys.length,e.count,cls);assert.ok(Math.abs(extent-e.extent)<1e-9,cls);
  polys[0].pts.forEach((p,i)=>p.forEach((v,a)=>assert.ok(Math.abs(v-e.first[i][a])<1e-9,cls)));
  polys.slice(0,6).forEach((p,i)=>{assert.ok(Math.abs(p.depth-e.depth[i])<1e-9);assert.ok(Math.abs(p.light-e.light[i])<1e-9);assert.equal(p.material,e.materials[i]);});
}
assert.equal(M.classify(25544,'ISS (ZARYA)',data),'station');assert.equal(M.classify(1,'',data),'cubesat');
const mesh=M.mesh3d('cubesat',{radial:[0,0,1],centre:[5,6,7],size:2,data});
assert.equal(mesh.type,'mesh3d');assert.equal(mesh.i.length,mesh.facecolor.length);assert.equal(mesh.x.length,mesh.y.length);
assert.ok(Math.max(...mesh.i,...mesh.j,...mesh.k)<mesh.x.length);
const cx=mesh.x.reduce((a,b)=>a+b)/mesh.x.length;assert.ok(Math.abs(cx-5)<0.5);
''').replace('EXPECTED_PLACEHOLDER', json.dumps(str(tmp_path / 'expected.json'))),
        'satmodel.js',
    )
