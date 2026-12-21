"""Traceback integration: measured traces from the session waterfalls, ranking summary, source register, console wiring."""

import json
from pathlib import Path
import re
import subprocess

import pytest

from soapypower import observed_traces as ot
from soapypower import satellite_traceback as st
from soapypower import traceback_sources as ts
from soapypower import waterfall_view as wv
from tests.test_gui_horizon import get, server  # noqa: F401

WEB = Path(__file__).resolve().parents[1] / 'soapypower' / 'web'
STEP = 0.000244140625


def page(tmp, tracks, rows=40, extra=None, name='sess-t', dt=6.842):
    folder = tmp / name
    (folder / 'analysis').mkdir(parents=True, exist_ok=True)
    meta = dict(
        title='VHF test', tag='t', start='2026-11-22 17:01:52 UTC', rows=rows, cols=8, f0=137.0, step=STEP, keep=8, nh=1,
        hopcol=[0] * 8, T=[[i * dt] for i in range(rows)], qlo=-2.0, qstep=0.025, qlin=240, qtop=0.4,
        luts={k: list(range(768)) for k in ('inferno', 'viridis', 'magma', 'gray')}, tracks=tracks, **(extra or {}))
    wv.write_viewer(folder / 'analysis/superscan_waterfall_vhf.html', meta, bytes(rows * 8))
    return folder


def track(n=12, kind='doppler', first=2):
    return dict(kind=kind, label=f'{kind} track', f=[137.0 + 0.0001 * i for i in range(n)], r=list(range(first, first + n)))


def test_traces_use_row_times_and_report_precision(tmp_path):
    folder = page(tmp_path, [track(), track(kind='predicted')], extra=dict(t_ref_unix=1795369312.25))
    out = ot.list_traces(folder)
    assert len(out['traces']) == 1 and out['skipped'] == 0           # predicted tracks are never observations
    t = out['traces'][0]
    assert t['samples'] == 12 and t['time_precision_s'] == 0.001 and len(t['source_sha256']) == 64
    assert t['points'][0][0] == pytest.approx(1795369312.25 + 2 * 6.842, abs=1e-3)
    assert t['points'][0][1] == pytest.approx(137.0e6, abs=1)
    assert all(b[0] > a[0] for a, b in zip(t['points'], t['points'][1:]))
    legacy = ot.list_traces(page(tmp_path, [track()], name='sess-old'))['traces'][0]
    assert legacy['time_precision_s'] == 1.0                           # whole-second start string only


def test_short_or_sparse_tracks_are_left_out_and_counted(tmp_path):
    out = ot.list_traces(page(tmp_path, [track(n=5), track(n=12, first=0)], dt=1.0))   # 5 points; 12 points spanning 11 s
    assert out['traces'] == [] and out['skipped'] == 2


def test_trace_is_accepted_by_the_traceback_validator(tmp_path):
    t = ot.list_traces(page(tmp_path, [track(n=20)]))['traces'][0]
    st.validate_trace(t['points'])


def test_ranking_is_descriptive_and_flags_inseparable_fits():
    cands = [dict(norad=1, eligible=True, rms_hz=2.0), dict(norad=2, eligible=True, rms_hz=2.2),
             dict(norad=3, eligible=True, rms_hz=9.0), dict(norad=4, eligible=False, reason='no capture-time eligible elements')]
    r = st.rank(cands, 2)
    assert r['best_norad'] == 1 and r['queried_rank'] == 2 and r['separation'] == 'not separable from the runner-up'
    assert cands[2]['rank'] == 3 and cands[2]['rms_ratio_to_best'] == pytest.approx(4.5)
    assert r['rejection_reasons'] == {'no capture-time eligible elements': 1}
    assert 'probab' not in json.dumps(r).replace('not identity probabilit', '')
    assert st.rank([dict(norad=1, eligible=True, rms_hz=1.0), dict(norad=2, eligible=True, rms_hz=3.0)], 1)['separation'] == 'clearly lower RMS'
    assert st.rank([], 1)['separation'] == 'no eligible orbit'


def test_source_register_names_inputs_without_licence_claims():
    reg = ts.register([dict(file='satdb/transmitters.json', sha256='ab' * 32, snapshot=dict(retrieved_utc='2026-11-20T10:00:00Z')),
                       dict(file='gcat/objects.json', sha256='cd' * 32, snapshot={}), dict(file='weird.json', sha256='ef' * 32)],
                      trace_origin='analysis/x.html#3', observed=dict(sha256='12' * 32, samples=40))
    files = {e['file']: e for e in reg['inputs']}
    assert files['satdb/transmitters.json']['provider'] == 'SatNOGS DB' and files['satdb/transmitters.json']['snapshot_utc'] == '2026-11-20T10:00:00Z'
    assert files['gcat/objects.json']['url'].startswith('https://') and files['weird.json']['provider'] == 'Local file'
    assert files['observed trace']['origin'] == 'analysis/x.html#3' and files['observed trace']['samples'] == 40
    assert {m['topic'] for m in reg['method']} >= {'Orbit propagation', 'Doppler model', 'Ranking'}
    assert 'licen' not in json.dumps(reg).lower()


