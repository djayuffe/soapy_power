"""Session atlas in the receiver console: /api/atlas, the session flag, and the atlas.js helpers (no SDR opened)."""

import importlib.util
import json
import os
from pathlib import Path
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

from test_gui_realtime import run_js

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('local_gui_atlas', ROOT / 'soapypower/gui.py')
gui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gui)
sys.path.insert(0, str(ROOT / 'tools'))
import session_synthesis  # noqa: E402

T0 = 1796000000.0
NAME = 'superscan-20261123-132204'
DATA = dict(
    version=1,
    t0=T0,
    t1=T0 + 3600,
    parts=[dict(n=1, t0=T0, t1=T0 + 3600, gain='PGA 60', gain_db=60.0, step_hz=244.0, rate_hz=2e6, period_s=30.0)],
    bands=[dict(name='UHF 430-440 MHz (test)', lo_hz=430e6, hi_hz=440e6)],
    lines=[dict(part=1, band='UHF 430-440 MHz (test)', t0=T0, t1=T0 + 3600, f_hz=433e6, excess_db=4.0)],
    events=[],
    tracks=[],
    points=[
        dict(
            norad=101,
            name='SAT </script> 101',
            t=T0 + 600,
            f_hz=437e6,
            az=120.0,
            el=40.0,
            range_km=900.0,
            level_db=3.0,
            part=1,
            weak=False,
            doubtful=False,
        )
    ],
    passes=[
        dict(
            norad=101,
            name='SAT 101',
            part=1,
            heard=True,
            t0=T0 + 300,
            t1=T0 + 900,
            step=20.0,
            az=[100.0, 140.0],
            el=[10.0, 50.0],
        )
    ],
    mask=[None] * 72,
)
SUMMARY = dict(
    totals=dict(satellites_heard=1, satellite_points=1),
    sky=dict(samples=10, n=[[1]], k=[[1]], az_edges=[0], el_edges=[0], by_el=[]),
    link=dict(points=1, gain_map_db=[[1]], counts=[[1]]),
    orbits={},
    lines=dict(lines=1),
    pages=['synthesis_1_census.png'],
    files=[],
)


def session(tmp_path, report=True):
    sessions = tmp_path / 'sessions'
    folder = sessions / NAME
    (folder / 'analysis').mkdir(parents=True)
    (folder / 'captures.json').write_text(
        json.dumps({'status': 'completed', 'credited_seconds': 3600, 'captures': []}), encoding='utf-8'
    )
    if report:
        (folder / 'analysis/index.html').write_text('<h1>Report</h1>', encoding='utf-8')
    c = gui.Control(tmp_path, sessions, queue=lambda args: 'test-job')
    return c, folder


def synthesis(folder, json_file=True, html=True):
    out = folder / 'analysis/synthesis'
    out.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(DATA, separators=(',', ':'))
    if json_file:
        (out / 'atlas.json').write_text(raw, encoding='utf-8')
    if html:
        (out / 'atlas.html').write_text(
            session_synthesis.ATLAS.replace('__DATA__', raw.replace('</', '<\\/')), encoding='utf-8'
        )
    (out / 'synthesis.json').write_text(json.dumps(SUMMARY), encoding='utf-8')
    return out


def test_atlas_reply_flag_and_cache(tmp_path):
    c, folder = session(tmp_path)
    out = synthesis(folder)
    item = c.item(folder)
    assert item['atlas'] is True and item['atlas_mtime'] == pytest.approx((out / 'atlas.json').stat().st_mtime)
    body = c.atlas(NAME)
    reply = json.loads(body)
    assert reply['available'] and reply['standalone'] and reply['base'] == f'/files/{NAME}/analysis/synthesis/'
    assert reply['data'] == DATA
    assert reply['summary']['totals']['satellites_heard'] == 1
    assert (
        'n' not in reply['summary']['sky'] and 'gain_map_db' not in reply['summary']['link']
    )  # maps stay in the report
    assert c.atlas(NAME) is body  # encoded once per file signature
    stamp = time.time() + 5
    os.utime(out / 'atlas.json', (stamp, stamp))
    assert c.atlas(NAME) is not body


