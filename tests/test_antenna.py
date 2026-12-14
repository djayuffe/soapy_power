import json
import math
from pathlib import Path
import subprocess
from types import SimpleNamespace

import numpy as np
import pytest

from soapypower import antenna, qfh

ROOT=Path(__file__).resolve().parents[1]


def imported():
    p=antenna.default()
    bands=[]
    for mhz,g in [(130,1),(150,3)]:
        bands.append(dict(mhz=mhz,na=4,ne=3,rhcp=[g]*12,lhcp=[g/10]*12))
    p.update(mode='imported',pattern=dict(kind='measured',source='Synthetic test grid',bands=bands))
    return p


def test_analytic_sphere_integral_and_closed_form():
    mean=antenna.normalization(0,2,0,15)
    assert mean == pytest.approx(math.sinh(2)/2,rel=1e-4)
    p=antenna.default();model=antenna.Model(p)
    gain=[10**(model.response(i*10,math.degrees(math.asin(-1+2*(j+.5)/60)),137.5e6)['gain_dbi']/10) for j in range(60) for i in range(36)]
    assert np.mean(gain)==pytest.approx(.85,rel=.001)


def test_ideal_circular_and_unknown_loss():
    p=antenna.default();p['axial_ratio_db']=0
    model=antenna.Model(p)
    co=model.response(0,90,137.5e6,'RHCP')
    cross=model.response(0,90,137.5e6,'LHCP')
    unknown=model.response(0,90,137.5e6,'unknown')
    linear=model.response(0,90,137.5e6,'linear')
    assert co['polarization_loss_db']==pytest.approx(0)
    assert not cross['available'] and cross['net_gain_dbi'] is None
    assert unknown['polarization_loss_db']==pytest.approx(10*math.log10(2))
    assert linear['polarization_loss_db']==pytest.approx(10*math.log10(2))


def test_loss_noise_and_gt_have_consistent_reference_plane():
    p=antenna.default();p.update(cable_loss_db=3,receiver_nf_db=0,antenna_temp_k=100,physical_temp_k=290)
    r=antenna.Model(p).response(0,90,137.5e6)
    ts=100+(10**.3-1)*290
    assert r['system_temp_antenna_referred_k']==pytest.approx(ts)
    assert r['gt_db_k']==pytest.approx(r['effective_gain_dbi']-10*math.log10(ts))
    assert r['net_gain_dbi']==pytest.approx(r['effective_gain_dbi']-3)
    assert r['noise_antenna_referred_dbm']==pytest.approx(10*math.log10(1.380649e-23*ts*p['bandwidth_hz'])+30)


def test_import_grid_interpolates_linear_power_without_extrapolation():
    p=imported();m=antenna.Model(p)
    r=m.response(359,0,140e6,'RHCP')
    assert r['effective_gain_dbi']==pytest.approx(10*math.log10(2))
    assert not m.response(0,0,129e6)['available']
    assert not m.response(0,0,151e6)['available']
    r=m.response(0,0,140e6,'linear')
    assert not r['available'] and 'phase' in r['reason'] and r['linear_gain_bounds_dbi']


def test_azimuth_wrap_and_pole_sampling():
    p=imported();p['pattern']['bands'][0]['rhcp']=list(range(12))
    m=antenna.Model(p)
    assert m.response(-1,90,130e6,'RHCP')['effective_gain_dbi']==m.response(359,90,130e6,'RHCP')['effective_gain_dbi']
    assert m.response(360,-90,130e6,'RHCP')==m.response(0,-90,130e6,'RHCP')


@pytest.mark.parametrize('key,value',[('version',True),('axial_ratio_db',-1),('cable_loss_db',float('nan')),('receiver_nf_db',True),('frequency_min_hz',1e12),('hand','unknown'),('tx_polarization','FSK'),('name',''),('scenario',{})])
def test_bad_profiles_fail_closed(key,value):
    p=antenna.default();p[key]=value
    with pytest.raises(ValueError):antenna.validate(p)


def test_bad_pattern_budgets_and_ordering():
    p=imported();p['pattern']['bands'].reverse()
    with pytest.raises(ValueError,match='ascending'):antenna.validate(p)
    p=imported();p['pattern']['bands'][0]['rhcp'][0]=-1
    with pytest.raises(ValueError):antenna.validate(p)
    p=imported();p['frequency_max_hz']=151e6
    with pytest.raises(ValueError,match='extrapolation'):antenna.validate(p)


def test_orientation_rotates_the_same_pattern():
    p=antenna.default();p['scenario'].update(tilt=30,heading=0)
    a=antenna.Model(p).response(0,60,137.5e6)
    p['scenario']['heading']=90
    b=antenna.Model(p).response(90,60,137.5e6)
    assert a['net_gain_dbi']==pytest.approx(b['net_gain_dbi'],abs=1e-12)


