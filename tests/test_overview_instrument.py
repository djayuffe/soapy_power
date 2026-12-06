"""Recorded-frame integrity and Overview math; receivers are never opened."""

import json
import numpy as np
from soapypower import gui
from soapypower import satellites as sat
from test_gui_realtime import run_js
from test_satellite_gui import cache, patch_orbits, spec, ROOT
import pytest


@pytest.fixture
def overview_sources(tmp_path):
    cache(tmp_path / "satdb")
    (tmp_path / "qth.json").write_text(
        json.dumps(dict(lat_deg=0.0, lon_deg=0.0, alt_m=0.0, min_elevation_deg=0)), encoding="utf-8"
    )
    return tmp_path


def test_decimated_peak_retains_original_bin_frequency_and_masks(tmp_path):
    folder = tmp_path / 'fullrange-20261202-120000'
    folder.mkdir()
    # 1,200 bins -> 600 two-bin buckets. Maximum is at the second raw bin.
    power = [-100.0] * 1200
    power[3] = -60
    row = dict(
        power=power,
        first_bin_center_hz=100e6,
        step_hz=100,
        unit='dB(input power/Hz)',
        time_start='2026-12-02T12:00:00+00:00',
        time_stop='2026-12-02T12:00:01+00:00',
        masked_bins=[10],
        estimated_bins=[20],
        metadata={},
    )
    (folder / 'capture.jsonl').write_text(json.dumps(row) + '\n', encoding='utf-8')
    c = gui.Control(tmp_path, tmp_path, queue=lambda args: 'test-job')
    frame = c.detail(folder.name)['live']
    assert frame['power'][1] == -60
    assert frame['frequencies_hz'][1] == 100e6 + 250
    assert frame['peak_frequencies_hz'][1] == 100e6 + 300
    assert frame['raw_step_hz'] == 100 and frame['preview_stride'] == 2
    assert frame['power'][5] is None and frame['peak_frequencies_hz'][5] is None
    assert frame['preview_mask'][5] and frame['preview_mask'][10]
    before = frame['context_id']
    row['unit'] = 'linear'
    (folder / 'capture.jsonl').write_text(json.dumps(row) + '\n', encoding='utf-8')
    assert c.detail(folder.name)['live']['context_id'] != before


def test_frame_geometry_not_limited_by_browsing_frequency_filter(overview_sources, monkeypatch):
    patch_orbits(monkeypatch)
    request = spec()
    request.update(lo_hz=430e6, hi_hz=440e6, frame_lo_hz=1e6, frame_hi_hz=10e9)
    # predict() fixture expects a nonempty selected database; suppress passes here.
    sd = sat.backend(ROOT)
    monkeypatch.setattr(sd, 'predict', lambda *a, **k: [])
    result = sat.compute(ROOT, overview_sources, request)
    assert result['catalog'] == []
    assert result['curves'] and result['curves'][0]['transmitters'][0]['f_hz'] == 145825000
    assert np.all(np.array(result['curves'][0]['range_m']) == 800e3)