def test_reports_before_atlas_json_read_the_standalone_page(tmp_path):
    c, folder = session(tmp_path)
    synthesis(folder, json_file=False)
    reply = json.loads(c.atlas(NAME))
    assert reply['available'] and reply['data'] == DATA  # including the escaped '</' in a name
    assert c.item(folder)['atlas'] is True


def test_missing_corrupt_and_escaping_atlas(tmp_path):
    c, folder = session(tmp_path)
    reply = json.loads(c.atlas(NAME))
    assert not reply['available'] and 'generate the report again' in reply['reason']
    assert c.item(folder)['atlas'] is False and c.item(folder)['atlas_mtime'] is None
    (folder / 'analysis/index.html').unlink()
    assert 'No report yet' in json.loads(c.atlas(NAME))['reason']
    out = synthesis(folder, html=False)
    (out / 'atlas.json').write_text('{"t0": "x"', encoding='utf-8')
    reply = json.loads(c.atlas(NAME))
    assert not reply['available'] and 'could not be read' in reply['reason']
    with pytest.raises(ValueError):
        c.atlas('../' + NAME)
    (out / 'atlas.json').unlink()
    (out / 'synthesis.json').unlink()
    out.rmdir()
    outside = tmp_path / 'elsewhere'
    outside.mkdir()
    (outside / 'atlas.json').write_text(json.dumps(DATA), encoding='utf-8')
    try:
        (folder / 'analysis/synthesis').symlink_to(outside)  # a synthesis folder outside the report is not served
    except OSError:  # no symlink privilege (Windows without developer mode)
        return
    assert c.item(folder)['atlas'] is False and not json.loads(c.atlas(NAME))['available']