def test_profile_persistence_freeze_and_termination(tmp_path):
    (tmp_path/'qth.json').write_text(json.dumps(dict(lat_deg=63,lon_deg=10,alt_m=20)), encoding='utf-8')
    p=antenna.default();saved=antenna.save(tmp_path,p)
    assert saved['sha256']==antenna.digest(p)
    folder=tmp_path/'capture';folder.mkdir()
    snap=antenna.freeze(tmp_path,folder,'terminated')
    assert snap['configured'] and not snap['active']
    p['cable_loss_db']=5;antenna.save(tmp_path,p)
    assert antenna.freeze(tmp_path,folder)['sha256']==snap['sha256']
    meta={'native':[]};antenna.attach_report(meta,sidecar=folder/'antenna-reference.json')
    assert 'antenna_model' not in meta
    antenna.save(tmp_path,None)
    assert not antenna.status(tmp_path)['configured']
    assert json.loads((tmp_path/'qth.json').read_text(encoding='utf-8'))['lat_deg']==63


def test_observer_identity_binds_model_without_changing_legacy(tmp_path):
    from soapypower.satellites import observer_identity
    qth=tmp_path/'qth.json';qth.write_text(json.dumps(dict(lat_deg=63,lon_deg=10,alt_m=20)), encoding='utf-8')
    sd=SimpleNamespace(validate_qth=lambda q:q)
    original=observer_identity(sd,qth)
    antenna.save(tmp_path,antenna.default());modified=observer_identity(sd,qth)
    assert original!=modified
    antenna.save(tmp_path,None)
    assert observer_identity(sd,qth)==original


def test_qfh_geometry_closed_field_transverse_and_segmentation():
    p,paths,currents,lengths=qfh.wires({})
    for path in paths:np.testing.assert_allclose(path[0],path[-1],atol=1e-15)
    expected=2*math.hypot(p['height_m'],math.pi*p['diameter_m']*p['turns'])+2*p['diameter_m']
    assert lengths[0]==pytest.approx(expected,rel=.001)
    u=np.asarray([antenna.direction(0,30),antenna.direction(90,80)])
    e=qfh.field(paths,currents,u,435e6)
    np.testing.assert_allclose(np.sum(e*u,axis=1),0,atol=1e-14)
    compiled=qfh.compile_profile({'segments':48,'frequencies_mhz':[435]})
    finer=qfh.compile_profile({'segments':96,'frequencies_mhz':[435]})
    a=np.array(compiled['pattern']['bands'][0]['rhcp'])+np.array(compiled['pattern']['bands'][0]['lhcp'])
    b=np.array(finer['pattern']['bands'][0]['rhcp'])+np.array(finer['pattern']['bands'][0]['lhcp'])
    assert np.max(abs(a-b))<.02


def test_qfh_quadrature_phase_reverses_zenith_polarization():
    a=qfh.compile_profile({'frequencies_mhz':[435],'phase_deg':90})
    b=qfh.compile_profile({'frequencies_mhz':[435],'phase_deg':-90})
    ra=antenna.Model(a).response(0,90,435e6)
    rb=antenna.Model(b).response(0,90,435e6)
    assert ra['lhcp_gain_dbi'] is not None and ra['rhcp_gain_dbi'] is None
    assert rb['rhcp_gain_dbi'] is not None and rb['lhcp_gain_dbi'] is None
    assert a['hand']=='LHCP' and b['hand']=='RHCP'
    assert a['pattern']['kind']=='prescribed-current'


@pytest.mark.parametrize('config',[{'turns':0},{'segments':10000},{'current':'solved'},{'winding':True},{'frequencies_mhz':[435,430]},{'frequencies_mhz':[float('nan')]}])
def test_qfh_bad_geometry_is_rejected(config):
    with pytest.raises(ValueError):qfh.compile_profile(config)


def test_browser_and_backend_response_agree(tmp_path):
    script=ROOT/'soapypower/web/antenna-model.js'
    profiles=[antenna.default(),imported(),qfh.compile_profile({'frequencies_mhz':[130,150]})]
    points=[(a,e,f,pol) for a,e,f in [(0,90,137.5e6),(359.4,-23,140e6),(-2,30,130e6),(45,80,150e6),(10,10,155e6)] for pol in ('unknown','RHCP','LHCP','linear')]
    payload=dict(profiles=profiles,points=points)
    runner=tmp_path/'check.cjs'
    runner.write_text("require("+json.dumps(str(script))+");let input='';process.stdin.on('data',x=>input+=x);process.stdin.on('end',()=>{const p=JSON.parse(input);console.log(JSON.stringify(p.profiles.map(a=>p.points.map(x=>AntennaModel.response(a,...x)))))});", encoding='utf-8')
    result=subprocess.run(['node',str(runner)],input=json.dumps(payload),text=True,capture_output=True,check=True)
    values=json.loads(result.stdout)
    for p,rows in zip(profiles,values):
        model=antenna.Model(p)
        for point,js in zip(points,rows):
            py=model.response(*point)
            for key in ('available','gain_dbi','polarization_loss_db','effective_gain_dbi','net_gain_dbi'):
                if py[key] is None or isinstance(py[key],bool):assert js[key]==py[key]
                else:assert js[key]==pytest.approx(py[key],abs=1e-9)


