import base64
import gzip
import json
import re
from pathlib import Path

import numpy as np
import pytest

from soapypower import observatory as obs


def unpack(path):
    text = path.read_text(encoding='utf-8')
    meta = json.loads(re.search(r'<script id="meta" type="application/json">(.*?)</script>', text, re.S)[1])
    payload = re.search(r'<script id="payload" type="application/octet-stream">(.*?)</script>', text, re.S)[1]
    values = np.frombuffer(gzip.decompress(base64.b64decode(payload)), dtype='<f8').reshape(-1, 3).copy()
    values[:, 0] += meta['t0']
    return meta, values, text


def record(i=0):
    return dict(time_start=f'2026-12-13T00:00:{i:02d}+00:00', time_stop=f'2026-12-13T00:00:{i+1:02d}+00:00',
                first_bin_center_hz=100e6, step_hz=1000, unit='dB', power=[-100, -90, -80, -70],
                masked_bins=[1], estimated_bins=[2])


def test_psd_masks_timestamps_and_source_precision(tmp_path):
    path = tmp_path / 'capture.jsonl'
    path.write_text('\n'.join(json.dumps(record(i)) for i in range(4)) + '\n{"partial":', encoding='utf-8')
    item = obs.psd_source([path], row_budget=2, bins=128)
    assert len(item['meta']['spectra']) == 2
    assert len(item['values']) == 4
    assert {p[1] for p in item['values']} == {100e6, 100003000}
    assert [p[2] for p in item['values'][:2]] == [-15, 15]
    out = tmp_path / 'out'
    obs.render(item['meta'], item['values'], out)
    meta, values, _ = unpack(out / 'index.html')
    np.testing.assert_array_equal(values, item['values'])
    assert meta['tracePointCount'] == 0 and meta['spectrumPointCount'] == 4
    assert meta['scans'][0]['last_unix'] - meta['scans'][0]['first_unix'] == 4
    assert meta['scans'][0]['sha256'] == obs._digest(path)


def test_empty_modes_and_script_injection(tmp_path):
    meta = dict(scans=[], tracks=[], native=[], phase=[], telemetry=dict(fields={'</script><script>alert(1)</script>': {}}))
    result = obs.render(meta, [], tmp_path)
    actual, values, text = unpack(tmp_path / 'index.html')
    assert result['points'] == 0 and values.shape == (0, 3)
    assert '</script><script>alert(1)</script>' not in text
    assert '</script><script>alert(1)</script>' in actual['telemetry']['fields']
    assert 'No evidence available in this mode.' in text


def test_invalid_offsets_rejected(tmp_path):
    with pytest.raises(ValueError, match='offset'):
        obs.render(dict(tracks=[dict(o=0, n=2, s=0, step=1)]), [[1, 100, 1]], tmp_path)


def test_native_analysis_export_and_partition_merge(tmp_path):
    source = tmp_path / 'capture.jsonl'
    source.write_text(json.dumps(record()) + '\n', encoding='utf-8')
    a = dict(t_ref=1797120000., T0=np.array([[1797120000.]]), T1=np.array([[1797120001.]]),
             info={}, bands=[dict(tracks=[dict(kind='drift', points=(np.array([0., 1.]), np.array([100e6, 100e6+1])),
                   levels=np.array([3., 4.]), step_hz=1., shift_hz=1., rate_peak_hz_s=1., rms_hz=.1)])])
    for name in ['part-01', 'part-02']:
        folder = tmp_path / name
        folder.mkdir()
        obs.analysis_source(a, source, folder)
    (tmp_path / 'native-report.pdf').write_bytes(b'pdf-fixture')
    obs.integrate_report(tmp_path)
    assert 'href="native-report.pdf"' in (tmp_path / 'index.html').read_text(encoding='utf-8')
    meta, values, text = unpack(tmp_path / 'observatory/index.html')
    assert len(meta['tracks']) == 2 and len(meta['scans']) == 2 and len(values) == 4
    assert meta['tracks'][1]['s'] == 1 and meta['tracks'][1]['o'] == 2
    assert meta['tracks'][0]['id'] != meta['tracks'][1]['id']
    obs.integrate_report(tmp_path)
    assert (tmp_path / 'index.html').read_text(encoding='utf-8').count('<!-- observatory:start -->') == 1