def test_atlas_over_http(tmp_path):
    c, folder = session(tmp_path)
    synthesis(folder)
    server = gui.Server(('127.0.0.1', 0), c)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = 'http://127.0.0.1:' + str(server.server_port)
    try:
        with urllib.request.urlopen(url + '/api/atlas?id=' + NAME, timeout=5) as reply:
            assert reply.status == 200 and json.load(reply)['data']['t0'] == T0
        with urllib.request.urlopen(url + '/atlas.js', timeout=5) as reply:
            assert b'atlasMath' in reply.read()
        page = urllib.request.urlopen(url + '/', timeout=5).read().decode()
        assert 'src="/atlas.js"' in page and 'id="atlas-panel"' in page and 'id="atlas-nav"' in page
        with urllib.request.urlopen(url + '/files/' + NAME + '/analysis/synthesis/atlas.json', timeout=5) as reply:
            assert reply.status == 200
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(url + '/api/atlas?id=../x', timeout=5)
        assert error.value.code == 404
        with urllib.request.urlopen(url + '/api/state', timeout=5) as reply:
            assert json.load(reply)['sessions'][0]['atlas'] is True
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_atlas_helpers_and_loading(tmp_path):
    reply = json.dumps(
        dict(
            available=True,
            session=NAME,
            base=f'/files/{NAME}/analysis/synthesis/',
            standalone=True,
            data=DATA,
            summary=SUMMARY,
        )
    )
    run_js(
        tmp_path,
        r'''
const vm=require('vm'),fs=require('fs'),assert=require('assert');
const nodes=new Map();function field(id){if(!nodes.has(id))nodes.set(id,{hidden:false,textContent:'',disabled:false});return nodes.get(id);}
const context={finite:v=>typeof v==='number'&&Number.isFinite(v),$:field,put:(id,v)=>{field(id).textContent=v;},format:(v)=>String(v),
 model:{selected:null,state:{sessions:[]}},notify(){},requestAnimationFrame(){},console,AbortController,setImmediate};
context.request=async()=>JSON.parse(REPLY);
vm.createContext(context);vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context);
const M=vm.runInContext('atlasMath',context);
// time window: clamp, zoom about a point, never wider than the run
assert.deepEqual(M.clamp([-50,50],0,1000),[0,100]);
assert.deepEqual(M.clamp([990,1100],0,1000),[890,1000]);
assert.deepEqual(M.clamp([0,5000],0,1000),[0,1000]);
assert.deepEqual(M.zoom([0,1000],.5,250,0,1000),[125,625]);
assert.equal(M.niceStep(3600,8),600);assert.equal(M.niceStep(120,8),15);
// pass position: interpolated, azimuth the short way across north
const pass={t0:0,t1:20,step:10,az:[350,10,30],el:[0,10,20]};
const s=M.at(pass,5);assert.ok(Math.abs(s.az-0)<1e-9||Math.abs(s.az-360)<1e-9);assert.equal(s.el,5);
assert.equal(M.at(pass,25),null);assert.equal(M.at(pass,20).az,30);
// detections into passes, frequencies from text, distance to a segment
assert.deepEqual(M.passes([5000,10,20,1300,1310]),[[10,20],[1300,1310],[5000,5000]]);
assert.equal(M.frequency('437.5'),437.5e6);assert.equal(M.frequency('145800 kHz'),145.8e6);assert.equal(M.frequency('KINEIS'),null);
assert.equal(M.segmentDistance(5,5,0,0,10,0),5);
(async()=>{
 // no atlas: the empty state says why and offers a report for a finished scan
 context.model.selected='superscan-20261123-132204';
 context.model.state.sessions=[{id:'superscan-20261123-132204',status:'completed',report_url:'/files/x/analysis/index.html',atlas:false}];
 vm.runInContext('atlasSync()',context);
 assert.match(field('atlas-empty-text').textContent,/predates the session synthesis/);
 assert.equal(field('atlas-generate').hidden,false);assert.equal(field('atlas-badge').textContent,'NO ATLAS');
 context.model.state.sessions[0].status='running';
 vm.runInContext('atlasSync()',context);
 assert.match(field('atlas-empty-text').textContent,/Scan in progress/);assert.equal(field('atlas-generate').hidden,true);
 // with an atlas: loaded once per file generation, prepared, rendered
 let renders=0;context.atlasRender=()=>{renders++;};
 context.model.state.sessions[0]={id:'superscan-20261123-132204',status:'completed',atlas:true,atlas_mtime:1};
 vm.runInContext('atlasSync()',context);await new Promise(r=>setImmediate(r));
 const ui=vm.runInContext('atlasUI',context);
 assert.equal(renders,1);assert.equal(ui.data.sats.length,1);assert.equal(ui.data.sats[0].passes.length,1);
 assert.deepEqual(ui.view,[T0,T0+3600]);
 vm.runInContext('atlasSync()',context);await new Promise(r=>setImmediate(r));assert.equal(renders,1);
 ui.view=[T0+100,T0+200];context.model.state.sessions[0].atlas_mtime=2;
 vm.runInContext('atlasSync()',context);await new Promise(r=>setImmediate(r));
 assert.equal(renders,2);assert.deepEqual(ui.view,[T0+100,T0+200]);  // a regenerated report keeps the window
 // stepping through a satellite's passes moves the window around it
 context.atlasDirty=()=>{};context.atlasSatellites=()=>{};
 vm.runInContext('atlasSelectSatellite(101,true)',context);
 assert.equal(ui.satellite,101);assert.ok(ui.view[0]<=T0+600&&ui.view[1]>=T0+600);
})().catch(e=>{console.error(e);process.exitCode=1;});
'''.replace('REPLY', json.dumps(reply)).replace('T0', repr(T0)),
        'atlas.js',
    )