def test_report_uses_only_frozen_profile_and_preserves_missing_points(tmp_path):
    p=antenna.default();(tmp_path/'qth.json').write_text(json.dumps(dict(antenna=p)), encoding='utf-8')
    meta=dict(native=[dict(points=[[1,137.5e6,0,0,0,90],[2,137.5e6,0,0,None,10],[3,435e6,0,0,0,10]])])
    antenna.attach_report(meta,tmp_path)
    rows=meta['native'][0]['metadata']['antenna_model']['points']
    assert rows[0][3] and rows[1]==[None,None,None,False] and not rows[2][3]
    assert meta['antenna_model']['sha256']==antenna.digest(p)
    assert 'lat_deg' not in json.dumps(meta['antenna_model'])


def test_invalid_geometry_cannot_break_report_or_browser():
    p=antenna.default();p['geometry']=dict(paths_enu_m=[[[0,0,0]]])
    with pytest.raises(ValueError,match='loop paths'):antenna.validate(p)


def test_automatic_bundle_embeds_antenna_and_hashes_frozen_context(tmp_path):
    from tools.report_bundle import bundle
    capture=tmp_path/'capture';capture.mkdir()
    p=qfh.compile_profile({'frequencies_mhz':[430,435,440]})
    antenna.save(tmp_path,p);antenna.freeze(tmp_path,capture)
    source=capture/'scan.jsonl'
    source.write_text(json.dumps(dict(time_start='2026-12-13T00:00:00Z',time_stop='2026-12-13T00:00:01Z',
       first_bin_center_hz=435e6,step_hz=1000,unit='dB',power=[-100,-90,-80,-70]))+'\n', encoding='utf-8')
    with bundle(capture/'analysis',[source],observatory=True) as stage:
        (stage/'index.html').write_text('<html><body>Fixture scan</body></html>', encoding='utf-8')
        (stage/'summary.json').write_text('{}', encoding='utf-8')
    report=capture/'analysis'
    assert (report/'antenna-model.png').stat().st_size>10000
    assert (report/'antenna-model.pdf').stat().st_size>1000
    model=json.loads((report/'antenna-model.json').read_text(encoding='utf-8'))
    assert model['sha256']==antenna.digest(p)
    manifest=json.loads((report/'bundle-manifest.json').read_text(encoding='utf-8'))
    assert any(k.endswith('antenna-reference.json') for k in manifest['inputs'])
    assert 'QFH antenna model' in (report/'index.html').read_text(encoding='utf-8')
    assert 'antenna_model' in (report/'observatory/index.html').read_text(encoding='utf-8')


def test_combined_report_models_bind_to_sources_and_ambiguous_bytes_do_not(tmp_path,monkeypatch):
    import hashlib
    monkeypatch.setattr(antenna,'figure',lambda *a,**k:None)
    paths=[];hashes=[]
    for i in range(2):
        root=tmp_path/str(i);root.mkdir()
        p=antenna.default();p['cable_loss_db']=i
        antenna.save(root,p)
        folder=root/'capture';folder.mkdir();antenna.freeze(root,folder)
        path=folder/'scan.jsonl';path.write_text(str(i), encoding='utf-8');paths.append(path);hashes.append(hashlib.sha256(path.read_bytes()).hexdigest())
    meta={'native':[dict(source_sha256=h,points=[[1,137.5e6,0,0,0,90]]) for h in hashes], 'scans':[dict(sha256=h) for h in hashes]}
    files=antenna.attach_sessions(meta,paths,tmp_path/'out')
    assert len(files)==len(meta['antenna_models'])==2
    estimates=[q['metadata']['antenna_model']['points'][0] for q in meta['native']]
    assert estimates[0][1]-estimates[1][1]==pytest.approx(1)
    assert 'antenna_model' not in meta
    paths[1].write_bytes(paths[0].read_bytes())
    ambiguous={'native':[dict(source_sha256=hashes[0],points=[[1,137.5e6,0,0,0,90]])],'scans':[dict(sha256=hashes[0])]}
    antenna.attach_sessions(ambiguous,paths,tmp_path/'out')
    assert 'metadata' not in ambiguous['native'][0]
    assert 'conflicting' in ambiguous['scans'][0]['antenna_model_unavailable']


def test_scan_preflight_reports_model_coverage_without_changing_rx(tmp_path):
    from soapypower.gui_jobs import validate_cli
    antenna.save(tmp_path,antenna.default())
    payload=dict(command='acquisition',runtime='generic',seconds=5,values=dict(freq='137M:138M',device='driver=rtlsdr'))
    spec=validate_cli(payload,tmp_path)
    assert spec['antenna_model']['coverage_status']=='full'
    assert '--gain' not in spec['argv']
    payload['values']['freq']='400M:500M'
    assert validate_cli(payload,tmp_path)['antenna_model']['coverage_status']=='outside'


def test_json_numeric_roundtrip_preserves_profile_identity():
    p=qfh.compile_profile({'frequencies_mhz':[435]})
    def integers(v):
        if isinstance(v,dict):return {k:integers(x) for k,x in v.items()}
        if isinstance(v,list):return [integers(x) for x in v]
        return int(v) if isinstance(v,float) and v.is_integer() else v
    assert antenna.digest(p)==antenna.digest(integers(p))