def test_atomic_bundle_contains_observatory_and_rolls_back(tmp_path, monkeypatch):
    from tools.report_bundle import bundle
    source = tmp_path / 'input.jsonl'
    source.write_text(json.dumps(record()) + '\n', encoding='utf-8')
    dest = tmp_path / 'report'
    with bundle(dest, [source], observatory=True) as stage:
        (stage / 'index.html').write_text('Original report', encoding='utf-8')
    published = dest.resolve()
    manifest = json.loads((dest / 'bundle-manifest.json').read_text(encoding='utf-8'))
    assert 'observatory/index.html' in manifest['files']
    assert 'observatory/data-manifest.json' in manifest['files']
    assert any('observatory/viewer.js' in p for p in manifest['inputs'])
    assert 'observatory/index.html' in (dest / 'index.html').read_text(encoding='utf-8')
    def fail(*args):
        raise RuntimeError('GPU data generation failed')
    monkeypatch.setattr(obs, 'integrate_report', fail)
    with pytest.raises(RuntimeError, match='generation failed'):
        with bundle(dest, [source], observatory=True):
            pass
    assert dest.resolve() == published


def test_gui_discovers_only_published_contained_observatory(tmp_path):
    from soapypower.gui import Control
    name = 'superscan-20261213-130000'
    folder = tmp_path / name
    output = folder / 'analysis'
    output.mkdir(parents=True)
    (output / 'index.html').write_text('report', encoding='utf-8')
    (output / 'observatory').mkdir()
    (output / 'observatory/index.html').write_text('3D', encoding='utf-8')
    c = Control(Path(__file__).resolve().parents[1], tmp_path, queue=lambda args: 'disabled')
    expected = '/files/' + name + '/analysis/observatory/index.html'
    assert c.item(folder)['observatory_url'] == expected
    catalog = c.visual_catalog(name)
    assert catalog['observatory_url'] == expected
    assert catalog['items'][0]['url'] == expected
    (output / 'observatory/index.html').unlink()
    outside = tmp_path / 'private.html'
    outside.write_text('not report evidence', encoding='utf-8')
    (output / 'observatory/index.html').symlink_to(outside)
    assert c.observatory_link(folder) is None


def test_psd_missing_utc_stays_missing(tmp_path):
    r = record()
    r['time_start'] = '2026-12-13T00:00:00'
    r['time_stop'] = '2026-12-13T00:00:01'
    path = tmp_path / 'raw.jsonl'
    path.write_text(json.dumps(r) + '\n', encoding='utf-8')
    item = obs.psd_source([path])
    assert not item['values'] and not item['meta']['scans']


def test_analysis_without_moving_tracks_falls_back_to_psd(tmp_path):
    path = tmp_path / 'raw.jsonl'
    path.write_text(json.dumps(record()) + '\n', encoding='utf-8')
    a = dict(t_ref=1797120000., T0=np.array([[1797120000.]]), T1=np.array([[1797120001.]]),
             info={}, bands=[])
    obs.analysis_source(a, path, tmp_path)
    obs.integrate_report(tmp_path, [path])
    meta, values, _ = unpack(tmp_path / 'observatory/index.html')
    assert not meta['tracks'] and len(meta['spectra']) == 1 and len(values) == 2


