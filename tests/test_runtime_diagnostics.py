"""Correlated request failures, bounded traces/catalogs and report publication metadata; no SDR."""

import json
from pathlib import Path
import re
import threading
import urllib.error
import urllib.request

import pytest
from soapypower import gui
from soapypower.gui_trace import TraceLog
from test_gui_realtime import run_js

ROOT = Path(__file__).resolve().parents[1]
NAME = 'superscan-20261206-120000'


@pytest.fixture
def server(tmp_path):
    control = gui.Control(ROOT, tmp_path, queue=lambda args: 'simulated-job')
    http = gui.Server(('127.0.0.1', 0), control)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    yield control, 'http://127.0.0.1:' + str(http.server_port)
    http.shutdown()
    http.server_close()
    thread.join()


def fetch(url, **kwargs):
    try:
        return urllib.request.urlopen(urllib.request.Request(url, **kwargs), timeout=5)
    except urllib.error.HTTPError as error:
        return error


def test_trace_ring_bounds_and_privacy():
    log = TraceLog(capacity=3)
    for number in range(7):
        log.record(
            trace_id='a' * 32,
            operation_id='bad',
            method='GET',
            path='/api/session?id=private&lat=secret',
            status=404,
            elapsed_ms=number,
            job_id='bad/private',
        )
    log.record(trace_id='b' * 32, operation_id=None, method='GET', path='/api/diagnostics', status=200, elapsed_ms=0)
    report = log.snapshot(3)
    assert report['requests'] == report['errors'] == 7
    assert report['retained'] == 3 and report['events'][0]['sequence'] == 7
    assert all(
        row['route'] == '/api/session' and row['operation_id'] is None and row['job_id'] is None
        for row in report['events']
    )
    assert 'private' not in json.dumps(report) and 'secret' not in json.dumps(report)
    for invalid in [0, 257, True]:
        with pytest.raises(ValueError):
            log.snapshot(invalid)


def test_trace_headers_errors_idempotent_jobs_and_sanitized_diagnostics(server):
    control, base = server
    with fetch(base + '/api/session?id=missing&token=secret', headers={'X-Trace-ID': 'a' * 32}) as response:
        assert response.status == 404 and response.headers['X-Trace-ID'] == 'a' * 32
    headers = {'Content-Type': 'application/json', 'X-CSRF-Token': control.token, 'X-Request-ID': 'b' * 32}
    for trace in ['c' * 32, 'd' * 32]:
        with fetch(base + '/api/probe', data=b'{}', headers={**headers, 'X-Trace-ID': trace}) as response:
            assert response.status == 200 and json.load(response)['job_id'] == 'simulated-job'
            assert response.headers['X-Trace-ID'] == trace
    with fetch(base + '/api/diagnostics?limit=256') as response:
        reply = json.load(response)
    operations = [event for event in reply['events'] if event['operation_id'] == 'b' * 32]
    assert len(operations) == 2 and {event['trace_id'] for event in operations} == {'c' * 32, 'd' * 32}
    assert all(event['job_id'] == 'simulated-job' for event in operations)
    assert 'secret' not in json.dumps(reply) and control.token not in json.dumps(reply)
    with fetch(base + '/api/health', headers={'X-Trace-ID': 'not-a-valid-id'}) as response:
        assert re.fullmatch('[a-f0-9]{32}', response.headers['X-Trace-ID'])
    with fetch(base + '/diagnostics.js') as response:
        assert b'diagnosticsSync' in response.read()


def test_unexpected_error_is_correlated_and_server_survives(server, monkeypatch):
    control, base = server

    def fail():
        raise ZeroDivisionError('injected')

    monkeypatch.setattr(control, 'snapshot', fail)
    with fetch(base + '/api/state') as response:
        assert response.status == 500
        trace = response.headers['X-Trace-ID']
        assert 'trace ID' in json.load(response)['error']
    with fetch(base + '/api/diagnostics') as response:
        assert any(row['trace_id'] == trace and row['status'] == 500 for row in json.load(response)['events'])
    with fetch(base + '/api/health') as response:
        assert response.status == 200


