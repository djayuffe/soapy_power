"""Local GUI contracts; no SDR is opened by these tests."""
import importlib.util
import json
from pathlib import Path
import sys
import threading
import urllib.request
import urllib.error
import pytest

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('local_gui',ROOT/'soapypower/gui.py')
gui=importlib.util.module_from_spec(spec);spec.loader.exec_module(gui)

@pytest.mark.parametrize('payload',[{'duration_s':True},{'gain':float('nan')},{'gain':99},{'rate_msps':3},{'device':'rtl'},{'workflow':'shell'},{'antenna':'RX2; touch x'},{'duration_s':4},{'unexpected':'x'},{'workflow':'baseline','gain':'auto'},{'device':'bladerf'}])
def test_validation(payload):
    with pytest.raises(ValueError):gui.scan_arguments(payload)

def test_typed_arguments():
    args=gui.scan_arguments({'duration_s':600,'gain':'auto','rate_msps':2})
    assert args[args.index('--superscan-gain')+1]=='auto'
    assert args[args.index('--seconds')+1]=='600'
    assert '--superscan' in args
    assert '--bladerf-job' in gui.scan_arguments({'device':'bladerf','workflow':'fullrange'})

@pytest.fixture
def control(tmp_path):
    queued=[];c=gui.Control(tmp_path,tmp_path/'sessions',queue=lambda args:queued.append(args) or 'test-job')
    c.sessions.mkdir();c.queued=queued
    folder=c.sessions/'superscan-20261123-132204';folder.mkdir();(folder/'analysis').mkdir();(folder/'analysis/index.html').write_text('<h1>Report</h1>', encoding='utf-8')
    (folder/'captures.json').write_text(json.dumps({'status':'completed','credited_seconds':2,'captures':[{'file':'capture-001.jsonl','records':2}]}), encoding='utf-8')
    row={'power':[-100,None,-80],'first_bin_center_hz':100e6,'step_hz':100,'time_start':'2026-11-23T12:00:00+00:00','time_stop':'2026-11-23T12:00:01+00:00','metadata':{'sample_rate_hz':300,'context':{'gains':{'PGA':60}},'continuity':'verified'}}
    (folder/'capture-001.jsonl').write_text(json.dumps(row)+'\n{"partial":', encoding='utf-8')
    return c,folder

def test_truthful_preview_and_stop(control):
    c,folder=control;d=c.detail(folder.name)
    assert d['session']['records']==2 and d['session']['credited_s']==2
    assert d['live']['power']==[-100,None,-80] and d['live']['temperature_c'] is None
    assert not d['can_stop'] and len(d['live']['history'])==1
    assert len(c.detail(folder.name)['live']['history'])==1
    with pytest.raises(ValueError):c.stop(folder.name)
    m={'status':'running','current_attempt':{'raw_file':'capture-001.jsonl'},'supports_stop_request':True}
    (folder/'captures.json').write_text(json.dumps(m), encoding='utf-8');assert c.stop(folder.name)['state']=='stop_requested'
    assert c.stop(folder.name)['state']=='stop_requested'
    assert (folder/'stop-request.json').is_file()
    stop=json.loads((folder/'stop-request.json').read_text(encoding='utf-8'))          # the supervisor records who asked
    assert stop['action']=='stop' and stop['source']=='gui' and stop['requested_utc'].endswith('+00:00')

@pytest.fixture
def http(control):
    c,folder=control;s=gui.Server(('127.0.0.1',0),c);t=threading.Thread(target=s.serve_forever,daemon=True);t.start()
    yield c,folder,'http://127.0.0.1:'+str(s.server_port)
    s.shutdown();s.server_close();t.join()

class Reply:
    """A fully read HTTP response: status and body without holding the connection open."""
    def __init__(self,status,body):self.status=status;self.body=body
    def read(self):return self.body


def request(url,data=None,headers=None):
    try:
        with urllib.request.urlopen(urllib.request.Request(url,data=json.dumps(data).encode() if data is not None else None,headers=headers or {}),timeout=5) as reply:
            return Reply(reply.status,reply.read())
    except urllib.error.HTTPError as error:
        error.body=error.read();error.close()   # status code stays available; the socket is released
        raise

def test_http_assets_actions_and_auth(http):
    c,folder,url=http
    assert c.token in request(url).read().decode()
    assert request(url+'/app.js').status==200
    assert json.load(request(url+'/api/state'))['sessions'][0]['id']==folder.name
    with pytest.raises(urllib.error.HTTPError) as e:request(url+'/api/scan',{})
    assert e.value.code==403
    headers={'Content-Type':'application/json','X-CSRF-Token':c.token}
    with pytest.raises(urllib.error.HTTPError) as e:request(url+'/api/scan',{},dict(headers,Origin='https://external.invalid'))
    assert e.value.code==403 and not c.queued
    assert json.load(request(url+'/api/scan',{'duration_s':30},headers))['state']=='queued'
    assert c.queued[0][0]=='scan'
    with pytest.raises(urllib.error.HTTPError) as e:request(url+'/api/probe',{},headers)
    assert e.value.code==409 and len(c.queued)==1