def test_archive_reports_are_available_in_main_gui(tmp_path):
    from soapypower.gui import Control
    folder = tmp_path / 'doppler-archive-20261211'
    output = folder / 'analysis' / 'observatory'
    output.mkdir(parents=True)
    (output / 'index.html').write_text('archive 3D', encoding='utf-8')
    c = Control(Path(__file__).resolve().parents[1], tmp_path, queue=lambda args: 'disabled')
    rows = c.catalog()
    assert any(r['id'] == folder.name and r['observatory_url'] for r in rows)


def test_satellite_meshes_are_finite_and_use_saved_epoch_anchors(tmp_path):
    from test_gui_realtime import run_js
    run_js(tmp_path, r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const text=fs.readFileSync(process.argv[2],'utf8');
const mesh=text.slice(text.indexOf('const SAT_NAMES='),text.indexOf('function satelliteAnchor'));
const anchor=text.slice(text.indexOf('function satelliteAnchor'),text.indexOf('function buildSatellites'));
vm.runInNewContext('const S={satelliteEpoch:"peak"};'+mesh+anchor+`
const sizes=new Set();
for(const preset of ['bus','cubesat','station']){
 const shape=satelliteShape(preset);assert(shape.length>270&&shape.length%27===0);
 assert(shape.every(Number.isFinite));assert.strictEqual(shape,satelliteShape(preset));
 for(let i=0;i<shape.length;i+=9)assert(Math.abs(Math.hypot(...shape.slice(i+3,i+6))-1)<1e-10);
 sizes.add(shape.length);
}
assert.equal(sizes.size,3);
const q={idn:12,points:[[10,0,0,0,0,-12],[20,0,0,0,90,50],[30,0,0,0,180,10],[null,0,0,0,30,85]]};
for(const [epoch,time] of [['first',10],['peak',20],['last',30]]){
 S.satelliteEpoch=epoch;const a=satelliteAnchor(q);assert.equal(a.t,time);assert.equal(a.id,12);
 assert(Math.abs(Math.hypot(...a.position)-1.4)<1e-12);
}
S.satelliteEpoch='first';assert(satelliteAnchor(q).position[1]<0);
assert.equal(satelliteAnchor({points:[[1,0,0,0,null,0]]}),null);
`,{assert});
''', 'observatory/viewer.js')


def test_candidate_links_require_same_capture_and_retained_target(tmp_path):
    base = dict(tracks=[dict(id='track-1',o=0,n=1,s=0,step=1)],scans=[dict(sha256='a')],
                native=[dict(id='candidate-1',linked_track_id='track-1',source_sha256='b')])
    with pytest.raises(ValueError, match='same source capture'):
        obs.render(base, [[100,100e6,3]], tmp_path)
    base['native'][0]['source_sha256']='a'
    obs.render(base, [[100,100e6,3]], tmp_path)
    meta,_,_=unpack(tmp_path/'index.html')
    assert meta['native'][0]['linked_track_id']=='track-1'
    base['native'][0]['linked_track_id']='missing'
    with pytest.raises(ValueError, match='same source capture'):
        obs.render(base, [[100,100e6,3]], tmp_path)


def test_native_only_metadata_and_doppler_ranges_are_embedded(tmp_path):
    native = dict(id='candidate',name='Synthetic satellite',norad=12345,points=[
        [1797000000.,137e6,137e6-3,3,30,10,500,2],
        [1797000001.,137e6+5,None,None,31,11,501,3]],
        metadata=dict(f_ref_hz=137e6,transmitter='Test transmitter',fit=dict(drift_hz_s=.1)))
    manifest=obs.render(dict(native=[native]),[],tmp_path)
    meta,values,text=unpack(tmp_path/'index.html')
    assert manifest['doppler_observed_samples']==2 and manifest['doppler_model_samples']==1
    assert manifest['satellite_metadata_candidates']==1
    assert meta['fmin']==137e6-3 and meta['fmax']==137e6+5
    assert meta['t0']==1797000000. and meta['t1']==1797000001.
    assert meta['native'][0]['metadata']['transmitter']=='Test transmitter'
    assert values.shape==(0,3) and 'Doppler evidence' in text


def test_doppler_offsets_preserve_reference_and_missing_models(tmp_path):
    from test_gui_realtime import run_js
    run_js(tmp_path,r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');const text=fs.readFileSync(process.argv[2],'utf8');
const code=text.slice(text.indexOf('function dopplerReference'),text.indexOf('function evidenceMetadata'));
vm.runInNewContext(code+`
const q={metadata:{f_ref_hz:137000000},points:[[10,137000010,137000008,0,0,0],[20,137000020,null,0,0,0]]};
const s=dopplerSamples(q);assert.equal(s.length,2);assert.equal(s[0].observedOffset,10);assert.equal(s[0].modelOffset,8);assert.equal(s[0].residual,2);assert.equal(s[1].residual,null);assert.equal(s[1].modelFrequency,null);
assert.equal(dopplerReference({points:q.points}).hz,137000015);assert.equal(dopplerSamples(null).length,0);
`,{assert});
''','observatory/viewer.js')