def test_catalog_visit_and_depth_limits_are_explicit(tmp_path, monkeypatch):
    root = tmp_path / NAME / 'analysis'
    root.mkdir(parents=True)
    for number in range(12):
        (root / f'figure-{number:02}.png').write_bytes(b'png')
    monkeypatch.setattr(gui, 'VISUAL_VISIT_LIMIT', 4)
    control = gui.Control(ROOT, tmp_path, queue=lambda args: 'simulated')
    catalog = control.visual_catalog(NAME)
    assert catalog['truncated'] and catalog['available'] <= 4
    assert 'traversal' in catalog['truncation_reason']
    nested = tmp_path / 'superscan-20261206-130000' / 'analysis'
    (nested / 'a' / 'b').mkdir(parents=True)
    (nested / 'index.html').write_text('report', encoding='utf-8')
    (nested / 'a' / 'b' / 'figure.png').write_bytes(b'png')
    monkeypatch.setattr(gui, 'VISUAL_VISIT_LIMIT', 100)
    monkeypatch.setattr(gui, 'VISUAL_DEPTH_LIMIT', 2)
    bounded = control.visual_catalog(nested.parent.name)
    assert bounded['truncated'] and [row['name'] for row in bounded['items']] == ['analysis/index.html']


def test_report_build_metadata_integrity_and_legacy_compatibility(tmp_path):
    from tools.report_bundle import bundle, verify

    session = tmp_path / NAME
    destination = session / 'analysis'
    with bundle(destination) as stage:
        (stage / 'plot.png').write_bytes(b'png')
        (stage / 'summary.json').write_bytes(b'{}')
    manifest = verify(destination)
    assert re.fullmatch('[a-f0-9]{32}', manifest['generation_id'])
    assert manifest['build_duration_s'] >= 0 and manifest['started_utc'] <= manifest['created_utc']
    assert manifest['output_files'] == 2 and manifest['output_bytes'] == 5
    control = gui.Control(ROOT, tmp_path, queue=lambda args: 'test')
    public = control.report_publication(NAME)
    assert public['generation_id'] == manifest['generation_id'] and 'inputs' not in public and 'files' not in public
    path = destination / 'bundle-manifest.json'
    broken = {**manifest, 'output_files': 999}
    path.write_text(json.dumps(broken), encoding='utf-8')
    with pytest.raises(ValueError, match='integrity'):
        verify(destination)
    for key in ['generation_id', 'started_utc', 'build_duration_s', 'output_files', 'output_bytes']:
        manifest.pop(key)
    path.write_text(json.dumps(manifest), encoding='utf-8')
    assert verify(destination)['status'] == 'completed'


