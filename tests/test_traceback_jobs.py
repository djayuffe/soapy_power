import hashlib
import json
from pathlib import Path
import time

import pytest

from soapypower import traceback_jobs as jobs
from soapypower.satellite_traceback import Archive, compare
from test_satellite_traceback import fake_sd, trace, write, L1, L2
from test_gui_horizon import get, post

ROOT=Path(__file__).resolve().parents[1]


def frozen(archive, root):
    from soapypower.satellites import backend
    sd=backend(ROOT)
    write(root,'satdb/meta.json',dict(fetched_utc='2026-12-13T00:00:00Z'))
    qth=root/'qth.json';qth.write_text(json.dumps(dict(lat_deg=63,lon_deg=10,alt_m=20,min_elevation_deg=0)), encoding='utf-8')
    write(root,'gcat/objects.json',[dict(Satcat='NNA',Piece='2026-106E',Name='Taijing-3 05B',traceback_source=dict(fetched_utc='2026-12-13T00:00:00Z'))])
    write(root,'catalog/catalog.json',[dict(norad=69101,name='OBJECT E',l1=L1,l2=L2)])
    capture=root/'superscan-20261213-220000';capture.mkdir()
    sd.snapshot(root/'satdb',capture/'reference',qth)
    return capture


def make_job(root,payload):
    name='traceback-20261214-010000-12345678';path=root/name;path.mkdir()
    write(path,'request.json',payload)
    write(path,'job.json',dict(id=name,state='starting',action=payload['action'],object=str(payload['object']),created_unix=time.time()))
    return path


def test_snapshot_includes_primary_evidence_and_wide_catalog(archive):
    capture=frozen(archive,archive.root)
    dossier=Archive(capture/'reference').dossier(69101)
    assert dossier['gcat_records'][0]['Satcat']=='NNA'
    assert dossier['claims'] and len(dossier['elements'])==2
    from tools.report_bundle import verify
    verify(capture/'reference')


def test_compare_job_requires_frozen_reference_and_bounded_trace(archive):
    capture=frozen(archive,archive.root)
    payload=dict(action='compare',object='69101',session=capture.name,trace=trace().tolist(),max_age_days=7)
    assert jobs.validate(payload,archive.root)==payload
    payload['session']='../escape'
    with pytest.raises(ValueError):jobs.validate(payload,archive.root)
    payload['session']=capture.name;payload['trace'][1][0]=payload['trace'][0][0]
    with pytest.raises(ValueError):jobs.validate(payload,archive.root)
    with pytest.raises(ValueError):jobs.validate(dict(action='refresh-gcat',object='69101',url='https://example.com'),archive.root)


def test_worker_publishes_atomic_frozen_report_with_rejection_reasons(archive,monkeypatch):
    capture=frozen(archive,archive.root)
    path=make_job(archive.root,dict(action='compare',object='69101',session=capture.name,trace=trace().tolist()))
    monkeypatch.setattr('soapypower.satellites.backend',lambda repo:fake_sd(False))
    assert jobs.worker(archive.root,path.name)==0
    result=jobs.status(archive.root,path.name)
    assert result['state']=='finished'
    report=json.loads((path/'analysis/traceback.json').read_text(encoding='utf-8'))
    assert report['capture_reference']['session']==capture.name
    assert not report['doppler_comparison']['candidates'][0]['eligible']
    assert 'lat_deg' not in json.dumps(report['doppler_comparison']['observer'])
    assert (path/'analysis/doppler-comparison.png').is_file()
    from tools.report_bundle import verify
    verify(path/'analysis')


def test_cancel_and_interrupted_worker_keep_previous_outputs(archive):
    capture=frozen(archive,archive.root)
    path=make_job(archive.root,dict(action='compare',object='69101',session=capture.name,trace=trace().tolist()))
    jobs.cancel(archive.root,path.name)
    jobs.worker(archive.root,path.name)
    assert jobs.status(archive.root,path.name)['state']=='cancelled'
    assert not (path/'analysis').exists()
    data=json.loads((path/'job.json').read_text(encoding='utf-8'));data.update(state='running',created_unix=0);write(path,'job.json',data)
    assert jobs.status(archive.root,path.name)['state']=='interrupted'