def test_job_validation_accepts_a_bounded_trace_origin():
    from soapypower import traceback_jobs as tj
    src = Path(tj.__file__).read_text(encoding='utf-8')
    assert "'trace_origin'" in src and 'len(origin)>240' in src


def test_api_lists_session_traces_and_rejects_bad_names(server):  # noqa: F811
    control, url = server
    page(control.sessions, [track()], name='sess-api')
    data = json.loads(get(url + '/api/satellites/observed-traces?session=sess-api').read())
    assert data['session'] == 'sess-api' and len(data['traces']) == 1 and data['traces'][0]['label'] == 'doppler track'
    for bad in ('../x', '', 'missing'):
        with pytest.raises(Exception):
            get(url + '/api/satellites/observed-traces?session=' + bad)


def test_console_wiring_ids_exist():
    html = (WEB / 'index.html').read_text(encoding='utf-8')
    code = (WEB / 'traceback.js').read_text(encoding='utf-8')
    for ident in set(re.findall(r"\$\('([\w-]+)'\)", code)):
        assert f'id="{ident}"' in html, ident
    assert 'tracebackOpen(norad, atlasUI.session' in (WEB / 'atlas-fx.js').read_text(encoding='utf-8')
    assert 'source_register' in (WEB / 'satellites.js').read_text(encoding='utf-8')


def test_tools_store_the_exact_time_origin():
    root = Path(__file__).resolve().parents[1] / 'tools'
    for name in ('analyze_superscan.py', 'hopscan_waterfall.py'):
        assert 't_ref_unix' in (root / name).read_text(encoding='utf-8')


def test_evidence_and_waterfall_entry_wiring():
    js = (WEB / 'traceback.js').read_text(encoding='utf-8')
    html = (WEB / 'index.html').read_text(encoding='utf-8')
    for needle in ('tracebackEvidence(job)', 'predicted_hz', 'Download residuals CSV', 'tracebackFromWaterfall'):
        assert needle in js
    assert 'id="traceback-evidence"' in html and 'id="waterfall-traceback"' in html
    assert 'tracebackFromWaterfall' in (WEB / 'waterfall.js').read_text(encoding='utf-8')


# ---- behaviour, not wiring: these run the shipped code on the shapes the server really produces

STUB = """
const nodes={};const mk=()=>({style:{},dataset:{},value:'',textContent:'',children:[],addEventListener(){},append(...x){this.children.push(...x)},replaceChildren(...x){this.children=x},setAttribute(){},closest(){return null}});
globalThis.$=id=>nodes[id]??=mk();globalThis.document={createElement:mk,createTextNode:t=>t,body:mk()};globalThis.window=globalThis;
globalThis.sessionStorage={getItem:()=>null,setItem(){}};globalThis.finite=Number.isFinite;globalThis.model={selected:null};
globalThis.satEl=(t,x)=>Object.assign(mk(),{textContent:x??''});globalThis.Option=function(t,v){return {text:t,value:v}};
globalThis.format=(v,d)=>Number(v).toFixed(d);globalThis.calls=[];globalThis.request=async(u,p)=>{calls.push([u,p]);return globalThis.reply?reply(u,p):{}};
const vm=require('vm'),fs=require('fs');const load=f=>vm.runInThisContext(fs.readFileSync(f,'utf8'));
"""