def test_overview_math_masks_hold_freeze_geometry_and_zoom(tmp_path):
    run_js(
        tmp_path,
        r'''
const vm=require('vm'),fs=require('fs'),assert=require('assert');
const model={selected:'a',detail:{live:null}};
const context={console,model,finite:Number.isFinite,satelliteUI:{data:{frame_session:'a',token:'reference-a'}}};
vm.createContext(context);const source=fs.readFileSync(process.argv[2],'utf8');
vm.runInContext(source.slice(0,source.indexOf("$('spectrum-peaks').onchange")),context);
const M=vm.runInContext('overviewMath',context);
assert.equal(M.midpoint({start:'2026-12-02T00:00:00Z',stop:'2026-12-02T00:00:02Z'}),Date.parse('2026-12-02T00:00:01Z')/1000);
assert.equal(M.median([null,1,3,5,7]),4);
assert.ok(Number.isNaN(M.instant('2026-12-02T00:00:00')));
assert.equal(M.transmitter({state:{rr:0},transmitters:[{f_hz:145e6},{f_hz:435e6}]},435e6).f_hz,435e6);
assert.equal(M.strongest({power:[1,2,10],frequencies_hz:[10,20,30],peak_frequencies_hz:[11,21,31]}).hz,31);
assert.equal(M.peaks({power:[0,null,9,0],frequencies_hz:[0,1,2,3]}).length,0);
assert.deepEqual(Array.from(M.window(-100,100,0,1000,30)),[0,200]);
for(const [az,el,expected] of [[0,0,[0,1,0]],[90,0,[1,0,0]],[0,90,[0,0,1]]]){
 const xyz=M.enu(az,el);expected.forEach((x,i)=>assert.ok(Math.abs(x-xyz[i])<1e-12));
}
const frame={context_id:'one',unit:'dB',qualified:true,power:[-90,-80,null],frequencies_hz:[100,200,300],peak_frequencies_hz:[101,201,null]};
context.frame=frame;model.detail.live=frame;vm.runInContext('overviewDisplayedFrame();overview.hold=true;overviewPlotFrame(frame)',context);
context.next={...frame,power:[-95,-70,null]};
let plotted=vm.runInContext('overviewPlotFrame(next)',context);assert.deepEqual(Array.from(plotted.hold_power),[-90,-70,null]);
context.next={...frame,context_id:'two',power:[-99,-98,null]};
plotted=vm.runInContext('overviewPlotFrame(next)',context);assert.deepEqual(Array.from(plotted.hold_power),[-99,-98,null]);
vm.runInContext('overview.frozen=frame;overview.reference={token:"frozen"}',context);
model.detail.live={...frame,power:[10,20,30]};assert.equal(vm.runInContext('overviewDisplayedFrame().power[0]',context),-90);
assert.equal(vm.runInContext('overviewReferenceFor().token',context),'frozen');
model.selected='b';assert.equal(vm.runInContext('overviewDisplayedFrame();overview.frozen',context),null);
''',
        'overview.js',
    )


def test_overview_uses_non_extrapolated_live_or_acquisition_geometry(tmp_path):
    run_js(
        tmp_path,
        r'''
const vm=require('vm'),fs=require('fs'),assert=require('assert');
const track={times_s:[100,110],az_deg:[359,1],el_deg:[30,40],range_m:[800000,810000],range_rate_m_s:[1000,1000]};
const context={console,finite:Number.isFinite,model:{selected:'a',detail:{live:{start:'1970-01-01T00:01:44Z',stop:'1970-01-01T00:01:46Z'}}},
 satelliteUI:{data:{frame_session:'a',world:[{norad:1,name:'live',track}],curves:[{norad:2,name:'frame',...track}],frame_reference:'frozen session'}},
 globalClock:{liveNow:()=>106},skyState:(t,time)=>time>=t.times_s[0]&&time<=t.times_s.at(-1)?{az:0,el:35,range:805000,rr:1000}:null,horizonMaskAt:()=>0};
vm.createContext(context);const source=fs.readFileSync(process.argv[2],'utf8');vm.runInContext(source.slice(0,source.indexOf("$('spectrum-peaks').onchange")),context);
let data=vm.runInContext('overviewSkyData()',context);assert.equal(data.time,106);assert.equal(data.objects[0].name,'live');
vm.runInContext('overview.skyMode="frame"',context);data=vm.runInContext('overviewSkyData()',context);
assert.equal(data.time,105);assert.equal(data.objects[0].name,'frame');assert.equal(data.reference,'frozen session');
context.model.detail.live.stop='1970-01-01T00:05:00Z';context.model.detail.live.start='1970-01-01T00:04:59Z';
assert.equal(vm.runInContext('overviewSkyData().objects.length',context),0);
''',
        'overview.js',
    )