def test_analysis_links_match_full_native_track_order_and_embed_metadata(tmp_path):
    raw = tmp_path / 'capture.jsonl'
    raw.write_text(json.dumps(record())+'\n', encoding='utf-8')
    output = tmp_path / 'analysis'
    output.mkdir()
    tr = dict(kind='drift',points=(np.array([0.,1.]),np.array([137000010.,137000020.])),
              levels=np.array([3.,4.]),step_hz=10.,shift_hz=10.,rate_peak_hz_s=10.,rms_hz=.1)
    stable = dict(tr,kind='stable')
    candidate = dict(name='Synthetic candidate',norad=12345,f_ref_hz=137000000.,transmitter='Synthetic TX',
                     raw_corroboration=dict(matched=True,track_index=1,fraction=1.,points=2,rms_bins=0.),
                     _points=dict(t=np.array([1797120000.,1797120001.]),f=np.array([137000010.,137000020.]),
                                  f_model=np.array([137000008.,137000018.])))
    a = dict(t_ref=1797120000.,T0=np.array([[1797120000.]]),T1=np.array([[1797120001.]]),
             info=dict(receiver_state=dict(driver='synthetic')),bands=[dict(tracks=[stable,tr])],
             doppler_post=dict(candidates=[candidate]))
    obs.analysis_source(a,raw,output)
    obs.integrate_report(output)
    meta,_,_=unpack(output/'observatory/index.html')
    assert meta['native'][0]['linked_track_id']==meta['tracks'][0]['id']
    assert meta['native'][0]['source_sha256']==meta['scans'][0]['sha256']==obs._digest(raw)
    assert meta['native'][0]['metadata']['transmitter']=='Synthetic TX'
    assert meta['scans'][0]['context']['driver']=='synthetic'