def test_abort_over_http_is_attributed_in_the_log(http,caplog):
    import logging
    c,folder,url=http
    (folder/'captures.json').write_text(json.dumps({'status':'running','current_attempt':{'raw_file':'capture-001.jsonl'},'supports_stop_request':True}), encoding='utf-8')
    caplog.set_level(logging.INFO,logger='soapypower.gui')
    headers={'Content-Type':'application/json','X-CSRF-Token':c.token,'User-Agent':'TestBrowser/1.0'}
    assert json.load(request(url+'/api/abort',{'session':folder.name},headers))['state']=='stop_requested'
    line=next(r.getMessage() for r in caplog.records if r.getMessage().startswith('action /api/abort'))
    assert folder.name in line and 'stop_requested' in line and 'TestBrowser/1.0' in line
    assert json.loads((folder/'stop-request.json').read_text(encoding='utf-8'))['source']=='gui'

def test_report_containment(http,tmp_path):
    c,folder,url=http
    prefix=url+'/files/'+folder.name+'/'
    assert request(prefix+'analysis/index.html').status==200
    (folder/'reference').mkdir();(folder/'reference/secret.json').write_text('{}', encoding='utf-8')
    outside=tmp_path/'outside.txt';outside.write_text('private', encoding='utf-8')
    (folder/'analysis/leak.txt').symlink_to(outside)
    for path in ['analysis/../reference/secret.json','analysis/leak.txt','analysis/%2e%2e/reference/secret.json','../superscan-20261123-132204/captures.json']:
        with pytest.raises(urllib.error.HTTPError) as e:request(prefix+path)
        assert e.value.code==404
    with pytest.raises(urllib.error.HTTPError) as e:request(url,headers={'Host':'evil.test'})
    assert e.value.code==403

def test_stop_preserves_accepted_prefix(tmp_path):
    spec=importlib.util.spec_from_file_location('gui_supervisor',ROOT/'tools/superscan_run.py');run=importlib.util.module_from_spec(spec);spec.loader.exec_module(run)
    def execute(args,log,raw,stall):
        row=dict(power=[-100]*16,step_hz=250,unit='dB(input power/Hz)',time_start='2026-11-23T12:00:00+00:00',time_stop='2026-11-23T12:00:00.500000+00:00',metadata=dict(measurement_status='complete',continuity='verified',sample_rate_hz=4000,context=dict(gains=dict(PGA=60)),headroom=dict(accepted=True),rf_state=dict(after=dict(validity=dict(passed=True)))))
        from soapypower.files import open_raw
        with open_raw(raw, 'wt', encoding='utf-8') as stream:
            stream.write(json.dumps(row)+'\n')
        log.write_text('', encoding='utf-8');raise KeyboardInterrupt()
    assert run.supervise(tmp_path,['fake'],10,60,execute=execute)==130
    m=json.loads((tmp_path/'captures.json').read_text(encoding='utf-8'))
    assert m['status']=='cancelled' and m['credited_seconds']==.5 and m['captures'][0]['records']==1
    assert m['current_attempt'] is None

def test_stop_file_terminates_child(tmp_path):
    spec=importlib.util.spec_from_file_location('gui_supervisor',ROOT/'tools/superscan_run.py');run=importlib.util.module_from_spec(spec);spec.loader.exec_module(run)
    stop=tmp_path/'stop';stop.write_text('{}', encoding='utf-8')
    with pytest.raises(KeyboardInterrupt):run.run_child([sys.executable,'-c','import time;time.sleep(30)'],tmp_path/'log',tmp_path/'data',60,cancel_file=stop)


def test_stale_lock_and_history_context(control):
    c,folder=control
    path=folder/'capture-001.jsonl';row=json.loads(path.read_text(encoding='utf-8').splitlines()[0])
    row['metadata']['rf_state']={'after':{'telemetry':{'rx:lo_locked':{'value':True,'fresh':False}}}}
    path.write_text(json.dumps(row)+'\n', encoding='utf-8')
    assert c.detail(folder.name)['live']['lo_locked'] is None
    row['metadata']['context']['gains']['PGA']=50
    row['time_stop']='2026-11-23T12:00:02+00:00'
    path.write_text(json.dumps(row)+'\n', encoding='utf-8')
    assert len(c.detail(folder.name)['live']['history'])==1


def test_invalid_json_mapping_is_unknown(tmp_path):
    path=tmp_path/'status.json';path.write_text('[]', encoding='utf-8')
    assert gui.json_file(path,{})=={}


def test_http_control_transitions_and_abort_priority(http):
    c,folder,url=http
    (folder/'captures.json').write_text(json.dumps(dict(status='running',control_version=1,supports_stop_request=True,control_ack=None)), encoding='utf-8')
    headers={'Content-Type':'application/json','X-CSRF-Token':c.token}
    data={'session':folder.name}
    with pytest.raises(urllib.error.HTTPError) as e:request(url+'/api/resume',data,headers)
    assert e.value.code==400
    assert json.load(request(url+'/api/pause',data,headers))['state']=='pause_requested'
    with pytest.raises(urllib.error.HTTPError) as e:request(url+'/api/retry',data,headers)
    assert e.value.code==409
    assert json.load(request(url+'/api/abort',data,headers))['state']=='stop_requested'
    assert not c.queued


def test_http_repeat_queues_original_settings(http):
    import plistlib
    c,folder,url=http
    (folder/'request.plist').write_bytes(plistlib.dumps(dict(mode='scan',superscan=1,scan_seconds=600,superscan_rate='2',superscan_gain='50')))
    headers={'Content-Type':'application/json','X-CSRF-Token':c.token}
    assert json.load(request(url+'/api/retry',{'session':folder.name},headers))['state']=='queued'
    assert c.queued[0][c.queued[0].index('--superscan-gain')+1]=='50.0'
    assert json_file_for_test(folder/'captures.json')['status']=='completed'


def json_file_for_test(path):
    return json.loads(path.read_text(encoding='utf-8'))