def test_comparison_cancel_and_request_validation(archive):
    with pytest.raises(InterruptedError):compare(archive,69101,trace(),{},fake_sd(),cancelled=lambda:True)
    invalid=trace().tolist();invalid[0][1]=True
    with pytest.raises(ValueError):compare(archive,69101,invalid,{},fake_sd())
    with pytest.raises(ValueError):compare(archive,69101,trace(),{},fake_sd(),max_age_days=31)


def test_combined_reports_keep_source_specific_dossiers(archive,tmp_path):
    from soapypower.observatory import attach_capture_tracebacks
    first=frozen(archive,archive.root)
    other=tmp_path/'other';other.mkdir();ref=other/'reference';ref.mkdir()
    import shutil
    shutil.copytree(first/'reference/satdb',ref/'satdb')
    rows=json.loads((ref/'satdb/satellites.json').read_text(encoding='utf-8'));rows[0]['name']='Different archived label';write(ref,'satdb/satellites.json',rows)
    a=first/'scan.jsonl';b=other/'scan.jsonl';a.write_text('capture A', encoding='utf-8');b.write_text('capture B', encoding='utf-8')
    hashes=[hashlib.sha256(p.read_bytes()).hexdigest() for p in (a,b)]
    meta=dict(native=[dict(norad=69101,source_sha256=h) for h in hashes])
    attach_capture_tracebacks(meta,[a,b])
    assert len(meta['satellite_traceback_registry'])==2
    keys=[q['metadata']['satellite_traceback_ref'] for q in meta['native']]
    assert keys[0]!=keys[1]
    assert meta['satellite_traceback_registry'][keys[1]]['catalog']['name']=='Different archived label'


def test_job_endpoints_validate_token_and_request(server):
    control,url=server
    import urllib.error
    with pytest.raises(urllib.error.HTTPError) as e:post(control,url,'/api/satellites/traceback-job',dict(action='refresh-gcat',object='69101'),token='bad')
    assert e.value.code==403
    with pytest.raises(urllib.error.HTTPError) as e:post(control,url,'/api/satellites/traceback-job',dict(action='compare',object='69101'))
    assert e.value.code==400
    assert get(url+'/traceback.js').status==200


def test_real_backend_rejection_metadata_is_json_serializable(archive):
    capture=frozen(archive,archive.root)
    path=make_job(archive.root,dict(action='compare',object='69101',session=capture.name,trace=trace().tolist()))
    jobs.worker(archive.root,path.name)
    result=jobs.status(archive.root,path.name)
    assert result['state']=='finished',result.get('error')
    data=json.loads((path/'analysis/traceback.json').read_text(encoding='utf-8'))
    assert all(not c['eligible'] for c in data['doppler_comparison']['candidates'])
    assert len(data['doppler_comparison']['observed_trace']['points'])==8
    assert len((path/'analysis/observed-trace.csv').read_text(encoding='utf-8').splitlines())==9


def test_gcat_cancellation_before_publish_preserves_existing_cache(archive,tmp_path):
    from soapypower.satellite_traceback import import_gcat
    tsv=tmp_path/'input.tsv';tsv.write_text('#JCAT\tSatcat\tPiece\tName\nS69101\t69101\t2026-106E\tExample\n', encoding='utf-8')
    calls=[]
    def cancelled():
        calls.append(1)
        return len(calls)>1
    with pytest.raises(InterruptedError):import_gcat(archive.root,69101,tsv,cancelled=cancelled)
    assert not (archive.root/'gcat/objects.json').exists()


def test_worker_refresh_report_freezes_public_sources(archive,monkeypatch):
    path=make_job(archive.root,dict(action='refresh-gcat',object='69101'))
    def update(root,query,**kwargs):
        write(root,'gcat/objects.json',[dict(Satcat='NNA',Piece='2026-106E',Name='Provisional identity')])
    monkeypatch.setattr('soapypower.satellite_traceback.import_gcat',update)
    jobs.worker(archive.root,path.name)
    result=jobs.status(archive.root,path.name)
    assert result['state']=='finished',result.get('error')
    assert (path/'reference/gcat/objects.json').is_file()
    assert not (path/'reference/qth.json').exists()
    report=json.loads((path/'analysis/traceback.json').read_text(encoding='utf-8'))
    assert report['gcat_records'][0]['Satcat']=='NNA'
    assert 'not capture-time' in report['reference_scope']