def test_request_error_trace_and_diagnostic_filters(tmp_path):
    run_js(
        tmp_path,
        r'''
const vm=require('vm'),fs=require('fs'),assert=require('assert');
let sent=null;
const context={console,AbortController,crypto:{randomUUID:()=> 'a'.repeat(32)},setTimeout:()=>0,clearTimeout(){},token:'test',
 fetch:async(path,options)=>{sent=options;return {status:503,ok:false,headers:{get:()=> 'b'.repeat(32)},text:async()=>JSON.stringify({error:'offline'})}}};
vm.createContext(context);const source=fs.readFileSync(process.argv[2],'utf8');vm.runInContext(source.slice(source.indexOf('async function request('),source.indexOf('function selectSession(')),context);
(async()=>{
 let error;try{await vm.runInContext("request('/api/state')",context);}catch(caught){error=caught;}
 assert.equal(sent.headers['X-Trace-ID'],'a'.repeat(32));assert.equal(error.traceId,'b'.repeat(32));assert.match(error.message,/offline \[trace b+\]/);
 const diagnostics=fs.readFileSync(process.argv[3],'utf8');vm.runInContext(diagnostics.slice(0,diagnostics.indexOf("$('diagnostics-open')")),context);
 context.rows=[{status:200,elapsed_ms:2},{status:404,elapsed_ms:1},{status:200,elapsed_ms:1000},{status:200,elapsed_ms:2,disconnected:true}];
 assert.equal(vm.runInContext('diagnosticsRows(rows,true).length',context),3);
 assert.equal(vm.runInContext('diagnosticsRows(rows,false).length',context),4);
 // Paused diagnostics do not poll; manual refresh remains available, and stale session replies are discarded.
 const fields=new Map();const $=id=>{if(!fields.has(id))fields.set(id,{textContent:'',open:true,checked:false});return fields.get(id)};
 context.$=$;context.document={hidden:false};context.model={selected:'old'};context.put=(id,text)=>$(id).textContent=text;
 const nativeRequest=context.request;let calls=0,resolve;context.request=()=>{calls++;return new Promise(done=>resolve=done)};
 await vm.runInContext('diagnosticsSync()',context);assert.equal(calls,0);
 const pending=vm.runInContext('diagnosticsSync(true)',context);assert.equal(calls,1);
 context.model.selected='new';resolve({requests:1,events:[]});await pending;
 assert.equal($('diagnostics-counters').textContent,'');
 const cancelled=vm.runInContext('diagnosticsSync(true)',context);vm.runInContext('diagnosticsCancel()',context);
 resolve({requests:999,events:[]});await cancelled;assert.equal($('diagnostics-counters').textContent,'');

 context.request=nativeRequest;context.fetch=async()=>({status:503,ok:false,headers:{get:()=> 'c'.repeat(32)},text:async()=>''});
 let busy;try{await vm.runInContext("request('/api/state')",context);}catch(caught){busy=caught;}
 assert.match(busy.message,/busy or unavailable/);assert.equal(busy.traceId,'c'.repeat(32));

})().catch(error=>{console.error(error);process.exitCode=1;});
''',
        'app.js',
        'diagnostics.js',
    )


def test_preview_deadline_restores_busy_state_and_retry_action(tmp_path):
    run_js(
        tmp_path,
        r'''
const vm=require('vm'),fs=require('fs'),assert=require('assert');
function element(tag='div'){return {tagName:tag.toUpperCase(),children:[],value:'',dataset:{},style:{},textContent:'',attrs:{},classList:{add(){},remove(){},toggle(){}},
 setAttribute(key,value){this.attrs[key]=value},append(...nodes){this.children.push(...nodes)},replaceChildren(...nodes){this.children=nodes}};}
const fields=new Map();const $=id=>{if(!fields.has(id))fields.set(id,element());return fields.get(id)};$('visual-type').value='all';
let deadline;const context={console,URL,AbortController,location:{href:'http://localhost/',origin:'http://localhost'},
 model:{selected:'session'},$,put:(id,text)=>$(id).textContent=text,document:{body:{dataset:{view:'visuals'}},createElement:element},
 setTimeout:(callback,ms)=>{assert.equal(ms,45000);deadline=callback;return 1},clearTimeout(){}};
vm.createContext(context);const source=fs.readFileSync(process.argv[2],'utf8');vm.runInContext(source.slice(0,source.indexOf('// Binding follows')),context);
(async()=>{
 vm.runInContext("visualBrowser.session='session'",context);
 await vm.runInContext("visualSelect({url:'/files/session/analysis/plot.png',name:'plot.png'})",context);
 assert.equal($('visual-stage').attrs['aria-busy'],'true');deadline();
 assert.equal($('visual-stage').attrs['aria-busy'],'false');assert.match($('visual-status').textContent,/timed out/);
 assert.equal($('visual-stage').children[0].children[1].textContent,'Retry preview');
 assert.equal(vm.runInContext('visualBrowser.previewController.signal.aborted',context),true);
})().catch(error=>{console.error(error);process.exitCode=1;});
''',
        'visuals.js',
    )