def test_band_rates_do_not_bridge_outages_and_dimensions_stay_finite(tmp_path):
    from test_gui_realtime import run_js
    run_js(tmp_path,r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');const t=fs.readFileSync(process.argv[2],'utf8');
const code=t.slice(t.indexOf('const BAND_RECEIVER_COLORS='),t.indexOf('function syncBandInputs'));
vm.runInNewContext(`const S={bandSource:'tracks',bandFreq:[100,200],bandY:'rate',bandZ:'time',bandColor:'rate',bandSize:'uniform',time:[0,200]};const M={t0:0,scans:[{receiver:'synthetic'}]};
const E=[{type:'raw',idn:1,o:0,n:4,s:0,ref:110,step:10,kind:'drift'}],raw=new Float64Array([0,110,1,1,120,2,2,140,3,200,150,4]);let bandRates=null;const COLORS={drift:[1,.6,.2]},allowed=()=>true,rf=f=>(f-S.bandFreq[0])/(S.bandFreq[1]-S.bandFreq[0])*3.6-1.8,tz=t=>t/200*2.7-1.35;`+code+`
let g=bandGeometry();assert(Number.isNaN(bandRates[0]));assert.equal(bandRates[1],10);assert.equal(bandRates[2],20);assert(Number.isNaN(bandRates[3]));assert.equal(g.count,2);assert.equal(g.ix.length,2);assert(g.a.every(Number.isFinite));
S.bandY='level';S.bandSize='level';S.bandZ='source';g=bandGeometry();assert.equal(g.count,4);assert(g.a.every(Number.isFinite));for(let i=7;i<g.a.length;i+=8)assert(g.a[i]>=.7&&g.a[i]<=1.8);
S.bandFreq=[115,135];g=bandGeometry();assert.equal(g.count,1);assert.equal(bandRates[1],10);
`,{assert});
''','observatory/viewer.js')


def test_archive_preserves_public_metadata_contexts_reports_and_iq_ledger(tmp_path):
    root=tmp_path/'archive';root.mkdir()
    sha='a'*64;context=dict(driver='synthetic',gains={'PGA':20},unusual_state={'recorded':True})
    q=dict(track_id='raw-1',source_sha256=sha,times_unix=[100.,101.],frequency_hz=[137e6,137e6+10],
           excess_db=[2.,3.],kind='drift',source_role='measurement',screen_quality='synthetic fixture',
           f_median_hz=137e6+5,step_hz=10,shift_hz=10,rate_peak_hz_s=10,rms_hz=.1,
           state_consistent_common_peers=0,context=context,future_public_field={'value':42})
    scans=[dict(sha256=sha,first_unix=100.,last_unix=102.,rf_start_hz=136e6,rf_stop_hz=138e6,context=context)]
    (root/'raw-results.json').write_text(json.dumps(dict(scans=scans,tracks=[q,dict(q,track_id='raw-2')])), encoding='utf-8')
    point=dict(t=100.,f=137e6,model=137e6-2,resid=2,az=20,el=30,range_km=500,level=3,extra_point_field='kept')
    candidate=dict(candidate_id='native-1',name='Synthetic candidate',norad=42,evidence_tier='test fixture',
                   geometry_warning=None,source_sha256=sha,audit_match={'matched':False},points=[point],
                   report_id='r1',future_satellite_field={'value':123})
    reports=[dict(report_id='r1',future_report_field={'value':456})]
    (root/'native-catalog.json').write_text(json.dumps(dict(candidates=[candidate],reports=reports)), encoding='utf-8')
    iq=dict(path='synthetic.npz',role='test fixture',samples=100,noncircularity=.2,r1=.1,r2=.1,
            median_iq_coherence=.3,arrays={'iq':{'shape':[100],'dtype':'complex64'}},future_iq_field=789)
    (root/'local-iq-ledger.json').write_text(json.dumps(dict(npz=[iq])), encoding='utf-8')
    obs.archive_report(root,tmp_path/'out')
    meta,_,_=unpack(tmp_path/'out/index.html')
    assert len(meta['contexts'])==1
    for tr in meta['tracks']:
        assert meta['contexts'][tr['context_ref']]==context
        assert tr['metadata']['future_public_field']=={'value':42}
        assert not any(k in tr['metadata'] for k in ('times_unix','frequency_hz','excess_db'))
    assert meta['native'][0]['metadata']['future_satellite_field']=={'value':123}
    assert meta['native'][0]['metadata']['additional_point_attributes']==[{'extra_point_field':'kept'}]
    assert meta['native_reports']==reports and meta['phase']==[iq]


def test_doppler_orbit_inset_uses_saved_az_el_range_and_km_conversion(tmp_path):
    from test_gui_realtime import run_js
    run_js(tmp_path, r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');const t=fs.readFileSync(process.argv[2],'utf8');
const code=t.slice(t.indexOf('function dopplerReference'),t.indexOf('function resolvedObjectMetadata'));
vm.runInNewContext(code+`
const q={metadata:{f_ref_hz:137000000},points:[
 [10,137000010,137000008,0,0,90,500,1],
 [20,137000020,137000018,0,90,0,500000,2],
 [30,137000030,137000028,0,0,30,700000,3],
 [40,137000040,null,0,null,10,800000,4],
 [null,137000050,137000048,0,0,10,600000,5],
 [50,null,null,0,0,10,600000,6]
]};
const s=dopplerSamples(q);
assert.equal(s.length,4);
assert.equal(s[0].rangeKm,.5);assert.equal(s[1].rangeKm,500);
assert.equal(s[2].rangeKm,700);assert.equal(s[3].rangeKm,800);
assert.equal(s[0].az,0);assert.equal(s[0].el,90);assert.equal(s[3].az,null);
assert.equal(s[1].observedOffset,20);assert.equal(s[1].residual,2);
const near=(a,b)=>assert(Math.abs(a-b)<1e-9,'expected '+b+' got '+a);
let p=skyInsetPoint(0,90,100,200,66);near(p[0],100);near(p[1],200);
p=skyInsetPoint(90,0,100,200,66);near(p[0],166);near(p[1],200);
p=skyInsetPoint(0,0,100,200,66);near(p[0],100);near(p[1],134);
p=skyInsetPoint(270,0,100,200,66);near(p[0],34);near(p[1],200);
p=skyInsetPoint(0,30,100,200,66);near(p[0],100);near(p[1],200-66*2/3);
const gap=dopplerSampleGap([{t:10},{t:20},{t:30},{t:100}]);
near(gap,30);
`,{assert});
''','observatory/viewer.js')

    raw = tmp_path / 'capture.jsonl'
    raw.write_text(json.dumps(record()) + '\n', encoding='utf-8')
    output = tmp_path / 'analysis'
    output.mkdir()
    candidate = dict(name='Synthetic candidate', norad=12345, f_ref_hz=137000000.,
                     aos=dict(utc='2026-12-13T00:00:00+00:00', az=20, el=0),
                     tca=dict(utc='2026-12-13T00:00:01+00:00', az=40, el=80),
                     los=dict(utc='2026-12-13T00:00:02+00:00', az=60, el=0), max_el_deg=80,
                     _points=dict(t=np.array([1797120000., 1797120001.]),
                                  f=np.array([137000010., 137000020.]),
                                  f_model=np.array([137000008., 137000018.]),
                                  az=np.array([20., 40.]), el=np.array([10., 80.]),
                                  rng=np.array([500000., 750000.]), level=np.array([2., 3.])))
    a = dict(t_ref=1797120000., T0=np.array([[1797120000.]]), T1=np.array([[1797120001.]]),
             info=dict(receiver_state=dict(driver='synthetic')), bands=[],
             doppler_post=dict(candidates=[candidate]))
    obs.analysis_source(a, raw, output)
    obs.integrate_report(output, [raw])
    meta, _, text = unpack(output / 'observatory/index.html')
    points = meta['native'][0]['points']
    assert points[0][4:7] == [20., 10., 500.]
    assert points[1][4:7] == [40., 80., 750.]
    assert meta['native'][0]['metadata']['aos']['az'] == 20
    assert meta['native'][0]['metadata']['tca']['utc'] == '2026-12-13T00:00:01+00:00'
    assert meta['scans'][0]['sha256'] == obs._digest(raw)
    assert 'id="dopplerOrbit"' in text and 'Saved sky track' in text
    assert 'no live orbital elements' in text or 'not live orbital elements' in text or 'does not add live positions or orbital elements' in text
    index = (output / 'index.html').read_text(encoding='utf-8')
    for mode in ('relief', 'spectrum', 'contrast', 'band', 'doppler', 'sky', 'phase'):
        assert 'href="observatory/index.html?mode=' + mode + '"' in index
    assert index.count('<!-- observatory:start -->') == 1
