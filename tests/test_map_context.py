import hashlib
import io
import json
import os
import time

import pytest

from soapypower.map_context import MapContext, normalize


def point(x,y):
    return dict(lat=x,lon=y)


def fixture_map():
    a,b,c,d=[point(*p) for p in [(63,10),(63.001,10),(63.001,10.001),(63,10.001)]]
    return dict(osm3s=dict(timestamp_osm_base='2026-12-14T00:00:00Z'),elements=[
        dict(type='way',id=1,tags={'highway':'residential'},geometry=[a,b]),
        dict(type='way',id=2,tags={'building':'yes'},geometry=[a,b,c,d,a]),
        dict(type='relation',id=3,tags={'building':'yes','type':'multipolygon'},members=[
            dict(type='way',ref=4,role='outer',geometry=[a,b,c]),dict(type='way',ref=5,role='outer',geometry=[a,d,c]),
            dict(type='way',ref=6,role='inner',geometry=[a,b,c,a])]),
        dict(type='way',id=4,tags={'building':'yes'},geometry=[a,b,c]),
        dict(type='way',id=8,tags={'building':'yes'},geometry=[a,b]),
        dict(type='way',id=9,tags={'natural':'water'},geometry=[a,b,c,a])])


def test_geometry_relations_courtyards_invalid_and_duplicate_members():
    features=normalize(fixture_map())
    assert [f['id'] for f in features]==['way/1','way/2','relation/3','way/9']
    relation=features[2]
    assert len(relation['paths'][0])==5 and relation['paths'][0][0]==relation['paths'][0][-1]
    assert len(relation['holes'])==1
    with pytest.raises(ValueError): normalize({'elements':[],'remark':'timeout'})
    invalid=fixture_map();invalid['elements'][0]['geometry'][0]['lat']=float('nan')
    assert all(f['id']!='way/1' for f in normalize(invalid))


def test_async_source_cache_stale_and_failed_refresh_preserves_cache(tmp_path,monkeypatch):
    (tmp_path/'qth.json').write_text(json.dumps(dict(lat_deg=63,lon_deg=10)), encoding='utf-8')
    service=MapContext(tmp_path)
    assert service.status()['configured'] is False
    raw=json.dumps(fixture_map()).encode()
    queries=[]
    def getter(request,timeout):
        queries.append(request.data.decode())
        assert timeout<=35
        return io.BytesIO(raw)
    monkeypatch.setattr('urllib.request.urlopen',getter)
    service.start()
    for _ in range(200):
        result=service.status()
        if result['job']['state']!='running': break
        time.sleep(.01)
    assert result['configured'] and result['job']['state']=='complete'
    assert result['source']['sha256']==hashlib.sha256(raw).hexdigest()
    assert len(result['features'])==4 and len(queries)==1
    assert 'around%3A1000' in queries[0]
    assert service.status()['features']==result['features'] # cache-only, no HTTP
    cached=next(p for p in (tmp_path/'map-context').glob('*.json') if not p.name.endswith('.job.json'))
    os.utime(cached,(time.time()-90000,time.time()-90000))
    assert service.status()['stale'] is True
    def fail(*a,**kw): raise OSError('private query must not be exposed')
    monkeypatch.setattr('urllib.request.urlopen',fail)
    service.start()
    for _ in range(200):
        failed=service.status()
        if failed['job']['state']!='running': break
        time.sleep(.01)
    assert failed['configured'] and failed['source']==result['source']
    assert failed['job']['state']=='failed' and 'private' not in failed['job']['error']
    (tmp_path/'qth.json').write_text(json.dumps(dict(lat_deg=64,lon_deg=10)), encoding='utf-8')
    assert not service.status()['configured']
    for radius in (True,2001,-1,'1000'):
        with pytest.raises(ValueError): service.status(radius)


def test_post_gateway_failure_retries_get_at_same_provider(tmp_path,monkeypatch):
    import urllib.error
    (tmp_path/'qth.json').write_text(json.dumps(dict(lat_deg=63,lon_deg=10)), encoding='utf-8')
    service=MapContext(tmp_path)
    requests=[]
    def getter(request,timeout):
        requests.append(request)
        if request.get_method()=='POST':
            raise urllib.error.HTTPError(request.full_url,502,'Bad Gateway',{},io.BytesIO())
        return io.BytesIO(json.dumps(fixture_map()).encode())
    monkeypatch.setattr('urllib.request.urlopen',getter)
    point,path=service._context(1000)
    service._fetch(point,1000,path)
    assert service.status()['configured']
    assert [r.get_method() for r in requests]==['POST','GET']
    assert requests[1].full_url.startswith(requests[0].full_url+'?data=')


def test_provider_refusal_is_not_an_empty_success():
    with pytest.raises(ValueError,match='declined'):
        normalize({'error':'provider refuses queries'})


def test_permanent_refusal_survives_restart_and_blocks_retry(tmp_path):
    from soapypower.map_context import ProviderRefusal
    with pytest.raises(ProviderRefusal):
        normalize({'error':'Queries permanently banned'})
    (tmp_path/'qth.json').write_text(json.dumps(dict(lat_deg=63,lon_deg=10)), encoding='utf-8')
    service=MapContext(tmp_path);point,path=service._context(1000)
    service._set_job(path,dict(state='failed',refused=True,error='Provider declined'))
    restarted=MapContext(tmp_path)
    assert restarted.status()['job']['refused']
    with pytest.raises(ValueError,match='declined'):
        restarted.start()