def node(script):
    done = subprocess.run(['node', '-e', STUB + script], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_evidence_plot_reads_the_comparison_the_worker_publishes(archive, tmp_path):
    """The plot shipped once reading candidates from the wrong level of traceback.json; use a real published file."""
    from test_satellite_traceback import fake_sd, trace
    comparison = st.compare(archive, 69101, trace(), dict(lat_deg=63, lon_deg=10, alt_m=20, min_elevation_deg=0), fake_sd())
    st.export(dict(archive.dossier(69101), doppler_comparison=comparison), tmp_path / 'out')
    out = node(f"""load({json.dumps(str(WEB / 'traceback.js'))});
const doc=JSON.parse(fs.readFileSync({json.dumps(str(tmp_path / 'out/traceback.json'))}));
const d=tracebackPlotData(doc.doppler_comparison);
console.log(JSON.stringify([d.shown.length,d.observed.length,d.shown[0].residual.length,tracebackPlotData(doc),tracebackPlotData({{candidates:[]}})]));""")
    assert out[0] >= 1 and out[1] == out[2] == len(trace()) and out[3] is None and out[4] is None


def test_a_satellite_is_matched_to_the_trace_its_detections_fall_on():
    out = node(f"""load({json.dumps(str(WEB / 'traceback.js'))});
const T=(id,f,span)=>({{id,span_s:span,samples:9,points:Array.from({{length:9}},(_,i)=>[1000+i*span/8,f-i*100])}});
const a=T('a',137e6,400),b=T('b',145e6,100);
console.log(JSON.stringify([tracebackLongest([b,a]).id,tracebackMatchTrace([a,b],[{{t:1050,f_hz:145e6-400}}]).id,
  tracebackMatchTrace([a,b],[{{t:1050,f_hz:146e6}}]),tracebackMatchTrace([a,b],[{{t:9000,f_hz:145e6}}]),tracebackTicks(-1000,1000,4)]));""")
    assert out == ['a', 'b', None, None, [-1000, -500, 0, 500, 1000]]


def test_switching_session_replaces_an_automatic_trace_but_never_a_typed_one():
    out = node(f"""load({json.dumps(str(WEB / 'traceback.js'))});
globalThis.reply=u=>({{traces:[{{id:'analysis/x#0:'+u.split('=')[1],label:'l',band:'b',part:'',samples:9,span_s:60,time_precision_s:1,points:[[1,2],[3,4]]}}],skipped:0}});
(async()=>{{const o=[];model.selected='s1';await tracebackAuto();o.push([$('traceback-session').value,tracebackUI.origin]);
model.selected='s2';await tracebackAuto();o.push([$('traceback-session').value,tracebackUI.origin]);
$('traceback-trace').value='[[9,9]]';tracebackUI.origin=null;model.selected='s3';await tracebackAuto();o.push([$('traceback-trace').value,tracebackUI.origin]);
console.log(JSON.stringify(o));}})();""")
    assert out == [['s1', 'analysis/x#0:s1'], ['s2', 'analysis/x#0:s2'], ['[[9,9]]', None]]


def test_perfect_fit_ranks_without_infinite_ratios():
    cands = [dict(norad=1, eligible=True, rms_hz=0.0), dict(norad=2, eligible=True, rms_hz=3.0)]
    r = st.rank(cands, 1)
    assert r['separation'] == 'clearly lower RMS' and r['runner_up_norad'] == 2 and r['runner_up_ratio'] is None
    json.dumps([cands, r], allow_nan=False)
    assert st.rank([dict(norad=1, eligible=True, rms_hz=0.0), dict(norad=2, eligible=True, rms_hz=0.0)], 1)['separation'] == 'not separable from the runner-up'


def test_origin_is_verified_against_the_session_not_taken_on_trust(tmp_path):
    folder = page(tmp_path, [track(n=20)])
    t = ot.list_traces(folder)['traces'][0]
    points = json.loads(json.dumps(t['points']))
    assert ot.match(folder, t['id'], points)['source_sha256'] == t['source_sha256']
    points[3][1] += 0.1
    assert ot.match(folder, t['id'], points) is None                    # edited samples lose the claim
    assert ot.match(folder, 'analysis/other.html#0', t['points']) is None and ot.match(folder, None, t['points']) is None


def test_sun_position_matches_an_independent_ephemeris():
    """satellite.js sunPos() is up to 1 degree off, which moved the terminator, sunlit flags and solar noise."""
    geo = WEB / 'geoqfh'
    worst = node(f"""const A=require({json.dumps(str(geo / 'vendor/astronomy-2.1.19.min.js'))}),D=Math.PI/180;
const f=eval('('+fs.readFileSync({json.dumps(str(geo / 'app.js'))},'utf8').match(/function sunVector[\\s\\S]*?\\n}}/)[0]+')');
const sub=eval('('+fs.readFileSync({json.dumps(str(WEB / 'worldmap.js'))},'utf8').match(/function subsolarPoint[\\s\\S]*?\\n}}/)[0]+')');
let a=0,b=0;const wrap=x=>((x+540)%360+360)%360-180;
for(let k=0;k<200;k++){{const t=1767225600+k*86400*2.7,d=new Date(t*1000),q=A.Equator('Sun',d,new A.Observer(0,0,0),true,true),v=f(t*1000),s=sub(t);
const w=[Math.cos(q.dec*D)*Math.cos(q.ra*15*D),Math.cos(q.dec*D)*Math.sin(q.ra*15*D),Math.sin(q.dec*D)];
a=Math.max(a,Math.acos(Math.min(1,v[0]*w[0]+v[1]*w[1]+v[2]*w[2]))/D);b=Math.max(b,Math.abs(s.lat-q.dec),Math.abs(wrap(s.lon-(q.ra-A.SiderealTime(d))*15)));}}
console.log(JSON.stringify([a,b]));""")
    assert max(worst) < 0.03
    assert 'satellite.sunPos(' not in (geo / 'app.js').read_text(encoding='utf-8')


def test_waterfall_left_arrow_pans_without_changing_the_width():
    html = (WEB / 'waterfall/viewer.html').read_text(encoding='utf-8')
    code = re.search(r"e\.key==='ArrowLeft'\)\{(.*?);draw\(\)\}", html).group(1)
    assert node(f"let x0=100,x1=200;const C=512;{code};console.log(JSON.stringify([x0,x1]));") == [80, 180]


def test_geoqfh_hand_over_is_acknowledged_and_repeats_until_then():
    fx = (WEB / 'atlas-fx.js').read_text(encoding='utf-8')
    app = (WEB / 'geoqfh/app.js').read_text(encoding='utf-8')
    assert 'soapy-select-ack' in fx and 'soapy-select-ack' in app and "addEventListener('load'" not in fx
